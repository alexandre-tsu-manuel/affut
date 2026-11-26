"""Real-browser check of "Doublons à vérifier" (Playwright Chromium, headless). Starts its own servers on free ports,
each with its own fixture database (tests/test_dups.build_cases) and dashboard database; never the live ones.

    .venv/bin/python tests/browser_check_dups.py [desktop|mobile|speed|dark]
Screenshots go to web/screenshots/doublons-*.png. Exit code 1 when a check fails.
"""
from __future__ import annotations

import os
import re
import socket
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
sys.path.insert(0, str(WEB / "tests"))
sys.path.insert(0, str(WEB))
RESULTS: list[tuple[bool, str]] = []
PHONE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
PIXEL = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
BLOCKED = re.compile(r"^https?://([^/]*\.)?(leboncoin\.fr|seloger\.com|cloudimg\.io)(/|$)")
BAD_TEXT = r"""(() => { const t = document.querySelector('#dupreview').innerText; const m = t.match(/(^|[^\p{L}])(null|undefined|NaN|\[object [A-Za-z]+\])(?![\p{L}])/u); return m ? t.slice(Math.max(0, m.index - 40), m.index + 40).replace(/\s+/g, ' ') : ''; })()"""
SAME_GROUP = "([a, b]) => { const S = window.__appart.S; return !!S.byKey.get(a) && S.byKey.get(a) === S.byKey.get(b); }"
CONTRAST = """(sel) => { const el = document.querySelector(sel); if (!el) return 0;
  const rgb = c => c.match(/[\\d.]+/g).slice(0, 3).map(Number), lum = c => { const [r, g, b] = rgb(c).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  let bg = null; for (let e = el; e && !bg; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c && !/rgba\\(0, 0, 0, 0\\)|transparent/.test(c)) bg = c; }
  const a = lum(getComputedStyle(el).color), b = lum(bg || 'rgb(255,255,255)'); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }"""


def server_groups(srv, keys, want, timeout=10.0):
    """Poll the server until the listings `keys` are (want=True) or are not (False) in one group, or the group has
    the kind `want` (a string). During a review the page does not redraw the list behind it: the server is asked."""
    import json
    end = time.time() + timeout
    while True:
        ls = {l["key"]: l for l in json.loads(urllib.request.urlopen(srv.base + "api/listings", timeout=30).read())["listings"]}
        gs = [ls[k]["dup_group"] for k in keys]
        one = gs[0] is not None and len(set(gs)) == 1
        ok = (one and (ls[keys[0]]["dup"] or {}).get("kind") == want) if isinstance(want, str) else one == want
        if ok or time.time() > end:
            return ok
        time.sleep(0.15)


def check(ok, what: str):
    RESULTS.append((bool(ok), what))
    print(("  ok    " if ok else "  FAIL  ") + what, flush=True)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Server:
    def __init__(self, env: dict, members=None):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}/"
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "dash.app:app", "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"],
                                     cwd=WEB, env={**os.environ, **bc_auth.prepare(env, self.port, members or bc_auth.TWO), "APPART_DEDUP_FORCE": "1"})
        for _ in range(80):
            try:
                urllib.request.urlopen(self.base + "api/reference", timeout=1)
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


def start(tmp: Path, name: str):
    """A server of its own with the fixture of the review: (server, {name: listing key})."""
    from test_dups import build_cases
    db = tmp / f"{name}.db"
    srv = Server({"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / f"{name}-dash.db")})
    keys = build_cases(db, photos_base=srv.base + "static/brand/icons/")
    return srv, keys


def new_ctx(browser, profile="p2", **kw):
    # the page's CSP (script-src 'self') forbids string evaluation: Playwright's wait_for_function("…") needs it lifted
    # the checks read the page in French (its language follows the browser's, dash/lang.py): browser_check_i18n.py reads it
    # in English
    ctx = browser.new_context(**{"bypass_csp": True, "locale": "fr-FR", **kw})
    ctx.forbidden = []
    def block(route):
        ctx.forbidden.append(route.request.url)
        route.fulfill(status=200, content_type="image/gif", body=PIXEL)
    ctx.route(BLOCKED, block)
    # signed in as that member (browser_check_auth: a session per member, the same cookie for every test server)
    ctx.add_cookies(bc_auth.cookies(profile))
    return ctx


def open_page(ctx, url):
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.on("console", lambda m: page.errors.append(m.text) if m.type == "error" else None)
    page.goto(url)
    page.wait_for_function("window.__appart && window.__appart.S.loaded && document.querySelector('#cards .card, #empty:not([hidden])')", timeout=15000)
    page.wait_for_selector("#splash", state="hidden", timeout=8000)
    return page


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.wait_for_timeout(350)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)
    print(f"        screenshot {SHOTS / (name + '.png')}", flush=True)


def tab_counts(page):
    return page.locator("#dr-tab-pending").inner_text(), page.locator("#dr-tab-decided").inner_text()


def wait_case(page):
    page.wait_for_selector("#dupreview .dr-facts, #dupreview .dr-empty, #dupreview .dr-rows", timeout=10000)


def go_to_case(page, key):
    """Show the pending case that involves the listing `key`."""
    page.evaluate("""(key) => { const d = window.__dups, i = d.queue().findIndex(c => c.a.key === key || c.b.key === key); if (i < 0) throw new Error('no case for ' + key); d.V.index = i; d.render(); }""", key)
    page.wait_for_function("(key) => { const c = window.__dups.queue()[window.__dups.V.index]; return c && (c.a.key === key || c.b.key === key) && document.querySelector('#dupreview .dr-facts'); }", arg=key, timeout=10000)


def wait_counts(page, pending, decided):
    page.wait_for_function("([p, d]) => document.querySelector('#dr-tab-pending')?.textContent === `À vérifier (${p})` && document.querySelector('#dr-tab-decided')?.textContent === `Déjà tranchés (${d})`",
                           arg=[pending, decided], timeout=10000)


def cards_for(page, text):
    """Number of cards the list shows for a search text."""
    page.fill("#f-text", text)
    page.wait_for_timeout(700)
    return page.locator("#cards .card").count()


# ------------------------------------------------------------------------------------------------ desktop
def desktop(browser, tmp, scheme="light"):
    tag = "desktop" if scheme == "light" else "desktop-dark"
    print(f"\n[{tag}] 1400 x 900")
    srv, K = start(tmp, tag)
    try:
        ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme=scheme)
        page = open_page(ctx, srv.base)
        page.wait_for_selector("#dups-badge:not([hidden])", timeout=8000)
        check(page.locator("#dups-badge .n").inner_text() == "4", "[liste] le compteur discret de l'en-tête annonce 4 cas à vérifier")
        check(page.locator("#dups-link").inner_text() == "Doublons à vérifier (4)", "[liste] le pied de page mène à « Doublons à vérifier (4) »")
        check(page.locator(".tabs button", has_text="Doublons").count() == 0, "[liste] la page n'est pas un onglet principal")
        check(cards_for(page, "témoin Seine") == 2, "[liste] avant décision : deux cartes pour les deux annonces « témoin »")
        page.fill("#f-text", "")
        if scheme == "light":
            shot(page, "doublons-desktop-liste-compteur")

        page.click("#dups-badge"); wait_case(page)
        check(page.evaluate("document.body.classList.contains('view-dups')") and page.locator("#dupreview h1").inner_text() == "Doublons à vérifier", "[page] le compteur ouvre la page « Doublons à vérifier »")
        check(page.url.endswith("#doublons"), "[page] l'adresse est #doublons (rechargeable, partageable)")
        check(tab_counts(page) == ("À vérifier (4)", "Déjà tranchés (0)"), f"[page] onglets « À vérifier (4) » et « Déjà tranchés (0) » : {tab_counts(page)}")
        check(page.locator("#dr-pos-text").inner_text() == "Cas 1 sur 4", "[page] un cas à la fois : « Cas 1 sur 4 »")
        check(page.locator("#cards").is_hidden() and page.locator("#hero").is_hidden(), "[page] la liste et l'en-tête de recherche sont masqués pendant la revue")
        first = page.evaluate("window.__dups.queue().map(c => c.class)")
        check(first[:2] == ["uncertain", "uncertain"] and "probable" not in first, f"[file] les regroupements incertains d'abord, pas de « probable » par défaut : {first}")

        # the case with markup in its description
        go_to_case(page, K["d2"])
        sides = page.locator("#dupreview .dr-side")
        check(sides.count() == 2 and abs(sides.nth(0).bounding_box()["y"] - sides.nth(1).bounding_box()["y"]) < 2 and sides.nth(1).bounding_box()["x"] > sides.nth(0).bounding_box()["x"] + 300,
              "[cas] deux colonnes côte à côte sur un écran large")
        rows = page.locator("#dupreview .dr-facts tbody tr")
        labels = [rows.nth(i).locator("th").inner_text().replace(" ≠", "") for i in range(rows.count())]
        check(labels == ["Site", "Loyer", "Surface", "Pièces", "Étage", "Lieu", "Agence", "Référence", "Date"], f"[cas] le tableau compare site, loyer, surface, pièces, étage, lieu, agence, référence, date : {labels}")
        text = page.locator("#dupreview .dr-facts").inner_text()
        check("Bien'ici" in text and "SeLoger" in text and "LOC-4471" in text and "Agence du Parc" in text and "2e étage" in text, "[cas] valeurs des deux annonces (sites, référence, agence, étage)")
        check(page.locator("#dupreview .dr-facts tr.differs").count() >= 1 and "1 480" in page.locator("#dupreview .dr-facts tr.differs").first.inner_text().replace(" ", " "),
              "[cas] la ligne qui diffère (loyer 1 480 € / 1 495 €) est mise en évidence")
        check(page.locator("#dr-stand").inner_text() == "Aujourd'hui regroupées sur une carte" and "descriptions très proches" in page.locator("#dr-rule").inner_text(), "[cas] dit où en est la paire et pourquoi elle est douteuse")
        agree = page.locator("#dupreview .dr-agrees").inner_text()
        check("Ce qui concorde" in agree and "Ce qui diffère" in agree and "Même commune" in agree and "Loyers différents" in agree and "% en commun" in agree, "[cas] listes « ce qui concorde » / « ce qui diffère » tirées des preuves")
        check(page.locator("#dupreview .dr-side a.dr-link").count() == 2 and page.locator("#dupreview .dr-side a.dr-link").first.get_attribute("target") == "_blank", "[cas] lien vers chaque annonce d'origine, dans un nouvel onglet")
        raw = page.evaluate("""() => { const box = document.querySelector('#dupreview .dr-descs'); return { text: box.textContent, html: box.innerHTML, tags: box.querySelectorAll('b, script, i, img').length,
          own: box.querySelectorAll('.own').length, common: box.querySelectorAll('.common').length, letters: box.querySelectorAll('.dr-letter').length }; }""")
        check("<b>virtuelle</b>" in raw["text"] and "<script>alert('x')</script>" in raw["text"] and "&lt;b&gt;virtuelle&lt;/b&gt;" in raw["html"] and raw["tags"] == raw["letters"],
              "[diff] le balisage d'une description reste du texte : « <b>virtuelle</b> » affiché tel quel, aucun élément créé")
        check(raw["own"] >= 1 and raw["common"] >= 2, f"[diff] parties communes atténuées ({raw['common']}) et différences surlignées ({raw['own']})")
        check(page.evaluate("getComputedStyle(document.querySelector('#dupreview .dr-descs .common')).color !== getComputedStyle(document.querySelector('#dupreview .dr-descs .own')).color"), "[diff] deux couleurs distinctes pour le commun et le propre")
        check(not page.evaluate("[...document.querySelectorAll('#dupreview [title], #dupreview [aria-label], #dupreview [data-tip]')].some(e => /[<>]/.test((e.title || '') + (e.getAttribute('aria-label') || '') + (e.dataset.tip || '')))"),
              "[diff] aucun attribut (title, aria-label, info-bulle) ne contient de balisage")
        junk = page.evaluate(BAD_TEXT)
        check(not junk, "[texte] aucun « null », « undefined », « NaN » affiché dans la page" + (f" : …{junk}…" if junk else ""))
        check(page.evaluate(CONTRAST, "#dupreview .dr-descs .own") >= 4.5 and page.evaluate(CONTRAST, "#dupreview .dr-descs .common") >= 4.5 and page.evaluate(CONTRAST, "#dr-same .dr-act-t") >= 4.5,
              f"[contraste] texte surligné, texte atténué et bouton principal lisibles en thème {scheme} (4,5:1 au moins)")
        shot(page, f"doublons-{tag}-cas")
        if scheme == "dark":
            bg = page.evaluate("getComputedStyle(document.querySelector('#dupreview .dr-case')).backgroundColor")
            check(sum(int(v) for v in re.findall(r"\d+", bg)[:3]) < 200, f"[sombre] la carte du cas est sombre : {bg}")
            page.locator("#dupreview .dr-fold").scroll_into_view_if_needed(); shot(page, f"doublons-{tag}-descriptions")
            ctx.close()
            return
        page.locator("#dupreview .dr-fold").scroll_into_view_if_needed(); shot(page, "doublons-desktop-descriptions")

        # group of three, photos in common
        go_to_case(page, K["g3"])
        also = page.locator("#dupreview .dr-also").all_inner_texts()
        check(len(also) == 1 and "Ce groupe contient aussi" in also[0] and ("Jinka" in also[0] or "Bien'ici" in also[0]), f"[groupe] un groupe de trois est revu paire par paire, avec son contexte : {also}")
        page.check("#dr-probable input"); wait_case(page)
        check(page.locator("#dr-pos-text").inner_text().endswith("sur 5"), "[file] la case « regroupements probables » ajoute le cas probable (5)")
        go_to_case(page, K["p1"])
        check(page.locator("#dupreview .dr-photo.is-same").count() == 2 and page.locator("#dupreview .dr-same-tag:visible").count() == 2, "[photos] les photos communes sont montrées en premier des deux côtés, marquées « Photo commune »")
        srcs = page.evaluate("[...document.querySelectorAll('#dupreview .dr-photo img')].map(i => i.src.split('/').pop())")
        check(len(srcs) == 2 and srcs[0] == srcs[1], f"[photos] la même image face à face : {srcs}")
        check("2 photos identiques" in page.locator("#dupreview .dr-agrees").inner_text(), "[photos] « 2 photos identiques » dans ce qui concorde")
        shot(page, "doublons-desktop-photos-communes")
        page.click("#dupreview .dr-side[data-side=A] .dr-nav.next"); page.click("#dupreview .dr-side[data-side=A] .dr-nav.next")
        check(page.locator("#dupreview .dr-side[data-side=A] .dr-count").inner_text() == "3 / 3" and page.locator("#dupreview .dr-side[data-side=A] .dr-same-tag").is_hidden(), "[photos] le carrousel continue sur les photos propres à l'annonce")
        page.uncheck("#dr-probable input"); wait_case(page)

        # keyboard: 1 = same on the near miss; the list goes from two cards to one
        go_to_case(page, K["n2"])
        check(page.locator("#dr-stand").inner_text() == "Aujourd'hui sur deux cartes", "[presque] un cas non regroupé le dit : « Aujourd'hui sur deux cartes »")
        check(not page.evaluate(SAME_GROUP, [K["n1"], K["n2"]]), "[1] avant : deux fiches distinctes")
        page.fill("#dr-note", "même cuisine"); page.locator("#dupreview h1").click()
        page.keyboard.press("1")
        wait_counts(page, 3, 1)
        page.wait_for_selector("#dr-undo", timeout=10000)
        check(page.locator(".toast", has_text="Regroupées").count() == 1 and page.locator("#dr-undo").count() == 1, "[1] confirmation avec « Annuler », et bouton « Annuler la dernière décision »")
        check(server_groups(srv, [K["n1"], K["n2"]], True), "[1] touche 1 = « Même appartement » : compteurs 3 / 1 et les deux annonces ne font plus qu'une fiche côté serveur")
        check(not page.evaluate(SAME_GROUP, [K["n1"], K["n2"]]), "[1] pendant la revue, la liste derrière la page n'est ni rechargée ni redessinée")
        check(page.locator("#dups-badge").is_hidden(), "[page] le compteur de l'en-tête ne se montre pas sur la page elle-même")
        page.click("#dupreview .dr-back"); page.wait_for_selector("#cards .card")
        check(not page.evaluate("document.body.classList.contains('view-dups')") and page.locator("#dups-badge .n").inner_text() == "3", "[retour] « ← Annonces » revient à la liste, compteur à 3")
        check(cards_for(page, "témoin Seine") == 1 and "Publiée 2 fois" in page.locator("#cards .card").first.inner_text(), "[liste] après « même appartement » : une seule carte, « Publiée 2 fois »")
        shot(page, "doublons-desktop-liste-une-carte")
        page.fill("#f-text", "")
        # undo: back to two cards, the case is back in the queue and shown again
        page.click("#dups-link"); wait_case(page)
        page.click("#dr-undo")
        wait_counts(page, 4, 0)
        check(server_groups(srv, [K["n1"], K["n2"]], False), "[annuler] côté serveur : de nouveau deux fiches")
        cur = page.evaluate("(() => { const c = window.__dups.queue()[window.__dups.V.index]; return [c.a.key, c.b.key]; })()")
        check(sorted(cur) == sorted([K["n1"], K["n2"]]), "[annuler] la dernière décision est annulée : 4 / 0, deux fiches, et le cas est de nouveau à l'écran")
        page.click("#dupreview .dr-back"); page.wait_for_selector("#cards .card")
        check(cards_for(page, "témoin Seine") == 2, "[liste] après annulation : de nouveau deux cartes")
        page.fill("#f-text", "")
        page.click("#dups-badge"); wait_case(page)

        # 3 = different on a merged pair, 2 = twin lots, S = skip, arrows
        go_to_case(page, K["d2"])
        check(page.evaluate(SAME_GROUP, [K["d1"], K["d2"]]), "[3] avant : une fiche pour les deux annonces")
        page.keyboard.press("3")
        wait_counts(page, 3, 1)
        check(server_groups(srv, [K["d1"], K["d2"]], False), "[3] touche 3 = « Différents » : la fiche se sépare en deux")
        go_to_case(page, K["m1"])
        check("alerte e-mail" in page.locator("#dupreview").inner_text(), "[alerte] deux annonces connues par une alerte e-mail seulement : dit dans le cas")
        page.keyboard.press("2")
        wait_counts(page, 2, 2)
        check(server_groups(srv, [K["m1"], K["m2"]], "lots"), "[2] touche 2 = « Lots jumeaux » : une fiche de lots (même programme, autre logement)")
        a = page.evaluate("window.__dups.queue()[window.__dups.V.index].a.key")
        page.keyboard.press("ArrowRight"); page.wait_for_timeout(250)
        b = page.evaluate("window.__dups.queue()[window.__dups.V.index].a.key")
        page.keyboard.press("ArrowLeft"); page.wait_for_timeout(250)
        check(a != b and page.evaluate("window.__dups.queue()[window.__dups.V.index].a.key") == a, "[clavier] → et ← passent d'un cas à l'autre")
        page.keyboard.press("s"); page.wait_for_timeout(250)
        order = page.evaluate("window.__dups.queue().map(c => c.a.key)")
        check(order[-1] == a and page.locator("#dr-pos-text").inner_text() == "Cas 1 sur 2", f"[clavier] S passe le cas : il va en fin de file, le suivant s'affiche")
        page.fill("#dr-note", "123s"); page.wait_for_timeout(150)
        check(tab_counts(page) == ("À vérifier (2)", "Déjà tranchés (2)"), "[clavier] taper 1, 2, 3 ou s dans la note ne décide rien")
        page.fill("#dr-note", "")

        # already decided: who, change, review, delete
        page.click("#dr-tab-decided"); page.wait_for_selector("#dr-decided .dr-row")
        rows = page.locator("#dr-decided .dr-row")
        texts = rows.all_inner_texts()
        check(rows.count() == 2 and all("par Bruno" in t for t in texts) and "Lots jumeaux" in texts[0] and "Différents" in texts[1], f"[tranchés] deux décisions, la plus récente d'abord, avec qui a décidé")
        check(page.url.endswith("#doublons-tranches"), "[tranchés] l'onglet a son adresse")
        shot(page, "doublons-desktop-tranches")
        row = page.locator("#dr-decided .dr-row.different")
        row.locator("select").select_option("same")
        page.wait_for_selector("#dr-decided .dr-row.same")
        check(server_groups(srv, [K["d1"], K["d2"]], True), "[tranchés] ... et les deux annonces sont de nouveau une fiche")
        check(tab_counts(page)[1] == "Déjà tranchés (2)", "[tranchés] changer une décision (Différents → Même appartement) regroupe aussitôt, sans créer de doublon de décision")
        page.locator("#dr-decided .dr-row.same button", has_text="Revoir").click(); wait_case(page)
        check(page.locator("#dupreview .dr-side").count() == 2 and page.locator("#dr-review-back").count() == 1 and page.locator("#dr-skip").count() == 0, "[tranchés] « Revoir » rouvre la comparaison côte à côte")
        page.click("#dr-review-back"); page.wait_for_selector("#dr-decided .dr-row")
        page.locator("#dr-decided .dr-row.same button", has_text="Supprimer").click()
        wait_counts(page, 3, 1)
        check(page.locator(".toast", has_text="Décision supprimée").count() >= 1, "[tranchés] « Supprimer » rend la paire à la détection : elle revient dans la file (3 / 1)")

        # the other profile: same queue, sees who decided
        ctx2 = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900})
        p2 = open_page(ctx2, srv.base + "#doublons-tranches"); p2.wait_for_selector("#dr-decided .dr-row")
        check(tab_counts(p2) == ("À vérifier (3)", "Déjà tranchés (1)") and "par Bruno" in p2.locator("#dr-decided .dr-row").first.inner_text(), "[profils] Chloé voit la même file et « par Bruno » sur ce qui est tranché")
        p2.click("#dr-tab-pending"); wait_case(p2)
        check(not p2.evaluate("(k) => window.__dups.queue().some(c => c.a.key === k || c.b.key === k)", K["m1"]), "[profils] un cas tranché par l'un a disparu de la file de l'autre")
        go_to_case(p2, K["n2"]); p2.click("#dr-different"); wait_counts(p2, 2, 2)
        p2.click("#dr-tab-decided"); p2.wait_for_selector("#dr-decided .dr-row")
        check("par Chloé" in p2.locator("#dr-decided .dr-row").first.inner_text(), "[profils] la décision de Chloé porte son nom")
        check(not p2.errors, f"[profils] aucune erreur de script : {p2.errors[:2]}")
        ctx2.close()

        # from a card: "Signaler un doublon" with a short code; from a detail: "Ce n'est pas le même appartement"
        page.click("#dupreview .dr-back"); page.wait_for_selector("#cards .card")
        code = page.evaluate("(k) => window.__appart.S.byKey.get(k).code", K["g1"])
        check(cards_for(page, "Argenteuil 90") >= 1, "[carte] recherche de l'annonce de départ")
        target = page.locator(f"#cards .card[data-key='{page.evaluate('(k) => window.__appart.S.byKey.get(k).key', K['p1'])}']")
        check(target.locator(".dup-report").is_visible(), "[carte] chaque carte propose « Signaler un doublon », discrètement")
        target.locator(".dup-report").click(); page.wait_for_selector("#dr-pick")
        page.fill("#dr-pick-q", "bezons"); page.wait_for_timeout(200)
        check(page.locator("#dr-pick-list .dr-pick-item").count() >= 1, "[signaler] recherche de l'autre annonce par texte (ville)")
        page.fill("#dr-pick-q", f"a/{code}"); page.wait_for_timeout(200)
        check(page.locator("#dr-pick-list .dr-pick-item").count() == 1 and f"a/{code}" in page.locator("#dr-pick-list .dr-pick-item").inner_text(), f"[signaler] ou par son code court a/{code}")
        page.fill("#dr-pick-q", "bezons 84"); page.wait_for_timeout(200)
        page.locator("#dr-pick-list .dr-pick-item").first.click()
        shot(page, "doublons-desktop-signaler")
        page.click("#dr-pick-same")
        page.wait_for_function(SAME_GROUP, arg=[K["p1"], K["g1"]], timeout=10000)
        page.wait_for_selector("#dr-pick", state="detached", timeout=10000)
        check(page.locator("#dr-pick").count() == 0 and page.evaluate("(k) => window.__appart.S.byKey.get(k).members.length", K["p1"]) == 5, "[signaler] « C'est le même appartement » : les deux fiches n'en font plus qu'une (5 publications)")
        page.locator(".toast button", has_text="Annuler").last.click()
        page.wait_for_function(f"!({SAME_GROUP})({[K['p1'], K['g1']]!r})", timeout=10000)
        check(True, "[signaler] « Annuler » dans la confirmation défait le signalement")
        page.fill("#f-text", "")
        page.evaluate("(k) => { location.hash = '#a:' + window.__appart.S.byKey.get(k).code; }", K["g1"])
        page.wait_for_selector("#sheet.open .dup-split", timeout=10000)
        n_before = page.evaluate("(k) => window.__appart.S.byKey.get(k).members.length", K["g1"])
        check(page.locator("#sheet .dup-split").count() == n_before == 3, "[détail] une fiche de trois publications propose « Ce n'est pas le même appartement » pour chacune")
        page.locator("#sheet .src-row", has_text="Jinka").locator(".dup-split").click()
        page.wait_for_function("(k) => window.__appart.S.byKey.get(k).members.length === 2", arg=K["g1"], timeout=10000)
        check(page.evaluate("(k) => window.__appart.S.byKey.get(k).members.length", K["g2"]) == 1 and not page.locator("#sheet").evaluate("e => e.classList.contains('open')"), "[détail] l'annonce Jinka a maintenant sa propre fiche, les deux autres restent ensemble")
        check(page.locator("#cards .card .dup-split").count() == 0, "[carte] pas de bouton de séparation sur les cartes elles-mêmes")
        check(not page.errors, f"[script] aucune erreur de script pendant le parcours : {page.errors[:3]}")
        check(not ctx.forbidden, f"[réseau] aucune requête vers leboncoin, seloger ou leur CDN : {ctx.forbidden[:2]}")
        ctx.close()
    finally:
        srv.stop()


# ------------------------------------------------------------------------------------------------ phone
def mobile(browser, tmp, scheme="light"):
    tag = "mobile" if scheme == "light" else "mobile-dark"
    print(f"\n[{tag}] 390 x 844")
    srv, K = start(tmp, tag)
    try:
        ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme=scheme, user_agent=PHONE_UA)
        page = open_page(ctx, srv.base)
        page.wait_for_selector("#dups-badge:not([hidden])", timeout=8000)
        box = page.locator("#dups-badge").bounding_box()
        check(box["x"] >= 0 and box["x"] + box["width"] <= 390 and page.evaluate("document.documentElement.scrollWidth") <= 390, "[390] le compteur tient dans l'en-tête, sans défilement horizontal")
        page.locator("#dups-badge").tap(); wait_case(page)
        go_to_case(page, K["d2"])
        check(page.evaluate("document.documentElement.scrollWidth") <= 390, f"[390] la page de revue ne déborde pas en largeur ({page.evaluate('document.documentElement.scrollWidth')} px)")
        check(page.locator("#dupreview .dr-case").count() == 1 and page.locator("#dr-pos-text").inner_text() == "Cas 1 sur 4" or page.locator("#dr-pos-text").inner_text().endswith("sur 4"), "[390] un cas par écran")
        sides = page.locator("#dupreview .dr-side")
        check(abs(sides.nth(0).bounding_box()["y"] - sides.nth(1).bounding_box()["y"]) < 2 and sides.nth(1).bounding_box()["x"] > 180, "[390] les deux annonces restent côte à côte (photos et tableau à deux colonnes)")
        acts = [page.locator(f"#dr-{d}").bounding_box() for d in ("same", "lots", "different")]
        bar = page.locator(".tabs").bounding_box()
        check(all(a and a["height"] >= 44 and a["y"] >= 0 and a["y"] + a["height"] <= bar["y"] + 1 for a in acts), "[390] les trois réponses sont à l'écran dès l'arrivée, hautes de 44 px au moins, au-dessus de la barre d'onglets")
        check(all(a["x"] >= 0 and a["x"] + a["width"] <= 390 for a in acts) and len({round(a["y"]) for a in acts}) == 1, "[390] trois boutons sur une ligne, sans débordement")
        clipped = page.evaluate("[...document.querySelectorAll('#dupreview .dr-act-t, #dupreview .dr-act-s')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)")
        check(not clipped, f"[390] aucun libellé de bouton coupé : {clipped}")
        check(page.locator("#dupreview .dr-act kbd").first.is_hidden(), "[390] pas de raccourcis clavier affichés sur un écran tactile")
        junk = page.evaluate(BAD_TEXT)
        check(not junk, "[texte] aucun « null », « undefined », « NaN » affiché" + (f" : …{junk}…" if junk else ""))
        shot(page, f"doublons-{tag}-cas")
        page.locator("#dupreview .dr-fold summary").tap()
        raw = page.evaluate("(() => { const box = document.querySelector('#dupreview .dr-descs'); return { text: box.textContent, tags: box.querySelectorAll('b, script').length - box.querySelectorAll('.dr-letter').length }; })()")
        check("<b>virtuelle</b>" in raw["text"] and raw["tags"] == 0, "[390] descriptions comparées : repliées par défaut, le balisage reste du texte")
        check(page.evaluate(CONTRAST, "#dupreview .dr-descs .own") >= 4.5 and page.evaluate(CONTRAST, "#dupreview .dr-descs .common") >= 4.5, f"[contraste] diff lisible en thème {scheme}")
        page.locator("#dupreview .dr-agrees").scroll_into_view_if_needed(); shot(page, f"doublons-{tag}-bas")
        if scheme == "dark":
            ctx.close()
            return
        page.locator("#dr-different").tap()
        wait_counts(page, 3, 1)
        check(server_groups(srv, [K["d1"], K["d2"]], False), "[390] « Différents » au doigt : la fiche se sépare, compteurs 3 / 1")
        page.locator("#dr-tab-decided").tap(); page.wait_for_selector("#dr-decided .dr-row")
        check(page.evaluate("document.documentElement.scrollWidth") <= 390, "[390] « Déjà tranchés » ne déborde pas")
        shot(page, "doublons-mobile-tranches")
        page.locator(".tabs button[data-tab=list]").tap(); page.wait_for_selector("#cards .card")
        check(not page.evaluate("document.body.classList.contains('view-dups')"), "[390] un onglet principal referme la page de revue")
        card = page.locator("#cards .card").first
        card.locator(".dup-report").scroll_into_view_if_needed(); card.locator(".dup-report").tap(); page.wait_for_selector("#dr-pick")
        pick = page.locator(".dr-pick-box").bounding_box()
        check(pick["x"] >= 0 and pick["x"] + pick["width"] <= 390, "[390] la fenêtre « Signaler un doublon » tient dans l'écran")
        shot(page, "doublons-mobile-signaler")
        page.locator("#dr-pick-close").tap()
        check(not page.errors, f"[script] aucune erreur de script : {page.errors[:3]}")
        check(not ctx.forbidden, f"[réseau] aucune requête vers leboncoin, seloger ou leur CDN : {ctx.forbidden[:2]}")
        ctx.close()
    finally:
        srv.stop()


# ------------------------------------------------------------------------------------------------ speed, on 110 cases
DECIDE = """async (key) => { const d = window.__dups, before = d.V.timing.case, t0 = performance.now();
  document.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
  const drawn = d.V.timing.case, sync = performance.now() - t0;
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const imgs = [...document.querySelectorAll('#dupreview .dr-photo img')];
  return { sync, painted: performance.now() - t0, changed: drawn !== before && !!document.querySelector('#dupreview .dr-facts'),
    ready: imgs.length > 0 && imgs.every(i => i.complete && i.naturalWidth > 0), thumb: imgs.some(i => i.src.includes('api/dups/thumb/')) }; }"""


def speed(browser, tmp):
    print("\n[vitesse] 1400 x 900, file de 110 cas")
    from test_dups import build_many
    db = tmp / "speed.db"
    srv = Server({"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "speed-dash.db")})
    try:
        pairs = build_many(db, n=110, photos_base=srv.base + "static/brand/icons/")
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
        from appart import dupreview                       # a decision of the automatic reviewer, as `dup-decide --by claude` records it
        conn = dupreview.connect(db)
        a, b = (conn.execute("SELECT id FROM listings WHERE source=? AND source_id=?", k.split(":", 1)).fetchone()[0] for k in pairs[-1])
        dupreview.decide(conn, a, b, "same", "claude", "mêmes surface, étage et loyer, annonces du même jour", "2026-11-12T10:00:00Z")
        dupreview.apply(conn, {"dedup": {"enabled": True, "group_twin_lots": True}}, "2026-11-12T10:00:01Z")
        conn.close()
        ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
        page = open_page(ctx, srv.base)
        page.wait_for_selector("#dups-badge:not([hidden])", timeout=8000)
        check(page.locator("#dups-badge .n").inner_text() == "109", "[vitesse] 109 cas en attente (110 moins celui tranché par Claude)")
        reqs = []
        page.on("request", lambda r: reqs.append(r.url.replace(srv.base, "")))
        t0 = page.evaluate("(() => { const t = performance.now(); document.getElementById('dups-badge').click(); return t; })()")
        page.wait_for_function("window.__dups.V.timing.drawn > 0 && document.querySelector('#dupreview .dr-facts')", timeout=10000)
        first = page.evaluate("window.__dups.V.timing.drawn") - t0
        check(first < 1000, f"[vitesse] premier cas affiché {first:.0f} ms après le clic (objectif : moins de 1 s)")
        check(page.locator("#dr-pos-text").inner_text() == "Cas 1 sur 109", "[vitesse] « Cas 1 sur 109 »")
        page.wait_for_timeout(600)
        runs = []
        for n in range(24):
            runs.append(page.evaluate(DECIDE, "123"[n % 3]))
            page.wait_for_timeout(120 if n < 16 else 0)             # then eight answers in a burst, as fast as the keys go
        painted = sorted(r["painted"] for r in runs)
        stale = [i for i, r in enumerate(runs) if not r["changed"]]
        check(not stale, "[vitesse] chaque réponse affiche aussitôt le cas suivant, complet (tableau, photos)" + (f" : réponses restées sur place {stale}" if stale else ""))
        check(painted[-1] < 150, f"[vitesse] cas suivant visible après une décision : médiane {painted[len(painted) // 2]:.0f} ms, pire {painted[-1]:.0f} ms sur 24 décisions (objectif : moins de 150 ms)")
        check(sum(r["ready"] for r in runs[:16]) >= 12, f"[vitesse] les photos du cas suivant sont déjà chargées à son arrivée ({sum(r['ready'] for r in runs[:16])} fois sur 16 au rythme d'une réponse toutes les 120 ms)")
        check(all(r["thumb"] for r in runs), "[vitesse] photos servies en petites copies locales (api/dups/thumb), pas l'original en pleine taille")
        page.wait_for_function("window.__dups.V.inflight.size === 0", timeout=20000); page.wait_for_timeout(400)
        import json
        counts = json.loads(urllib.request.urlopen(srv.base + "api/dups/count", timeout=10).read())
        check(counts["decided"] == 25 and counts["to_review"] == 85 and tab_counts(page) == ("À vérifier (85)", "Déjà tranchés (25)"), f"[vitesse] les 24 décisions sont enregistrées derrière, dans l'ordre : {counts['decided']} tranchées, {counts['to_review']} restantes, page d'accord")
        heavy = [u for u in reqs if u.startswith("api/listings") or u.startswith("api/listing?")]
        check(not heavy, f"[vitesse] aucune relecture de la liste ni du détail pendant la revue : {heavy[:3]}")
        n_sides = sum(1 for u in reqs if u.startswith("api/dups/sides"))
        check(0 < n_sides <= 30, f"[vitesse] annonces des cas suivants préchargées par lots ({n_sides} requêtes pour 24 cas)")
        # a save that fails: the case comes back, with a message
        cur = page.evaluate("window.__dups.V.timing.case")
        page.route("**/api/dups/decisions", lambda r: r.fulfill(status=503, content_type="application/json", body='{"detail":"occupée"}'), times=1)
        page.evaluate(DECIDE, "1")
        page.wait_for_selector(".toast.err", timeout=8000)
        page.wait_for_function("(c) => window.__dups.V.timing.case === c && window.__dups.V.inflight.size === 0", arg=cur, timeout=8000)
        check("revenu dans la file" in page.locator(".toast.err").last.inner_text() and tab_counts(page)[0] == "À vérifier (85)", "[vitesse] enregistrement refusé : le cas revient à l'écran, message d'erreur, compteur inchangé")
        errors = [e for e in page.errors if "503" not in e]
        # the automatic reviewer: announced above the queue, tagged, filterable, overturned by a person
        note = page.locator("#dr-claude-note")
        check(note.inner_text() == "1 cas évident déjà tranché par Claude — vérifier", f"[claude] en tête de file : « {note.inner_text()} »")
        shot(page, "doublons-desktop-file-claude")
        note.click(); page.wait_for_selector("#dr-decided .dr-row")
        rows = page.locator("#dr-decided .dr-row")
        check(rows.count() == 1 and page.locator("#dr-f-claude").get_attribute("aria-selected") == "true" and page.locator("#dr-f-claude").inner_text() == "Tranchés par Claude (1)", "[claude] le lien ouvre « Déjà tranchés » filtré sur « Tranchés par Claude (1) »")
        text = rows.first.inner_text()
        check("tranché par Claude" in text and "par Claude" in text and "mêmes surface, étage et loyer" in text, "[claude] étiquette « tranché par Claude » et sa justification d'une ligne")
        shot(page, "doublons-desktop-tranches-claude")
        page.click("#dr-f-all"); page.wait_for_timeout(200)
        check(page.locator("#dr-decided .dr-row").count() == 25 and page.locator("#dr-decided .dr-row.by-claude").count() == 1, "[claude] « Toutes (25) » : la décision de Claude reste distinguée parmi les autres")
        page.click("#dr-f-claude"); page.wait_for_timeout(200)
        page.locator("#dr-decided .dr-row.by-claude select").select_option("different")
        page.wait_for_function("window.__dups.V.decided.every(d => d.decided_by !== 'claude')", timeout=10000)
        check(server_groups(srv, list(pairs[-1]), False) and json.loads(urllib.request.urlopen(srv.base + "api/dups/count").read())["by_claude"] == 0, "[claude] l'utilisateur renverse la décision : elle devient la sienne, les annonces se séparent")
        # a member's session that names the automatic reviewer: refused (422; the reviewer writes with dupreview only)
        req = urllib.request.Request(srv.base + "api/dups/decisions", method="POST", headers={"Content-Type": "application/json", "Cookie": f"{bc_auth.COOKIE}={bc_auth.cookie_value('p2')}"},
                                     data=json.dumps({"a": pairs[-1][0], "b": pairs[-1][1], "decision": "same", "profile": "claude"}).encode())
        try:
            code = urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            code = e.code
        check(code in (409, 422), f"[claude] Claude ne peut plus revenir sur cette paire (réponse {code})")
        # leaving: the list learns everything at once, without reading the whole list again
        reqs.clear()
        n_groups = page.evaluate("window.__appart.S.groups.length")
        page.click("#dupreview .dr-back"); page.wait_for_selector("#cards .card")
        page.wait_for_function("(n) => window.__appart.S.groups.length < n", arg=n_groups, timeout=10000)
        page.wait_for_timeout(500)
        check(not [u for u in reqs if u.startswith("api/listings")], "[vitesse] en quittant la page, la liste est mise à jour en une fois, sans relecture complète")
        check(not errors, f"[vitesse] aucune erreur de script : {errors[:3]}")
        ctx.close()
    finally:
        srv.stop()


def main() -> int:
    only = sys.argv[1] if len(sys.argv) > 1 else None
    with tempfile.TemporaryDirectory(prefix="affut-dups-") as tmp, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            if only in (None, "desktop"):
                desktop(browser, Path(tmp))
            if only in (None, "mobile"):
                mobile(browser, Path(tmp))
            if only in (None, "speed"):
                speed(browser, Path(tmp))
            if only in (None, "dark"):
                desktop(browser, Path(tmp), "dark")
                mobile(browser, Path(tmp), "dark")
        finally:
            browser.close()
    bad = [w for ok, w in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)} / {len(RESULTS)} vérifications réussies")
    for w in bad:
        print("  FAIL  " + w)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
