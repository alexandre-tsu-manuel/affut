"""Real-browser check of the conversation with the assistant (static/js/assistantview.js, dash/assistant_api.py).

Its own server on a free port, in demo mode (AFFUT_AUTH_MODE=none, localhost only: every visitor is the first owner),
with an affut.toml of its own in a temporary directory under var/: a copy of the demo listings (scripts/make_demo_data.py,
demo/var/appart.db), the demo region files (demo/data) and a NEW dashboard database. Never the live installation. The
page's entry point is not needed: a blank test page of the same origin (answered by the browser itself) loads the
brand's stylesheets and imports the modules. The agent that answers is app/tests/fake_agent.py (no model is called),
started as a subprocess with the same configuration. The browser contexts come from the suite's helper
(browser_check.new_ctx): the listing sites are never requested, and every request that leaves 127.0.0.1 is recorded.

    cd app && uv run python ../scripts/make_demo_data.py --out ../demo      # once
    cd web && uv run python tests/browser_check_assistant.py
Screenshots go to web/screenshots/assistant-*.png. Exit code 1 when a check fails.

Not covered here: a member who is not an owner gets 403 from GET api/assistant. In demo mode every visitor is an owner,
so the browser cannot be anyone else; web/tests/test_assistant_api.py covers the policy.

Structure: each scenario is a function `scenario(env)` taking the shared `Env` (browser, base URL, server, recorded
outside requests); SCENARIOS lists them in order (they share one dashboard database: a later one sees the messages of
an earlier one). To add one (e.g. the first-run wizard opening on the chat), write a function that opens its own
context with `open_page(env, …)`, mounts what it needs through `window.__as` (TEST_PAGE), checks with `check(...)`,
closes its context, and append it to SCENARIOS. Processes started here (server, fake agent) are stopped in `main`'s
finally blocks, failure or not.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import check, new_ctx, no_junk, overflow, shot, watch  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
APP = REPO / "app"
DEMO = REPO / "demo"
L = "[assistant]"
OUTSIDE = re.compile(r"^https?://(?!127\.0\.0\.1[:/])")
POLL = re.compile(r"/api/assistant\?after=")
TEST_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Assistant (essai)</title>
<link rel="stylesheet" href="static/brand/tokens.css"><link rel="stylesheet" href="static/css/app.css">
<script type="module">
import * as A from './static/js/assistantview.js';
import * as S from './static/js/settingsview.js';
const get = p => fetch(p, { credentials: 'same-origin', cache: 'no-store' }).then(r => r.json());
const root = () => document.getElementById('root');
window.__as = { A, S, get, ctl: null,
  // the full panel as accountview.js openModule('assistant', ctx) mounts it, or mountChat(root, opts) when opts given
  async panel(opts) { await this.stop();
    const [household, me] = await Promise.all([get('api/household'), get('api/me')]);
    this.ctl = opts ? A.mountChat(root(), opts) : A.mount(root(), { household, me, reload: async () => {} });
    await this.ctl.ready; return true; },
  async stop() { if (this.ctl) { this.ctl.destroy(); await this.ctl.state.inflight; this.ctl = null; } },
  // the Réglages page: the section « Assistant » is there because this page imported assistantview.js
  async settings() { await this.stop();
    const [household, me] = await Promise.all([get('api/household'), get('api/me')]);
    await S.mount(root(), { household, me, reload: async () => {} }); return true; },
  // the first-run wizard (setupview.js) as accountview.js openModule('setup', ctx) mounts it
  async wizard() { await this.stop(); this.closed = null;
    const W = await import('./static/js/setupview.js');
    const [household, me] = await Promise.all([get('api/household'), get('api/me')]);
    await W.mount(root(), { household, me, reload: async () => {}, close: why => { this.closed = why; } }); return true; } };
window.__ready = true;
</script></head><body><main id="root"></main></body></html>"""
BAD_ATTR = """() => [...document.querySelectorAll('[title], [aria-label], [placeholder]')].flatMap(e => ['title', 'aria-label', 'placeholder'].map(a => e.getAttribute(a)).filter(v => v && /<|&lt;/.test(v))).slice(0, 3).join(' | ')"""
SET_HIDDEN = """h => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => h });
  document.dispatchEvent(new Event('visibilitychange')); }"""
AT_BOTTOM = "() => { const l = document.querySelector('.as-log'); return l.scrollHeight - l.scrollTop - l.clientHeight < 4; }"


def config(tmp: Path, port: int) -> Path:
    (tmp / "var").mkdir(parents=True, exist_ok=True)
    shutil.copy(DEMO / "var" / "appart.db", tmp / "appart.db")
    text = (f'schema = 1\n[server]\npublic_url = "http://127.0.0.1:{port}/"\nhost = "127.0.0.1"\nport = {port}\n'
            f'[paths]\nvar_dir = "{(tmp / "var").as_posix()}"\ndata_dir = "{(DEMO / "data").as_posix()}"\n'
            f'db = "{(tmp / "appart.db").as_posix()}"\ndashboard_db = "{(tmp / "dashboard.db").as_posix()}"\n'
            f'captures_dir = "{(tmp / "captures").as_posix()}"\n'
            '[routing]\nenabled = false\n[journeys]\nenabled = false\n[enrich]\nenabled = false\n')
    p = tmp / "affut.toml"
    p.write_text(text, encoding="utf-8")
    return p


class Server:
    def __init__(self, tmp: Path):
        self.port = bc.free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("APPART_", "AFFUT_"))}
        self.config = config(tmp, self.port)
        env.update(AFFUT_CONFIG=str(self.config), AFFUT_AUTH_MODE="none",
                   AFFUT_SECRET_KEY=secrets.token_urlsafe(48), AFFUT_SERVICE_TOKEN="afs_" + secrets.token_urlsafe(32))
        self.env = env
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
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        self.log.close()


class FakeAgent:
    """app/tests/fake_agent.py in attached mode, in its own process group (uv, python, and the `python -m appart
    assistant …` it runs), with the server's configuration. Never a model."""

    def __init__(self, srv: Server, tmp: Path, messages=1, pause=2.0, timeout=30):
        env = {k: v for k, v in srv.env.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
        self.out = open(tmp / "fake_agent.log", "w")
        self.proc = subprocess.Popen(["uv", "run", "python", "tests/fake_agent.py", "attached", "--config", str(srv.config),
                                      "--messages", str(messages), "--say", "--pause", str(pause), "--timeout", str(timeout)],
                                     cwd=APP, env=env, stdout=self.out, stderr=subprocess.STDOUT, start_new_session=True)

    def wait(self, timeout: float) -> int | None:
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    def stop(self):
        if self.proc.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except ProcessLookupError:
                    break
                if self.wait(5) is not None:
                    break
        else:                                                 # the leader left: its children may still run
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.out.close()


@dataclass
class Env:
    browser: object
    base: str
    srv: Server
    tmp: Path
    outside: list = field(default_factory=list)
    agents: list = field(default_factory=list)

    def agent(self, **kw) -> FakeAgent:
        a = FakeAgent(self.srv, self.tmp, **kw)
        self.agents.append(a)
        return a


class Polls:
    """GET api/assistant requests of a page: how many, and how many at once at most (never overlapping)."""

    def __init__(self, page):
        self.n, self.live, self.most = 0, 0, 0
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, r):
        if r.method == "GET" and POLL.search(r.url):
            self.n += 1
            self.live += 1
            self.most = max(self.most, self.live)

    def _end(self, r):
        if r.method == "GET" and POLL.search(r.url):
            self.live -= 1


def open_page(env: Env, errors: list, **kw):
    ctx = new_ctx(env.browser, profile=None, **{"viewport": {"width": 1200, "height": 900}, "color_scheme": "light", **kw})
    ctx.route(env.base + "__assistant", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=TEST_PAGE))
    ctx.on("request", lambda r: env.outside.append(r.url) if OUTSIDE.match(r.url) else None)
    page = ctx.new_page()
    watch(page, errors)
    polls = Polls(page)
    page.goto(env.base + "__assistant")
    page.wait_for_function("window.__ready === true", timeout=10000)
    return ctx, page, polls


def get(page, path):
    return page.evaluate("p => window.__as.get(p)", path)


def hygiene(page, S, errors):
    no_junk(page, S)
    check(not page.evaluate(BAD_ATTR), f"{S} aucun attribut avec du balisage (< ou &lt;)")
    check(not errors, f"{S} aucune erreur de console ni réponse en erreur ({errors[:3]})")


# ------------------------------------------------------------------------------------------------ scenarios
def disabled_then_on(env: Env):
    """a. Off by default: the panel says so, the composer is closed, « Activer la conversation » turns it on; the
    Réglages section shows the state, its source, and switches it."""
    S = f"{L}[désactivée]"
    errors: list = []
    ctx, page, _ = open_page(env, errors)
    st = get(page, "api/assistant")
    check(st["enabled"] is False and st["source"] == "default", f"{S} base neuve : conversation désactivée par défaut ({st['enabled']}, {st['source']})")
    page.evaluate("window.__as.panel()")
    page.wait_for_selector("[data-box=off]")
    box = page.locator("[data-box=off]").inner_text()
    check("désactivée" in box and page.locator("button:text-is('Activer la conversation')").is_visible(),
          f"{S} encadré « désactivée » avec le bouton « Activer la conversation »")
    check(page.locator(".as-input").is_disabled() and page.locator(".as-composer button[type=submit]").is_disabled(),
          f"{S} zone de saisie et « Envoyer » désactivés")
    check(page.locator(".as-title").inner_text() == "Parlez à votre assistant", f"{S} titre « Parlez à votre assistant »")
    check("Conversation désactivée" in page.locator(".as-presence").inner_text(), f"{S} indicateur : conversation désactivée")
    shot(page, "assistant-off-light")
    page.click("button:text-is('Activer la conversation')")
    page.wait_for_selector("[data-box=away]", timeout=5000)
    st = get(page, "api/assistant")
    check(st["enabled"] is True and st["source"] == "settings", f"{S} « Activer » : api dit activée, réglée ici ({st['source']})")
    check(page.locator(".as-input").is_enabled(), f"{S} zone de saisie ouverte une fois activée")
    hygiene(page, S, errors)
    # the Réglages section
    S = f"{L}[réglages]"
    page.evaluate("window.__as.settings()")
    page.wait_for_selector("#set-assistant .as-set-row", timeout=8000)
    ids = page.evaluate("[...document.querySelectorAll('.set-card')].map(c => c.dataset.section)")
    check("assistant" in ids and "etat" in ids and ids.index("assistant") < ids.index("etat"),
          f"{S} section « Assistant » avant « État » ({ids[-3:]})")
    sec = page.locator("#set-assistant").inner_text()
    check("Conversation activée" in sec and "réglé ici" in sec and "Aucun assistant connecté" in sec,
          f"{S} état, source « réglé ici » et absence d'assistant affichés")
    check("droits de l’utilisateur du serveur" in sec and "votre propre serveur" in sec and "nulle part" in sec,
          f"{S} explication : agent sur votre serveur, ses droits, rien envoyé par Affût")
    sw = page.locator("#set-assistant .as-switch")
    check(sw.get_attribute("aria-checked") == "true" and sw.get_attribute("role") == "switch", f"{S} interrupteur accessible, coché")
    sw.click()
    page.wait_for_function("() => /Conversation désactivée/.test(document.querySelector('#set-assistant').textContent)", timeout=5000)
    check(get(page, "api/assistant")["enabled"] is False, f"{S} interrupteur : désactivée côté serveur")
    page.locator("#set-assistant .as-switch").click()
    page.wait_for_function("() => /Conversation activée/.test(document.querySelector('#set-assistant').textContent)", timeout=5000)
    check(get(page, "api/assistant")["enabled"] is True, f"{S} interrupteur : de nouveau activée")
    shot(page, "assistant-settings-light")
    hygiene(page, S, errors)
    ctx.close()


def away_and_stop(env: Env):
    """b. No assistant connected: how to launch one (copyable), a message waits « en attente », « Arrêter » cancels it.
    Also: Shift+Enter is a new line, and no request while the tab is hidden."""
    S = f"{L}[absent]"
    errors: list = []
    ctx, page, polls = open_page(env, errors)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=env.base.rstrip("/"))
    page.evaluate("window.__as.panel()")
    page.wait_for_selector("[data-box=away]")
    away = page.locator("[data-box=away]").inner_text()
    check("Aucun assistant connecté" in page.locator(".as-presence").inner_text(), f"{S} indicateur « Aucun assistant connecté »")
    check(str(REPO) in away and "Follow prompts/assistant.md" in away and "par exemple Claude Code" in away,
          f"{S} dossier d'Affût, phrase à dire à l'agent")
    check('claude "Follow prompts/assistant.md"' in away, f"{S} commande d'exemple affichée")
    check("Testé avec Claude Code" in away and "Vos messages attendent" in away, f"{S} note sur les agents et sur les messages qui attendent")
    page.locator("[data-box=away] .as-copy button").first.click()
    page.wait_for_function("() => document.querySelector('.as-copied').textContent !== ''", timeout=3000)
    clip = page.evaluate("navigator.clipboard.readText()")
    check(clip == "Follow prompts/assistant.md" and page.locator(".as-copied").inner_text() == "Copié.",
          f"{S} « Copier » met la phrase dans le presse-papiers ({clip!r})")
    ta = page.locator(".as-input")
    ta.fill("a")
    ta.press("Shift+Enter")
    ta.type("b")
    check(ta.input_value() == "a\nb" and page.locator(".as-user").count() == 0, f"{S} Maj+Entrée : retour à la ligne, rien d'envoyé")
    ta.fill("Bonjour, nous cherchons un trois pièces <b>calme</b>")
    ta.press("Enter")
    page.wait_for_selector(".as-user[data-state=pending]", timeout=5000)
    row = page.locator(".as-user").last
    check(row.locator(".as-badge").inner_text() == "en attente", f"{S} message envoyé sans assistant : « en attente »")
    check(row.locator(".as-bubble").inner_text() == "Bonjour, nous cherchons un trois pièces <b>calme</b>" and row.locator("b").count() == 0,
          f"{S} le texte du message est affiché tel quel")
    check(ta.input_value() == "", f"{S} zone de saisie vidée après l'envoi")
    # hidden tab: no request; visible again: one at once
    page.wait_for_timeout(500)
    page.evaluate(SET_HIDDEN, True)
    n = polls.n
    page.wait_for_timeout(4000)
    check(polls.n == n, f"{S} onglet caché : aucune requête ({polls.n - n})")
    page.evaluate(SET_HIDDEN, False)
    page.wait_for_timeout(800)
    check(polls.n > n, f"{S} onglet de nouveau visible : la conversation est relue")
    shot(page, "assistant-away-light")
    row.locator("button.as-stop").click()
    page.wait_for_selector(".as-user[data-state=cancelled]", timeout=5000)
    check(row.locator(".as-badge").inner_text() == "arrêté" and row.locator("button.as-stop").count() == 0,
          f"{S} « Arrêter » : état « arrêté », plus de bouton")
    page.wait_for_selector(".as-notice", timeout=5000)
    check(page.locator(".as-notice").last.inner_text() == "Arrêté à votre demande.", f"{S} ligne « Arrêté à votre demande. »")
    st = get(page, "api/assistant")
    check(list(st["states"].values())[:1] == ["cancelled"], f"{S} message arrêté côté serveur")
    check(polls.most <= 1, f"{S} jamais deux lectures en même temps ({polls.most})")
    hygiene(page, S, errors)
    ctx.close()


def exchange(env: Env):
    """c. A full exchange with the fake agent: connected, progress line and « travaille » indicator, then the answer
    rendered by the safe Markdown (bold, list, code; the literal <b>…</b> stays text)."""
    S = f"{L}[échange]"
    errors: list = []
    ctx, page, polls = open_page(env, errors)
    page.evaluate("window.__as.panel()")
    page.wait_for_selector("[data-box=away]")
    agent = env.agent(messages=1, pause=2.0, timeout=30)
    try:
        page.wait_for_selector(".as-presence .as-dot.on", timeout=40000)
        connected = True
    except Exception:                                         # noqa: BLE001
        connected = False
    pres = page.locator(".as-presence").inner_text()
    check(connected and "Assistant connecté" in pres and "session ouverte sur le serveur" in pres,
          f"{S} agent lancé : « Assistant connecté · session ouverte sur le serveur » ({pres!r})")
    check(page.locator("[data-box=away]").count() == 0, f"{S} encadré « aucun assistant » retiré")
    page.locator(".as-input").fill("Bonjour, nous cherchons près de la gare")
    page.click(".as-composer button:text-is('Envoyer')")
    page.wait_for_function("() => [...document.querySelectorAll('.as-step-list li')].some(li => li.textContent === 'Je lis votre message…')", timeout=20000)
    row = page.locator(".as-user").last
    working = row.get_attribute("data-state") == "taken" and "travaille" in row.locator(".as-badge").inner_text()
    check(working and row.locator(".as-badge .as-dots").count() == 1, f"{S} ligne « Je lis votre message… » et « l'assistant travaille… » animé")
    shot(page, "assistant-working-light", wait=100)
    page.wait_for_selector(".as-bot", timeout=20000)
    bot = page.locator(".as-bot").last
    check(bot.locator("strong").first.inner_text() == "Compris.", f"{S} réponse : **Compris.** rendu en <strong>")
    check(bot.locator("li").count() == 2 and bot.locator("ul").count() == 1, f"{S} réponse : la liste en deux <li>")
    check(bot.locator("code").first.inner_text() == "criteria-wishlist.md", f"{S} réponse : `criteria-wishlist.md` en <code>")
    check(bot.locator("b, script, img, a, iframe").count() == 0 and "<b>ceci reste du texte</b>" in bot.inner_text(),
          f"{S} réponse : « <b>ceci reste du texte</b> » affiché comme du texte, aucun élément <b>")
    check("nous cherchons près de la gare" in bot.inner_text(), f"{S} réponse : cite le message")
    page.wait_for_selector(".as-user[data-state=answered]", timeout=5000)
    check(row.locator(".as-state").is_hidden() and row.locator(".as-steps-done summary").inner_text() == "1 étape",
          f"{S} message répondu : plus d'état, étapes repliées « 1 étape »")
    rc = agent.wait(30)
    check(rc == 0, f"{S} l'agent factice termine proprement ({rc})")
    page.wait_for_selector("[data-box=away]", timeout=12000)
    check("Aucun assistant connecté" in page.locator(".as-presence").inner_text(), f"{S} agent parti (assistant done) : de nouveau absent")
    check(page.evaluate(AT_BOTTOM), f"{S} conversation descendue jusqu'à la réponse")
    check(polls.most <= 1, f"{S} jamais deux lectures en même temps ({polls.most})")
    shot(page, "assistant-exchange-light")
    hygiene(page, S, errors)
    ctx.close()


def history_kept(env: Env):
    """d. The conversation is kept: after a reload, every message is there, scrolled to the bottom. destroy() and a
    root that leaves the page stop the polling."""
    S = f"{L}[historique]"
    errors: list = []
    ctx, page, polls = open_page(env, errors)
    page.evaluate("window.__as.panel()")
    page.wait_for_selector(".as-bot")
    before = page.evaluate("[...document.querySelectorAll('.as-log [data-id]')].map(e => e.dataset.id)")
    page.evaluate("window.__as.stop()")
    page.reload()
    page.wait_for_function("window.__ready === true", timeout=10000)
    page.evaluate("window.__as.panel()")
    page.wait_for_selector(".as-bot")
    after = page.evaluate("[...document.querySelectorAll('.as-log [data-id]')].map(e => e.dataset.id)")
    states = page.evaluate("[...document.querySelectorAll('.as-user')].map(e => e.dataset.state)")
    check(after == before and len(after) >= 4, f"{S} après rechargement : les {len(after)} messages sont là, dans l'ordre")
    check(states == ["cancelled", "answered"], f"{S} états retrouvés : arrêté, répondu ({states})")
    check(page.evaluate(AT_BOTTOM), f"{S} conversation affichée par le bas")
    # destroy(): no more request
    page.evaluate("window.__as.ctl.destroy()")
    page.wait_for_timeout(300)
    n = polls.n
    page.wait_for_timeout(5600)
    check(polls.n == n, f"{S} destroy() : plus aucune requête ({polls.n - n})")
    # the root leaves the page: the polling stops by itself
    page.evaluate("window.__as.panel()")
    page.evaluate("document.getElementById('root').replaceChildren()")
    page.wait_for_timeout(5600)
    n = polls.n
    page.wait_for_timeout(5600)
    check(polls.n == n, f"{S} panneau retiré de la page : plus aucune requête ({polls.n - n})")
    hygiene(page, S, errors)
    ctx.close()


def dark_and_phone(env: Env):
    """e. Dark theme on a desktop, then a 360 px phone in dark and light: no horizontal overflow, nothing off screen."""
    for scheme, vp, name in (("dark", {"width": 1200, "height": 900}, "assistant-dark"),
                             ("dark", {"width": 360, "height": 760}, "assistant-phone-dark"),
                             ("light", {"width": 360, "height": 760}, "assistant-phone-light")):
        S = f"{L}[{name}]"
        errors: list = []
        phone = vp["width"] < 500
        kw = dict(viewport=vp, color_scheme=scheme)
        if phone:
            kw.update(is_mobile=True, has_touch=True, device_scale_factor=2, user_agent=bc.PHONE_UA)
        ctx, page, _ = open_page(env, errors, **kw)
        page.evaluate("window.__as.panel()")
        page.wait_for_selector(".as-bot")
        bg = page.evaluate("getComputedStyle(document.querySelector('.as-bot .as-bubble')).backgroundColor")
        lum = sum(int(x) for x in re.findall(r"\d+", bg)[:3])
        check((lum < 200) if scheme == "dark" else (lum > 600), f"{S} bulles au thème {scheme} ({bg})")
        check(overflow(page) <= 0, f"{S} aucun débordement horizontal à {vp['width']} px")
        off = page.evaluate("""() => [...document.querySelectorAll('.as-chat *')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.right > innerWidth + 1; }).length""")
        check(off == 0, f"{S} aucun élément hors de l'écran ({off})")
        if phone:
            small = page.evaluate("""() => [...document.querySelectorAll('.as-chat button.btn')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height < 32; }).length""")
            check(small == 0, f"{S} boutons assez grands pour le doigt")
        page.locator(".as-log").evaluate("l => { l.scrollTop = 0; }")
        shot(page, name)
        hygiene(page, S, errors)
        ctx.close()


def wizard(env: Env):
    """f. The first-run wizard opens on the conversation; « Je préfère remplir les réglages moi-même » leads to the
    form steps, which work with no agent at all (the full walk through them: browser_check_settings.py)."""
    S = f"{L}[premiers réglages]"
    errors: list = []
    ctx, page, polls = open_page(env, errors)
    page.evaluate("window.__as.wizard()")
    page.wait_for_selector(".setup .setup-chat .as-chat")
    check(page.locator(".setup h1").inner_text() == "Bienvenue dans Affût"
          and page.locator(".setup-chat .as-title").inner_text() == "Parlez à votre assistant"
          and page.locator(".setup-chat .as-intro").is_visible(), f"{S} ouvre sur « Parlez à votre assistant », avec l'introduction")
    page.wait_for_selector(".setup-chat .as-msg, .setup-chat [data-box]", timeout=5000)
    check(page.locator(".setup-later").is_visible() and page.locator("#setup-chat-done").is_visible(),
          f"{S} « Je réglerai plus tard » et « J’ai fini avec l’assistant » visibles")
    shot(page, "assistant-wizard")
    link = page.locator(".setup-chat .as-fallback button")
    check(link.inner_text() == "Je préfère remplir les réglages moi-même", f"{S} lien vers le formulaire")
    link.click()
    page.wait_for_selector("[data-step=foyer]", timeout=5000)
    check(page.locator(".setup-chat").count() == 0, f"{S} le lien mène à la première étape du formulaire")
    n = polls.n
    page.wait_for_timeout(5600)
    check(polls.n == n, f"{S} conversation quittée : plus aucune requête ({polls.n - n})")
    page.fill("[data-step=foyer] input[name=name]", "Foyer d'essai")
    page.click("[data-step=foyer] button[type=submit]")
    page.wait_for_selector("[data-step=zone]", timeout=5000)
    check(get(page, "api/household/settings")["settings"]["name"] == "Foyer d'essai",
          f"{S} formulaire sans agent : l'étape 1 enregistre le nom du foyer")
    hygiene(page, S, errors)
    # again, then « J’ai fini avec l’assistant »: setup.done and the wizard closes
    page.evaluate("window.__as.wizard()")
    page.wait_for_selector("#setup-chat-done")
    page.click("#setup-chat-done")
    page.wait_for_function("window.__as.closed === 'done'", timeout=5000)
    check(get(page, "api/household/settings")["settings"]["setup"]["done"] is True,
          f"{S} « J’ai fini avec l’assistant » : réglages marqués terminés, l'assistant de démarrage se ferme")
    hygiene(page, S, errors)
    ctx.close()


SCENARIOS = [disabled_then_on, away_and_stop, exchange, history_kept, dark_and_phone, wizard]


def main():
    if not (DEMO / "var" / "appart.db").is_file() or not (DEMO / "data" / "communes_all.json").is_file():
        sys.exit("demo data missing: cd app && uv run python ../scripts/make_demo_data.py --out ../demo")
    bc.SHOTS.mkdir(exist_ok=True)
    (REPO / "var").mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="affut-assistant-", dir=REPO / "var"))
    srv = None
    env = None
    try:
        srv = Server(tmp)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            env = Env(browser=browser, base=f"http://127.0.0.1:{srv.port}/", srv=srv, tmp=tmp)
            try:
                for scenario in SCENARIOS:
                    try:
                        scenario(env)
                    except Exception as e:                    # noqa: BLE001
                        check(False, f"{L} scénario {scenario.__name__} interrompu : {type(e).__name__}: {str(e)[:300]}")
            finally:
                for a in env.agents:
                    a.stop()
                browser.close()
    finally:
        if srv is not None:
            srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    outside = env.outside if env else []
    check(not outside, f"{L} aucune requête hors de 127.0.0.1 ({sorted(set(outside))[:3]})")
    check(not any(bc.BLOCKED.match(u) for u in outside), f"{L} aucune requête vers un site d'annonces")
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
