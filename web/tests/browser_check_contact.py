"""Real-browser check of the contact rating out of 5, common to both profiles (Playwright Chromium, headless).
Its own server on a free port, the listings of the suite (the real base read-only, else the fixture) and a dashboard
database of its own in a temporary directory; never the live one. The browser contexts come from the suite's helper
(browser_check.new_ctx): leboncoin / seloger / cloudimg / pap hosts are never requested.

    .venv/bin/python tests/browser_check_contact.py
Screenshots go to web/screenshots/note-*.png. Exit code 1 when a check fails.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, wait_cards, watch, pick, no_junk, shot, overflow  # noqa: E402

L = "[note]"
RATE = """([key, box]) => { const c = document.querySelector(`${box} > [data-key="${key}"]`), r = c && c.querySelector('.rate'), a = document.activeElement, list = c && c.parentElement;
  return { y: Math.round(scrollY), n: list ? list.children.length : 0, limit: window.__appart.S.limit, top: c ? Math.round(c.getBoundingClientRect().top) : null, index: c ? [...list.children].indexOf(c) : -1,
    h: c ? Math.round(c.getBoundingClientRect().height) : null, rating: r ? r.dataset.rating : null, on: r ? r.querySelectorAll('.rate-b.on').length : -1, hidden: r ? r.hidden : null,
    ini: r && r.querySelector('.rate-ini') ? r.querySelector('.rate-ini').textContent : null, title: r ? r.querySelector('.rate-steps').title : null,
    focus: !a || a === document.body ? '' : (a.closest('[data-key]') ? a.closest('[data-key]').dataset.key + ' ' : '') + (a.className || a.tagName) + (a.dataset.n ? ' ' + a.dataset.n : ''),
    stale: !!c && c.classList.contains('is-stale') }; }"""
# every title / aria-label of a rating control: plain text, never markup (owner rule on hovers)
BAD_ATTR = """() => [...document.querySelectorAll('.rate, .rate *')].flatMap(e => ['title', 'aria-label'].map(a => e.getAttribute(a)).filter(v => v && /<|&lt;|undefined|null|NaN/.test(v))).slice(0, 3).join(' | ')"""


def run(browser, base):
    ctx = new_ctx(browser, viewport={"width": 1400, "height": 900})
    forbidden: list = []
    ctx.on("request", lambda r: forbidden.append(r.url) if bc.BLOCKED.match(r.url) and r.resource_type not in ("image",) else None)
    page = ctx.new_page(); errors: list = []; watch(page, errors)
    page.goto(base); wait_cards(page); page.wait_for_timeout(600)
    st = lambda key, box="#cards": page.evaluate(RATE, [key, box])
    near = lambda a, b, px=3: a is not None and b is not None and abs(a - b) <= px
    same = lambda a, b: near(a["y"], b["y"]) and near(a["top"], b["top"]) and near(a["h"], b["h"], 1) and a["n"] == b["n"] and a["limit"] == b["limit"] and a["index"] == b["index"]
    say = lambda a, b: f"défilement {a['y']} → {b['y']} px, carte à {a['top']} → {b['top']} px, hauteur {a['h']} → {b['h']} px, {a['n']} → {b['n']} cartes, rang {a['index']} → {b['index']}"
    check(page.evaluate("!window.__appart.S.contactOff") and page.locator("#cards .card .rate").count() == page.locator("#cards .card").count(), f"{L} chaque carte de la liste porte la note sur 5")
    quiet = page.evaluate("getComputedStyle(document.querySelector('#cards .card .rate:not(.set) .rate-b')).opacity")
    check(float(quiet) < 0.7, f"{L} sans note, les étoiles restent discrètes (opacité {quiet})")
    for _ in range(2):
        if page.locator("#more-btn").is_visible():
            page.evaluate("document.getElementById('more-btn').scrollIntoView({ block: 'center' })"); page.wait_for_timeout(150)
            page.locator("#more-btn").click(); page.wait_for_timeout(300)
    n = page.locator("#cards .card").count()
    check(n > 80, f"{L} trois lots chargés ({n} cartes)" if n > 80 else f"{L} trois lots chargés : seulement {n} cartes dans cette base, la vérification porte sur une des dernières")
    key = page.evaluate("i => document.querySelectorAll('#cards .card')[i].dataset.key", max(0, n - 25))
    card = page.locator(f'#cards .card[data-key="{key}"]')
    card.locator(".rate").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(400)
    page.evaluate("document.querySelector('#cards .card').__old = true")

    # one click sets, for both; nothing moves
    a = st(key); card.locator(".rate-b[data-n='4']").click(); page.wait_for_timeout(500); b = st(key)
    check(a["y"] > 2000 or n <= 80, f"{L} la carte choisie est loin dans la liste (défilement {a['y']} px, carte {a['index'] + 1} sur {n})")
    check(a["rating"] == "0" and b["rating"] == "4" and b["on"] == 4 and same(a, b) and page.evaluate("document.querySelector('#cards .card').__old === true") and b["focus"].startswith(key),
          f"{L} note 4 posée sur une carte du 3e lot : 4 étoiles allumées, la liste n'est pas reconstruite, rien ne bouge ({say(a, b)}, focus « {b['focus']} »)")
    check(b["ini"] == "B" and "noté 4/5 par Bruno" in b["title"] and "aujourd'hui" in b["title"], f"{L} la carte dit qui a noté, en texte simple : « {b['title']} », initiale « {b['ini']} »")
    check(page.evaluate("fetch('api/state').then(r => r.json()).then(j => Object.values(j.states).every(s => s.status === 'nouveau' && !s.favs.length))"), f"{L} noter ne change ni le statut ni les favoris")
    # keyboard: arrows inside the control, the focus follows, nothing moves
    card.locator(".rate-b[data-n='4']").focus(); page.keyboard.press("ArrowRight"); page.wait_for_timeout(400); c = st(key)
    page.keyboard.press("ArrowLeft"); page.wait_for_timeout(300); page.keyboard.press("ArrowLeft"); page.wait_for_timeout(400); d = st(key)
    check(c["rating"] == "5" and c["focus"].endswith("5") and d["rating"] == "3" and d["focus"].endswith("3") and same(a, d), f"{L} au clavier : flèche droite → 5, deux fois flèche gauche → 3, le focus suit, rien ne bouge ({say(a, d)})")
    check(page.locator(".toast button", has_text="Annuler").count() >= 1, f"{L} changer une note existante propose « Annuler »")
    tab = page.evaluate("k => [...document.querySelectorAll(`#cards .card[data-key=\"${k}\"] .rate-b`)].filter(b => b.tabIndex === 0).length", key)
    check(tab == 1 and card.locator(".rate-steps").get_attribute("role") == "radiogroup" and card.locator(".rate-b[data-n='3']").get_attribute("aria-checked") == "true", f"{L} un seul arrêt de tabulation dans la note (groupe de boutons radio, valeur cochée annoncée)")
    # a click on the current value clears; undo puts it back
    card.locator(".rate-b[data-n='3']").click(); page.wait_for_timeout(500); e = st(key)
    page.locator(".toast button", has_text="Annuler").last.click(); page.wait_for_timeout(500); f = st(key)
    check(e["rating"] == "0" and e["on"] == 0 and same(a, e) and f["rating"] == "3" and same(a, f), f"{L} clic sur la note en cours : effacée ; « Annuler » la remet (3), sans rien déplacer ({say(a, f)})")
    shot(page, "note-carte-bureau", wait=300)
    card.screenshot(path=str(bc.SHOTS / "note-carte-bureau-detail.png"))
    # persists after a reload
    page.reload(); wait_cards(page); page.wait_for_timeout(500)
    r = page.evaluate("k => { const g = window.__appart.S.byKey.get(k); return import('./static/js/store.js').then(m => m.ratingOfGroup(g)); }", key)
    check(r and r["rating"] == 3 and r["profile"] == "p2", f"{L} après rechargement de la page, la note est toujours là (3, posée par Bruno)")

    # the other profile sees it, changes it; the first page picks the change up at its periodic reload, in place
    ctx2 = new_ctx(browser, profile="p1", viewport={"width": 1400, "height": 900})
    p2 = ctx2.new_page(); err2: list = []; watch(p2, err2)
    p2.goto(base); wait_cards(p2); p2.wait_for_timeout(500)
    pick(p2, "#sort-key", "rating"); p2.wait_for_timeout(700)
    first = p2.evaluate("document.querySelector('#cards .card').dataset.key")
    s2 = p2.evaluate(RATE, [key, "#cards"])
    check(first == key and s2["rating"] == "3" and s2["ini"] == "B" and "par Bruno" in s2["title"], f"{L} sous le profil de Chloé : tri par « Note », l'annonce notée vient en tête, 3/5, « {s2['title']} »")
    check("note" in p2.locator("#headline").inner_text().lower() and "Note de contact : 3 sur 5" in p2.locator(f'#cards .card[data-key="{key}"] .sort-note').inner_text(), f"{L} le titre et la carte disent le tri (« {p2.locator('#headline').inner_text()} »)")
    p2.locator(f'#cards .card[data-key="{key}"] .rate-b[data-n="5"]').click(); p2.wait_for_timeout(500)
    toast = p2.locator(".toast").last.inner_text()
    check("Bruno avait mis 3" in toast and "Annuler" in toast, f"{L} Chloé change la note commune : la page le dit et propose d'annuler (« {toast[:70]} »)")
    # second rated flat, lower: the order by rating
    other = p2.evaluate("document.querySelectorAll('#cards .card')[6].dataset.key")
    p2.locator(f'#cards .card[data-key="{other}"] .rate-b[data-n="2"]').click(); p2.wait_for_timeout(400)
    pick(p2, "#sort-key", "score"); p2.wait_for_timeout(300); pick(p2, "#sort-key", "rating"); p2.wait_for_timeout(700)
    top = bc.order(p2, 3)
    check(top[0] == key and top[1] == other, f"{L} tri par « Note » : 5/5 puis 2/5, les annonces sans note ensuite")
    p2.locator("#sort-dir").click(); p2.wait_for_timeout(600); top = bc.order(p2, 3)
    check(top[0] == other and top[1] == key, f"{L} ordre inversé : 2/5 puis 5/5, les annonces sans note toujours en dernier")
    # filter « Note minimale »
    p2.locator("#filters-toggle").click(); p2.wait_for_timeout(400)
    p2.evaluate("document.getElementById('fg-suivi').open = true"); p2.locator("#fc-rating-3").scroll_into_view_if_needed(); p2.locator("#fc-rating-3").click(); p2.wait_for_timeout(600)
    chips = p2.locator("#active-filters .fchip").all_inner_texts()
    shot(p2, "note-filtre-bureau", wait=200)
    p2.locator("#fsheet-close").click(); p2.wait_for_timeout(400)
    check(p2.locator("#cards .card").count() == 1 and bc.order(p2, 1)[0] == key and any("Note 3 sur 5 ou plus" in c for c in chips), f"{L} filtre « Note minimale » à 3 : il reste la seule annonce notée 5 (pastille « {' | '.join(c.strip() for c in chips)[:40]} »)")
    # a rating that no longer passes the filter: the card keeps its place, dimmed
    a2 = p2.evaluate(RATE, [key, "#cards"]); p2.locator(f'#cards .card[data-key="{key}"] .rate-b[data-n="1"]').click(); p2.wait_for_timeout(500); b2 = p2.evaluate(RATE, [key, "#cards"])
    check(b2["rating"] == "1" and b2["stale"] and b2["n"] == 1 and near(a2["top"], b2["top"]), f"{L} note passée sous le filtre : la carte garde sa place, estompée, jusqu'au prochain tri")
    p2.locator(f'#cards .card[data-key="{key}"] .rate-b[data-n="5"]').click(); p2.wait_for_timeout(400)
    p2.locator("#active-filters .fchip").first.click(); p2.wait_for_timeout(500)

    # favourites page: sorted by « Note », the rated ones first; the favourite card carries the control
    keys = p2.evaluate("""ks => import('./static/js/store.js').then(async m => { const out = [...ks]; for (const c of [...document.querySelectorAll('#cards .card')].slice(10, 13)) out.push(c.dataset.key); for (const k of out) await m.setFav(m.S.byKey.get(k), true); return out; })""", [other, key])
    p2.locator("#tabbtn-fav").click(); p2.wait_for_selector("#fav-cards .fcard"); p2.wait_for_timeout(500)
    if val_dir(p2) != "desc":
        p2.locator("#fav-sort-dir").click(); p2.wait_for_timeout(400)
    favs = p2.evaluate("[...document.querySelectorAll('#fav-cards .fcard')].map(c => [c.dataset.key, c.querySelector('.rate').dataset.rating])")
    check(len(favs) == 5 and [f[1] for f in favs] == ["5", "2", "0", "0", "0"] and favs[0][0] == key, f"{L} page Favoris triée par « Note » : les annonces notées d'abord ({', '.join(f[1] for f in favs)})")
    fk = favs[3][0]; fc = p2.locator(f'#fav-cards .fcard[data-key="{fk}"]')
    fc.locator(".rate").evaluate("e => e.scrollIntoView({ block: 'center' })"); p2.wait_for_timeout(300)
    a3 = p2.evaluate(RATE, [fk, "#fav-cards"]); fc.locator(".rate-b[data-n='4']").click(); p2.wait_for_timeout(500); b3 = p2.evaluate(RATE, [fk, "#fav-cards"])
    check(b3["rating"] == "4" and same(a3, b3) and b3["ini"] == "C", f"{L} page Favoris : note posée sur une fiche, elle garde sa place jusqu'au prochain tri ({say(a3, b3)})")
    shot(p2, "note-favoris-bureau", wait=300)
    # detail sheet: the control with the line « noté … par … »
    fc.locator("button", has_text="Détail").click(); p2.wait_for_selector("#sheet .details .rate.full", timeout=15000); p2.wait_for_timeout(600)
    who = p2.locator("#sheet .details .rate.full .rate-who").inner_text()
    p2.locator("#sheet .details .rate.full").scroll_into_view_if_needed(); p2.wait_for_timeout(200)
    p2.locator("#sheet .details .rate.full .rate-b[data-n='2']").click(); p2.wait_for_timeout(500)
    b4 = p2.evaluate(RATE, [fk, "#fav-cards"]); who2 = p2.locator("#sheet .details .rate.full .rate-who").inner_text()
    check(who.startswith("noté 4/5 par Chloé") and who2.startswith("noté 2/5 par Chloé") and b4["rating"] == "2" and p2.locator("#sheet .sheet-head ~ .actions .rate").get_attribute("data-rating") == "2",
          f"{L} fiche détail : « {who} », puis note changée en 2 depuis la fiche, la carte derrière suit")
    shot(p2, "note-detail-bureau", wait=300)
    bad = p2.evaluate(BAD_ATTR)
    check(not bad, f"{L} infobulles et libellés des notes en texte simple, sans balise" + (f" : {bad}" if bad else ""))
    no_junk(p2, "note")
    p2.locator("#sheet-close").click(); p2.wait_for_timeout(400)

    # back on the first page (Bruno): the periodic reload brings Chloé's change, in place
    card = page.locator(f'#cards .card[data-key="{key}"]')
    for _ in range(2):
        if page.locator("#more-btn").is_visible():
            page.evaluate("document.getElementById('more-btn').scrollIntoView({ block: 'center' })"); page.wait_for_timeout(150); page.locator("#more-btn").click(); page.wait_for_timeout(300)
    card.locator(".rate").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(400)
    a = st(key); ok = page.evaluate("window.__appart.refresh().then(r => !r.skipped)"); page.wait_for_timeout(500); b = st(key)
    check(ok and a["rating"] == "3" and b["rating"] == "5" and b["ini"] == "C" and "par Chloé" in b["title"] and near(a["y"], b["y"]) and near(a["top"], b["top"]) and a["n"] == b["n"],
          f"{L} chez Bruno, le rechargement périodique apporte la note changée par Chloé (3 → 5, « {b['title']} ») sans déplacer la page ({say(a, b)})")

    # an older server (no api/contact): the page hides the feature and works as before
    p3 = ctx.new_page(); err3: list = []
    p3.on("pageerror", lambda e: err3.append(str(e)))
    p3.route("**/api/contact", lambda r: r.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}'))
    p3.goto(base); wait_cards(p3); p3.wait_for_timeout(400)
    vis = p3.evaluate("[...document.querySelectorAll('.rate')].filter(e => e.offsetParent !== null).length")
    opt = p3.evaluate("(() => { const o = document.querySelector('#sort-key-list [data-value=\"rating\"]'); return !o || o.hidden; })()")
    p3.locator("#cards .card .fav").first.click(); p3.wait_for_timeout(300)
    check(p3.evaluate("window.__appart.S.contactOff") and vis == 0 and opt and not err3 and p3.locator("#cards .card .fav").first.get_attribute("aria-pressed") == "true",
          f"{L} serveur d'avant (api/contact absent) : aucune note affichée, pas de tri « Note », le reste fonctionne, aucune erreur")
    p3.locator("#cards .card .fav").first.click(); p3.wait_for_timeout(200); p3.close()
    for name, errs in (("Bruno", errors), ("Chloé", err2)):
        own = bc._own(errs)
        check(not own, f"{L} aucune erreur de console ({name})" + (": " + " | ".join(own[:3]) if own else ""))
    ctx2.close(); ctx.close()

    # phone, 390 px, light then dark
    for scheme in ("light", "dark"):
        m = new_ctx(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, user_agent=bc.PHONE_UA, color_scheme=scheme)
        mp = m.new_page(); merr: list = []; watch(mp, merr)
        mp.goto(base); wait_cards(mp); mp.wait_for_timeout(500)
        pick(mp, "#sort-key", "rating"); mp.wait_for_timeout(700)
        k0 = bc.order(mp, 1)[0]
        mc = mp.locator(f'#cards .card[data-key="{k0}"]'); mc.locator(".rate").evaluate("e => e.scrollIntoView({ block: 'center' })"); mp.wait_for_timeout(300)
        sizes = mp.evaluate("k => [...document.querySelectorAll(`#cards .card[data-key=\"${k}\"] .rate-b`)].map(b => { const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })", k0)
        check(k0 == key and all(w >= 44 and h >= 44 for w, h in sizes) and overflow(mp) <= 0, f"{L} mobile 390 px, {scheme} : la note commune est là, cinq cibles de {sizes[0][0]} × {sizes[0][1]} px, pas de débordement horizontal")
        if scheme == "light":
            a = mp.evaluate(RATE, [k0, "#cards"]); mc.locator(".rate-b[data-n='4']").tap(); mp.wait_for_timeout(500); b = mp.evaluate(RATE, [k0, "#cards"])
            check(b["rating"] == "4" and same(a, b), f"{L} mobile : un toucher pose la note (5 → 4), rien ne bouge ({say(a, b)})")
            mc.locator(".rate-b[data-n='5']").tap(); mp.wait_for_timeout(400)
        ratio = mp.evaluate("""k => { const b = document.querySelector(`#cards .card[data-key="${k}"] .rate-b.on`), rgb = c => c.match(/[\\d.]+/g).slice(0, 3).map(Number), lin = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }, lum = c => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
          let bg = null; for (let e = b; e && !bg; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c && !/rgba\\(0, 0, 0, 0\\)|transparent/.test(c)) bg = rgb(c); }
          const x = lum(rgb(getComputedStyle(b).color)), y = lum(bg || [255, 255, 255]); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }""", k0)
        check(ratio >= 3, f"{L} {scheme} : étoiles allumées lisibles sur la carte (contraste {ratio:.1f}, 3 demandé)")
        shot(mp, f"note-carte-mobile{'-sombre' if scheme == 'dark' else ''}", wait=300)
        own = bc._own(merr)
        check(not own, f"{L} mobile {scheme} : aucune erreur de console" + (": " + " | ".join(own[:3]) if own else ""))
        m.close()
    d = new_ctx(browser, viewport={"width": 1400, "height": 900}, color_scheme="dark")
    dp = d.new_page(); dp.goto(base); wait_cards(dp); dp.wait_for_timeout(400); pick(dp, "#sort-key", "rating"); dp.wait_for_timeout(700)
    shot(dp, "note-carte-bureau-sombre", wait=300); d.close()
    check(not forbidden, f"{L} aucune requête vers leboncoin, seloger, cloudimg ou pap" + (f" : {forbidden[:2]}" if forbidden else ""))


def val_dir(page):
    return page.locator("#fav-sort-dir").get_attribute("data-dir")


def main():
    bc.SHOTS.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="appart-note-"))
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
