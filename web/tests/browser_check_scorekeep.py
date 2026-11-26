"""Real-browser check: the score breakdown of a card (the contribution bar, « Composition du score ») stays open through
every redraw nobody asked for: the periodic reload (every 3 min, every card rebuilt: the groups are new objects), the
rest of the listings coming in regrouped, duplicates regrouped, a slider of the formula, another formula (lens or peer); its
figures follow the new score; an explicit sort keeps it open while the card is shown. Same on the favourites page;
the detail sheet (its bar, its folded journeys) is checked too. Playwright Chromium, headless.
Its own server on a free port, the listings of the suite (the real base read-only, else the fixture) and a dashboard
database of its own in a temporary directory; never the live one. The browser contexts come from the suite's helper
(browser_check.new_ctx): leboncoin / seloger / cloudimg / pap hosts are never requested.

    uv run python tests/browser_check_scorekeep.py
Exit code 1 when a check fails.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, wait_cards, watch, no_junk, pick  # noqa: E402

L = "[détail du score]"
# the state of one card's breakdown: open or not, its rows as shown, the rows the score says, its place on screen
LEGEND = """([key, box]) => { const c = document.querySelector(`${box} > [data-key="${key}"]`); if (!c) return null;
  const b = c.querySelector('.contrib'), lg = c.querySelector('.contrib-legend'), g = window.__appart.S.byKey.get(key);
  const fmt = v => (Math.round(v * 10) / 10).toString().replace('.', ',');
  return { open: !!lg && !lg.hidden && b.getAttribute('aria-expanded') === 'true', shown: lg ? [...lg.querySelectorAll('.cl-row')].map(r => r.querySelector('.cl-name').textContent + '=' + r.querySelector('b').textContent) : [],
    want: g.result.lines.map(l => `${l.label}=${fmt(l.contribution)} pt`), top: Math.round(c.getBoundingClientRect().top), y: Math.round(scrollY), old: !!c.__old }; }"""
MARK = "([key, box]) => { const c = document.querySelector(`${box} > [data-key=\"${key}\"]`); if (c) c.__old = true; }"
BAD_ATTR = """() => [...document.querySelectorAll('[title], [aria-label]')].flatMap(e => ['title', 'aria-label'].map(a => e.getAttribute(a)).filter(v => v && /</.test(v))).slice(0, 3).join(' | ')"""
REGROUP = """() => import('./static/js/store.js').then(m => { const S = m.S; S.groups = m.buildGroups(S.listings); S.byKey = new Map(S.groups.map(g => [g.key, g])); S.byCode = new Map();
  for (const g of S.groups) for (const x of g.members) { if (x.code) S.byCode.set(x.code, g); S.byKey.set(x.key, S.byKey.get(x.key) || g); } m.rescore(); EMIT; })"""


def run(browser, base):
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    forbidden: list = []
    ctx.on("request", lambda r: forbidden.append(r.url) if bc.BLOCKED.match(r.url) and r.resource_type not in ("image",) else None)
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(600)
    st = lambda key, box="#cards": page.evaluate(LEGEND, [key, box])
    mark = lambda key, box="#cards": page.evaluate(MARK, [key, box])
    near = lambda a, b, px=3: abs(a - b) <= px
    ok_open = lambda s: s and s["open"] and s["shown"] == s["want"] and len(s["shown"]) > 3

    key = page.evaluate("document.querySelectorAll('#cards > .card')[4].dataset.key")
    card = page.locator(f'#cards > .card[data-key="{key}"]')
    card.locator(".contrib").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(200)
    card.locator(".contrib").click(); page.wait_for_timeout(200)
    a = st(key)
    check(ok_open(a) and not page.locator("#sheet.open").count(), f"{L} détail du score ouvert sur la 5e carte ({len(a['shown'])} critères), sans ouvrir la fiche")

    # 1. the periodic reload (autoRefresh, every 3 minutes, and on coming back to the tab): every card is rebuilt
    mark(key); r = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(400); b = st(key)
    check(r and b and not b["old"], f"{L} rechargement périodique : la carte a bien été reconstruite")
    check(ok_open(b) and near(a["top"], b["top"]) and near(a["y"], b["y"]), f"{L} rechargement périodique : le détail reste ouvert, mêmes chiffres, sans saut (carte {a['top']} → {b['top']} px, défilement {a['y']} → {b['y']} px, ouvert : {b['open']})")

    # 2. the rest of the listings came in regrouped (store.js addListings, ev.rebuilt): cards rebuilt
    mark(key); page.evaluate(REGROUP.replace("EMIT", "m.emit('more', { added: 0, rebuilt: true })")); page.wait_for_timeout(400); b = st(key)
    check(b and not b["old"] and ok_open(b) and near(a["top"], b["top"]), f"{L} reste des annonces arrivé, groupes refaits : carte reconstruite, détail toujours ouvert ({b and b['open']})")

    # 3. duplicates regrouped (dupreview.js: emit('state', {key: ''})): cards rebuilt
    mark(key); page.evaluate(REGROUP.replace("EMIT", "m.emit('state', { key: '' })")); page.wait_for_timeout(400); b = st(key)
    check(b and not b["old"] and ok_open(b) and near(a["top"], b["top"]), f"{L} doublons regroupés : carte reconstruite, détail toujours ouvert ({b and b['open']})")

    # 4. a slider of the formula (its strongest criterion weighed more: the card can only go up): the score changes, the
    # breakdown stays open and shows the new figures
    crit = page.evaluate("k => { const g = window.__appart.S.byKey.get(k); return [...g.result.lines].sort((x, y) => y.contribution - x.contribution)[0].key; }", key)
    before = st(key)["shown"]
    page.evaluate("k => { const s = document.getElementById('w-' + k); s.value = s.max; s.dispatchEvent(new Event('input', { bubbles: true })); }", crit)
    page.wait_for_timeout(700)
    b = st(key)
    check(b and ok_open(b) and b["shown"] != before, f"{L} curseur « {crit} » au maximum : le détail reste ouvert et montre les nouveaux points ({b and b['shown'][:2]})")
    page.evaluate("document.getElementById('reset').click()"); page.wait_for_timeout(700)

    # 5. another formula on the page (a viewer's "voir avec la formule de", another member to compare with: store.js
    # setLens / setPeer rescore and emit 'profile'): every card rebuilt and rescored
    mark(key); page.evaluate(REGROUP.replace("EMIT", "m.emit('profile')")); page.wait_for_timeout(600)
    b = st(key)
    check(b is None or (not b["old"] and ok_open(b)), f"{L} autre formule (lentille, membre comparé) : le détail de la carte reste ouvert, aux chiffres de la nouvelle formule ({b and b['open']})")

    # 6. an explicit sort: the card moves, its breakdown stays open while it is shown (a card shown in both orders)
    keys = lambda: page.evaluate("[...document.querySelectorAll('#cards > .card')].map(c => c.dataset.key)")
    by_score, k2, how = keys(), None, None
    for sk in ("scoreOther", "paris", "drive", "cost", "surface", "dpe", "firstSeen"):
        pick(page, "#sort-key", sk); page.wait_for_timeout(500)
        both = [k for k in keys() if k in by_score and k != key]
        pick(page, "#sort-key", "score"); page.wait_for_timeout(500)
        if both:
            k2, how = both[len(both) // 2], sk; break
    if k2:
        page.locator(f'#cards > .card[data-key="{k2}"] .contrib').click(); page.wait_for_timeout(200)
        a = st(k2); mark(k2)
        pick(page, "#sort-key", how); page.wait_for_timeout(700); b = st(k2)
        check(ok_open(a) and b and b["old"] and ok_open(b), f"{L} tri demandé (« {how} ») : la carte change de place ({keys().index(k2) + 1}e) et garde son détail ouvert ({b and b['open']})")
        pick(page, "#sort-key", "score"); page.wait_for_timeout(700); b = st(k2)
        check(ok_open(b), f"{L} retour au tri par score : détail toujours ouvert ({b and b['open']})")
        page.locator(f'#cards > .card[data-key="{k2}"] .contrib').click(); page.wait_for_timeout(200)
    else:
        check(True, f"{L} (aucune carte affichée dans deux ordres de tri : contrôle du tri sauté)")
    b = st(key)
    check(ok_open(b), f"{L} la première carte ouverte l'est toujours après ces tris ({b and b['open']})")

    # 7. closed by the user: it stays closed through a reload
    page.locator(f'#cards > .card[data-key="{key}"] .contrib').click(); page.wait_for_timeout(200)
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(500); b = st(key)
    check(b and not b["open"], f"{L} refermé par l'utilisateur : il reste fermé après un rechargement")

    # 8. favourites page: the same through a reload
    page.locator(f'#cards > .card[data-key="{key}"] .fav').click(); page.wait_for_timeout(400)
    page.locator("#tabbtn-fav").click(); page.wait_for_selector(f'#fav-cards > .fcard[data-key="{key}"]'); page.wait_for_timeout(300)
    page.locator(f'#fav-cards > .fcard[data-key="{key}"] .contrib').click(); page.wait_for_timeout(200)
    a = st(key, "#fav-cards"); mark(key, "#fav-cards")
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(500); b = st(key, "#fav-cards")
    check(ok_open(a) and b and not b["old"] and ok_open(b) and near(a["top"], b["top"]), f"{L} page Favoris : rechargement périodique, fiche reconstruite, détail du score toujours ouvert ({b and b['open']})")
    page.locator(f'#fav-cards > .fcard[data-key="{key}"] .fav').click(); page.wait_for_timeout(300)
    page.locator("#tabbtn-list").click(); page.wait_for_timeout(500)

    # 9. the detail sheet: its bar and its folded journeys stay as the user left them through a reload
    page.locator(f'#cards > .card[data-key="{key}"] .price').click()
    page.wait_for_selector("#sheet.open .sheet-col", timeout=10000); page.wait_for_timeout(400)
    page.locator("#sheet .sheet-col > .contrib").click(); page.wait_for_timeout(200)
    page.evaluate("() => { for (const d of document.querySelectorAll('#sheet details')) d.open = !d.open; }")
    sheet = "() => ({ open: !document.querySelector('#sheet .sheet-col > .contrib-legend').hidden, folds: [...document.querySelectorAll('#sheet details')].map(d => d.open), col: document.querySelector('#sheet .sheet-col') })"
    a = page.evaluate(f"() => {{ const s = ({sheet})(); window.__col = s.col; return {{ open: s.open, folds: s.folds }}; }}")
    page.evaluate("window.__appart.refresh()"); page.wait_for_timeout(500)
    b = page.evaluate(f"() => {{ const s = ({sheet})(); return {{ open: s.open, folds: s.folds, same: s.col === window.__col, sheet: document.getElementById('sheet').classList.contains('open') }}; }}")
    check(a["open"] and b["sheet"] and b["same"] and b["open"] and b["folds"] == a["folds"], f"{L} fiche ouverte : après un rechargement, elle reste ouverte, sa barre de score et ses {len(a['folds'])} volets repliables tels que laissés")
    page.locator("#sheet-close").click(); page.wait_for_timeout(300)

    check(not page.evaluate(BAD_ATTR), f"{L} aucun title / aria-label avec du balisage")
    no_junk(page, "détail du score")
    check(not forbidden, f"{L} aucune requête vers leboncoin / seloger / pap ({forbidden[:2]})")
    own = [e for e in errors if "127.0.0.1" in e or "pageerror" in e or "console" in e]
    check(not own, f"{L} aucune erreur de la page ({own[:3]})")
    ctx.close()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="appart-scorekeep-"))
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
            run(browser, base)
            browser.close()
    finally:
        srv.stop()
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec. Données : {label}.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
