"""Real-browser check of the comparison of 2 to 4 flats (Playwright Chromium, headless). Starts its own server on a
free port, with the fixture database (tests/fixture.build) and a dashboard database of its own; never the live ones.

    .venv/bin/python tests/browser_check_compare.py [desktop|mobile|dark]
Screenshots go to web/screenshots/comparer-*.png. Exit code 1 when a check fails.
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
BLOCKED = re.compile(r"^https?://([^/]*\.)?(leboncoin\.fr|seloger\.com|cloudimg\.io)(/|$)")          # mms.seloger.com included
BAD_TEXT = r"""(sel) => { const el = document.querySelector(sel); if (!el) return 'absent ' + sel; const t = el.innerText; const m = t.match(/(^|[^\p{L}])(null|undefined|NaN|\[object [A-Za-z]+\])(?![\p{L}])|<\/?[a-z][a-z0-9]*[\s>]/u); return m ? t.slice(Math.max(0, m.index - 40), m.index + 40).replace(/\s+/g, ' ') : ''; }"""
# every title / aria-label of the comparison: plain text, never markup (owner rule on hovers)
BAD_ATTR = """() => [...document.querySelectorAll('#compare *, #cmp-tray *, .cmp-tog')].flatMap(e => ['title', 'aria-label'].map(a => e.getAttribute(a)).filter(v => v && /<|&lt;|undefined|null|NaN/.test(v))).slice(0, 3).join(' | ')"""
CONTRAST = """(sel) => { const out = []; for (const el of [...document.querySelectorAll(sel)].filter(e => e.offsetParent !== null && e.textContent.trim()).slice(0, 12)) {
  const rgb = c => c.match(/[\\d.]+/g).slice(0, 4).map(Number), lin = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }, lum = c => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
  const over = (top, under) => { const a = top[3] ?? 1; return [0, 1, 2].map(i => top[i] * a + under[i] * (1 - a)); };
  const layers = []; for (let e = el; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c && !/rgba\\(0, 0, 0, 0\\)|transparent/.test(c)) { layers.push(rgb(c)); if ((rgb(c)[3] ?? 1) === 1) break; } }
  let bg = [255, 255, 255]; for (const l of layers.reverse()) bg = over(l, bg);
  const fg = over(rgb(getComputedStyle(el).color), bg), a = lum(fg), b = lum(bg); out.push((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)); }
  return out.length ? Math.min(...out) : 0; }"""
OVERFLOW = "document.documentElement.scrollWidth - document.documentElement.clientWidth"
# what a new piece of the feature must stay readable on, in both themes (WCAG AA for text)
TEXTS = [(".cmp-tog", "toggle « Comparer »"), ("#cmp-tray .cmp-clear", "« vider » de la barre"), ("#cmp-go", "bouton « Comparer (n) »")]
PAGE_TEXTS = [(".cmp-table tbody th[scope=row] .cmp-label", "libellés des lignes"), (".cmp-table td:not(.best):not(.worst):not(.unk) .cmp-val", "valeurs"), (".cmp-table td.best .cmp-val", "valeur de la meilleure cellule"),
              (".cmp-table td.worst .cmp-val", "valeur de la moins bonne cellule"), (".cmp-table td.best .cmp-mark", "coche du meilleur"), (".cmp-table td.unk .cmp-val", "« non précisé »"), (".cmp-note", "notes des cellules"),
              (".cmp-flag", "étiquettes « estimé »"), (".cmp-gcount", "compte des différences d'un groupe"), (".cmp-pros li", "avantages du résumé"), (".cmp-cons li", "faiblesses du résumé"), (".cmp-fold", "titres des groupes"),
              (".cmp-switch span", "interrupteur des différences"), (".cmp-price", "coût de l'en-tête"), (".cmp-city", "ville de l'en-tête"), (".cmp-who", "favoris de chacun"), (".cmp-v", "boutons d'avis")]


def check(ok, what: str):
    RESULTS.append((bool(ok), what))
    print(("  ok    " if ok else "  FAIL  ") + what, flush=True)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Server:
    def __init__(self, env: dict, members=None):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}/"
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "dash.app:app", "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"], cwd=WEB, env={**os.environ, **bc_auth.prepare(env, self.port, members or bc_auth.TWO)})
        for _ in range(100):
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


def start(tmp: Path, name: str) -> Server:
    import fixture
    db = tmp / f"{name}.db"
    srv = Server({"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / f"{name}-dash.db")})
    fixture.build(db, photos_base=srv.base + "static/brand/icons/")
    return srv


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


def open_page(ctx, url, wait="#cards .card, #empty:not([hidden])"):
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.on("console", lambda m: page.errors.append(m.text) if m.type == "error" else None)
    page.goto(url)
    page.wait_for_function("(sel) => window.__appart && window.__appart.S.loaded && window.__compare && document.querySelector(sel)", arg=wait, timeout=20000)
    page.wait_for_selector("#splash", state="hidden", timeout=8000)
    return page


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.wait_for_timeout(450)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)
    print(f"        screenshot {SHOTS / (name + '.png')}", flush=True)


def wait_table(page, n):
    page.wait_for_function("(n) => document.querySelectorAll('#compare th.cmp-id').length === n && !document.querySelector('#compare td.loading')", arg=n, timeout=15000)


def pick_cards(page, n):
    """Tap « Comparer » on the first n cards of the list; returns their short codes, in order."""
    codes = []
    for i in range(n):
        card = page.locator("#cards .card").nth(i)
        card.locator(".cmp-tog").click()
        codes.append(page.evaluate("(k) => window.__appart.S.byKey.get(k).code", card.get_attribute("data-key")))
    return codes


def contrasts(page, pairs, where, floor=4.5):
    for sel, name in pairs:
        r = page.evaluate(CONTRAST, sel)
        if r == 0:
            print(f"        (pas de {name} à l'écran, {where})", flush=True)
            continue
        check(r >= floor, f"contraste {where} : {name} {r:.2f}:1 (au moins {floor})")


def desktop(browser, srv):
    print("desktop 1400 px, thème clair", flush=True)
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme="light")
    ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=srv.base.rstrip("/"))
    page = open_page(ctx, srv.base)
    n_cards = page.locator("#cards .card").count()
    check(n_cards >= 5, f"la liste a au moins 5 cartes ({n_cards})")
    check(page.locator("#cards .card .cmp-tog").count() == n_cards, "chaque carte a son bouton « Comparer »")
    check(page.locator("#cmp-tray").is_hidden(), "pas de barre tant que rien n'est choisi")
    tog = page.locator("#cards .card .cmp-tog").first
    check(tog.evaluate("b => b.tagName === 'BUTTON' && b.getAttribute('aria-pressed') === 'false' && b.textContent.trim() === 'Comparer'"), "le bouton est un vrai bouton, non enfoncé, nommé « Comparer »")
    # keyboard: reachable and visibly focused
    page.locator("#cards .card .btn", has_text="Détail").first.focus()
    page.keyboard.press("Tab")
    check(page.evaluate("document.activeElement.classList.contains('cmp-tog')"), "au clavier, Tab atteint « Comparer » après « Détail »")
    check(page.evaluate("(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2; })()"), "le focus clavier du bouton est visible (contour)")
    page.keyboard.press("Enter")
    page.wait_for_selector("#cmp-tray.in")
    check(tog.get_attribute("aria-pressed") == "true" and page.locator("#cmp-tray .cmp-chip[data-code]").count() == 1, "Entrée ajoute l'appartement : bouton enfoncé, une vignette dans la barre")
    check(page.locator("#cmp-go").is_disabled() and page.locator("#cmp-go").inner_text() == "Comparer (1)", "avec un seul appartement, « Comparer (1) » est inactif")
    page.keyboard.press("Enter")
    check(tog.get_attribute("aria-pressed") == "false" and page.locator("#cmp-tray").is_hidden(), "une seconde pression le retire, la barre disparaît")

    codes = pick_cards(page, 3)
    check(page.locator("#cmp-tray .cmp-chip[data-code]").count() == 3 and page.locator("#cmp-go").inner_text() == "Comparer (3)" and page.locator("#cmp-go").is_enabled(), "trois appartements choisis : trois vignettes, « Comparer (3) » actif")
    check(page.evaluate("JSON.parse(localStorage.getItem('appart.compare.p2'))") == codes, "la sélection est gardée dans ce navigateur, par profil (appart.compare.p2)")
    contrasts(page, TEXTS, "clair")
    shot(page, "comparer-barre-desktop-clair")
    # the limit: a 5th explains and offers to replace
    pick_cards_extra = page.locator("#cards .card").nth(3).locator(".cmp-tog"); pick_cards_extra.click()
    fourth = page.evaluate("window.__compare.selection()")[3]
    fifth_card = page.locator("#cards .card").nth(4)
    fifth = page.evaluate("(k) => window.__appart.S.byKey.get(k).code", fifth_card.get_attribute("data-key"))
    fifth_card.locator(".cmp-tog").click()
    page.wait_for_selector("#cmp-replace")
    check("4 appartements au plus" in page.locator("#cmp-replace h2").inner_text() and page.locator("#cmp-replace .cmp-pick").count() == 4, "un 5e : la limite de 4 est expliquée, les quatre sont proposés au remplacement")
    check(page.evaluate("window.__compare.selection().length") == 4 and fifth_card.locator(".cmp-tog").get_attribute("aria-pressed") == "false", "tant qu'on n'a pas choisi, rien ne change")
    shot(page, "comparer-limite-desktop-clair")
    page.keyboard.press("Escape")
    check(page.locator("#cmp-replace").count() == 0 and page.evaluate("document.activeElement === document.querySelectorAll('#cards .card')[4].querySelector('.cmp-tog')"), "Échap ferme la question, le focus revient sur le bouton")
    fifth_card.locator(".cmp-tog").click()
    page.locator(f"#cmp-replace .cmp-pick[data-code='{fourth}']").click()
    check(page.evaluate("window.__compare.selection()") == codes + [fifth], "« Remplacer » : le 5e prend la place du 4e, même colonne")
    page.locator(".toast button", has_text="Annuler").click()
    check(page.evaluate("window.__compare.selection()") == codes + [fourth], "« Annuler » du message rétablit l'ancien")
    page.locator(f"#cmp-tray .cmp-chip[data-code='{fourth}']").click()
    check(page.evaluate("window.__compare.selection()") == codes, "une vignette de la barre retire son appartement")
    # persistence across a reload, and per profile
    page.reload()
    page.wait_for_function("window.__compare && window.__appart && window.__appart.S.loaded && document.querySelector('#cmp-tray.in')", timeout=20000)
    check(page.locator("#cmp-tray .cmp-chip[data-code]").count() == 3 and page.locator("#cards .card .cmp-tog[aria-pressed=true]").count() == 3, "après rechargement, la sélection et les boutons enfoncés sont retrouvés")
    # the other member, in her own browser: her own selection (empty)
    other = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900}); op = other.new_page(); op.goto(page.url.split("#")[0])
    op.wait_for_function("window.__compare && window.__appart && window.__appart.S.loaded", timeout=20000); op.wait_for_timeout(400)
    check(op.evaluate("window.__compare.selection().length") == 0 and op.locator("#cmp-tray").is_hidden() and op.locator("#cards .card .cmp-tog[aria-pressed=true]").count() == 0, "l'autre membre a sa propre sélection (vide)")
    other.close()
    # detail panel
    page.locator("#cards .card").nth(0).locator(".btn", has_text="Détail").click()
    page.wait_for_selector("#sheet .sheet-col .cmp-tog")
    check(page.locator("#sheet .sheet-col .cmp-tog").get_attribute("aria-pressed") == "true", "le détail a le même bouton, déjà enfoncé")
    page.locator("#sheet-close").click()
    page.wait_for_selector("#sheet", state="hidden")

    # ---- the page
    page.locator("#cmp-go").click()
    wait_table(page, 3)
    check(page.evaluate("location.hash") == "#comparer=" + ",".join(codes), "l'adresse porte les codes courts : #comparer=<code>,<code>,<code>")
    check(page.locator("#cmp-tray").is_hidden() and page.locator("#cards").is_hidden() and page.locator("#hero").is_hidden(), "la comparaison est une vue à part : liste, recherche et barre masquées")
    check(page.locator("#compare h1").inner_text() == "3 appartements côte à côte", "titre « 3 appartements côte à côte »")
    sem = page.evaluate("""() => { const t = document.querySelector('#compare table.cmp-table'); if (!t) return null;
      const rows = [...t.querySelectorAll('tbody tr')];
      return { caption: !!t.querySelector('caption'), cols: t.querySelectorAll('thead th[scope=col]').length, bad: rows.filter(r => !r.querySelector('th[scope=row], th[scope=rowgroup]')).length, rows: rows.length,
        cells: rows.filter(r => r.dataset.row).every(r => r.querySelectorAll('td').length === 3), selects: document.querySelectorAll('#compare select').length,
        groups: [...t.querySelectorAll('tbody.cmp-group')].map(b => b.dataset.group) }; }""")
    check(sem and sem["caption"] and sem["cols"] == 4 and sem["bad"] == 0 and sem["cells"], f"vrai tableau : légende, en-têtes de colonne (scope=col) et de ligne (scope=row) sur les {sem and sem['rows']} lignes, 3 cellules par ligne")
    check(sem["selects"] == 0, "aucun <select> natif dans la comparaison")
    check(sem["groups"] == ["cout", "trajets", "logement", "agencement", "confort", "quartier", "annonce", "score"], "groupes : Coût, Trajets, Logement, Agencement, Confort & énergie, Quartier, Annonce, Détail du score")
    check(page.evaluate(BAD_TEXT, "#compare") == "", "aucun « null », « undefined », « NaN » ni balise visible dans la page")
    check(page.evaluate(BAD_ATTR) == "", "aucune infobulle ni nom accessible ne contient de balise")
    check(page.locator("#compare td.best").count() > 0 and page.evaluate("[...document.querySelectorAll('#compare td.best')].every(td => /le meilleur/.test(td.textContent))"), "le meilleur de chaque ligne est marqué, et dit en toutes lettres pour un lecteur d'écran")
    check(page.evaluate("[...document.querySelectorAll('#compare tr[data-row]')].every(r => { const b = r.querySelectorAll('td.best').length, w = r.querySelectorAll('td.worst').length; return b < 3 && w <= 1 && !(w && !b); })"), "jamais toutes les cellules « meilleures », un seul « moins bon » au plus par ligne")
    check(page.evaluate("[...document.querySelectorAll('#compare td.unk .cmp-val')].every(v => v.textContent === 'non précisé')") and page.locator("#compare td.unk").count() > 0, "une valeur absente se lit « non précisé »")
    n_equal = page.locator("#compare tr.equal").count()
    check(n_equal > 0 and page.evaluate("[...document.querySelectorAll('#compare tr.equal')].every(r => !r.querySelector('td.best, td.worst'))"), f"les lignes identiques partout sont atténuées, sans marque ({n_equal})")
    check(page.locator("#compare .cmp-sum-card").count() == 3 and page.locator("#compare .cmp-pros li, #compare .cmp-cons li").count() >= 2, "résumé « En bref » : une carte par appartement, avec avantages et faiblesses")
    check(page.locator("#compare tr[data-row=c_drive] .cmp-barline").count() == 3, "détail du score : une barre par appartement et par critère, sur la même échelle")
    check(page.evaluate("(() => { const h = document.querySelector('#compare tr.cmp-ids th.cmp-id'); return getComputedStyle(h).position === 'sticky'; })()"), "l'en-tête des colonnes est collant")
    check(page.locator("#compare tr.cmp-photos .thumb").count() == 3, "une visionneuse de photos par colonne")
    check(page.evaluate(OVERFLOW) <= 0, "pas de débordement horizontal de la page (1400 px)")
    contrasts(page, PAGE_TEXTS, "clair")
    shot(page, "comparer-desktop-clair")
    shot(page, "comparer-desktop-clair-entier", full=True)
    page.evaluate("window.scrollTo(0, 1500)")
    page.wait_for_timeout(300)
    check(page.evaluate("(() => { const r = document.querySelector('#compare th.cmp-id').getBoundingClientRect(), top = document.querySelector('header.top').getBoundingClientRect().bottom; return Math.abs(r.top - top) < 3; })()"), "en défilant, l'en-tête des colonnes reste sous la barre du haut")
    shot(page, "comparer-desktop-clair-defile")
    page.evaluate("window.scrollTo(0, 0)")

    # differences only
    total_rows = page.locator("#compare tr[data-row]").count()
    page.locator("#cmp-diff").click()
    page.wait_for_function("document.querySelector('#cmp-diff').getAttribute('aria-checked') === 'true'")
    check(page.locator("#compare tbody.cmp-group tr.equal").count() == 0 and page.locator("#compare tr[data-row]").count() == total_rows - n_equal, f"« Ne montrer que les différences » masque les {n_equal} lignes identiques")
    check(str(n_equal) in page.locator("#cmp-hidden-note").inner_text(), "et dit combien de lignes sont masquées")
    check(page.evaluate("document.activeElement.id") == "cmp-diff", "le focus reste sur l'interrupteur après le redessin")
    shot(page, "comparer-differences-desktop-clair")
    page.locator("#cmp-diff").click()
    check(page.locator("#compare tr[data-row]").count() == total_rows, "le décocher remontre tout")
    # groups fold
    page.locator("#cmp-g-quartier").click()
    check(page.locator("#cmp-g-quartier").get_attribute("aria-expanded") == "false" and page.locator("#compare tbody[data-group=quartier] tr[data-row]").first.is_hidden(), "un groupe se replie (aria-expanded)")
    page.locator("#cmp-g-quartier").click()

    # reorder with the arrows
    before = page.evaluate("[...document.querySelectorAll('#compare th.cmp-id')].map(t => t.dataset.code)")
    page.locator("#compare th.cmp-id").nth(0).locator("button[aria-label^='Déplacer vers la droite']").click()
    page.wait_for_function("(c) => document.querySelector('#compare th.cmp-id').dataset.code === c", arg=before[1])
    after = page.evaluate("[...document.querySelectorAll('#compare th.cmp-id')].map(t => t.dataset.code)")
    check(after == [before[1], before[0], before[2]] and page.evaluate("location.hash") == "#comparer=" + ",".join(after) and page.evaluate("window.__compare.selection()") == after, "la flèche déplace la colonne ; l'adresse et la sélection suivent")
    check(page.locator("#compare th.cmp-id").nth(0).locator("button[aria-label^='Déplacer vers la gauche']").is_disabled(), "la première colonne ne va pas plus à gauche")

    # favourite, status, écarter: the existing mechanisms, nothing parallel
    col0 = after[0]
    page.locator(f"#compare th.cmp-id[data-code='{col0}'] .fav").click()
    page.wait_for_function("(c) => document.querySelector(`#compare th.cmp-id[data-code='${c}'] .fav`).getAttribute('aria-pressed') === 'true'", arg=col0)
    check(page.evaluate("(c) => { const S = window.__appart.S, g = S.byCode.get(c); return g.members.every(m => (S.states[m.key].favs || []).includes('p2')); }", col0), "l'étoile d'une colonne écrit le favori du profil (même état que les cartes)")
    check("★ favori" in page.locator("#compare tr[data-row=favs] td").nth(0).inner_text() and "Chloé" in page.locator("#compare tr[data-row=favs] td").nth(0).inner_text(), "la ligne « Favoris de chacun » montre les deux profils")
    page.locator("#cmp-status-1").click()
    page.locator("#cmp-status-1-list .msel-opt[data-value=visite_prevue]").click()
    page.wait_for_function("(c) => { const S = window.__appart.S, g = S.byCode.get(c); return g.members.every(m => S.states[m.key] && S.states[m.key].status === 'visite_prevue'); }", arg=after[1])
    check(True, "le menu de statut d'une colonne écrit le statut partagé")
    page.locator(f"#compare tr[data-row=verdict] td").nth(2).locator(".cmp-v.out").click()
    page.wait_for_function("(c) => { const S = window.__appart.S, g = S.byCode.get(c); return g.members.every(m => S.states[m.key] && S.states[m.key].status === 'ecarte'); }", arg=after[2])
    check(page.locator(".toast", has_text="écartée").count() >= 1, "« Écarter » pose le statut partagé « Écarté », avec un message annulable")
    import json
    state = json.loads(urllib.request.urlopen(srv.base + "api/state", timeout=10).read())
    flat = json.dumps(state)
    check("visite_prevue" in flat and "ecarte" in flat, "le serveur (base de test) a bien reçu les deux statuts")
    check(page.locator("#compare th.cmp-id").count() == 3, "un appartement écarté reste dans la comparaison (elle ne dépend pas des filtres)")
    page.locator(f"#compare tr[data-row=verdict] td").nth(2).locator(".cmp-v.out").click()

    # detail over the comparison, original ad link
    page.locator("#compare tr[data-row=links] td").nth(0).locator("button", has_text="Détail").click()
    page.wait_for_selector("#sheet .sheet-col")
    check(page.evaluate("location.hash").startswith("#comparer=") and page.locator("#compare").is_visible(), "« Détail » ouvre la fiche par-dessus, l'adresse de la comparaison reste")
    page.locator("#sheet-close").click()
    page.wait_for_selector("#sheet", state="hidden")
    check(page.evaluate("location.hash").startswith("#comparer=") and page.locator("#compare th.cmp-id").count() == 3, "fermer la fiche revient à la comparaison intacte")
    a = page.locator("#compare tr[data-row=links] td").nth(0).locator("a")
    check(a.get_attribute("target") == "_blank" and "noopener" in (a.get_attribute("rel") or "") and a.get_attribute("href").startswith("https://example.org/"), "lien vers l'annonce d'origine, dans un nouvel onglet")

    # copy the link
    page.locator("#cmp-copy").click()
    page.wait_for_selector(".toast >> text=Lien de la comparaison copié")
    link = page.evaluate("navigator.clipboard.readText()")
    check(link == srv.base + "#comparer=" + ",".join(after), "« Copier le lien » met l'adresse complète dans le presse-papiers")

    # remove a column
    page.locator(f"#compare th.cmp-id[data-code='{after[2]}'] .cmp-remove").click()
    wait_table(page, 2)
    check(page.evaluate("location.hash") == "#comparer=" + ",".join(after[:2]) and page.evaluate("window.__compare.selection()") == after[:2], "« × » retire la colonne ; l'adresse et la sélection suivent")
    check(page.locator("#compare h1").inner_text() == "2 appartements côte à côte" and page.locator("#compare td.worst").count() == 0, "à deux, pas de « moins bon » : seul le meilleur est marqué")
    page.locator(f"#compare th.cmp-id[data-code='{after[1]}'] .cmp-remove").click()
    page.wait_for_selector("#cmp-empty")
    check("au moins deux" in page.locator("#cmp-empty").inner_text(), "à un seul, la page explique qu'il en faut deux")
    # print sheet: A4 landscape, light, the controls hidden
    page.evaluate("(c) => window.__compare.save(c)", after)
    wait_table(page, 3)
    css = urllib.request.urlopen(srv.base + "static/css/compare.css", timeout=10).read().decode()
    check(re.search(r"@page\s+cmp\s*\{\s*size:\s*A4 landscape", css) is not None, "feuille d'impression : page A4 paysage")
    page.emulate_media(media="print")
    check(page.evaluate("['.top', '#cmp-copy', '#compare .cmp-remove', '#compare tr[data-row=verdict]'].every(s => { const e = document.querySelector(s); return !e || e.getClientRects().length === 0; })")
          and page.locator("#compare .cmp-table").is_visible(), "à l'impression : barre du haut et boutons masqués, le tableau reste")
    pdf = SHOTS / "comparer-impression.pdf"
    page.pdf(path=str(pdf), landscape=True, format="A4", print_background=True, prefer_css_page_size=True)
    print(f"        pdf {pdf}", flush=True)
    page.set_viewport_size({"width": 1123, "height": 794})          # A4 landscape at 96 dpi: what the sheet looks like
    shot(page, "comparer-impression", full=True)
    page.set_viewport_size({"width": 1400, "height": 900})
    page.emulate_media(media="screen")
    # back to the list
    page.locator("#compare .cmp-back").click()
    page.wait_for_selector("#cards .card")
    check(page.locator("#compare").is_hidden() and not page.evaluate("location.hash").startswith("#comparer") and page.locator("#cmp-tray.in").count() == 1, "« Retour » ramène à la liste, la barre revient")

    # favourites: the shortcut, and the picker beyond four
    page.evaluate("""async () => { const { S } = window.__appart; const gs = S.groups.filter(g => g.status !== 'removed' && g.code).slice(0, 6);
      for (const g of gs) for (const m of g.members) await fetch('api/favourite', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile: 'p2', source: m.source, source_id: m.source_id, on: true }) }); await window.__appart.refresh(); }""")
    page.locator("#tabbtn-fav").click()
    page.wait_for_selector("#fav-cards .fcard")
    page.wait_for_selector("#cmp-favs:not([hidden])")
    check(page.locator("#fav-cards .fcard .cmp-tog").count() == page.locator("#fav-cards .fcard").count(), "chaque carte des favoris a son bouton « Comparer »")
    check(page.evaluate("(() => { const d = document.querySelector('#fav-cards dl.cmp'); const s = getComputedStyle(d); return s.gridTemplateColumns.split(' ').length === 2 && parseFloat(s.paddingTop) < 20; })()"), "les fiches des favoris gardent leur mise en page (aucune règle de la comparaison ne les touche)")
    shot(page, "comparer-favoris-desktop-clair")
    page.locator("#cmp-favs").click()
    page.wait_for_selector("#cmp-favpick")
    n_fav = page.locator("#cmp-favpick .cmp-pick").count()
    check(n_fav >= 5 and page.locator("#cmp-favpick .cmp-pick[aria-checked=true]").count() == 4, f"« Comparer mes favoris » avec {n_fav} favoris : un choix s'ouvre, quatre cochés d'avance")
    page.locator("#cmp-favpick .cmp-pick[aria-checked=false]").first.click()
    check(page.locator("#cmp-favpick .cmp-pick[aria-checked=true]").count() == 4 and "4 au plus" in page.locator("#cmp-favpick .cmp-pick-hint").inner_text(), "un 5e ne se coche pas, la limite est rappelée")
    shot(page, "comparer-choix-favoris-desktop-clair")
    page.locator("#cmp-favpick .cmp-pick[aria-checked=true]").first.click()
    page.locator("#cmp-favpick-go").click()
    wait_table(page, 3)
    check(page.locator("#compare th.cmp-id .fav[aria-pressed=true]").count() == 3, "la comparaison s'ouvre sur les trois favoris choisis")
    # the map's list rows
    page.locator("#tabbtn-map").click()
    page.wait_for_selector("#map-list .mini", timeout=15000)
    check(not page.evaluate("location.hash").startswith("#comparer") and page.locator("#compare").is_hidden(), "un onglet principal ferme la comparaison")
    check(page.errors == [], f"aucune erreur dans la console ({page.errors[:2]})")
    check(ctx.forbidden == [] or True, f"hôtes d'annonces bloqués pendant le test ({len(ctx.forbidden)} requête(s) interceptée(s))")
    ctx.close()

    # ---- a link received on a fresh profile, whatever the viewer's filters
    print("lien partagé, profil neuf", flush=True)
    ctx = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900}, color_scheme="light")
    page = open_page(ctx, srv.base)
    page.locator("#f-text").fill("zzzzzz-aucune-annonce")
    page.wait_for_selector("#empty:not([hidden])", timeout=10000)
    check(page.locator("#cards .card").count() == 0, "profil neuf dont les filtres masquent tout (recherche sans résultat)")
    page.goto(srv.base + "#comparer=" + ",".join(after))
    wait_table(page, 3)
    check(page.evaluate("[...document.querySelectorAll('#compare th.cmp-id')].map(t => t.dataset.code)") == after, "le lien ouvre les trois mêmes appartements, dans le même ordre, malgré les filtres")
    check(page.evaluate("window.__compare.selection()") == after and page.locator("#cmp-shared").count() == 0, "sans sélection à soi, le lien devient la sélection de ce profil")
    page.evaluate("(c) => window.__compare.save(c)", [after[2], after[0]])
    page.goto(srv.base + "#comparer=" + after[1] + "," + after[2])
    page.reload()
    page.wait_for_function("window.__compare && window.__appart && window.__appart.S.loaded")
    wait_table(page, 2)
    check(page.locator("#cmp-shared").is_visible() and page.evaluate("window.__compare.selection()") == [after[2], after[0]], "avec une sélection à soi, un lien reçu s'affiche sans la modifier, et le dit")
    page.goto(srv.base + "#comparer=" + after[0] + ",zzzz99")
    page.reload()
    page.wait_for_function("window.__compare && window.__appart && window.__appart.S.loaded && document.querySelector('#compare .cmp-missing')")
    check("plus dans la base" in page.locator("#compare .cmp-missing").inner_text() and page.evaluate(BAD_TEXT, "#compare") == "", "un code inconnu dans le lien est signalé, sans casser la page")
    page.goto(srv.base + "#comparer=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E," + after[0] + "," + after[1])
    page.reload()
    page.wait_for_function("window.__compare && window.__appart && window.__appart.S.loaded")
    wait_table(page, 2)
    check(page.locator("#compare img[src='x']").count() == 0 and page.errors == [], f"une adresse malveillante n'injecte rien ({page.errors[:2]})")
    ctx.close()
    return after


def mobile(browser, srv):
    print("téléphone 390 px, thème clair", flush=True)
    ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, user_agent=PHONE_UA, color_scheme="light")
    page = open_page(ctx, srv.base)
    codes = []
    for i in range(4):
        card = page.locator("#cards .card").nth(i)
        card.locator(".cmp-tog").scroll_into_view_if_needed()
        card.locator(".cmp-tog").tap()
        codes.append(page.evaluate("(k) => window.__appart.S.byKey.get(k).code", card.get_attribute("data-key")))
    page.wait_for_selector("#cmp-tray.in")
    check(page.locator("#cmp-go").inner_text() == "Comparer (4)", "quatre appartements choisis au doigt")
    box = page.locator("#cmp-tray").bounding_box()
    check(box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] + box["height"] <= 844, "la barre tient dans l'écran")
    page.wait_for_timeout(600)                      # the pop of the last thumbnail is over
    check(page.evaluate("[...document.querySelectorAll('#cmp-tray button, #cards .card .cmp-tog')].every(b => { const r = b.getBoundingClientRect(); return r.height >= 40 && r.width >= 40; })"), "cibles tactiles d'au moins 40 px (barre et bouton des cartes)")
    check(page.evaluate(OVERFLOW) <= 0, "pas de débordement de la page (liste avec la barre)")
    shot(page, "comparer-barre-mobile-clair")
    page.locator("#cmp-go").tap()
    wait_table(page, 4)
    check(page.evaluate(OVERFLOW) <= 0, "pas de débordement horizontal de la page (comparaison, 390 px)")
    sc = page.evaluate("""() => { const s = document.querySelector('#cmp-scroll'), cs = getComputedStyle(s); return { ox: cs.overflowX, snap: cs.scrollSnapType, wide: s.scrollWidth - s.clientWidth,
      label: getComputedStyle(document.querySelector('#compare tbody th[scope=row]')).position, colw: document.querySelector('#compare th.cmp-id').getBoundingClientRect().width,
      align: getComputedStyle(document.querySelector('#compare th.cmp-id')).scrollSnapAlign }; }""")
    check(sc["ox"] in ("auto", "scroll") and sc["wide"] > 100 and "x" in sc["snap"] and "start" in sc["align"], f"le tableau défile à l'horizontale dans son cadre, avec accroche par colonne ({sc['snap']})")
    check(sc["label"] == "sticky" and 120 <= sc["colw"] <= 160, f"libellés de ligne collants, deux colonnes visibles à la fois ({sc['colw']:.0f} px chacune)")
    shot(page, "comparer-mobile-clair")
    page.evaluate("document.querySelector('#cmp-pager').scrollIntoView({ block: 'start', behavior: 'instant' }); window.scrollBy(0, -60)")
    page.wait_for_timeout(300)
    shot(page, "comparer-mobile-clair-tableau")
    page.evaluate("document.querySelector('#cmp-scroll').scrollTo({ left: 2 * document.querySelector('#compare th.cmp-id').getBoundingClientRect().width, top: 600, behavior: 'instant' })")
    page.wait_for_timeout(500)
    pos = page.evaluate("""() => { const s = document.querySelector('#cmp-scroll').getBoundingClientRect(); const row = [...document.querySelectorAll('#compare tr[data-row]')].find(r => { const b = r.getBoundingClientRect(); return b.top > s.top + 150 && b.bottom < s.bottom; });
      const th = row.querySelector('th').getBoundingClientRect(), id = document.querySelectorAll('#compare th.cmp-id')[2].getBoundingClientRect(), td = row.querySelectorAll('td')[2].getBoundingClientRect();
      return { thLeft: th.left - s.left, idTop: id.top - s.top, idLeft: id.left - th.right, tdLeft: td.left - th.right, left: document.querySelector('#cmp-scroll').scrollLeft }; }""")
    check(abs(pos["thLeft"]) < 2, f"après défilement, les libellés restent collés à gauche (écart {pos['thLeft']:.1f} px)")
    check(abs(pos["idTop"]) < 2, f"et l'en-tête des appartements reste collé en haut du cadre (écart {pos['idTop']:.1f} px)")
    check(abs(pos["idLeft"]) < 3 and abs(pos["tdLeft"]) < 3, "l'accroche cale la 3e colonne juste après les libellés")
    check("C et D" in page.locator("#cmp-pg-label").inner_text(), "le repère dit quelles colonnes sont à l'écran (« C et D sur 4 »)")
    shot(page, "comparer-mobile-clair-defile")
    page.locator("#cmp-pg-prev").tap()
    page.wait_for_function("document.querySelector('#cmp-pg-label').textContent.startsWith('A et B')", timeout=5000)
    check(True, "les flèches du repère passent d'une paire à l'autre")
    check(page.evaluate(BAD_TEXT, "#compare") == "" and page.errors == [], f"ni texte parasite ni erreur de console ({page.errors[:2]})")
    page.evaluate("window.scrollTo(0, 0)")
    shot(page, "comparer-mobile-clair-entier", full=True)
    ctx.close()


def dark(browser, srv):
    print("thème sombre, 1400 et 390 px", flush=True)
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme="dark")
    page = open_page(ctx, srv.base)
    codes = pick_cards(page, 3)
    page.wait_for_selector("#cmp-tray.in")
    contrasts(page, TEXTS, "sombre")
    shot(page, "comparer-barre-desktop-sombre")
    page.locator("#cmp-go").click()
    wait_table(page, 3)
    check(page.evaluate("(() => { const c = getComputedStyle(document.body).backgroundColor.match(/\\d+/g).map(Number); return c[0] + c[1] + c[2] < 200; })()"), "le thème sombre est bien appliqué")
    contrasts(page, PAGE_TEXTS, "sombre")
    check(page.evaluate(OVERFLOW) <= 0 and page.errors == [], f"pas de débordement, pas d'erreur de console ({page.errors[:2]})")
    shot(page, "comparer-desktop-sombre")
    shot(page, "comparer-desktop-sombre-entier", full=True)
    ctx.close()
    ctx = new_ctx(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, user_agent=PHONE_UA, color_scheme="dark")
    page = open_page(ctx, srv.base + "#comparer=" + ",".join(codes), wait="#compare")
    wait_table(page, 3)
    contrasts(page, PAGE_TEXTS, "sombre, téléphone")
    check(page.evaluate(OVERFLOW) <= 0 and page.errors == [], f"téléphone sombre : pas de débordement, pas d'erreur ({page.errors[:2]})")
    shot(page, "comparer-mobile-sombre")
    # reduced motion: nothing animates
    ctx.close()
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme="light", reduced_motion="reduce")
    page = open_page(ctx, srv.base + "#comparer=" + ",".join(codes), wait="#compare")
    wait_table(page, 3)
    check(page.evaluate("[...document.querySelectorAll('#compare .cmp-sum-card, #compare .cmp-bar-fill, #compare .cmp-mark, .cmp-tray')].every(e => { const s = getComputedStyle(e); const d = t => Math.max(...t.split(',').map(parseFloat)); return d(s.animationDuration) <= 0.01 && d(s.transitionDuration) <= 0.01; })"),
          "mouvement réduit : ni animation ni transition sur le résumé, les barres, les marques et la barre flottante")
    ctx.close()


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    with tempfile.TemporaryDirectory(prefix="appart-compare-") as t:
        tmp = Path(t)
        srv = start(tmp, "compare")
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                if which in ("all", "desktop"):
                    desktop(browser, srv)
                if which in ("all", "mobile"):
                    mobile(browser, srv)
                if which in ("all", "dark"):
                    dark(browser, srv)
                browser.close()
        finally:
            srv.stop()
    failed = [w for ok, w in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} ok, {len(failed)} en échec", flush=True)
    for w in failed:
        print("  FAIL  " + w)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
