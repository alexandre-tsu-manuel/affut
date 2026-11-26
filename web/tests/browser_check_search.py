"""Real-browser check of the search box (static/js/search.js): exact rent, references, pasted links, the line that says
how the query was understood and the results the filters hide (Playwright Chromium, headless).
Its own server on a free port, the listings of the suite (the real base read-only, else the fixture) and a dashboard
database of its own in a temporary directory; never the live one. The browser contexts come from the suite's helper
(browser_check.new_ctx): leboncoin / seloger / cloudimg / pap hosts are never requested.

    .venv/bin/python tests/browser_check_search.py
Screenshots go to web/screenshots/search-*.png. Exit code 1 when a check fails.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, wait_cards, watch, no_junk, shot, overflow  # noqa: E402

L = "[recherche]"
# the shown cards and, for each, every stated price of its flat
CARDS = """() => [...document.querySelectorAll('#cards > .card[data-key]')].map(c => { const g = window.__appart.S.byKey.get(c.dataset.key);
  return { key: g.key, members: g.members.map(m => m.key), prices: g.members.flatMap(m => [m.rent, m.rent_cc, m.rent_hc]).filter(v => v != null).map(Math.round) }; })"""
NOTE = "() => { const e = document.getElementById('search-note'); return e && !e.hidden ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; }"
# every title / aria-label of the page: plain text, never markup (owner rule on hovers)
BAD_ATTR = """() => [...document.querySelectorAll('[title], [aria-label]')].flatMap(e => ['title', 'aria-label'].map(a => e.getAttribute(a)).filter(v => v && /<|&lt;/.test(v))).slice(0, 3).join(' | ')"""
# a withdrawn flat with a reference of its own (letters and digits), and its address
GONE = """() => { const g = window.__appart.S.groups.find(g => g.status === 'removed' && g.members.some(m => m.ref && /\\d/.test(m.ref) && /[a-z]/i.test(m.ref) && m.ref.replace(/[^0-9a-z]/gi, '').length >= 6 && m.url));
  if (!g) return null; const m = g.members.find(m => m.ref && m.url); return { key: g.key, ref: m.ref, url: m.url, code: g.code }; }"""


def typed(page, q):
    page.fill("#f-text", q); page.wait_for_timeout(700)


def run(browser, base, scheme):
    ctx = new_ctx(browser, viewport={"width": 1300, "height": 900}, color_scheme=scheme)
    forbidden: list = []
    ctx.on("request", lambda r: forbidden.append(r.url) if bc.BLOCKED.match(r.url) and r.resource_type not in ("image",) else None)
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(500)
    S = f"{L}[{scheme}]"

    typed(page, "1450")
    page.wait_for_function("() => { const h = window.__appart.S.searchHit; return h && h.q === '1450'; }", timeout=5000)
    cards = page.evaluate(CARDS)
    in_text = set(page.evaluate("() => [...(window.__appart.S.searchHit.words.get('1450') || [])]"))
    by_rent = [c for c in cards if 1450 in c["prices"]]
    check(by_rent and all(1450 in c["prices"] or any(k in in_text for k in c["members"]) for c in cards),
          f"{S} « 1450 » : {len(cards)} cartes, {len(by_rent)} à 1 450 €, les autres avec « 1450 » dans leur texte")
    # « dans le texte » only when some listing's text holds the number (the demo's texts hold none: rent only)
    said = "loyer = 1 450 € ou « 1450 » dans le texte" if in_text else "loyer = 1 450 €"
    note = page.evaluate(NOTE).replace("\u202f", " ").replace("\u00a0", " ")
    check(said in note and (bool(in_text) or "dans le texte" not in note), f"{S} la ligne dit « {said} » ({note!r})")
    shot(page, f"search-rent-{scheme}")
    typed(page, "145")
    page.wait_for_function("() => { const h = window.__appart.S.searchHit; return h && h.q === '145'; }", timeout=5000)
    odd = page.evaluate("""() => { const w = window.__appart.S.searchHit.words.get('145') || new Set();
      return [...document.querySelectorAll('#cards > .card[data-key]')].map(c => window.__appart.S.byKey.get(c.dataset.key)).filter(g => !g.members.some(m => w.has(m.key))).map(g => g.key); }""")
    check(not odd, f"{S} « 145 » : seules des annonces où « 145 » est un nombre entier du texte, jamais un loyer de 1 450 € ({odd[:3]})")
    typed(page, "90")
    check("« 90 » dans le texte" in page.evaluate(NOTE) and page.locator("#cards .card").count() > 0, f"{S} « 90 » cherché dans le texte ({page.evaluate(NOTE)!r})")
    typed(page, "deux chambres")                                   # words of the demo's descriptions
    check(page.locator("#cards .card").count() > 0, f"{S} « deux chambres » trouve des annonces")

    typed(page, "chato")
    check("ville : Chatou" in page.evaluate(NOTE), f"{S} « chato » compris comme la ville ({page.evaluate(NOTE)!r})")
    check(page.locator("#cards .card").count() > 0, f"{S} « chato » trouve des annonces")

    gone = page.evaluate(GONE)
    if gone:
        typed(page, gone["ref"])
        note = page.evaluate(NOTE)
        check("masqué" in note and page.locator("#search-show-all").count() == 1, f"{S} référence d'une annonce retirée : « masqué(s) par les filtres » et « les afficher » ({note!r})")
        page.click("#search-show-all"); page.wait_for_timeout(500)
        check(page.locator(f'#cards > .card[data-key="{gone["key"]}"]').count() == 1, f"{S} « les afficher » montre l'annonce retirée")
        check(page.locator("#search-filters-back").count() == 1, f"{S} un lien rétablit les filtres")
        shot(page, f"search-hidden-{scheme}")
        page.click("#search-filters-back"); page.wait_for_timeout(400)
        check(page.locator(f'#cards > .card[data-key="{gone["key"]}"]').count() == 0, f"{S} filtres rétablis : l'annonce retirée est de nouveau masquée")
        page.click("#search-clear"); page.wait_for_timeout(400)
        typed(page, gone["url"])
        check(page.locator(f'#cards > .card[data-key="{gone["key"]}"]').count() == 1, f"{S} le lien collé d'une annonce retirée la montre d'emblée")
        if gone["code"]:
            typed(page, f"#a:{gone['code']}")
            check(page.locator(f'#cards > .card[data-key="{gone["key"]}"]').count() == 1, f"{S} « #a:{gone['code']} » la montre aussi")
    else:
        check(True, f"{S} (aucune annonce retirée avec référence dans ces données : contrôle sauté)")

    page.click("#search-clear"); page.wait_for_timeout(400)
    check(page.input_value("#f-text") == "" and page.locator("#search-note").is_hidden() and page.locator("#cards .card").count() > 0, f"{S} « Effacer » vide le champ, la ligne et rend la liste")
    typed(page, 'x"><b>gras</b> st germain')
    check(page.locator("#search-note b").count() == 0, f"{S} le texte tapé reste du texte (aucune balise créée)")
    check(not page.evaluate(BAD_ATTR), f"{S} aucun title / aria-label avec du balisage")
    no_junk(page, f"{S} recherche")
    page.click("#search-clear"); page.wait_for_timeout(300)

    page.set_viewport_size({"width": 390, "height": 800})
    typed(page, "1 450 € 80 m2")
    check(overflow(page) <= 0, f"{S} mobile : pas de défilement horizontal avec la ligne de recherche")
    shot(page, f"search-mobile-{scheme}")
    check(not forbidden, f"{S} aucune requête vers leboncoin / seloger / pap ({forbidden[:2]})")
    own = [e for e in errors if "127.0.0.1" in e or "pageerror" in e or "console" in e]
    check(not own, f"{S} aucune erreur de la page ({own[:3]})")
    ctx.close()


def main():
    bc.SHOTS.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="appart-search-"))
    n_real = bc.real_count()
    db = bc.REAL_DB if n_real > 0 else tmp / "fixture.db"
    srv = bc.Server("dash.app:app", {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "dashboard.db")})
    base = f"http://127.0.0.1:{srv.port}/"
    try:
        if n_real > 0:
            label = f"base réelle en lecture, {n_real} annonces ; base du tableau de bord temporaire"
        else:
            import fixture
            label = f"jeu d'essai, {fixture.build(db, photos_base=base + 'static/brand/icons/')} annonces"
        print("Données :", label, flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"])
            run(browser, base, "light")
            run(browser, base, "dark")
            browser.close()
    finally:
        srv.stop()
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec. Données : {label}.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
