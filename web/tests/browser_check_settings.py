"""Real-browser check of the Réglages page and of the first-run wizard (static/js/settingsview.js, setupview.js).

Its own server on a free port, in demo mode (AFFUT_AUTH_MODE=none, localhost only: every visitor is the first owner),
with an affut.toml of its own in a temporary directory under var/: a copy of the demo listings (scripts/make_demo_data.py,
demo/var/appart.db), the demo region files (demo/data) and a NEW dashboard database (a household never set up). Never the
live installation. The page's entry point is not needed: a blank test page of the same origin (answered by the browser
itself) loads the brand's stylesheets and imports the two modules.
The browser contexts come from the suite's helper (browser_check.new_ctx): the listing sites are never requested; the
map library and tiles are blocked too, and every request that leaves 127.0.0.1 is recorded.

    cd app && uv run python ../scripts/make_demo_data.py --out ../demo      # once
    cd web && uv run python tests/browser_check_settings.py
Screenshots go to web/screenshots/settings-*.png. Exit code 1 when a check fails.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, no_junk, overflow, shot, watch  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
DEMO = REPO / "demo"
L = "[réglages]"
OUTSIDE = re.compile(r"^https?://(?!127\.0\.0\.1[:/])")
MAP_HOSTS = re.compile(r"^https?://([^/]*\.)?(cdnjs\.cloudflare\.com|openfreemap\.org|tiles\.openfreemap\.org)(/|$)")
# the page's web fonts (index.html), loaded by the real page only (in_app), never by the bare settings test page
FONT_HOSTS = re.compile(r"^https://fonts\.(googleapis|gstatic)\.com/")
TEST_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Réglages (essai)</title>
<link rel="stylesheet" href="static/brand/tokens.css"><link rel="stylesheet" href="static/css/app.css">
<script type="module">
import * as S from './static/js/settingsview.js';
import * as W from './static/js/setupview.js';
const get = p => fetch(p, { credentials: 'same-origin' }).then(r => r.json());
window.__lotg = { S, W, get,
  async settings() { const [household, me] = await Promise.all([get('api/household'), get('api/me')]); window.__reloads = 0;
    return S.mount(document.getElementById('root'), { household, me, reload: async () => { window.__reloads += 1; } }); },
  async wizard() { const [household, me] = await Promise.all([get('api/household'), get('api/me')]); window.__closed = null;
    const open = W.shouldOpen(household, me);
    await W.mount(document.getElementById('root'), { household, me, reload: async () => {}, close: why => { window.__closed = why; } });
    return open; } };
window.__ready = true;
</script></head><body><main id="root"></main></body></html>"""
BAD_ATTR = """() => [...document.querySelectorAll('[title], [aria-label], [placeholder]')].flatMap(e => ['title', 'aria-label', 'placeholder'].map(a => e.getAttribute(a)).filter(v => v && /<|&lt;/.test(v))).slice(0, 3).join(' | ')"""
ERR_AT = "p => { const b = document.querySelector(`[data-path=\"${p}\"] > .set-err`); return b && !b.hidden ? b.textContent : ''; }"


# The close button of the sheet (« Fermer ») and the section menu, once the menu is stuck at the top of the sheet:
# their boxes must not overlap (the button used to cover the last links of the menu). Scrolls to « État » first.
NAV_CLEAR = """async () => { const nav = document.querySelector('.set-nav'), close = [...document.querySelectorAll('.sheet-close')].find(b => b.getClientRects().length);
  if (!nav || !close) return 'menu or close button missing';
  document.querySelector('#set-etat').scrollIntoView({ block: 'start' }); await new Promise(r => setTimeout(r, 400));
  const a = nav.getBoundingClientRect(), b = close.getBoundingClientRect();
  const hit = a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  return hit ? `menu ${Math.round(a.left)}-${Math.round(a.right)} x ${Math.round(a.top)}-${Math.round(a.bottom)}, bouton ${Math.round(b.left)}-${Math.round(b.right)} x ${Math.round(b.top)}-${Math.round(b.bottom)}` : ''; }"""


def config(tmp: Path, port: int) -> Path:
    (tmp / "var").mkdir(parents=True, exist_ok=True)
    shutil.copy(DEMO / "var" / "appart.db", tmp / "appart.db")
    text = (f'schema = 1\n[server]\npublic_url = "http://127.0.0.1:{port}/"\nhost = "127.0.0.1"\nport = {port}\n'
            f'[paths]\nvar_dir = "{(tmp / "var").as_posix()}"\ndata_dir = "{(DEMO / "data").as_posix()}"\n'
            f'db = "{(tmp / "appart.db").as_posix()}"\ndashboard_db = "{(tmp / "dashboard.db").as_posix()}"\n'
            # the demo's pictures (read only here: nothing is captured by these checks)
            f'captures_dir = "{(DEMO / "var" / "captures").as_posix()}"\n'
            '[routing]\nenabled = false\n[journeys]\nenabled = false\n[enrich]\nenabled = false\n')
    p = tmp / "affut.toml"
    p.write_text(text, encoding="utf-8")
    return p


class Server:
    def __init__(self, tmp: Path):
        self.port = bc.free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("APPART_", "AFFUT_"))}
        env.update(AFFUT_CONFIG=str(config(tmp, self.port)), AFFUT_AUTH_MODE="none",
                   AFFUT_SECRET_KEY=secrets.token_urlsafe(48), AFFUT_SERVICE_TOKEN="afs_" + secrets.token_urlsafe(32))
        self.log = open(tmp / "server.log", "w")
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "dash.app:app", "--host", "127.0.0.1", "--port",
                                      str(self.port), "--log-level", "warning"], cwd=WEB, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/me", timeout=1)
                return
            except Exception:                                # noqa: BLE001
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("server did not start: " + (tmp / "server.log").read_text()[-2000:])

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()


def context(browser, base, outside: list, **kw):
    ctx = new_ctx(browser, profile=None, **kw)
    ctx.route(MAP_HOSTS, lambda r: r.abort())
    ctx.route(base + "__lotg", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=TEST_PAGE))
    ctx.on("request", lambda r: outside.append(r.url) if OUTSIDE.match(r.url) else None)
    return ctx


def open_page(ctx, base, errors):
    page = ctx.new_page()
    watch(page, errors)
    page.goto(base + "__lotg")
    page.wait_for_function("window.__ready === true", timeout=10000)
    return page


def get(page, path):
    return page.evaluate("p => window.__lotg.get(p)", path)


def wizard(browser, base, outside):
    S = f"{L}[assistant]"
    errors: list = []
    ctx = context(browser, base, outside, viewport={"width": 1200, "height": 900}, color_scheme="light")
    page = open_page(ctx, base, errors)
    h = get(page, "api/household")
    check(h["setup"]["done"] is False and h["destinations"] == [], f"{S} base neuve : setup.done faux, aucune destination")
    opened = page.evaluate("window.__lotg.wizard()")
    check(opened is True, f"{S} shouldOpen() vrai pour le propriétaire d'un foyer non réglé")
    # the wizard opens on the conversation with the assistant; the form steps are one link away
    page.wait_for_selector(".setup-chat .as-chat")
    check(page.locator(".setup-chat .as-title").inner_text() == "Parlez à votre assistant"
          and page.locator(".setup-later").is_visible(), f"{S} ouvre sur « Parlez à votre assistant », « plus tard » visible")
    page.locator(".setup-chat .as-fallback button", has_text="Je préfère remplir les réglages moi-même").click()
    page.wait_for_selector("[data-step=foyer]")
    check(page.locator(".setup-chat").count() == 0 and page.locator(".setup-later").is_visible(),
          f"{S} le lien « Je préfère remplir les réglages moi-même » mène aux étapes du formulaire")
    shot(page, "settings-wizard-1")
    page.fill("[data-step=foyer] input[name=name]", "Foyer d'essai")
    page.click("button:text-is('Suivant')")
    page.wait_for_selector("[data-step=zone]")
    page.select_option("select[name=zone_kind]", "departments")
    page.check("[data-step=zone] .set-chips input[value='92']")
    page.fill("input[name=rent_max]", "abc")
    page.click("button:text-is('Suivant')")
    page.wait_for_timeout(200)
    msg = page.evaluate(ERR_AT, "budget.rent_max")
    check(msg == "Un nombre est attendu." and page.locator("[data-step=zone]").count() == 1,
          f"{S} loyer « abc » : message à côté du champ, l'étape reste affichée ({msg!r})")
    page.fill("input[name=rent_max]", "1 600")
    page.fill("input[name=surface_min]", "50")
    page.fill("input[name=rooms_min]", "2")
    shot(page, "settings-wizard-2")
    page.click("button:text-is('Suivant')")
    page.wait_for_selector("[data-step=destinations]")
    s = get(page, "api/household/settings")["settings"]
    check(s["name"] == "Foyer d'essai" and s["search"]["zone"] == {"kind": "departments", "codes": ["92"]}
          and s["budget"]["rent_max"] == 1600 and s["setup"]["done"] is False,
          f"{S} étapes 1 et 2 enregistrées à chaque « Suivant » (nom, zone, budget), setup.done encore faux")
    q = page.locator("[data-step=destinations] .set-search input")
    q.fill("défense")
    page.wait_for_selector("[data-step=destinations] .set-place", timeout=5000)
    first = page.locator("[data-step=destinations] .set-place").first.inner_text()
    page.locator("[data-step=destinations] .set-place").first.click()
    lat = page.input_value("[data-step=destinations] input[name=lat]")
    check("La Défense" in first and lat.startswith("48,"), f"{S} recherche hors ligne « défense » : {first.splitlines()[0]!r}, latitude {lat}")
    page.fill("[data-step=destinations] input[name=label]", "Travail")
    page.select_option("[data-step=destinations] select[name=mode]", "transit")
    page.fill("[data-step=destinations] input[name=max_minutes]", "45")
    page.click("text=Ajouter la destination")
    page.wait_for_function("() => [...document.querySelectorAll('[data-step=destinations] .set-list li')].some(li => li.textContent.includes('Travail'))", timeout=5000)
    h = get(page, "api/household")
    check([d["label"] for d in h["destinations"]] == ["Travail"] and h["destinations"][0]["max_minutes"] == 45,
          f"{S} destination « Travail » créée depuis l'assistant")
    page.click("button:text-is('Suivant')")
    page.wait_for_selector("[data-step=criteres]")
    page.check("[data-step=criteres] input[value=parking]")
    page.click("button:text-is('Suivant')")
    page.wait_for_selector("[data-step=recap]")
    recap = page.locator(".setup-sum").inner_text()
    check("Foyer d'essai" in recap and "départements 92" in recap and "Travail" in recap,
          f"{S} récapitulatif : nom, zone, destination")
    no_junk(page, f"{S} récapitulatif")
    shot(page, "settings-wizard-5")
    page.click("button:text-is('Terminer')")
    page.wait_for_function("window.__closed === 'done'", timeout=5000)
    h = get(page, "api/household")
    check(h["setup"]["done"] is True and h["setup"]["missing"] == [] and h["criteria"] and
          any(c["id"] == "parking" and c["enabled"] for c in h["criteria"]),
          f"{S} « Terminer » : api/household dit setup.done vrai, plus rien ne manque, parking actif")
    # put off: the flag of the tab, and never opened again in it
    later = page.evaluate("""() => { const W = window.__lotg.W; sessionStorage.removeItem(W.LATER_KEY);
      const before = W.shouldOpen({ setup: { done: false } }, { capabilities: { settings: true } }); W.putOff();
      return [before, W.shouldOpen({ setup: { done: false } }, { capabilities: { settings: true } })]; }""")
    check(later == [True, False], f"{S} « Je réglerai plus tard » : plus ouvert dans cet onglet")
    check(not errors, f"{S} aucune erreur de console ni réponse en erreur ({errors[:3]})")
    ctx.close()


def settings(browser, base, outside):
    S = f"{L}[page]"
    errors: list = []
    ctx = context(browser, base, outside, viewport={"width": 1280, "height": 900}, color_scheme="light")
    page = open_page(ctx, base, errors)
    page.evaluate("window.__lotg.settings()")
    page.wait_for_selector("#set-etat .set-dl", timeout=8000)
    ids = page.evaluate("[...document.querySelectorAll('.set-card')].map(c => c.dataset.section)")
    check(ids == ["foyer", "recherche", "destinations", "criteres", "poids", "sources", "parcours", "deal", "assistant", "etat"], f"{S} sections {ids}")
    check(page.locator("#set-foyer a[href='#compte']").count() == 1, f"{S} lien vers « Mon compte » pour les membres et invitations")
    n_map = [u for u in outside if MAP_HOSTS.match(u)]
    check(not n_map, f"{S} aucune requête vers la carte tant qu'on ne la demande pas")
    # threshold change, visible in api/household
    page.fill("#set-recherche input[name=rent_max]", "abc")
    page.click("#set-recherche button[type=submit]")
    page.wait_for_timeout(200)
    check(page.evaluate(ERR_AT, "budget.rent_max") == "Un nombre est attendu.", f"{S} erreur de saisie à côté du loyer")
    page.fill("#set-recherche input[name=rent_max]", "1450")
    page.click("#set-recherche summary")                                  # « Seuils par usage », closed by default
    page.fill("#set-recherche input[name=m_collect_rent]", "100")
    prev = page.locator("#set-recherche .set-preview").inner_text()
    check("1550" in prev and "1450" in prev, f"{S} aperçu des seuils : collecte 1 550, affichage 1 450")
    page.click("#set-recherche button[type=submit]")
    page.wait_for_selector("#set-recherche .set-status.good", timeout=5000)
    h = get(page, "api/household")
    check(h["thresholds"]["rent_max"] == 1450, f"{S} loyer maximal 1 450 € visible dans api/household (seuils d'affichage)")
    check(page.evaluate("window.__reloads") >= 1, f"{S} reload() de la page appelé après l'enregistrement")
    # destination: label alone, no job
    n_jobs = len(get(page, "api/household/jobs")["jobs"])
    dest = page.locator("#set-destinations form.set-dest").first
    dest.locator("input[name=label]").fill("Bureau")
    dest.locator("button[type=submit]").click()
    page.wait_for_function("() => [...document.querySelectorAll('#set-destinations .set-status.good')].some(e => e.textContent.includes('sans recalcul'))", timeout=5000)
    jobs = get(page, "api/household/jobs")["jobs"]
    d = get(page, "api/household")["destinations"][0]
    check(len(jobs) == n_jobs and d["label"] == "Bureau" and d["geo_rev"] == 1, f"{S} libellé changé : aucune tâche, geo_rev 1")
    # point: warning, job, « en cours de recalcul »
    dest = page.locator("#set-destinations form.set-dest").first
    sql_state = d["state"]
    dest.locator("input[name=lat]").fill("48,8925")
    check(dest.locator(".set-warn").is_visible(), f"{S} point modifié : l'avertissement de recalcul s'affiche avant l'enregistrement")
    dest.locator("button[type=submit]").click()
    page.wait_for_selector("#set-destinations .set-badge.warn", timeout=5000)
    d = get(page, "api/household")["destinations"][0]
    jobs = get(page, "api/household/jobs")["jobs"]
    check(d["geo_rev"] == 2 and d["state"] == "pending" and sql_state in ("pending", "ready")
          and {j["kind"] for j in jobs[:2]} == {"transit-profile", "dest-features"},
          f"{S} point changé : geo_rev 2, tâches transit-profile et dest-features, état « en cours de recalcul »")
    check("en cours de recalcul" in page.locator("#set-destinations").inner_text(), f"{S} badge « en cours de recalcul » affiché")
    # a refusal of the server, next to its field
    dest = page.locator("#set-destinations form.set-dest").first
    dest.locator("input[name=address]").evaluate("e => { e.value = 'x'.repeat(301); }")   # past maxlength: the server's check
    dest.locator("button[type=submit]").click()
    page.wait_for_timeout(600)
    msg = page.evaluate("() => { const b = document.querySelector('#set-destinations form.set-dest [data-path=address] > .set-err'); return b && !b.hidden ? b.textContent : ''; }")
    check(bool(msg) and "300" in msg, f"{S} refus du serveur (422) affiché à côté du champ adresse ({msg!r})")
    dest.locator("input[name=address]").fill("")
    # the map only when asked; offline here: the page says what to do instead
    dest.locator("text=Choisir sur la carte").click()
    page.wait_for_function("() => { const d = document.querySelector('.set-dialog'); return d && /Carte indisponible/.test(d.textContent); }", timeout=8000)
    check(any(MAP_HOSTS.match(u) for u in outside), f"{S} la carte n'est demandée qu'au clic sur « Choisir sur la carte »")
    page.click(".set-dialog >> text=Annuler")
    check(page.locator(".set-dialog").count() == 0, f"{S} fenêtre de la carte refermée")
    # autopilot: unchecked by default, then saved
    boxes = page.locator("#set-parcours input[name=autopilot]")
    n = boxes.count()
    checked = [boxes.nth(i).is_checked() for i in range(n)]
    text = page.locator("#set-parcours").inner_text()
    check(n >= 1 and not any(checked) and "Je déclare disposer de l'autorisation de ce site" in text,
          f"{S} parcours automatique : {n} site(s), aucune case cochée par défaut, déclaration en toutes lettres")
    first_site = boxes.first.get_attribute("value")
    boxes.first.check()
    page.click("#set-parcours button[type=submit]")
    page.wait_for_selector("#set-parcours .set-status.good", timeout=5000)
    s = get(page, "api/household/settings")["settings"]
    check(s["capture"]["autopilot_sites"] == [first_site], f"{S} déclaration enregistrée dans capture.autopilot_sites ({first_site})")
    check("Aucune déclaration reçue" in page.locator("#set-parcours").inner_text(), f"{S} déclarations des membres (api/capture/consents) affichées")
    # criteria and weights
    crit = page.locator("#set-criteres").inner_text()
    check("Parking" in crit and "stationnement" in crit, f"{S} critères avec leur description")
    page.fill("#set-poids input[name=w_surface]", "130")
    page.click("#set-poids button[type=submit]")
    page.wait_for_timeout(200)
    check(page.evaluate(ERR_AT, "default_weights.surface") == "Au plus 100.", f"{S} poids hors bornes signalé à côté du champ")
    page.fill("#set-poids input[name=w_surface]", "30")
    page.click("#set-poids button[type=submit]")
    page.wait_for_selector("#set-poids .set-status.good", timeout=5000)
    check(get(page, "api/household/settings")["settings"]["default_weights"].get("surface") == 30, f"{S} poids par défaut enregistré")
    # sources read-only, state
    src = page.locator("#set-sources").inner_text()
    check("sources.enabled" in src and "lecture seule" in src and page.locator("#set-sources input").count() == 0,
          f"{S} sources en lecture seule avec le nom de la clé d'affut.toml")
    # « Actualiser » draws the card again: wait for the NEW list of jobs, not the one already there before the click
    # (reading it then raced the redraw and found « Chargement des tâches… »)
    page.evaluate("document.querySelectorAll('#set-etat [data-jobs]').forEach(e => e.setAttribute('data-old', ''))")
    page.click("#set-etat >> text=Actualiser")
    page.wait_for_selector("#set-etat [data-jobs=open]:not([data-old])", timeout=5000)
    etat = page.locator("#set-etat").inner_text()
    check("en attente" in etat and "Horaires des transports valables" in etat and "Analyse par le modèle" in etat,
          f"{S} état : tâches en attente, validité des horaires, analyse par le modèle" + ("" if "en attente" in etat and "Horaires des transports valables" in etat and "Analyse par le modèle" in etat else f" [{etat[:300]!r}]"))
    no_junk(page, S)
    check(not page.evaluate(BAD_ATTR), f"{S} aucun attribut avec du balisage")
    check(overflow(page) <= 0, f"{S} aucun débordement horizontal")
    shot(page, "settings-page-light")
    page.screenshot(path=str(bc.SHOTS / "settings-page-light-full.png"), full_page=True)
    # expected: the 422 of the address, and the map library refused by this check (net::ERR_FAILED, no URL in the message)
    unexpected = [e for e in errors if "422" not in e and "net::ERR_FAILED" not in e]
    check(not unexpected, f"{S} aucune erreur de console hors le 422 attendu et la carte bloquée ({unexpected[:3]})")
    ctx.close()


def phone_dark(browser, base, outside):
    S = f"{L}[téléphone sombre]"
    errors: list = []
    ctx = context(browser, base, outside, viewport={"width": 375, "height": 760}, color_scheme="dark", is_mobile=True,
                  has_touch=True, device_scale_factor=2, user_agent=bc.PHONE_UA)
    page = open_page(ctx, base, errors)
    page.evaluate("window.__lotg.settings()")
    page.wait_for_selector("#set-etat .set-dl", timeout=8000)
    bg = page.evaluate("getComputedStyle(document.querySelector('.set-card')).backgroundColor")
    lum = sum(int(x) for x in re.findall(r"\d+", bg)[:3])
    check(lum < 200, f"{S} cartes en thème sombre ({bg})")
    check(overflow(page) <= 0, f"{S} aucun débordement horizontal à 375 px")
    narrow = page.evaluate("""() => [...document.querySelectorAll('.set-card input, .set-card select, .set-card button')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.right > innerWidth + 1; }).length""")
    check(narrow == 0, f"{S} aucun champ ni bouton hors de l'écran ({narrow})")
    small = page.evaluate("""() => [...document.querySelectorAll('.set-card button.btn')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height < 32; }).length""")
    check(small == 0, f"{S} boutons assez grands pour le doigt")
    no_junk(page, S)
    shot(page, "settings-phone-dark")
    page.screenshot(path=str(bc.SHOTS / "settings-phone-dark-full.png"), full_page=True)
    page.evaluate("window.__lotg.wizard()")
    page.wait_for_selector(".setup-chat .as-chat")
    check(overflow(page) <= 0, f"{S} conversation des premiers réglages sans débordement à 375 px")
    page.locator(".setup-chat .as-fallback button").click()
    page.wait_for_selector("[data-step=foyer]")
    check(overflow(page) <= 0, f"{S} assistant sans débordement à 375 px")
    page.click("text=Je réglerai plus tard")
    page.wait_for_function("window.__closed === 'later'", timeout=5000)
    check(page.locator(".setup").count() == 0, f"{S} « Je réglerai plus tard » ferme l'assistant sans rien bloquer")
    check(not errors, f"{S} aucune erreur de console ({errors[:3]})")
    ctx.close()


def in_app(browser, base, outside):
    """The settings as the page opens them: « Réglages du foyer » of the account menu, in the account sheet, on a wide
    screen (light) and a phone (dark). The section menu, stuck at the top of the sheet once scrolled, stays clear of the
    sheet's « Fermer » button; the « État » card shows the region, the timetable validity and the jobs."""
    for vp, scheme, phone in (({"width": 1400, "height": 900}, "light", False), ({"width": 390, "height": 844}, "dark", True)):
        S = f"{L}[dans la page {vp['width']} px {scheme}]"
        errors: list = []
        kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2, user_agent=bc.PHONE_UA) if phone else {}
        ctx = context(browser, base, outside, viewport=vp, color_scheme=scheme, **kw)
        page = ctx.new_page(); watch(page, errors)
        page.goto(base); page.wait_for_selector("#account-btn", timeout=15000); page.wait_for_selector("#splash", state="hidden", timeout=15000)
        page.locator("#account-btn").click(); page.wait_for_selector("#account-pop:not([hidden])")
        page.locator("#acct-settings").click()
        page.wait_for_selector("#account #set-etat .set-dl", timeout=10000)
        clash = page.evaluate(NAV_CLEAR)
        check(not clash, f"{S} menu des sections collé en haut : « Fermer » ne le recouvre pas ({clash})")
        etat = page.locator("#set-etat").inner_text()
        check("Horaires des transports valables" in etat and "Région" in etat and "Tâches de calcul" in etat,
              f"{S} carte « État » : région, validité des horaires, tâches" + ("" if "Région" in etat else f" [{etat[:200]!r}]"))
        check(overflow(page) <= 0, f"{S} aucun débordement horizontal")
        no_junk(page, S)
        shot(page, f"settings-in-app-{vp['width']}-{scheme}")
        unexpected = [e for e in errors if "net::ERR_FAILED" not in e]
        check(not unexpected, f"{S} aucune erreur de console ({unexpected[:3]})")
        ctx.close()


def main():
    if not (DEMO / "var" / "appart.db").is_file() or not (DEMO / "data" / "communes_all.json").is_file():
        sys.exit("demo data missing: cd app && uv run python ../scripts/make_demo_data.py --out ../demo")
    bc.SHOTS.mkdir(exist_ok=True)
    (REPO / "var").mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="affut-settings-", dir=REPO / "var"))
    srv = Server(tmp)
    base = f"http://127.0.0.1:{srv.port}/"
    outside: list = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"])
            try:
                wizard(browser, base, outside)
                settings(browser, base, outside)
                phone_dark(browser, base, outside)
                in_app(browser, base, outside)
            finally:
                browser.close()
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    others = sorted({u for u in outside if not MAP_HOSTS.match(u) and not FONT_HOSTS.match(u)})
    check(not others, f"{L} aucune requête hors du serveur local en dehors de la carte demandée ({others[:3]})")
    check(not any(bc.BLOCKED.match(u) for u in outside), f"{L} aucune requête vers un site d'annonces")
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
