"""Real-browser check (Playwright Chromium, headless). Starts its own servers and stops them.

    uv run python tests/browser_check.py [desktop|mobile|dark|cards|scrollkeep|withdrawn|people|questions|fields|duo|extra]
Uses the real database when it has listings, otherwise the fixture. Screenshots go to web/screenshots/.
Exit code 1 when a check fails.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check_auth as bc_auth  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
SHOTS = WEB / "screenshots"
# Database the checks run on: $AFFUT_BROWSER_DB, else the demo database (scripts/make_demo_data.py writes demo/var/appart.db);
# when it is missing or empty, the hand-made fixture of tests/fixture.py. Opened read-only.
REAL_DB = Path(os.environ.get("AFFUT_BROWSER_DB") or WEB.parent / "demo" / "var" / "appart.db")
sys.path.insert(0, str(WEB / "tests"))
RESULTS: list[tuple[bool, str]] = []
SKIPPED: list[str] = []          # sections left out because the data they need is missing, with the reason
# Loading times depend on what else the machine is doing: their limits (data ready under 2 s, intro not held back) are
# checked only on request, `browser_check.py perf` (the desktop section with the limits on); the default run prints the times.
PERF = len(sys.argv) > 1 and sys.argv[1] == "perf"
PHONE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
CONTROLS = """[...document.querySelectorAll('button, a[href], input, select, textarea, summary')].filter(e => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && e.checkVisibility({ visibilityProperty: true }) && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; }).length"""
BEST = "window.__appart.S.groups.filter(g => g.l.lat != null && !g.result.cut && g.status !== 'removed').sort((a, b) => b.result.score - a.result.score)[0].key"
# for the map: the best flat that has no other flat within about 60 m (alone in its bubble once zoomed in; flats at the same
# place or too close are merged into one bubble)
BEST_ALONE = """(() => { const ok = window.__appart.S.groups.filter(g => g.l.lat != null && !g.result.cut && g.status !== 'removed'), far = (a, b) => Math.hypot((a.l.lat - b.l.lat) * 111000, (a.l.lon - b.l.lon) * 73000) > 60;
  return ok.sort((a, b) => b.result.score - a.result.score).find(g => ok.every(o => o === g || far(o, g))).key; })()"""
ZOOM_ON = "k => { const l = window.__appart.S.byKey.get(k).l; window.__appartMap.jumpTo({ center: [l.lon, l.lat], zoom: 17 }); }"


PIXEL = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")       # 1 x 1 transparent GIF
# the two sites and the image CDN that serves SeLoger's pictures (thumbnails of the alert e-mails point there)
BLOCKED = re.compile(r"^https?://([^/]*\.)?(leboncoin\.fr|seloger\.com|cloudimg\.io|pap\.fr|bienici\.com|jinka\.fr|inli\.fr"
                     r"|cdc-habitat\.fr|example\.invalid)(/|$)")


def new_ctx(browser, profile="p2", **kw):
    """A browser context with a profile already chosen (None: first visit, the page asks who is there)."""
    # the page's CSP (script-src 'self') forbids string evaluation: Playwright's wait_for_function("…") needs it lifted
    # the checks read the page in French (its language follows the browser's, dash/lang.py): browser_check_i18n.py reads it
    # in English
    ctx = browser.new_context(**{"bypass_csp": True, "locale": "fr-FR", **kw})
    # never a request to these two sites, not even for a thumbnail: their pictures are answered here by an empty image
    ctx.route(BLOCKED, lambda r: r.fulfill(status=200, content_type="image/gif", body=PIXEL))
    # signed in as that member (browser_check_auth: a session per member, the same cookie for every test server)
    ctx.add_cookies(bc_auth.cookies(profile))
    return ctx


BAD_TEXT = r"""(() => { const t = document.body.innerText; const m = t.match(/(^|[^\p{L}])(null|undefined|NaN|\[object [A-Za-z]+\])(?![\p{L}])/u); return m ? t.slice(Math.max(0, m.index - 40), m.index + 40).replace(/\s+/g, ' ') : ''; })()"""


def no_junk(page, where):
    """No "null", "undefined", "NaN" or "[object Object]" anywhere in the rendered text."""
    found = page.evaluate(BAD_TEXT)
    check(not found, f"[texte] {where} : aucun « null », « undefined », « NaN » ni « [object » affiché" + (f" : …{found}…" if found else ""))


def clear_favs(page):
    """The passes share one dashboard database: start a favourites scenario from none. Each favourite is taken off by
    its own member (a member changes only their own favourites): through the checks' signed calls (browser_check_auth)."""
    root = page.url.split("#")[0]
    root = root[:root.index("/", 8) + 1]
    with urllib.request.urlopen(root + "api/state", timeout=30) as r:
        states = json.loads(r.read())["states"]
    for k, v in states.items():
        src, sid = k.split(":", 1)
        for who in v.get("favs") or []:
            body = json.dumps({"profile": who, "source": src, "source_id": sid, "on": False}).encode()
            urllib.request.urlopen(urllib.request.Request(root + "api/favourite", data=body, method="PUT", headers={"Content-Type": "application/json"}), timeout=30).read()
    page.reload(); wait_cards(page)


def pick(page, sel, value):
    """Choose a value in one of the page's own menus (menu.js: a button and a listbox, not a native select)."""
    page.locator(sel).evaluate("(b, v) => { if (b.getAttribute('aria-expanded') !== 'true') b.click(); document.querySelector(`#${b.id}-list [data-value=\"${v}\"]`).click(); }", value)


def val(page, sel):
    return page.locator(sel).get_attribute("data-value")


def check(ok, what: str):
    RESULTS.append((bool(ok), what))
    print(("  ok    " if ok else "  FAIL  ") + what, flush=True)


def skip(what: str, why: str):
    """A section that cannot run on these data: said, counted apart, never a failure."""
    SKIPPED.append(f"{what} : {why}")
    print(f"  SKIP  {what} : {why}", flush=True)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Server:
    def __init__(self, app: str, env: dict, members=None):
        self.port = free_port()
        # its own affut.toml (public_url on this port), its members and their sessions (browser_check_auth)
        self.env = bc_auth.prepare(env, self.port, members or bc_auth.TWO)
        # the demo's pictures (make_demo_data.py writes them under var/captures/photos): each test server has its own
        # var directory, so without this its photo route answers 404 for every picture of the demo listings (also on a
        # copy of the demo database). The fixtures' pictures are static files: the setting changes nothing for them.
        captures = REAL_DB.parent / "captures"
        if captures.is_dir():
            self.env.setdefault("AFFUT_CAPTURES_DIR", str(captures))
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"],
                                     cwd=WEB, env={**os.environ, **self.env})
        probe = f"http://127.0.0.1:{self.port}/{'appart/' if 'prefixed' in app else ''}api/reference"
        for _ in range(80):
            try:
                urllib.request.urlopen(probe, timeout=1)
                return
            except urllib.error.HTTPError:          # up, and asking for a session (api/reference is not public)
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def real_count() -> int:
    try:
        c = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
        return c.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
    except sqlite3.Error:
        return 0


# A copy of the site run apart (APPART_NO_CAPTURED_PHOTOS=1) has the listings database but not the photos the extension
# captured (var/captures/photos): their 404, and only theirs, is not an error of the page there.
NO_CAPTURED = os.environ.get("APPART_NO_CAPTURED_PHOTOS") == "1"
_captured_404 = lambda url, status: NO_CAPTURED and status == 404 and "/api/capture/photo/" in (url or "")


def watch(page, errors: list):
    page.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type == "error" and not (_captured_404((m.location or {}).get("url"), 404) and "status of 404" in m.text) else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("response", lambda r: errors.append(f"http {r.status}: {r.url}") if r.status >= 400 and "127.0.0.1" in r.url and not _captured_404(r.url, r.status) else None)
    # api/capture/status feeds the freshness card and is not awaited: a navigation may cancel it, which is not an error
    page.on("requestfailed", lambda r: errors.append(f"failed: {r.url}") if "127.0.0.1" in r.url and not (("api/capture/status" in r.url or "api/dups/" in r.url) and "ABORTED" in (r.failure or "")) else None)


def order(page, n=12):
    return page.evaluate(f"[...document.querySelectorAll('#cards .card')].slice(0, {n}).map(c => c.dataset.key)")


def overflow(page) -> int:
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def wait_cards(page, splash=True, whole=True):
    page.wait_for_selector("#cards .card, #empty:not([hidden])", timeout=15000)
    if splash:
        page.wait_for_selector("#splash", state="hidden", timeout=8000)
    if whole:      # the flats no profile sees by default come in a second answer, right after the first paint (lean_list checks that moment)
        page.wait_for_function("!window.__appart || window.__appart.S.pending !== 'loading'", timeout=20000)


def wait_map(page):
    page.wait_for_function("window.__appartMap && window.__appartMap.isStyleLoaded() && window.__appartMap.getLayer('listings') && window.__appartMap.areTilesLoaded()", timeout=40000)
    page.wait_for_timeout(900)


def shot(page, name, wait=450):
    page.wait_for_timeout(wait)
    page.screenshot(path=str(SHOTS / f"{name}.png"))


def touch_drag(page, x0, y0, x1, y1, steps=8):
    cdp = page.context.new_cdp_session(page)
    pt = lambda x, y: [{"x": x, "y": y, "id": 1}]
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": pt(x0, y0)})
    for i in range(1, steps + 1):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": pt(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)})
        page.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def drag_slider(page, sel, frac_from, to_left=True):
    page.locator(sel).scroll_into_view_if_needed()
    box = page.locator(sel).bounding_box()
    y = box["y"] + box["height"] / 2
    page.mouse.move(box["x"] + box["width"] * frac_from, y); page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * 0.25, y, steps=4)
    page.mouse.move(box["x"] + (1 if to_left else box["width"] - 1), y, steps=6); page.mouse.up()


def open_detail(page, tap=False):
    loc = page.locator("#cards .card .body .price").first
    (loc.tap if tap else loc.click)()
    page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000); page.wait_for_timeout(500)


MINI = """(() => { const m = document.querySelector('#sheet .mini-map'), box = m.querySelector('.mini-canvas'), c = m.querySelector('canvas'), pin = m.querySelector('.pin');
  if (!box || !c || !pin) return { ok: false, why: 'conteneur, canvas ou repère absent' };
  const R = m.getBoundingClientRect(), b = box.getBoundingClientRect(), cr = c.getBoundingClientRect(), p = pin.getBoundingClientRect();
  const x = p.left + p.width / 2, y = p.top + p.height / 2, top = document.elementFromPoint(x, y);
  const why = b.height < 200 || b.width < 200 ? `conteneur de la carte ${Math.round(b.width)} x ${Math.round(b.height)} px`
    : Math.abs(cr.height - R.height) > 2 || Math.abs(cr.width - R.width) > 2 || c.width < 200 || c.height < 200 ? `canvas ${Math.round(cr.width)} x ${Math.round(cr.height)} px pour une boîte de ${Math.round(R.width)} x ${Math.round(R.height)}`
    : top !== pin ? 'repère masqué ou hors de la carte' : '';
  return { ok: !why, why, size: `${Math.round(cr.width)} x ${Math.round(cr.height)} px` }; })()"""


def mini_map(page, L, which, tap=False):
    """The detail's mini-map really shows: sized container and canvas, listing pin visible. `which` 2: after closing, on another listing."""
    try:
        if which == 2:
            (page.locator("#sheet-close").tap if tap else page.locator("#sheet-close").click)(); page.wait_for_timeout(450)
            key = page.evaluate("(() => { const ks = [...document.querySelectorAll('#cards .card')].map(c => c.dataset.key); return ks.slice(1).find(k => window.__appart.S.groups.find(g => g.key === k).l.lat != null); })()")
            loc = page.locator(f'#cards .card[data-key="{key}"] .body .price')
            loc.scroll_into_view_if_needed(); (loc.tap if tap else loc.click)()
            page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000)
        page.locator("#sheet .mini-map").scroll_into_view_if_needed()
        page.wait_for_selector("#sheet .mini-map[data-ready]", timeout=30000); page.wait_for_timeout(600)
        r = page.evaluate(MINI)
        check(r["ok"], f"{L} mini-carte, {'1re' if which == 1 else '2e'} fiche ouverte : carte de {r.get('size', '?')} et repère de l'annonce visibles" + ("" if r["ok"] else f" : {r['why']}"))
    except Exception as e:  # noqa: BLE001
        check(False, f"{L} mini-carte, fiche {which} : {type(e).__name__} {str(e)[:120]}")


def desktop(browser, base, scheme, label, full=True):
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme=scheme)
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    L = f"[{label} {scheme} 1400]"
    t0 = time.time()
    page.goto(base)
    if full:      # loading sequence: big logo, intro, then the mark travels to the header
        big_logo = None
        for ms, name in ((250, "1-intro"), (900, "2-intro"), (1500, "3-fin-intro")):
            page.wait_for_timeout(max(0, ms - int((time.time() - t0) * 1000))); page.screenshot(path=str(SHOTS / f"chargement-{name}.png"))
            if big_logo is None:
                big_logo = page.locator("#splash:not([hidden]) .afl svg").count() == 1 and page.locator("#cards .skeleton").count() == 0
        check(big_logo, f"{L} chargement : grand logo animé centré, plus de squelettes")
        page.wait_for_function("window.__introEndMs", timeout=8000); page.wait_for_timeout(200); page.screenshot(path=str(SHOTS / "chargement-4-trajet-vers-en-tete.png"))
    wait_cards(page)
    if full:
        ready, intro_end = page.evaluate("[window.__dataReadyMs, window.__introEndMs]")
        check(not PERF or intro_end <= max(ready, 1650 + 600) + 150, f"{L} première visite : données prêtes à {ready} ms, intro finie à {intro_end} ms (durée propre de l'intro, sans attente ajoutée)")
        # later visits: no intro, the logo leaves as soon as the data are ready. The gap is a few frames; on a loaded
        # machine one frame can take long, so the default run keeps the best of up to three reloads under a limit
        # that still catches any added wait (the first visit's intro alone lasts 1650 ms); `perf` keeps 120 ms.
        limit, gaps = (120 if PERF else 300), []
        for _ in range(3):
            page.reload(); page.wait_for_function("window.__introEndMs", timeout=8000)
            ready2, end2 = page.evaluate("[window.__dataReadyMs, window.__introEndMs]")
            gaps.append(end2 - ready2)
            if gaps[-1] < limit:
                break
        check(min(gaps) < limit, f"{L} chargements suivants : le logo ne reste que le temps du chargement (écart données → transition {gaps} ms, limite {limit} ms)")
        wait_cards(page)
    shot(page, f"desktop-{scheme}-liste")
    check(overflow(page) <= 0, f"{L} liste : pas de défilement horizontal")
    if full:
        no_junk(page, "liste")
        # one line per destination of the household (browser_check_auth: "Travail" by car, "Châtelet" by transit), in its order
        tl = page.locator("#cards .card .transit").first.inner_text()
        check(tl.startswith("Travail en voiture") and "min" in tl and "Châtelet" in tl, f"{L} trajets en clair, une ligne par destination : « {' | '.join(tl.splitlines())[:120]} »")
    if full:
        n_controls = page.evaluate(CONTROLS)
        on_cards = page.evaluate(CONTROLS.replace("document.querySelectorAll('button, a[href], input, select, textarea, summary')", "document.querySelectorAll('#cards button, #cards a[href], #cards select')"))
        check(n_controls - on_cards <= 15, f"{L} écran par défaut : {n_controls} contrôles visibles dont {on_cards} sur les cartes d'annonces et {n_controls - on_cards} de navigation, recherche, filtres, tri et réglages (14 avec « Trier par » et son bouton d'ordre, 15 quand la pastille « Doublons à vérifier » est affichée ; 43 à l'origine)")
        check(not page.locator("#panel").evaluate("e => e.classList.contains('open')") and page.locator("#panel-toggle").is_visible() and page.locator("#fsheet").is_hidden() and page.locator("#active-filters").is_hidden(),
              f"{L} réglages du score et filtres fermés par défaut, un seul bouton d'entrée chacun")
        check(page.locator("#logo svg").count() == 1 and page.title() == "Affût" and page.evaluate("""document.fonts.check('16px Figtree') && document.fonts.check("700 16px 'Bricolage Grotesque'")""")
              and "Bricolage" in page.evaluate("getComputedStyle(document.querySelector('.price')).fontFamily") and page.locator(".hero .rings").count() == 1,
              f"{L} marque : logo, titre Affût, Figtree + Bricolage Grotesque (prix et score en caractères de titre), motif d'ondes")
        # the first part of the lean list (api/listings?v=4, docs/ARCHITECTURE.md §6.2): the URL carries its version
        net = page.evaluate("(() => { const e = performance.getEntriesByType('resource').find(r => /api\\/listings(\\?v=\\d+)?$/.test(r.name)); return e ? [e.encodedBodySize, e.decodedBodySize] : [0, 0]; })()")
        ready_ms = page.evaluate("window.__dataReadyMs")
        check(0 < net[0] < 1_500_000 and (not PERF or ready_ms < 2000), f"{L} premier chargement : liste allégée {net[0] / 1e6:.2f} Mo compressés ({net[1] / 1e6:.1f} Mo décompressés), données prêtes et liste utilisable à {ready_ms} ms")
        n_cards = page.locator("#cards .card").count()
        check(n_cards > 0, f"{L} {n_cards} cartes affichées, {page.evaluate('window.__appart.S.groups.length')} groupes, {page.evaluate('window.__appart.S.listings.length')} annonces")
        pw = page.locator("#cards .card .thumb").first.bounding_box()
        check(pw["width"] >= 400 and pw["height"] >= 280, f"{L} photo de carte {pw['width']:.0f} x {pw['height']:.0f} px")
        # external links really carry the source URL
        bad = page.evaluate("""(() => { const S = window.__appart.S; let bad = 0, links = 0, off = 0;
          for (const c of document.querySelectorAll('#cards .card')) { const g = S.byKey.get(c.dataset.key); const urls = g.members.filter(m => m.url).map(m => m.url);
            const as = [...c.querySelectorAll('a.src')]; links += as.length; off += c.querySelectorAll('.src.disabled').length;
            if (as.length !== urls.length || as.some((a, i) => a.getAttribute('href') !== urls[i] || a.target !== '_blank' || !a.rel.includes('noopener'))) bad++;
            if (c.querySelectorAll('.src').length !== g.members.length) bad++;
            const t = c.querySelector('a.title'); if (t && (t.getAttribute('href') !== urls[0] || t.target !== '_blank' || !t.rel.includes('noopener'))) bad++; }
          return [bad, links, off]; })()""")
        check(bad[0] == 0 and bad[1] > 0, f"{L} « Voir l'annonce » : {bad[1]} liens portent l'URL du site, target=_blank et rel=noopener ; {bad[2]} « lien indisponible » désactivés")
        with ctx.expect_page() as newp:
            page.locator("#cards .card a.src").first.click()
        href = page.locator("#cards .card a.src").first.get_attribute("href")
        check(newp.value.url == href or newp.value.url.startswith(href[:20]) or newp.value.url == "about:blank", f"{L} un clic sur « Voir l'annonce » ouvre un nouvel onglet ({href[:50]})")
        newp.value.close()
        # contribution bar
        segs = page.locator("#cards .card").first.locator(".contrib .seg").count(); n_crit = page.evaluate("import('./static/js/scoring.js').then(m => m.criteriaOf(window.__appart.S.settings).length)")
        page.locator("#cards .card .contrib").first.click()
        n_leg = page.locator("#cards .card .contrib-legend .cl-row").count()
        check(segs in (n_crit, n_crit + 1) and n_leg == n_crit <= 10 and "points" in page.locator("#cards .card .contrib").first.get_attribute("aria-label"),
              f"{L} barre de composition du score : {n_leg} critères, {segs} segments (les petits regroupés en « autres »), légende au clic, texte accessible")
        shot(page, f"desktop-{scheme}-barre-composition")
        page.locator("#cards .card .contrib").first.click()
        # photos: in-place browsing, then the full-screen carousel
        key_ph = page.evaluate("[...document.querySelectorAll('#cards .card')].find(c => window.__appart.S.byKey.get(c.dataset.key).l.photos.length > 2).dataset.key")
        card_ph = page.locator(f'#cards .card[data-key="{key_ph}"]'); card_ph.scroll_into_view_if_needed()
        src0 = card_ph.locator(".thumb img").get_attribute("src")
        card_ph.locator(".thumb").hover(); card_ph.locator(".ph-nav.next").click(); page.wait_for_timeout(400)      # a flat published several times fetches its merged gallery first
        check(card_ph.locator(".thumb img").get_attribute("src") != src0 and card_ph.locator(".count").inner_text().startswith("2 /"), f"{L} flèches sur la photo d'une carte : photo suivante sur place")
        card_ph.locator(".thumb-open").click(); page.wait_for_selector(".gallery-full:not([hidden])"); page.wait_for_timeout(500)
        c0 = page.locator(".gf-count").inner_text()
        page.keyboard.press("ArrowRight"); page.wait_for_timeout(700)
        c1 = page.locator(".gf-count").inner_text()
        page.locator(".gf-thumb").nth(0).click(); page.wait_for_timeout(500)
        check(c0.startswith("2 /") and c1.startswith("3 /") and page.locator(".gf-count").inner_text().startswith("1 /") and page.locator(".gf-thumb").count() > 2,
              f"{L} carrousel plein écran depuis la carte : ouvert sur la photo en cours ({c0}), flèche clavier ({c1}), vignettes, compteur")
        shot(page, f"desktop-{scheme}-carrousel")
        page.keyboard.press("Escape"); page.wait_for_timeout(300)
        check(page.locator(".gallery-full").is_hidden(), f"{L} Échap ferme le carrousel")
        page.evaluate("window.scrollTo(0, 0)")
        # filters: one button opening a sheet, count of active filters (the full scenario is in filters())
        page.locator("#filters-toggle").click(); page.wait_for_timeout(450)
        # six groups since "Nouveautés" (open the first time it exists), and one other open
        check(page.locator("#fsheet").is_visible() and page.locator("#fsheet .f-group").count() == 6 and page.locator("#fsheet .f-group[open]").count() == 2 and page.locator("#fg-news[open], #fsheet .f-group[open]").first.is_visible(),
              f"{L} filtres : un panneau, 6 groupes dont « Nouveautés » et un autre dépliés")
        page.locator("#fg-lieu > summary").click(); page.locator("#fc-list .f-opt").first.click(); page.wait_for_timeout(300)
        check(page.locator("#filters-n").inner_text() == "1" and page.locator("#active-filters .fchip").count() == 1, f"{L} le bouton Filtres compte les filtres actifs")
        shot(page, f"desktop-{scheme}-filtres")
        page.locator("#fsheet-reset").click(); page.locator("#fsheet-close").click(); page.wait_for_timeout(400)
        total = page.evaluate("window.__appart.S.groups.length")
        page.evaluate("for (const id of ['f-cut', 'f-removed', 'f-hide-discarded']) document.getElementById(id).click()"); page.wait_for_timeout(300)
        check(page.evaluate("window.__appart.S.groups.length") == total and page.locator("#headline").inner_text().startswith(f"{total} ".replace("  ", " ")) or str(total) in page.locator("#headline").inner_text().replace(" ", ""),
              f"{L} toutes options cochées : les {total} groupes sont listés")
        page.evaluate("for (const id of ['f-cut', 'f-removed', 'f-hide-discarded']) document.getElementById(id).click()")
        page.locator("#f-text").fill("zzzzqqq"); page.wait_for_timeout(300)
        check(page.locator("#empty").is_visible() and "Aucun appartement ne correspond" in page.locator("#empty").inner_text(), f"{L} recherche sans résultat : état vide explicite")
        page.locator("#empty-undo").click(); page.wait_for_timeout(300)
        check(page.locator("#cards .card").count() > 0 and page.locator("#f-text").input_value() == "", f"{L} état vide : un bouton efface la recherche et la liste revient")
    # scoring panel: a drawer beside the list
    page.locator("#panel-toggle").click(); page.wait_for_timeout(500)
    if full:
        gap = page.evaluate("document.querySelector('#panel').getBoundingClientRect().left - document.querySelector('#cards .card').getBoundingClientRect().right")
        vis = page.evaluate("[...document.querySelectorAll('#panel input[type=number], #panel select, #panel input[type=checkbox]')].filter(e => e.checkVisibility({ visibilityProperty: true })).length")
        n_rng, n_crit, groups = page.locator("#panel input[type=range]:visible").count(), page.evaluate("import('./static/js/scoring.js').then(m => m.criteriaOf(window.__appart.S.settings).length)"), page.locator("#panel .crit-group").all_inner_texts()
        check(gap >= 0 and n_rng == n_crit and groups == ["Trajets", "Logement", "Prix", "Quartier"] and vis == 0, f"{L} tiroir ouvert à côté de la liste (liste visible entière, écart {gap:.0f} px), {n_rng} curseurs en {len(groups)} groupes ({', '.join(groups)}), {vis} autre réglage visible (seuils et réglages avancés repliés)")
    shot(page, f"desktop-{scheme}-reglages-replies")
    if full:
        before = order(page)
        cost0 = page.evaluate("window.__appart.S.settings.weights.cost")     # the default of this household
        drag_slider(page, "#w-cost", 0.5); drag_slider(page, "#w-paris", 0.62)
        page.wait_for_timeout(350)
        deltas = page.locator("#cards .delta:not([hidden])").count()
        shot(page, f"desktop-{scheme}-reclassement", wait=100)
        after = order(page)
        w = page.evaluate("window.__appart.S.settings.weights")
        check(w["cost"] == 0 and w["paris"] == 0 and before != after, f"{L} glisser Coût total et Accès Paris à 0 reclasse la liste ({sum(a != b for a, b in zip(before, after))}/12 positions)")
        check(deltas > 0, f"{L} pastilles de changement de rang affichées sur {deltas} cartes pendant le reclassement")
        check("non enregistrées" in page.locator("#panel-state").inner_text() and page.locator("#save").is_enabled(), f"{L} modifications marquées non enregistrées")
        w0 = page.evaluate("window.__appart.S.settings.weights.drive")
        page.locator("#w-drive").focus(); page.wait_for_timeout(100); page.keyboard.press("ArrowRight"); page.keyboard.press("ArrowRight"); page.wait_for_timeout(150)
        w1 = page.evaluate("window.__appart.S.settings.weights.drive")
        check(w1 == min(w0 + 1, float(page.locator("#w-drive").get_attribute("max") or 99)), f"{L} curseur utilisable au clavier (deux pas de 0,5 : {w0} puis {w1})")
        page.wait_for_timeout(450); after = order(page)
        page.locator("#panel-pin").click(); page.locator("#save").click(); page.wait_for_selector(".toast")
        page.reload(); wait_cards(page); page.wait_for_timeout(400)
        check(page.evaluate("window.__appart.S.settings.weights.cost") == 0 and order(page) == after, f"{L} Enregistrer : réglages retrouvés après rechargement")
        check(page.locator("#panel").evaluate("e => e.classList.contains('open')"), f"{L} Épingler : le tiroir reste ouvert au rechargement (choix mémorisé dans ce navigateur)")
        page.locator("#reset").click(); page.wait_for_timeout(500)
        check(order(page) == before and page.evaluate("window.__appart.S.settings.weights.cost") == cost0, f"{L} Réinitialiser rétablit les valeurs par défaut et l'ordre initial")
        page.locator(".toast button", has_text="Annuler").last.click(); page.wait_for_timeout(400)
        check(page.evaluate("window.__appart.S.settings.weights.cost") == 0, f"{L} Réinitialiser est annulable")
        page.locator("#reset").click(); page.locator("#save").click(); page.wait_for_timeout(400)
    page.locator("#fold-cuts summary").click(); page.locator("#fold-paris summary").click(); page.wait_for_timeout(300)
    page.locator("#fold-paris").scroll_into_view_if_needed()
    shot(page, f"desktop-{scheme}-reglages-deplies")
    if full:
        no_junk(page, "réglages du score dépliés")
    if full:
        bad = page.evaluate("[...document.querySelectorAll('abbr.ac')].filter(a => /[<>]/.test(a.dataset.tip) || a.querySelector('abbr') || a.parentElement.closest('abbr')).length")
        n_abbr = page.locator("abbr.ac").count()
        check(n_abbr > 0 and bad == 0, f"{L} {n_abbr} définitions au survol, aucune avec balisage ou imbriquée")
        page.locator("abbr.ac:visible").first.hover()
        tip = page.locator("#tip").inner_text()
        check(tip and "<" not in tip and "abbr" not in tip, f"{L} infobulle en texte brut : « {tip[:50]}… »")
        # the cuts of the household's formula (scoring.js effective: its destinations, its criteria turned on), each with a switch,
        # on as the formula says; the default formula has 8 on (budget, surface, rooms, furnished, drive, price per m², employer x2)
        n_cuts = page.evaluate("(() => { const c = window.__appart.S.settings.cuts, rows = [...document.querySelectorAll('#fold-cuts .cutrow input[type=checkbox]')]; return [rows.length, rows.filter(e => c[e.id.slice(4, -3)] && c[e.id.slice(4, -3)].on).length]; })()")
        check(page.locator("#fold-cuts input[type=checkbox]:visible").count() == n_cuts[0] >= 10 and page.locator("#fold-cuts input[type=checkbox]:checked").count() == n_cuts[1] >= 6 and page.locator("#p-range").is_visible(), f"{L} dépliés : {n_cuts[1]} seuils actifs et {n_cuts[0] - n_cuts[1]} filtres facultatifs éteints (les valeurs par défaut de scoring.js), avec interrupteur, fourchette pessimiste/optimiste dans les réglages avancés")
        page.locator("#panel-close").click(); page.wait_for_timeout(400)
        check(not page.locator("#panel").evaluate("e => e.classList.contains('open')"), f"{L} le tiroir se ferme (et se désépingle)")
        # favourite star, status chip, undo, rollback
        first = order(page, 1)[0]
        card = page.locator(f'#cards .card[data-key="{first}"]')
        check(card.locator("input.notes, textarea").count() == 0 and card.locator("select").count() == 1 and card.locator(".badge").count() <= 4, f"{L} carte allégée : étoile, statut compact, au plus 4 badges, notes dans le détail")
        card.locator("select").select_option("ecarte"); page.wait_for_timeout(450)
        check(page.locator(f'#cards .card[data-key="{first}"]').count() == 0 and page.locator(".toast", has_text="écartée").count() == 1, f"{L} écarter masque la carte et propose Annuler")
        page.locator(".toast button", has_text="Annuler").last.click(); page.wait_for_timeout(450)
        check(order(page, 1)[0] == first, f"{L} Annuler rétablit l'annonce écartée")
        page.route("**/api/favourite", lambda r: r.abort())
        n_err = len(errors)
        card.locator(".fav").click(); page.wait_for_timeout(500)
        check(card.locator(".fav").get_attribute("aria-pressed") == "false" and page.locator(".toast.err").count() == 1, f"{L} échec d'enregistrement : retour arrière et message d'erreur")
        del errors[n_err:]
        page.unroute("**/api/favourite")
        # favourites page: empty, then filled
        page.locator("#tabbtn-fav").click(); page.wait_for_timeout(300)
        check("Aucun favori" in page.locator("#fav-empty").inner_text() and "étoile" in page.locator("#fav-empty").inner_text(), f"{L} page Favoris vide : explique comment ajouter un favori")
        shot(page, f"desktop-{scheme}-favoris-vide")
        page.locator("#tabbtn-list").click()
        for i in range(3):
            page.locator("#cards .card .fav").nth(i).click()
        page.wait_for_timeout(500)
        check(page.locator("#fav-count").inner_text() == "3", f"{L} navigation : Favoris avec son compteur (3)")
        page.locator("#tabbtn-fav").click(); page.wait_for_timeout(500)
        rows = page.evaluate("[...document.querySelectorAll('.fcard')].map(c => [...c.querySelectorAll('.cmp dt')].map(d => d.textContent).join('|'))")
        check(len(rows) == 3 and len(set(rows)) == 1 and page.locator(".fcard textarea").count() == 3 and page.locator(".fcard select").count() == 3,
              f"{L} page Favoris : 3 fiches côte à côte, mêmes lignes ({rows[0]}), statut et notes visibles")
        page.locator(".fcard textarea").first.fill("Note de test"); page.locator(".fcard .notes-box .btn").first.click()
        page.locator(".fcard select").nth(2).select_option("visite"); page.wait_for_timeout(900)
        check("Note de test" in page.locator(".fcard .thread").first.inner_text() and "Bruno" in page.locator(".fcard .thread").first.inner_text(), f"{L} note ajoutée au fil commun, signée du profil (Bruno) et datée")
        no_junk(page, "favoris")
        pick(page, "#fav-sort", "status"); page.wait_for_timeout(500)
        check(page.locator(".fcard select").first.input_value() == "visite", f"{L} Favoris triables par statut de suivi")
        pick(page, "#fav-sort", "score")
        shot(page, f"desktop-{scheme}-favoris")
        check(overflow(page) <= 0, f"{L} favoris : pas de défilement horizontal")
        page.goto(base); wait_cards(page)
    # detail: one column, in reading order, in the side sheet
    open_detail(page)
    shot(page, f"desktop-{scheme}-detail-haut", wait=900)
    if full:
        heads = page.evaluate("[...document.querySelectorAll('#sheet .details section')].map(s => s.classList.contains('gallery') ? 'Photos' : s.querySelector('h3').textContent)")
        expected = ["Photos", "Description", "L'essentiel", "Coût, surface et agencement", "Détail du score", "Trajets", "Le quartier", "Historique du loyer", "Annonce d'origine", "Suivi et notes"]
        cols = page.evaluate("new Set([...document.querySelectorAll('#sheet .details section')].map(s => Math.round(s.getBoundingClientRect().left))).size")
        width = page.locator("#sheet .sheet-col").bounding_box()["width"]
        check(heads == expected and cols == 1 and width <= 760, f"{L} détail en une colonne de {width:.0f} px, dans l'ordre : {', '.join(heads)}")
        n_tr, n_crit = page.locator("#sheet .details table:not(.cost-table)").first.locator("tbody tr").count(), page.evaluate("import('./static/js/scoring.js').then(m => m.criteriaOf(window.__appart.S.settings).length)")
        check(n_tr == n_crit <= 10, f"{L} détail du score : {n_tr} lignes (critère, valeur, note, poids, points)")
        desc_html = page.evaluate("document.querySelector('#sheet .desc').innerHTML")
        check("<script" not in desc_html and "<b>" not in desc_html, f"{L} description insérée en texte, jamais en HTML")
        check("Note de test" in page.locator("#sheet .thread").inner_text(), f"{L} note saisie dans les Favoris retrouvée dans le détail après rechargement")
        no_junk(page, "détail")
        check(page.evaluate("[...document.querySelectorAll('#sheet a.src')].every(a => a.target === '_blank' && a.rel.includes('noopener') && /^https?:/.test(a.getAttribute('href')))") and page.locator("#sheet .src").count() >= 2,
              f"{L} détail : boutons « Voir l'annonce » par site, nouvel onglet, rel=noopener")
        page.locator("#sheet .photos .ph").first.click(); page.wait_for_selector(".gallery-full:not([hidden])")
        check(page.locator(".gf-slide").count() >= 1, f"{L} les photos du détail ouvrent le même carrousel")
        page.keyboard.press("Escape"); page.wait_for_timeout(300)
        check(page.locator("#sheet").is_visible(), f"{L} Échap ferme le carrousel sans fermer la fiche")
        check(page.evaluate("[...document.querySelectorAll('img')].every(i => i.hasAttribute('alt'))"), f"{L} toutes les images ont un attribut alt")
    try:
        page.locator("#sheet .mini-map").scroll_into_view_if_needed()
        page.wait_for_selector("#sheet .mini-map[data-ready]", timeout=30000); page.wait_for_timeout(1200)
        if full:
            check(len(page.locator("#sheet .mini-cap").inner_text()) > 10, f"{L} mini-carte de l'annonce avec ses zones : « {page.locator('#sheet .mini-cap').inner_text()[:70]} »")
    except Exception as e:  # noqa: BLE001
        check(False, f"{L} mini-carte : {type(e).__name__} {str(e)[:120]}")
    mini_map(page, L, 1); mini_map(page, L, 2)
    page.locator("#sheet .details section").nth(3).scroll_into_view_if_needed()
    shot(page, f"desktop-{scheme}-detail-bas")
    check(overflow(page) <= 0, f"{L} détail : pas de défilement horizontal")
    page.keyboard.press("Escape"); page.wait_for_timeout(400)
    if full:
        check(not page.locator("#sheet").is_visible(), f"{L} Échap ferme la fiche")
    # map
    page.locator("#tabbtn-map").click()
    try:
        wait_map(page)
        layers = page.evaluate("['walk-fill','drive-fill','drive-case','drive-line','drive-label','stations','rail','listings','listings-num','blur-fill'].filter(l => window.__appartMap.getLayer(l))")
        n_pts = page.evaluate("window.__appart.map.bubbles().reduce((a, b) => a + b.count, 0)")
        key = page.evaluate(BEST_ALONE)
        if full:
            # walking halos only when the data has walk zones (the demo base has none: no walk-fill layer, no source either)
            walk = page.evaluate("!!window.__appartMap.getSource('walk')")
            check(len(layers) == (10 if walk else 9), f"{L} carte : {', '.join(layers)}{'' if walk else ' (pas de zones de marche dans ces données)'}")
            check(n_pts > 0, f"{L} {n_pts} annonces sur la carte, en {page.evaluate('window.__appart.map.bubbles().length')} bulles")
            fill = page.evaluate("window.__appartMap.getPaintProperty('drive-fill', 'fill-opacity')")
            check(fill[-1] <= 0.06 and (not walk or page.evaluate("window.__appartMap.getPaintProperty('walk-fill', 'fill-opacity')") <= 0.12), f"{L} zones : lignes de niveau étiquetées, aplat très léger ({fill[-1]}), halos de marche discrets")
        shot(page, f"desktop-{scheme}-carte-zones", wait=1200)
        if full:
            box = page.locator("#map").bounding_box()
            found = ""
            for fx, fy in ((0.62, 0.5), (0.7, 0.3), (0.8, 0.7), (0.55, 0.8), (0.9, 0.5)):
                page.mouse.move(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy); page.wait_for_timeout(250)
                if page.locator("#map-zone").is_visible():
                    found = page.locator("#map-zone").inner_text(); break
            check(("en voiture du travail" in found or "en voiture vers Travail" in found) and "estimé" in found, f"{L} survol d'une zone : « {found[:90]} »")
            shot(page, f"desktop-{scheme}-carte-zone-survolee", wait=200)
        page.locator(f'.mini[data-key="{key}"]').hover(); page.wait_for_timeout(200)
        if full:
            check(page.evaluate(f"window.__appartMap.getFeatureState({{source: 'listings', id: window.__appart.map.featureOf({json.dumps(key)})}}).hover") is True, f"{L} survol d'une ligne de la liste : sa bulle (ou celle qui la regroupe) mise en avant")
        page.locator(f'.mini[data-key="{key}"]').click(); page.wait_for_timeout(900)
        page.evaluate(ZOOM_ON, key); wait_map(page)                         # close enough for the flat to have its own bubble
        pos = page.evaluate(f"window.__appart.map.project({json.dumps(key)})")
        page.mouse.move(pos["x"], pos["y"]); page.wait_for_timeout(200)
        if full:
            check(page.locator(f'.mini[data-key="{key}"]').evaluate("e => e.classList.contains('hl')"), f"{L} survol d'un marqueur : ligne de la liste mise en avant")
            page.locator("#map-peek .btn.ghost").click()
            page.mouse.click(pos["x"], pos["y"]); page.wait_for_timeout(400)
            check(page.locator("#map-peek").is_visible(), f"{L} clic sur un marqueur : aperçu de l'annonce")
        shot(page, f"desktop-{scheme}-carte")
        if full:
            no_junk(page, "carte")
            page.locator("#peek-open").click(); page.wait_for_selector("#sheet .sheet-col"); page.wait_for_timeout(300)
            page.keyboard.press("Escape"); page.wait_for_timeout(400)
            page.locator("#layer-drive").uncheck(); page.wait_for_timeout(200)
            check(page.evaluate("window.__appartMap.getLayoutProperty('drive-line', 'visibility')") == "none", f"{L} case « temps en voiture » masque le calque")
            page.locator("#layer-drive").check()
            page.locator("#panel-toggle").click(); page.wait_for_timeout(450)
            shot(page, f"desktop-{scheme}-carte-reglages")
            page.locator("#panel-toggle").click()
    except Exception as e:  # noqa: BLE001
        check(False, f"{L} carte : {type(e).__name__} {str(e)[:200]}")
        shot(page, f"desktop-{scheme}-carte-erreur")
    check(overflow(page) <= 0, f"{L} carte : pas de défilement horizontal")
    page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile"); page.wait_for_timeout(500)
    shot(page, f"desktop-{scheme}-marche")
    check(overflow(page) <= 0, f"{L} marché : pas de défilement horizontal")
    if full:
        page.locator("#tabbtn-market").focus(); page.keyboard.press("ArrowLeft")
        check(page.locator("#tabbtn-map").get_attribute("aria-selected") == "true", f"{L} onglets utilisables au clavier (flèches)")
        page.locator("#fresh").click(); page.wait_for_timeout(200)
        txt = page.locator("#fresh-text").inner_text()
        check(page.locator("#fresh-pop .fr-row").count() >= 1 and ("à jour" in txt or "collecte" in txt), f"{L} fraîcheur compacte « {txt} », détail par site dans un panneau ({page.locator('#fresh-pop .fr-row').count()} sites)")
        feeds = page.locator("#fresh-pop .fr-feed")
        check(feeds.count() == 2 and "Leboncoin" in feeds.nth(0).inner_text() and "SeLoger" in feeds.nth(1).inner_text() and all("dernière alerte mail" in feeds.nth(i).inner_text() and "dernière capture" in feeds.nth(i).inner_text() for i in range(2))
              and "alertes e-mail" in page.locator("#fr-feeds").inner_text(), f"{L} fraîcheur : lignes Leboncoin et SeLoger (alertes e-mail et extension), dernière alerte et dernière capture (« {feeds.nth(1).inner_text().splitlines()[-1][:70]} »)")
        ext = page.locator("#fresh-pop #ext-link")
        check(ext.is_visible() and ext.inner_text() == "Installer l'extension Chrome" and ext.get_attribute("href") == "static/ext/index.html" and page.request.get(base + "static/ext/index.html").status == 200,
              f"{L} fraîcheur : bouton « Installer l'extension Chrome » vers static/ext/index.html (lien relatif, page servie)")
        shot(page, f"desktop-{scheme}-fraicheur", wait=150)
        no_junk(page, "marché et panneau des sources")
        page.keyboard.press("Escape")
    check(not errors, f"{L} aucune erreur console ni requête en échec" + (": " + " | ".join(errors[:4]) if errors else ""))
    ctx.close()


def mobile(browser, base, scheme, label, full=True):
    ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme=scheme, user_agent=PHONE_UA)
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    L = f"[{label} {scheme} 390]"
    page.goto(base)
    if full:
        page.wait_for_timeout(700); page.screenshot(path=str(SHOTS / "mobile-chargement.png"))
    wait_cards(page)
    shot(page, f"mobile-{scheme}-liste")
    check(overflow(page) <= 0, f"{L} liste : pas de défilement horizontal")
    if full:
        n_controls = page.evaluate(CONTROLS)
        check(n_controls <= 22, f"{L} écran par défaut : {n_controls} contrôles visibles (12 avant, comptés sur l'ancienne capture ; en plus : destinations Favoris et Questions, flèches photo, lien du titre, barre de composition)")
        nav = page.locator(".tabs").bounding_box()
        check(nav["y"] > 700 and page.locator(".tabs button").count() == 5 and page.locator("#logo svg").is_visible(), f"{L} barre de navigation en bas (5 destinations), logo en haut")
        small = page.evaluate("""[...document.querySelectorAll('button, select, input, summary, a.btn, a.title')].filter(e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
            return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.opacity !== '0' && r.height < 43.5 && !e.closest('.chip') && !e.closest('#panel') && !e.closest('#sheet') && !e.classList.contains('contrib') && !e.classList.contains('title'); })
            .map(e => e.tagName + '#' + e.id + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().width) + 'x' + Math.round(e.getBoundingClientRect().height)).slice(0, 8)""")
        check(not small, f"{L} cibles tactiles de la liste >= 44 px" + (": " + "; ".join(small) if small else ""))
        # swipe on a card photo, then tap opens the carousel, swipe inside it
        key_ph = page.evaluate("[...document.querySelectorAll('#cards .card')].find(c => window.__appart.S.byKey.get(c.dataset.key).l.photos.length > 2).dataset.key")
        th = page.locator(f'#cards .card[data-key="{key_ph}"] .thumb'); th.scroll_into_view_if_needed(); page.wait_for_timeout(300)
        b = th.bounding_box()
        touch_drag(page, b["x"] + b["width"] * 0.8, b["y"] + b["height"] * 0.3, b["x"] + b["width"] * 0.2, b["y"] + b["height"] * 0.3); page.wait_for_timeout(500)
        check(th.locator(".count").inner_text().startswith("2 /"), f"{L} balayage sur la photo d'une carte : photo suivante")
        page.touchscreen.tap(b["x"] + b["width"] * 0.5, b["y"] + b["height"] * 0.3); page.wait_for_selector(".gallery-full:not([hidden])"); page.wait_for_timeout(500)
        touch_drag(page, 320, 400, 60, 400); page.wait_for_timeout(900)
        check(page.locator(".gf-count").inner_text().startswith("3 /"), f"{L} carrousel plein écran : balayage vers la photo suivante ({page.locator('.gf-count').inner_text()})")
        shot(page, f"mobile-{scheme}-carrousel", wait=200)
        page.locator(".gf-close").tap(); page.wait_for_timeout(300)
        page.evaluate("window.scrollTo(0, 0)")
    # scoring panel as a bottom sheet, slider dragged by touch
    page.locator("#panel-toggle").tap(); page.wait_for_timeout(450)
    shot(page, f"mobile-{scheme}-reglages-replies")
    before = order(page, 8)
    for sel, frac in (("#w-cost", 0.5), ("#w-paris", 0.62)):
        page.locator(sel).evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(250)
        box = page.locator(sel).bounding_box()
        touch_drag(page, box["x"] + box["width"] * frac, box["y"] + box["height"] / 2, box["x"] + 2, box["y"] + box["height"] / 2)
    page.wait_for_timeout(500)
    if full:
        w = page.evaluate("window.__appart.S.settings.weights")
        check(w["cost"] == 0 and w["paris"] == 0 and order(page, 8) != before, f"{L} curseurs glissés au doigt : poids à 0 et liste reclassée derrière la feuille (coût {w['cost']}, Paris {w['paris']})")
        top_card = page.locator("#cards .card").first.bounding_box(); panel_top = page.locator("#panel").bounding_box()["y"]
        check(top_card["y"] < panel_top - 60, f"{L} la liste reste visible au-dessus de la feuille des réglages")
        small = page.evaluate("""[...document.querySelectorAll('#panel button, #panel select, #panel input, #panel summary')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.height < 43.5 && e.type !== 'checkbox' && !e.closest('details.adv'); }).map(e => (e.id || e.textContent.slice(0, 20)) + ' ' + Math.round(e.getBoundingClientRect().height)).slice(0, 6)""")
        check(not small, f"{L} cibles tactiles du panneau >= 44 px" + (": " + "; ".join(small) if small else ""))
        g = page.locator("#panel .grab").bounding_box()
        touch_drag(page, g["x"] + g["width"] / 2, g["y"] + 12, g["x"] + g["width"] / 2, g["y"] + 260); page.wait_for_timeout(450)
        check(not page.locator("#panel").evaluate("e => e.classList.contains('open')"), f"{L} la feuille des réglages se ferme en la faisant glisser vers le bas")
        page.locator("#panel-toggle").tap(); page.wait_for_timeout(350)
    page.locator("#reset").tap(); page.wait_for_timeout(300)
    page.locator("#panel-close").tap(); page.wait_for_timeout(400)
    if full:
        check(not page.locator("#panel").evaluate("e => e.classList.contains('open')"), f"{L} la feuille des réglages se ferme par son bouton")
    # detail as a bottom sheet
    page.evaluate("window.scrollTo(0, 0)")
    open_detail(page, tap=True)
    shot(page, f"mobile-{scheme}-detail-haut", wait=700)
    if full:
        check(page.locator("#sheet .details table tbody tr").count() >= 10 and page.locator("#sheet a.src, #sheet .src.disabled").count() >= 2, f"{L} fiche en feuille basse : détail du score et boutons vers l'annonce d'origine")
        n_ph = page.locator("#sheet .photos .ph").count()
        if n_ph > 1:
            b = page.locator("#sheet .photos").bounding_box()
            touch_drag(page, b["x"] + b["width"] * 0.8, b["y"] + 100, b["x"] + 30, b["y"] + 100); page.wait_for_timeout(700)
            check(page.locator("#sheet .photos").evaluate("e => e.scrollLeft") > 50, f"{L} photos du détail défilables au doigt ({n_ph} photos)")
        check(overflow(page) <= 0, f"{L} fiche : pas de défilement horizontal")
    try:
        page.locator("#sheet .mini-map").scroll_into_view_if_needed(); page.wait_for_selector("#sheet .mini-map[data-ready]", timeout=30000)
    except Exception:  # noqa: BLE001
        pass
    mini_map(page, L, 1, tap=True); mini_map(page, L, 2, tap=True)
    page.locator("#sheet .details section").nth(3).scroll_into_view_if_needed()
    shot(page, f"mobile-{scheme}-detail-bas", wait=1200)
    if full:
        page.locator("#sheet-body").evaluate("e => e.scrollTo(0, 0)")
        g = page.locator("#sheet-grab").bounding_box()
        touch_drag(page, g["x"] + g["width"] / 2, g["y"] + 12, g["x"] + g["width"] / 2, g["y"] + 300); page.wait_for_timeout(500)
        check(not page.locator("#sheet").is_visible(), f"{L} la fiche se ferme en glissant vers le bas")
        open_detail(page, tap=True)
    page.locator("#sheet-close").tap(); page.wait_for_timeout(450)
    if full:
        check(not page.locator("#sheet").is_visible(), f"{L} la fiche se ferme par son bouton")
        # favourites
        clear_favs(page)
        for i in range(2):
            page.locator("#cards .card .fav").nth(i).scroll_into_view_if_needed(); page.locator("#cards .card .fav").nth(i).tap()
        page.wait_for_timeout(400)
        page.locator("#tabbtn-fav").tap(); page.wait_for_timeout(500)
        check(page.locator(".fcard").count() == 2 and page.locator("#fav-count").inner_text() == "2", f"{L} page Favoris : 2 fiches, compteur dans la navigation")
        shot(page, f"mobile-{scheme}-favoris")
        check(overflow(page) <= 0, f"{L} favoris : pas de défilement horizontal")
    # map
    page.locator("#tabbtn-map").tap()
    try:
        wait_map(page)
        key = page.evaluate(BEST_ALONE)
        shot(page, f"mobile-{scheme}-carte-zones", wait=1200)
        page.evaluate(f"window.__appartMap.jumpTo({{center: [window.__appart.S.byKey.get({json.dumps(key)}).l.lon, window.__appart.S.byKey.get({json.dumps(key)}).l.lat + 0.004], zoom: 12.6}})")
        wait_map(page)
        if full:
            box = page.locator("#map").bounding_box()
            # a point inside a zone with no flat within a finger's reach (a tap near a flat opens the flat, not the zone)
            pt = page.evaluate("""([w, h]) => { const m = window.__appartMap;
              for (const fy of [0.45, 0.3, 0.6, 0.2, 0.7]) for (const fx of [0.85, 0.7, 0.55, 0.4, 0.25]) { const x = w * fx, y = h * fy;
                if (m.queryRenderedFeatures([[x - 26, y - 26], [x + 26, y + 26]], { layers: ['listings'] }).length) continue;
                if (m.queryRenderedFeatures([x, y]).some(f => /^(drive|walk)-fill$/.test(f.layer.id))) return [fx, fy]; }
              return [0.85, 0.45]; }""", [box["width"], box["height"]])
            page.touchscreen.tap(box["x"] + box["width"] * pt[0], box["y"] + box["height"] * pt[1]); page.wait_for_timeout(400)
            ztxt = page.locator("#map-zone").inner_text() if page.locator("#map-zone").is_visible() else ""
            check("min" in ztxt, f"{L} toucher une zone dit ce qu'elle est : « {ztxt[:80]} »")
        page.evaluate(ZOOM_ON, key); wait_map(page)
        pos = page.evaluate(f"window.__appart.map.project({json.dumps(key)})")
        page.touchscreen.tap(pos["x"], pos["y"]); page.wait_for_timeout(600)
        if full:
            check(page.locator("#map-peek").is_visible(), f"{L} toucher un marqueur ouvre la carte d'aperçu")
        shot(page, f"mobile-{scheme}-carte")
        if full:
            page.locator("#map-layers summary").tap(); page.wait_for_timeout(300)
            shot(page, f"mobile-{scheme}-carte-legende")
            page.locator("#map-layers summary").tap()
            page.locator("#peek-open").tap(); page.wait_for_selector("#sheet .sheet-col"); page.wait_for_timeout(400)
            check(page.locator("#sheet .sheet-head").is_visible(), f"{L} l'aperçu ouvre la fiche complète")
            page.locator("#sheet-close").tap(); page.wait_for_timeout(400)
    except Exception as e:  # noqa: BLE001
        check(False, f"{L} carte : {type(e).__name__} {str(e)[:200]}")
        shot(page, f"mobile-{scheme}-carte-erreur")
    check(overflow(page) <= 0, f"{L} carte : pas de défilement horizontal")
    page.locator("#tabbtn-market").tap(); page.wait_for_selector("#market .tile"); page.wait_for_timeout(500)
    shot(page, f"mobile-{scheme}-marche")
    check(overflow(page) <= 0, f"{L} marché : pas de défilement horizontal")
    check(not errors, f"{L} aucune erreur console ni requête en échec" + (": " + " | ".join(errors[:4]) if errors else ""))
    ctx.close()


CARD_LAYOUT = """(() => { const bad = []; let n = 0, nophoto = 0, portrait = 0;
  for (const c of document.querySelectorAll('#cards .card')) { n++;
    const t = c.querySelector('.thumb').getBoundingClientRect(), b = c.querySelector('.body').getBoundingClientRect(), k = c.getBoundingClientRect(), id = c.dataset.key;
    const img = c.querySelector('.thumb img'); if (!img) nophoto++; else if (img.naturalHeight > img.naturalWidth) portrait++;
    const ix = Math.min(t.right, b.right) - Math.max(t.left, b.left), iy = Math.min(t.bottom, b.bottom) - Math.max(t.top, b.top);
    if (ix > 1 && iy > 1) bad.push(id + ' texte sous la photo ' + Math.round(ix) + 'x' + Math.round(iy));
    if (t.left < k.left - 1 || t.right > k.right + 1 || b.right > k.right + 1 || t.width < 100 || t.height < 100) bad.push(id + ' boîte hors carte');
    if (img) { const th = c.querySelector('.thumb'); if (Math.abs(img.offsetWidth - th.clientWidth) > 2 || Math.abs(img.offsetHeight - th.clientHeight) > 2 || getComputedStyle(img).objectFit !== 'cover' || getComputedStyle(th).overflow !== 'hidden') bad.push(id + ' image hors de sa boîte'); }
    for (const e of c.querySelectorAll('.body > *, .body .badge, .body .btn, .body .price, .body .facts-line > *, .body .transit > *')) {
      if (e.hidden) continue; const r = e.getBoundingClientRect(); if (!r.width) continue;
      if (r.left < b.left - 1 || r.right > b.right + 1) bad.push(id + ' déborde: ' + (e.className || e.tagName) + ' ' + Math.round(r.left - b.left) + '..' + Math.round(r.right - b.right));
      else if (e.scrollWidth > e.clientWidth + 1 && !e.classList.contains('title') && getComputedStyle(e).overflow !== 'visible') bad.push(id + ' coupé: ' + e.className); } }
  return { n, nophoto, portrait, bad: bad.slice(0, 6), nbad: bad.length }; })()"""


# the lines of the score once the first household's tastes were removed (the seed household's destinations are drive and paris)
BASE_LINES = ("drive", "paris", "cost", "surface", "parking", "outdoor", "capped", "safety", "supermarket", "pharmacy")
# words of the first household's tastes, now removed: no card may show them
TASTE_WORDS = re.compile(r"\b(esth.tique|utiles?|bureau|chats?)\b", re.I)


def card_layout(browser, base):
    """No card text under its photo, nothing outside its box or clipped: 4 widths, scoring drawer closed and open."""
    for width in (1400, 1024, 768, 390):
        ctx = new_ctx(browser, viewport={"width": width, "height": 900}, is_mobile=width < 500, has_touch=width < 500)
        page = ctx.new_page(); page.goto(base); wait_cards(page)
        page.evaluate("document.querySelector('#f-cut').click(); document.querySelector('#f-removed').click()")
        for _ in range(3):
            if page.locator("#more-btn").is_visible():
                page.locator("#more-btn").click(); page.wait_for_timeout(200)
        for state in ("fermé", "ouvert"):
            if state == "ouvert":
                page.evaluate("document.querySelector('#panel-toggle').click()"); page.wait_for_timeout(500)
            page.evaluate("document.querySelectorAll('#cards .thumb img').forEach(i => { i.loading = 'eager'; })"); page.wait_for_timeout(1500)
            r = page.evaluate(CARD_LAYOUT)
            check(r["nbad"] == 0 and r["n"] > 20 and overflow(page) <= 0, f"[cartes {width} px, tiroir {state}] {r['n']} cartes ({r['nophoto']} sans photo, {r['portrait']} photos en hauteur) : aucun texte sous la photo, rien hors boîte ni coupé" + (": " + " | ".join(r["bad"]) if r["bad"] else ""))
            if state == "fermé":
                taste = [t for t in page.locator("#cards .card").all_inner_texts() if TASTE_WORDS.search(t)]
                check(not taste, f"[cartes {width} px] aucune carte ne parle des goûts du premier foyer (lot K : apparence, surface corrigée, bureau, chats)" + (": " + " | ".join(TASTE_WORDS.search(t).group(0) for t in taste[:5]) if taste else ""))
            if state == "ouvert" or width in (1024, 768):
                page.evaluate("window.scrollTo(0, 0)"); shot(page, f"cartes-{width}-tiroir-{'ouvert' if state == 'ouvert' else 'ferme'}", wait=200)
        ctx.close()



LEAN_STATE = """(() => { const S = window.__appart.S, note = document.getElementById('rest-note'), cut = document.getElementById('show-cut'), first = document.querySelector('#cards .card');
  return { pending: S.pending, groups: S.groups.length, listings: S.listings.length, note: note ? note.textContent : null, cut: cut ? cut.textContent : null, head: document.getElementById('headline').textContent,
    line: Math.round(document.getElementById('summary').getBoundingClientRect().height), top: first ? Math.round(first.getBoundingClientRect().top) : null,
    cards: [...document.querySelectorAll('#cards .card')].map(c => c.dataset.key), shown: document.querySelectorAll('#cards .card').length }; })()"""


def lean_list(browser, base):
    """The first payload of the list and what it leaves for later (dash/adapter.py "lean list", store.js): the second
    part of the listings arrives after the first paint without moving it, a card fetches its other photos at the
    first use of its carousel, and the page still works with a server that answers with every listing in full."""
    def get(path):
        req = urllib.request.Request(base + path, headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return len(raw), json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)
    size, first = get("api/listings?v=4")
    size_all, legacy = get("api/listings")
    n, total = len(first["listings"]), len(legacy["listings"])
    check(first.get("v") == 4 and size < 1_000_000 and size < size_all and n <= total and all(len(l["photos"]) <= 3 and "key" not in l for l in first["listings"]),
          f"[liste allégée] premier envoi : {n} annonces sur {total}, {size / 1e6:.2f} Mo compressé ({size / max(1, n):.0f} o par annonce ; liste complète d'avant : {size_all / 1e6:.2f} Mo), 3 photos au plus par annonce")
    late = (first.get("rest") or {}).get("count") or 0
    for width in (1400, 390):
        L = f"[liste allégée {width} px]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 900}, is_mobile=width < 500, has_touch=width < 500)
        page = ctx.new_page(); errors = []; watch(page, errors); reqs = []
        page.on("request", lambda r: reqs.append(r.url[len(base):]) if r.url.startswith(base + "api/listing") else None)
        held = []                           # the second part held back: the page as it is right after its first paint
        page.route(re.compile(r"/api/listings\?v=\d+&part=rest"), lambda route: held.append(route))
        page.goto(base); wait_cards(page, whole=False)
        a = page.evaluate(LEAN_STATE)
        if late:
            check(a["pending"] == "loading" and a["note"] == "Chargement du reste des annonces…" and a["cut"] is None and a["shown"] > 0 and a["listings"] == n,
                  f"{L} premier affichage sans attendre le reste : {a['shown']} cartes, « {a['head']} », et la ligne dit « {a['note']} » à la place du compte des exclues")
        for _ in range(50):
            if held or not late:
                break
            page.wait_for_timeout(100)
        for route in held:
            route.continue_()
        page.unroute(re.compile(r"/api/listings\?v=\d+&part=rest"))
        page.wait_for_function("window.__appart.S.pending === null", timeout=20000); page.wait_for_timeout(300)
        b = page.evaluate(LEAN_STATE)
        check(b["listings"] == total and b["note"] is None and b["head"] == a["head"] and b["cards"] == a["cards"] and b["top"] == a["top"] and (b["line"] == a["line"] or page.locator("#gone-line").is_visible()) and (not late or b["groups"] > a["groups"]),
              f"{L} le reste arrive ({b['listings'] - a['listings']} annonces, {b['groups'] - a['groups']} logements) : même titre, mêmes cartes à la même place (haut de la 1re : {a['top']} → {b['top']} px, ligne de résumé {a['line']} → {b['line']} px{', la ligne des annonces retirées arrive avec le reste' if b['line'] != a['line'] else ''})"
              + (f", puis « {b['cut']} »" if b["cut"] else ""))
        check([u.split("&tag=")[0] for u in reqs if u.startswith("api/listings")] == ["api/listings?v=4"] + (["api/listings?v=4&part=rest"] if late else []),
              f"{L} deux requêtes pour la liste, pas plus : {', '.join(u[:60] for u in reqs if u.startswith('api/listings'))}")
        # a card whose listing has more photos than the list carries
        info = page.evaluate("""(() => { const g = [...document.querySelectorAll('#cards .card')].map(c => window.__appart.S.byKey.get(c.dataset.key)).find(g => g.l.photos_rest > 0 && !g.l.photos_more && g.l.photos.length > 1);
          return g ? { key: g.key, n: g.l.photo_count, have: g.l.photos.length, members: g.members.length } : null; })()""")
        if not info:
            check(True, f"{L} aucune carte affichée n'a plus de photos que la liste n'en porte (rien à vérifier ici)")
        else:
            card = page.locator(f'#cards .card[data-key="{info["key"]}"]'); card.scroll_into_view_if_needed(); page.wait_for_timeout(200)
            box = lambda: card.locator(".thumb").evaluate("e => { const r = e.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")      # noqa: E731
            size0, count0, before = box(), card.locator(".count").inner_text(), len([u for u in reqs if u.startswith("api/listing?")])
            nxt, texts = card.locator(".ph-nav.next"), []
            for _ in range(info["have"]):
                nxt.evaluate("b => b.click()"); page.wait_for_timeout(120); texts.append(card.locator(".count").inner_text())
            page.wait_for_function("k => !document.querySelector(`#cards .card[data-key=\"${k}\"] .thumb`).classList.contains('is-loading')", arg=info["key"], timeout=10000); page.wait_for_timeout(300)
            texts.append(card.locator(".count").inner_text())
            asked = len([u for u in reqs if u.startswith("api/listing?")]) - before
            check(count0 == f"1 / {info['n']}" and texts[:info["have"] - 1] == [f"{i} / {info['n']}" for i in range(2, info["have"] + 1)] and texts[-1] == f"{info['have'] + 1} / {info['n']}"
                  and 1 <= asked <= info["members"] and box() == size0,
                  f"{L} carrousel d'une carte à {info['n']} photos dont {info['have']} dans la liste : compteur « {count0} » dès le départ, puis {', '.join(texts)} ; le reste est demandé une fois ({asked} requête(s) de détail), la vignette ne change pas de taille")
            for _ in range(2):
                nxt.evaluate("b => b.click()"); page.wait_for_timeout(100)
            more = len([u for u in reqs if u.startswith("api/listing?")]) - before
            card.locator(".thumb-open").evaluate("b => b.click()"); page.wait_for_timeout(500)
            check(more == asked and page.locator(".gf-slide").count() == info["n"], f"{L} suite du carrousel sans nouvelle requête, et la visionneuse montre les {info['n']} photos")
            page.keyboard.press("Escape"); page.wait_for_timeout(200)
        check(not _own(errors), f"{L} aucune erreur de console" + (": " + " | ".join(_own(errors)[:3]) if _own(errors) else ""))
        ctx.close()
    # a server that does not know the lean list (not restarted yet): it ignores v and answers with every listing in full
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors = []; watch(page, errors); reqs = []
    page.on("request", lambda r: reqs.append(r.url[len(base):]) if r.url.startswith(base + "api/listings") else None)
    body = json.dumps(legacy, ensure_ascii=False)
    page.route(re.compile(r"/api/listings\?v=\d+"), lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    page.goto(base); wait_cards(page); page.wait_for_timeout(500)
    c = page.evaluate(LEAN_STATE)
    check(c["pending"] is None and c["listings"] == total and c["shown"] > 0 and c["note"] is None and reqs == ["api/listings?v=4"] and not _own(errors),
          f"[liste allégée] serveur d'avant (il ignore v et envoie tout) : la page marche, {c['listings']} annonces d'un coup, « {c['head']} », aucune seconde requête" + (": " + " | ".join(_own(errors)[:3]) if _own(errors) else ""))
    ctx.close()


def people(browser, base):
    """Two members, each in their own browser: personal favourites, share and short links, addressable detail."""
    L = "[membres]"
    # Chloé: the session says who she is (no "who are you?"); she stars two flats
    ctx = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    clear_favs(page)
    check(page.locator("#ask:not([hidden])").count() == 0 and page.locator("#account-name").inner_text() == "Chloé" and page.locator("#account-ini").inner_text() == "C",
          f"{L} pas de « Qui êtes-vous ? » : la session dit qui est là, nom et initiale dans l'en-tête (C, Chloé)")
    keys = order(page, 4)
    for k in keys[:2]:
        page.locator(f'#cards .card[data-key="{k}"] .fav').click()
    page.wait_for_timeout(400)
    check(not _own(errors), f"{L} Chloé : aucune erreur" + (": " + " | ".join(_own(errors)[:3]) if _own(errors) else ""))
    ctx.close()
    # Bruno, in his own browser
    ctx = new_ctx(browser, profile="p2", viewport={"width": 1400, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    card = lambda k: page.locator(f'#cards .card[data-key="{k}"]')      # noqa: E731
    check(page.locator("#account-name").inner_text() == "Bruno" and page.locator("#fav-count").is_hidden() and page.locator("#cards .card .fav[aria-pressed=true]").count() == 0,
          f"{L} Bruno n'a pas les favoris de Chloé")
    check(card(keys[0]).locator(".who .ini").inner_text() == "C", f"{L} pastille d'initiale sur la carte : favori de Chloé visible par Bruno")
    for k in keys[1:3]:
        card(k).locator(".fav").click()
    page.wait_for_timeout(400)
    both = card(keys[1]).locator(".who .ini").all_inner_texts()
    check(sorted(both) == ["B", "C"] and page.locator("#fav-count").inner_text() == "2", f"{L} annonce étoilée par les deux : initiales {both}, compteur de Bruno à 2")
    page.locator("#tabbtn-fav").click(); page.wait_for_timeout(400)
    labels = page.locator("#fav-who button").all_inner_texts()
    mine = page.locator(".fcard").count()
    page.locator("#fav-member-p1").click(); page.wait_for_timeout(300); other = page.evaluate("[...document.querySelectorAll('.fcard')].map(c => c.dataset.key)")
    shot(page, "desktop-light-favoris-de-chloe", wait=200)
    page.locator("#fav-all").click(); page.wait_for_timeout(300); common = page.locator(".fcard").count(); hl = page.locator(".fcard.both").count()
    shot(page, "desktop-light-favoris-en-commun", wait=200)
    check(labels == ["Les miens (2)", "Ceux de Chloé (2)", "En commun (1)"] and mine == 2 and len(other) == 2 and common == 1 and hl == 1,
          f"{L} Favoris : {labels}, l'annonce commune est mise en avant")
    no_junk(page, "favoris des deux membres")
    saved = page.evaluate("fetch('api/state').then(r => r.json())")["states"]
    n_c = sum(1 for v in saved.values() if "p1" in v["favs"]); n_t = sum(1 for v in saved.values() if "p2" in v["favs"])
    check(n_c >= 2 and n_t >= 2, f"{L} favoris enregistrés par membre côté serveur (Chloé {n_c} lignes, Bruno {n_t} lignes)")
    # rename: "Mon compte", in the account menu
    page.locator("#account-btn").click(); page.locator("#acct-account").click(); page.wait_for_selector("#acct-myname", timeout=8000)
    shot(page, "desktop-light-mon-compte", wait=200)
    page.locator("#acct-myname").fill("Bruno B"); page.locator("#acct-myname-save").click(); page.wait_for_timeout(500)
    check(page.locator("#account-name").inner_text() == "Bruno B", f"{L} nom changé depuis « Mon compte »")
    page.locator("#acct-myname").fill("Bruno"); page.locator("#acct-myname-save").click(); page.wait_for_timeout(400); page.keyboard.press("Escape"); page.wait_for_timeout(300)
    # share: copy on desktop, the link is the short one; addressable detail; back / forward
    page.locator("#tabbtn-list").click(); page.wait_for_timeout(300)
    code = page.evaluate("window.__appart.S.byKey.get(document.querySelector('#cards .card').dataset.key).code")
    page.locator("#cards .card .share").first.click(); page.wait_for_timeout(400)
    clip = page.evaluate("navigator.clipboard.readText()")
    check(page.locator(".toast", has_text="Lien copié").count() == 1 and clip.strip().endswith(f"/a/{code}") and "€" in clip and "m²" in clip, f"{L} Partager sur ordinateur : « lien copié », texte « {clip.splitlines()[0]} » + lien court a/{code}")
    open_detail(page)
    check(page.url.endswith(f"#a:{code}"), f"{L} ouvrir un détail met l'annonce dans l'adresse ({page.url.split('/')[-1]})")
    page.go_back(); page.wait_for_timeout(1000)
    closed = not page.locator("#sheet").is_visible()
    page.go_forward(); page.wait_for_timeout(600)
    check(closed and page.locator("#sheet.open").count() == 1, f"{L} Précédent ferme le détail, Suivant le rouvre")
    page.reload(); wait_cards(page); page.wait_for_selector("#sheet .sheet-col", timeout=8000)
    check(page.locator("#sheet .sheet-head").is_visible(), f"{L} recharger la page garde le détail ouvert")
    page.keyboard.press("Escape"); page.locator("#tabbtn-map").click(); page.wait_for_timeout(300)
    check(page.url.endswith("#carte"), f"{L} l'onglet courant est dans l'adresse (#carte)")
    check(not errors, f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()
    # short link opened cold, desktop and phone; unknown code; retired listing
    for width, name in ((1400, "desktop"), (390, "mobile")):
        ctx = new_ctx(browser, viewport={"width": width, "height": 844}, is_mobile=width < 500, has_touch=width < 500)
        page = ctx.new_page(); errors = []; watch(page, errors)
        page.goto(base + f"a/{code}"); page.wait_for_selector("#sheet .sheet-col", timeout=15000); page.wait_for_selector("#splash", state="hidden", timeout=8000)
        check(page.url.endswith(f"#a:{code}") and page.locator("#sheet .price").is_visible() and not errors, f"[lien court {width} px] a/{code} ouvre directement le détail de l'annonce")
        shot(page, f"{name}-light-lien-court", wait=500)
        ctx.close()
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page()
    r = page.goto(base + "a/zzzzzz")
    check(r.status == 404 and "aucune annonce" in page.inner_text("body") and page.locator("a").get_attribute("href") == "../", "[lien court] code inconnu : page d'explication avec retour aux annonces")
    shot(page, "desktop-light-lien-inconnu", wait=100)
    ctx.close()


ANSWERS = "fetch('api/answers').then(r => r.json()).then(j => j.answers)"
WEIGHTS = "fetch('api/settings').then(r => r.json()).then(j => j.settings ? j.settings.weights : null)"


def questions(browser, base):
    """The Questions page: its checks live in tests/browser_check_questions.py (importance scale and frieze, curves,
    comparisons, summary, weights by hand; both profiles, desktop and phone, light and dark)."""
    import browser_check_questions
    browser_check_questions.run(browser, base, sys.modules[__name__])
    browser_check_questions.stage2(browser, base, sys.modules[__name__])
    browser_check_questions.stage3(browser, base, sys.modules[__name__])


NEW_FIELDS = ("energy_cost_month", "total_cost_month", "total_cost_complete", "outdoor", "layout", "room_only", "room_only_reason", "energy_cost_detail")


def null_new(route):
    """What a backend without the new fields answers: every one of them null, in the list and in the detail."""
    r = route.fetch(); j = r.json()
    for l in j["listings"] if "listings" in j else [j] if "source" in j else []:      # (the list, lean or not, in one part or two; one listing)
        for k in NEW_FIELDS:
            if k in l:
                l[k] = None
    route.fulfill(response=r, json=j)


def room_only(route):
    r = route.fetch(); j = r.json()
    for l in j.get("listings", []):                  # the lean list (api/listings?v=4, both parts): no `key`, nulls left out
        key = l.get("key") or f"{l['source']}:{l['source_id']}"
        if key == "bienici:b2":
            l["room_only"] = False
        if key == "bienici:b3":
            l["room_only"] = True; l["room_only_reason"] = "chambre de 12 m² dans un T4 partagé"
    route.fulfill(response=r, json=j)


def employer_flag(route):
    r = route.fetch(); j = r.json()
    for l in j.get("listings", []):
        key = l.get("key") or f"{l['source']}:{l['source_id']}"
        if key == "bienici:b3":
            l["employer_scheme"] = "probable"; l["employer_scheme_reason"] = "« LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »"
        if key == "bienici:b2":
            l["employer_scheme"] = "reserved"; l["employer_scheme_reason"] = "« Réservé aux salariés d'entreprises cotisant à <b>Action Logement</b> »"
    route.fulfill(response=r, json=j)


def fields(browser, tmp, servers):
    """Total cost, layout facts, outdoor, room_only on the fixture: three listings carry them filled in;
    then the same pages with every new field null (a backend that does not give them)."""
    import fixture
    fdb = tmp / "fields-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d4.db")}); servers.append(fx)
    base = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=base + "static/brand/icons/", hc_only=True)
    flat = lambda t: t.replace(" ", " ").replace(" ", " ")

    def card(page, key):
        while page.locator(f'#cards .card[data-key="{key}"]').count() == 0 and page.locator("#more-btn").is_visible():
            page.locator("#more-btn").click(); page.wait_for_timeout(200)
        return page.locator(f'#cards .card[data-key="{key}"]')

    for scheme, width, name in (("light", 1400, "desktop"), ("light", 390, "mobile"), ("dark", 1400, "desktop"), ("dark", 390, "mobile")):
        L = f"[champs {width} px {scheme}]"
        phone = width < 500
        ctx = new_ctx(browser, viewport={"width": width, "height": 900 if not phone else 844}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors: list = []; watch(page, errors)
        page.goto(base); wait_cards(page)
        # a rent stated without charges: the estimated rent with charges is shown as such, everywhere it counts
        est = page.evaluate("(() => { const l = window.__appart.S.byKey.get('seloger:e1').l; return [l.rent_hc, l.rent_cc_estimate, l.charges_estimate.charges, l.charges_estimate.n, window.__appart.S.byKey.get('seloger:e1').result.subs.cost.raw]; })()")
        e1 = card(page, "seloger:e1"); eprice = flat(e1.locator(".price").inner_text()); nf = lambda v: f"{int(v):,}".replace(",", " ")
        check(eprice.startswith("≈ ") and f"loyer {nf(est[0])} € HC" in eprice and f"≈ {nf(est[1])} € CC (estimé)" in eprice and "charges estimées" in flat(e1.inner_text()) and "charges estimées" in est[4],
              f"{L} loyer hors charges sans montant de charges : coût précédé de ≈, « {nf(est[0])} € HC » et « ≈ {nf(est[1])} € CC (estimé) » sur la carte, critère du coût marqué « charges estimées »")
        (e1.locator(".price").tap() if phone else e1.locator(".price").click()); page.wait_for_selector("#sheet.open .cost-table", timeout=10000)
        rows = [flat(t) for t in page.locator("#sheet .cost-table tr").all_inner_texts()]
        line = next((r for r in rows if r.startswith("Charges estimées")), "")
        check(f"≈ {nf(est[2])} €" in line and "médiane" in line and f"{est[3]} annonce" in line and any(r.startswith("Loyer charges comprises, estimé") and f"≈ {nf(est[1])} €" in r for r in rows)
              and any("avec des charges estimées" in r and "≈" in r for r in rows) and "<" not in " ".join(rows) and f"≈ {nf(est[1])} € charges comprises (estimé)" in flat(page.locator("#sheet .details").inner_text()),
              f"{L} détail : « {' '.join(line.split())} », loyer CC estimé et coût total précédés de ≈, texte brut sans balise")
        (page.locator("#sheet-close").tap() if phone else page.locator("#sheet-close").click()); page.wait_for_timeout(450)
        b1 = card(page, "dup-1"); price = flat(b1.locator(".price").inner_text()); facts = flat(b1.locator(".facts-line").inner_text())
        check(price.startswith("1 568 €") and "par mois, tout compris" in price and "énergie 118 €" in price and "estimé" in price and "loyer" in price,
              f"{L} carte : le coût total est LE prix, avec son détail et l'énergie marquée estimée (« {' / '.join(price.split(chr(10)))} »)")
        check("80 m²" in facts and "utile" not in facts, f"{L} carte : la surface annoncée seule (« {facts.splitlines()[0]} »)")
        b3 = card(page, "bienici:b3"); p3 = flat(b3.locator(".price").inner_text())
        check(p3.startswith("1 300 €") and "charges comprises" in p3 and b3.locator(".cost-parts.unknown").inner_text() == "énergie inconnue" and "estimé" not in p3,
              f"{L} carte sans énergie estimée : loyer charges comprises et « énergie inconnue », discret")
        if scheme == "light":
            page.evaluate("document.querySelector('#cards .card[data-key=\"dup-1\"]').scrollIntoView({ block: 'start' }); window.scrollBy(0, -90)"); shot(page, f"{name}-light-carte-cout", wait=300)
            check(card(page, "bienici:b2").locator(".badge", has_text="colocation").count() == 1 and card(page, "dup-1").locator(".badge", has_text="colocation").count() == 0,
                  f"{L} badge « chambre en colocation ? » : affiché quand room_only est inconnu et que le texte parle de colocation, jamais sinon")
            scores = page.evaluate("Object.fromEntries(['dup-1', 'bienici:b2', 'bienici:b3'].map(k => { const g = window.__appart.S.byKey.get(k); return [k, Object.fromEntries(g.result.lines.map(l => [l.key, [Math.round(l.sub * 1000) / 1000, l.raw]]))]; }))")
            d1, d2 = scores["dup-1"], scores["bienici:b2"]
            cs = page.evaluate("[window.__appart.S.settings.cost.full, window.__appart.S.settings.cost.zero, window.__appart.S.settings.surface.zero, window.__appart.S.settings.surface.full]")
            check(d1["outdoor"][0] > 0 and not re.search(r"chat|animal", d1["outdoor"][1]) and abs(d1["surface"][0] - (80 - cs[2]) / (cs[3] - cs[2])) < 0.01 and abs(d1["cost"][0] - (cs[1] - 1568) / (cs[1] - cs[0])) < 0.002
                  and d2["outdoor"][0] == 0 and "loggia" in d2["outdoor"][1] and set(d1) <= set(BASE_LINES),
                  f"{L} notes : coût total {d1['cost'][0]} (de {cs[0]} à {cs[1]} €), surface annoncée {d1['surface'][0]} (de {cs[2]} à {cs[3]} m²), extérieur {d1['outdoor'][0]} ({d1['outdoor'][1]}) ; loggia seule = pas d'extérieur ; aucune autre ligne que {', '.join(BASE_LINES)}")
        # detail: cost table with method and assumptions, the layout as facts, the outdoor space
        (b1.locator(".btn", has_text="Détail").tap if phone else b1.locator(".btn", has_text="Détail").click)()
        page.wait_for_selector("#sheet .cost-sec", timeout=10000); page.wait_for_timeout(600)
        first = page.evaluate("[...document.querySelectorAll('#sheet .details > section')].slice(0, 2).map(s => s.className)")
        check(first == ["gallery", "story"], f"{L} détail : photos puis description d'abord, le reste ensuite")
        head = flat(page.locator("#sheet .sheet-head .price").inner_text())
        table = flat(page.locator("#sheet .cost-table").inner_text()); how = flat(page.locator("#energy-how").inner_text())
        ass = page.locator("#sheet .assumptions li").all_inner_texts()
        check(head.startswith("1 568 €") and "Énergie, estimée" in table and "118 €" in table and "Coût total par mois" in table and "1 568 €" in table,
              f"{L} détail : tableau du coût par mois (loyer, énergie estimée, total)")
        check("la classe du DPE et la surface" in how and "1 416 € par an" in how and "gaz" in how and len(ass) == 3 and ass[2] == "Le DPE compte, pas le LLI <b>ni</b> le loyer CC" and page.locator("#sheet .assumptions b, #sheet .assumptions abbr").count() == 0,
              f"{L} détail : méthode d'estimation et hypothèses affichées en texte brut (aucun balisage interprété)")
        lf = dict(zip(page.locator("#layout-facts dt").all_inner_texts(), page.locator("#layout-facts dd").all_inner_texts())); sec = flat(page.locator("#sheet .cost-sec").inner_text())
        check(lf.get("Séjour") == "29 m²" and lf.get("WC séparés") == "oui" and lf.get("Nombre de WC") == "2" and page.locator("#surface-how, #layout-checks").count() == 0
              and not re.search(r"utile|chat|animal|Second WC", sec, re.I) and "jardin" in page.locator("#outdoor-how").inner_text(),
              f"{L} détail : agencement en faits ({' | '.join(f'{k} {v}' for k, v in lf.items())}), ni surface corrigée, ni chats")
        n_lines = page.evaluate("window.__appart.S.byKey.get('dup-1').result.lines.length")
        check(page.locator("#sheet .details table:not(.cost-table)").first.locator("tbody tr").count() == n_lines <= 10 and "Vie de quartier" not in page.locator("#sheet").inner_text() and "Coût total" in page.locator("#sheet").inner_text()
              and not re.search(r"esth.tique|confort d'été|agencement|pièce bureau", flat(page.locator("#sheet .details table:not(.cost-table)").first.inner_text()), re.I),
              f"{L} détail du score : {n_lines} critères, « Coût total » à la place de « Loyer », ni apparence, ni confort d'été, ni agencement")
        no_junk(page, f"détail avec les nouveaux champs ({width} px {scheme})")
        check(overflow(page) <= 0 and page.evaluate("(() => { const s = document.getElementById('sheet-body'); return s.scrollWidth - s.clientWidth; })()") <= 1, f"{L} détail : pas de défilement horizontal")
        page.evaluate("document.querySelector('#sheet .cost-sec').scrollIntoView({ block: 'start' })"); shot(page, f"{name}-{scheme}-detail-cout", wait=400)
        page.locator("#sheet-close").click(); page.wait_for_timeout(400)
        # another flat: other facts, a collective heating
        b2 = card(page, "bienici:b2")
        (b2.locator(".btn", has_text="Détail").tap if phone else b2.locator(".btn", has_text="Détail").click)()
        page.wait_for_selector("#sheet .cost-sec", timeout=10000); page.wait_for_timeout(500)
        lf = dict(zip(page.locator("#layout-facts dt").all_inner_texts(), page.locator("#layout-facts dd").all_inner_texts()))
        check(lf.get("Séjour") == "18 m²" and lf.get("WC séparés") == "non" and "collectif" in page.locator("#energy-how").inner_text() and "déjà compté dans les charges" in page.locator("#energy-how").inner_text()
              and "loggia" in page.locator("#outdoor-how").inner_text(), f"{L} détail : agencement en faits ({' | '.join(f'{k} {v}' for k, v in lf.items())}), chauffage collectif dit")
        page.locator("#sheet-close").click()
        check(not errors, f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()

    # room_only decides the badge: false clears it even when the text mentions flat-sharing, true shows it
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.route("**/api/listings*", room_only)
    page.goto(base); wait_cards(page)
    b3 = card(page, "bienici:b3").locator(".badge", has_text="chambre en colocation ?")
    check(card(page, "bienici:b2").locator(".badge", has_text="colocation").count() == 0 and b3.count() == 1 and "T4 partagé" in (b3.get_attribute("title") or "") and not errors,
          "[colocation] room_only = false : pas de badge malgré « idéal famille ou colocation » ; room_only = true : badge « chambre en colocation ? » avec la raison")
    ctx.close()

    # housing reserved through Action Logement: both cuts on by default, the reason quoted as plain text; with the
    # "probable" switch off the flat comes back with a discreet badge
    L = "[Action Logement]"
    ctx = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.route("**/api/listings*", employer_flag)
    page.goto(base); wait_cards(page)
    res = page.evaluate("['bienici:b2', 'bienici:b3'].map(k => { const g = window.__appart.S.byKey.get(k); return [g.result.cut, g.result.cuts]; })")
    check(res[0][0] and any(c.startswith("réservé Action Logement : « Réservé aux salariés") for c in res[0][1]) and res[1][0] and "barème Foncière Logement : « LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »" in res[1][1]
          and page.locator('#cards .card[data-key="bienici:b2"], #cards .card[data-key="bienici:b3"]').count() == 0,
          f"{L} par défaut : les deux logements sont exclus, raison citée ({res[0][1][-1][:60]} | {res[1][1][-1][:60]})")
    page.locator("#show-cut").click(); page.wait_for_timeout(400)
    b2 = card(page, "bienici:b2"); bad = b2.locator(".badge.bad", has_text="réservé Action Logement")
    check(bad.count() == 1 and "<b>Action Logement</b>" in bad.inner_text() and bad.locator("b").count() == 0
          and page.evaluate("(() => { const c = document.querySelector('#cards .card[data-key=\"bienici:b2\"]'); return c.scrollWidth - c.clientWidth; })()") <= 1,
          f"{L} « exclues par vos seuils » : badge « {bad.first.inner_text()[:70]}… » sur plusieurs lignes dans la carte, balise montrée en texte, jamais interprétée")
    mine = page.evaluate("window.__appart.S.settings"); mine["cuts"]["employer_probable"] = {"on": False}
    _api(base, "api/formula?profile=p1", {"settings": mine})
    page.reload(); wait_cards(page); page.wait_for_timeout(600)
    b3 = card(page, "bienici:b3"); badge = b3.locator(".badge", has_text="barème Foncière Logement")
    check(page.evaluate("window.__appart.S.byKey.get('bienici:b3').result.cut") is False and page.evaluate("window.__appart.S.byKey.get('bienici:b2').result.cut") is True
          and badge.count() == 1 and "exclue" not in badge.inner_text() and "BARÊME FONCIÈRE" in (badge.get_attribute("title") or "") and "<" not in (badge.get_attribute("title") or ""),
          f"{L} « probable » désactivé : le logement revient avec le badge discret « {badge.first.inner_text() if badge.count() else '?'} », le réservé reste exclu")
    check(not errors, f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()

    # every new field null: list, detail and Questions still render
    for width, name in ((1400, "desktop"), (390, "mobile")):
        L = f"[champs absents {width} px]"
        phone = width < 500
        ctx = new_ctx(browser, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        page = ctx.new_page(); errors = []; watch(page, errors)
        page.route("**/api/listings*", null_new); page.route("**/api/listing?*", null_new)
        page.goto(base); wait_cards(page)
        b1 = card(page, "dup-1"); price = flat(b1.locator(".price").inner_text())
        check(price.startswith("1 450 €") and "charges comprises" in price and "énergie inconnue" in price and "utiles" not in b1.locator(".facts-line").inner_text() and page.locator("#cards .card").count() > 5,
              f"{L} liste : loyer charges comprises et « énergie inconnue », surface annoncée seule")
        sc = page.evaluate("(() => { const g = window.__appart.S.byKey.get('dup-1'); return [g.result.score, g.result.subs.outdoor.raw, g.result.subs.cost.raw]; })()")
        check(isinstance(sc[0], (int, float)) and sc[0] > 0 and sc[1] == "non précisé" and "énergie inconnue" in sc[2], f"{L} score défini sans les nouveaux champs ({sc[0]:.1f} ; extérieur « {sc[1]} »)")
        no_junk(page, f"liste sans les nouveaux champs ({width} px)")
        shot(page, f"{name}-light-liste-champs-absents", wait=200)
        (b1.locator(".btn", has_text="Détail").tap if phone else b1.locator(".btn", has_text="Détail").click)()
        page.wait_for_selector("#sheet .cost-sec", timeout=10000); page.wait_for_timeout(500)
        txt = flat(page.locator("#sheet .cost-sec").inner_text())
        check("Énergie non estimée" in txt and "inconnue" in txt and page.locator("#layout-facts, #surface-how, #layout-checks").count() == 0 and page.locator("#outdoor-how").count() == 0,
              f"{L} détail : coût sans énergie dit en clair, pas de bloc vide d'agencement ni d'extérieur")
        no_junk(page, f"détail sans les nouveaux champs ({width} px)")
        shot(page, f"{name}-light-detail-champs-absents", wait=200)
        page.locator("#sheet-close").click()
        page.goto(base + "#questions"); page.wait_for_selector(".qs-row", timeout=10000)
        n_rows = page.evaluate("import('./static/js/questions.js').then(Q => Q.ROWS.length)")
        check(0 < page.locator(".qs-row[data-state]:not(.like)").count() <= n_rows == 9 and not errors, f"{L} page Questions utilisable, aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()
    # ---- a formula stored with the first household's tastes: it loads, the removed keys are ignored, nothing
    # is rewritten on the server, nothing is said about it, no card shows them
    L = "[formule d'avant le lot K]"
    old = {"version": 5, "weights": {"layout": 15, "summer": 7, "drive": 17, "cost": 17}, "layout": {"bedroom": 0.3, "office": 0.3, "sofa": 0.2, "wc": 0.2, "unknown": 0.5},
           "summer": {"top_floor": -0.4}, "likes": {"tiles": -4, "cellar": 2}, "cuts": {"sofa": {"on": True}, "wc": {"on": True}, "office": {"on": True}}}
    _api(base, "api/formula?profile=p2", {"settings": old})
    before = _api(base, "api/formula?profile=p2")["settings"]
    ctx = new_ctx(browser, profile="p2", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(1200)
    st = page.evaluate("(() => { const s = window.__appart.S.settings; return { keys: Object.keys(s), weights: Object.keys(s.weights), cuts: Object.keys(s.cuts), likes: s.likes, cellar: s.likes.cellar }; })()")
    after = _api(base, "api/formula?profile=p2")["settings"]
    check(after == before and not {"layout", "summer"} & set(st["keys"]) and not {"layout", "summer"} & set(st["weights"]) and not {"sofa", "wc", "office"} & set(st["cuts"])
          and "tiles" not in st["likes"] and st["cellar"] == 2 and page.locator(".toast").count() == 0 and page.locator("#cards .card").count() > 0,
          f"{L} formule enregistrée intacte, clés retirées ignorées (poids : {', '.join(st['weights'])}), cave gardée, aucun avis")
    texts = page.locator("#cards .card").all_inner_texts()
    check(not any(TASTE_WORDS.search(t) for t in texts) and page.locator("#ff-living, #ff-sofa, #ff-office").count() == 0,
          f"{L} cartes et filtres : ni bureau, ni chats, ni séjour noté")
    check(not _own(errors), f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()


def extras(browser, base, env, tmp, servers):
    ctx = new_ctx(browser, viewport={"width": 700, "height": 450}, device_scale_factor=2)      # 200 % zoom of a 1400 px window
    page = ctx.new_page(); errors = []; watch(page, errors); page.goto(base); wait_cards(page)
    shot(page, "zoom200-liste")
    check(overflow(page) <= 0 and page.locator("#cards .card").first.is_visible(), "[zoom 200 %] liste utilisable, pas de défilement horizontal")
    page.locator("#panel-toggle").click(); page.wait_for_timeout(400)
    check(page.locator("#w-drive").is_visible(), "[zoom 200 %] réglages accessibles")
    ctx.close()
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, reduced_motion="reduce")
    page = ctx.new_page(); page.goto(base); wait_cards(page)
    check(page.evaluate("getComputedStyle(document.querySelector('.card')).transitionDuration") in ("0s", "1e-05s") and page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--dur-3').trim()") == "0ms"
          and page.evaluate("window.__introEndMs - window.__dataReadyMs") < 400, "[mouvement réduit] transitions coupées, pas d'intro (qui dure 1650 ms)")       # first render alone takes about 100 ms
    ctx.close()
    pre = Server("tests.prefixed:app", env); servers.append(pre)
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(f"http://127.0.0.1:{pre.port}/appart/marque/"); page.wait_for_timeout(2500)
    check(page.locator("svg").count() > 5 and not errors, "[préfixe /appart/] page de marque servie sous marque/, sans erreur")
    page.screenshot(path=str(SHOTS / "desktop-light-marque.png"))
    page.goto(f"http://127.0.0.1:{pre.port}/appart/"); wait_cards(page)
    n = page.locator("#cards .card").count()
    check(page.locator('.foot a[href="marque/"]').count() == 1 and page.locator('.foot a[href="static/ext/index.html"]').count() == 1, "[préfixe /appart/] liens relatifs vers la page de marque et vers l'extension en pied de page")
    page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile")
    reqs_ok = page.evaluate("performance.getEntriesByType('resource').filter(r => r.name.includes('127.0.0.1')).every(r => r.name.includes('/appart/'))")
    check(n > 0 and not errors and reqs_ok, f"[préfixe /appart/] page complète, {n} cartes, toutes les requêtes sous /appart/, aucune erreur" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()
    # fixture server: market charts with history, and the periodic reload
    import fixture
    fdb = tmp / "market-fixture.db"
    n_fix = fixture.build(fdb)
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d3.db")}); servers.append(fx)
    for scheme, vp, name in (("light", {"width": 1400, "height": 1300}, "desktop-light"), ("dark", {"width": 1400, "height": 1300}, "desktop-dark"), ("light", {"width": 390, "height": 844}, "mobile-light")):
        ctx = new_ctx(browser, viewport=vp, color_scheme=scheme, is_mobile=vp["width"] < 500, has_touch=vp["width"] < 500)
        page = ctx.new_page(); errors = []; watch(page, errors)
        page.goto(f"http://127.0.0.1:{fx.port}/#marche"); page.wait_for_selector("#market .chart svg path"); page.wait_for_selector("#splash", state="hidden", timeout=8000); page.wait_for_timeout(500)
        if name == "desktop-light":
            # the four charts over time (the score distribution draws one more `.chart` strip per site, counted apart)
            n_charts = page.locator("#market .chart:not(.dist-strip) svg").count()
            check(n_charts == 4, f"[marché, jeu d'essai {n_fix} annonces] {n_charts} graphiques tracés (en ligne, nouvelles, retraits, courbe de maintien en ligne)")
            pick(page, "#market-dim", "city"); page.wait_for_timeout(500)
            check(page.locator("#market .mk-legend .mk-chip, #market .mk-legend .key").count() >= 2, "[marché] découpage par ville : légende et courbes par groupe")
            page.locator("#market .chart svg").last.scroll_into_view_if_needed(); page.wait_for_timeout(150)
            b = page.locator("#market .chart svg").last.bounding_box()
            page.mouse.move(b["x"] + b["width"] * 0.4, b["y"] + b["height"] * 0.5); page.wait_for_timeout(200)
            check(page.locator("#market .chart-tip:visible").count() == 1, "[marché] infobulle au survol de la courbe")
        else:
            pick(page, "#market-dim", "city"); page.wait_for_timeout(500)
        check(overflow(page) <= 0 and not errors, f"[marché {name}] pas de défilement horizontal, aucune erreur")
        page.screenshot(path=str(SHOTS / f"{name}-marche-jeu-essai.png"), full_page=True)
        ctx.close()
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(f"http://127.0.0.1:{fx.port}/"); wait_cards(page)
    page.locator("#panel-toggle").click(); drag_slider(page, "#w-outdoor", 0.05, to_left=False); page.wait_for_timeout(300)
    page.evaluate("window.scrollTo(0, 900)"); page.wait_for_timeout(200)
    anchor = page.evaluate("(() => { const c = [...document.querySelectorAll('#cards .card')].find(e => e.getBoundingClientRect().bottom > 60); return [c.dataset.key, Math.round(c.getBoundingClientRect().top)]; })()")
    conn = sqlite3.connect(fdb)
    conn.execute("INSERT INTO listings(source, source_id, url, title, rent_cc, surface, rooms, bedrooms, city, postal_code, insee, lat, lon, photos, status, first_seen_at, last_seen_at, updated_at, parking, cellar) "
                 "VALUES ('bienici', 'fresh1', 'https://example.org/bienici/fresh1', 'Tout nouveau T4', 1000, 85, 4, 2, 'Valmont-sur-Seine', '78901', '78991', 48.9405, 2.16, '[]', 'active', '2026-11-12T10:00:00Z', '2026-11-12T10:00:00Z', '2026-11-12T10:00:00Z', 'yes', 1)")
    lid = conn.execute("SELECT id FROM listings WHERE source_id='fresh1'").fetchone()[0]
    feat = conn.execute("SELECT data FROM features WHERE listing_id=(SELECT id FROM listings WHERE source_id='b1')").fetchone()[0]
    conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?, '2026-11-12T10:00:00Z', 1, NULL, ?)", (lid, feat))
    conn.commit(); conn.close()
    time.sleep(5.2)                                   # the server caches the listings for 5 s
    page.evaluate("window.__appart.refresh()"); page.wait_for_selector("#new-pill:not([hidden])", timeout=8000); page.wait_for_timeout(300)
    after = page.evaluate("k => Math.round([...document.querySelectorAll('#cards .card')].find(c => c.dataset.key === k).getBoundingClientRect().top)", anchor[0])
    check(page.locator("#new-pill").inner_text() == "1 nouvelle annonce" and abs(after - anchor[1]) <= 2 and page.evaluate("window.__appart.S.settings.weights.outdoor") > 30 and "non enregistrées" in page.locator("#panel-state").inner_text(),
          f"[rafraîchissement] pastille « {page.locator('#new-pill').inner_text()} », position de lecture conservée ({anchor[1]} -> {after} px), curseur non enregistré conservé")
    shot(page, "desktop-light-nouvelle-annonce", wait=200)
    page.locator("#new-pill").click(); page.wait_for_timeout(700)
    check(page.evaluate("window.scrollY") < 5 and page.locator("#cards .card .tag-new").count() >= 1 and not errors, "[rafraîchissement] la pastille ramène en haut de liste, la nouvelle annonce est marquée « Nouvelle »")
    ctx.close()
    # absent database: explicit empty state
    empty = Server("dash.app:app", {"AFFUT_DB": str(tmp / "absent.db"), "AFFUT_DASHBOARD_DB": str(tmp / "d2.db")}); servers.append(empty)
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(f"http://127.0.0.1:{empty.port}/"); wait_cards(page)
    shot(page, "desktop-light-base-absente")
    check("Pas encore de base de données" in page.locator("#empty").inner_text() and page.locator("#cards .card").count() == 0 and not errors, "[base absente] état vide explicite, aucune fausse annonce, aucune erreur")
    page.locator("#tabbtn-market").click(); page.wait_for_timeout(400)
    check("Pas encore de marché" in page.locator("#market").inner_text(), "[base absente] onglet Marché : état vide explicite")
    ctx.close()


VIEW_STATE = """(() => { const S = window.__appart.S, cost = g => Math.round(g.l.total_cost_month ?? g.l.rent), surf = g => Math.round(g.l.surface);
  const live = S.groups.filter(g => !g.result.cut && g.status !== 'removed');
  const want = live.filter(g => cost(g) <= COST && (!'ABCDEFG'.includes(g.l.dpe || 'x') || g.l.dpe <= 'D') && surf(g) >= SURF).map(g => g.key).sort();
  const shown = [...document.querySelectorAll('#cards .card')].map(c => S.byKey.get(c.dataset.key));
  return { live: live.length, want, shown: shown.map(g => g.key), costs: shown.map(cost), park: shown.map(g => (g.result.subs.parking.unknown ? null : g.result.subs.parking.sub)),
    out: live.filter(g => !want.includes(g.key) && g.code).map(g => g.code)[0] || null }; })()"""
# detection date: what the page should show. ARG: null, {since: ms} (after that moment), {days: n} (since the start of
# the local day n days ago) or {from, to} (local days, both included). Flats without a date never pass.
SEEN_STATE = """(() => { const S = window.__appart.S, arg = ARG, p = n => String(n).padStart(2, '0'), day = d => `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  const live = S.groups.filter(g => !g.result.cut && g.status !== 'removed' && g.firstSeen).sort((a, b) => b.firstSeen - a.firstSeen || (a.key < b.key ? -1 : 1));
  const n = new Date(S.now), lo = arg && arg.days != null ? new Date(n.getFullYear(), n.getMonth(), n.getDate() - arg.days) : null;
  const ok = g => !arg || (arg.since != null ? +g.firstSeen > arg.since : lo ? g.firstSeen >= lo : day(g.firstSeen) >= arg.from && day(g.firstSeen) <= arg.to);
  const cards = [...document.querySelectorAll('#cards .card')], ages = cards.map(c => c.querySelector('.actions .age')), b = S.baseline, g0 = cards.length ? S.byKey.get(cards[0].dataset.key) : null;
  const stamp = d => `Détectée le ${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} à ${p(d.getHours())}:${p(d.getMinutes())}`;
  return { times: live.map(g => +g.firstSeen), want: live.filter(ok).map(g => g.key), shown: cards.map(c => c.dataset.key), dots: cards.filter(c => c.querySelector('.age .new-dot')).map(c => c.dataset.key),
    titles: ages.map(a => a.getAttribute('title')).filter(Boolean), title0: ages.length ? ages[0].getAttribute('title') : null, expect0: g0 && g0.firstSeen ? stamp(g0.firstSeen) : null,
    focusable: ages.every(a => !a.hasAttribute('title') || a.tabIndex === 0), when: b ? `${p(b.getDate())}/${p(b.getMonth() + 1)} à ${p(b.getHours())}:${p(b.getMinutes())}` : null,
    lo: lo ? `${p(lo.getDate())}/${p(lo.getMonth() + 1)}` : null, day0: live.length ? day(live[0].firstSeen) : null, day3: live.length > 3 ? day(live[3].firstSeen) : null }; })()"""
SHEET_SMALL = """[...document.querySelectorAll('#fsheet button, #fsheet summary, #fsheet label.chip span, #fsheet label.f-opt, #fsheet label.f-unk, #fsheet input[type=number], #fsheet input[type=search], #fsheet input[type=range], #fsheet input[type=date]')]
  .filter(e => e.checkVisibility({ visibilityProperty: true }) && e.getBoundingClientRect().height > 0 && e.getBoundingClientRect().height < 43.5)
  .map(e => (e.id || e.textContent.trim().slice(0, 20) || e.tagName) + ' ' + Math.round(e.getBoundingClientRect().height))"""


def filters(browser, tmp, servers):
    """Filters sheet, chips of the active filters, « Trier par », persistence, empty state, short link, thumbnail of a
    mail-sourced listing: on the fixture (plus one listing known through an alert e-mail), 1400 and 390 px, both themes."""
    import fixture
    fdb = tmp / "filters-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d6.db")}); servers.append(fx)
    base = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=base + "static/brand/icons/", mail=True)
    flat = lambda t: t.replace(" ", " ").replace(" ", " ")
    state = lambda page, cost, surf: page.evaluate(VIEW_STATE.replace("COST", str(cost)).replace("SURF", str(surf)))
    fav = lambda page, sid, on=True: page.evaluate("([sid, on]) => fetch('api/favourite', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile: 'p2', source: 'bienici', source_id: sid, on }) }).then(r => r.text())", [sid, on])
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        name, L = ("mobile" if phone else "desktop"), f"[filtres {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None,
                      device_scale_factor=2 if phone else 1)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda sel: (page.locator(sel).tap() if phone else page.locator(sel).click())
        page.goto(base); wait_cards(page)
        # (a) the nav counter of the favourites is right on the first load, before any interaction
        fav(page, "b1"); fav(page, "b3"); page.reload(); wait_cards(page)
        check(page.locator("#fav-count").is_visible() and page.locator("#fav-count").inner_text() == "2" and page.evaluate("innerWidth") == width and overflow(page) <= 0,
              f"{L} compteur des favoris affiché dès le chargement (2), sans élargir la page")
        # default view: nothing but the Filtres button and the Trier control
        check(page.locator("#filters-toggle").is_visible() and page.locator("#sort-key").is_visible() and page.locator("#fsheet").is_hidden() and page.locator("#active-filters").is_hidden()
              and page.locator("#filters-n").is_hidden() and page.locator("#filters .filters-main > *:visible").count() == 4 and val(page, "#sort-key") == "score",
              f"{L} vue par défaut : recherche, bouton Filtres, « Trier par » (score) et réglages, rien d'autre ; aucun filtre actif")
        n_opts = page.evaluate("[...document.querySelectorAll('#sort-key-list [role=option]')].map(o => o.dataset.value)")
        crit = page.evaluate("import('./static/js/scoring.js').then(m => m.CRITERIA.map(c => 'c:' + c[0]))")
        check(n_opts[0] == "score" and n_opts[1:1 + len(crit)] == crit and all(k in n_opts for k in ("cost", "rent", "surface", "ppm", "drive", "paris", "dpe", "firstSeen")) and "surf" + "Eff" not in n_opts,
              f"{L} « Trier par » : score, les {len(crit)} critères de scoring.js, puis les valeurs ({len(n_opts)} clés)")
        before = state(page, 99999, 0)
        # the sheet: side sheet on a desktop, bottom sheet on a phone
        hit("#filters-toggle"); page.wait_for_timeout(500)
        box = page.locator("#fsheet").bounding_box(); vw, vh = page.viewport_size["width"], page.viewport_size["height"]
        if phone:
            check(abs(box["x"]) < 1 and abs(box["width"] - vw) < 1 and abs(box["y"] + box["height"] - vh) < 1 and box["y"] > 40, f"{L} panneau des filtres : feuille en bas de l'écran ({round(box['height'])} px sur {vh})")
        else:
            check(abs(box["x"] + box["width"] - vw) < 1 and box["width"] <= 460 and abs(box["height"] - vh) < 1, f"{L} panneau des filtres : feuille latérale à droite ({round(box['width'])} px)")
        titles = page.evaluate("[...document.querySelectorAll('#fsheet .fg-title')].map(e => e.textContent)")
        check(titles[:5] == ["Nouveautés", "Prix", "Logement", "Trajets", "Lieu & source"] and page.locator("#fg-seen").get_attribute("open") is not None and "seuils éliminatoires" in page.locator("#f-intro").inner_text() and page.locator("#f-intro").inner_text().count(".") == 1,
              f"{L} groupes {', '.join(titles)} ; une phrase dit que les filtres ne changent ni le score ni ses seuils")
        check(flat(page.locator("#fsheet-count").inner_text()) == f"Voir {before['live']} appartements" and page.locator("#fsheet-reset").is_disabled(), f"{L} compteur en direct « {page.locator('#fsheet-count').inner_text()} », Réinitialiser inactif sans filtre")
        shot(page, f"{name}-{scheme}-filtres-panneau")
        # cost maximum (number field), DPE (worst class), surface (slider at the keyboard / number field on a phone)
        page.locator("#fn-cost-max").fill("1500"); page.keyboard.press("Tab")
        focus_ring = page.evaluate("(() => { const e = document.activeElement, cs = getComputedStyle(e); return e.matches(':focus-visible') && getComputedStyle(e.parentElement, '::before').boxShadow !== 'none' ? e.id : ''; })()")
        check(focus_ring == "fr-cost-max" and page.locator("#fr-cost-max").input_value() == "1500" and flat(page.locator("#fr-cost-max").get_attribute("aria-valuetext")) == "1 500 €",
              f"{L} coût maximum saisi : le curseur suit (1500), Tab passe au curseur, focus visible")
        page.keyboard.press("ArrowLeft"); page.wait_for_timeout(120)
        check(page.locator("#fn-cost-max").input_value() == "1475", f"{L} curseur du coût au clavier : flèche gauche = 25 € de moins ({page.locator('#fn-cost-max').input_value()})")
        page.keyboard.press("ArrowRight")
        hit("#fg-logement > summary"); page.wait_for_timeout(350)
        hit("#fd-D")
        if phone:
            page.locator("#fn-surface-min").fill("70"); page.locator("#fn-surface-min").blur()
        else:
            page.locator("#fr-surface-min").focus()
            for _ in range(70 - int(page.locator("#fr-surface-min").get_attribute("min"))):
                page.keyboard.press("ArrowRight")
        page.wait_for_timeout(350)
        st = state(page, 1500, 70)
        check(page.locator("#fn-surface-min").input_value() == "70" and page.locator("#fd-D").get_attribute("aria-pressed") == "true" and page.locator(".dpe-row button.in").count() == 4, f"{L} surface annoncée minimum 70 m², DPE de A à D")
        check(0 < len(st["want"]) < before["live"] and flat(page.locator("#fsheet-count").inner_text()) == f"Voir {len(st['want'])} appartement{'s' if len(st['want']) > 1 else ''}",
              f"{L} compteur en direct : {len(st['want'])} appartements sur {before['live']} passent coût ≤ 1500 €, DPE ≤ D, surface annoncée ≥ 70 m²")
        unk = page.locator("#fu-dpe")
        check(unk.is_visible() == (page.evaluate("window.__appart.S.groups.filter(g => g.status !== 'removed' && !'ABCDEFG'.includes(g.l.dpe || 'x')).length") > 0) and (not unk.is_visible() or unk.is_checked()),
              f"{L} DPE : « Inclure les inconnus » proposé (coché) quand des annonces n'ont pas de DPE")
        small = page.evaluate(SHEET_SMALL)
        if phone:
            check(not small, f"{L} cibles tactiles du panneau >= 44 px" + (": " + "; ".join(small[:8]) if small else ""))
        check(overflow(page) <= 0 and page.locator("#fsheet-body").evaluate("e => e.scrollWidth - e.clientWidth") <= 0, f"{L} panneau : pas de défilement horizontal")
        shot(page, f"{name}-{scheme}-filtres-panneau-regle")
        hit("#fsheet-count"); page.wait_for_timeout(500)
        # chips above the list
        chips = [flat(t) for t in page.locator("#active-filters .fchip").all_inner_texts()]
        st = state(page, 1500, 70)
        check(page.locator("#fsheet").is_hidden() and [c.split("\n")[0] for c in chips] == ["Coût total ≤ 1 500 €", "Surface annoncée ≥ 70 m²", "DPE D ou mieux"] and page.locator("#filters-n").inner_text() == "3",
              f"{L} filtres actifs en puces au-dessus de la liste : {', '.join(c.splitlines()[0] for c in chips)} ; le bouton Filtres affiche 3")
        check(sorted(st["shown"]) == st["want"] and flat(page.locator("#headline").inner_text()).startswith(f"{len(st['want'])} annonce"), f"{L} la liste montre exactement les {len(st['want'])} appartements attendus")
        no_junk(page, f"liste filtrée {width} px")
        shot(page, f"{name}-{scheme}-filtres-liste")
        # sort by a criterion of the formula, then by cost, both directions; unknown last
        pick(page, "#sort-key", "c:parking"); page.wait_for_timeout(500)
        park = state(page, 1500, 70)["park"]; known = [p for p in park if p is not None]
        check(known == sorted(known, reverse=True) and park[len(known):] == [None] * (len(park) - len(known)) and len(set(known)) > 1 and "Parking" in page.locator("#headline").inner_text(),
              f"{L} tri par le critère Parking : notes décroissantes, inconnus en dernier ({len(known)} connus, {len(park) - len(known)} inconnus)")
        pick(page, "#sort-key", "cost"); page.wait_for_timeout(500)
        costs = state(page, 1500, 70)["costs"]
        check(costs == sorted(costs) and len(set(costs)) > 1 and page.locator("#sort-dir").get_attribute("data-dir") == "asc" and "triées par coût total" in page.locator("#headline").inner_text(),
              f"{L} tri par coût total : du moins cher au plus cher par défaut ({costs[0]} € à {costs[-1]} €)")
        hit("#sort-dir"); page.wait_for_timeout(500)
        costs = state(page, 1500, 70)["costs"]
        check(costs == sorted(costs, reverse=True) and "plus cher au moins cher" in page.locator("#sort-dir").get_attribute("aria-label"), f"{L} bouton d'ordre : du plus cher au moins cher")
        order_before = order(page)
        if not phone:
            page.locator("#tabbtn-map").click(); page.wait_for_selector("#map-list .mini")
            check(page.evaluate("[...document.querySelectorAll('#map-list .mini')].map(e => e.dataset.key)")[:len(order_before)] == order_before, f"{L} la liste de la carte suit les filtres et le même tri")
            page.locator("#tabbtn-list").click(); page.wait_for_timeout(300)
        # favourites: the same sort control (the cheapest first after a second click on the direction)
        (page.locator("#tabbtn-fav").tap() if phone else page.locator("#tabbtn-fav").click()); page.wait_for_selector(".fcard")
        fcost = page.evaluate("[...document.querySelectorAll('.fcard')].map(c => Math.round(window.__appart.S.byKey.get(c.dataset.key).l.total_cost_month))")
        check(val(page, "#fav-sort") == "cost" and page.locator("#fav-sort-dir").get_attribute("data-dir") == "desc" and fcost == sorted(fcost, reverse=True) and len(fcost) == 2,
              f"{L} favoris : même « Trier par » que la liste (coût, du plus cher au moins cher : {fcost})")
        pick(page, "#fav-sort", "status"); page.wait_for_timeout(300)
        check(val(page, "#fav-sort") == "status" and val(page, "#sort-key") == "status", f"{L} favoris : tri par statut de suivi, les deux contrôles restent synchronisés")
        pick(page, "#fav-sort", "cost"); hit("#fav-sort-dir")
        (page.locator("#tabbtn-list").tap() if phone else page.locator("#tabbtn-list").click()); page.wait_for_timeout(300)
        # persistence after a reload
        page.reload(); wait_cards(page)
        chips2 = [flat(t).split("\n")[0] for t in page.locator("#active-filters .fchip").all_inner_texts()]
        check(chips2 == ["Coût total ≤ 1 500 €", "Surface annoncée ≥ 70 m²", "DPE D ou mieux"] and val(page, "#sort-key") == "cost" and page.locator("#sort-dir").get_attribute("data-dir") == "desc"
              and order(page) == order_before and page.locator("#fn-cost-max").input_value() == "1500", f"{L} après rechargement : mêmes filtres, même tri, même ordre")
        # a short link opens its listing although the filters hide it
        out = state(page, 1500, 70)["out"]
        if out:
            page.goto(base + "a/" + out); page.wait_for_selector("#sheet.open .details", timeout=10000)
            check(page.locator("#sheet .details").is_visible() and page.locator(f"#cards .card[data-key]").count() == len(st["want"]), f"{L} lien court a/{out} : la fiche s'ouvre bien que les filtres la masquent dans la liste")
            page.keyboard.press("Escape"); page.wait_for_timeout(400)
        # removing a chip
        (page.locator("#active-filters .fchip").nth(2).tap() if phone else page.locator("#active-filters .fchip").nth(2).click()); page.wait_for_timeout(450)
        st2 = state(page, 1500, 70)
        check(page.locator("#active-filters .fchip").count() == 2 and page.locator("#filters-n").inner_text() == "2" and len(st2["shown"]) >= len(st["want"]) and page.locator("#fd-D").get_attribute("aria-pressed") == "false",
              f"{L} puce « DPE D ou mieux » retirée : 2 filtres restent, {len(st2['shown'])} appartements, le panneau suit")
        # empty state: a friendly dead end offering to remove the last filter
        hit("#filters-toggle"); page.wait_for_timeout(450)
        page.locator("#fn-cost-max").fill("800"); page.locator("#fn-cost-max").blur(); page.wait_for_timeout(300)
        check(page.locator("#fsheet-count").inner_text() == "Aucun appartement", f"{L} compteur du panneau : « Aucun appartement »")
        hit("#fsheet-close"); page.wait_for_timeout(450)
        undo = page.locator("#empty-undo")
        check(page.locator("#empty").is_visible() and "Aucun appartement ne correspond" in page.locator("#empty").inner_text() and flat(undo.inner_text()) == "Retirer le dernier filtre : Coût total ≤ 800 €" and page.locator("#empty-reset").is_visible(),
              f"{L} aucun résultat : état vide avec « {flat(undo.inner_text())} » et « Tout réinitialiser »")
        eb = page.locator("#empty strong").bounding_box()
        check(eb["y"] + eb["height"] < page.viewport_size["height"] - (80 if phone else 0), f"{L} état vide : le message est visible sans défiler (titre à {round(eb['y'])} px)")
        shot(page, f"{name}-{scheme}-filtres-vide")
        (undo.tap() if phone else undo.click()); page.wait_for_timeout(450)
        check(page.locator("#cards .card").count() > 0 and page.locator("#active-filters .fchip").count() == 1 and page.locator("#empty").is_hidden(), f"{L} le dernier filtre retiré, la liste revient (1 filtre reste)")
        # mail-sourced listing: its thumbnail as the card picture, a discreet "fiche incomplète", the source by its name
        hit("#filters-clear") if page.locator("#filters-clear").is_visible() else (page.locator("#active-filters .fchip").first.tap() if phone else page.locator("#active-filters .fchip").first.click())
        pick(page, "#sort-key", "firstSeen"); page.wait_for_timeout(500)
        m1 = page.locator('#cards .card[data-key="leboncoin:m1"]')
        check(m1.count() == 1 and m1.locator(".thumb img").get_attribute("src").endswith("icon-192.png") and m1.locator(".tag-partial").inner_text() == "fiche incomplète"
              and page.locator("#cards .tag-partial").count() == 1 and m1.locator(".thumb img").evaluate("i => i.complete && i.naturalWidth > 0"),
              f"{L} annonce venue d'une alerte e-mail : sa vignette sert d'image, mention « fiche incomplète » sur elle seule")
        check(order(page, 1) == ["leboncoin:m1"] and "date de première vue" in page.locator("#headline").inner_text(), f"{L} tri par date de première vue : la plus récente d'abord")
        hit("#filters-toggle"); page.wait_for_timeout(450)
        hit("#ff-complete"); page.wait_for_timeout(300)
        check(page.locator('#cards .card[data-key="leboncoin:m1"]').count() == 0 and page.evaluate("document.querySelector('#fs-leboncoin').parentElement.textContent").startswith("Leboncoin"),
              f"{L} filtre « Fiche complète » : l'annonce incomplète sort de la liste ; Leboncoin figure parmi les sites")
        hit("#fsheet-reset"); page.keyboard.press("Escape"); page.wait_for_timeout(450)
        check(page.locator("#fsheet").is_hidden() and page.locator("#active-filters").is_hidden() and val(page, "#sort-key") == "firstSeen" and page.evaluate("document.activeElement.id") == "filters-toggle",
              f"{L} Réinitialiser retire les filtres (le tri reste), Échap ferme le panneau et rend le focus au bouton Filtres")
        # ---- detection date: the "Nouveautés" shortcut, the quick choices, the range of days, the dot and the exact date on a card
        check(page.locator("#news-toggle").is_hidden(), f"{L} première visite sur cet appareil : pas de bouton « Nouveautés » (rien à comparer)")
        pick(page, "#sort-key", "cost"); page.wait_for_timeout(300)
        # a previous visit that ended just after the 4th most recent flat was detected: 3 flats are new since then
        base_ms = page.evaluate(SEEN_STATE.replace("ARG", "null"))["times"][3]
        page.evaluate("b => localStorage.setItem('appart.visit.p2', JSON.stringify({ base: b, at: Date.now() }))", base_ms)
        page.reload(); wait_cards(page)
        sn = page.evaluate(SEEN_STATE.replace("ARG", "{ since: %d }" % base_ms))
        news = page.locator("#news-toggle")
        check(len(sn["want"]) == 3 and news.is_visible() and page.locator("#news-n").inner_text() == "3" and (phone or flat(news.inner_text()) == "3 nouvelles") and news.get_attribute("aria-pressed") == "false"
              and sn["when"] in news.get_attribute("aria-label") and page.locator("#filters .filters-main > *:visible").count() == 5 and overflow(page) <= 0,
              f"{L} bouton « Nouveautés » à côté de Filtres : « {flat(news.inner_text())} » depuis la dernière visite ({sn['when']}), sans élargir la page")
        check(sn["dots"] == [k for k in sn["shown"] if k in sn["want"]] and len(sn["dots"]) >= 1, f"{L} cartes : un point discret sur les {len(sn['dots'])} appartements détectés depuis la dernière visite, sur eux seuls")
        check(sn["titles"] and all(re.fullmatch(r"Détectée le \d\d/\d\d/\d{4} à \d\d:\d\d", t) for t in sn["titles"]) and sn["title0"] == sn["expect0"] and sn["focusable"],
              f"{L} « vue depuis … » : la date exacte au survol et au focus, en texte simple (« {sn['title0']} »)")
        shot(page, f"{name}-{scheme}-nouveautes-bouton")
        hit("#news-toggle"); page.wait_for_timeout(500)
        sn = page.evaluate(SEEN_STATE.replace("ARG", "{ since: %d }" % base_ms))
        chips = [flat(t).split("\n")[0] for t in page.locator("#active-filters .fchip").all_inner_texts()]
        check(chips == [f"Depuis ma dernière visite ({sn['when']})"] and news.get_attribute("aria-pressed") == "true" and val(page, "#sort-key") == "firstSeen" and page.locator("#sort-dir").get_attribute("data-dir") == "desc"
              and sn["shown"] == sn["want"] and flat(page.locator("#headline").inner_text()).startswith("3 annonces"),
              f"{L} un clic : puce « {chips[0] if chips else ''} », les 3 nouveautés seules, la plus récente d'abord")
        shot(page, f"{name}-{scheme}-nouveautes-liste")
        hit("#news-toggle"); page.wait_for_timeout(500)
        check(page.locator("#active-filters").is_hidden() and news.get_attribute("aria-pressed") == "false" and val(page, "#sort-key") == "cost" and page.locator("#sort-dir").get_attribute("data-dir") == "asc"
              and page.locator("#cards .card").count() > 3, f"{L} second clic : le filtre est retiré et le tri d'avant (coût) revient")
        hit("#news-toggle"); page.wait_for_timeout(400); (page.locator("#active-filters .fchip").first.tap() if phone else page.locator("#active-filters .fchip").first.click()); page.wait_for_timeout(400)
        check(page.locator("#active-filters").is_hidden() and val(page, "#sort-key") == "cost" and news.get_attribute("aria-pressed") == "false", f"{L} la puce retirée à la main rend aussi le tri d'avant")
        # the sheet: quick choices
        hit("#filters-toggle"); page.wait_for_timeout(500)
        labels = [flat(t) for t in page.locator("#fseen-presets .chip").all_inner_texts()]
        check(labels == ["Aujourd'hui", "Depuis hier", "3 derniers jours", "7 derniers jours", f"Depuis ma dernière visite ({sn['when']})"], f"{L} panneau, groupe Nouveautés : {' · '.join(labels)}")
        hit("#fseen-d7"); page.wait_for_timeout(350)
        d7 = page.evaluate(SEEN_STATE.replace("ARG", "{ days: 7 }"))
        n7 = len(d7["want"])
        check(page.locator("#fseen-d7").is_checked() and flat(page.locator("#fsheet-count").inner_text()) == (f"Voir {n7} appartement{'s' if n7 > 1 else ''}" if n7 else "Aucun appartement")
              and flat(page.locator("#fseen-say").inner_text()).startswith(f"Détectées depuis le {d7['lo']}") and page.locator("#fg-n-seen").inner_text() == "1" and sorted(d7["shown"]) == sorted(d7["want"][:40]),
              f"{L} « 7 derniers jours » : {flat(page.locator('#fseen-say').inner_text())}, compteur en direct ({n7})")
        # a range of days, both included; the quick choice gives way
        page.locator("#fseen-from").fill(sn["day3"]); page.locator("#fseen-to").fill(sn["day0"]); page.locator("#fseen-to").blur(); page.wait_for_timeout(350)
        rg = page.evaluate(SEEN_STATE.replace("ARG", "{ from: '%s', to: '%s' }" % (sn["day3"], sn["day0"])))
        fr = lambda d: f"{d[8:10]}/{d[5:7]}"
        want_chip = f"Détectées le {fr(sn['day0'])}" if sn["day3"] == sn["day0"] else f"Détectées du {fr(sn['day3'])} au {fr(sn['day0'])}"
        dates = page.evaluate("[...document.querySelectorAll('#fseen-from, #fseen-to')].map(i => { const cs = getComputedStyle(i); return [cs.colorScheme, cs.backgroundColor, cs.color, i.type, i.value]; })")
        check(not page.locator("#fseen-d7").is_checked() and len(rg["want"]) >= 4 and sorted(rg["shown"]) == sorted(rg["want"][:40]) and flat(page.locator("#fsheet-count").inner_text()) == f"Voir {len(rg['want'])} appartements"
              and flat(page.locator("#fseen-say").inner_text()).startswith(want_chip), f"{L} plage « du … au … », bornes incluses : {want_chip}, {len(rg['want'])} appartements")
        surface = page.evaluate("(() => { const p = document.createElement('i'); p.style.background = 'var(--surface)'; p.style.color = 'var(--ink)'; document.body.append(p); const cs = getComputedStyle(p), r = [cs.backgroundColor, cs.color]; p.remove(); return r; })()")
        check(all(d[0] == scheme and d[1] == surface[0] and d[2] == surface[1] and d[3] == "date" for d in dates), f"{L} champs de date : thème {'clair' if scheme == 'light' else 'sombre'} (color-scheme {dates[0][0]}, fond {dates[0][1]})")
        small = page.evaluate(SHEET_SMALL)
        if phone:
            check(not small, f"{L} groupe Nouveautés : cibles tactiles >= 44 px" + (": " + "; ".join(small[:8]) if small else ""))
        check(overflow(page) <= 0 and page.locator("#fsheet-body").evaluate("e => e.scrollWidth - e.clientWidth") <= 0, f"{L} groupe Nouveautés : pas de défilement horizontal")
        shot(page, f"{name}-{scheme}-nouveautes-panneau")
        hit("#fsheet-count"); page.wait_for_timeout(500)
        chips = [flat(t).split("\n")[0] for t in page.locator("#active-filters .fchip").all_inner_texts()]
        check(chips == [want_chip], f"{L} puce au-dessus de la liste : « {chips[0] if chips else ''} »")
        page.reload(); wait_cards(page)
        check([flat(t).split("\n")[0] for t in page.locator("#active-filters .fchip").all_inner_texts()] == [want_chip] and page.locator("#fseen-from").input_value() == sn["day3"], f"{L} après rechargement : la plage de dates est gardée")
        (page.locator("#active-filters .fchip").first.tap() if phone else page.locator("#active-filters .fchip").first.click()); page.wait_for_timeout(400)
        check(page.locator("#active-filters").is_hidden() and page.locator("#fseen-from").input_value() == "" and page.locator("#fseen-state").is_hidden(), f"{L} puce retirée : plus de filtre de date, le panneau suit")
        # a filter stored by the former "Nouveautés (moins de 48 h)" chip is kept as "2 derniers jours"
        page.evaluate("localStorage.setItem('appart.view.p2', JSON.stringify({ v: 1, flags: ['fresh'] }))"); page.reload(); wait_cards(page)
        d2 = page.evaluate(SEEN_STATE.replace("ARG", "{ days: 2 }"))
        check([flat(t).split("\n")[0] for t in page.locator("#active-filters .fchip").all_inner_texts()] == [f"Détectées depuis le {d2['lo']}"], f"{L} ancien filtre « Nouveautés (moins de 48 h) » enregistré : repris en « Détectées depuis le {d2['lo']} »")
        page.evaluate("localStorage.removeItem('appart.view.p2')"); page.reload(); wait_cards(page)
        no_junk(page, f"nouveautés {width} px")
        (page.locator("#tabbtn-market").tap() if phone else page.locator("#tabbtn-market").click()); page.wait_for_selector("#market .tile")
        tiles = page.locator("#market .tiles").inner_text()
        check("Appartements en ligne" in tiles and "appartements suivis" in tiles and "nnonces" not in tiles, f"{L} Marché : les tuiles comptent des appartements, pas des annonces")
        check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
        errors = [e for e in errors if not ("AbortError" in e and "maplibre" in e)]     # tiles the map gave up when the test reloaded the page
        check(not errors, f"{L} aucune erreur console ni réseau" + (": " + " | ".join(errors[:3]) if errors else ""))
        fav(page, "b1", False); fav(page, "b3", False)
        ctx.close()


MARKET_POINTS = """async gran => { const m = await import('./static/js/series.js'), u = await import('./static/js/util.js'), S = window.__appart.S;
  const d = await (await fetch('api/market')).json(), pts = m.latest(m.buckets(d.events, gran, +S.now), gran);
  return pts.map(b => ({ x: b.x, stamp: m.stampLabel(b, gran), online: u.fmt0(b.online), neu: u.fmt0(b.new), stock: u.fmt0(b.stock), nstock: b.stock, nnew: b.new, removed: u.fmt0(b.removed) })); }"""
TIP_BOX = """id => { const t = document.querySelector(id + ' .chart-tip'); if (!t || t.hidden) return null; const r = t.getBoundingClientRect(); return [r.left, r.right, innerWidth]; }"""


ROW_N = "+document.querySelector('#market-groups tbody tr').cells[1].textContent.replace(/\\s/g, '')"
AXIS = """(() => { const c = document.querySelector('#market-survival'); if (!c) return null;
  return { xmax: +c.dataset.xmax, clock: c.dataset.clock, ticks: [...c.querySelectorAll('svg text[text-anchor=middle]')].map(t => t.textContent), shade: c.querySelectorAll('svg rect.shade').length,
    risk: [...document.querySelectorAll('#market-atrisk .mk-risk-at')].map(e => [+e.dataset.age, +e.querySelector('b').textContent.replace(/\\s/g, '')]), note: document.querySelector('#market-axis span').textContent, all: !!document.querySelector('#market-axis-all') }; })()"""


def market_fine(browser, base, tmp, servers):
    """Marché: exact figures at the scale chosen (per collection run, per hour, per day) on the chart and in the table;
    every city in the table, curves chosen by the reader; ten score bands. Fixture (24 days of history), both themes."""
    import fixture
    fdb = tmp / "market-fine.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d7.db")}); servers.append(fx)
    fbase = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=fbase + "static/brand/icons/")
    flat = lambda t: t.replace("\u202f", " ").replace("\u00a0", " ")
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        name, L = ("mobile" if phone else "desktop"), f"[marché {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda loc: (loc.tap() if phone else loc.click())
        page.goto(fbase + "#marche"); page.wait_for_selector("#market-online svg path"); page.wait_for_selector("#splash", state="hidden", timeout=8000); page.wait_for_timeout(400)
        grans = page.evaluate("[...document.querySelectorAll('#market-gran button')].map(b => [b.dataset.gran, b.textContent, b.getAttribute('aria-pressed')])")
        check([g[:2] for g in grans] == [["run", "Par collecte"], ["hour", "Par heure"], ["day", "Par jour"]] and [g[0] for g in grans if g[2] == "true"] == ["day"],
              f"{L} échelle de temps : par collecte, par heure, par jour (par jour par défaut avec 24 jours de recul)")
        for gran, tick in (("hour", r"^(\d\d/\d\d )?\d{1,2} h$"), ("run", r"^(\d\d/\d\d )?\d\d:\d\d$"), ("day", r"^\d\d/\d\d$")):
            # (attached, not visible: when nothing arrived or left in the hours shown, the curve is a horizontal line, a path
            # without height that a browser reports as hidden; the wait then timed out although the chart was drawn)
            hit(page.locator(f'#market-gran button[data-gran="{gran}"]')); page.wait_for_selector("#market-online svg path", state="attached"); page.wait_for_timeout(350)
            pts = page.evaluate(MARKET_POINTS, gran)
            ticks = page.evaluate("[...document.querySelectorAll('#market-online svg text[text-anchor=middle]')].map(t => t.textContent)")
            check(len(pts) >= 3 and len(ticks) >= 2 and all(re.match(tick, t) for t in ticks), f"{L} {gran} : {len(pts)} points, graduations à la bonne échelle ({', '.join(ticks[:3])})")
            # the table under the charts lists the same points, the most recent first
            rows = page.evaluate("[...document.querySelectorAll('#market-table tbody tr')].map(r => [...r.cells].map(c => c.textContent))")
            want = [[p["stamp"], p["online"], p["neu"], p["stock"], p["removed"]] for p in reversed(pts)]
            check(rows == want and page.locator("#market-table summary").inner_text() == "Voir les chiffres", f"{L} {gran} : « Voir les chiffres » liste les {len(want)} mêmes points, le plus récent d'abord (« {flat(' | '.join(rows[0]))} »)")
            # readout: the crosshair snaps to the nearest point; the tooltip gives its exact time and figures
            page.locator("#market-online svg").scroll_into_view_if_needed(); page.wait_for_timeout(150)
            b = page.locator("#market-online svg").bounding_box(); ok, seen = True, []
            for frac in (0.25, 0.62, 0.97):
                x, y = b["x"] + b["width"] * frac, b["y"] + b["height"] * 0.4
                (page.touchscreen.tap(x, y) if phone else page.mouse.move(x, y)); page.wait_for_timeout(180)
                at = page.locator("#market-online").get_attribute("data-at"); p = next((q for q in pts if str(q["x"]) == at), None)
                tip = flat(page.locator("#market-online .chart-tip").inner_text()).split("\n") if p else []
                box = page.evaluate(TIP_BOX, "#market-online")
                ok = ok and p is not None and tip[0] == p["stamp"] and tip[1].split(" ")[0:-1] == p["online"].split(" ") and tip[3] == p["neu"] and tip[-2] == p["removed"] and (len(tip) == 7 if not p["nstock"] else (len(tip) == 9 and tip[5] == p["stock"] and "stock initial" in tip[6])) and box and box[0] >= -0.5 and box[1] <= box[2] + 0.5
                seen.append(" ".join(tip[:2]) if tip else "?")
            check(ok and len(set(seen)) == 3, f"{L} {gran} : {'toucher' if phone else 'survol'} = heure exacte et chiffres exacts du point le plus proche, infobulle dans l'écran ({' ; '.join(seen)})")
            if gran == "hour":
                shot(page, f"{name}-{scheme}-marche-lecture")
        # initial stock (found when a site was first read completely) is no arrival: no spike, a grey mark and a caption
        pts = page.evaluate(MARKET_POINTS, "day"); api = page.evaluate("fetch('api/market').then(r => r.json())")
        bars = page.evaluate("[...document.querySelectorAll('#market-new svg path[fill]:not(.mark)')].map(p => p.getBBox().height)")
        note = flat(page.locator("#market-stock").inner_text())
        check(api["n_initial"] > 0 and sum(p["nstock"] for p in pts) == api["n_initial"] and sum(p["nnew"] for p in pts) == api["n_new"]
              and max(p["nnew"] for p in pts) <= 4 and len(bars) == sum(1 for p in pts if p["nnew"]) and page.locator("#market-new svg .mark").count() == sum(1 for p in pts if p["nstock"]),
              f"{L} arrivées : le stock initial ({api['n_initial']} appartements) n'est pas compté comme nouveau, aucun pic à la mise en place (au plus {max(p['nnew'] for p in pts)} par jour), repères gris sous l'axe"
              + f" [{len(bars)} barres, {page.locator('#market-new svg .mark').count()} repères, stock par jour {[p['nstock'] for p in pts if p['nstock']]}, nouveaux ces jours-là {[p['nnew'] for p in pts if p['nstock']]}]")
        check(note.startswith("Stock initial, compté à part") and all(str(o["initial"]) in note for o in api["onboarding"] if o["initial"]) and "hors stock initial" in page.locator("#market .tiles").inner_text(),
              f"{L} légende du stock initial par site (« {note[:90]} »)")
        if phone:
            page.wait_for_timeout(700)
            stays = page.locator("#market-online .chart-tip").is_visible()
            page.locator("#market-time h3").first.tap(); page.wait_for_timeout(200)
            check(stays and page.locator("#market-online .chart-tip").is_hidden(), f"{L} au doigt : l'infobulle reste affichée, un toucher ailleurs la referme")
        else:
            page.mouse.move(5, 5); page.wait_for_timeout(150)
            hidden = page.locator("#market-online .chart-tip").is_hidden()
            page.locator("#market-online svg").focus(); page.keyboard.press("End"); page.keyboard.press("ArrowLeft"); page.wait_for_timeout(150)
            pts = page.evaluate(MARKET_POINTS, "day")
            check(hidden and page.locator("#market-online").get_attribute("data-at") == str(pts[-2]["x"]) and flat(page.locator("#market-online .chart-tip").inner_text()).startswith(pts[-2]["stamp"])
                  and page.locator("#market-online svg").evaluate("e => e.matches(':focus-visible')"), f"{L} clavier : le graphique prend le focus, Fin puis flèche gauche lisent l'avant-dernier point ({pts[-2]['stamp']})")
            page.keyboard.press("Escape")
        check(page.evaluate("localStorage.getItem('appart.marketGran')") == '"day"', f"{L} l'échelle choisie est gardée sur cet appareil")
        # time online. The observation window is said first; by default the curve is what our own watch supports (the
        # flats that arrived while watched, from their first sighting); the axis stops where fewer than 20 flats are
        # watched and never goes beyond 90 days; the age of the listing (publication date of the site) is another view
        sv_api = api["survival"]; win = flat(page.locator("#market-window").inner_text()); how = flat(page.locator("#market-how").inner_text())
        clocks = page.evaluate("[...document.querySelectorAll('#market-clock button')].map(b => [b.dataset.clock, b.textContent, b.getAttribute('aria-pressed')])")
        n_all = page.evaluate(ROW_N)
        check(re.match(r"^Suivi depuis le \d\d/\d\d : \d+(,\d)? (heures?|jours) d'observation\.", win) is not None and clocks == [["observed", "Durée observée par Affût", "true"], ["age", "Âge de l'annonce", "false"]]
              and n_all == sv_api["observed"]["n"] == api["n_new"] and "arrivés pendant le suivi" in how and "stock initial" in how,
              f"{L} durée en ligne : la fenêtre d'observation est dite d'abord (« {win[:48]} ») ; par défaut « Durée observée par Affût », {n_all} appartements arrivés pendant le suivi, stock initial exclu")
        ax = page.evaluate(AXIS)
        check(ax is not None and abs(ax["xmax"] - sv_api["observed"]["days"]) < 0.15 and 0 < ax["xmax"] <= sv_api["axis_cap_days"] and len(ax["ticks"]) >= 2 and len(ax["risk"]) >= 2 and all(a <= ax["xmax"] + 1e-6 and n >= sv_api["min_risk"] for a, n in ax["risk"])
              and ax["note"].startswith("Axe arrêté à "),
              f"{L} durée en ligne : l'axe s'arrête où moins de {sv_api['min_risk']} appartements sont suivis ({ax and ax['xmax']} j, serveur {sv_api['observed']['days']} j, graduations {ax and ax['ticks']}), effectifs suivis sous l'axe {ax and ax['risk']}")
        tile_txt = flat(page.evaluate("[...document.querySelectorAll('#market .tile')].find(t => t.querySelector('.lbl').textContent === 'Durée médiane en ligne').innerText")).split("\n")
        enough = sv_api["observed"]["removed"] >= 10
        check((re.match(r"^(plus de .+|\d+(,\d)? j)$", tile_txt[1]) is not None and "arrivés pendant le suivi" in tile_txt[2]) if enough else (tile_txt[1] == "Pas encore mesurable" and "il en faut 10" in tile_txt[2] and "arrivés pendant le suivi" in tile_txt[2]),
              f"{L} tuile « Durée médiane en ligne » : {'mesurée sur les appartements arrivés pendant le suivi' if enough else 'pas encore mesurable, avec la raison'} (« {tile_txt[1]} », {tile_txt[2][:70]})")
        page.locator("#market-survival-card").scroll_into_view_if_needed(); shot(page, f"{name}-{scheme}-marche-duree-observee", wait=200)
        hit(page.locator('#market-clock button[data-clock="age"]')); page.wait_for_timeout(450)
        ax2 = page.evaluate(AXIS); how2 = flat(page.locator("#market-how").inner_text()); kinds = sv_api["kinds"]
        check(page.evaluate(ROW_N) == sv_api["age"]["n"] == kinds["new"] + kinds["dated"] and how2.startswith("Âge de l'annonce") and f"connue pour {kinds['dated']:,} du stock initial".replace(",", " ") in how2 and (ax2 is None or (abs(ax2["xmax"] - sv_api["age"]["days"]) < 0.15 and ax2["xmax"] <= sv_api["axis_cap_days"])),
              f"{L} « Âge de l'annonce » : {sv_api['age']['n']} appartements ({kinds['dated']} du stock initial datés par leur site), axe jusqu'à {ax2 and ax2['xmax']} j (serveur {sv_api['age']['days']} j), jamais au-delà de {sv_api['axis_cap_days']} j par défaut")
        if ax2 and ax2["all"]:
            hit(page.locator("#market-axis-all")); page.wait_for_timeout(400)
            ax3 = page.evaluate(AXIS)
            check(abs(ax3["xmax"] - sv_api["age"]["full"]) < 0.15 and ax3["shade"] == 1 and "Axe complet" in ax3["note"] and page.locator("#market-axis-all").inner_text() == "Revenir à la plage mesurée",
                  f"{L} « Tout afficher » : axe complet jusqu'à {ax3['xmax']} j, la partie non mesurée est grisée et dite (« {ax3['note'][:80]} »)")
            hit(page.locator("#market-axis-all")); page.wait_for_timeout(300)
        page.locator("#market-survival-card").scroll_into_view_if_needed(); shot(page, f"{name}-{scheme}-marche-age-annonce", wait=200)
        hit(page.locator('#market-clock button[data-clock="observed"]')); page.wait_for_timeout(400)
        sw = page.locator("#market-stock-in")
        if sw.is_visible():
            hit(sw); page.wait_for_timeout(400)
            n_with = page.evaluate(ROW_N)
            check(n_with == n_all + api["n_initial"] == api["n_listings"] and "durées sous-estimées" in page.locator("#market-stock-switch").inner_text(),
                  f"{L} durée en ligne : stock initial exclu par défaut ({n_all} appartements), inclus sur demande ({n_with}), compté depuis notre premier relevé et dit sous-estimé")
        # (the checks below count every flat: the switch stays on)
        # breakdown by city: every city in the table, curves chosen by the reader
        pick(page, "#market-dim", "city"); page.wait_for_timeout(500)
        n_city = page.evaluate("new Set(window.__appart.S.groups.filter(g => g.firstSeen).map(g => g.l.city)).size")
        rows = page.evaluate("[...document.querySelectorAll('#market-groups tbody tr')].map(r => [r.dataset.name, r.querySelector('input').checked, +r.cells[1].textContent, +r.cells[3].textContent])")
        chips = page.locator("#market-legend .mk-chip").count(); cap = flat(page.locator("#market-caption").inner_text())
        check(len(rows) == n_city and [r[2] for r in rows] == sorted((r[2] for r in rows), reverse=True) and sum(r[1] for r in rows) == chips,
              f"{L} villes : les {n_city} villes sont dans le tableau, triées par nombre d'appartements ; {chips} cochées")
        check(0 < chips <= 6 and all(r[3] >= 5 for r in rows if r[1]) and cap.startswith(f"{chips} ville{'s' if chips > 1 else ''} affichée{'s' if chips > 1 else ''} sur {n_city} ; les autres sont regroupées sous « Autres villes »"),
              f"{L} villes : par défaut les mieux documentées qui atteignent 5 retraits, légende exacte (« {cap[:62]} »)")
        paths = page.locator("#market-survival svg path").count()
        color0 = page.locator("#market-legend .mk-chip .linekey").first.evaluate("e => getComputedStyle(e).borderTopColor")
        add = max((r for r in rows if not r[1]), key=lambda r: r[3])          # the unticked city with the most removals observed
        hit(page.locator(f'#market-groups tr[data-name="{add[0]}"] input')); page.wait_for_timeout(500)
        cap2 = flat(page.locator("#market-caption").inner_text())
        skip_txt = page.locator("#market-skipped").inner_text() if page.locator("#market-skipped").count() else ""     # ticked, not drawn: too few removals, or never 20 flats watched together
        colors = page.evaluate("[...document.querySelectorAll('#market-legend .mk-chip .linekey')].map(e => getComputedStyle(e).borderTopColor)")
        check(page.locator("#market-legend .mk-chip").count() == chips + 1 and (add[0] in skip_txt if add[3] < 5 else (page.locator("#market-survival svg path").count() >= paths + 1 or add[0] in skip_txt)) and cap2.startswith(f"{chips + 1} villes affichées sur {n_city}")
              and colors[0] == color0 and len(set(colors)) == len(colors), f"{L} villes : cocher {add[0]} l'ajoute ({'sa courbe est tracée' if add[0] not in skip_txt else f'{add[3]} retraits : annoncée « non tracé », sans courbe trompeuse'}), couleurs distinctes, les autres ne changent pas de couleur, légende à jour")
        shot(page, f"{name}-{scheme}-marche-villes")
        page.reload(); page.wait_for_selector("#market-online svg path"); page.wait_for_selector("#splash", state="hidden", timeout=8000)
        pick(page, "#market-dim", "city"); page.wait_for_timeout(500)
        check(page.locator(f'#market-groups tr[data-name="{add[0]}"] input').is_checked() and page.locator("#market-legend .mk-chip").count() == chips + 1, f"{L} villes : le choix des courbes est gardé après rechargement")
        hit(page.locator(f'#market-legend .mk-chip[data-name="{add[0]}"]')); page.wait_for_timeout(400)
        check(page.locator("#market-legend .mk-chip").count() == chips, f"{L} villes : toucher une ville de la légende retire sa courbe")
        # sites: nothing truncated either (every flat counted: the switch is not kept across a reload)
        # the switch is hidden when there is no initial stock to add (nothing to include): only a visible one is clicked
        if page.locator("#market-stock-in").is_visible() and not page.locator("#market-stock-in").is_checked():
            hit(page.locator("#market-stock-in")); page.wait_for_timeout(300)
        pick(page, "#market-dim", "source"); page.wait_for_timeout(400)
        n_src = page.evaluate("new Set(window.__appart.S.groups.filter(g => g.firstSeen).flatMap(g => g.members.map(m => m.source))).size")
        check(page.locator("#market-groups tbody tr").count() == n_src, f"{L} sites : les {n_src} sites sont dans le tableau")
        # by site the unit is the publication on that site, said in full; a curve stops where fewer than 20 of ITS flats are watched
        unit = flat(page.locator("#market-unit").inner_text()) if page.locator("#market-unit").count() else ""
        pubs = page.evaluate("""(() => { const S = window.__appart.S, n = {}; for (const g of S.groups) { const seen = new Set();
          for (const m of g.members) { const k = (g.kind === 'lots' && m.dup && m.dup.flat != null ? m.dup.flat : '') + '|' + m.source; if (seen.has(k)) continue; seen.add(k); n[m.source] = (n[m.source] || 0) + 1; } } return Object.values(n).reduce((a, b) => a + b, 0); })()""")
        site_rows = page.evaluate("[...document.querySelectorAll('#market-groups tbody tr')].map(r => [...r.cells].map(c => c.textContent.replace(/\\s/g, ' ')))")
        heads = page.evaluate("[...document.querySelectorAll('#market-groups thead th')].map(t => t.textContent)")
        risk = page.evaluate("[...document.querySelectorAll('#market-atrisk-groups tbody td[data-age]')].map(c => [+c.dataset.age, +c.textContent.replace(/\\s/g, ''), c.classList.contains('thin')])")
        cell_ok = lambda c: c == "pas mesurable" or re.match(r"^\d+ % \(\d+ à \d+\)$", c) is not None
        check("durée de vie d'une publication sur ce site" in unit and "disparu de tous les sites" in unit and sum(int(r[1].replace(" ", "")) for r in site_rows) == pubs and heads[0] == "Site" and "publiés sur le site" in heads[1]
              and all(cell_ok(c) for r in site_rows for c in r[5:]) and all(r[4] == "pas mesurable" and all(c == "pas mesurable" for c in r[5:]) for r in site_rows if int(r[3]) < 5)
              and all(thin or n >= sv_api["min_risk"] for _, n, thin in risk) and "intervalle de confiance" in page.locator("#market-reading").inner_text()
              and page.evaluate("[...document.querySelectorAll('#market [title]')].every(e => !/[<>]/.test(e.getAttribute('title')))"),
              f"{L} sites : l'unité est la publication sur le site, dite en clair ({pubs} publications comptées, un appartement par site) ; chaque valeur a son intervalle ou « pas mesurable » ; sous l'axe, les effectifs suivis par site ({len(risk)} cases, grisées sous {sv_api['min_risk']})")
        shot(page, f"{name}-{scheme}-marche-sites")
        # score: ten bands of 10 points, an ordered ramp, bands switched on and off
        pick(page, "#market-dim", "score"); page.wait_for_timeout(500)
        bands = page.evaluate("[...document.querySelectorAll('#market-groups tbody tr')].map(r => r.dataset.name)")
        ramp = page.evaluate("""[...document.querySelectorAll('#market-legend .mk-chip .linekey')].map(e => { const m = getComputedStyle(e).borderTopColor.match(/\\d+/g).map(Number); return 0.2126 * m[0] + 0.7152 * m[1] + 0.0722 * m[2]; })""")
        mono = all(a > b for a, b in zip(ramp, ramp[1:])) if scheme == "light" else all(a < b for a, b in zip(ramp, ramp[1:]))
        check(bands == ["0 à 9", "10 à 19", "20 à 29", "30 à 39", "40 à 49", "50 à 59", "60 à 69", "70 à 79", "80 à 89", "90 à 100"] and page.locator("#market-legend .mk-chip[aria-pressed=true]").count() == 10 and mono,
              f"{L} score : dix tranches de 10 points dans le tableau, même vides ; dégradé ordonné du plus {'clair au plus foncé' if scheme == 'light' else 'sombre au plus lumineux'}")
        paths = page.locator("#market-survival svg path").count()
        # the bands that have a curve: at least 5 removals and 20 flats watched together (they are the rows of the table of flats watched per group)
        drawn = page.evaluate("[...document.querySelectorAll('#market-atrisk-groups tbody tr')].map(r => r.dataset.name)")
        if drawn:
            hit(page.locator(f'#market-legend .mk-chip[data-name="{drawn[0]}"]')); page.wait_for_timeout(450)
            check(page.locator("#market-survival svg path").count() == paths - 1 and page.locator(f'#market-legend .mk-chip[data-name="{drawn[0]}"]').get_attribute("aria-pressed") == "false"
                  and flat(page.locator("#market-caption").inner_text()).startswith("9 tranches affichées sur 10") and not page.locator(f'#market-groups tr[data-name="{drawn[0]}"] input').is_checked(),
                  f"{L} score : toucher la tranche {drawn[0]} masque sa courbe ({paths} → {paths - 1} tracés), le tableau garde ses dix lignes")
            shot(page, f"{name}-{scheme}-marche-scores")
            hit(page.locator(f'#market-groups tr[data-name="{drawn[0]}"] input')); page.wait_for_timeout(400)
            check(page.locator("#market-survival svg path").count() == paths, f"{L} score : la case du tableau remet la courbe")
        # fine readout of the step curve: every step can be read, not only whole days
        if not page.locator("#market-survival svg").count():    # no band has 20 flats watched together: no curve by band, and it is said
            check("appartements suivis en même temps" in page.locator("#market-survival-card").inner_text(), f"{L} score : aucune tranche n'a 20 appartements suivis en même temps, aucune courbe tracée, et c'est dit")
            pick(page, "#market-dim", "all"); page.wait_for_timeout(500)
        sv = page.locator("#market-survival svg"); sv.scroll_into_view_if_needed(); b = sv.bounding_box(); stamps = set()
        for frac in (0.2, 0.35, 0.5, 0.65, 0.8):               # the axis covers a few days only (where enough flats are watched)
            x, y = b["x"] + b["width"] * frac, b["y"] + 80
            (page.touchscreen.tap(x, y) if phone else page.mouse.move(x, y)); page.wait_for_timeout(120)
            stamps.add(page.locator("#market-survival").get_attribute("data-at"))
        tip = flat(page.locator("#market-survival .chart-tip").inner_text()); box = page.evaluate(TIP_BOX, "#market-survival")
        check(len(stamps) >= 2 and None not in stamps and "% encore en ligne" in tip and tip.startswith("Après ") and box and box[0] >= -0.5 and box[1] <= box[2] + 0.5,
              f"{L} courbe de maintien : valeur exacte au point le plus proche (« {tip.splitlines()[0]} », {tip.splitlines()[1]})")
        # distribution of the scores per site: one strip per site, counts that add up, the same numbers in the table
        page.locator("#market-dist").scroll_into_view_if_needed(); page.wait_for_timeout(200)
        want = page.evaluate("""(() => { const S = window.__appart.S, out = {}; for (const g of S.groups) { if (g.status === 'removed') continue; const seen = new Set();
          for (const m of g.members) { if (m.status === 'removed' || seen.has(m.source)) continue; seen.add(m.source); const o = out[m.source] ||= { n: 0, cut: 0, bands: Array(10).fill(0) };
            o.n++; if (g.result.cut) o.cut++; else o.bands[Math.min(9, Math.floor(g.result.score / 10))]++; } } return out; })()""")
        DIST = """[...document.querySelectorAll('#dist-rows .dist-row')].map((r, i) => { const t = document.querySelectorAll('#dist-table tbody tr')[i]; return { source: r.dataset.source,
          bars: [...r.querySelectorAll('rect')].map(b => +b.dataset.count), med: r.querySelector('.dist-med').textContent, cells: [...t.cells].map(c => c.textContent.replace(/\\s/g, '')) }; })"""
        got = page.evaluate(DIST)
        meds = [float(g["med"]) for g in got if g["med"] != "–"]
        check(sorted(g["source"] for g in got) == sorted(want) and all(g["bars"] == want[g["source"]]["bands"] and int(g["cells"][1]) == want[g["source"]]["n"] and int(g["cells"][3]) == want[g["source"]]["cut"]
                                                                    and sum(g["bars"]) + int(g["cells"][3]) == int(g["cells"][1]) and [int(c) for c in g["cells"][10:]] == g["bars"] for g in got) and meds == sorted(meds, reverse=True),
              f"{L} scores par site : une bande par site ({', '.join(g['source'] for g in got)}), rangées par médiane ; barres + exclues = total pour chacun ; le tableau « Voir les chiffres » donne les mêmes nombres")
        what = flat(page.locator("#dist-what").inner_text()); total = sum(w["n"] for w in want.values())
        hit(page.locator('#dist-unit button[data-on="false"]')); page.wait_for_timeout(250)
        flats_n = sum(int(g["cells"][1]) for g in page.evaluate(DIST)); n_groups = page.evaluate("window.__appart.S.groups.filter(g => g.status !== 'removed').length")
        hit(page.locator('#dist-scope button[data-on="true"]')); page.wait_for_timeout(250)
        mine = page.evaluate(DIST); n_mine = page.evaluate("window.__appart.S.groups.filter(g => g.status !== 'removed' && !g.result.cut).length")
        hit(page.locator('#dist-scope button[data-on="false"]')); hit(page.locator('#dist-unit button[data-on="true"]')); hit(page.locator('#dist-scale button[data-on="true"]')); page.wait_for_timeout(250)
        check(what.startswith(f"{total} publication") and flats_n == n_groups < total + 1 and sum(int(g["cells"][1]) for g in mine) == n_mine and all(g["cells"][3] == "0" for g in mine)
              and "en part" in page.locator("#dist-what").inner_text() and page.evaluate(DIST)[0]["bars"] == got[0]["bars"] and "Fiche incomplète" in page.locator("#dist-caveat").inner_text() and "Position approximative" in page.locator("#dist-caveat").inner_text()
              and page.evaluate("[...document.querySelectorAll('#dist-table thead th')].map(t => t.textContent).slice(4, 6)") == ["Position approximative", "Fiches incomplètes"],
              f"{L} scores par site : {total} publications par défaut (dit en clair), {flats_n} en « une par appartement », {n_mine} « dans mes filtres » (sans les exclues) ; échelle en part ; deux réserves distinctes, position approximative et fiche incomplète")
        strip = page.locator("#dist-rows .dist-strip").first; sb = strip.locator("svg").bounding_box(); k = max(range(10), key=lambda i: got[0]["bars"][i])
        x, y = sb["x"] + sb["width"] * (4 + k * 31.2 + 15.6) / 320, sb["y"] + sb["height"] * 0.5
        (page.touchscreen.tap(x, y) if phone else page.mouse.move(x, y)); page.wait_for_timeout(200)
        tip = flat(strip.locator(".chart-tip").inner_text()); box = page.evaluate(TIP_BOX, "#dist-rows .dist-strip")
        ok_key = True
        if not phone:
            strip.locator("svg").focus(); page.keyboard.press("End"); page.keyboard.press("ArrowLeft")
            ok_key = strip.get_attribute("data-at") == "8" and "80 à 89" in strip.locator(".chart-tip").inner_text()
        check(strip.get_attribute("data-at") is not None and f"{got[0]['bars'][k]} publication" in tip and f"{k * 10} à" in tip and box and box[0] >= -0.5 and box[1] <= box[2] + 0.5 and ok_key,
              f"{L} scores par site : lecture exacte d'une tranche au {'toucher' if phone else 'survol et au clavier'} (« {tip.splitlines()[0]} : {tip.splitlines()[1]} »), infobulle dans l'écran")
        shot(page, f"{name}-{scheme}-marche-scores-par-site")
        no_junk(page, f"marché {width} px")
        check(overflow(page) <= 0 and not errors, f"{L} pas de défilement horizontal, aucune erreur" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()
    # real data: more cities than the table shows at first -> search field and "voir toutes les villes"
    ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, user_agent=PHONE_UA)
    page = ctx.new_page(); page.goto(base + "#marche"); page.wait_for_selector("#market .tile"); page.wait_for_selector("#splash", state="hidden", timeout=8000)
    api = page.evaluate("fetch('api/market').then(r => r.json())"); sv_api = api["survival"]; kinds = sv_api["kinds"]; seen = []
    for clock in ("observed", "age"):
        page.locator(f'#market-clock button[data-clock="{clock}"]').tap(); page.wait_for_timeout(500)
        ax = page.evaluate(AXIS); seen.append((clock, page.evaluate(ROW_N), ax["xmax"] if ax else None, sv_api[clock]["days"]))
    how = page.locator("#market-how").inner_text().replace(" ", "").replace(" ", "")
    watch_days = sv_api["window_days"]
    check(all(n == sv_api[c]["n"] and (x is None or (abs(x - d) < 0.15 and x <= sv_api["axis_cap_days"])) for c, n, x, d in seen) and sv_api["observed"]["full"] <= watch_days + 0.01 and sv_api["age"]["full"] <= sv_api["published_max_days"] + watch_days + 0.01
          and (not kinds["implausible"] or f"{kinds['implausible']} dont la date de publication remonte à plus de {sv_api['published_max_days']} jours" in how),
          f"[marché 390 px, données réelles] durée en ligne après {watch_days:.1f} j de suivi : axe par défaut {[(c, x) for c, _, x, _ in seen]} (serveur {[d for *_, d in seen]}), aucun âge de plus de {sv_api['published_max_days']} j retenu"
          + f" ({kinds['implausible']} appartements à date de publication invraisemblable traités comme stock sans date, {kinds['dated']} datés, {kinds['undated']} sans date, {kinds['new']} arrivés pendant le suivi)")
    page.locator("#market-survival-card").scroll_into_view_if_needed(); page.wait_for_timeout(200); page.screenshot(path=str(SHOTS / "mobile-light-marche-age-annonce-reel.png"))
    page.locator('#market-clock button[data-clock="observed"]').tap(); page.wait_for_timeout(400)
    pick(page, "#market-dim", "city"); page.wait_for_timeout(600)
    n_city = page.evaluate("new Set(window.__appart.S.groups.filter(g => g.firstSeen).map(g => g.l.city || 'Ville inconnue')).size")
    if page.locator("#market-stock-in").is_visible():       # hidden when there is no initial stock to include
        page.locator("#market-stock-in").tap(); page.wait_for_timeout(400)          # every flat, as counted below
    pick(page, "#market-dim", "all"); page.wait_for_timeout(500)
    if page.locator("#market-survival svg").count() and page.locator("#market-survival svg path").first.get_attribute("d").count("V") > 3:
        # removals a few hours after the first sighting: the curve steps between whole days, and each step can be read
        sv = page.locator("#market-survival svg"); sv.scroll_into_view_if_needed(); b = sv.bounding_box()
        steps = [float(x) for x in re.findall(r"H([\d.]+)V", page.locator("#market-survival svg path[stroke]").first.get_attribute("d"))]
        hits = []
        for px in steps[1:6]:                                   # tap exactly where the curve steps down
            page.touchscreen.tap(b["x"] + px, b["y"] + 80); page.wait_for_timeout(80)
            hits.append((page.locator("#market-survival").get_attribute("data-at") or "", page.locator("#market-survival .chart-tip").inner_text().replace("\n", " ")))
        frac = [t for at, t in hits if "." in at]
        check(len(hits) > 0 and (len(frac) > 0 or all(float(at).is_integer() for at, _ in hits if at)) and all("% encore en ligne" in t for _, t in hits),
              f"[marché 390 px, données réelles] courbe de maintien : valeur lisible à chaque marche, pas seulement aux jours entiers ({len(frac)} sur {len(hits)} entre deux jours, « {(frac or [t for _, t in hits])[0][:60]} »)")
    pick(page, "#market-dim", "city"); page.wait_for_timeout(600)
    if n_city > 12:
        first = page.locator("#market-groups tbody tr").count()
        page.locator("#market-more").tap(); page.wait_for_timeout(400)
        every = page.locator("#market-groups tbody tr").count()
        name = page.locator("#market-groups tbody tr").nth(every - 1).get_attribute("data-name")
        page.locator("#market-more").tap(); page.locator("#market-search").fill(name[:5].lower()); page.wait_for_timeout(400)
        found = page.evaluate("[...document.querySelectorAll('#market-groups tbody tr')].map(r => r.dataset.name)")
        check(first == 12 and every == n_city and name in found and len(found) < n_city and page.locator("#market-search").evaluate("e => e === document.activeElement"),
              f"[marché 390 px, données réelles] {n_city} villes : 12 lignes d'abord, « Voir toutes les villes » les montre toutes, la recherche trouve {name} ({len(found)} ligne(s))")
        check(overflow(page) <= 0, "[marché 390 px, données réelles] pas de défilement horizontal")
        page.screenshot(path=str(SHOTS / "mobile-light-marche-villes-reelles.png"))
    ctx.close()


SORT_EXPECTED = """([key, dir, parking]) => { const S = window.__appart.S, val = { cost: g => g.l.total_cost_month ?? g.l.rent, drive: g => g.l.drive && g.l.drive.mid }[key];
  const live = S.groups.filter(g => !g.result.cut && g.status !== 'removed' && (!parking || !['no', 'nearby'].includes(g.l.parking))), sign = dir === 'asc' ? 1 : -1;
  return live.map(g => ({ k: g.key, v: val(g) ?? null, s: g.result.score })).sort((a, b) => (a.v == null) - (b.v == null) || (a.v == null ? 0 : sign * (a.v - b.v)) || b.s - a.s || (a.k < b.k ? -1 : 1)).map(x => [x.k, x.v]); }"""
MENU_COLORS = """id => { const tok = n => { const e = document.createElement('i'); e.style.color = `var(${n})`; document.body.append(e); const c = getComputedStyle(e).color; e.remove(); return c; };
  const pop = document.querySelector(`#${id}-list`).parentElement, cs = e => getComputedStyle(e), sel = pop.querySelector('[aria-selected=true]'), opt = pop.querySelector('[aria-selected=false]'), grp = pop.querySelector('.msel-group');
  return { bg: cs(pop).backgroundColor, fg: cs(opt).color, grp: grp ? cs(grp).color : null, selBg: cs(sel).backgroundColor, selFg: cs(sel).color, surface3: tok('--surface-3'), text: tok('--text'), muted: tok('--text-3'), soft: tok('--brand-soft'),
    scheme: cs(document.documentElement).colorScheme, rows: [...pop.querySelectorAll('[role=option]')].map(o => o.getBoundingClientRect().height), box: (r => [r.left, r.top, r.right, r.bottom, innerWidth, innerHeight])(pop.getBoundingClientRect()) }; }"""


def _ratio(a, b):
    lum = lambda c: (lambda v: 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2])([(x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4) for x in [int(n) / 255 for n in re.findall(r"\d+", c)[:3]]])
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def sorting(browser, base):
    """The whole filtered set is sorted, then shown batch by batch: order checked across four batches of 40, after a
    change of direction and of filter. The « Trier par » menu (not a native select): theme, keyboard, phone sheet."""
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        name, L = ("mobile" if phone else "desktop"), f"[tri {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda loc: (loc.tap() if phone else loc.click())
        page.goto(base); wait_cards(page)
        # ---- the menu
        hit(page.locator("#sort-key")); page.wait_for_timeout(450)
        c = page.evaluate(MENU_COLORS, "sort-key")
        check(page.locator("#sort-key-list").is_visible() and page.locator("select#sort-key").count() == 0 and page.locator("#sort-key").get_attribute("aria-expanded") == "true"
              and page.evaluate("document.activeElement.id") == "sort-key-list" and page.locator("#sort-key-list [aria-selected=true]").inner_text().strip() == "Score global",
              f"{L} « Trier par » : un menu de la page (liste d'options), ouvert au clic, le choix courant coché")
        groups = page.evaluate("[...document.querySelectorAll('#sort-key-list .msel-group')].map(e => e.textContent)")
        check(groups == ["Score et critères", "Valeurs"], f"{L} menu : deux groupes, {' / '.join(groups)}")
        r1, r2, r3 = _ratio(c["fg"], c["bg"]), _ratio(c["grp"], c["bg"]), _ratio(c["selFg"], c["selBg"])
        check(c["bg"] == c["surface3"] and c["fg"] == c["text"] and c["grp"] == c["muted"] and c["selBg"] == c["soft"] and c["scheme"] == scheme and min(r1, r2, r3) >= 4.5
              and (scheme == "light" or _ratio(c["bg"], "rgb(255,255,255)") > 10),
              f"{L} menu : fond et texte viennent des jetons du thème {'sombre' if scheme == 'dark' else 'clair'} ({c['bg']} / {c['fg']}), contrastes {r1:.1f}, {r2:.1f} (titres de groupe) et {r3:.1f} (choix coché) ; color-scheme {c['scheme']}")
        if phone:
            check(abs(c["box"][0]) < 1 and abs(c["box"][2] - c["box"][4]) < 1 and abs(c["box"][3] - c["box"][5]) < 1 and min(c["rows"]) >= 44, f"{L} menu : feuille en bas de l'écran, lignes de {round(min(c['rows']))} px")
        else:
            check(c["box"][0] >= 0 and c["box"][2] <= c["box"][4] and c["box"][3] <= c["box"][5], f"{L} menu : liste sous le bouton, entièrement dans la fenêtre")
        shot(page, f"{name}-{scheme}-tri-menu")
        if not phone:
            # keyboard: type-ahead, arrows, Home / End, Enter; Escape closes and gives the focus back
            page.keyboard.press("t"); page.keyboard.press("e"); a1 = page.locator("#sort-key-list .active").get_attribute("data-value")
            page.keyboard.press("End"); a2 = page.locator("#sort-key-list .active").get_attribute("data-value")
            page.keyboard.press("Home"); page.keyboard.press("ArrowDown"); page.keyboard.press("ArrowDown"); a3 = page.locator("#sort-key-list .active").get_attribute("data-value")
            page.keyboard.press("Escape"); page.wait_for_timeout(200)
            closed = page.locator("#sort-key-list").is_hidden() and page.evaluate("document.activeElement.id") == "sort-key" and val(page, "#sort-key") == "score"
            page.keyboard.press("ArrowDown"); page.wait_for_timeout(250); page.keyboard.type("temps en"); page.keyboard.press("Enter"); page.wait_for_timeout(500)
            check(a1 == "drive" and a2 == "rating" and a3 == "c:paris" and closed and val(page, "#sort-key") == "drive" and page.evaluate("document.activeElement.id") == "sort-key" and page.locator("#sort-key-list").is_hidden()
                  and "temps en voiture" in page.locator("#headline").inner_text(),
                  f"{L} menu au clavier : saisie « te » → Temps en voiture, Fin, Début, flèches ; Échap ferme et rend le focus ; flèche bas rouvre, « temps en » + Entrée choisit")
            hit(page.locator("#sort-key")); page.wait_for_timeout(300); page.mouse.click(300, 120); page.wait_for_timeout(250)
            check(page.locator("#sort-key-list").is_hidden(), f"{L} menu : un clic en dehors le ferme")
        else:
            page.locator('#sort-key-list [data-value="drive"]').tap(); page.wait_for_timeout(500)
            check(val(page, "#sort-key") == "drive" and page.locator("#sort-key-list").is_hidden(), f"{L} menu : toucher une ligne choisit et referme la feuille")
        native = page.evaluate("""[...document.querySelectorAll('select')].map(s => { const o = s.querySelector('option'); return [getComputedStyle(s).backgroundColor, o ? getComputedStyle(o).backgroundColor : '', o ? getComputedStyle(o).color : '']; })""")
        tok = page.evaluate(MENU_COLORS.replace("const pop =", "return { surface3: tok('--surface-3'), text: tok('--text') }; const pop ="), "sort-key")
        check(len(native) > 0 and all(n[1] == tok["surface3"] and n[2] == tok["text"] and n[0] not in ("rgba(0, 0, 0, 0)", "transparent") for n in native),
              f"{L} listes natives restantes ({len(native)} : statut de suivi des cartes) : fond et texte des options pris aux jetons du thème")
        # ---- order across batches
        n_live = page.evaluate("window.__appart.S.groups.filter(g => !g.result.cut && g.status !== 'removed').length")
        if n_live < 130:
            check(True, f"{L} ordre sur plusieurs lots : non vérifié ici, {n_live} appartements seulement (il en faut plus de 120)")
        else:
            def rendered(batches=3):
                for _ in range(batches):
                    if not page.locator("#more-btn").is_visible():      # fewer than four batches in the filtered set
                        break
                    page.locator("#more-btn").scroll_into_view_if_needed(); hit(page.locator("#more-btn")); page.wait_for_timeout(250)
                return page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => c.dataset.key)")
            def verify(what, key, direction, parking=False):
                got, exp = rendered(), page.evaluate(SORT_EXPECTED, [key, direction, parking])
                vals = dict((k, v) for k, v in exp); seq = [vals[k] for k in got if vals.get(k) is not None]; sign = 1 if direction == "asc" else -1
                mono = all(sign * (b - a) >= 0 for a, b in zip(seq, seq[1:])); edges = [seq[i] for i in (39, 40, 79, 80, 119, 120) if i < len(seq)]
                check(len(got) == min(160, len(exp)) and got == [k for k, _ in exp[:160]] and mono, f"{L} {what} : 4 lots de 40 (ou tous) = les {len(got)} premiers de l'ordre attendu sur {len(exp)}, valeurs monotones aux frontières des lots ({edges})")
            pick(page, "#sort-key", "cost"); page.wait_for_timeout(500)
            verify("tri par coût total croissant", "cost", "asc")
            y = page.evaluate("scrollY"); hit(page.locator("#sort-dir")) if not phone else page.locator("#sort-dir").evaluate("e => e.click()"); page.wait_for_timeout(600)
            check(page.locator("#cards .card").count() == 40 and page.evaluate("scrollY") < min(y, 600), f"{L} changer l'ordre repart du premier lot, en haut de la liste (défilement {y} → {page.evaluate('scrollY')})")
            verify("ordre inversé (décroissant)", "cost", "desc")
            page.locator("#ff-parking").evaluate("e => e.click()"); page.wait_for_timeout(600)
            check(page.locator("#cards .card").count() == 40 and page.evaluate("scrollY") < 600, f"{L} changer un filtre repart du premier lot, en haut de la liste")
            verify("avec le filtre Parking", "cost", "desc", True)
            note = page.locator("#cards .card .sort-note").first.inner_text().replace("\n", " ")
            check("Coût total" in note and page.locator("#cards .card .sort-note:visible").count() == page.locator("#cards .card").count(), f"{L} chaque carte dit la valeur lue par le tri (« {note} »)")
            pick(page, "#sort-key", "c:cost"); page.wait_for_timeout(500)
            sub = page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => { const g = window.__appart.S.byKey.get(c.dataset.key); return [g.result.subs.cost.sub, g.l.total_cost_month ?? g.l.rent]; })")
            tied = [v for s_, v in sub if s_ == 1]
            check([s_ for s_, _ in sub] == sorted((s_ for s_, _ in sub), reverse=True) and tied == sorted(tied), f"{L} tri par la note du coût : à note égale ({len(tied)} à 100 %), le moins cher d'abord, pas l'ordre du score global")
            page.locator("#ff-parking").evaluate("e => e.click()")
        check(overflow(page) <= 0 and not errors, f"{L} pas de défilement horizontal, aucune erreur" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()


def mapclusters(browser, tmp, servers):
    """Carte: flats too close on the screen (or at the very same place) are one bubble with their count; a click lists
    them in a floating card (a bottom sheet on a phone). Fixture plus seven flats placed at the centre of one commune."""
    import fixture
    fdb = tmp / "map-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d8.db")}); servers.append(fx)
    fbase = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=fbase + "static/brand/icons/", stack=True)
    flat = lambda t: t.replace(" ", " ").replace(" ", " ")
    B = "window.__appart.map.bubbles()"
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        name, L = ("mobile" if phone else "desktop"), f"[carte {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda loc: (loc.tap() if phone else loc.click())
        page.goto(fbase + "#carte"); page.wait_for_selector("#splash", state="hidden", timeout=8000); wait_map(page)
        box = page.locator("#map").bounding_box()
        at = lambda b: (box["x"] + b["x"], box["y"] + b["y"])
        touch = lambda b: (page.touchscreen.tap(*at(b)) if phone else page.mouse.click(*at(b)))
        def overlaps(bs):
            return [(a["id"], c["id"]) for i, a in enumerate(bs) for c in bs[i + 1:] if ((a["x"] - c["x"]) ** 2 + (a["y"] - c["y"]) ** 2) ** 0.5 < a["r"] + c["r"] - 2]
        n_flats = page.evaluate("window.__appart.S.groups.filter(g => !g.result.cut && g.status !== 'removed' && g.l.lat != null).length")
        bad = []
        for zoom in (9, 11, 12.5, 14, 16):
            page.evaluate(f"window.__appartMap.jumpTo({{center: [2.19, 48.93], zoom: {zoom}}})"); page.wait_for_timeout(250)
            bs = page.evaluate(B)
            if overlaps(bs) or sum(b["count"] for b in bs) != n_flats or min(b["r"] for b in bs) < 12 or max(b["r"] for b in bs) > 20:
                bad.append((zoom, len(bs), overlaps(bs)[:2], sum(b["count"] for b in bs)))
        ms = page.evaluate("window.__appart.map.ms()")
        check(not bad, f"{L} à 5 niveaux de zoom : aucune bulle n'en recouvre une autre (tolérance 2 px), chaque appartement est dans une seule bulle ({n_flats} en tout), bulles de 24 à 40 px" + (f" : {bad}" if bad else ""))
        check(ms < 16, f"{L} regroupement recalculé en {ms:.1f} ms (cible : moins de 16 ms)")
        page.evaluate("window.__appartMap.jumpTo({center: [2.19, 48.93], zoom: 11.5})"); wait_map(page)
        shot(page, f"{name}-{scheme}-carte-bulles")
        # the stack at the centre of the commune: one bubble at any zoom, a dashed ring, said in the legend
        page.evaluate("window.__appartMap.jumpTo({center: [2.1892, 48.9262], zoom: window.__appartMap.getMaxZoom()})"); wait_map(page)
        bs = page.evaluate(B); st = next((b for b in bs if b["count"] >= 7 and b["colocated"]), None)
        rings = page.evaluate("window.__appartMap.querySourceFeatures('approx').length")
        legend = page.evaluate("document.querySelector('#map-layers').textContent")
        check(st is not None and st["approx"] and st["count"] == 7 and rings >= 1 and "position approximative (centre de la commune)" in legend and "plusieurs appartements" in legend,
              f"{L} sept appartements au centre de la commune : une seule bulle « 7 » même au zoom maximal ({page.evaluate('window.__appartMap.getZoom()'):.0f}), anneau pointillé, expliqué dans la légende")
        if not phone:
            page.mouse.move(*at(st)); page.wait_for_timeout(250)
            tip = flat(page.locator(".map-tip").inner_text())
            check("7 appartements au même endroit" in tip and "de 1 " in tip and "€" in tip and "position approximative" in tip
                  and page.evaluate("window.__appartMap.getFeatureState({source: 'listings', id: " + json.dumps(st["id"]) + "}).hover") is True, f"{L} survol d'une bulle regroupée : mise en avant et infobulle « {tip} »")
        touch(st); page.wait_for_timeout(500)
        card = page.locator("#map-cluster")
        rows = page.evaluate("[...document.querySelectorAll('#map-cluster .mc-row')].map(r => ({ key: r.querySelector('.mc-open').dataset.key, text: r.querySelector('.mc-txt').innerText, score: +r.querySelector('.ring b').textContent, img: !!r.querySelector('img'), star: !!r.querySelector('.fav') }))")
        scores = [r["score"] for r in rows]
        check(card.is_visible() and len(rows) == 7 and sorted(r["key"] for r in rows) == sorted(st["keys"]) and "7 appartements au même endroit" in page.locator("#mc-title").inner_text()
              and scores == sorted(scores, reverse=True) and all(r["img"] and r["star"] and "€" in r["text"] and "m²" in r["text"] and "Bois-Clairet" in r["text"] and "position approximative (centre de la commune)" in r["text"] for r in rows)
              and page.locator("#mc-zoom").count() == 0 and page.locator(".mc-note").is_visible(),
              f"{L} clic sur la bulle : carte flottante de 7 lignes (vignette, coût, surface, pièces, ville, score, étoile), triées comme la liste, mention « position approximative », pas de « Zoomer ici » puisque le zoom ne les séparerait pas")
        cb = card.bounding_box(); vw, vh = page.viewport_size["width"], page.viewport_size["height"]
        if phone:
            check(abs(cb["x"]) < 1 and abs(cb["width"] - vw) < 1 and cb["y"] + cb["height"] <= vh - 60 and cb["y"] > 80, f"{L} sur téléphone : feuille en bas de l'écran, au-dessus des onglets ({round(cb['height'])} px)")
        else:
            mw = page.locator(".map-wrap").bounding_box(); sx, sy = at(st)
            check(cb["x"] >= mw["x"] and cb["x"] + cb["width"] <= mw["x"] + mw["width"] and cb["y"] >= mw["y"] and cb["y"] + cb["height"] <= mw["y"] + mw["height"]
                  and not (cb["x"] < sx < cb["x"] + cb["width"] and cb["y"] < sy < cb["y"] + cb["height"]) and page.locator(".mc-arrow").is_visible(),
                  f"{L} sur ordinateur : carte ancrée à côté de la bulle, entièrement dans la carte, flèche vers la bulle")
        no_junk(page, f"carte flottante {width} px")
        shot(page, f"{name}-{scheme}-carte-bulle-ouverte")
        if not phone:
            for _ in range(20):
                page.keyboard.press("Tab")
            inside = page.evaluate("document.querySelector('#map-cluster').contains(document.activeElement)")
            page.keyboard.press("Escape"); page.wait_for_timeout(200)
            check(inside and card.is_hidden(), f"{L} le focus reste dans la carte flottante (20 tabulations), Échap la ferme")
            touch(st); page.wait_for_timeout(400)
        # favourite star and detail from a row
        n_fav = page.evaluate("window.__appart.S.groups.filter(g => window.__appart.S.states[g.key] && (window.__appart.S.states[g.key].favs || []).length).length")
        hit(page.locator("#map-cluster .mc-row .fav").first); page.wait_for_timeout(500)
        check(page.locator("#map-cluster .mc-row .fav").first.get_attribute("aria-pressed") == "true" and page.locator("#fav-count").inner_text() == str(n_fav + 1), f"{L} étoile d'une ligne : favori ajouté sans quitter la carte")
        hit(page.locator("#map-cluster .mc-row .fav").first); page.wait_for_timeout(300)
        hit(page.locator("#map-cluster .mc-open").first); page.wait_for_selector("#sheet.open .details", timeout=10000)
        check(card.is_hidden() and page.locator("#sheet .details").is_visible(), f"{L} clic sur une ligne : la fiche détaillée s'ouvre")
        (page.locator("#sheet-close").tap() if phone else page.keyboard.press("Escape")); page.wait_for_timeout(500)
        # a bubble of flats that are only close: the card offers to zoom
        page.evaluate("window.__appartMap.jumpTo({center: [2.19, 48.93], zoom: 10})"); wait_map(page)
        bs = page.evaluate(B); near = max((b for b in bs if not b["colocated"]), key=lambda b: b["count"])
        z0 = page.evaluate("window.__appartMap.getZoom()")
        touch(near); page.wait_for_timeout(500)
        n_rows = page.locator("#map-cluster .mc-row").count()
        ok_open = card.is_visible() and n_rows == min(50, near["count"]) and str(near["count"]) in page.locator("#mc-title").inner_text() and "proches" in page.locator("#mc-title").inner_text() and page.locator("#mc-zoom").is_visible()
        closed_again = True
        if not phone:                                                                             # (on a phone the sheet covers the bubble)
            touch(near); page.wait_for_timeout(500); closed_again = card.is_hidden()              # a second click on the same bubble closes
            touch(near); page.wait_for_timeout(500)
        hit(page.locator("#mc-zoom")); page.wait_for_timeout(1200); wait_map(page)
        check(ok_open and closed_again and card.is_hidden() and page.evaluate("window.__appartMap.getZoom()") > z0 + 0.5 and len(page.evaluate(B)) >= len(bs) and not overlaps(page.evaluate(B)),
              f"{L} bulle de {near['count']} appartements proches : {n_rows} lignes, un second clic referme, « Zoomer ici » rapproche la carte (zoom {z0:.1f} → {page.evaluate('window.__appartMap.getZoom()'):.1f}) et les sépare")
        # "voir dans la liste": a temporary filter of the list page
        page.evaluate("window.__appartMap.jumpTo({center: [2.1892, 48.9262], zoom: 19})"); wait_map(page)
        st = next(b for b in page.evaluate(B) if b["count"] == 7 and b["colocated"])
        touch(st); page.wait_for_timeout(400); hit(page.locator("#mc-list")); page.wait_for_selector("#cards .card"); page.wait_for_timeout(400)
        chip = flat(page.locator("#active-filters .fchip").first.inner_text()).split("\n")[0]
        check(page.locator("#tab-list").is_visible() and page.locator("#cards .card").count() == 7 and chip == "7 appartements d'un point de la carte" and sorted(order(page, 20)) == sorted(st["keys"]),
              f"{L} « Voir dans la liste » : la page Annonces montre ces 7 appartements, filtre temporaire en puce (« {chip} »)")
        hit(page.locator("#active-filters .fchip").first); page.wait_for_timeout(400)
        check(page.locator("#cards .card").count() > 7 and page.locator("#active-filters").is_hidden(), f"{L} la puce retirée, toute la liste revient")
        (page.locator("#tabbtn-map").tap() if phone else page.locator("#tabbtn-map").click()); wait_map(page)
        # filters apply to the map; the selected flat marks the bubble that holds it
        # (the bubbles are counted once the map has regrouped them: a loaded machine can take longer than a fixed pause)
        total = f"{B}.reduce((n, b) => n + b.count, 0)"
        settle = lambda n: page.wait_for_function(f"{total} === {n}", timeout=5000)
        page.locator("#ff-parking").evaluate("e => e.click()")
        want = page.evaluate("window.__appart.S.groups.filter(g => !g.result.cut && g.status !== 'removed' && g.l.lat != null && !['no', 'nearby'].includes(g.l.parking)).length")
        try: settle(want)
        except Exception: pass
        got = page.evaluate(total)
        page.locator("#ff-parking").evaluate("e => e.click()")
        try: settle(n_flats)
        except Exception: pass
        back = page.evaluate(total)
        check(got == want < n_flats and back == n_flats, f"{L} le filtre Parking s'applique à la carte ({got} appartements regroupés sur {want} attendus, {back} sur {n_flats} sans le filtre)")
        if not phone:
            page.evaluate("window.__appartMap.jumpTo({center: [2.1892, 48.9262], zoom: 13})"); wait_map(page)
            st = next(b for b in page.evaluate(B) if b["count"] >= 7)
            page.locator(f'.mini[data-key="{st["keys"][2]}"]').scroll_into_view_if_needed(); page.locator(f'.mini[data-key="{st["keys"][2]}"]').hover(); page.wait_for_timeout(200)
            hov = page.evaluate("id => window.__appartMap.getFeatureState({source: 'listings', id}).hover", st["id"])
            page.evaluate("k => window.__appart.map.select(k, false)", st["keys"][2]); page.wait_for_timeout(300)
            sel = page.evaluate("id => (window.__appartMap.querySourceFeatures('listings').find(f => f.properties.key === id) || { properties: {} }).properties.sel", st["id"])
            page.evaluate("window.__appart.map.select(null, false)")
            check(hov is True and sel is True, f"{L} une annonce de la liste rangée dans une bulle : sa bulle est mise en avant au survol et marquée quand elle est sélectionnée")
            # keyboard: one focusable point per bubble, arrows between them, Enter opens, Escape gives the focus back
            keys = page.locator(".map-key"); n_keys = keys.count()
            active = "document.activeElement.dataset.id || ''"
            page.locator(f'.map-key[data-id="{st["id"]}"]').focus(); a0 = page.evaluate(active)
            last = page.evaluate("document.activeElement === document.activeElement.parentElement.lastElementChild")
            page.keyboard.press("ArrowLeft" if last else "ArrowRight"); a1 = page.evaluate(active); page.keyboard.press("ArrowRight" if last else "ArrowLeft"); a2 = page.evaluate(active)
            moved = a1 if (a0 == a2 == st["id"]) else st["id"]
            vis = page.evaluate("document.activeElement.matches('.map-key:focus-visible') && !document.querySelector('.map-tip').hidden")
            label = page.evaluate("document.activeElement.getAttribute('aria-label')")
            page.keyboard.press("Enter"); page.wait_for_timeout(400)
            opened = card.is_visible() and page.locator("#map-cluster .mc-row").count() == st["count"] and page.evaluate("document.querySelector('#map-cluster').contains(document.activeElement)")
            page.keyboard.press("Escape"); page.wait_for_timeout(250)
            check(n_keys == len([b for b in page.evaluate(B) if 0 < b["x"] < box["width"] and 0 < b["y"] < box["height"]]) and moved != st["id"] and vis and f"{st['count']} appartements" in label and opened and card.is_hidden()
                  and page.evaluate("document.activeElement.dataset.id") == st["id"] and page.evaluate("document.querySelectorAll('.map-key[tabindex=\"0\"]').length") == 1,
                  f"{L} clavier : {n_keys} points atteignables (un seul dans l'ordre de tabulation, flèches entre eux), focus visible et infobulle, Entrée ouvre la carte flottante, Échap rend le focus au point"
                  + f" [{n_keys} / {len([b for b in page.evaluate(B) if 0 < b['x'] < box['width'] and 0 < b['y'] < box['height']])}, {[a0, a1, a2]}, {vis}, {label[:30]}, {opened}, {page.evaluate('document.activeElement.dataset.id')}, {page.evaluate('document.querySelectorAll(`.map-key[tabindex=\"0\"]`).length')}]")
        errors = [e for e in errors if "AbortError" not in e]            # tiles the map gave up when the test jumped elsewhere
        check(overflow(page) <= 0 and not errors, f"{L} pas de défilement horizontal, aucune erreur" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()


def dups(browser, tmp, servers):
    """One flat published several times at several prices: one card showing the cheapest publication, the others named
    with their price gap; star, status and short link of a non-primary publication land on that card."""
    import fixture
    fdb = tmp / "dups-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d5.db")}); servers.append(fx)
    base = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=base + "static/brand/icons/")
    conn = sqlite3.connect(fdb)
    ids = dict(conn.execute("SELECT source_id, id FROM listings WHERE source_id IN ('b1', 'i1')").fetchall())
    feat = conn.execute("SELECT data FROM features WHERE listing_id=?", (ids["b1"],)).fetchone()[0]
    photos = conn.execute("SELECT photos FROM listings WHERE id=?", (ids["b1"],)).fetchone()[0]
    # a third publication of the flat b1 / i1: an aggregator copy, 70 EUR dearer than the cheapest, with a very long site-side title
    conn.execute("INSERT INTO listings(source, source_id, origin, url, title, rent_cc, surface, rooms, city, postal_code, insee, lat, lon, photos, status, first_seen_at, last_seen_at, updated_at, floor) "
                 "VALUES ('jinka', 'j9', 'agence-du-centre', 'https://example.org/jinka/j9', 'Appartement 4 pièces 80 m² Valmont-sur-Seine', 1520, 80, 4, 'Valmont-sur-Seine', '78901', '78991', 48.9405, 2.16, ?, 'active', "
                 "'2026-11-11T10:00:00Z', '2026-11-12T08:00:00Z', '2026-11-11T10:00:00Z', 2)", (photos,))
    j9 = conn.execute("SELECT id FROM listings WHERE source_id='j9'").fetchone()[0]
    conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?, '2026-11-12T10:00:00Z', 1, 'dup-1', ?)", (j9, feat))
    conn.execute("INSERT INTO listing_history(listing_id, changed_at, field, old_value, new_value) VALUES (?, '2026-11-11T10:00:00Z', 'rent_cc', 'null', '1520')", (j9,))
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (1, 'same', 3, '2026-11-12T10:00:00Z', '2026-11-12T10:00:00Z')")
    conn.executemany("INSERT INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, updated_at) VALUES (?, 1, ?, 'photos', 4, 0.93, '2026-11-12T10:00:00Z')",
                     [(ids["b1"], j9), (ids["i1"], ids["b1"]), (j9, ids["b1"])])
    conn.commit(); conn.close()
    flat = lambda t: t.replace("\u00a0", " ").replace("\u202f", " ")
    api = lambda path: json.loads(urllib.request.urlopen(base + path).read())
    put = lambda path, body: urllib.request.urlopen(urllib.request.Request(base + path, data=json.dumps(body).encode(), method="PUT", headers={"Content-Type": "application/json"})).read()
    listing = {l["key"]: l for l in api("api/listings")["listings"]}
    n_flats = len({l["dup_group"] or l["key"] for l in listing.values()})
    check(listing["bienici:b1"]["dup"]["primary"] is True and listing["inli:i1"]["dup"]["primary"] is False and listing["jinka:j9"]["dup"]["n"] == 3 and len(listing) == n_flats + 2,
          f"[doublons] l'API nomme l'annonce principale (la moins chère en ligne) : {len(listing)} annonces pour {n_flats} biens")
    # a star and a status put on the dearer in'li copy, before any page is opened (as if set before the grouping existed)
    put("api/favourite", {"profile": "p2", "source": "inli", "source_id": "i1", "on": True})
    put("api/state", {"source": "inli", "source_id": "i1", "status": "visite_prevue"})

    for scheme, width, name in (("light", 1400, "desktop"), ("light", 390, "mobile"), ("dark", 390, "mobile")):
        L = f"[doublons {width} px {scheme}]"
        phone = width < 500
        ctx = new_ctx(browser, viewport={"width": width, "height": 900 if not phone else 844}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors: list = []; watch(page, errors)
        page.goto(base); wait_cards(page)
        while page.locator('#cards .card[data-key="dup-1"]').count() == 0 and page.locator("#more-btn").is_visible():
            page.locator("#more-btn").click(); page.wait_for_timeout(200)
        card = page.locator('#cards .card[data-key="dup-1"]')
        n_cards = page.evaluate("window.__appart.S.groups.length")
        check(card.count() == 1 and page.locator('#cards .card[data-key^="inli:i1"], #cards .card[data-key^="jinka:j9"], #cards .card[data-key^="bienici:b1"]').count() == 0 and n_cards == n_flats,
              f"{L} une seule carte pour les 3 publications du même bien ; {n_cards} biens comptés pour {len(listing)} annonces")
        pubs = flat(card.locator(".pubs").inner_text()); price = flat(card.locator(".price").inner_text())
        check(pubs == "Publiée 3 fois : aussi à 1 490 € sur in'li (+40 €), à 1 520 € sur Jinka (+70 €)" and "loyer CC 1 450 €" in price.replace("\n", " "),
              f"{L} carte : prix de l'annonce la moins chère, et « {pubs} »")
        page.evaluate("document.querySelectorAll('#cards .thumb img').forEach(i => { i.loading = 'eager'; })"); page.wait_for_timeout(600)
        r = page.evaluate(CARD_LAYOUT)
        box = page.evaluate("(() => { const c = document.querySelector('#cards .card[data-key=\"dup-1\"]'), p = c.querySelector('.pubs').getBoundingClientRect(), b = c.querySelector('.body').getBoundingClientRect(); return [p.left >= b.left - 1, p.right <= b.right + 1, p.height]; })()")
        check(r["nbad"] == 0 and overflow(page) <= 0 and box[0] and box[1] and box[2] > 0, f"{L} mise en page : la ligne des publications tient dans la carte (hauteur {box[2]:.0f} px), rien hors boîte ni coupé, pas de défilement horizontal"
              + (": " + " | ".join(r["bad"]) if r["bad"] else ""))
        check(card.locator(".fav").get_attribute("aria-pressed") == "true" and card.locator("select").input_value() == "visite_prevue",
              f"{L} favori et statut posés sur une publication non principale (in'li) : visibles sur la carte du bien")
        links = card.locator(".actions a.btn.src").all_inner_texts()
        check(links == ["Voir sur Bien'ici", "Voir sur in'li", "Voir sur Jinka"], f"{L} un lien par publication, la principale d'abord : {links}")
        page.evaluate("document.querySelector('#cards .card[data-key=\"dup-1\"]').scrollIntoView({ block: 'start' }); window.scrollBy(0, -90)"); shot(page, f"{name}-{scheme}-doublons-carte", wait=300)
        # the short link of the dearer copy opens the flat's card
        page.goto(f"{base}a/{listing['jinka:j9']['code']}"); wait_cards(page, splash=False); page.wait_for_selector("#sheet .price", timeout=10000); page.wait_for_timeout(700)
        sheet = page.locator("#sheet")
        rows = [flat(t) for t in sheet.locator(".src-row").all_inner_texts()]
        check(page.evaluate("window.__appart.S.byCode.get(location.hash.slice(3)).key") == "dup-1" and "loyer CC 1 450 €" in flat(sheet.locator(".price").first.inner_text()).replace("\n", " ")
              and flat(sheet.locator(".pubs").first.inner_text()).startswith("Publiée 3 fois"),
              f"{L} lien court d'une publication non principale (a/{listing['jinka:j9']['code']}) : ouvre la fiche du bien, au prix le plus bas")
        check(len(rows) == 3 and "1 450 €, prix affiché, en ligne" in rows[0] and "1 490 €, +40 €, en ligne" in rows[1] and "1 520 €, +70 €, en ligne" in rows[2]
              and "Même bien publié plusieurs fois" in flat(sheet.inner_text()) and "4 photos identiques" in flat(sheet.inner_text()),
              f"{L} fiche : chaque publication avec son site, son prix et l'écart ({' | '.join(x.replace(chr(10), ' ') for x in rows)}), et la raison du regroupement")
        hist = flat(sheet.locator("section", has_text="Historique du loyer").inner_text())
        check("Bien'ici" in hist and "in'li" in hist and "Jinka" in hist, f"{L} fiche : l'historique des prix garde une ligne par publication")
        no_junk(page, f"fiche d'un bien publié 3 fois ({width} px)")
        check(overflow(page) <= 0 and not errors, f"{L} fiche : pas de défilement horizontal, aucune erreur" + (f" ({errors[:2]})" if errors else ""))
        sheet.locator(".src-list").scroll_into_view_if_needed(); shot(page, f"{name}-{scheme}-doublons-fiche", wait=300)
        if name == "desktop":
            page.goto(base + "#favoris"); page.wait_for_selector(".fcard", timeout=8000); page.wait_for_timeout(300)
            check(page.locator(".fcard").count() == 1 and page.locator(".fcard").get_attribute("data-key") == "dup-1" and flat(page.locator(".fcard .pubs").inner_text()).startswith("Publiée 3 fois"),
                  f"{L} page Favoris : le favori posé sur la copie in'li est la fiche du bien, avec ses publications")
            # un-star from the flat's card: the star of the non-primary publication is the one removed
            page.locator(".fcard .fav").click(); page.wait_for_timeout(600)
            favs = [k for k, v in api("api/state")["states"].items() if v.get("favs")]
            check(favs == [], f"{L} retirer l'étoile depuis la carte du bien retire celle de la publication in'li (restants : {favs})")
            put("api/favourite", {"profile": "p2", "source": "inli", "source_id": "i1", "on": True})
        ctx.close()
    # the cheapest publication goes: the next one becomes the card, the flat stays online
    conn = sqlite3.connect(fdb)
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-12T08:30:00Z' WHERE source_id='b1'")
    conn.commit(); conn.close()
    time.sleep(5.2)
    ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, user_agent=PHONE_UA)
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    while page.locator('#cards .card[data-key="dup-1"]').count() == 0 and page.locator("#more-btn").is_visible():
        page.locator("#more-btn").tap(); page.wait_for_timeout(200)
    card = page.locator('#cards .card[data-key="dup-1"]')
    pubs = flat(card.locator(".pubs").inner_text())
    check(card.count() == 1 and not card.evaluate("e => e.classList.contains('is-removed')") and pubs == "Publiée 3 fois : aussi à 1 520 € sur Jinka (+30 €), à 1 450 € sur Bien'ici (−40 €, retirée)"
          and card.locator(".fav").get_attribute("aria-pressed") == "true" and not errors,
          f"[doublons 390 px] la publication la moins chère est retirée : le bien reste en ligne, la carte passe à la suivante (« {pubs} »), le favori reste")
    shot(page, "mobile-light-doublons-apres-retrait", wait=300)
    ctx.close()


def merged_gallery(browser, tmp, servers):
    """A flat published twice whose publications do not show the same photos: the card's carousel and the full-screen
    viewer show the union (one entry per distinct picture, best copy), and the viewer says which publication a photo is from."""
    import fixture
    fdb = tmp / "gallery-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d9.db")}); servers.append(fx)
    base = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=base + "static/brand/icons/")
    u = base + "static/brand/icons/"
    own = {"b1": ["icon-512.png", "icon-192.png"], "i1": ["icon-512.png?copie=inli", "apple-touch-icon-180.png", "icon-192.png?copie=inli"]}
    # fingerprints as the backend's dedup step stores them: i1 holds a larger copy of b1's first photo (1 bit apart), a
    # smaller copy of its second one, and one photo b1 does not have
    fp = {"icon-512.png": ("00ff00ff00ff00ff", 512), "icon-512.png?copie=inli": ("00ff00ff00ff00fe", 1024),
          "icon-192.png": ("123456789abcdef0", 192), "icon-192.png?copie=inli": ("123456789abcdef0", 96), "apple-touch-icon-180.png": ("0f0f0f0f33333333", 180)}
    conn = sqlite3.connect(fdb)
    ids = dict(conn.execute("SELECT source_id, id FROM listings WHERE source_id IN ('b1', 'i1')").fetchall())
    for sid, names in own.items():
        conn.execute("UPDATE listings SET photos=? WHERE source_id=?", (json.dumps([u + n for n in names]), sid))
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (1, 'same', 2, 'x', 'x')")
    conn.executemany("INSERT INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, updated_at, flat_id) VALUES (?, 1, ?, 'photos', 2, 0.93, 'x', ?)",
                     [(ids["b1"], ids["i1"], min(ids.values())), (ids["i1"], ids["b1"], min(ids.values()))])
    conn.executemany("INSERT INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at) VALUES (?,?,'ok',?,?,?,?,?,0,'x')",
                     [(ids[sid], u + n, fp[n][0], fp[n][0], fp[n][1], fp[n][1], fp[n][1] * 100) for sid, names in own.items() for n in names])
    # a third publication, on SeLoger, whose 2 pictures the server never received (it never asks that site): they cannot
    # be compared. The host does not exist and the test browser answers for it itself: nothing is ever asked to SeLoger.
    loose = ["https://img.seloger.invalid/a.png", "https://img.seloger.invalid/b.png"]
    feat = conn.execute("SELECT data FROM features WHERE listing_id=?", (ids["b1"],)).fetchone()[0]
    conn.execute("INSERT INTO listings(source, source_id, url, title, rent_cc, surface, rooms, city, postal_code, insee, lat, lon, photos, status, first_seen_at, last_seen_at, updated_at) "
                 "VALUES ('seloger', 's9', 'https://example.org/seloger/s9', 'Appartement 4 pièces 80 m² Valmont-sur-Seine', 1500, 80, 4, 'Valmont-sur-Seine', '78901', '78991', 48.9405, 2.16, ?, 'active', "
                 "'2026-11-11T10:00:00Z', '2026-11-12T08:00:00Z', '2026-11-11T10:00:00Z')", (json.dumps(loose),))
    s9 = conn.execute("SELECT id FROM listings WHERE source_id='s9'").fetchone()[0]
    conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?, '2026-11-12T10:00:00Z', 1, 'dup-1', ?)", (s9, feat))
    conn.execute("INSERT INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, updated_at, flat_id) VALUES (?, 1, ?, 'description', 0, 0.95, 'x', ?)", (s9, ids["b1"], min(ids.values())))
    conn.execute("UPDATE dup_groups SET n_members=3")
    conn.commit(); conn.close()
    icon = (WEB / "static" / "brand" / "icons" / "icon-192.png").read_bytes()
    api = lambda path: json.loads(urllib.request.urlopen(base + path).read())
    listing = {l["key"]: l for l in api("api/listings")["listings"]}
    b1, i1 = listing["bienici:b1"], listing["inli:i1"]
    union = [u + "icon-512.png?copie=inli", u + "apple-touch-icon-180.png", u + "icon-192.png"]
    full = api("api/listing?key=bienici:b1")
    check(full["photos_merged"] == union + loose and (b1["photo_count_merged"], b1.get("photo_count_main"), b1.get("photo_count_hidden")) == (5, 3, 2) and "photos_merged" not in b1
          and b1["photos"] == [u + n for n in own["b1"]] and i1["photos"] == [u + n for n in own["i1"]] and listing["seloger:s9"]["photos"] == loose,
          f"[galerie fusionnée] API : 2 + 3 + 2 photos ; la fiche reçoit l'union ({len(full['photos_merged'] or [])} photos : 3 images distinctes comparées, puis les 2 de SeLoger non comparées), la liste ses seuls nombres, chaque annonce garde les siennes")
    for width, name in ((1400, "desktop"), (390, "mobile")):
        L = f"[galerie fusionnée {width} px]"
        phone = width < 500
        ctx = new_ctx(browser, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors: list = []; watch(page, errors)
        page.route("**://img.seloger.invalid/**", lambda route: route.fulfill(status=200, content_type="image/png", body=icon))
        page.goto(base); wait_cards(page)
        while page.locator('#cards .card[data-key="dup-1"]').count() == 0 and page.locator("#more-btn").is_visible():
            page.locator("#more-btn").click(); page.wait_for_timeout(200)
        card = page.locator('#cards .card[data-key="dup-1"]')
        card.scroll_into_view_if_needed()
        count = card.locator(".thumb .count").inner_text().replace("\u00a0", " ")
        src = card.locator(".thumb img").get_attribute("src")
        tb = card.evaluate("c => { const t = c.querySelector('.thumb').getBoundingClientRect(), k = c.querySelector('.thumb .count').getBoundingClientRect(); return k.left >= t.left - 1 && k.right <= t.right + 1; }")
        check(count == "1 / 3 + 2 photos non comparées" and src == u + "icon-512.png" and tb,
              f"{L} carte : le compteur donne l'union comparée, les photos non comparées à part (« {count} » pour 2 photos propres), il tient dans la photo ; première photo de l'annonce affichée")
        # the second own photo is the third of the union: the carousel goes on from where it is, through the whole union
        steps = []
        for _ in range(3):
            card.locator(".thumb .ph-nav.next").click(); page.wait_for_timeout(350)
            steps.append((card.locator(".thumb .count").inner_text(), card.locator(".thumb img").get_attribute("src")))
        check([(c.split(" + ")[0], s) for c, s in steps] == [("2 / 3", union[1]), ("3 / 3", union[2]), ("1 / 3", union[0])] and all(c.endswith("+ 2 photos non comparées") for c, _ in steps),
              f"{L} carte : les flèches parcourent les 3 photos comparées de l'union, meilleure copie de chacune, sans les 2 non comparées ({[s[0] for s in steps]})")
        card.locator(".thumb .thumb-open").click(); page.wait_for_selector(".gallery-full:not([hidden])", timeout=5000); page.wait_for_timeout(300)
        seen = []
        for k in range(3):
            page.evaluate(f"(() => {{ const s = document.querySelector('.gf-strip'); s.scrollLeft = {k} * s.clientWidth; s.dispatchEvent(new Event('scroll')); }})()"); page.wait_for_timeout(350)
            note = page.locator(".gf-note")
            seen.append((page.locator(".gf-count").inner_text(), note.inner_text() if note.is_visible() else None))
            if k == 1:
                shot(page, f"{name}-light-galerie-fusionnee", wait=200)
        check(seen == [("1 / 3", "Aussi dans l'annonce in'li"), ("2 / 3", "Photo de l'annonce in'li"), ("3 / 3", "Aussi dans l'annonce in'li")],
              f"{L} visionneuse : 3 photos, avec la mention de l'annonce d'où vient chacune ({seen})")
        box = page.evaluate("(() => { const n = document.querySelector('.gf-note').getBoundingClientRect(); return [n.left >= 0, n.right <= innerWidth, n.height]; })()")
        check(box[0] and box[1] and box[2] > 0 and overflow(page) <= 0, f"{L} visionneuse : la mention tient dans l'écran (hauteur {box[2]:.0f} px), pas de défilement horizontal")
        # the photos never compared: kept, on request, after a separator, counted apart
        more = page.locator(".gf-more")
        offered = more.is_visible() and more.inner_text()
        more.click(); page.wait_for_timeout(500)
        got = (page.locator(".gf-count").inner_text(), page.locator(".gf-note").inner_text(), page.locator(".gf-slide").count(), page.locator(".gf-more").is_visible(),
               page.locator(".gf-thumb.gf-loose-first").count(), page.locator(".gf-slide img").nth(3).get_attribute("src"))
        check(offered == "Voir aussi les 2 photos non comparées" and got == ("Non comparée 1 / 2", "Photos de l'annonce SeLoger, non comparées — peuvent répéter les précédentes", 5, False, 1, loose[0]),
              f"{L} visionneuse : « {offered} » ouvre les photos de SeLoger après les autres, sous leur mention, comptées à part ({got[0]})")
        shot(page, f"{name}-light-galerie-non-comparees", wait=200)
        page.locator(".gf-close").click(); page.wait_for_load_state("networkidle"); page.wait_for_timeout(200)      # no picture still loading when the page changes
        page.goto(f"{base}a/{i1['code']}"); wait_cards(page, splash=False); page.wait_for_selector("#sheet .price", timeout=10000); page.wait_for_timeout(700)
        strip = page.locator("#sheet .gallery .photos img")
        srcs = [strip.nth(k).get_attribute("src") for k in range(strip.count())]
        btn = page.locator("#sheet .gallery .loose-more")
        check(srcs == union and len(page.locator("#sheet .src-row").all_inner_texts()) == 3 and btn.count() == 1 and btn.inner_text() == "Voir aussi les 2 photos non comparées"
              and page.locator("#sheet .gallery .counter").inner_text() == "1 / 3 + 2 photos non comparées" and overflow(page) <= 0 and not errors,
              f"{L} fiche du bien : la galerie montre les 3 photos comparées de l'union et propose les 2 autres, les 3 annonces d'origine restent listées, aucune erreur" + (f" ({errors[:2]})" if errors else ""))
        ctx.close()


def raillines(browser, base):
    """Carte: every rail line (RER, Transilien, tramway, métro) in its official colour, per-line switches in the legend,
    the lines of the selected flat's journeys highlighted, the lines of a station on hover or tap."""
    ref = json.loads(urllib.request.urlopen(base + "api/geo/lines", timeout=10).read())
    if not (ref.get("geojson") or {}).get("features"):
        # the demo data have no rail-line geometry (data_dir/lines.geojson, built by data/build/build_lines.py)
        return skip("[lignes]", "aucune ligne ferrée dans les données (api/geo/lines sans geojson : lines.geojson absent du répertoire de données)")
    feats = {f["properties"]["name"]: f["properties"] for f in ref["geojson"]["features"]}
    rgb = lambda hx: "rgb(%d, %d, %d)" % tuple(int(hx[i:i + 2], 16) for i in (1, 3, 5))
    FILTER = "window.__appartMap.getFilter('lines-line')[2][1]"
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        L = f"[lignes {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda loc: (loc.tap() if phone else loc.click())
        t0 = time.time()
        page.goto(base + "#carte"); page.wait_for_selector("#splash", state="hidden", timeout=8000); wait_map(page)
        layers = page.evaluate("['rail','lines-case','lines-line','stations-small','stations','stations-letter'].filter(l => window.__appartMap.getLayer(l))")
        n_src = page.evaluate("window.__appartMap.getSource('lines').serialize().data.features.length")
        check(len(layers) == 6 and n_src == len(feats) >= 16, f"{L} calques des lignes présents ({', '.join(layers)}), {n_src} lignes dans la source")
        modes = {f["mode"] for f in feats.values()}
        check(modes == {"rer", "transilien", "train", "tram", "metro"} and all(n in feats for n in ("RER A", "RER E", "Transilien J", "Transilien L", "Train V", "T2", "Métro 1", "Métro 14")),
              f"{L} RER, Transilien, train régional (Train V), tramway et métro tous présents ({len(feats)} lignes)")
        shot(page, f"lignes-{width}-{scheme}-carte")
        if phone or not page.evaluate("document.querySelector('#map-layers details').open"):
            hit(page.locator("#map-layers summary")); page.wait_for_timeout(250)
        chips = page.evaluate("[...document.querySelectorAll('#map-layers .line-chip')].map(b => ({ id: b.dataset.line, name: b.getAttribute('aria-label'), on: b.getAttribute('aria-pressed'), bg: getComputedStyle(b.firstChild).backgroundColor, bd: getComputedStyle(b.firstChild).borderTopColor, w: b.getBoundingClientRect().width }))")
        groups = page.evaluate("[...document.querySelectorAll('#map-layers .lines-mode')].map(g => [g.dataset.mode, g.querySelectorAll('.line-chip').length])")
        check(len(chips) == len(feats) and [g[0] for g in groups] == ["rer", "transilien", "train", "tram", "metro"] and all(c["on"] == "true" for c in chips),
              f"{L} légende : {len(chips)} interrupteurs de ligne groupés par mode ({', '.join(f'{m} {n}' for m, n in groups)}), tous allumés par défaut")
        wrong = [c["name"] for c in chips if rgb(feats[c["name"]]["color"]) not in (c["bg"], c["bd"])]
        check(not wrong, f"{L} pictogrammes aux couleurs des données (RER A {feats['RER A']['color']}, ligne J {feats['Transilien J']['color']})" + (": " + ", ".join(wrong[:6]) if wrong else ""))
        if phone:
            check(all(c["w"] >= 40 for c in chips), f"{L} interrupteurs de ligne d'au moins 40 px sur téléphone")
        shot(page, f"lignes-{width}-{scheme}-legende")
        t2 = feats["T2"]["id"]
        hit(page.locator(f"#map-layers .line-chip[data-line='{t2}']")); page.wait_for_timeout(200)
        vis = page.evaluate(FILTER)
        check(t2 not in vis and len(vis) == len(feats) - 1 and page.locator(f".line-chip[data-line='{t2}']").get_attribute("aria-pressed") == "false", f"{L} un clic sur T2 le retire de la carte, les autres restent")
        hit(page.locator("#lines-hide-all")); page.wait_for_timeout(200)
        n_st = page.evaluate("window.__appartMap.getSource('stations').serialize().data.features.filter(f => !f.properties.big).length")
        check(page.evaluate(FILTER) == [] and n_st == 0, f"{L} « Tout masquer » : plus aucune ligne ni petite gare")
        hit(page.locator("#map-layers .lines-mode[data-mode='rer'] .lines-mode-name")); page.wait_for_timeout(200)
        check(sorted(page.evaluate(FILTER)) == sorted(f["id"] for f in feats.values() if f["mode"] == "rer"), f"{L} le nom du mode « RER » rallume ses cinq lignes d'un coup")
        hit(page.locator("#lines-show-all")); page.wait_for_timeout(200)
        check(len(page.evaluate(FILTER)) == len(feats), f"{L} « Tout afficher » les redessine toutes")
        # the choice survives a reload (kept on the device), then back to everything
        hit(page.locator(f"#map-layers .line-chip[data-line='{t2}']")); page.reload(); page.wait_for_selector("#splash", state="hidden", timeout=8000); wait_map(page)
        check(t2 not in page.evaluate(FILTER), f"{L} le choix des lignes est gardé après rechargement")
        page.evaluate("localStorage.removeItem('appart.map.lines.hidden')"); page.reload(); page.wait_for_selector("#splash", state="hidden", timeout=8000); wait_map(page)
        if not phone and page.evaluate("document.querySelector('#map-layers details').open"):
            page.locator("#map-layers summary").click()
        # default emphasis, then the selected flat's lines
        op0 = page.evaluate("window.__appartMap.getPaintProperty('lines-line', 'line-opacity')")
        key = page.evaluate("""(() => { const gs = window.__appart.S.groups.filter(g => g.l.lat != null && !g.result.cut && g.status !== 'removed' && (g.result.subs.paris.options || []).some(o => o.option && o.option.line));
          return gs.length ? gs.sort((a, b) => b.result.score - a.result.score)[0].key : null; })()""")
        if key:
            page.evaluate("k => window.__appart.map.select(k, true)", key); page.wait_for_timeout(900); wait_map(page)
            st = page.evaluate("window.__appart.map.lines()")
            op = page.evaluate("window.__appartMap.getPaintProperty('lines-line', 'line-opacity')")
            check(isinstance(op0, (int, float)) and isinstance(op, list) and op[0] == "case" and len(st["highlight"]) >= 1 and set(st["highlight"]) <= {f["id"] for f in feats.values()},
                  f"{L} appartement sélectionné : {len(st['highlight'])} ligne(s) de ses trajets mises en avant, les autres estompées")
            shot(page, f"lignes-{width}-{scheme}-selection")
            page.evaluate("window.__appart.map.select(null, false)"); page.wait_for_timeout(200)
            check(isinstance(page.evaluate("window.__appartMap.getPaintProperty('lines-line', 'line-opacity')"), (int, float)), f"{L} sélection levée : retour à l'affichage de toutes les lignes")
        else:
            check(False, f"{L} aucune annonce avec un trajet pour vérifier la mise en avant")
        # a station: its lines on hover (mouse) or tap (phone)
        # the station: Mont-Clairet (S013) of the demo network, an RER and Transilien station; else the first big heavy-rail one
        st_name = page.evaluate("""() => { const fs = window.__appartMap.getSource('stations').serialize().data.features; const s = fs.find(f => /(^|:)S013$/.test(f.properties.sid)) || fs.find(f => f.properties.big && f.properties.heavy) || fs.find(f => f.properties.big) || fs[0];
          window.__stPick = s.properties.sid; window.__appartMap.jumpTo({ center: s.geometry.coordinates, zoom: 14 }); return s.properties.name; }"""); wait_map(page)
        box = page.locator("#map").bounding_box()
        pt = page.evaluate("""() => { const s = window.__appartMap.getSource('stations').serialize().data.features.find(f => f.properties.sid === window.__stPick); const p = window.__appartMap.project(s.geometry.coordinates); return [p.x, p.y]; }""")
        x, y = box["x"] + pt[0], box["y"] + pt[1]
        hot = page.evaluate("([x, y]) => window.__appartMap.queryRenderedFeatures([[x - 16, y - 16], [x + 16, y + 16]], { layers: ['listings'] }).length", pt)
        if hot:
            print(f"  info  {L} une annonce recouvre la gare {st_name} : info-bulle de gare non vérifiée ici", flush=True)
        else:
            if phone:
                page.touchscreen.tap(x, y)
            else:
                page.mouse.move(x - 30, y - 30); page.mouse.move(x, y, steps=4)
            page.wait_for_timeout(300)
            tip = page.evaluate("(() => { const t = document.querySelector('.st-tip'); return { shown: !t.hidden, text: t.textContent, name: t.querySelector('strong') ? t.querySelector('strong').textContent : '', badges: [...t.querySelectorAll('.lnb')].map(b => b.getAttribute('aria-label')), kids: t.querySelectorAll('*').length }; })()")
            check(tip["shown"] and tip["name"].startswith(st_name) and len(tip["badges"]) >= 1 and "<" not in tip["text"] and ">" not in tip["text"],
                  f"{L} gare {st_name} : info-bulle « {tip['name']} » avec ses lignes ({', '.join(tip['badges'])}), aucun balisage affiché")
            shot(page, f"lignes-{width}-{scheme}-gare")
        check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
        no_junk(page, L)
        check(not errors, f"{L} aucune erreur de console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()


def _api(base, path, body=None, method=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method or ("PUT" if body is not None else "GET"), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def _own(errors):
    """Errors of the page itself: a picture refused by an outside site (401 / 403 in the console, no local request behind
    it) and a detail request cancelled by leaving the page are not."""
    return [e for e in errors if not (e.startswith("console error: Failed to load resource") and ("401" in e or "403" in e)) and not (e.startswith("failed:") and "api/listing" in e)]


OMARKS = "[...document.querySelectorAll('#cards .card')].slice(0, 12).map(c => { const g = window.__appart.S.byKey.get(c.dataset.key), m = c.querySelector('.omark'); return [m && !m.hidden ? m.innerText.trim() : null, g.other ? (g.other.cut ? 'cut' : Math.round(g.other.score)) : null, Math.round(g.result.score)]; })"
TEXT_CONTRAST = r"""sel => [...document.querySelectorAll(sel)].filter(e => e.checkVisibility()).map(e => { const lum = c => { const [r, g, b] = c.match(/[\d.]+/g).slice(0, 3).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  let bg = null; for (let n = e; n && !bg; n = n.parentElement) { const c = getComputedStyle(n).backgroundColor; if (c && !/rgba\(.*, 0\)|transparent/.test(c)) bg = c; }
  const a = lum(getComputedStyle(e).color), b = lum(bg || 'rgb(255,255,255)'); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); })"""


def duo(browser, tmp, servers):
    """Two profiles, two fully independent formulas. A dashboard database of the older version (one shared formula,
    answers of both profiles): each profile starts from a copy, gets its formula recomputed from ITS answers alone,
    is told once (top 10, undo). Then: the other's score as a secondary mark, never mixed; switching profile switches
    formula everywhere; editing a weight as Bruno leaves Chloé's order untouched; cuts per profile; sort key and filter
    on the other's score and on the gap; the comparison; a server without api/formula yet; 390 px; dark."""
    L = "[deux formules]"
    db = REAL_DB if real_count() > 0 else tmp / "fixture.db"
    srv = Server("dash.app:app", {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "duo.db")}); servers.append(srv)
    base = f"http://127.0.0.1:{srv.port}/"
    # ---- the older state: one shared formula, answers of both
    from_defaults = {"version": 4, "weights": {"drive": 13, "paris": 6.5, "cost": 19, "surface": 20, "parking": 9, "outdoor": 10, "capped": 0.5, "safety": 12, "supermarket": 6, "pharmacy": 4}}
    _api(base, "api/settings", {"settings": from_defaults})
    for prof, rows in (("p1", {"p_parking": 600, "c_drive": 100, "p_safety": 500, "c_surface": 100}), ("p2", {"c_drive": 600, "p_parking": 100, "c_surface": 500, "p_safety": 100})):
        for k, v in rows.items():
            _api(base, "api/answers", {"profile": prof, "question": f"iv_{k}", "value": v})
    shared = _api(base, "api/settings")["settings"]
    ctx = new_ctx(browser, profile="p2", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(400)

    def become(who):
        """Each member signs in with their own session: the other member is another browser (no switch on one page)."""
        nonlocal ctx, page, errors
        ctx.close()
        ctx = new_ctx(browser, profile=who, viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
        page.goto(base); wait_cards(page); page.wait_for_timeout(500)
    # each member's formula is separated on their own visit: Bruno's visit leaves Chloé's as it was; then she comes
    f0 = _api(base, "api/formula")["formulas"]
    check(f0["p2"]["state"] == "recomputed" and f0["p1"]["state"] != "recomputed", f"{L} la visite de Bruno ne recalcule que sa formule (Chloé : « {f0['p1']['state']} »)")
    become("p1"); become("p2")
    f = _api(base, "api/formula")["formulas"]
    w1, w2 = f["p1"]["settings"]["weights"], f["p2"]["settings"]["weights"]
    check(f["p1"]["state"] == f["p2"]["state"] == "recomputed" and f["p1"]["base"] == shared and f["p2"]["base"] == shared and w1["parking"] > w2["parking"] and w2["drive"] > w1["drive"]
          and w1["cost"] == w2["cost"] == 19 and abs(sum(w1.values()) - 100) < 0.01 and abs(sum(w2.values()) - 100) < 0.01 and _api(base, "api/settings")["settings"] == shared,
          f"{L} migration : chaque profil part d'une copie de la formule partagée, puis sa formule est recalculée d'après SES réponses seules (parking : Chloé {w1['parking']}, Bruno {w2['parking']} ; voiture : Chloé {w1['drive']}, Bruno {w2['drive']}) ; la formule partagée d'avant est intacte")
    # ---- the one-time notice
    note = page.locator("#formula-notice")
    n_top = page.locator("#fnotice-top10 li").count()
    check(note.is_visible() and page.locator("#fnotice-title").inner_text() == "Bruno, ta formule ne dépend plus des réponses de Chloé" and 1 <= n_top <= 10 and page.locator("#fnotice-top10 .qs-delta").count() == n_top
          and page.locator("#fnotice-ok").is_visible() and page.locator("#fnotice-undo").is_visible(), f"{L} avis unique : « ta formule ne dépend plus des réponses de Chloé », les {n_top} premières avec leur changement de rang, « Revenir à la formule d'avant »")
    shot(page, "desktop-light-deux-formules-avis", wait=200)
    # ---- the other's score beside the ring, computed with HER formula, never mixed into mine
    page.locator("#cards .card").first.scroll_into_view_if_needed()
    marks = page.evaluate(OMARKS)
    check(len(marks) >= 3 and all(m[0] == (f"Chloé : {m[1]}" if m[1] != "cut" else "Chloé : exclu par ses seuils") for m in marks) and any(m[1] != m[2] for m in marks),
          f"{L} marque secondaire sur chaque carte : {', '.join(str(m[0]) for m in marks[:4])} (anneaux de Bruno : {', '.join(str(m[2]) for m in marks[:4])})")
    hers = page.evaluate("Promise.all([import('./static/js/scoring.js'), fetch('api/formula?profile=p1').then(r => r.json())]).then(([sc, f]) => window.__appart.S.groups.slice(0, 200).every(g => Math.abs(sc.score(g.l, sc.mergeSettings(f.settings)).score - g.other.score) < 1e-9 && Math.abs(sc.score(g.l, window.__appart.S.savedFormulas.p2).score - g.result.score) < 1e-9))")
    check(hers, f"{L} le score affiché pour Chloé est exactement celui de SA formule enregistrée, le mien celui de la mienne : aucune moyenne, aucun mélange")
    page.locator("#cards .card").first.scroll_into_view_if_needed(); page.evaluate("window.scrollBy(0, -90)")
    shot(page, "desktop-light-deux-formules-carte", wait=250)
    c = min(page.evaluate(TEXT_CONTRAST, "#cards .omark"))
    check(c >= 4.5 and overflow(page) <= 0, f"{L} marque lisible (contraste {c:.1f}), pas de défilement horizontal")
    no_junk(page, "liste avec les deux scores")
    # ---- hard cuts per profile: hers exclude flats without parking; they stay visible for me, marked
    hers_f = f["p1"]["settings"]; hers_f.setdefault("cuts", {})["parking"] = {"on": True}
    _api(base, "api/formula?profile=p1", {"settings": hers_f})
    page.reload(); wait_cards(page); page.wait_for_timeout(300)
    split = page.evaluate("(() => { const S = window.__appart.S, gs = S.groups.filter(g => g.status !== 'removed' && !g.result.cut && g.other && g.other.cut); return gs.length ? { n: gs.length, key: gs[0].key, code: gs[0].code, mine: S.groups.filter(g => g.status !== 'removed' && g.result.cut).length, hers: S.groups.filter(g => g.status !== 'removed' && g.other.cut).length } : null; })()")
    check(split and split["n"] > 0 and split["hers"] > split["mine"], f"{L} seuils par profil : {split and split['n']} annonces exclues par les seuils de Chloé et pas par ceux de Bruno")
    bruno_cut_text = page.locator("#show-cut").inner_text()
    page.evaluate("c => { location.hash = '#a:' + c; }", split["code"]); page.wait_for_selector("#sheet .sheet-col", timeout=8000); page.wait_for_timeout(300)
    check(page.locator("#sheet .omark.cut").inner_text().strip() == "Chloé : exclu par ses seuils" and "pas de parking" in (page.locator("#sheet .omark").get_attribute("title") or "") and not page.locator("#sheet .ring").first.get_attribute("class").count("cut"),
          f"{L} détail d'une annonce visible pour Bruno : « Chloé : exclu par ses seuils » (raison en infobulle), mon anneau n'est pas barré")
    shot(page, "desktop-light-deux-formules-detail-exclu", wait=250)
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    # ---- Chloé, in her own browser: her formula, her order
    bruno_order = order(page); bruno_title = page.locator("#panel .panel-head h2").text_content()
    become("p1")
    chloe_order = order(page)
    check(bruno_order != chloe_order and bruno_title == "Réglages du score de Bruno" and page.locator("#panel .panel-head h2").text_content() == "Réglages du score de Chloé" and page.locator("#panel").get_attribute("aria-label") == "Réglages du score de Chloé",
          f"{L} chacun sa formule : l'ordre de Chloé n'est pas celui de Bruno ; le panneau s'intitule « Réglages du score de Bruno » chez lui, « Réglages du score de Chloé » chez elle")
    chloe_cut_text = page.locator("#show-cut").inner_text()
    hidden_for_her = page.evaluate("k => { const S = window.__appart.S, g = S.byKey.get(k); return g.result.cut && !g.other.cut && !window.__appart.S.groups.filter(x => !x.result.cut).includes(g); }", split["key"])
    n_cut = page.evaluate("window.__appart.S.groups.filter(g => g.status !== 'removed' && g.result.cut).length")
    check(hidden_for_her and chloe_cut_text != bruno_cut_text and str(split["hers"]) in chloe_cut_text.replace(" ", "").replace("\xa0", "") and n_cut == split["hers"] and "exclues par vos seuils" in chloe_cut_text,
          f"{L} l'annonce exclue par ses seuils est cachée pour Chloé, visible pour Bruno ; le compteur suit le profil actif (Bruno : « {bruno_cut_text} », Chloé : « {chloe_cut_text} »)")
    marks = page.evaluate(OMARKS)
    check(all(m[0] and m[0].startswith("Bruno : ") for m in marks) and page.locator("#fnotice-title").inner_text().startswith("Chloé, ta formule ne dépend plus des réponses de Bruno"), f"{L} vue de Chloé : la marque secondaire est « {marks[0][0]} », et elle a son propre avis")
    page.locator("#panel-toggle").click(); page.wait_for_timeout(400)
    whose = page.locator("#panel-whose").inner_text()
    check("ceux de Chloé, et de Chloé seulement" in whose and "Bruno a les siens" in whose, f"{L} le panneau dit de qui sont les réglages : « {whose[:80]}… »")
    shot(page, "desktop-light-deux-formules-panneau", wait=300)
    page.locator("#panel-close").click(); page.wait_for_timeout(300)
    page.locator("#fnotice-ok").click(); page.wait_for_timeout(600)
    st = _api(base, "api/formula")["formulas"]
    check(page.locator("#formula-notice").count() == 0 and st["p1"]["state"] == "settled" and st["p2"]["state"] == "recomputed" and st["p1"]["settings"] == hers_f, f"{L} « Compris » : l'avis de Chloé ne revient plus (enregistré côté serveur), sa formule est gardée ; celui de Bruno attend Bruno")
    chloe_order = order(page); chloe_stored = json.dumps(st["p1"], sort_keys=True)
    # ---- editing a weight as Bruno never changes Chloé's order
    become("p2")
    before = order(page)
    page.locator("#panel-toggle").click(); page.wait_for_timeout(300)
    page.locator("#w-drive").evaluate("e => { e.value = 0; e.dispatchEvent(new Event('input', { bubbles: true })); }")
    page.locator("#w-parking").evaluate("e => { e.value = e.max; e.dispatchEvent(new Event('input', { bubbles: true })); }"); page.wait_for_timeout(700)
    after = order(page)
    page.locator("#save").click(); page.wait_for_selector(".toast", timeout=5000); page.wait_for_timeout(500)
    saved = _api(base, "api/formula")["formulas"]; toast = page.locator(".toast").last.inner_text()
    check(before != after and saved["p2"]["settings"]["weights"]["drive"] == 0 and json.dumps(saved["p1"], sort_keys=True) == chloe_stored and "Réglages de Bruno enregistrés" in toast and "Chloé" in toast and _api(base, "api/settings")["settings"] == shared,
          f"{L} Bruno met le poids de la voiture à 0 et enregistre : son ordre change, la formule enregistrée de Chloé n'a pas bougé (« {toast} »)")
    page.locator("#panel-close").click(); page.wait_for_timeout(200)
    become("p1")
    check(order(page) == chloe_order, f"{L} retour sur Chloé : exactement le même ordre qu'avant la modification de Bruno")
    # ---- sort key and filter on the other's score, and on the gap
    become("p2")
    pick(page, "#sort-key", "scoreOther"); page.wait_for_timeout(500)
    o = [m[1] for m in page.evaluate(OMARKS)]
    check(o == sorted(o, reverse=True) and "score de Chloé" in page.locator("#headline").inner_text() and "Score de Chloé : " in page.locator("#cards .sort-note").first.inner_text(),
          f"{L} tri « Score de Chloé » : {o[:6]} ; le titre dit « {page.locator('#headline').inner_text()} »")
    page.locator("#filters-toggle").click(); page.wait_for_timeout(400)
    if not page.locator("#fn-scoreOther-min").is_visible():
        page.locator("#fg-suivi summary").click(); page.wait_for_timeout(300)
    lab = page.locator("#f-scoreOther .f-label").inner_text()
    page.locator("#fn-scoreOther-min").fill("60"); page.locator("#fn-scoreOther-min").press("Tab"); page.wait_for_timeout(400)
    page.locator("#fn-scoreGap-max").fill("15"); page.locator("#fn-scoreGap-max").press("Tab"); page.wait_for_timeout(400)
    shot(page, "desktop-light-deux-formules-filtres", wait=200)
    page.locator("#fsheet-close").click(); page.wait_for_timeout(400)
    chips = [c.replace(" ", " ").replace("\xa0", " ") for c in page.locator("#active-filters .fchip span").all_inner_texts()]
    ms = page.evaluate(OMARKS)
    check(lab == "Score de Chloé" and "Score de Chloé ≥ 60" in chips and "Écart entre nos scores ≤ 15 points" in chips and ms and all(m[1] != "cut" and m[1] >= 60 and abs(m[1] - m[2]) <= 15 for m in ms),
          f"{L} filtres « Score de Chloé ≥ 60 » et « Écart entre nos scores ≤ 15 points » : {len(ms)} premières cartes conformes ({chips})")
    page.locator("#filters-clear").click(); page.wait_for_timeout(300); pick(page, "#sort-key", "scoreGap"); page.wait_for_timeout(400)
    gaps = [abs(m[1] - m[2]) for m in page.evaluate(OMARKS) if m[1] != "cut"]
    check(gaps == sorted(gaps, reverse=True) and gaps[0] > 0, f"{L} tri « Écart entre nos deux scores » : {gaps[:6]}")
    pick(page, "#sort-key", "score"); page.wait_for_timeout(300)
    # ---- the comparison: one row per score
    codes = page.evaluate("[...document.querySelectorAll('#cards .card')].slice(0, 2).map(c => window.__appart.S.byKey.get(c.dataset.key).code)")
    page.goto(base + "#comparer=" + ",".join(codes)); page.wait_for_selector('tr[data-row="score_other"]', timeout=15000); page.wait_for_timeout(500)
    mine = page.locator('tr[data-row="score"] th .cmp-label').inner_text(); theirs = page.locator('tr[data-row="score_other"] th .cmp-label').inner_text()
    vals = page.evaluate("[...document.querySelectorAll('tr[data-row=\"score_other\"] td')].map(td => td.innerText.trim().split('\\n')[0])")
    want = page.evaluate("cs => cs.map(c => { const g = window.__appart.S.byCode.get(c); return g.other.cut ? 'exclu par ses seuils' : String(Math.round(g.other.score)); })", codes)
    check(mine == "Score de Bruno, sur 100" and theirs == "Score de Chloé, sur 100" and vals == want, f"{L} comparaison : une ligne « {mine} » et une ligne « {theirs} » ({vals})")
    page.locator('tr[data-row="score"]').scroll_into_view_if_needed(); shot(page, "desktop-light-deux-formules-comparaison", wait=300)
    # ---- undo of the one-time recompute: back to the copy of the shared formula, for me only
    page.goto(base); wait_cards(page); page.wait_for_timeout(600)
    # his own notice waited for him through all this (the undo to the copy is still his to take); "Compris" closes it for good
    seen = page.locator("#formula-notice").count(); page.locator("#fnotice-ok").click(); page.wait_for_timeout(600); page.reload(); wait_cards(page)
    check(seen == 1 and page.locator("#formula-notice").count() == 0 and _api(base, "api/formula?profile=p2")["state"] == "settled" and _api(base, "api/formula?profile=p2")["settings"]["weights"]["drive"] == 0,
          f"{L} l'avis de Bruno l'a attendu ; « Compris » le ferme pour de bon et garde sa formule")
    errors = _own(errors)
    check(not errors, f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()
    # a fresh copy for the undo itself: Chloé's side, on a phone
    _api(base, "api/formula?profile=p1", {"settings": hers_f, "state": "recomputed"})
    ctx = new_ctx(browser, profile="p1", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, user_agent=PHONE_UA); page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(400)
    check(page.locator("#formula-notice").is_visible() and overflow(page) <= 0, f"{L} 390 px : l'avis tient dans l'écran, sans défilement horizontal")
    shot(page, "mobile-light-deux-formules-avis", wait=200)
    bruno_before = json.dumps(_api(base, "api/formula?profile=p2"), sort_keys=True)
    page.locator("#fnotice-undo").tap(); page.wait_for_timeout(800)
    back = _api(base, "api/formula?profile=p1")
    check(page.locator("#formula-notice").count() == 0 and back["state"] == "settled" and back["settings"]["weights"] == shared["weights"] and json.dumps(_api(base, "api/formula?profile=p2"), sort_keys=True) == bruno_before,
          f"{L} « Revenir à la formule d'avant » : Chloé retrouve la copie de la formule partagée (poids identiques), pour elle seule ; rien ne bouge chez Bruno")
    page.locator("#cards .card").first.scroll_into_view_if_needed(); page.evaluate("window.scrollBy(0, 220)")
    marks = page.evaluate(OMARKS); box = page.locator("#cards .card .omark").first.bounding_box()
    check(marks and all(m[0] and m[0].startswith("Bruno : ") for m in marks) and box and box["x"] >= 0 and box["x"] + box["width"] <= 390 and overflow(page) <= 0, f"{L} 390 px : marque « {marks[0][0]} » dans la carte, sans débordement")
    shot(page, "mobile-light-deux-formules-carte", wait=250)
    page.locator("#panel-toggle").scroll_into_view_if_needed(); page.locator("#panel-toggle").tap(); page.wait_for_timeout(600)
    check(page.locator("#panel .panel-head h2").inner_text() == "Réglages du score de Chloé" and overflow(page) <= 0, f"{L} 390 px : panneau « Réglages du score de Chloé »")
    shot(page, "mobile-light-deux-formules-panneau", wait=300)
    page.goto(base + "#questions"); page.wait_for_selector("#q-step-duo", timeout=15000); page.locator("#q-step-duo").tap(); page.wait_for_selector("#q-duo-weights", timeout=5000)
    check(page.locator("#q-duo-weights .qs-duo-row").count() == page.evaluate("import('./static/js/scoring.js').then(m => m.criteriaOf(window.__appart.S.settings).length)") and page.locator("#q-duo-friezes .qs-chip.m0").count() >= 4 and page.locator("#q-duo-friezes .qs-chip.m1").count() >= 4 and overflow(page) <= 1,
          f"{L} 390 px : « Vos deux formules côte à côte », poids et frises des deux profils, sans défilement horizontal")
    shot(page, "mobile-light-deux-formules-cote-a-cote", wait=300); page.screenshot(path=str(SHOTS / "mobile-light-deux-formules-cote-a-cote-entier.png"), full_page=True)
    errors = _own(errors)
    check(not errors, f"{L} 390 px : aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
    ctx.close()
    # ---- dark
    for width, name in ((1400, "desktop"), (390, "mobile")):
        ctx = new_ctx(browser, profile="p2", viewport={"width": width, "height": 900 if width > 500 else 844}, color_scheme="dark", is_mobile=width < 500, has_touch=width < 500); page = ctx.new_page(); errors = []; watch(page, errors)
        page.goto(base); wait_cards(page); page.locator("#cards .card").first.scroll_into_view_if_needed(); page.evaluate("window.scrollBy(0, innerWidth < 500 ? 220 : -90)"); page.wait_for_timeout(300)
        c = min(page.evaluate(TEXT_CONTRAST, "#cards .omark"))
        shot(page, f"{name}-dark-deux-formules-carte", wait=250)
        page.goto(base + "#questions"); page.wait_for_selector("#q-step-duo", timeout=15000); page.locator("#q-step-duo").click(); page.wait_for_selector("#q-duo-weights", timeout=5000)
        c2 = min(page.evaluate(TEXT_CONTRAST, ".qs-duo-name, .qs-duo-bar b, .qs-duo-who, .qs-duo-cuts td, .qs-common-what"))
        shot(page, f"{name}-dark-deux-formules-cote-a-cote", wait=300)
        errors = _own(errors)
        check(c >= 4.5 and c2 >= 4.5 and overflow(page) <= 1 and not errors, f"{L} thème sombre {width} px : marque (contraste {c:.1f}) et côte à côte ({c2:.1f}) lisibles, aucune erreur")
        ctx.close()
    # ---- a server not restarted yet (no api/formula): the page keeps working with the former shared formula
    ctx = new_ctx(browser, profile="p2", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.route("**/api/formula*", lambda r: r.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}'))
    page.goto(base); wait_cards(page); page.wait_for_timeout(300)
    page.locator("#panel-toggle").click(); page.wait_for_timeout(300)
    off = page.evaluate("({ off: window.__appart.S.formulaOff, same: JSON.stringify(window.__appart.S.settings.weights), marks: document.querySelectorAll('#cards .omark:not([hidden])').length })")
    check(off["off"] is True and json.loads(off["same"]) == {**shared["weights"]} and off["marks"] == 0 and page.locator("#panel .panel-head h2").inner_text() == "Réglages du score" and page.locator("#panel-shared").is_visible()
          and page.locator("#cards .card").count() > 0 and not errors, f"{L} serveur pas encore redémarré (api/formula absente) : la page marche avec la formule partagée d'avant, sans marque secondaire, et le dit dans le panneau")
    page.locator("#w-drive").evaluate("e => { e.value = 20; e.dispatchEvent(new Event('input', { bubbles: true })); }"); page.wait_for_timeout(300)
    page.locator("#save").click(); page.wait_for_timeout(700)
    now = _api(base, "api/settings")["settings"]
    check(now["weights"]["drive"] == 20 and not errors, f"{L} … et « Enregistrer » y écrit encore la formule partagée, comme avant")
    _api(base, "api/settings", {"settings": shared})
    ctx.close()


def journeys(browser, base):
    """Door-to-door journeys to Châtelet: the card line (walk-based time, bike alternative, ≈ for an approximate
    position), the detail table, the selected flat's journey drawn on the map and the bus lines near it."""
    KEY = """(() => { const ok = window.__appart.S.groups.filter(g => g.l.lat != null && !g.result.cut && g.status !== 'removed' && g.l.paris && g.l.paris.door && g.l.paris.door.offpeak),
      far = (a, b) => Math.hypot((a.l.lat - b.l.lat) * 111000, (a.l.lon - b.l.lon) * 73000) > 80, alone = ok.filter(g => window.__appart.S.groups.every(o => o === g || o.l.lat == null || far(o, g)));
      const bus = alone.filter(g => g.l.paris.door.offpeak.bus); return (bus[0] || alone[0] || { key: null }).key; })()"""
    # door-to-door journeys come from the journey cache (journey_cache2 → paris.door): none in the data, nothing to check
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}); page = ctx.new_page(); page.goto(base); wait_cards(page)
    n_door = page.evaluate("window.__appart.S.groups.filter(g => g.l.paris && g.l.paris.door && g.l.paris.door.offpeak).length"); ctx.close()
    if not n_door:
        return skip("[trajets]", "aucune annonce avec un trajet porte à porte calculé (journey_cache2 vide, paris.door absent)")
    for width, scheme in ((1400, "light"), (390, "light"), (1400, "dark"), (390, "dark")):
        phone = width < 500
        L = f"[trajets {width} px {'clair' if scheme == 'light' else 'sombre'}]"
        ctx = new_ctx(browser, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme, is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
        page = ctx.new_page(); errors = []; watch(page, errors)
        hit = lambda loc: (loc.tap() if phone else loc.click())
        page.goto(base); wait_cards(page)
        page.evaluate("(() => { window.__appart.S.settings.paris.period = 'offpeak'; })()")   # the hubs stay the region's (none in the demo)
        lines = page.evaluate("[...document.querySelectorAll('#cards .door-line')].slice(0, 30).map(e => e.textContent)")
        good = [t for t in lines if re.match(r"^Châtelet en (≈ )?\d+ min porte à porte : \d+ min à pied", t)]
        check(len(lines) >= 5 and len(good) == len(lines) and not any("<" in t or ">" in t for t in lines),
              f"{L} cartes : « {lines[0] if lines else '?'} » ({len(good)} lignes sur {len(lines)} au bon format, aucun balisage)")
        st = page.evaluate("""(() => { const gs = window.__appart.S.groups.filter(g => g.l.paris && g.l.paris.door && g.l.paris.door.offpeak), acc = window.__appart.S.settings.paris.access;
          const wrong = gs.filter(g => !g.result.subs.paris.best || g.result.subs.paris.options[0].mode !== 'walk' || Math.abs(g.result.subs.paris.options[0].minutes - g.l.paris.door.offpeak.min) > 1e-9 || (acc !== 'walk_bike' && g.result.subs.paris.best.mode !== 'walk'));
          return { n: gs.length, all: window.__appart.S.groups.length, wrong: wrong.length, access: acc, approx: gs.filter(g => g.l.paris.door.approx).length, bus: gs.filter(g => g.l.paris.door.offpeak.bus).length,
            bike: gs.filter(g => g.l.paris.door.offpeak.bike < g.l.paris.door.offpeak.min).length }; })()""")
        check(st["n"] > 0.8 * st["all"] and st["wrong"] == 0, f"{L} note « Accès Paris » : temps à pied (bus compris) pour {st['n']} annonces sur {st['all']} (réglage « {st['access']} »), {st['bus']} avec bus, {st['approx']} en position approximative")
        txt = page.evaluate("document.querySelector('#cards').textContent")
        check(("à vélo jusqu'à la gare : " in txt) == (st["bike"] > 0) or "à vélo jusqu'à la gare : " in txt, f"{L} l'alternative « à vélo jusqu'à la gare : N min » apparaît quand le vélo est plus rapide")
        shot(page, f"trajets-{width}-{scheme}-liste")
        # map: the selected flat's journey, then the bus lines near it
        page.goto(base + "#carte"); page.wait_for_timeout(300); wait_map(page)
        key = page.evaluate(KEY)
        if not key:
            check(False, f"{L} aucune annonce isolée avec un trajet calculé"); ctx.close(); continue
        page.evaluate(ZOOM_ON, key); wait_map(page)
        page.evaluate("window.__appartMap.setZoom(15)"); wait_map(page)
        pos = page.evaluate(f"window.__appart.map.project({json.dumps(key)})")
        (page.touchscreen.tap if phone else page.mouse.click)(pos["x"], pos["y"])
        try:
            page.wait_for_function("window.__appart.map.journey().kinds.length > 0", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(300)
        layers = page.evaluate("['journey-case','journey-ride','journey-walk','journey-stop','busnear-line','busnear-label'].filter(l => window.__appartMap.getLayer(l))")
        jn = page.evaluate("window.__appart.map.journey()")
        check(len(layers) == 6 and "walk" in jn["kinds"] and ("rail" in jn["kinds"] or "bus" in jn["kinds"]) and jn["bus"] == [],
              f"{L} carte : trajet de l'appartement sélectionné tracé ({', '.join(sorted(set(jn['kinds'])))}), bus proches non tracés par défaut")
        page.evaluate("window.__appartMap.setZoom(12.5)"); wait_map(page)
        shot(page, f"trajets-{width}-{scheme}-carte")
        if not page.evaluate("document.querySelector('#map-layers details').open"):
            hit(page.locator("#map-layers summary")); page.wait_for_timeout(250)
        cb = page.locator("#layer-busnear")
        check(cb.count() == 1 and not cb.is_checked(), f"{L} légende : « Bus près du logement sélectionné » présent, décoché par défaut")
        cb.evaluate("e => e.click()")
        try:
            page.wait_for_function("window.__appart.map.journey().bus.length > 0", timeout=8000)
        except Exception:
            pass
        jn2 = page.evaluate("window.__appart.map.journey()")
        n_near = page.evaluate("k => fetch('api/listing?key=' + encodeURIComponent(window.__appart.S.byKey.get(k).members[0].key)).then(r => r.json()).then(l => ((l.paris.journeys || {}).bus_near || []).length)", key)      # (a flat published twice: the publication its card shows)
        check((len(jn2["bus"]) > 0) == (n_near > 0) and len(jn2["bus"]) <= n_near, f"{L} case cochée : {len(jn2['bus'])} ligne(s) de bus tracée(s) pour {n_near} à moins de 600 m ({', '.join(jn2['bus'][:8])})")
        hit(page.locator("#map-layers summary")); page.wait_for_timeout(250); page.evaluate("window.__appartMap.setZoom(14)"); wait_map(page)
        shot(page, f"trajets-{width}-{scheme}-carte-bus")
        # detail
        hit(page.locator("#peek-open")); page.wait_for_selector("#sheet .sheet-col", timeout=10000); page.wait_for_selector("#sheet table.journeys", timeout=10000); page.wait_for_timeout(400)
        d = page.evaluate("""(() => { const t = document.querySelector('#sheet table.journeys'), box = t.closest('section') || t.parentElement.parentElement;
          return { head: t.querySelector('th').textContent, heads: [...t.querySelectorAll('th')].map(e => e.textContent), waits: [...document.querySelectorAll('#sheet details.journey[open] ul.waits li')].map(e => e.textContent),
            sum: (document.querySelector('#sheet details.journey[open] .sum-line') || {}).textContent || '', plan: (document.querySelector('#sheet details.journey[open] .plan-line') || {}).textContent || '', rows: [...t.querySelectorAll('tbody tr')].map(r => r.textContent), tagged: t.querySelectorAll('tr.headline .tag').length,
            legs: document.querySelectorAll('#sheet details.journey ol.legs li').length, open: document.querySelectorAll('#sheet details.journey[open]').length, hints: document.querySelectorAll('#sheet ul.bus-hints li').length,
            text: box.textContent, line: document.querySelector('#sheet .door-line') ? document.querySelector('#sheet .door-line').textContent : '' }; })()""")
        has_bus = page.evaluate(f"!!window.__appart.S.groups.find(x => x.key === {json.dumps(key)}).l.paris.door.offpeak.bus")
        check(d["head"].startswith("Vers Châtelet") and 1 <= len(d["rows"]) <= 3 and d["tagged"] == 1 and d["legs"] >= 2 and d["open"] == 1 and (d["hints"] >= 1) == has_bus and "<" not in d["text"],
              f"{L} détail : tableau « {d['head']} » de {len(d['rows'])} mode(s), le temps affiché marqué, trajet déplié étape par étape ({d['legs']} étapes){', fréquence et dernier départ du bus' if has_bus else ''}")
        check(re.match(r"^Châtelet en (≈ )?\d+ min porte à porte : ", d["line"]) is not None and "horaires prévus" in d["text"] and "Temps moyen sans regarder les horaires : attente moyenne comprise" in d["text"],
              f"{L} détail : « {d['line'][:90]} » et la méthode dite en clair (temps moyen, attente moyenne comprise)")
        check(d["heads"][-2:] == ["Temps moyen", "Au bon moment"] and "Attente moyenne" in d["heads"] and len(d["waits"]) >= 1 and "d'attente en moyenne" in d["waits"][0] and re.search(r"toutes les \d+ min|trop rares", d["waits"][0]) is not None,
              f"{L} détail : attente moyenne par montée (« {d['waits'][0][:110] if d['waits'] else '?'} »)")
        m = re.match(r"^(\d+) min = (\d+) min de marche \+ (\d+) min d'attente moyenne \+ (\d+) min à bord\.$", d["sum"])
        check(m is not None and abs(int(m.group(1)) - int(m.group(2)) - int(m.group(3)) - int(m.group(4))) <= 2 and d["plan"].startswith("Si tu pars au bon moment, horaires en main : "),
              f"{L} détail : « {d['sum']} » et « {d['plan'][:70]} »")
        # the per-profile setting: the planned time becomes the displayed and scored one (not saved here)
        sw = page.evaluate(f"""(() => {{ const S = window.__appart.S, g = S.groups.find(x => x.key === {json.dumps(key)}), p = g.l.paris.door.offpeak; return {{ shown: Math.round(g.result.subs.paris.best.minutes), min: p.min, plan: p.plan ?? p.min, wait: S.settings.paris.wait }}; }})()""")
        check(sw["wait"] == "average" and sw["shown"] == sw["min"] and sw["plan"] <= sw["min"], f"{L} réglage par défaut « temps moyen » : {sw['min']} min affichés et notés ({sw['plan']} min en partant au bon moment)")
        page.locator("#sheet table.journeys").scroll_into_view_if_needed(); shot(page, f"trajets-{width}-{scheme}-detail")
        check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
        no_junk(page, L)
        page.keyboard.press("Escape"); page.wait_for_timeout(400)
        page.evaluate("window.__appart.map.select(null, false)"); page.wait_for_timeout(300)
        check(page.evaluate("window.__appart.map.journey()") == {"kinds": [], "bus": []}, f"{L} sélection levée : trajet et bus effacés")
        check(not errors, f"{L} aucune erreur de console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()


KEEP_STATE = """([key, box]) => { const c = document.querySelector(`${box} > [data-key="${key}"]`), a = document.activeElement, list = c && c.parentElement;
  return { y: Math.round(scrollY), n: list ? list.children.length : 0, limit: window.__appart.S.limit, top: c ? Math.round(c.getBoundingClientRect().top) : null, index: c ? [...list.children].indexOf(c) : -1,
    pressed: c ? c.querySelector('.fav').getAttribute('aria-pressed') : null, status: c ? c.querySelector('select').value : null,
    focus: !a || a === document.body ? '' : (a.closest('[data-key]') ? a.closest('[data-key]').dataset.key + ' ' : '') + (a.className || a.tagName),
    stale: !!c && c.classList.contains('is-stale'), note: c && !c.querySelector('.stale-note').hidden ? c.querySelector('.stale-note span').textContent : '',
    undo: !!c && !c.querySelector('.stale-note').hidden && !c.querySelector('.stale-undo').hidden, tip: c ? [...c.querySelectorAll('.stale-note, .stale-note *')].some(e => /[<>]/.test((e.getAttribute('title') || '') + (e.getAttribute('aria-label') || '') + e.textContent)) : false }; }"""
SET_VIEW = "v => import('./static/js/store.js').then(m => { Object.assign(m.S.view, v); m.saveView(); })"


def scrollkeep(browser, tmp, servers, db):
    """A star, a status, « Comparer », the periodic reload never rebuild a list nor move the page: three batches loaded,
    a card of the third one; then « Mes favoris » and a sort by status (the card keeps its place, dimmed, with an undo),
    the favourites page, the list of the map and the comparison page. Its own server and dashboard database."""
    srv = Server("dash.app:app", {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "scrollkeep.db")}); servers.append(srv)
    base = f"http://127.0.0.1:{srv.port}/"
    L = "[défilement]"
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(600)
    st = lambda key, box="#cards": page.evaluate(KEEP_STATE, [key, box])
    near = lambda a, b, px=3: a is not None and b is not None and abs(a - b) <= px
    same = lambda a, b: near(a["y"], b["y"]) and near(a["top"], b["top"]) and a["n"] == b["n"] and a["limit"] == b["limit"] and a["index"] == b["index"]
    say = lambda a, b: f"défilement {a['y']} → {b['y']} px, carte à {a['top']} → {b['top']} px, {a['n']} → {b['n']} cartes, rang {a['index']} → {b['index']}"
    for _ in range(2):
        if page.locator("#more-btn").is_visible():
            y = page.evaluate("document.getElementById('more-btn').scrollIntoView({ block: 'center' }); scrollY"); page.wait_for_timeout(150)
            page.locator("#more-btn").click(); page.wait_for_timeout(300)
            check(near(page.evaluate("scrollY"), y), f"{L} « Afficher plus » ajoute un lot sans déplacer la page ({y} → {page.evaluate('scrollY')} px)")
    n = page.locator("#cards .card").count()
    check(n > 80, f"{L} trois lots chargés ({n} cartes)" if n > 80 else f"{L} trois lots chargés : seulement {n} cartes dans cette base, les vérifications portent sur la dernière")
    key = page.evaluate("i => document.querySelectorAll('#cards .card')[i].dataset.key", max(0, n - 25))
    card = page.locator(f'#cards .card[data-key="{key}"]')
    card.locator(".fav").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(400)

    # the star, with the mouse then with the keyboard
    a = st(key); card.locator(".fav").click(); page.wait_for_timeout(500); b = st(key)
    check(a["y"] > 2000 or n <= 80, f"{L} la carte choisie est loin dans la liste (défilement {a['y']} px, carte {a['index'] + 1} sur {n})")
    check(same(a, b) and b["pressed"] == "true" and b["focus"] == f"{key} fav", f"{L} étoile d'une carte du 3e lot : rien ne bouge, étoile enfoncée et toujours au clavier ({say(a, b)}, focus « {b['focus']} »)")
    page.keyboard.press("Space"); page.wait_for_timeout(400); c = st(key)
    page.keyboard.press("Space"); page.wait_for_timeout(400); d = st(key)
    check(same(a, c) and same(a, d) and c["pressed"] == "false" and d["pressed"] == "true" and d["focus"] == f"{key} fav", f"{L} étoile au clavier (Espace, deux fois) : retirée puis remise, sans bouger ni perdre le focus ({say(a, d)})")
    check(page.locator("#fav-count").inner_text() == "1", f"{L} le compteur des favoris suit (1)")
    # status, « Comparer »
    card.locator("select").select_option("visite"); page.wait_for_timeout(500); e = st(key)
    check(same(a, e) and e["status"] == "visite" and not e["note"], f"{L} statut changé : rien ne bouge, aucune mention sur la carte hors tri par statut ({say(a, e)})")
    card.locator(".cmp-tog").click(); page.wait_for_timeout(500); f = st(key)
    check(same(a, f) and card.locator(".cmp-tog").get_attribute("aria-pressed") == "true" and f["focus"].startswith(f"{key} cmp-tog"), f"{L} « Comparer » : bouton enfoncé, rien ne bouge, focus gardé ({say(a, f)})")
    card.locator(".cmp-tog").click(); page.wait_for_timeout(300)
    # the periodic reload (every card is rebuilt: the groups are new objects)
    card.locator(".fav").focus(); page.wait_for_timeout(100)
    page.evaluate("document.querySelector('#cards .card').__old = true")
    a = st(key); r = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(400); b = st(key)
    rebuilt = page.evaluate("!document.querySelector('#cards .card').__old")
    check(r and rebuilt and same(a, b) and b["pressed"] == "true" and b["status"] == "visite" and b["focus"] == f"{key} fav",
          f"{L} rechargement périodique simulé : cartes reconstruites, même carte au même endroit, mêmes lots, focus rendu à l'étoile ({say(a, b)}, focus « {b['focus']} »)")
    # « Signaler un doublon » once decided: the groups are rebuilt (dupreview.js applyGroups) and the lists told so
    card.locator(".dup-report, .fav").first.focus(); page.evaluate("document.querySelector('#cards .card').__old = true")
    a = st(key); page.evaluate("""() => import('./static/js/store.js').then(m => { const S = m.S; S.groups = m.buildGroups(S.listings); S.byKey = new Map(S.groups.map(g => [g.key, g])); S.byCode = new Map();
      for (const g of S.groups) for (const x of g.members) { if (x.code) S.byCode.set(x.code, g); S.byKey.set(x.key, S.byKey.get(x.key) || g); } m.rescore(); m.emit('state', { key: '' }); })"""); page.wait_for_timeout(400); b = st(key)
    check(page.evaluate("!document.querySelector('#cards .card').__old") and same(a, b) and b["focus"] == a["focus"] and b["focus"].startswith(key), f"{L} doublon signalé (groupes refaits, simulé) : cartes reconstruites sans bouger, focus rendu ({say(a, b)}, focus « {b['focus']} »)")
    # discarding is asked for: the card leaves, alone; undo puts it back where it was
    a = st(key); card.locator("select").select_option("ecarte"); page.wait_for_timeout(500)
    gone = page.locator(f'#cards .card[data-key="{key}"]').count() == 0; y1 = page.evaluate("scrollY"); n1 = page.locator("#cards .card").count()
    nxt = page.evaluate("[...document.querySelectorAll('#cards .card')].find(c => c.getBoundingClientRect().bottom > 60).dataset.key"); v0 = st(nxt)
    page.locator(".toast button", has_text="Annuler").last.click(); page.wait_for_timeout(500); b = st(key); v1 = st(nxt)
    check(gone and near(a["y"], y1) and n1 == a["n"] and b["index"] == a["index"] and b["n"] == a["n"] and b["limit"] == a["limit"] and b["status"] == "visite" and near(v0["top"], v1["top"]) and v1["index"] == v0["index"] + (1 if v0["index"] >= a["index"] else 0),
          f"{L} écarter retire la seule carte concernée sans remonter (défilement {a['y']} → {y1} px, {n1} cartes) ; Annuler la remet à son rang ({b['index'] + 1}e) sans déplacer ce qui est à l'écran (carte visible à {v0['top']} → {v1['top']} px)"
          + ("" if gone and b["index"] == a["index"] and b["status"] == "visite" and v1["index"] == v0["index"] + 1 else f" [retirée {gone}, rang {a['index']} → {b['index']}, lots {a['limit']} → {b['limit']}, statut {b['status']}, voisine {v0['index']} → {v1['index']}]"))

    # « Mes favoris »: 9 favourites, the list filtered on them
    keys = page.evaluate("""k => import('./static/js/store.js').then(async m => { const out = []; for (const c of [...document.querySelectorAll('#cards .card')].slice(0, 8)) { const g = m.S.byKey.get(c.dataset.key); await m.setFav(g, true); out.push(g.key); } return out; })""", key)
    page.wait_for_timeout(300)
    page.evaluate("window.scrollTo(0, 3000)"); page.evaluate(SET_VIEW, {"flags": ["fav"]}); page.wait_for_timeout(600)
    check(page.locator("#cards .card").count() == 9 and page.evaluate("window.__appart.S.limit") == 40 and page.evaluate("scrollY") < 1500, f"{L} un filtre posé (« Mes favoris ») repart du premier lot, en haut de la liste : 9 cartes, défilement {page.evaluate('scrollY')} px")
    k2 = keys[5]; c2 = page.locator(f'#cards .card[data-key="{k2}"]')
    c2.locator(".fav").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(300)
    a = st(k2); c2.locator(".fav").click(); page.wait_for_timeout(500); b = st(k2)
    check(same(a, b) and b["pressed"] == "false" and b["stale"] and b["note"].startswith("Retiré des favoris") and b["undo"] and b["focus"] == f"{k2} fav" and not b["tip"],
          f"{L} « Mes favoris » actif, étoile retirée : la carte reste à sa place, estompée, « {b['note'][:44]}… » avec Annuler, en texte brut ({say(a, b)})")
    shot(page, "defilement-favori-retire", wait=200)
    r = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(400); c = st(k2)
    check(r and same(a, c) and c["stale"] and c["undo"], f"{L} rechargement périodique : la carte retirée des favoris garde encore sa place et sa mention ({say(a, c)})")
    c2.locator(".stale-undo").click(); page.wait_for_timeout(500); d = st(k2)
    check(same(a, d) and d["pressed"] == "true" and not d["stale"] and not d["note"] and d["focus"] == f"{k2} fav", f"{L} Annuler : étoile remise, mention effacée, focus sur l'étoile ({say(a, d)})")
    c2.locator(".fav").click(); page.wait_for_timeout(300)
    pick(page, "#sort-key", "status"); page.wait_for_timeout(600)
    check(page.locator(f'#cards .card[data-key="{k2}"]').count() == 0 and page.locator("#cards .card").count() == 8, f"{L} au tri suivant (demande explicite), la carte retirée des favoris quitte la liste (8 cartes)")
    # sorted by status: a status changed does not send the card elsewhere
    k3 = page.evaluate("document.querySelectorAll('#cards .card')[5].dataset.key"); c3 = page.locator(f'#cards .card[data-key="{k3}"]')
    c3.locator("select").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(300)
    a = st(k3); c3.locator("select").select_option("candidate"); page.wait_for_timeout(500); b = st(k3)
    check(same(a, b) and b["status"] == "candidate" and b["note"].startswith("Statut modifié") and not b["stale"] and not b["undo"],
          f"{L} tri par statut, statut passé à « Candidaté » : la carte garde son rang jusqu'au prochain tri, et le dit (« {b['note'][:30]}… », {say(a, b)})")
    pick(page, "#sort-key", "score"); page.wait_for_timeout(300); pick(page, "#sort-key", "status"); page.wait_for_timeout(600)
    check(order(page, 1)[0] == k3 and not st(k3)["note"], f"{L} au tri suivant, elle prend son nouveau rang (première) et la mention disparaît")
    pick(page, "#sort-key", "score"); page.evaluate(SET_VIEW, {"flags": []}); page.wait_for_timeout(500)

    # favourites page
    page.locator("#tabbtn-fav").click(); page.wait_for_selector("#fav-cards .fcard"); page.wait_for_timeout(400)
    nf = page.locator("#fav-cards .fcard").count()
    k4 = page.evaluate("[...document.querySelectorAll('#fav-cards .fcard')].at(-2).dataset.key"); c4 = page.locator(f'#fav-cards .fcard[data-key="{k4}"]')
    c4.locator(".fav").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(300)
    a = st(k4, "#fav-cards"); c4.locator(".fav").click(); page.wait_for_timeout(500); b = st(k4, "#fav-cards")
    check(nf == 8 and a["y"] > 300 and same(a, b) and b["pressed"] == "false" and b["stale"] and b["note"].startswith("Retiré des favoris") and b["focus"] == f"{k4} fav" and page.locator("#fav-count").inner_text() == "7",
          f"{L} page Favoris, étoile retirée : la fiche reste à sa place, estompée, avec Annuler ; le compteur passe à 7 ({say(a, b)})")
    c4.locator("select").select_option("contacte"); page.wait_for_timeout(400); c = st(k4, "#fav-cards")
    r = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(400); d = st(k4, "#fav-cards")
    check(same(a, c) and c["status"] == "contacte" and r and same(a, d) and d["stale"], f"{L} page Favoris : statut changé puis rechargement périodique, rien ne bouge ({say(a, d)})")
    c4.locator(".stale-undo").click(); page.wait_for_timeout(500); e = st(k4, "#fav-cards")
    check(same(a, e) and e["pressed"] == "true" and not e["stale"] and page.locator("#fav-count").inner_text() == "8", f"{L} page Favoris : Annuler remet l'étoile, la fiche n'a pas bougé ({say(a, e)})")
    c4.locator(".fav").click(); page.wait_for_timeout(300)
    page.locator("#tabbtn-list").click(); page.wait_for_timeout(300); page.locator("#tabbtn-fav").click(); page.wait_for_timeout(400)
    check(page.locator("#fav-cards .fcard").count() == 7, f"{L} page Favoris rouverte : la fiche retirée n'y est plus (7 fiches)")

    # comparison page: a star in a column
    codes = page.evaluate("ks => ks.slice(0, 3).map(k => window.__appart.S.byKey.get(k).code)", keys)
    page.evaluate("c => { location.hash = '#comparer=' + c.join(','); }", codes)
    page.wait_for_selector("#compare th.cmp-id .fav", timeout=15000); page.wait_for_timeout(600)
    page.evaluate("window.scrollTo(0, 400)"); page.wait_for_timeout(200)
    pos = "() => { const s = document.getElementById('cmp-scroll'); return [Math.round(scrollY), s ? Math.round(s.scrollLeft) : -1, s ? Math.round(s.scrollTop) : -1, document.querySelectorAll('#compare th.cmp-id').length]; }"
    a = page.evaluate(pos); star = page.locator(f"#compare th.cmp-id[data-code='{codes[1]}'] .fav")
    star.click(); page.wait_for_function("c => document.querySelector(`#compare th.cmp-id[data-code='${c}'] .fav`).getAttribute('aria-pressed') === 'false'", arg=codes[1]); page.wait_for_timeout(400)
    b = page.evaluate(pos)
    check(a[0] > 0 and a == b, f"{L} comparaison : étoile d'une colonne retirée, la page et le tableau ne bougent pas ({a} → {b})")
    star.click(); page.wait_for_timeout(400)
    page.evaluate("history.replaceState(null, '', location.pathname); window.dispatchEvent(new HashChangeEvent('hashchange'))"); page.wait_for_timeout(300)

    # map: the list beside it
    page.locator("#tabbtn-map").click(); page.wait_for_selector("#map-list .mini", timeout=15000); page.wait_for_timeout(800)
    ml = "() => { const b = document.getElementById('map-list'); return [Math.round(b.scrollTop), b.children.length]; }"
    page.evaluate("document.getElementById('map-list').scrollTop = 900"); page.wait_for_timeout(200)
    a = page.evaluate(ml)
    page.evaluate("k => import('./static/js/store.js').then(m => m.setFav(m.S.byKey.get(k), false).then(() => m.setStatus(m.S.byKey.get(k), 'contacte')))", keys[0]); page.wait_for_timeout(400)
    b = page.evaluate(ml); r = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(500); c = page.evaluate(ml)
    check(a[0] > 300 and a == b and r and a == c, f"{L} carte : la liste à côté garde sa position après une étoile, un statut, puis un rechargement périodique ({a} → {b} → {c})")
    no_junk(page, "défilement")
    own = _own(errors)
    check(not own, f"{L} aucune erreur de console" + (": " + " | ".join(own[:3]) if own else ""))
    ctx.close()


def withdrawn(browser, tmp, servers):
    """Withdrawn flats (every publication removed) are hidden wherever flats are browsed, favourites included, and shown
    again on request: list, favourites page and its counter, map, common favourites, « Comparer mes favoris ». A flat
    withdrawn while the page is open keeps its place; a link to it still opens it; back online, it is there again with
    its star and status; « introuvable » is not withdrawn. Its own fixture, server and dashboard database."""
    import fixture
    L = "[retirées]"
    db = tmp / "withdrawn-fixture.db"; fixture.build(db)
    srv = Server("dash.app:app", {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "withdrawn.db")}); servers.append(srv)
    base = f"http://127.0.0.1:{srv.port}/"

    def set_status(keys, status):
        c = sqlite3.connect(db)
        with c:
            for k in keys:
                src, sid = k.split(":", 1)
                c.execute("UPDATE listings SET status = ?, removed_at = ?, updated_at = ? WHERE source = ? AND source_id = ?",
                          (status, "2026-11-12T08:00:00Z" if status == "removed" else None, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), src, sid))
        c.close()
        time.sleep(5.6)      # the server reads the database again 5 s after its last read (dash/app.py, CACHE_SECONDS)
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(500)
    S = "window.__appart.S"
    n_gone0 = page.evaluate(f"{S}.groups.filter(g => g.status === 'removed').length")
    line = lambda sel="#gone-line": page.locator(sel).inner_text().strip() if page.locator(sel).count() and page.locator(sel).is_visible() else ""
    check(n_gone0 > 0 and page.locator("#cards .card.is-removed").count() == 0 and line() == f"{n_gone0} annonces retirées masquées — Afficher" and not page.locator("#f-removed").is_checked(),
          f"{L} liste : les {n_gone0} annonces retirées sont masquées par défaut, une ligne le dit (« {line()} »)")
    # three favourites, one of them with a status; the other profile stars the first one too
    picked = page.evaluate("[...document.querySelectorAll('#cards .card:not(.is-cut)')].slice(1, 4).map(c => { const g = window.__appart.S.byKey.get(c.dataset.key); return { key: g.key, code: g.code, members: g.members.map(m => m.key) }; })")
    A, B, C = picked
    for f in picked:
        page.locator(f'#cards .card[data-key="{f["key"]}"] .fav').click(); page.wait_for_timeout(200)
    page.locator(f'#cards .card[data-key="{A["key"]}"] select').first.select_option("visite"); page.wait_for_timeout(300)
    for m in A["members"]:
        _api(base, "api/favourite", {"profile": "p1", "source": m.split(":", 1)[0], "source_id": m.split(":", 1)[1], "on": True})
    check(page.locator("#fav-count").inner_text() == "3", f"{L} trois favoris, compteur à 3")
    # ---- withdrawn while the page is open: the card keeps its place, dimmed, and says so; the counter follows
    idx = "k => [...document.querySelectorAll('#cards .card')].findIndex(c => c.dataset.key === k)"
    i0 = page.evaluate(idx, A["key"])
    set_status(A["members"], "removed")
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(700)
    card = page.locator(f'#cards .card[data-key="{A["key"]}"]')
    note = card.locator(".stale-note").inner_text() if card.count() else ""
    check(card.count() == 1 and page.evaluate(idx, A["key"]) == i0 and "is-stale" in card.get_attribute("class") and "is-removed" in card.get_attribute("class") and note.startswith("Annonce retirée — elle sera masquée au prochain rechargement"),
          f"{L} annonce retirée pendant que la page est ouverte : la carte garde sa place (rang {i0}), estompée, avec « {note.strip()} »")
    check(page.locator("#fav-count").inner_text() == "2" and line().startswith(f"{n_gone0 + 1} annonces retirées masquées"), f"{L} le compteur des favoris ne compte plus la retirée (2), la ligne en compte une de plus (« {line()} »)")
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(700)
    check(card.count() == 1 and page.evaluate(idx, A["key"]) == i0, f"{L} un second rechargement périodique la laisse encore en place")
    # ---- favourites page
    page.locator("#tabbtn-fav").click(); page.wait_for_timeout(500)
    fkeys = lambda: page.evaluate("[...document.querySelectorAll('#fav-cards .fcard')].map(c => c.dataset.key)")
    check(sorted(fkeys()) == sorted([B["key"], C["key"]]) and line("#fav-gone") == "Afficher le favori retiré", f"{L} page Favoris : 2 fiches, la retirée masquée, « {line('#fav-gone')} »")
    page.locator("#fav-gone-toggle").click(); page.wait_for_timeout(400)
    fa = page.locator(f'#fav-cards .fcard[data-key="{A["key"]}"]')
    flag = fa.locator(".badges .badge.bad").first.inner_text() if fa.count() else ""
    check(len(fkeys()) == 3 and fkeys()[-1] == A["key"] and "is-removed" in fa.get_attribute("class") and flag.startswith("retirée le 12/11") and fa.locator("select").input_value() == "visite" and line("#fav-gone") == "Masquer le favori retiré",
          f"{L} « Afficher » : la retirée revient en dernier, estompée, « {flag} », statut gardé ; le bouton devient « {line('#fav-gone')} »")
    check(page.locator("#fav-count").inner_text() == "2" and "(3)" in page.locator("#fav-mine").inner_text(), f"{L} le compteur de la navigation reste à 2, l'onglet « Les miens » compte ce qui est affiché ({page.locator('#fav-mine').inner_text()})")
    check(page.evaluate("[...document.querySelectorAll('.gone-line, .gone-line *, .stale-note, .stale-note *')].every(e => [...e.attributes].every(a => !a.value.includes('<')) && !e.textContent.includes('<'))"), f"{L} lignes « retirées » : du texte seul, aucun balisage dans un attribut")
    shot(page, "withdrawn-favourites")
    page.locator("#fav-gone-toggle").click(); page.wait_for_timeout(400)
    check(len(fkeys()) == 2 and line("#fav-gone") == "Afficher le favori retiré", f"{L} second clic : masquée de nouveau")
    page.locator("#fav-gone-toggle").click(); page.wait_for_timeout(300)
    page.reload(); page.wait_for_function("window.__appart && window.__appart.S.pending !== 'loading'", timeout=20000); page.wait_for_timeout(600)
    check(len(fkeys()) == 2 and page.locator("#fav-count").inner_text() == "2" and line("#fav-gone") == "Afficher le favori retiré", f"{L} après rechargement de la page, le choix n'est pas gardé : 2 fiches, compteur 2")
    # ---- « Comparer mes favoris »
    page.locator("#cmp-favs").click(); page.wait_for_timeout(700)
    toasts = page.evaluate("[...document.querySelectorAll('.toast')].map(t => t.innerText.replace(/\\s+/g, ' ').trim())")
    cols = page.evaluate("decodeURIComponent(location.hash)")
    check(A["code"] not in cols and B["code"] in cols and C["code"] in cols and any(t.startswith("1 favori retiré masqué dans cette comparaison.") for t in toasts), f"{L} « Comparer mes favoris » : la retirée n'est pas reprise et c'est dit ({cols} ; {toasts})")
    page.locator(".toast button", has_text="Afficher").click(); page.wait_for_timeout(400)
    rows = page.evaluate("[...document.querySelectorAll('#cmp-favpick .cmp-pick')].map(b => [b.dataset.code, b.classList.contains('is-removed'), b.getAttribute('aria-checked'), b.innerText.replace(/\\s+/g, ' ')])")
    check(len(rows) == 3 and rows[-1][0] == A["code"] and rows[-1][1] and "retirée le 12/11" in rows[-1][3] and line("#cmp-favpick-gone") == "1 favori retiré affiché — Masquer", f"{L} sur demande, le choix des favoris la montre en dernier, signalée ({rows[-1]})")
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    # ---- a comparison and a short link that name it explicitly still show it
    page.goto(base + f"#comparer={A['code']},{B['code']}"); page.reload(); page.wait_for_selector(".cmp-table, #cmp-root table", timeout=15000); page.wait_for_timeout(600)
    txt = page.evaluate("document.body.innerText")
    check("retirée le 12/11" in txt and "plus dans la base" not in txt, f"{L} comparaison ouverte par lien avec la retirée : elle y est, signalée « retirée le 12/11 »")
    page.goto(base + f"#a:{A['code']}"); page.reload(); page.wait_for_selector("#sheet.open", timeout=15000); page.wait_for_function("!document.querySelector('#sheet-body .sheet-wait')", timeout=15000); page.wait_for_timeout(400)
    check("retirée le 12/11" in page.locator("#sheet-body").inner_text(), f"{L} lien court vers la retirée : sa fiche s'ouvre, avec la mention « retirée le »")
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    # ---- list: the switch of the filters, the same wording as a chip
    page.goto(base); page.reload(); wait_cards(page, splash=False); page.wait_for_timeout(500)
    check(page.locator(f'#cards .card[data-key="{A["key"]}"]').count() == 0 and line() == f"{n_gone0 + 1} annonces retirées masquées — Afficher", f"{L} liste rechargée : la retirée n'y est plus (« {line()} »)")
    page.locator("#gone-toggle").click(); page.wait_for_timeout(600)
    while page.locator("#more-btn").is_visible():
        page.locator("#more-btn").click(); page.wait_for_timeout(200)
    flags = page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => c.classList.contains('is-removed'))")
    chips = page.evaluate("[...document.querySelectorAll('#active-filters .fchip span')].map(e => e.innerText)")
    check(flags.count(True) == n_gone0 + 1 and flags == sorted(flags) and chips == ["Annonces retirées affichées"] and page.locator("#f-removed").is_checked() and line() == f"{n_gone0 + 1} annonces retirées affichées — Masquer",
          f"{L} « Afficher » : l'interrupteur « Afficher les retirées » des filtres est mis, étiquette « {chips} », les {flags.count(True)} retirées après les {flags.count(False)} en ligne, « {line()} »")
    # ---- map: same switch
    page.locator("#tabbtn-map").click(); page.wait_for_selector("#map-list .mini", timeout=15000); page.wait_for_timeout(800)
    mini = lambda: page.locator(f'#map-list .mini[data-key="{A["key"]}"]').count()
    m1 = mini(); t1 = line("#map-gone")
    page.locator("#map-gone-toggle").click(); page.wait_for_timeout(600)
    m2 = mini(); t2 = line("#map-gone")
    check(m1 == 1 and t1.endswith("affichées — Masquer") and m2 == 0 and t2 == f"{n_gone0 + 1} annonces retirées masquées — Afficher" and page.evaluate(f"!{S}.view.showRemoved"), f"{L} carte : même interrupteur ; « {t1} » puis « {t2} », la retirée quitte la liste de la carte")
    shot(page, "withdrawn-map")
    page.set_viewport_size({"width": 390, "height": 800}); page.wait_for_timeout(500)
    box = page.locator("#map-gone").bounding_box()
    check(box and box["x"] >= 0 and box["x"] + box["width"] <= 390 and overflow(page) <= 0, f"{L} carte à 390 px : la ligne tient dans l'écran ({box})")
    shot(page, "withdrawn-map-390")
    page.set_viewport_size({"width": 1400, "height": 900}); page.wait_for_timeout(400)
    # ---- common favourites (starred by both)
    page.locator("#tabbtn-questions").click(); page.wait_for_timeout(400)
    if page.locator("#q-step-duo").count():
        page.locator("#q-step-duo").click(); page.wait_for_timeout(500)
        ck = lambda: page.evaluate("[...document.querySelectorAll('ol#q-common li')].map(li => li.dataset.key)")
        k1 = ck(); t1 = line("#q-common-gone")
        page.locator("#q-common-gone-toggle").click(); page.wait_for_timeout(400)
        k2 = ck(); t2 = line("#q-common-gone"); tag = page.locator(f'#q-common li[data-key="{A["key"]}"] .qs-tag.gone').inner_text() if A["key"] in k2 else ""
        check(A["key"] not in k1 and t1 == "1 annonce retirée masquée — Afficher" and k2 and k2[-1] == A["key"] and tag == "retirée le 12/11" and t2 == "1 annonce retirée affichée — Masquer", f"{L} coups de cœur communs : la retirée (favori des deux) masquée, « {t1} », puis en dernier avec « {tag} »")
        page.locator("#q-common-gone-toggle").click(); page.wait_for_timeout(300)
        check(A["key"] not in ck(), f"{L} coups de cœur communs : second clic, masquée de nouveau")
    else:
        check(False, f"{L} écran « À deux » introuvable")
    # ---- back online: there again by itself, star and status kept; « introuvable » is not withdrawn
    page.locator("#tabbtn-fav").click(); page.wait_for_timeout(400)
    set_status(A["members"], "active"); set_status(B["members"], "missing")
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(800)
    fa = page.locator(f'#fav-cards .fcard[data-key="{A["key"]}"]'); fb = page.locator(f'#fav-cards .fcard[data-key="{B["key"]}"]')
    check(len(fkeys()) == 3 and fa.count() == 1 and "is-removed" not in fa.get_attribute("class") and fa.locator("select").input_value() == "visite" and fa.locator(".fav").get_attribute("aria-pressed") == "true"
          and page.locator("#fav-count").inner_text() == "3" and line("#fav-gone") == "", f"{L} annonce remise en ligne : elle revient d'elle-même dans les favoris, étoile et statut gardés, compteur à 3, plus de ligne « retirés »")
    check(fb.count() == 1 and "introuvable au dernier passage" in fb.inner_text() and "is-removed" not in fb.get_attribute("class"), f"{L} annonce « introuvable au dernier passage » : pas retirée, elle reste affichée avec sa mention")
    page.locator("#tabbtn-market").click(); page.wait_for_timeout(1200)
    own = [e for e in _own(errors) if not e.startswith("failed:")]      # (requests cancelled by the reloads above are not errors)
    check(page.locator("#market").inner_text().strip() != "" and not own, f"{L} page Marché intacte, aucune erreur de la page ({own[:3]})")
    no_junk(page, L)
    ctx.close()


def statusby(browser, tmp, servers):
    """Who put a flat in its status, and when (status history): a status set as Bruno, another as Chloé, the card says
    « par … »; filter « À contacter » + « par Chloé » + since today, chips; sort by the date of passage, its label; a card
    that leaves the filter stays dimmed with « Annuler », which undoes the change; persistence after a reload; the
    detail sheet's short history; 390 px dark. On the fixture, with its own dashboard database."""
    import fixture
    fdb = tmp / "statusby-fixture.db"
    fx = Server("dash.app:app", {"AFFUT_DB": str(fdb), "AFFUT_DASHBOARD_DB": str(tmp / "d-statusby.db")}); servers.append(fx)
    base = f"http://127.0.0.1:{fx.port}/"
    fixture.build(fdb, photos_base=base + "static/brand/icons/")
    L = "[statut par 1400 px clair]"
    nb = lambda t: t.replace(" ", " ").replace("\xa0", " ")
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme="light")
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(400)
    A, B = page.evaluate("[...document.querySelectorAll('#cards .card:not(.is-cut)')].slice(0, 2).map(c => c.dataset.key)")
    card = lambda k: page.locator(f'#cards .card[data-key="{k}"]')
    by = lambda k: nb(card(k).locator(".status-by").inner_text()) if card(k).locator(".status-by").is_visible() else ""
    check(by(A) == "" and by(B) == "", f"{L} statut par défaut : aucune mention « par … »")
    card(A).locator("select.chip-select").select_option("a_contacter"); page.wait_for_timeout(500)
    t = card(A).locator(".status-by").get_attribute("title") or ""
    check(by(A).startswith("par Bruno") and "par Bruno" in t and "/20" in t and "<" not in t, f"{L} statut mis par Bruno : la carte dit « {by(A)} », titre « {t} »")
    # Chloé, in her own browser (each member has their session)
    ctx.close(); ctx = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900}, color_scheme="light")
    page = ctx.new_page(); watch(page, errors); page.goto(base); wait_cards(page); page.wait_for_timeout(400)
    card(B).locator("select.chip-select").select_option("a_contacter"); page.wait_for_timeout(500)
    check(by(B).startswith("par Chloé") and by(A).startswith("par Bruno"), f"{L} Chloé met une autre annonce « À contacter » : « {by(B)} », la première reste « {by(A)} »")
    hist = page.evaluate("fetch('api/status-history').then(r => r.json())")["history"]
    check(any(e["profile"] == "p1" for v in hist.values() for e in v) and any(e["profile"] == "p2" for v in hist.values() for e in v), f"{L} historique enregistré côté serveur, avec l'auteur de chaque changement")
    # filters: status, by Chloé, since today
    page.locator("#filters-toggle").click(); page.wait_for_timeout(400)
    if not page.locator("#fst-a_contacter").is_visible():
        page.locator("#fg-suivi summary").click(); page.wait_for_timeout(300)
    page.locator("#fst-a_contacter").click(); page.wait_for_timeout(200)
    check(page.locator("#f-statusBy").is_visible() and page.locator("#f-statusSince").is_visible(), f"{L} « Mis dans ce statut par » et « Depuis » visibles dans « Score & suivi »")
    page.locator("#fby-p1").click(); page.wait_for_timeout(200)
    page.locator("label:has(#fsince-d0)").click(); page.wait_for_timeout(300)
    check(page.locator("#fby-p1").get_attribute("aria-pressed") == "true" and page.locator("#fsince-d0").is_checked(), f"{L} choix « Chloé » et « Aujourd'hui » marqués")
    shot(page, "desktop-light-statut-par-filtres", wait=200)
    page.locator("#fsheet-close").click(); page.wait_for_timeout(400)
    chips = [nb(c) for c in page.locator("#active-filters .fchip span").all_inner_texts()]
    keys = lambda: page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => c.dataset.key)")
    check(chips == ["Statut : À contacter", "par Chloé", "passé à ce statut aujourd'hui"] and keys() == [B], f"{L} pastilles {chips} ; seule l'annonce de Chloé reste ({len(keys())})")
    page.locator("#active-filters .fchip", has_text="par Chloé").click(); page.wait_for_timeout(400)
    check(sorted(keys()) == sorted([A, B]), f"{L} pastille « par Chloé » retirée : les deux annonces « À contacter » reviennent")
    # sort by the date of passage: the label names the one status chosen
    pick(page, "#sort-key", "statusAt"); page.wait_for_timeout(500)
    lab = nb(page.locator("#sort-key").inner_text())
    check("Date de passage en « À contacter »" in lab and keys() == [B, A], f"{L} tri « {lab} » : la plus récente d'abord ({keys() == [B, A]})")
    # a card that no longer matches stays in place, dimmed, with Annuler, which undoes the change and keeps its author
    card(B).locator("select.chip-select").select_option("contacte"); page.wait_for_timeout(600)
    stale = card(B).count() == 1 and "is-stale" in (card(B).get_attribute("class") or "") and card(B).locator(".stale-undo").is_visible()
    check(stale and keys()[0] == B, f"{L} statut changé hors du filtre : la carte reste à sa place, estompée, avec « Annuler »")
    card(B).locator(".stale-undo").click(); page.wait_for_timeout(600)
    h2 = page.evaluate("fetch('api/status-history').then(r => r.json())")["history"]
    bm = page.evaluate("k => window.__appart.S.byKey.get(k).members.map(m => m.key)", B)
    check(by(B).startswith("par Chloé") and all([e["status"] for e in h2.get(m, [])] in ([], ["a_contacter"]) for m in bm), f"{L} « Annuler » : de nouveau « À contacter », « {by(B)} », le changement annulé ôté de l'historique")
    # persistence after a reload
    page.reload(); wait_cards(page); page.wait_for_timeout(400)
    chips = [nb(c) for c in page.locator("#active-filters .fchip span").all_inner_texts()]
    check(val(page, "#sort-key") == "statusAt" and chips == ["Statut : À contacter", "passé à ce statut aujourd'hui"] and by(B).startswith("par Chloé") and by(A).startswith("par Bruno"),
          f"{L} après rechargement : tri, pastilles {chips} et mentions « par … » gardés")
    # the detail sheet: short history
    card(B).locator(".body .price").click(); page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000); page.wait_for_timeout(500)
    log = nb(page.locator("#sheet .status-log").inner_text()) if page.locator("#sheet .status-log").is_visible() else ""
    check(log.startswith("Historique du statut : À contacter — Chloé, ") and "Contacté" not in log, f"{L} fiche, « Suivi et notes » : « {log} »")
    tips = page.evaluate("[...document.querySelectorAll('.status-by, .status-log, #f-statusBy *, #f-statusSince *')].every(e => [...e.attributes].every(a => !a.value.includes('<')) && !e.textContent.includes('<'))")
    check(tips, f"{L} mentions et filtres : du texte seul, aucun balisage dans un attribut")
    page.locator("#sheet-close").click(); page.wait_for_timeout(400)
    no_junk(page, L)
    own = _own(errors)
    check(not own, f"{L} aucune erreur de la page ({own[:3]})")
    ctx.close()
    # 390 px, dark: same base, the state is shared
    L = "[statut par 390 px sombre]"
    ctx = new_ctx(browser, profile="p1", viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme="dark", user_agent=PHONE_UA)
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(400)
    check(by(A).startswith("par Bruno") and by(B).startswith("par Chloé") and overflow(page) <= 0, f"{L} mentions « {by(A)} » / « {by(B)} », pas de défilement horizontal")
    page.locator("#filters-toggle").tap(); page.wait_for_timeout(500)
    if not page.locator("#fby-p1").is_visible():
        page.locator("#fg-suivi summary").tap(); page.wait_for_timeout(300)
    page.locator("#f-statusBy").scroll_into_view_if_needed()
    seg = page.locator("#f-statusBy").bounding_box()
    check(seg and seg["x"] >= 0 and seg["x"] + seg["width"] <= 390 and overflow(page) <= 0, f"{L} « Mis dans ce statut par » tient dans la feuille")
    shot(page, "mobile-dark-statut-par-filtres", wait=200)
    page.locator("#fsheet-close").tap(); page.wait_for_timeout(400)
    shot(page, "mobile-dark-statut-par-liste")
    no_junk(page, L)
    own = _own(errors)
    check(not own, f"{L} aucune erreur de la page ({own[:3]})")
    ctx.close()


def main():
    SHOTS.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="appart-web-"))
    n_real = real_count()
    if n_real > 0:
        sys.path.insert(0, str(WEB))
        os.environ["AFFUT_DB"] = str(REAL_DB)
        from dash import adapter
        err = adapter.load()["db"]["error"]
        if err:
            print(f"Base réelle illisible par la couche de lecture ({err}) : repli sur le jeu d'essai.", flush=True)
            n_real = 0
    db = REAL_DB if n_real > 0 else tmp / "fixture.db"
    env = {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "dashboard.db")}
    ref_dir = REAL_DB.parent.parent / "data"           # the demo's reference files (stations, workplace, travel zones)
    if n_real > 0 and (ref_dir / "stations.json").exists():
        env.update({"AFFUT_DATA_DIR": str(ref_dir), "AFFUT_ROUTING_DIR": str(ref_dir)})
    servers = []
    try:
        main_srv = Server("dash.app:app", env); servers.append(main_srv)
        base = f"http://127.0.0.1:{main_srv.port}/"
        if n_real > 0:
            label = f"base réelle, {n_real} annonces"
        else:
            import fixture
            label = f"jeu d'essai, {fixture.build(db, photos_base=base + 'static/brand/icons/')} annonces"
        print("Données :", label, flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"])
            only = sys.argv[1] if len(sys.argv) > 1 else ""
            if only in ("", "desktop", "perf"):
                desktop(browser, base, "light", "bureau")
            if only in ("", "mobile"):
                mobile(browser, base, "light", "mobile")
            if only in ("", "dark"):
                desktop(browser, base, "dark", "bureau", full=False)
                mobile(browser, base, "dark", "mobile", full=False)
            if only in ("", "cards"):
                card_layout(browser, base)
                lean_list(browser, base)
            if only in ("", "scrollkeep"):
                scrollkeep(browser, tmp, servers, db)
            if only in ("", "withdrawn"):
                withdrawn(browser, tmp, servers)
            if only in ("", "people"):
                people(browser, base)
            if only in ("", "questions"):
                questions(browser, base)
            if only in ("", "fields"):
                fields(browser, tmp, servers)
            if only in ("", "filters"):
                filters(browser, tmp, servers)
            if only in ("", "statusby"):
                statusby(browser, tmp, servers)
            if only in ("", "sorting"):
                sorting(browser, base)
            if only in ("", "map"):
                mapclusters(browser, tmp, servers)
            if only in ("", "lines"):
                raillines(browser, base)
            if only in ("", "journeys"):
                journeys(browser, base)
            if only in ("", "market"):
                market_fine(browser, base, tmp, servers)
            if only in ("", "dups"):
                dups(browser, tmp, servers)
            if only in ("", "gallery"):
                merged_gallery(browser, tmp, servers)
            if only in ("", "duo"):
                duo(browser, tmp, servers)
            if only in ("", "extra"):
                extras(browser, base, env, tmp, servers)
            browser.close()
    finally:
        for s in servers:
            s.stop()
    failed = [w for ok, w in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec"
          + (f", {len(SKIPPED)} section(s) sautée(s) faute de données ({' ; '.join(SKIPPED)})" if SKIPPED else "") + f". Données : {label}.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
