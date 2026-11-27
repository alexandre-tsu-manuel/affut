"""Real-browser check of the custom criteria block (static/js/customview.js, docs/CUSTOMIZE.md, section 2).

Its own server on a free port, in demo mode (AFFUT_AUTH_MODE=none, localhost only: every visitor is the first owner),
built by browser_check_settings.Server: an affut.toml of its own in a temporary directory under var/, a copy of the demo
listings, a NEW dashboard database, [enrich] enabled = false (no model). A blank test page of the same origin mounts
customview.mountSettings with settingsview.makeCtx, then the whole Réglages page (its section « Critères »).
Requests that leave 127.0.0.1 are recorded and checked; the listing sites are never requested. The rate is filled by
`python -m appart criteria eval` run on the temporary installation, as the scheduler would.
Then (docs/ARCHITECTURE.md §9.3) two criteria written on the server (rows of local_criteria, as
`critlocal.sync` writes them; no folder is read by the web) listed read-only with their folder, refused in writing, and
the detail and chips of a listing for the answers number, enum and the modes like and info, with hostile data; then
two criteria written in folders (a number and an enum, no model) get a filter, a sort and a compare row in the page.
Sections run one after the other, in this order (each one needs the state the previous one left).

    cd app && uv run python ../scripts/make_demo_data.py --out ../demo      # once
    cd web && uv run python tests/browser_check_custom.py
Screenshots go to web/screenshots/custom-*.png. Exit code 1 when a check fails.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, no_junk, overflow, shot, watch  # noqa: E402
from browser_check_settings import MAP_HOSTS, OUTSIDE, Server  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
DEMO = REPO / "demo"
L = "[critères]"
FONTS = re.compile(r"^https://fonts\.(googleapis|gstatic)\.com/")
DEMO_PHOTOS = re.compile(r"^https?://([^/]*\.)?example\.invalid/")
MODEL_OFF = "Non évalué : l'enrichissement par modèle est désactivé sur cette installation"
TEST_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Critères (essai)</title>
<link rel="stylesheet" href="static/brand/tokens.css"><link rel="stylesheet" href="static/css/app.css">
<link rel="stylesheet" href="static/css/settings.css">
<script type="module">
import * as S from './static/js/settingsview.js';
import * as C from './static/js/customview.js';
const get = p => fetch(p, { credentials: 'same-origin' }).then(r => r.json());
window.__h1 = { S, C, get, changed: [],
  async block() { const [household, me] = await Promise.all([get('api/household'), get('api/me')]);
    const ctx = await S.makeCtx({ household, me, reload: async () => {} });
    ctx.listeners.add(w => window.__h1.changed.push(w));
    const root = document.getElementById('root');
    root.replaceChildren();
    const card = document.createElement('section'); card.className = 'set-card'; root.append(card);
    C.mountSettings(card, ctx); return true; },
  async page() { const [household, me] = await Promise.all([get('api/household'), get('api/me')]);
    await S.mount(document.getElementById('root'), { household, me, reload: async () => {} }); return true; } };
window.__ready = true;
</script></head><body><main id="root" class="set-page"></main></body></html>"""
# the contrast of the text of the block against its background (WCAG ratio), the lowest one and where
CONTRAST = """() => {
  const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
  const bgOf = e => { for (let n = e; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor); if (c.length >= 3 && (c.length < 4 || c[3] > .5)) return c; } return [255, 255, 255]; };
  let worst = [99, ''];
  for (const e of document.querySelectorAll('.set-crit strong, .set-crit .set-hint, .set-crit .set-warn, .set-crit .set-badge, .set-crit label, .set-crit .btn')) {
    if (!e.getClientRects().length || !e.textContent.trim()) continue;
    const a = lum(rgb(getComputedStyle(e).color)), b = lum(bgOf(e));
    const r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    if (r < worst[0]) worst = [Math.round(r * 100) / 100, e.className + ' « ' + e.textContent.trim().slice(0, 30) + ' »'];
  }
  return worst; }"""
MARKUP_ATTR = """() => [...document.querySelectorAll('*')].flatMap(e => [...e.attributes].filter(a => a.name !== 'd' && /[<>]/.test(a.value)).map(a => e.tagName + '@' + a.name)).slice(0, 3).join(' | ')"""


def context(browser, base, outside: list, **kw):
    ctx = new_ctx(browser, profile=None, **kw)
    ctx.route(MAP_HOSTS, lambda r: r.abort())
    ctx.route(base + "__h1", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=TEST_PAGE))
    ctx.on("request", lambda r: outside.append(r.url) if OUTSIDE.match(r.url) else None)
    return ctx


def open_page(ctx, base, errors):
    page = ctx.new_page()
    watch(page, errors)
    page.goto(base + "__h1")
    page.wait_for_function("window.__ready === true", timeout=10000)
    return page


def eval_cli(tmp: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("APPART_", "AFFUT_", "PYTHONPATH"))}
    env["PYTHONPATH"] = str(REPO / "app")                  # the backend of this tree, as dash/adapter.py does
    return subprocess.run([sys.executable, "-m", "appart", "--config", str(tmp / "affut.toml"), "criteria", "eval"],
                          cwd=WEB, env=env, capture_output=True, text=True, timeout=120)


def block(browser, base, outside, tmp):
    S = f"{L}[bloc]"
    errors: list = []
    ctx = context(browser, base, outside, viewport={"width": 1200, "height": 900}, color_scheme="light")
    page = open_page(ctx, base, errors)
    page.evaluate("window.__h1.block()")
    page.wait_for_selector(".set-crit h3")
    check(page.locator("text=Aucun critère personnalisé").count() == 1, f"{S} base neuve : aucun critère")
    check(page.locator(".set-crit > .set-warn").count() == 1, f"{S} modèle désactivé : averti en tête du bloc")

    # add: a phrase that a rule computes -> the proposal, accepted; trial at once; saved
    page.click("button:text-is('Ajouter un critère')")
    page.fill("textarea[name=phrase]", "Le logement est au rez-de-chaussée")
    page.wait_for_selector(".cc-suggest:not([hidden])")
    check("Ce critère peut être calculé sans modèle" in page.inner_text(".cc-suggest"), f"{S} proposition d'une méthode sans modèle")
    page.click("button:text-is('Utiliser cette méthode')")
    check(page.input_value("select[name=method]") == "field", f"{S} méthode « donnée de l'annonce » retenue")
    page.fill("input[name=label]", "Rez-de-chaussée")
    check(page.locator("button:text-is('Enregistrer')").is_enabled(), f"{S} « Enregistrer » disponible sans essai")
    page.click("button:text-is('Tester sur 5 annonces')")
    page.wait_for_selector(".cc-results li", timeout=8000)
    n = page.locator(".cc-results li").count()
    answers = page.locator(".cc-results li .set-badge").all_inner_texts()
    check(1 <= n <= 5 and any(a in ("oui", "non") for a in answers), f"{S} essai sur 5 annonces au plus, réponses lisibles ({n} : {answers})")
    shot(page, "custom-trial")
    page.click("button:text-is('Enregistrer')")
    page.wait_for_selector("li[data-id=x_rez_de_chaussee]")
    # the row is drawn first, its status a moment later (customview.js: after the list is read again)
    try:
        page.wait_for_function("() => { const m = document.querySelector('li[data-id=x_rez_de_chaussee] > .set-status'); return m && m.textContent.trim(); }", timeout=5000)
    except Exception:  # noqa: BLE001 (the check below says what was there)
        pass
    st = page.inner_text("li[data-id=x_rez_de_chaussee] > .set-status")
    check("Enregistré" in st, f"{S} critère enregistré ({st})")
    check("custom" in page.evaluate("window.__h1.changed"), f"{S} la page est prévenue (ctx.changed)")

    # the rate, after a pass of `criteria eval` (what the scheduler runs)
    r = eval_cli(tmp)
    check(r.returncode == 0, f"{S} python -m appart criteria eval sur l'installation d'essai ({r.stdout.strip()[-80:]}{r.stderr.strip()[-200:]})")

    # a criterion read by the model, without a model: said in the form, at the trial and in the list
    page.click("button:text-is('Ajouter un critère')")
    page.fill("textarea[name=phrase]", "Le logement n'a pas de vis-à-vis proche")
    page.fill("input[name=label]", "Pas de vis-à-vis")
    check(MODEL_OFF in page.inner_text("form.set-card"), f"{S} formulaire : « Non évalué : l'enrichissement… » sans modèle")
    page.click("button:text-is('Tester sur 5 annonces')")
    page.wait_for_selector(".cc-results .set-warn")
    check(MODEL_OFF in page.inner_text(".cc-results"), f"{S} essai sans modèle : non évalué, rien d'appelé")
    page.click("button:text-is('Enregistrer')")
    page.wait_for_selector("li[data-id=x_pas_de_vis_a_vis]")
    warn = page.inner_text("li[data-id=x_pas_de_vis_a_vis] .set-warn")
    check(MODEL_OFF in warn and "ne compte pas dans les notes" in warn, f"{S} liste : note « non évalué » du critère lu par le modèle")
    rate = page.inner_text("li[data-id=x_rez_de_chaussee] .cc-rate")
    check(re.match(r"^\d+ annonces? évaluées? sur \d+, dont \d+ avec une réponse", rate) and not rate.startswith("0 "),
          f"{S} taux affiché ({rate})")

    # a refusal of the server, next to its field or under the form
    page.click("button:text-is('Ajouter un critère')")
    page.fill("textarea[name=phrase]", "Une école à moins de 10 minutes")
    page.click("form.set-card summary")
    page.select_option("select[name=method]", "poi")
    page.fill("textarea[name=spec]", '{"category": "school", "max_walk_min": 10}')
    page.click("button:text-is('Enregistrer')")
    page.wait_for_function("() => [...document.querySelectorAll('form.set-card .set-err, form.set-card > .set-status')].some(e => !e.hidden && /école/.test(e.textContent))", timeout=5000)
    check(True, f"{S} refus 422 (école) affiché en clair")
    page.click("button:text-is('Annuler')")

    # disable / enable
    page.click("li[data-id=x_rez_de_chaussee] button:text-is('Désactiver')")
    page.wait_for_selector("li[data-id=x_rez_de_chaussee] button:text-is('Activer')")
    check("désactivé" in page.inner_text("li[data-id=x_rez_de_chaussee]"), f"{S} critère désactivé")
    page.click("li[data-id=x_rez_de_chaussee] button:text-is('Activer')")
    page.wait_for_selector("li[data-id=x_rez_de_chaussee] button:text-is('Désactiver')")

    # a hostile trial answer (title and evidence quoting markup): shown as text, nothing run
    hostile = {"version": "v", "state": "done", "job": None, "results": [
        {"key": "fake:1", "title": '<img src=x onerror="window.__pwn=1">Studio', "value": "yes", "score": None,
         "confidence": .9, "evidence": '<b onmouseover="window.__pwn=2">calme</b>" title="x', "note": 1, "state": "done"}]}
    page.route(base + "api/household/criteria/custom/test", lambda rt: rt.fulfill(
        status=200, content_type="application/json", body=json.dumps(hostile)))
    page.click("button:text-is('Ajouter un critère')")
    page.fill("textarea[name=phrase]", "Le logement est calme")
    page.click("button:text-is('Tester sur 5 annonces')")
    page.wait_for_selector(".cc-results li")
    tags = page.evaluate("document.querySelectorAll('.cc-results img, .cc-results b').length")
    text = page.inner_text(".cc-results")
    check(tags == 0 and "<img" in text and "<b onmouseover" in text, f"{S} réponse hostile affichée en texte, aucune balise créée")
    page.unroute(base + "api/household/criteria/custom/test")
    page.click("button:text-is('Annuler')")

    # chips and detail of a listing (the page's own calls) with hostile data, and a criterion not evaluated
    res = page.evaluate("""() => { const { C } = window.__h1;
      const l = { custom: { x_calme: 1 }, custom_detail: { x_calme: { evidence: '<script>window.__pwn=3</script>rue calme "x' } } };
      const result = { lines: [{ key: 'x_calme', label: 'Calme<img src=x>', raw: 'oui', unknown: false }],
        subs: { x_calme: { sub: 1, raw: 'oui', custom: true, label: 'Calme<img src=x>' }, cost: { sub: 1 } },
        unrated: [{ key: 'x_vue', label: 'Vue <b>dégagée</b>' }] };
      const d = C.detail(l, result), c = C.chips(l, result);
      document.getElementById('root').append(d, c);
      return { kids: d.querySelectorAll('*').length + c.querySelectorAll('*').length - c.children.length, title: d.firstChild.title,
        dim: [...d.querySelectorAll('.dim')].map(p => p.textContent), chip: c.textContent,
        none: C.chips(l, { subs: { cost: { sub: 1 } } }) === null && C.detail(l, { lines: [], subs: {}, unrated: [] }) === null }; }""")
    check(res["kids"] == 2, f"{S} detail et pastilles : aucune balise venue des données ({res['kids']} éléments)")
    check(res["title"] == "« window.__pwn=3 rue calme \"x »", f"{S} preuve au survol sans balise ({res['title']})")
    check(res["dim"] == ["Vue <b>dégagée</b> : non évalué"], f"{S} note grise « non évalué » ({res['dim']})")
    check(res["chip"] == "✓ calme<img src=x>" and res["none"], f"{S} pastille « ✓ label » ; rien sans critère personnalisé")
    check(page.evaluate("window.__pwn") is None, f"{S} aucun script des données exécuté")
    bad = page.evaluate(MARKUP_ATTR)
    check(not bad, f"{S} aucun attribut ne contient de balise ({bad})")
    worst = page.evaluate(CONTRAST)
    check(worst[0] >= 4.5, f"{S} thème clair lisible (contraste le plus faible {worst[0]} : {worst[1]})")
    no_junk(page, S)
    shot(page, "custom-light")
    unexpected = [e for e in errors if "422" not in e]
    check(not unexpected, f"{S} aucune erreur de console hors le 422 attendu ({unexpected[:3]})")
    ctx.close()


def phone_dark(browser, base, outside):
    S = f"{L}[téléphone sombre]"
    errors: list = []
    ctx = context(browser, base, outside, viewport={"width": 375, "height": 760}, color_scheme="dark", is_mobile=True,
                  has_touch=True, device_scale_factor=2, user_agent=bc.PHONE_UA)
    page = open_page(ctx, base, errors)
    page.evaluate("window.__h1.page()")
    page.wait_for_selector(".set-custom .set-crit li[data-id=x_pas_de_vis_a_vis]", timeout=10000)
    page.locator(".set-custom").scroll_into_view_if_needed()
    check(page.locator(".set-custom li[data-id]").count() == 2, f"{S} page Réglages : le bloc liste les deux critères")
    bg = page.evaluate("getComputedStyle(document.querySelector('.set-card')).backgroundColor")
    check(sum(int(x) for x in re.findall(r"\d+", bg)[:3]) < 200, f"{S} cartes en thème sombre ({bg})")
    page.click(".set-custom button:text-is('Ajouter un critère')")
    page.wait_for_selector(".set-custom form.set-card")
    check(overflow(page) <= 0, f"{S} aucun débordement horizontal à 375 px")
    out = page.evaluate("""() => [...document.querySelectorAll('.set-custom input, .set-custom select, .set-custom textarea, .set-custom button')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.right > innerWidth + 1; }).length""")
    check(out == 0, f"{S} aucun champ ni bouton du bloc hors de l'écran ({out})")
    worst = page.evaluate(CONTRAST)
    check(worst[0] >= 4.5, f"{S} thème sombre lisible (contraste le plus faible {worst[0]} : {worst[1]})")
    no_junk(page, S)
    page.locator(".set-custom").screenshot(path=str(bc.SHOTS / "custom-phone-dark.png"))
    check(not errors, f"{S} aucune erreur de console ({errors[:3]})")
    ctx.close()


HOSTILE = '<img src=x onerror="window.__pwn=4">'
DISK = [
    ("x_piece_bureau", "piece_bureau", {"schema": 1, "label": f"Une pièce bureau {HOSTILE}", "group": "Logement",
     "description": f"Une pièce fermée où travailler {HOSTILE}", "answer": "tri", "polarity": "good", "mode": "like",
     "state": "active", "ask": [{"id": "bureau_cite", "analyzer": "text", "answer": "tri",
                                 "question": f"L'annonce décrit une pièce bureau {HOSTILE}"}],
     "value": {"module": "evaluate.py"}}),
    ("x_sejour", "sejour", {"schema": 1, "label": "Grand séjour", "group": "Logement", "answer": "number", "unit": "m²",
     "curve": {"zero": 18, "full": 30, "unknown": 0.4}, "polarity": "good", "mode": "weight", "weight": 4,
     "state": "active", "ask": [{"id": "surface_sejour", "analyzer": "plan", "answer": "number",
                                 "question": "Quelle est la surface du séjour ?"}],
     "value": {"module": "evaluate.py"}}),          # a module: available without the model (enrich is off here)
]


def add_disk(tmp: Path):
    """The rows `critlocal.sync` would write for two folders of <criteria_dir> (the web never reads the folders)."""
    conn = sqlite3.connect(tmp / "dashboard.db")
    with conn:
        for i, (cid, slug, d) in enumerate(DISK):
            conn.execute("INSERT INTO local_criteria(id, slug, version, state, position, def, source_hash, error, "
                         "synced_at) VALUES (?, ?, ?, 'active', ?, ?, 'h', NULL, '2026-11-26T10:00:00Z')",
                         (cid, slug, f"v-{slug}", 10 + i, json.dumps(d)))
    conn.close()


def disk(browser, base, outside, tmp):
    S = f"{L}[serveur]"
    errors: list = []
    add_disk(tmp)
    ctx = context(browser, base, outside, viewport={"width": 1200, "height": 900}, color_scheme="light")
    page = open_page(ctx, base, errors)
    page.evaluate("window.__h1.block()")
    page.wait_for_selector("li[data-id=x_piece_bureau]")
    li = "li[data-id=x_piece_bureau]"
    text = page.inner_text(li)
    check("défini sur le serveur" in text, f"{S} « défini sur le serveur » sur le critère du disque")
    folder = page.inner_text(f"{li} .cc-path code")
    # shortened: the last two parts of the folder, never the server's absolute (here temporary) path
    check(folder == "…/criteria/piece_bureau/" and tmp.as_posix() not in page.inner_text(li), f"{S} son dossier affiché, raccourci ({folder})")
    check(page.locator(f"{li} button").count() == 0 and page.locator("li[data-id=x_sejour] button").count() == 0,
          f"{S} lecture seule : aucun bouton sur les critères du serveur")
    check(page.locator("li[data-id=x_rez_de_chaussee] button:text-is('Modifier')").count() == 1,
          f"{S} les critères de la page gardent leurs boutons")
    check("Une pièce bureau <img" in text and page.locator(f"{li} .cc-asks").count() == 1
          and "pièce bureau <img" in page.inner_text(f"{li} .cc-asks"),
          f"{S} libellé et question hostiles affichés en texte")
    check(page.evaluate("document.querySelectorAll('.set-crit img').length") == 0, f"{S} aucune balise venue des données")
    check("m²" in page.inner_text("li[data-id=x_sejour]"), f"{S} réponse nombre : son unité dite")
    got = page.evaluate("""async () => { const h = { 'Content-Type': 'application/json', 'If-Match': '"999"' };
      const u = 'api/household/criteria/custom/x_piece_bureau';
      const put = await fetch(u, { method: 'PUT', headers: h, body: '{"label": "x"}', credentials: 'same-origin' });
      const del = await fetch(u, { method: 'DELETE', headers: h, credentials: 'same-origin' });
      const tr = await fetch('api/household/criteria/custom/test', { method: 'POST', headers: h, credentials: 'same-origin',
        body: JSON.stringify({ id: 'x_piece_bureau', label: 'x', phrase: 'x', answer: 'tri', polarity: 'good', method: 'model', spec: {} }) });
      return [put.status, await put.json(), del.status, tr.status]; }""")
    check(got[0] == 409 and got[1] == {"detail": "disk_criterion", "path": str(tmp / "criteria" / "piece_bureau")}
          and got[2] == 409 and got[3] == 409, f"{S} PUT, DELETE et essai refusés : 409 disk_criterion ({got[:3]})")

    # detail and chips of a listing: number, like, an info enum (the real scoring of the page, hostile evidence)
    res = page.evaluate("""async () => { const { C, get } = window.__h1;
      const sc = await import('./static/js/scoring.js');
      const hh = await get('api/household');
      // the registry fields of a disk criterion (mode, unit, curve, asks) as the Réglages list serves them, for a
      // registry that does not carry them yet
      const listed = Object.fromEntries((await get('api/household/criteria/custom')).criteria.map(e => [e.id, e.custom]));
      // [enrich] is off here, so the server marks these model-read criteria unavailable: the detail is checked as an
      // installation with a model shows it
      for (const c of hh.criteria) if (listed[c.id]) { c.custom = { ...listed[c.id], ...(c.custom || {}) }; c.available = true; }
      hh.criteria.push({ id: 'x_sol', label: 'Sol <b>x</b>', group: 'Logement', kind: 'custom', enabled: true, available: true,
        weight: null, custom: { answer: 'enum', mode: 'info', origin: 'disk', values: { parquet: 1, carrelage: 0.4 } } });
      const saved = sc.clone(sc.DEFAULTS); saved.likes = { ...(saved.likes || {}), x_piece_bureau: 9 };
      const s = sc.effective(saved, hh);
      const l = { key: 'fake:k', rent_cc: 900, surface: 70, rooms: 3, custom: { x_sejour: { n: 31 }, x_piece_bureau: 1, x_sol: { c: 'parquet' } },
        custom_detail: { x_sejour: { evidence: 'séjour de 31 m² <script>window.__pwn=5</script>', origin: 'disk',
          answers: [{ id: 'surface_sejour', analyzer: 'plan', known: true, value: 31, evidence: 'séjour de 31 m² <script>window.__pwn=5</script>' }] },
          x_piece_bureau: { evidence: '', origin: 'disk', answers: [{ id: 'bureau_cite', analyzer: 'text', known: true, value: 'yes', evidence: '<img src=x onerror="window.__pwn=6">un bureau' }] } } };
      const r = sc.score(l, s);
      const d = C.detail(l, r, hh), c = C.chips(l, r);
      const root = document.getElementById('root'); root.append(d, c);
      return { ps: [...d.querySelectorAll(':scope > p')].map(p => p.textContent), answers: [...d.querySelectorAll('.cc-answers li')].map(x => x.textContent),
        chips: [...c.children].map(x => x.textContent), tags: d.querySelectorAll('img, script, b').length + c.querySelectorAll('img, script, b').length,
        title: d.querySelector('p').title, likes: r.likes.filter(x => x.key === 'x_piece_bureau').map(x => x.points),
        inSum: r.lines.some(x => x.key === 'x_sol') }; }""")
    check(any(p.startswith("Grand séjour : 31 m²") for p in res["ps"]) and any("(+9 points)" in p for p in res["ps"])
          and any(p.startswith("Sol <b>x</b> : parquet (pour information)") for p in res["ps"]),
          f"{S} détail : une ligne par critère, nombre, points, information ({res['ps']})")
    check(any(a.startswith("Quelle est la surface du séjour ? : 31") for a in res["answers"])
          and any("<img" in a for a in res["answers"]), f"{S} détail : la réponse de chaque question ({res['answers']})")
    check(res["likes"] == [9] and not res["inSum"], f"{S} like : +9 points ; info hors de la note")
    check(res["tags"] == 0 and "<script>" not in res["title"], f"{S} détail et pastilles : aucune balise ({res['tags']}, {res['title']})")
    check(page.evaluate("window.__pwn") is None, f"{S} aucun script des données exécuté")
    bad = page.evaluate(MARKUP_ATTR)
    check(not bad, f"{S} aucun attribut ne contient de balise ({bad})")
    worst = page.evaluate(CONTRAST)
    check(worst[0] >= 4.5, f"{S} lisible (contraste le plus faible {worst[0]} : {worst[1]})")
    no_junk(page, S)
    shot(page, "custom-disk")
    unexpected = [e for e in errors if "409" not in e]
    check(not unexpected, f"{S} aucune erreur de console hors les 409 attendus ({unexpected[:3]})")
    ctx.close()


FOLDERS = {
    "pieces": """schema = 1
label = 'Pièces "n" & co'
description = "Le nombre de pièces, lu dans l'annonce."
group = "Logement"
answer = "number"
unit = "pièces"
polarity = "good"
mode = "weight"
weight = 3
state = "active"

[curve]
zero = 2
full = 5
unknown = 0.4

[[ask]]
id = "pieces"
analyzer = "field"
path = "rooms"
""",
    "type_bien": """schema = 1
label = "Type de bien"
description = "Appartement ou maison."
group = "Logement"
answer = "enum"
polarity = "good"
mode = "info"
state = "active"

[values]
flat = 0.5
house = 1.0

[[ask]]
id = "type"
analyzer = "field"
path = "property_type"
answer = "enum"
choices = ["flat", "house"]
""",
}


def wiring(browser, base, outside, tmp):
    """Server criteria wired into the page: a number and an enum criterion written on disk, computed without
    a model by `criteria eval` (which syncs the folders first), get a filter (range, multi), a sort and a compare row
    in the real page."""
    S = f"{L}[page]"
    errors: list = []
    for slug, text in FOLDERS.items():
        (tmp / "criteria" / slug).mkdir(parents=True, exist_ok=True)
        (tmp / "criteria" / slug / "criterion.toml").write_text(text, encoding="utf-8")
        for f in (tmp / "criteria", tmp / "criteria" / slug, tmp / "criteria" / slug / "criterion.toml"):
            f.chmod(0o644 if f.is_file() else 0o755)       # critlocal refuses what the group may write
    r = eval_cli(tmp)
    check(r.returncode == 0, f"{S} criteria eval : dossiers lus et critères calculés ({r.stdout.strip()[-120:]}{r.stderr.strip()[-200:]})")
    # the server reads the household (its active criteria) at most every 5 s (adapter.READ_TTL_S): a list built in that
    # window still lacks the new criteria, so wait until api/listings carries them, as a page reload would see them
    for _ in range(40):
        with urllib.request.urlopen(base + "api/listings?v=4", timeout=10) as r:
            if b"x_pieces" in r.read():
                break
        time.sleep(0.5)
    mine: list = []
    ctx = context(browser, base, mine, viewport={"width": 1280, "height": 900}, color_scheme="light")
    ctx.route(FONTS, lambda rt: rt.fulfill(status=200, content_type="text/css", body=""))   # no web font fetched
    page = ctx.new_page()
    watch(page, errors)
    page.goto(base)
    bc.wait_cards(page)
    try:                                                   # a new household: the setup opens itself, put off
        page.wait_for_selector(".setup-later", state="visible", timeout=5000)
        page.click(".setup-later"); page.wait_for_timeout(500)
    except PWTimeout:
        pass
    got = page.evaluate("""() => { const gs = [...window.__appart.S.byKey.values()];
      return { n: gs.length, num: gs.filter(g => g.l.custom && g.l.custom.x_pieces && typeof g.l.custom.x_pieces.n === 'number').length,
        en: gs.filter(g => g.l.custom && g.l.custom.x_type_bien && g.l.custom.x_type_bien.c).length }; }""")
    check(got["num"] > 0 and got["en"] > 0, f"{S} les annonces portent les deux critères ({got})")
    page.locator("#filters-toggle").click(); page.wait_for_timeout(500)
    if page.locator("#fg-logement[open]").count() == 0:
        page.click("#fg-logement > summary"); page.wait_for_timeout(300)
    page.locator("#fx-x_pieces").scroll_into_view_if_needed()
    check(page.locator("#fx-x_pieces-rmin").count() == 1 and page.locator("#fx-x_pieces-nmax").count() == 1
          and "pièces" in page.inner_text("#fx-x_pieces"), f"{S} nombre : curseurs et champs min/max, unité dite")
    check(page.locator("#fx-x_pieces-unknown").count() == 1, f"{S} nombre : « inconnu ou non évalué » à côté")
    labels = page.locator("#fx-x_type_bien label").all_inner_texts()
    check(page.locator("#fx-x_type_bien input[type=checkbox]").count() == 3 and any("inconnu" in t for t in labels),
          f"{S} liste : une case par valeur et « inconnu » ({labels})")
    check(page.inner_text("#fx-x_pieces .f-label") == 'Pièces "n" & co', f"{S} libellé avec guillemets et & affiché tel quel")
    # the number field: at least 4 rooms
    page.fill("#fx-x_pieces-nmin", "4"); page.press("#fx-x_pieces-nmin", "Tab"); page.wait_for_timeout(500)
    rooms = page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => window.__appart.S.byKey.get(c.dataset.key).l.custom.x_pieces?.n ?? null)")
    chips = page.locator("#active-filters .fchip span").all_inner_texts()
    check(rooms and all(x is not None and x >= 4 for x in rooms) and any(c.startswith('Pièces "n" & co') and "4" in c for c in chips),
          f"{S} filtre « au moins 4 pièces » : {len(rooms)} cartes conformes ({chips})")
    check(page.input_value("#fx-x_pieces-rmin") == "4", f"{S} le curseur suit le champ ({page.input_value('#fx-x_pieces-rmin')})")
    page.fill("#fx-x_pieces-nmin", ""); page.press("#fx-x_pieces-nmin", "Tab"); page.wait_for_timeout(400)
    check(page.locator("#active-filters .fchip").count() == 0, f"{S} champ vidé : plus de filtre")
    # the enum: houses only
    page.locator("#fx-x_type_bien-house").check(); page.wait_for_timeout(500)
    kinds = page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => window.__appart.S.byKey.get(c.dataset.key).l.custom.x_type_bien?.c ?? null)")
    check(kinds and set(kinds) == {"house"}, f"{S} filtre « house » : {len(kinds)} cartes, toutes des maisons")
    page.locator("#fx-x_type_bien-house").uncheck(); page.wait_for_timeout(400)
    check(page.locator("#active-filters .fchip").count() == 0, f"{S} case décochée : plus de filtre")
    bad = page.evaluate(MARKUP_ATTR)
    check(not bad, f"{S} aucun attribut ne contient de balise ({bad})")
    shot(page, "custom-filters")
    page.locator("#fsheet-close").click(); page.wait_for_timeout(400)
    # the sort on the criterion's note
    opts = page.evaluate("[...document.querySelectorAll('#sort-key-list [data-value]')].map(o => o.dataset.value)")
    check("c:x_pieces" in opts and "c:x_type_bien" in opts, f"{S} tri : les deux critères proposés")
    bc.pick(page, "#sort-key", "c:x_pieces"); page.wait_for_timeout(500)
    ns = page.evaluate("[...document.querySelectorAll('#cards .card')].slice(0, 30).map(c => window.__appart.S.byKey.get(c.dataset.key).l.custom.x_pieces?.n ?? -1)")
    check(ns == sorted(ns, reverse=True) and ns[0] == 5 and 4 in ns, f"{S} tri par pièces, décroissant ({ns[::5]})")
    # the comparison: one row each, the value and its evidence as text
    codes = page.evaluate("[...document.querySelectorAll('#cards .card')].slice(0, 2).map(c => window.__appart.S.byKey.get(c.dataset.key).code)")
    page.goto(base + "#comparer=" + ",".join(codes)); page.wait_for_selector('tr[data-row="x_pieces"]', timeout=15000); page.wait_for_timeout(500)
    cells = page.evaluate("""r => [...document.querySelectorAll(`tr[data-row="${r}"] td`)].map(td => td.innerText.trim().replace(/\\s+/g, ' '))""", "x_pieces")
    kinds = page.evaluate("""r => [...document.querySelectorAll(`tr[data-row="${r}"] td`)].map(td => td.innerText.trim().replace(/\\s+/g, ' '))""", "x_type_bien")
    head = page.inner_text('tr[data-row="x_pieces"] th')
    check(len(cells) == 2 and all(c.startswith("5 pièces") for c in cells) and all("rooms = 5" in c for c in cells),
          f"{S} comparaison : ligne « {head.strip()} », valeur et preuve ({cells})")
    check(len(kinds) == 2 and all(k.split(" ")[0] in ("flat", "house") for k in kinds), f"{S} comparaison : ligne du type de bien ({kinds})")
    bad = page.evaluate(MARKUP_ATTR)
    check(not bad, f"{S} comparaison : aucun attribut ne contient de balise ({bad})")
    shot(page, "custom-compare")
    check(not errors, f"{S} aucune erreur de console ({errors[:3]})")
    ctx.close()
    # the demo's photos are on a fictitious host that new_ctx answers itself (a blank image, nothing leaves)
    outside.extend(u for u in mine if not FONTS.match(u) and not DEMO_PHOTOS.match(u))


def main():
    if not (DEMO / "var" / "appart.db").is_file() or not (DEMO / "data" / "communes_all.json").is_file():
        sys.exit("demo data missing: cd app && uv run python ../scripts/make_demo_data.py --out ../demo")
    bc.SHOTS.mkdir(exist_ok=True)
    (REPO / "var").mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="affut-custom-", dir=REPO / "var"))
    srv = Server(tmp)
    base = f"http://127.0.0.1:{srv.port}/"
    outside: list = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                block(browser, base, outside, tmp)
                phone_dark(browser, base, outside)
                disk(browser, base, outside, tmp)
                wiring(browser, base, outside, tmp)
            finally:
                browser.close()
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    others = sorted({u for u in outside if not MAP_HOSTS.match(u)})
    check(not others, f"{L} aucune requête hors du serveur local ({others[:3]})")
    check(not any(bc.BLOCKED.match(u) for u in outside), f"{L} aucune requête vers un site d'annonces")
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
