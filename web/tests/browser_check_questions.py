"""Real-browser check of the Questions page (Playwright Chromium, headless). Starts its own server and stops it.

    uv run python tests/browser_check_questions.py
Uses the real listings database read-only when it has listings, otherwise the fixture; the answers and the formula go
to a temporary dashboard database, never to the live one. Screenshots go to web/screenshots/. Exit code 1 on a failure.
browser_check.py calls run() for its `questions` section.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

# every card of the list: its flat's dislikes in force (labels), its badges, and whether its 4 badges are all warnings or
# exclusions (the only case where a dislike may be missing: cards.js keeps 4 badges, exclusions and warnings first)
LIKE_CARDS = """() => { const S = window.__appart.S; return [...document.querySelectorAll('#cards .card')].map(c => { const g = S.byKey.get(c.dataset.key), bs = [...c.querySelectorAll('.badge')];
  return { key: g.key, neg: (g.result.likes || []).filter(x => x.points < 0).map(x => x.label), tags: bs.map(b => b.textContent), full: bs.length >= 4 && bs.every(b => b.classList.contains('warn') || b.textContent.startsWith('exclue')) }; }); }"""
ANSWERS = "fetch('api/answers').then(r => r.json()).then(j => j.answers)"
# the formula of the ACTIVE profile, as stored (each profile has its own; api/settings is the former shared one)
SETTINGS = "fetch('api/formula?profile=' + window.__appart.S.profile).then(r => r.json()).then(j => j.settings)"
OTHER_SETTINGS = "fetch('api/formula?profile=' + (window.__appart.S.profile === 'p1' ? 'p2' : 'p1')).then(r => r.json()).then(j => j.settings)"
PUT = """([profile, question, value]) => fetch('api/answers', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile, question, value }) }).then(r => r.text().then(() => r.status))"""
CONTRAST = """sel => { const lum = c => { const v = c.match(/[0-9.]+/g).slice(0, 3).map(x => x / 255).map(x => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const bg = e => { for (; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (!/rgba\\(.*, 0\\)|transparent/.test(c)) return c; } return 'rgb(255,255,255)'; };
  return [...document.querySelectorAll(sel)].map(b => { const a = lum(getComputedStyle(b).color), c = lum(bg(b)); return (Math.max(a, c) + 0.05) / (Math.min(a, c) + 0.05); }); }"""
OVERLAP = """id => { const cs = [...document.querySelectorAll(`#q-axis-${id} .qs-axis-area .qs-chip`)].map(c => c.getBoundingClientRect()), area = document.querySelector(`#q-axis-${id}`).getBoundingClientRect(); let n = 0;
  for (let i = 0; i < cs.length; i++) { if (cs[i].left < area.left - 1 || cs[i].right > area.right + 1) n++; for (let j = i + 1; j < cs.length; j++) if (cs[i].left < cs[j].right && cs[j].left < cs[i].right && cs[i].top < cs[j].bottom && cs[j].top < cs[i].bottom) n++; } return n; }"""
# rows rated at the first pass (two are left out on purpose), per profile
RATES = {"p2": {"c_drive": 6, "p_paris": 4, "c_surface": 4, "p_parking": 3, "p_outdoor": 3, "p_supermarket": 3, "c_pharmacy": 1},
         "p1": {"c_drive": 6, "p_paris": 2, "c_surface": 5, "p_parking": 5, "p_outdoor": 3, "p_supermarket": 4, "c_pharmacy": 2}}
LEFT = {"p2": ["capped", "p_safety"], "p1": ["p_safety"]}        # p1 also has "capped" taken over from the former page
N_ROWS = 9              # the rows of the Questions page once lot K removed the first household's tastes
# the row whose "Indispensable" proposes a filter, and the cut it switches on
MUST = {"p2": ("c_drive", "drive"), "p1": ("c_drive", "drive")}


def run(browser, base, bc):
    check, shot = bc.check, bc.shot
    for width, name, prof, who in ((1400, "desktop", "p2", "Bruno"), (390, "mobile", "p1", "Chloé")):
        L = f"[questions {width} px, {who}]"
        phone = width < 500
        kw = dict(profile=prof, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        ctx = bc.new_ctx(browser, user_agent=bc.PHONE_UA if phone else None, **kw)
        page = ctx.new_page(); errors: list = []; bc.watch(page, errors)
        hit = lambda sel: (page.locator(sel).first.tap if phone else page.locator(sel).first.click)()
        val = lambda key: (page.evaluate(ANSWERS)[prof].get(key) or {}).get("value")

        def load(sel=".qs-row"):
            page.wait_for_load_state("networkidle"); page.goto("about:blank"); page.goto(base + "#questions")       # a real reload, whatever the page was
            page.wait_for_selector(sel, timeout=15000); page.wait_for_selector("#splash", state="hidden", timeout=8000); page.wait_for_timeout(200)

        if prof == "p1":        # answers of the former page, in euros: taken over, to confirm; and three comparisons that cannot hold together
            page.goto(base); bc.wait_cards(page)
            codes = [page.evaluate(PUT, [prof, q, v]) for q, v in (("capped", 25), ("supermarket_5_15", 100))]
            check(codes == [200, 200], f"{L} deux anciennes réponses en euros présentes sur le serveur (format d'avant, inchangé)")
            # answers of rows removed by lot K (the first household's tastes): ignored by the page, left on the server
            codes = [page.evaluate(PUT, [prof, q, v]) for q, v in (("iv_layout_office", 500), ("iv_p_summer", 400), ("iv_aes_old", 300))]
            check(codes == [200, 200, 200], f"{L} trois réponses de lignes retirées par le lot K présentes sur le serveur")
        load()
        if prof == "p1":
            qt = page.locator("#questions").inner_text().lower()
            check(page.locator('[data-row="layout_office"], [data-row="p_summer"], [data-row="aes_old"]').count() == 0 and not re.search(r"bureau|confort d'été|chats|apparence", qt),
                  f"{L} les réponses des lignes retirées sont ignorées : ni bureau, ni confort d'été, ni chats dans la page")
        weights0 = page.evaluate("JSON.stringify(window.__appart.S.settings.weights)")
        # ---- 1. the overview
        txt = page.locator("#questions").inner_text()
        check(page.locator("#tabbtn-questions").get_attribute("aria-selected") == "true" and page.locator(".qs-row[data-state]:not(.like)").count() == N_ROWS and page.locator(".qs-row > .qs-scale .qs-lv").count() == N_ROWS * 7
              and page.locator("#q-step-rate").get_attribute("aria-current") == "step", f"{L} la page s'ouvre sur la vue d'ensemble : {N_ROWS} lignes, une échelle à 7 crans chacune, trois écrans toujours accessibles")
        check("€" not in txt and "euros" not in page.locator("#summary").inner_text() and "comparer les critères entre eux" in txt and "Le poids du coût se règle à part" in txt,
              f"{L} aucun montant demandé ; les deux phrases d'explication sont là")
        first = page.locator('[data-row="c_drive"] .qs-label').inner_text()
        check(first == "Ton trajet en voiture vers Travail" and re.search(r"^\d+ min plutôt que \d+, le matin", page.locator('[data-row="c_drive"] .qs-desc').inner_text()),
              f"{L} ligne formulée pour {who} avec deux situations nommées : « {first} », « {page.locator('[data-row=\"c_drive\"] .qs-desc').inner_text()} »")
        small = page.evaluate("[...document.querySelectorAll('.qs-row > .qs-scale .qs-lv')].filter(b => b.getBoundingClientRect().height < 44 || b.getBoundingClientRect().width < 40).length")
        check(small == 0 and bc.overflow(page) <= 0 and page.locator("#questions select").count() == 0, f"{L} crans faciles à toucher (au moins 40 x 44 px), pas de défilement horizontal, aucun <select>")
        bc.no_junk(page, f"questions, vue d'ensemble ({width} px)")
        if prof == "p1":
            st = page.locator('[data-row="capped"]').get_attribute("data-state"), page.locator('[data-row="p_supermarket"]').get_attribute("data-state")
            check(st == ("old", "old") and "Un petit plus" in page.locator('[data-row="capped"] .qs-val').inner_text() and "Important" in page.locator('[data-row="p_supermarket"] .qs-val').inner_text()
                  and "anciennes réponses" in page.locator("#q-old").inner_text(), f"{L} anciennes réponses en euros reprises sur la nouvelle échelle (25 € → un petit plus, 100 € → important), marquées « à confirmer »")
            hit('[data-confirm="capped"]'); page.wait_for_timeout(300)
            check(val("iv_capped") == 200 and page.locator('[data-row="capped"]').get_attribute("data-state") == "done" and val("capped") == 25, f"{L} « confirmer » enregistre la ligne au nouveau format, l'ancienne réponse reste en base")
        # one tap: a single criterion cannot change the ranking, and the page says so
        hit('[data-row="c_drive"] > .qs-scale .qs-lv[data-l="4"]'); page.wait_for_function("document.querySelector('[data-val=\"c_drive\"]').textContent === 'Important'", timeout=5000); page.wait_for_timeout(300)
        check(val("iv_c_drive") == 400 and page.locator('[data-val="c_drive"]').inner_text() == "Important", f"{L} un tap suffit : « Important » enregistré pour {who}")
        if prof == "p2":
            hit("#q-step-summary"); page.wait_for_selector("#q-summary", timeout=5000)
            check(page.locator("#q-single").count() == 1 and "au moins deux critères" in page.locator("#q-single").inner_text() and page.locator("#q-apply").is_disabled(),
                  f"{L} un seul critère noté : la page dit qu'il en faut deux, rien à appliquer")
            hit("#q-step-rate"); page.wait_for_selector(".qs-row", timeout=5000)
        shot(page, f"{name}-light-questions-liste-vide", wait=200)
        for row, l in RATES[prof].items():
            hit(f'[data-row="{row}"] > .qs-scale .qs-lv[data-l="{l}"]'); page.wait_for_timeout(70)
        page.wait_for_timeout(400)
        stored = page.evaluate(ANSWERS)
        want = {f"iv_{r}": l * 100 for r, l in RATES[prof].items()}
        got = {k: v["value"] for k, v in stored[prof].items() if k.startswith("iv_")}
        if prof == "p1":
            check(stored[prof].get("iv_layout_office", {}).get("value") == 500, f"{L} la réponse d'une ligne retirée reste telle quelle sur le serveur (rien n'est réécrit)")
        other = "p1" if prof == "p2" else "p2"
        check(all(got.get(k) == v for k, v in want.items()) and (prof == "p1" or not stored[other]), f"{L} {len(want)} lignes notées en {len(want)} gestes, enregistrées pour {who} seulement")
        # fine adjustment without thinking in numbers
        hit('[data-row="p_parking"] .qs-nudge[data-nudge="+"]'); page.wait_for_timeout(250)
        t1 = page.locator('[data-val="p_parking"]').inner_text()
        hit('[data-row="c_pharmacy"] .qs-nudge[data-nudge="-"]'); page.wait_for_timeout(250)
        check(val("iv_p_parking") == RATES[prof]["p_parking"] * 100 + 25 and "un peu plus" in t1 and val("iv_c_pharmacy") == RATES[prof]["c_pharmacy"] * 100 - 25 and "un peu moins" in page.locator('[data-val="c_pharmacy"]').inner_text(),
              f"{L} « un peu plus » / « un peu moins » : entre deux crans, sans chiffre (« {t1} »)")
        if not phone:
            r0 = RATES[prof]["p_supermarket"]
            page.locator('[data-row="p_supermarket"] > .qs-scale .qs-lv[tabindex="0"]').focus(); page.keyboard.press("ArrowRight"); page.keyboard.press("ArrowRight"); page.keyboard.press("Enter"); page.wait_for_timeout(250)
            check(val("iv_p_supermarket") == (r0 + 2) * 100 and page.evaluate("document.activeElement.dataset.f") == f"lv:p_supermarket:{r0 + 2}", f"{L} au clavier : flèches puis Entrée, le focus reste sur le cran choisi")
            hit(f'[data-row="p_supermarket"] > .qs-scale .qs-lv[data-l="{r0}"]'); page.wait_for_timeout(200)
        # detail of a row: its items follow it until rated alone
        hit('[data-more="p_outdoor"]'); page.wait_for_selector("#q-subs-p_outdoor", timeout=3000)
        subs = page.locator("#q-subs-p_outdoor .qs-sub").count(); inh = page.locator('[data-item="outdoor_balcony"] .qs-val').inner_text()
        hit('[data-item="outdoor_garden"] .qs-lv[data-l="5"]'); page.wait_for_timeout(250)
        check(subs == 3 and "suit la ligne" in inh and val("iv_outdoor_garden") == 500 and page.locator('[data-item="outdoor_garden"] .qs-val').inner_text() == "Très important",
              f"{L} « détailler » : balcon, terrasse, jardin ; chacun suit la ligne ({inh}) jusqu'à être noté à part")
        # what was left out is listed first and stays reachable
        todo = page.locator("#q-todo").inner_text(); n_left = len(LEFT[prof])
        check(page.locator("#q-count").inner_text() == f"{N_ROWS - n_left} sur {N_ROWS}" and all(page.locator(f'[data-row="{r}"]').get_attribute("data-state") == "none" for r in LEFT[prof])
              and (f"Reprendre les {n_left} questions" in todo or "Reprendre la question" in todo), f"{L} lignes laissées de côté : marquées « sans réponse » et listées en tête ({todo.splitlines()[0][:70]}…)")
        bc.no_junk(page, f"questions, lignes notées ({width} px)")
        page.evaluate("window.scrollTo(0, 0)"); shot(page, f"{name}-light-questions-liste", wait=300)
        page.screenshot(path=str(bc.SHOTS / f"{name}-light-questions-liste-entier.png"), full_page=True)
        # resume after a reload
        load()
        check(page.locator("#q-count").inner_text() == f"{N_ROWS - n_left} sur {N_ROWS}" and page.locator('[data-val="c_drive"]').inner_text() == LEVELS[RATES[prof]["c_drive"]] and page.locator("#q-step-rate").get_attribute("aria-current") == "step",
              f"{L} après rechargement : on retrouve la vue d'ensemble avec tout ce qui est noté")

        # ---- 1 bis. the frieze: the same values, dragged along an axis
        hit("#q-mode-axis"); page.wait_for_selector("#q-axis-trajets", timeout=3000); page.wait_for_timeout(250)
        placed = page.locator("#q-axis-trajets .qs-axis-area .qs-chip, #q-axis-logement .qs-axis-area .qs-chip, #q-axis-quartier .qs-axis-area .qs-chip").count(); tray = page.locator(".qs-tray .qs-chip").count()
        lap = sum(page.evaluate(OVERLAP, a) for a in ("trajets", "logement", "quartier", "top"))
        check(placed == N_ROWS - n_left and tray == n_left and page.locator("#q-axis-top .qs-axis-area .qs-chip").count() == min(8, placed) and lap == 0 and bc.overflow(page) <= 0,
              f"{L} frise : {placed} étiquettes placées sur trois axes, {tray} en attente, un axe « tout ensemble » de {min(8, placed)} ; aucune ne se chevauche ni ne sort de l'axe")
        chip = page.locator('#q-axis-trajets [data-chip="p_paris"]'); chip.evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(200)
        box = chip.bounding_box(); axis_w = page.locator("#q-axis-trajets .qs-axis-area").bounding_box()["width"]; y0 = page.evaluate("window.scrollY")
        cx, cy, dx = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, axis_w / 6
        if phone:
            bc.touch_drag(page, cx, cy, cx + dx, cy + 60)
        else:
            page.mouse.move(cx, cy); page.mouse.down(); page.mouse.move(cx + dx / 2, cy + 5, steps=4); page.mouse.move(cx + dx, cy, steps=4); page.mouse.up()
        page.wait_for_timeout(450)
        moved = val("iv_p_paris"); base_pos = RATES[prof]["p_paris"] * 100
        check(moved is not None and abs(moved - (base_pos + 100)) <= 15 and page.evaluate("window.scrollY") == y0 and page.locator("#q-axis-trajets .qs-axis-cur").count() == 1,
              f"{L} glisser « Châtelet en transports » d'un cran vers la droite : {base_pos} → {moved}, sans faire défiler la page")
        hit('#q-axis-trajets [data-axis-step="-"]'); page.wait_for_timeout(300)
        check(val("iv_p_paris") == moved - 25, f"{L} boutons − et + sous l'axe pour l'étiquette active : {moved} → {val('iv_p_paris')}")
        if not phone:
            page.locator('#q-axis-trajets [data-chip="p_paris"]').focus(); page.keyboard.press("ArrowRight"); page.wait_for_timeout(250); a1 = val("iv_p_paris")
            page.keyboard.press("Shift+ArrowLeft"); page.wait_for_timeout(250); a2 = val("iv_p_paris")
            check(a1 == moved - 15 and a2 == moved - 65 and page.evaluate("document.activeElement.dataset.chip") == "p_paris", f"{L} au clavier sur la frise : → +10, Maj+← −50 ({a1}, {a2}), le focus reste sur l'étiquette")
        hit(f'.qs-tray [data-tray="{LEFT[prof][-1]}"]'); page.wait_for_timeout(300)
        placed_row = LEFT[prof][-1]
        check(val(f"iv_{placed_row}") == 300 and page.locator(".qs-tray .qs-chip").count() == n_left - 1, f"{L} une étiquette en attente se place d'un tap (au milieu), puis se glisse")
        page.evaluate("window.scrollTo(0, 0)"); shot(page, f"{name}-light-questions-frise", wait=300)
        page.screenshot(path=str(bc.SHOTS / f"{name}-light-questions-frise-entier.png"), full_page=True)
        final = val("iv_p_paris")
        load(); list_txt = page.locator('[data-val="p_paris"]').inner_text()
        hit("#q-mode-axis"); page.wait_for_selector("#q-axis-trajets", timeout=3000)
        check(int(page.locator('#q-axis-trajets [data-chip="p_paris"]').get_attribute("data-pos")) == final and list_txt.startswith(LEVELS[round(final / 100)]),
              f"{L} liste et frise sont deux vues du même nombre, gardé après rechargement (« {list_txt} », position {final})")
        hit("#q-mode-list"); page.wait_for_selector(".qs-row", timeout=3000)
        if prof == "p2":        # take the placed row out again: it is the second "left out" row of this profile
            page.evaluate(PUT, [prof, f"iv_{placed_row}", None]); load()

        # ---- 2. a short batch of varied questions
        hit("#q-to-refine"); page.wait_for_selector("#q-card", timeout=5000)
        check(page.locator("#q-step").inner_text() == "Question 1 sur 8" and page.locator('#q-card[data-q="curve"][data-crit="drive"]').count() == 1 and "€" not in page.locator("#q-card").inner_text(),
              f"{L} « Préciser » : série de 8, la plus utile d'abord (la courbe du trajet en voiture) — vu : « {page.locator('#q-step').inner_text()} », {page.locator('#q-card').get_attribute('data-q')} {page.locator('#q-card').get_attribute('data-crit') or page.locator('#q-card').get_attribute('data-pair')}")
        cap0 = page.locator("#q-curve-cap").inner_text()
        # each tap is followed until its answer is stored and the card redrawn, then the next one is sent: on a busy
        # machine a tap sent while the card is still being redrawn after the previous one is lost (a fixed pause is not enough)
        for kind, v, key in (("comfort", 15, "tc_drive"), ("bother", 35, "tg_drive")):
            hit(f'.qs-opt[data-{kind}="{v}"]')
            for _ in range(30):
                page.wait_for_timeout(150)
                if val(key) == v and page.locator(f'.qs-opt[data-{kind}="{v}"]').first.get_attribute("aria-checked") == "true":
                    break
        page.wait_for_timeout(300)
        aria = page.locator(".qs-curve").get_attribute("aria-label")
        check("rien ne change" in cap0 and val("tc_drive") == 15 and val("tg_drive") == 35 and "100 % à 15 min" in aria and "75 % à 25 min" in aria and "0 % à 35 min" in aria
              and page.locator('.qs-opt[data-bother="35"]').get_attribute("aria-checked") == "true", f"{L} deux seuils choisis dans une courte liste ; le croquis suit : {aria}")
        hit("#q-curve-detail"); page.wait_for_selector(".qs-curve .pt", timeout=3000)
        if phone:
            page.locator(".qs-curve").evaluate("e => e.scrollIntoView({ block: 'center' })"); page.wait_for_timeout(200); b2 = page.locator('.qs-curve .pt[data-pt="1"]').bounding_box(); y0 = page.evaluate("window.scrollY")
            bc.touch_drag(page, b2["x"] + b2["width"] / 2, b2["y"] + b2["height"] / 2, b2["x"] + b2["width"] / 2, b2["y"] + b2["height"] / 2 + 22); page.wait_for_timeout(450)
            check(val("cp_drive_2") is not None and val("cp_drive_2") < 75 and page.evaluate("window.scrollY") == y0, f"{L} point du milieu glissé vers le bas au doigt : 75 % → {val('cp_drive_2')} %, sans faire défiler la page")
        else:
            page.locator('.qs-curve .pt[data-pt="1"]').focus(); page.keyboard.press("ArrowDown"); page.wait_for_timeout(300); page.keyboard.press("ArrowDown"); page.wait_for_timeout(300)
            check(val("cp_drive_2") == 65 and val("cp_drive_1") == 44 and val("cp_drive_3") == 94 and page.evaluate("document.activeElement.dataset.pt") == "1", f"{L} forme de la courbe au clavier : point du milieu 75 % → {val('cp_drive_2')} %")
        ys = [val(f"cp_drive_{n}") for n in (1, 2, 3)]
        check(page.locator(".qs-curve .pt").count() == 3 and ys[0] <= ys[1] <= ys[2], f"{L} trois points à déplacer, la courbe reste monotone ({ys})")
        page.locator("#q-card").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-courbe", wait=300)
        hit("#q-next"); page.wait_for_timeout(350)
        # pairs: answer, pass one, go back and change an earlier answer
        seen, passed, answered = [], None, []
        for i in range(1, 8):
            page.wait_for_selector("#q-card", timeout=5000)
            kind = page.locator("#q-card").get_attribute("data-q"); step = page.locator("#q-step").inner_text()
            seen.append(kind)
            if kind == "curve":
                hit('.qs-opt[data-comfort]:not([disabled]) >> nth=1'); page.wait_for_selector('.qs-opt[data-comfort][aria-checked="true"]', timeout=5000); page.wait_for_timeout(250); hit("#q-next")
            elif passed is None:
                passed = page.locator("#q-card").get_attribute("data-pair")
                if not answered and i < 4:
                    pass
                shot(page, f"{name}-light-questions-comparaison", wait=250)
                hit("#q-skip")
            else:
                answered.append(page.locator("#q-card").get_attribute("data-pair")); hit(f'.qs-ans[data-v="{1 + i % 5}"]')
            # the next question (or the end of the batch) is drawn before anything else is clicked: a click sent during the redraw is lost
            page.wait_for_function("s => document.querySelector('#q-refine-end') || (document.querySelector('#q-step') && document.querySelector('#q-step').textContent !== s)", arg=step, timeout=8000)
            page.wait_for_timeout(380)
        page.wait_for_selector("#q-refine-end", timeout=5000)
        ans_now = page.evaluate(ANSWERS)[prof]
        check(seen.count("pair") >= 3 and not any(seen[i] == seen[i + 1] == seen[i + 2] == "curve" for i in range(len(seen) - 2)) and ans_now[passed]["value"] == 0 and all(1 <= ans_now[k]["value"] <= 5 for k in answered),
              f"{L} série mêlant courbes et comparaisons ({', '.join(['courbe'] + ['courbe' if s == 'curve' else 'comparaison' for s in seen])}) ; une comparaison passée est gardée comme telle")
        end = page.locator("#q-refine-end").inner_text()
        check("Encore" in end and "Ça suffit" in end, f"{L} fin de série : « Encore 8 » ou « Ça suffit »")
        hit("#q-review"); page.wait_for_selector("#q-card", timeout=3000)
        for _ in range(7):
            if page.locator(f'#q-card[data-pair="{answered[0]}"]').count():
                break
            hit("#q-next" if page.locator("#q-next").count() else "#q-skip"); page.wait_for_timeout(250)
        before = ans_now[answered[0]]["value"]; pressed = page.locator(".qs-ans[aria-pressed=true]").get_attribute("data-v")
        hit(f'.qs-ans[data-v="{3 if before != 3 else 2}"]'); page.wait_for_timeout(450)
        hit("#q-prev"); page.wait_for_timeout(300)
        check(pressed == str(before) and val(answered[0]) == (3 if before != 3 else 2) and page.locator(".qs-ans[aria-pressed=true]").get_attribute("data-v") == str(val(answered[0])),
              f"{L} revenir sur une comparaison déjà faite : la réponse donnée est montrée et se change (« Précédente » / « Suivante »)")
        # back to the overview: what was passed or left is listed, and taken up again
        hit("#q-step-rate"); page.wait_for_selector("#q-todo", timeout=5000)
        n_todo = n_left + 1 - (1 if prof == "p1" else 0)
        todo = page.locator("#q-resume").inner_text()
        check(str(n_todo) in todo or (n_todo == 1 and "la question passée" in todo), f"{L} vue d'ensemble : « {todo} » (lignes sans réponse et comparaison passée)")
        for r in LEFT[prof]:
            if page.locator(f'[data-row="{r}"]').get_attribute("data-state") != "none":
                continue
            hit("#q-resume"); page.wait_for_timeout(350)
            flashed = page.locator(f'[data-row="{r}"].flash').count()
            hit(f'[data-row="{r}"] > .qs-scale .qs-lv[data-l="2"]'); page.wait_for_timeout(250)
            check(flashed == 1 and val(f"iv_{r}") == 200, f"{L} « Reprendre » mène à la ligne sans réponse « {r} », qui se note comme les autres")
        hit("#q-resume"); page.wait_for_selector(f'#q-card[data-pair="{passed}"]', timeout=5000)
        hit('.qs-ans[data-v="4"]'); page.wait_for_timeout(500)
        hit("#q-step-rate"); page.wait_for_selector(".qs-row", timeout=5000)
        check(val(passed) == 4 and page.locator("#q-todo").count() == 0 and page.locator("#q-count").inner_text() == f"{N_ROWS} sur {N_ROWS}", f"{L} la comparaison passée se reprend et se répond ; plus rien en attente, {N_ROWS} sur {N_ROWS}")
        # a row re-opens its own questions
        hit('[data-curve="drive"]'); page.wait_for_selector('#q-card[data-q="curve"][data-crit="drive"]', timeout=5000)
        check(page.locator('.qs-opt[data-comfort="15"]').get_attribute("aria-checked") == "true" and "Trajet" in page.locator("#q-step").inner_text() or "trajet" in page.locator("#q-step").inner_text(),
              f"{L} « revoir la courbe » depuis la ligne rouvre sa question avec la réponse donnée")

        # ---- 3. the summary
        hit("#q-step-summary"); page.wait_for_selector("#q-weights", timeout=5000); page.wait_for_timeout(400)
        says = page.locator("#q-says li").all_inner_texts()
        check(len(says) >= 4 and any("pour toi :" in s for s in says) and not any("€" in s for s in says) and page.locator("#q-says [data-edit]").count() >= N_ROWS,
              f"{L} bilan en clair, sans euros : {' | '.join(s.strip() for s in says[:2])}")
        basis = page.locator("#q-basis").inner_text()
        other_name = "Chloé" if prof == "p2" else "Bruno"
        other0 = json.dumps(page.evaluate(OTHER_SETTINGS), sort_keys=True)          # the other profile's stored formula, before anything is applied here
        check("se partagent le poids qu'ils avaient déjà" in basis and "Le poids du coût se règle à part" in basis and "Seules tes réponses comptent" in basis and f"celles de {other_name} règlent sa formule, jamais la tienne" in basis
              and page.locator("#q-formula-title").inner_text() == f"La formule de {who}" and not re.search(r"moyenne de (Chloé|Bruno)|formule commune|pour vous deux|vos réponses", page.locator("#q-summary").inner_text(), re.I),
              f"{L} « La formule de {who} » : tirée de ses seules réponses, dit en deux phrases ; ni « moyenne » ni « formule commune » dans le bilan")
        check(page.evaluate("JSON.stringify(window.__appart.S.settings.weights)") == weights0 and page.locator("#q-apply").is_enabled() and page.locator("#q-top10 li").count() >= 1 and page.locator("#q-top10 .qs-delta").count() == page.locator("#q-top10 li").count(),
              f"{L} rien n'est appliqué avant « Appliquer cette formule » ; les 10 premières avec leur changement de rang")
        sug = page.locator("#q-sug .callout").all_inner_texts()
        must_row, cut = MUST[prof]
        check(any("indispensable pour toi" in s for s in sug) and not any(other_name in s for s in sug) and page.locator(f'#q-sug [data-must="{must_row}"]').count() == 1, f"{L} « indispensable » propose un filtre sans l'appliquer : {sug[0][:70] if sug else '-'}")
        # the former "désaccords" view: "Vos deux formules côte à côte", information only (weights side by side, both
        # friezes on one axis in two colours, thresholds, cuts), then "Vos coups de cœur communs"
        check(other_name in page.locator("#q-dis").inner_text() and "jamais mélangées" in page.locator("#q-dis").inner_text(), f"{L} bilan : « {other_name} a sa propre formule », jamais mélangée à celle de {who}")
        hit("#q-to-duo"); page.wait_for_selector("#q-duo-weights", timeout=5000); page.wait_for_timeout(300)
        duo = page.locator("#q-duo").inner_text()
        # the colour classes of the members (store.js memberClass: p1 is the first colour, p2 the second)
        cm, co = ("m0", "m1") if prof == "p1" else ("m1", "m0")
        n_w = page.evaluate("import('./static/js/scoring.js').then(m => m.criteriaOf(window.__appart.S.settings).length)")
        n_mine = page.locator(f"#q-duo-friezes .qs-chip.{cm}").count(); n_other = page.locator(f"#q-duo-friezes .qs-chip.{co}").count()
        check(page.locator("#q-duo-title").inner_text() == "Vos deux formules côte à côte" and page.locator("#q-step-duo").get_attribute("aria-current") == "step"
              and page.locator("#q-duo-weights .qs-duo-row").count() == n_w and page.locator("#q-duo-weights .qs-duo-bar.m0").count() == n_w and page.locator("#q-duo-weights .qs-duo-bar.m1").count() == n_w
              and page.locator("#q-duo-legend").inner_text().split() == [who, other_name], f"{L} « Vos deux formules côte à côte » : {n_w} poids, une barre par profil ({who} puis {other_name})")
        check(n_mine >= N_ROWS - 2 and (n_other >= N_ROWS - 2 if prof == "p1" else n_other == 0) and all(page.evaluate(OVERLAP, f"both-{g}") == 0 for g in ("trajets", "logement", "quartier"))
              and page.locator("#q-duo-friezes button").count() == 0, f"{L} les deux frises sur le même axe, en deux couleurs ({n_mine} étiquettes de {who}, {n_other} de {other_name}), sans chevauchement, en lecture seule")
        check(page.locator("#q-duo-curves li").count() == 6 and page.locator("#q-duo-cuts tbody tr").count() >= 6 and page.locator("#q-duo-cuts th").all_inner_texts() == [who, other_name],
              f"{L} seuils des courbes et seuils éliminatoires de chacun, côte à côte")
        check("moyenne" not in duo.lower() and "appliquer" not in duo.lower() and page.locator("#q-duo .btn").count() == 0 and "Vos coups de cœur communs" in duo and page.locator("#q-common-n").input_value() == "20",
              f"{L} purement informatif : ni « moyenne » ni bouton pour appliquer quoi que ce soit ; « Vos coups de cœur communs », N = 20 par défaut")
        n20 = page.locator("#q-common li").count()
        page.locator("#q-common-n").fill("60"); page.locator("#q-common-n").press("Tab"); page.wait_for_timeout(400)
        n60 = page.locator("#q-common li").count(); first = page.locator("#q-common li").first.inner_text() if n60 else ""
        check(n60 >= n20 and n60 >= 1 and who in first and other_name in first and bc.overflow(page) <= 1, f"{L} coups de cœur communs : {n20} annonces dans les deux top 20, {n60} dans les deux top 60 ; chacune avec son rang chez {who} et chez {other_name} ; pas de défilement horizontal")
        page.locator("#q-common-n").fill("20"); page.locator("#q-common-n").press("Tab"); page.wait_for_timeout(300)
        bc.no_junk(page, f"questions, à deux ({width} px)")
        shot(page, f"{name}-light-questions-a-deux", wait=300); page.screenshot(path=str(bc.SHOTS / f"{name}-light-questions-a-deux-entier.png"), full_page=True)
        hit("#q-step-summary"); page.wait_for_selector("#q-weights", timeout=5000); page.wait_for_timeout(300)
        page.locator("#q-how summary").click(); how = page.locator("#q-how").inner_text(); page.locator("#q-how summary").click()
        check("deux fois plus" in how and "Rien n'est mesuré en euros" in how and "gardent exactement leur poids" in how, f"{L} « Comment cette formule est calculée » : échelle, partage du poids existant, coût à part")
        bc.no_junk(page, f"questions, bilan ({width} px)")
        check(bc.overflow(page) <= 0, f"{L} bilan : pas de défilement horizontal")
        page.evaluate("window.scrollTo(0, 0)"); shot(page, f"{name}-light-questions-bilan", wait=300)
        page.screenshot(path=str(bc.SHOTS / f"{name}-light-questions-bilan-entier.png"), full_page=True)
        # apply: the answered criteria share the weight they had, the cost does not move; undo
        w0 = json.loads(weights0); s0 = page.evaluate("JSON.parse(JSON.stringify(window.__appart.S.settings))")
        hit("#q-apply"); page.wait_for_selector(".toast", timeout=5000); page.wait_for_timeout(600)
        s1 = page.evaluate(SETTINGS); w1 = s1["weights"]
        slider = page.evaluate("parseFloat(document.getElementById('w-drive').value)")
        check(w1["cost"] == w0["cost"] and abs(sum(w1.values()) - sum(w0.values())) < 0.01 and w1 != w0 and s1["drive"]["curve"] and s1["drive"]["curve"][0][1] == 1 and abs(slider - w1["drive"]) < 0.01
              and page.locator("#q-apply").is_disabled() and "déjà active" in page.locator("#q-apply").inner_text(),
              f"{L} « Appliquer » : les critères répondus se partagent leur poids (total {sum(w1.values()):g}), le coût reste à {w1['cost']:g}, la courbe du trajet est enregistrée, les curseurs des réglages suivent")
        hit("#q-undo"); page.wait_for_timeout(700)
        s2 = page.evaluate(SETTINGS)
        check(s2["weights"] == w0 and s2["drive"] == s0["drive"] and s2["drive"] != s1["drive"] and page.locator("#q-undo").count() == 0 and page.locator("#q-apply").is_enabled(), f"{L} « Annuler » rétablit la formule précédente, courbe comprise")
        # the weight of the cost: its own lever, applied at once, live top 10, kept after a reload
        page.goto(base); bc.wait_cards(page); order0 = bc.order(page)
        load(); hit("#q-step-summary"); page.wait_for_selector("#q-families", timeout=5000)
        # the lever shows the cost's share of the note, on 100 (the stored weights need not add up to 100 before)
        v_cost = float(page.locator("#qw-fam-cout").input_value())
        hit('[data-k="fam-cout"] [data-step="+"]'); page.wait_for_timeout(700)
        s3 = page.evaluate(SETTINGS); live = page.locator('[data-k="fam-cout"] .qs-wlive').inner_text()
        check(abs(s3["weights"]["cost"] - (v_cost + 0.5)) < 0.01 and abs(sum(s3["weights"].values()) - 100) < 0.01 and "rang" in live and "100" in page.locator("#q-wsum").inner_text(),
              f"{L} « Poids du coût dans la note » : + donne {s3['weights']['cost']:g}, les autres se resserrent (total 100), enregistré tout de suite ({live})")
        page.evaluate("""() => { const s = document.getElementById('qw-fam-cout'); s.value = 60; s.dispatchEvent(new Event('input', { bubbles: true })); }"""); page.wait_for_timeout(250)
        prev_title = page.locator("#q-top10-wrap h3").inner_text(); prev_live = page.locator('[data-k="fam-cout"] .qs-wlive').inner_text()
        page.evaluate("document.getElementById('qw-fam-cout').dispatchEvent(new Event('change', { bubbles: true }))"); page.wait_for_timeout(800)
        s4 = page.evaluate(SETTINGS)
        check("ce réglage" in prev_title and "changent de rang" in prev_live and s4["weights"]["cost"] == 60 and abs(sum(s4["weights"].values()) - 100) < 0.01,
              f"{L} en glissant le curseur : aperçu immédiat des 10 premières et « {prev_live} » ; relâché à 60, c'est enregistré")
        page.goto(base); bc.wait_cards(page); order1 = bc.order(page)
        page.wait_for_load_state("networkidle"); page.reload(); bc.wait_cards(page)
        check(order1 != order0 and bc.order(page) == order1 and page.evaluate("window.__appart.S.settings.weights.cost") == 60, f"{L} la liste des annonces est reclassée avec le nouveau poids du coût, et le reste après rechargement")
        load(); hit("#q-step-summary"); page.wait_for_selector("#q-families", timeout=5000)
        page.evaluate("""() => { const s = document.getElementById('qw-fam-cout'); s.value = %s; s.dispatchEvent(new Event('change', { bubbles: true })); }""" % w0["cost"]); page.wait_for_timeout(800)
        # one criterion by hand: marked, left alone by the answers, asked about when its row is answered again
        hit('[data-k="parking"] [data-step="+"]'); page.wait_for_timeout(700)
        hit('[data-k="parking"] [data-step="+"]'); page.wait_for_timeout(700)
        s5 = page.evaluate(SETTINGS); tag = page.locator('[data-k="parking"] .qs-tag.hand').count()
        check(tag == 1 and val("mw_parking") == 1 and abs(sum(s5["weights"].values()) - 100) < 0.01 and s5["weights"]["parking"] > s4["weights"]["parking"] and page.locator("#q-undo").count() == 1,
              f"{L} un poids réglé à la main (parking {s5['weights']['parking']:g}) : marqué « ajusté à la main », appliqué tout de suite, annulable")
        hit("#q-apply"); page.wait_for_timeout(700); s6 = page.evaluate(SETTINGS)
        check(s6["weights"]["parking"] == s5["weights"]["parking"] and s6["weights"]["cost"] == s5["weights"]["cost"], f"{L} appliquer la formule des réponses ne touche pas au poids réglé à la main")
        check(json.dumps(page.evaluate(OTHER_SETTINGS), sort_keys=True) == other0 and page.evaluate(SETTINGS) != json.loads(other0),
              f"{L} indépendance : poids à la main, coût, « Appliquer », filtre… la formule enregistrée de {other_name} n'a pas bougé d'un octet, celle de {who} oui")
        hit("#q-step-rate"); page.wait_for_selector(".qs-row", timeout=5000)
        hit('[data-row="p_parking"] > .qs-scale .qs-lv[data-l="4"]'); page.wait_for_selector("#q-manual-ask", timeout=3000)
        ask = page.locator("#q-manual-ask").inner_text()
        hit("#q-manual-replace"); page.wait_for_timeout(400)
        check("réglé à la main" in ask and val("mw_parking") == "skip" and page.locator("#q-manual-ask").count() == 0, f"{L} répondre de nouveau sur ce critère : la page demande s'il faut garder le réglage manuel ou suivre les réponses")
        hit("#q-step-summary"); page.wait_for_selector("#q-weights", timeout=5000)
        check(page.locator('[data-k="parking"] .qs-tag.hand').count() == 0 and page.locator('[data-k="parking"] .qs-eq').count() == 1 and "par mois" in page.locator('[data-k="parking"] .qs-eq').inner_text(),
              f"{L} le critère suit de nouveau les réponses ; l'équivalent en euros n'est qu'une lecture ({page.locator('[data-k=\"parking\"] .qs-eq').inner_text()})")
        # the proposed filter: switched on only by its button, then undone
        hit(f'#q-sug [data-must="{must_row}"]'); page.wait_for_selector(".toast", timeout=5000); page.wait_for_timeout(600)
        on = page.evaluate(SETTINGS)["cuts"][cut]; active = page.locator("#q-sug .badge").first.inner_text() if page.locator("#q-sug .badge").count() else ""
        hit("#q-undo"); page.wait_for_timeout(700); off = page.evaluate(SETTINGS)["cuts"][cut]
        check(on["on"] is True and active == "filtre actif" and (off["on"] is False or off.get("max") == 45 or not off), f"{L} « Activer ce filtre » l'active, « Annuler » le retire")
        # "modifier" from the summary re-opens the row
        hit(f'#q-says [data-edit="{must_row}"]'); page.wait_for_selector(f'[data-row="{must_row}"].flash', timeout=5000)
        check(page.locator("#q-step-rate").get_attribute("aria-current") == "step", f"{L} toucher un critère du bilan rouvre sa ligne dans la vue d'ensemble")
        if prof == "p1":        # three comparisons that cannot hold together
            a, b, c = "parking", "outdoor", "capped"        # items, in the order of the pool
            for k, v in ((f"pr_{a}__{b}", 1), (f"pr_{b}__{c}", 1), (f"pr_{a}__{c}", 5)):
                page.evaluate(PUT, [prof, k, v])
            for r in ("p_parking", "p_outdoor", "capped"):
                page.evaluate(PUT, [prof, f"iv_{r}", 300])
            load(); hit("#q-step-summary"); page.wait_for_selector("#q-contra", timeout=5000)
            check("Réponses contradictoires" in page.locator("#q-contra").inner_text() and page.locator("#q-contra-fix").count() == 1, f"{L} comparaisons qui se contredisent : signalées dans le bilan, avec « Revoir »")
        check(not errors, f"{L} aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()

        # ---- dark theme
        ctx = bc.new_ctx(browser, color_scheme="dark", **kw)
        page = ctx.new_page(); errors = []; bc.watch(page, errors)
        hit = lambda sel: (page.locator(sel).first.tap if phone else page.locator(sel).first.click)()
        load(); shot(page, f"{name}-dark-questions-liste", wait=300)
        c1 = min(page.evaluate(CONTRAST, ".qs-val:not(.none), .qs-label, .qs-desc, .qs-state"))
        hit("#q-mode-axis"); page.wait_for_selector("#q-axis-trajets", timeout=3000); shot(page, f"{name}-dark-questions-frise", wait=300)
        c2 = min(page.evaluate(CONTRAST, ".qs-axis-area .qs-chip"))
        hit('#q-mode-list'); page.wait_for_selector(".qs-row", timeout=3000)
        hit('[data-curve="drive"]'); page.wait_for_selector("#q-card", timeout=5000); page.locator("#q-card").scroll_into_view_if_needed(); shot(page, f"{name}-dark-questions-courbe", wait=300)
        c3 = min(page.evaluate(CONTRAST, ".qs-opt[aria-checked=true], .qs-q, .qs-kicker"))
        hit("#q-step-refine"); page.wait_for_timeout(500)
        c4 = 21
        if page.locator('#q-card[data-q="pair"]').count():
            shot(page, f"{name}-dark-questions-comparaison", wait=300); c4 = min(page.evaluate(CONTRAST, ".qs-ans b, .qs-ans small, .qs-side b, .qs-side small"))
        hit("#q-step-duo"); page.wait_for_selector("#q-duo-weights", timeout=5000); shot(page, f"{name}-dark-questions-a-deux", wait=400)
        c6 = min(page.evaluate(CONTRAST, ".qs-duo-name, .qs-duo-bar b, .qs-duo-who, .qs-duo-cuts td, .qs-common-what, .qs-common-ranks, #q-duo-friezes .qs-chip"))
        hit("#q-step-summary"); page.wait_for_selector("#q-weights", timeout=5000); shot(page, f"{name}-dark-questions-bilan", wait=400)
        page.screenshot(path=str(bc.SHOTS / f"{name}-dark-questions-bilan-entier.png"), full_page=True)
        c5 = min(page.evaluate(CONTRAST, ".qs-says li, .qs-wname, .qs-wval, .qs-eq, .qs-wder, .qs-tag"))
        check(min(c1, c2, c3, c4, c5, c6) >= 4.5 and not errors, f"[questions {width} px, thème sombre] textes lisibles partout (contraste minimal : liste {c1:.1f}, frise {c2:.1f}, courbe {c3:.1f}, comparaison {c4:.1f}, bilan {c5:.1f}, à deux {c6:.1f}), aucune erreur console")
        ctx.close()
    # a browser without a session: nobody answers anonymously, the sign-in page comes first and brings the page back
    ctx = bc.new_ctx(browser, profile=None, viewport={"width": 1400, "height": 900}); page = ctx.new_page()
    page.goto(base + "#questions"); page.wait_for_url("**/auth/login**", timeout=15000)
    check("next=" in page.url and "questions" in page.url and page.locator(".qs-row").count() == 0, f"[questions] sans session : page de connexion, avec le retour aux questions ({page.url.split('/')[-1][:60]}), aucune réponse anonyme")
    ctx.close()


def stage2(browser, base, bc):
    """Likes and dislikes (negative points in the note), 100 points inside a row, numbers typed as curve anchors, the
    cost curve, price scenarios that only suggest the weight of the cost. Runs after run(): every row is rated."""
    check, shot = bc.check, bc.shot
    for width, name, prof, who in ((1400, "desktop", "p2", "Bruno"), (390, "mobile", "p1", "Chloé")):
        L = f"[questions 2, {width} px, {who}]"
        phone = width < 500
        ctx = bc.new_ctx(browser, user_agent=bc.PHONE_UA if phone else None, profile=prof, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        page = ctx.new_page(); errors: list = []; bc.watch(page, errors)
        hit = lambda sel: (page.locator(sel).first.tap if phone else page.locator(sel).first.click)()
        val = lambda key: (page.evaluate(ANSWERS)[prof].get(key) or {}).get("value")
        setv = lambda sel, v: page.evaluate("""([sel, v]) => { const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); }""", [sel, v])

        def load(sel=".qs-row"):
            page.wait_for_load_state("networkidle"); page.goto("about:blank"); page.goto(base + "#questions")
            page.wait_for_selector(sel, timeout=15000); page.wait_for_selector("#splash", state="hidden", timeout=8000); page.wait_for_timeout(200)

        load()
        check("euros" not in page.locator("#summary").inner_text() and "Aucun montant" in page.locator("#summary").inner_text(), f"{L} sous-titre de la page (app.js) : plus de « en euros par mois »")
        if phone:
            check(page.evaluate("getComputedStyle(document.querySelector('.qs-foot')).position") == "static", f"{L} sur téléphone la barre « n sur 9 · Bilan · Préciser » est en fin de liste : elle ne couvre plus la ligne lue")
        # ---- likes and dislikes
        rows = page.locator("#q-likes .qs-row.like").count(); unset = page.locator("#q-likes .qs-val.none").all_inner_texts()
        check(rows == 4 and page.locator('#q-likes [data-row="f_tiles"]').count() == 0 and (prof == "p1" or (len(unset) == 4 and set(unset) == {"pas encore répondu"})), f"{L} « Ce qui te plaît ou te gêne » : 4 lignes à piste continue (rez-de-chaussée, dernier étage, étage élevé, cave), sans réponse au départ (« pas encore répondu », pas « égal »)")
        page.locator('[data-row="f_ground_floor"]').evaluate("e => e.scrollIntoView({ block: 'center' })")
        for _ in range(4):        # four steps down, each one stored and drawn before the next is sent (see the curve above)
            v0 = val("bp_ground_floor")
            hit('[data-row="f_ground_floor"] [data-like-step="-"]')
            for _w in range(30):
                page.wait_for_timeout(150)
                if val("bp_ground_floor") != v0:
                    break
            page.wait_for_timeout(200)
        t1 = page.locator('[data-val="f_ground_floor"]').inner_text()
        setv('[data-like="top_floor"]', -3.9); page.wait_for_timeout(350)
        t2 = page.locator('[data-val="f_top_floor"]').inner_text()
        setv('[data-like="cellar"]', 1.6); page.wait_for_timeout(350)
        check(val("bp_ground_floor") == 8 and t1 == "Ça me gêne" and val("bp_top_floor") == 0 and t2 == "Rédhibitoire" and val("bp_cellar") == 22 and page.locator('[data-val="f_cellar"]').inner_text() == "J'aime",
              f"{L} piste de −4 à +4 : − quatre fois → « {t1} » ; glissée près du bout → « {t2} » (s'aimante au cran) ; entre deux crans, la valeur fine est gardée (cave +1,5)")
        if not phone:
            page.locator('[data-like="high_floor"]').focus(); page.keyboard.press("ArrowLeft"); page.wait_for_timeout(350)
            check(val("bp_high_floor") == 15 and page.evaluate("document.activeElement.dataset.like") == "high_floor", f"{L} au clavier : une flèche = un quart de cran, le focus reste sur la piste")
            hit('[data-like-clear="high_floor"]'); page.wait_for_timeout(300)
            check(val("bp_high_floor") is None and page.locator('[data-val="f_high_floor"]').inner_text() == "pas encore répondu", f"{L} « effacer ma réponse » : la ligne redevient sans réponse")
        bc.no_junk(page, f"questions, goûts ({width} px)")
        page.locator("#q-likes").evaluate("e => e.scrollIntoView({ block: 'start' })"); shot(page, f"{name}-light-questions-gouts", wait=300)
        # ---- 100 points inside a row
        if page.locator("#q-subs-p_outdoor").count() == 0:
            hit('[data-more="p_outdoor"]'); page.wait_for_selector("#q-subs-p_outdoor", timeout=3000)
        hit('[data-points="p_outdoor"]'); page.wait_for_selector("#q-subs-p_outdoor.pts", timeout=3000)
        pts0 = [int(v) for v in page.evaluate("[...document.querySelectorAll('#q-subs-p_outdoor .qs-num')].map(i => i.value)")]; b0 = val("iv_outdoor_balcony")
        hit('[data-item="outdoor_balcony"] [data-pt-step="+"]'); page.wait_for_timeout(600)
        pts1 = [int(v) for v in page.evaluate("[...document.querySelectorAll('#q-subs-p_outdoor .qs-num')].map(i => i.value)")]
        check(len(pts0) == 3 and sum(pts0) == 100 and sum(pts1) == 100 and pts1[0] == pts0[0] + 5 and (val("iv_outdoor_balcony") or 0) > (b0 or 0) and "100 points" in page.locator("#q-subs-p_outdoor .qs-pt-sum").inner_text(),
              f"{L} « répartir 100 points » dans une ligne : {pts0} → {pts1}, toujours 100 ; le balcon monte d'autant sur l'échelle")
        page.locator('[data-row="p_outdoor"]').evaluate("e => e.scrollIntoView({ block: 'center' })"); shot(page, f"{name}-light-questions-points", wait=300)
        hit('[data-points-off="p_outdoor"]'); page.wait_for_timeout(300)
        check("suit la ligne" not in page.locator('[data-item="outdoor_balcony"] .qs-val').inner_text() and page.locator("#q-subs-p_outdoor.pts").count() == 0, f"{L} retour aux crans : les mêmes valeurs, vues sur l'échelle")
        # ---- numbers typed are anchors of a curve
        hit('[data-curve="drive"]'); page.wait_for_selector('#q-card[data-crit="drive"]', timeout=5000)
        setv("#q-num-comfort", 12); page.wait_for_timeout(500)
        aria = page.locator(".qs-curve").get_attribute("aria-label")
        check(val("tc_drive") == 12 and "100 % à 12 min" in aria, f"{L} une valeur tapée (12 min) devient un point d'ancrage de la courbe : {aria}")
        # ---- the cost: its curve, then scenarios that suggest its weight
        hit("#q-step-summary"); page.wait_for_selector("#q-cost-more", timeout=5000)
        hit("#q-cost-curve"); page.wait_for_selector('#q-card[data-crit="cost"]', timeout=5000)
        # two anchors among the proposed amounts (they follow the household's budget): one in the middle, the next one above
        opts = page.eval_on_selector_all(".qs-opt[data-comfort]:not([disabled])", "es => es.map(e => +e.dataset.comfort)"); c_cost = opts[len(opts) // 2]
        hit(f'.qs-opt[data-comfort="{c_cost}"]'); page.wait_for_timeout(350)
        b_cost = [v for v in page.eval_on_selector_all(".qs-opt[data-bother]:not([disabled])", "es => es.map(e => +e.dataset.bother)") if v > c_cost][0]
        hit(f'.qs-opt[data-bother="{b_cost}"]'); page.wait_for_timeout(450)
        eur = lambda v: f"{v:,}".replace(",", " ") + " €"
        aria = re.sub(r"\s", " ", page.locator(".qs-curve").get_attribute("aria-label"))
        check(val("tc_cost") == c_cost and val("tg_cost") == b_cost and f"100 % à {eur(c_cost)}" in aria and f"75 % à {eur(b_cost)}" in aria and "0 % à" in aria, f"{L} courbe du coût par deux ancrages (à l'aise, « tu commences à tiquer ») : {aria}")
        page.locator("#q-card").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-cout", wait=300)
        hit("#q-step-summary"); page.wait_for_selector("#q-price-open", timeout=5000)
        cost0 = page.evaluate("window.__appart.S.settings.weights.cost")
        hit("#q-price-open"); page.wait_for_selector('#q-card[data-q="price"]', timeout=5000)
        item = page.locator("#q-card").get_attribute("data-item"); prices = page.locator(".qs-flat-price b").all_inner_texts()
        check(len(prices) == 2 and all("€" in x for x in prices) and "Scénario 1 sur" in page.locator("#q-step").inner_text() and "ne changent rien tout seuls" in page.locator("#q-price-n").inner_text(),
              f"{L} scénarios de prix : deux appartements, un seul point qui diffère, deux prix ({' / '.join(prices)})")
        shot(page, f"{name}-light-questions-scenario", wait=250)
        for i in range(3):
            if phone:
                hit("#q-flat-b")
            else:
                page.keyboard.press("b")
            page.wait_for_timeout(450)
        res = page.locator("#q-price-result").inner_text(); more = page.locator("#q-price-more").count()
        hit("#q-price-more"); page.wait_for_selector("#q-flat-a", timeout=3000); hit("#q-flat-a"); page.wait_for_timeout(450)
        check("Pour toi" in res and more == 1 and len(str(val(f"rc_{item}"))) >= 1 and val(f"rs_{item}") >= 20 and page.evaluate("window.__appart.S.settings.weights.cost") == cost0,
              f"{L} trois choix B puis « Affiner encore » : {res} Rien n'est appliqué par ces choix")
        hit("#q-stop"); page.wait_for_selector("#q-price-end", timeout=3000)
        end = page.locator("#q-price-end").inner_text()
        hit("#q-price-apply"); page.wait_for_selector("#q-summary", timeout=5000); page.wait_for_timeout(600)
        s1 = page.evaluate(SETTINGS)
        check("pèserait environ" in end and "proposition" in end and s1["weights"]["cost"] != cost0 and abs(sum(s1["weights"].values()) - 100) < 0.01 and page.locator("#q-undo").count() == 1,
              f"{L} proposition : « {end.splitlines()[0]} » ; acceptée, le coût passe de {cost0:g} à {s1['weights']['cost']:g} (total 100), annulable")
        hit("#q-undo"); page.wait_for_timeout(700)
        # ---- apply: the dislikes take points off the listings that have the feature; the cost curve is in
        check(any("derniers étages" in t for t in page.locator("#q-sug .callout").all_inner_texts()), f"{L} « rédhibitoire » propose un filtre (« Exclure les derniers étages »), sans l'appliquer")
        before = page.evaluate("Object.fromEntries(window.__appart.S.groups.map(g => [g.key, g.result.score]))")
        if page.locator("#q-apply").is_enabled():
            hit("#q-apply"); page.wait_for_selector(".toast", timeout=5000)
        page.wait_for_timeout(700)
        s2 = page.evaluate(SETTINGS)
        probe = page.evaluate("""() => { const gs = window.__appart.S.groups, f = g => (g.result.likes || []).map(x => x.key).join(',');
          const gf = gs.filter(g => f(g) === 'ground_floor'), none = gs.filter(g => !(g.result.likes || []).length);
          return { gf: gf.length, lower: gf.filter(g => g.result.score < g.result.base || g.result.base === 0).length, none: none.length, same: none.filter(g => g.result.score === g.result.base).length }; }""")
        check(s2["likes"]["ground_floor"] < 0 and s2["likes"]["top_floor"] < s2["likes"]["ground_floor"] and s2["likes"]["cellar"] > 0 and s2["cost"]["curve"][0][1] == 1 and s2["cost"]["curve"][-1][1] == 0 and c_cost - 200 <= s2["cost"]["curve"][0][0] <= c_cost
              and probe["gf"] > 0 and probe["lower"] == probe["gf"] and probe["none"] > 0 and probe["same"] == probe["none"] and before,
              f"{L} formule appliquée : rez-de-chaussée sans jardin {s2['likes']['ground_floor']:g} points, dernier étage {s2['likes']['top_floor']:g}, cave +{s2['likes']['cellar']:g} ; les {probe['gf']} annonces en rez-de-chaussée perdent des points, les {probe['none']} sans ces traits ne bougent pas ; courbe du coût de {s2['cost']['curve'][0][0]:g} à {s2['cost']['curve'][-1][0]:g} €")
        hit('#q-sug [data-must="top_floor"]'); page.wait_for_selector(".toast", timeout=5000); page.wait_for_timeout(600)
        on = page.evaluate(SETTINGS)["cuts"]["top_floor"]["on"]; cut = page.evaluate("window.__appart.S.groups.filter(g => g.result.cuts.includes('dernier étage')).length")
        hit("#q-undo"); page.wait_for_timeout(700)
        check(on is True and cut > 0 and page.evaluate(SETTINGS)["cuts"]["top_floor"]["on"] is False, f"{L} filtre « derniers étages » : activé à la demande ({cut} annonces écartées), annulable")
        bc.no_junk(page, f"questions 2, bilan ({width} px)")
        check(bc.overflow(page) <= 0 and not errors, f"{L} pas de défilement horizontal, aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
        page.screenshot(path=str(bc.SHOTS / f"{name}-light-questions-bilan2-entier.png"), full_page=True)
        ctx.close()
        ctx = bc.new_ctx(browser, color_scheme="dark", profile=prof, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        page = ctx.new_page(); errors = []; bc.watch(page, errors); load()
        page.locator("#q-likes").evaluate("e => e.scrollIntoView({ block: 'start' })"); shot(page, f"{name}-dark-questions-gouts", wait=300)
        c1 = min(page.evaluate(CONTRAST, "#q-likes .qs-val, #q-likes .qs-label, .qs-like-help span"))
        check(c1 >= 4.5 and not errors, f"[questions 2, {width} px, thème sombre] goûts lisibles (contraste minimal {c1:.1f}), aucune erreur console")
        ctx.close()


def stage3(browser, base, bc):
    """Realistic price scenarios, the like/dislike points shown on listings and editable in the panel, free text with
    suggestions to accept or refuse (the analysis job is played by a PUT), reactions to real listings. After stage2()."""
    check, shot = bc.check, bc.shot
    NOTES = "fetch('api/answer-notes').then(r => r.json())"
    for width, name, prof, who in ((1400, "desktop", "p2", "Bruno"), (390, "mobile", "p1", "Chloé")):
        L = f"[questions 3, {width} px, {who}]"
        phone = width < 500
        ctx = bc.new_ctx(browser, user_agent=bc.PHONE_UA if phone else None, profile=prof, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        page = ctx.new_page(); errors: list = []; bc.watch(page, errors)
        hit = lambda sel: (page.locator(sel).first.tap if phone else page.locator(sel).first.click)()
        val = lambda key: (page.evaluate(ANSWERS)[prof].get(key) or {}).get("value")
        num = lambda t: int(re.sub(r"[^0-9]", "", t))

        def load(sel=".qs-row"):
            page.wait_for_load_state("networkidle"); page.goto("about:blank"); page.goto(base + "#questions")
            page.wait_for_selector(sel, timeout=15000); page.wait_for_selector("#splash", state="hidden", timeout=8000); page.wait_for_timeout(200)

        load()
        check(page.evaluate("getComputedStyle(document.querySelector('.qs-foot')).position") == "static", f"{L} la barre « n sur 9 · Bilan · Préciser » est en fin de liste : elle ne couvre aucune ligne")
        # ---- price scenarios: realistic
        hit("#q-step-summary"); page.wait_for_selector("#q-price-open", timeout=5000); hit("#q-price-open"); page.wait_for_selector('#q-card[data-q="price"]', timeout=5000)
        seen = []
        for i in range(4):
            if page.locator('#q-card[data-q="price"]').count() == 0:
                break
            if page.locator("#q-price-redo").count():
                hit("#q-price-redo"); page.wait_for_selector("#q-flat-a", timeout=3000)
            texts = page.locator(".qs-flat > b").all_inner_texts(); prices = [num(t) for t in page.locator(".qs-flat-price b").all_inner_texts()]; gap = num(page.locator("#q-flat-a .qs-tag").inner_text())
            seen.append((texts, prices, gap))
            if i == 0:
                shot(page, f"{name}-light-questions-scenario", wait=250)
                for _ in range(3):
                    # wait for the redraw that follows the stored choice (a tap during the previous redraw is lost)
                    gap0 = page.locator("#q-flat-a .qs-tag").inner_text()
                    hit("#q-flat-a")
                    page.wait_for_function("g => document.querySelector('#q-price-result') || (document.querySelector('#q-flat-a .qs-tag') && document.querySelector('#q-flat-a .qs-tag').textContent !== g)", arg=gap0, timeout=10000)
                    page.wait_for_timeout(200)
                    if page.locator("#q-flat-a").count():
                        p2_ = [num(t) for t in page.locator(".qs-flat-price b").all_inner_texts()]; seen.append((texts, p2_, num(page.locator("#q-flat-a .qs-tag").inner_text())))
                first_res = page.locator("#q-price-result").inner_text()
            hit("#q-next"); page.wait_for_timeout(350)
        ok_band = all(1100 <= min(p) and max(p) <= 1950 and p[0] - p[1] == g and 5 <= g <= 300 for _, p, g in seen)
        flat_txt = " | ".join(" / ".join(t) for t, _, _ in seen[:1] + seen[3:])
        check(len(seen) >= 4 and ok_band and seen[0][2] <= 200 and not any("10 min" in " ".join(t) and "40" in " ".join(t) for t, _, _ in seen),
              f"{L} scénarios réalistes : prix entre 1 100 et 1 950 € ({', '.join(f'{p[0]}/{p[1]}' for _, p, _ in seen[:4])}), écart d'ouverture {seen[0][2]} € (200 au plus), contrastes modérés ({flat_txt[:110]})")
        page.wait_for_selector("#q-price-end", timeout=5000); end = page.locator("#q-price-end").inner_text()
        check("au moins" in first_res and "tu as pris A à chaque fois" in first_res and "pèserait" in end and "proposition" in end, f"{L} A à chaque fois : « {first_res[:60]}… » (jamais un chiffre inventé au-delà de 300 €) ; proposition : {end.splitlines()[0]}")
        hit("#q-price-leave"); page.wait_for_selector("#q-summary", timeout=5000)
        # ---- the like / dislike points on the listings and in the panel
        likes = page.evaluate("window.__appart.S.settings.likes")
        probe = page.evaluate("""() => { const gs = window.__appart.S.groups.filter(g => !g.result.cut && g.status !== 'removed' && (g.result.likes || []).some(x => x.points < 0) && g.code).sort((a, b) => b.result.score - a.result.score);
          return gs.length ? { code: gs[0].code, key: gs[0].key, likes: gs[0].result.likes, n: gs.length } : null; }""")
        check(any(v != 0 for v in likes.values()) and probe is not None, f"{L} la formule en place porte des goûts ({likes}) ; {probe['n'] if probe else 0} annonces ont un malus")
        if probe:
            page.wait_for_load_state("networkidle"); page.goto("about:blank"); page.goto(base + "#a:" + probe["code"]); page.wait_for_selector("#sheet .like-row", timeout=15000); page.wait_for_timeout(400)
            rows = page.locator("#sheet .like-row").all_inner_texts(); badges = " | ".join(page.locator("#sheet .badge").all_inner_texts())
            lab = probe["likes"][0]["label"]
            check(len(rows) == len(probe["likes"]) and any(lab.lower() in r.lower() and "−" in r for r in rows) and "hors critères" in rows[0], f"{L} détail d'une annonce : ligne « {rows[0].replace(chr(10), ' ')} » dans le détail du score")
            page.locator("#sheet .like-row").first.scroll_into_view_if_needed(); shot(page, f"{name}-light-annonce-malus", wait=300)
            page.locator("#sheet-close").click(); page.wait_for_timeout(300)
            # the best flats of the list no longer have a dislike among them: batches are added until the probed flat's card is there
            for _ in range(15):
                if page.locator(f'#cards .card[data-key="{probe["key"]}"]').count() or not page.locator("#more-btn").is_visible():
                    break
                page.locator("#more-btn").evaluate("e => e.click()"); page.wait_for_timeout(250)
            cards_ = page.evaluate(LIKE_CARDS); malus = [c for c in cards_ if c["neg"]]
            shown_ok = lambda c: c["full"] or all(any(re.fullmatch(re.escape(lab) + r" −\d+(,\d)?", t) for t in c["tags"]) for lab in c["neg"])
            mine = next((c for c in cards_ if c["key"] == probe["key"]), None)
            tags = [t for c in malus for t in c["tags"] if any(t.startswith(lab + " −") for lab in c["neg"])]
            check(mine is not None and any(re.fullmatch(re.escape(lab) + r" −\d+(,\d)?", t) for t in mine["tags"]) and all(shown_ok(c) for c in malus) and len(tags) >= 1,
                  f"{L} étiquette sur les cartes de la liste quand un goût retire des points : la carte de l'annonce sondée la porte, comme les {len(malus)} cartes à malus parmi les {len(cards_)} affichées ({len(tags)} étiquettes, ex. « {tags[0] if tags else '-'} »)")
            if not phone:
                page.locator("#panel-toggle").click(); page.wait_for_selector("#fold-likes", timeout=5000); page.locator("#fold-likes summary").click()
                inp = page.locator("#p-likes-ground_floor"); v0 = float(inp.input_value()); s0 = page.evaluate(f"window.__appart.S.byCode.get('{probe['code']}').result.score")
                inp.fill(str(v0 - 5)); page.wait_for_timeout(400); s1 = page.evaluate(f"window.__appart.S.byCode.get('{probe['code']}').result.score")
                gf = any(x["key"] == "ground_floor" for x in probe["likes"])
                check(v0 == likes["ground_floor"] and (s1 < s0 if gf else s1 == s0), f"{L} réglages du score, « Goûts : bonus et malus » : les points se retouchent comme les poids ({v0:g} → {v0 - 5:g}, note {s0:.1f} → {s1:.1f}) ; non enregistré tant qu'on ne valide pas")
                inp.fill(str(v0)); page.wait_for_timeout(300)
        # ---- in your own words
        load(); page.wait_for_selector("#q-words-text", timeout=8000)
        n0 = len(page.evaluate(NOTES)["notes"])
        check(page.locator("#q-words [data-prompt]").count() == 4 and page.locator("#q-words-send").is_disabled() and "jamais les annonces" in page.locator("#q-words").inner_text(), f"{L} « Avec tes mots » : quatre questions ouvertes, un champ de texte, ce qui est envoyé à l'analyse est dit")
        hit('#q-words [data-prompt="1"]'); page.wait_for_timeout(200)
        page.locator("#q-words-text").fill(f"Un rez-de-chaussée sombre et bruyant, plus jamais. Et il me faut un parking. ({who})"); page.wait_for_timeout(150)
        hit("#q-words-send"); page.wait_for_selector(".qs-note-card[data-status=pending]", timeout=5000)
        notes = page.evaluate(NOTES)["notes"]; mine_ = [n for n in notes if n["profile"] == prof and n["status"] == "pending"]
        check(len(notes) == n0 + 1 and len(mine_) == 1 and mine_[0]["prompt"].startswith("Qu'est-ce qui t'a fait fuir") and "en attente d'analyse" in page.locator(".qs-note-card[data-status=pending]").inner_text(),
              f"{L} texte enregistré pour {who}, « en attente d'analyse » ; rien n'est interprété par la page")
        page.locator("#q-words").evaluate("e => e.scrollIntoView({ block: 'start' })"); shot(page, f"{name}-light-questions-mots", wait=300)
        nid = mine_[0]["id"]; g0 = val("bp_ground_floor"); p0 = val("iv_p_parking")
        # the job's part, played here: it only writes suggestions
        res = {"adjustments": [{"item": "ground_floor", "direction": "dislike", "strength": 2, "quote": "Un rez-de-chaussée sombre et bruyant, plus jamais"}, {"item": "parking", "direction": "more", "strength": 2, "quote": "il me faut un parking"}],
               "new_themes": [{"label": "bruit", "quote": "bruyant"}, {"label": "luminosité", "quote": "sombre"}], "filters": [{"item": "parking", "quote": "il me faut un parking"}], "injection_attempt": False}
        code = page.evaluate("""([id, result]) => fetch(`api/answer-notes/${id}/result`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ result }) }).then(r => r.text().then(() => r.status))""", [nid, res])
        check(code == 200 and val("bp_ground_floor") == g0 and val("iv_p_parking") == p0, f"{L} l'analyse écrit ses propositions : aucune réponse ni réglage n'a bougé")
        load(); page.wait_for_selector(f'.qs-note-card[data-note="{nid}"] .qs-sug-row', timeout=8000)
        rows = page.locator(f'.qs-note-card[data-note="{nid}"] .qs-sug-row').all_inner_texts()
        check(len(rows) == 3 and "te gêne nettement" in rows[0] and "plus jamais" in rows[0] and "compte nettement plus" in rows[1] and "tout en haut" in rows[2], f"{L} propositions une par une, avec les mots cités : {rows[0][:90].replace(chr(10), ' ')}…")
        themes = page.locator("#q-themes li").all_inner_texts()
        check(any("bruit" in t for t in themes) and any("luminosité" in t for t in themes) and [t["label"] for t in page.evaluate(NOTES)["themes"]][:1] != [], f"{L} « Idées de critères qui n'existent pas encore » : {', '.join(t.split(' «')[0] for t in themes)} (aussi par l'API)")
        page.locator(f'.qs-note-card[data-note="{nid}"]').evaluate("e => e.scrollIntoView({ block: 'center' })"); shot(page, f"{name}-light-questions-propositions", wait=300)
        hit(f'[data-sug="{nid}:a0"] [data-accept]'); page.wait_for_selector(f'[data-sug="{nid}:a0"].accepted', timeout=5000)
        hit(f'[data-sug="{nid}:a1"] [data-reject]'); page.wait_for_selector(f'[data-sug="{nid}:a1"].rejected', timeout=5000)
        g1 = val("bp_ground_floor")
        check(g1 == max(0, (g0 if g0 is not None else 16) - 8) and val("iv_p_parking") == p0 and page.locator('[data-val="f_ground_floor"]').inner_text() in ("Rédhibitoire", "Ça me gêne beaucoup", "Ça me gêne"),
              f"{L} accepter = déplacer la ligne (rez-de-chaussée : deux crans vers « gêne », {g0} → {g1}) ; refuser ne change rien (parking {p0})")
        load(); page.wait_for_selector(f'[data-sug="{nid}:a0"].accepted', timeout=8000)
        dec = next(n for n in page.evaluate(NOTES)["notes"] if n["id"] == nid)["decisions"]
        check(dec == {"a0": "accepted", "a1": "rejected"} and page.locator(f'[data-sug="{nid}:f0"] [data-accept]').count() == 1, f"{L} les décisions sont gardées après rechargement ; la proposition restante attend toujours")
        # ---- reaction to real listings: how tempting first, the score hidden; then only what counted; a recap to apply or not
        setv = lambda sel, v: page.evaluate("""([sel, v]) => { const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); }""", [sel, v])
        hit("#q-react-open"); page.wait_for_selector('#q-card[data-q="react"]', timeout=8000); page.wait_for_timeout(300)
        k1 = page.locator("#q-card").get_attribute("data-key"); txt = page.locator("#q-react").inner_text()
        check(page.locator(".qs-ad .thumb").count() == 1 and page.locator(".qs-ad .thumb img, .qs-ad .thumb .nophoto").count() >= 1 and "€" in page.locator(".qs-ad .head-txt").inner_text() and page.locator("#q-react-detail").count() == 1
              and page.locator(".qs-ad .actions a, .qs-ad .actions button").count() >= 2 and "Annonce 1 sur" in page.locator("#q-step").inner_text(),
              f"{L} réaction à une vraie annonce : la carte avec ses photos, le prix, les faits, le détail et le lien vers l'annonce d'origine")
        check("Cette annonce te tente ?" in txt and page.locator("#q-appeal").count() == 1 and page.locator("#q-reveal").count() == 0 and page.locator(".qs-ad .ring").count() == 0 and "sur 100" not in txt
              and page.locator("#q-chips").count() == 0 and page.locator("#q-react-next").count() == 0 and page.locator("#q-appeal-val").inner_text() == "à toi de dire",
              f"{L} une seule question d'abord, « Cette annonce te tente ? » : curseur sans réponse, note de la formule cachée, pas encore d'étiquettes")
        page.locator(".qs-ad").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-reaction", wait=300)
        before = page.evaluate(ANSWERS)[prof]
        setv("#q-appeal", 100); page.wait_for_selector("#q-reveal", timeout=3000)
        reveal = page.locator("#q-reveal").inner_text(); chips = page.locator(".qs-chip2").count()
        check(re.search(r"Ta formule la notait \d+ sur 100 : (tu es (plus|moins) emballé qu'elle|vous êtes à peu près d'accord)", reveal) and page.locator("#q-appeal-val").inner_text() == "Je veux la visiter" and chips >= 3
              and page.locator(".qs-re").count() == 0 and "Touche seulement ce qui a compté" in page.locator("#q-card").inner_text(),
              f"{L} après la réponse : « {reveal} » ; puis {chips} étiquettes simples, « touche seulement ce qui a compté »")
        # a chip whose line can still move (the trajet by car is "Indispensable" for Bruno, already at the top of the scale)
        chip_ids = lambda: page.eval_on_selector_all(".qs-chip2", "es => es.map(e => e.dataset.chip)")
        c0 = next(c for c in chip_ids() if c != "drive"); states = []
        for _ in range(3):
            hit(f'.qs-chip2[data-chip="{c0}"]'); page.wait_for_timeout(200); states.append(page.locator(f'.qs-chip2[data-chip="{c0}"]').get_attribute("data-state"))
        hit(f'.qs-chip2[data-chip="{c0}"]'); page.wait_for_timeout(200)
        check(states == ["pro", "con", "none"] and page.locator(f'.qs-chip2[data-chip="{c0}"]').inner_text().startswith("+") and page.evaluate(ANSWERS)[prof] == before,
              f"{L} une étiquette touchée tourne : neutre → « + ça me plaît » → « − ça me gêne » → neutre ; aucune réponse ne bouge pendant ce temps")
        page.locator("#q-card").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-reaction-apres", wait=300)
        hit("#q-react-next"); page.wait_for_function(f"document.querySelector('#q-card') && document.querySelector('#q-card').dataset.key !== {json.dumps(k1)}", timeout=8000); page.wait_for_timeout(300)
        k2 = page.locator("#q-card").get_attribute("data-key")
        setv("#q-appeal", 0); page.wait_for_selector("#q-reveal", timeout=3000)
        c1 = next((c for c in chip_ids() if c not in ("drive", c0)), c0)
        hit(f'.qs-chip2[data-chip="{c1}"]'); page.wait_for_timeout(200); hit(f'.qs-chip2[data-chip="{c1}"]'); page.wait_for_timeout(200)
        page.locator("#q-react-text").fill("La cuisine a l'air minuscule."); hit("#q-react-next"); page.wait_for_timeout(900)
        k3 = page.locator("#q-card").get_attribute("data-key") if page.locator('#q-card[data-q="react"]').count() else None
        if k3:
            hit("#q-react-skip"); page.wait_for_timeout(800)
        notes = {n["prompt"][8:]: n for n in page.evaluate(NOTES)["notes"] if n["profile"] == prof and n["prompt"].startswith("listing:")}
        d1, d2 = (notes.get(k1) or {}).get("data") or {}, (notes.get(k2) or {}).get("data") or {}
        check(d1.get("appeal") == 1 and d1.get("pros") == [c0] and d1.get("cons") == [] and isinstance(d1.get("score"), (int, float)) and d2.get("appeal") == 0 and d2.get("cons") == [c1] and notes[k2]["status"] == "pending"
              and notes[k1]["status"] == "none" and (not k3 or (notes.get(k3) or {}).get("data", {}).get("skipped") is True) and page.evaluate(ANSWERS)[prof] == before,
              f"{L} chaque réaction est gardée comme une donnée (attrait {d1.get('appeal')}, plus {d1.get('pros')}, note du moment {d1.get('score')}) ; « Passer » marque l'annonce vue ; toujours aucune ligne modifiée")
        if page.locator("#q-stop").count():
            hit("#q-stop")
        page.wait_for_selector("#q-react-end", timeout=5000)
        recap = page.locator("#q-recap li").all_inner_texts(); keys = page.evaluate("[...document.querySelectorAll('#q-recap [data-recap]')].map(e => e.dataset.recap)")
        check(len(recap) >= 1 and "changeraient" in page.locator("#q-react-end h2").inner_text() and "Rien n'est encore changé" in page.locator("#q-react-end").inner_text() and all("quart" in r for r in recap),
              f"{L} fin de séance : « {page.locator('#q-react-end h2').inner_text()} » : {' | '.join(r.replace(chr(10), ' ') for r in recap)}")
        page.locator("#q-react-end").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-recap", wait=300)
        if phone:
            hit("#q-recap-apply"); page.wait_for_selector("#q-summary", timeout=5000); page.wait_for_timeout(500)
            after = page.evaluate(ANSWERS)[prof]; moved = [k for k in keys if (after.get(k) or {}).get("value") != (before.get(k) or {}).get("value")]
            check(len(moved) == len(keys) >= 1 and all(k in keys or (after.get(k) or {}).get("value") == (before.get(k) or {}).get("value") for k in after), f"{L} « Appliquer ces ajustements » déplace ces lignes-là, et elles seules ({', '.join(moved)})" + ("" if moved else f" [lignes du bilan {keys} : {[(before.get(k) or {}).get('value') for k in keys]} → {[(after.get(k) or {}).get('value') for k in keys]}]"))
        else:
            hit("#q-recap-cancel"); page.wait_for_selector("#q-summary", timeout=5000); page.wait_for_timeout(300)
            check(page.evaluate(ANSWERS)[prof] == before, f"{L} « Ne rien changer » : les réactions restent enregistrées, aucune ligne ne bouge")
        # the formula check in the summary: needs three reactions; two more are given through the API, as another session would
        page.wait_for_selector("#q-agree-text", timeout=8000)
        few = page.locator("#q-agree-text").inner_text()
        extra = page.evaluate("""() => window.__appart.S.groups.filter(g => !g.result.cut && g.status !== 'removed').sort((a, b) => a.result.score - b.result.score).slice(5, 8).map(g => [g.key, g.result.score])""")
        for n_, (k, sc) in enumerate(extra):
            page.evaluate("""([profile, key, score, appeal]) => fetch('api/answer-notes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile, prompt: 'listing:' + key, text: '', data: { appeal, pros: [], cons: [], score } }) }).then(r => r.text())""", [prof, k, sc, [0.9, 0.3, 0.6][n_]])
        load(); hit("#q-step-summary"); page.wait_for_function("document.querySelector('#q-agree-text') && /d'accord à \\d+ %/.test(document.querySelector('#q-agree-text').textContent)", timeout=10000)
        agree = page.locator("#q-agree-text").inner_text(); sur = page.locator("#q-surprises li").count()
        check(("au moins trois" in few or "d'accord à" in few) and re.search(r"Sur tes \d+ réactions, ta formule et toi êtes d'accord à \d+ %", agree) and "paires d'annonces" in agree and 1 <= sur <= 3,
              f"{L} bilan : « {agree.split('.')[0]}. » avec les {sur} plus grosses surprises")
        page.locator("#q-agree").scroll_into_view_if_needed(); shot(page, f"{name}-light-questions-accord", wait=300)
        hit("#q-surprises [data-surprise]"); page.wait_for_selector("#sheet:not([hidden])", timeout=8000); page.wait_for_timeout(300)
        check(page.locator("#sheet-body").inner_text() != "", f"{L} une surprise ouvre l'annonce concernée")
        page.locator("#sheet-close").click(); page.wait_for_timeout(300)
        hit("#q-agree-react"); page.wait_for_selector("#q-react", timeout=8000); page.wait_for_timeout(500)
        k4 = page.locator("#q-card").get_attribute("data-key") if page.locator('#q-card[data-q="react"]').count() else None
        check(k4 not in (k1, k2, k3) and k4 not in [e[0] for e in extra], f"{L} une annonce déjà vue ne revient pas")
        bc.no_junk(page, f"questions 3 ({width} px)")
        check(bc.overflow(page) <= 0 and not errors, f"{L} pas de défilement horizontal, aucune erreur console" + (": " + " | ".join(errors[:3]) if errors else ""))
        ctx.close()
        ctx = bc.new_ctx(browser, color_scheme="dark", profile=prof, viewport={"width": width, "height": 900 if not phone else 844}, is_mobile=phone, has_touch=phone)
        page = ctx.new_page(); errors = []; bc.watch(page, errors); load(); page.wait_for_selector("#q-words-text", timeout=8000)
        page.locator("#q-words").evaluate("e => e.scrollIntoView({ block: 'start' })"); shot(page, f"{name}-dark-questions-mots", wait=300)
        c1 = min(page.evaluate(CONTRAST, "#q-words .qs-opt, #q-words .qs-label, #q-words .qs-desc, .qs-note-t, .qs-sug-row b, .qs-sug-row small, .qs-tag, #q-themes li"))
        (page.locator("#q-react-open").tap if phone else page.locator("#q-react-open").click)(); page.wait_for_timeout(900)
        c2 = 21
        if page.locator('#q-card[data-q="react"]').count():
            page.evaluate("""() => { const e = document.querySelector('#q-appeal'); e.value = 70; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); }"""); page.wait_for_selector("#q-reveal", timeout=3000)
            (page.locator(".qs-chip2").first.tap if phone else page.locator(".qs-chip2").first.click)(); page.wait_for_timeout(200)
            page.locator("#q-card").scroll_into_view_if_needed(); shot(page, f"{name}-dark-questions-reaction", wait=300); c2 = min(page.evaluate(CONTRAST, ".qs-chip2, .qs-appeal-marks span, #q-reveal, .qs-ad .facts-line span"))
        check(min(c1, c2) >= 4.5 and not errors, f"[questions 3, {width} px, thème sombre] textes lisibles (contraste minimal : mots {c1:.1f}, réaction {c2:.1f}), aucune erreur console")
        ctx.close()


LEVELS = ["Ça m'est égal", "Un tout petit plus", "Un petit plus", "Ça compte", "Important", "Très important", "Indispensable"]


def main():
    web = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(web / "tests"))
    import browser_check as bc
    from playwright.sync_api import sync_playwright
    bc.SHOTS.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="appart-questions-"))
    n_real = bc.real_count()
    if n_real > 0:
        sys.path.insert(0, str(web)); os.environ["AFFUT_DB"] = str(bc.REAL_DB)
        from dash import adapter
        if adapter.load()["db"]["error"]:
            n_real = 0
    db = bc.REAL_DB if n_real > 0 else tmp / "fixture.db"
    srv = bc.Server("dash.app:app", {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "dashboard.db")})
    try:
        base = f"http://127.0.0.1:{srv.port}/"
        if n_real > 0:
            label = f"base réelle, {n_real} annonces"
        else:
            import fixture
            label = f"jeu d'essai, {fixture.build(db, photos_base=base + 'static/brand/icons/')} annonces"
        print("Données :", label, flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"])
            run(browser, base, bc)
            stage2(browser, base, bc)
            stage3(browser, base, bc)
            browser.close()
    finally:
        srv.stop()
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec. Données : {label}.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
