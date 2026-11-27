"""Real-browser check of the two languages of the page, French and English (Playwright Chromium, headless).
Starts its own servers on free ports (never 8767) and stops them. Every context comes from the suite's helper
(browser_check.new_ctx: the listing sites are never requested).

    cd app && uv run python ../scripts/make_demo_data.py                                   # once
    cd app && uv run python ../scripts/make_demo_data.py --out ../demo/build-buy --kind buy   # once (buy mode)
    cd web && uv run python tests/browser_check_i18n.py [walk|lang|switch|market|formats|gloss|phone]

walk:    the page read in English (locale en-GB): every main view is opened and its visible text, titles, aria-labels and
         placeholders are scanned for French (a Python port of the heuristic of i18n_scan.mjs: an accent, or a French word
         in a sentence). Content that is legitimately French is left out by structure (listing content, text written by
         the household, language names, the brand), see CONTENT. A French finding is a failure when the page itself
         wrote it; when it comes from the server (it is in an answer of the API: advice, registry labels...) it is only a
         warning while SERVER_PENDING is true. No console error and no `i18n:` warning (missing or unknown key) either.
lang:    <html lang> follows the browser (en-GB, fr-FR), and a member's own choice wins over the browser.
switch:  the language links of the login page (cookie affut_lang) and the account-menu switch (#acct-lang): stored per
         member, kept for a new browser with another language, switched back.
market:  the curves ticked on the Market page survive a change of language (stored by key, the same value in both), an
         older stored choice (French names) is read, junk is ignored.
formats: €1,250 and 26 November 2026 in English, 1 250 € and 26 novembre 2026 in French, on real elements.
gloss:   the glossary hovers (abbr.ac) in both languages: no markup in a hover, none nested, none empty.
phone:   390 x 844 in English, light and dark: no horizontal scroll on the list, the details, the market and the
         settings, no console error.
Exit code 1 when a check fails.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
import browser_check_auth as bc_auth  # noqa: E402
import browser_check_buy as bc_buy  # noqa: E402
import browser_check_members as bc_members  # noqa: E402
from browser_check import check, new_ctx, overflow, wait_cards, watch  # noqa: E402

WEB = bc.WEB
# The server's own texts (advice, registry labels, the answers of the API) are being translated by other branches: until
# they are merged, a French text that comes from an answer of the API is only listed as a warning. The coordinator turns
# this into True once they have merged: the same findings are then failures.
SERVER_PENDING = False

ACCENTS = re.compile("[àâçéèêëîïôûùüÿœæÀÂÇÉÈÊËÎÏÔÛÙÜŸŒÆ]")
FRENCH_WORDS = ["le", "la", "les", "des", "une", "du", "au", "aux", "pour", "avec", "sans", "est", "sont", "pas", "aucun",
                "aucune", "annonce", "annonces", "loyer", "vous", "votre", "vos", "nous", "dans", "sur", "ou", "et", "moins",
                "leur", "cette", "ces", "mais", "tous", "toutes", "quand", "chez", "encore", "jamais", "rien", "peut", "fait", "entre",
                "depuis", "foyer", "membre", "membres", "ici", "voir", "afficher", "trier", "carte", "favoris", "logement",
                "quartier", "ville", "jours", "mois"]
# Two words of the list of i18n_scan.mjs are left out here: "plus" and "charges" are English words too ("a tiny plus", "incl.
# charges", the English term of the glossary). Everything else is the same list.
# a letter, as \p{L} (the standard `re` has no property classes): a word character that is not a digit or an underscore
WORD = re.compile(r"(?<![^\W\d_])(" + "|".join(FRENCH_WORDS) + r")(?![^\W\d_])", re.I)
# French on purpose: the brand, the name of the French language, the terms of the French market the English texts keep
# (Action Logement and Foncière Logement are French institutions, as LLI and Pinel are French schemes; a département is a
# French administrative division, kept as it is in the settings and the safety figures)
KEPT = re.compile(r"Affût|Français|Action Logement|Foncière Logement|[Dd]épartements?|\b(?:DPE|LLI|Pinel|VEFA|viager|Kaplan-Meier|T[1-6]|F[1-6])\b")


def french_in(text: str):
    """Port of frenchIn() of i18n_scan.mjs: 'accent', 'word "x"' or None."""
    s = KEPT.sub(" ", text)
    if ACCENTS.search(s):
        return "accent"
    m = re.search(r"\s", s.strip()) and WORD.search(s)
    return f'word "{m.group(1)}"' if m else None


# Content that is French whatever the language of the page: left out of the scan by its container, never by sentence.
CONTENT = ", ".join([
    "[lang]:not(html)",                                    # a name written in its own language ("Français")
    "svg text",                                                  # chart labels read data: town names, station names
    ".card .title", ".card .city", ".card .ai-sum", ".card .facts-line .city", ".fcard .title", ".fcard .city",
    "#sheet h1", "#sheet .desc", "#sheet .ai-sum", "#sheet .addr", "#sheet .evidence", "#sheet .ev", "#sheet blockquote",
    "#sheet .gallery", "#sheet .photos",                         # the listing's own pictures (alt = its title)
    ".note-text", ".note-by b", ".status-by b",                  # notes of the household, its members' names
    "#map-list .mini .t", "#map-list .mini .city",
    ".cmp-id .t", ".cmp-id .title", ".cmp-id .city",
    ".dr-side", ".dr-descs", ".dr-link",                         # the two listings of a duplicate case
    ".ac-place", "#fc-list", "#fs-list",                         # town names, the listing sites' names
    ".qs-flat", ".qs-title",
    "img", "input", "textarea",
])


OUTSIDE = re.compile(r"^https?://(?!127\.0\.0\.1[:/])")
EMPTY = {"css": "text/css", "js": "application/javascript"}


# The JSON paths of the API that hold content: listing data (town, address, title, description, agency), the names of the
# places around a flat and of the stations and lines of a journey, what the household wrote (its name, its members',
# its destinations', its own criteria). The labels of the server's registry are NOT content: they stay in the scan.
CONTENT_PATH = re.compile(r"(\.(city|address|title|description|summary|agency|agency_name|street|district|quote|text|evidence|heating)$"
                          r"|\.area\.\w+\.name$|\.legs\[\]\.(from|to|line|short|name)$|\.(lines|stops|stations)(\[\])?$|\bstations\[\]\.(name|lines\[\])$"
                          r"|^\.name$|\.(members|destinations)\[\]\.(name|display_name|label)$|\.household$|\.region\.label$|\.emphasis_lines\[\]$)")


def collect(page):
    """Every visible text node and title / aria-label / placeholder / alt, outside the content containers:
    [{path, kind, text}]. Open <details> are expanded first (their text is on the page)."""
    return page.evaluate("""(skip) => {
      document.querySelectorAll('details').forEach(d => { d.open = true; });
      const out = [], seen = new Set();
      const path = el => { const parts = []; for (let e = el; e && e !== document.body && parts.length < 6; e = e.parentElement) {
          if (e.id) { parts.unshift('#' + e.id); break; }
          const c = [...e.classList].slice(0, 2).join('.'); parts.unshift(e.tagName.toLowerCase() + (c ? '.' + c : '')); } return parts.join(' > '); };
      const visible = el => { const box = el.tagName === 'OPTION' ? (el.closest('select') || el) : el; return box.checkVisibility({ visibilityProperty: true }); };
      const push = (el, kind, text) => { const k = path(el) + '|' + kind + '|' + text; if (!seen.has(k)) { seen.add(k); out.push({ path: path(el), kind, text }); } };
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n; (n = w.nextNode());) {
        const text = n.nodeValue.replace(/\\s+/g, ' ').trim(), el = n.parentElement;
        if (!text || !el || el.closest('script, style, noscript') || el.closest(skip) || !visible(el)) continue;
        push(el, 'text', text);
      }
      for (const el of document.body.querySelectorAll('[title], [aria-label], [placeholder], [alt]')) {
        if (el.closest(skip) || !visible(el)) continue;
        for (const a of ['title', 'aria-label', 'placeholder', 'alt']) { const v = el.getAttribute(a); if (v && v.trim()) push(el, a, v.replace(/\\s+/g, ' ').trim()); }
      }
      for (const el of document.body.querySelectorAll('svg title')) { const v = el.textContent.trim(); if (v && !el.closest(skip) && el.ownerSVGElement.checkVisibility()) push(el, 'svg title', v); }
      return out; }""", CONTENT)


class Run:
    """What one browser context saw: the findings by view, the console, the strings of the API's answers."""

    def __init__(self):
        self.findings: list[dict] = []
        self.errors: list[str] = []
        self.warnings: list[str] = []          # i18n: messages of the console
        self.api = ""                           # every string of the JSON answers of the API, joined
        self.names: set[str] = set()
        self._mask = None

    def attach(self, page):
        watch(page, self.errors)
        page.on("console", lambda m: self.warnings.append(m.text) if m.text.startswith("i18n:") else None)

        def on_response(r):
            if r.status != 200 or "127.0.0.1" not in r.url or "json" not in (r.headers.get("content-type") or ""):
                return
            try:
                body = r.json()
            except Exception:                  # noqa: BLE001 (an answer cut short by a navigation)
                return
            self.learn(body, "")
        page.on("response", on_response)

    def learn(self, v, path, mine=False):
        """Every string of an answer of the API goes to `api` (where French texts of the server are told from the page's
        own); the ones that are CONTENT (a town, an address, a name of a shop or a station, what the household wrote)
        also go to `names`, and are taken out of the text before the scan. `mine`: inside a criterion the household wrote."""
        if isinstance(v, str):
            if len(v) > 2:
                self.api += squash(v) + "\n"
                if (mine or CONTENT_PATH.search(path)) and len(v) < 400:
                    self.names.add(v)
        elif isinstance(v, dict):
            mine = mine or v.get("kind") == "custom" or (isinstance(v.get("id"), str) and v["id"].startswith("x_"))
            for k, x in v.items():
                self.learn(x, f"{path}.{k}", mine)
        elif isinstance(v, list):
            for x in v:
                self.learn(x, path + "[]", mine)

    def scan(self, page, where):
        """Scan what is shown now; the findings are filed under `where`."""
        n = 0
        for item in collect(page):
            if re.fullmatch(r"[“«].*[”»]", item["text"]):      # a quotation of the listing's own text
                continue
            text = self.mask().sub(" ", item["text"])
            why = french_in(text)
            if not why:
                continue
            f = {**item, "where": where, "why": why, "server": self.from_server(text)}
            if not any(x["path"] == f["path"] and x["text"] == f["text"] and x["kind"] == f["kind"] for x in self.findings):
                self.findings.append(f)
                n += 1
        return n

    def mask(self):
        """One regular expression with every content string, longest first, whole words only, case ignored (a badge writes a label in lower case)."""
        if self._mask is None or self._mask[0] != len(self.names):
            alt = "|".join(re.escape(n) for n in sorted(self.names, key=len, reverse=True)) or "(?!)"
            self._mask = (len(self.names), re.compile(r"(?<![^\W\d_])(?:" + alt + r")(?![^\W\d_])", re.I))
        return self._mask[1]

    def from_server(self, text):
        """True when every French piece of this text is, word for word, in an answer of the API: the server wrote it."""
        french = []
        for sentence in re.split(r"[.!?]\s", squash(self.mask().sub(" ", text))):
            sentence = sentence.strip(" .…")
            if not sentence or not french_in(sentence):
                continue
            pieces = [p.strip(" .…") for p in re.split(r"[;:()·→,“”\"]|\s[-–]\s", sentence)]
            french.append(sentence in self.api or all(p in self.api for p in pieces if p and french_in(p)))
        return bool(french) and all(french)


def squash(text: str) -> str:
    """Compared texts: spaces of every kind as one, none before ; : ! ?, lower case (the server's French typography)."""
    return re.sub(r"\s+([;:!?])", r"\1", re.sub(r"[\s\u00a0\u202f]+", " ", text)).lower()


def show(f):
    return f'[{f["where"]}] {f["path"]} ({f["kind"]}, {f["why"]}): {f["text"][:110]!r}'


def show_server(f):
    """A warning without the numbers (the same text on forty cards is one warning)."""
    return re.sub(r"\d+(?:[.,]\d+)?", "N", f'{f["path"].split(" > ")[-2:] and " > ".join(f["path"].split(" > ")[-3:])} ({f["kind"]}): {f["text"][:100]!r}')


def new_run(browser, base, profile="p2", lang="en", **kw):
    """A context and a page in English (or French), with its run."""
    locale = {"en": "en-GB", "fr": "fr-FR"}[lang]
    ctx = new_ctx(browser, profile=profile, locale=locale, extra_http_headers={"Accept-Language": {"en": "en-GB,en;q=0.9", "fr": "fr-FR,fr;q=0.9"}[lang]},
                  viewport=kw.pop("viewport", {"width": 1400, "height": 900}), **kw)
    # every request that leaves 127.0.0.1 (web fonts, map library, tiles) is answered here, empty: nothing goes out
    ctx.route(OUTSIDE, lambda r: r.fulfill(status=200, content_type=EMPTY.get(r.request.url.split("?")[0].rsplit(".", 1)[-1], "text/plain"), body=""))
    page = ctx.new_page()
    run = Run()
    run.attach(page)
    try:       # the stations and lines are content (the page reads this answer for the map only): learn them now
        run.learn(ctx.request.get(base + "api/reference", timeout=30000).json(), "")
    except Exception:  # noqa: BLE001
        pass
    return ctx, page, run


def settle(page, ms=500):
    page.wait_for_timeout(ms)


def try_view(run, page, where, fn):
    """One view of the walk. A view that cannot be reached is a failure of the check (the page changed), not a pass."""
    try:
        fn()
        n = run.scan(page, where)
        print(f"        {where}: {n} French finding(s)", flush=True)
    except Exception as e:  # noqa: BLE001
        check(False, f"[walk] {where}: view reachable ({str(e).splitlines()[0][:160]})")


def open_menu(page):
    if page.locator("#account-pop").is_hidden():
        page.locator("#account-btn").click(); page.wait_for_selector("#account-pop:not([hidden])")


def close_account(page):
    if page.locator("#account").is_visible():
        page.locator("#account-close").click(); settle(page, 400)


def main_view(page, base):
    """Back to the plain list: dialogs shut, no filter."""
    page.keyboard.press("Escape"); settle(page, 150)
    if page.locator("#account").is_visible():
        close_account(page)
    if page.locator("#sheet.open").count():
        page.locator("#sheet-close").click(); settle(page, 450)


def start_main(tmp: Path, name: str, members=bc_auth.TWO):
    srv, base = bc_members.start(tmp, name, members)
    return srv, base


# ------------------------------------------------------------------------------------------------------------- walk
def walk(browser, tmp, servers):
    L = "[walk]"
    srv, base = start_main(tmp, "walk"); servers.append(srv)
    ctx, page, run = new_run(browser, base)
    page.goto(base); wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "en" and page.evaluate("import('./static/js/i18n.js').then(m => m.getLang())") == "en",
          f"{L} the page opens in English (lang en)")

    # the scanner itself: a French sentence is found, the same inside a content container is not, English is not
    page.evaluate("""() => { const b = document.body; const add = (cls, text, host = b) => { const p = document.createElement('p'); p.className = cls; p.textContent = text; host.append(p); };
      add('canary', 'Voici une annonce pour le foyer'); add('canary-en', 'Here is a listing for the household');
      const n = document.createElement('div'); n.className = 'note-text'; b.append(n); add('canary', 'Une note écrite par le foyer', n); }""")
    run.scan(page, "canary")
    seen = [f["text"] for f in run.findings if f["where"] == "canary" and "canary" in f["path"] or f["text"].startswith(("Voici", "Une note", "Here is"))]
    check(seen == ["Voici une annonce pour le foyer"], f"{L} the scanner finds a French sentence, skips content containers and English ({seen})")
    page.evaluate("document.querySelectorAll('.canary, .canary-en, .note-text').forEach(e => e.remove())")
    run.findings.clear()

    def lst():
        settle(page)
    try_view(run, page, "list", lst)

    def sort_menu():
        page.locator("#sort-key").click(); page.wait_for_selector("#sort-key-list", state="visible"); settle(page, 200)
    try_view(run, page, "sort menu", sort_menu)
    page.keyboard.press("Escape"); settle(page, 200)

    def filters():
        page.locator("#filters-toggle").click(); page.wait_for_selector("#fsheet:not([hidden])"); settle(page, 600)
    try_view(run, page, "filters", filters)
    # a few choices, so that the chips and the count line say something
    try:
        page.locator("#fst-new, #fst-contacted").first.click(); settle(page, 300)
    except Exception:  # noqa: BLE001
        pass
    try_view(run, page, "filters (some chosen)", lambda: settle(page, 200))
    page.keyboard.press("Escape"); settle(page, 400)

    def search():
        page.fill("#f-text", "xyz zzz nothing"); settle(page, 900)
    try_view(run, page, "search with no result", search)
    page.fill("#f-text", ""); settle(page, 600)

    def score_panel():
        page.locator("#panel-toggle").click(); page.wait_for_selector("#panel.open, #panel[data-open], body.panel-open", timeout=3000); settle(page, 600)
    try_view(run, page, "score settings", score_panel)
    try:
        page.locator("#panel-toggle").click(); settle(page, 300)
    except Exception:  # noqa: BLE001
        pass

    def details(i):
        def go():
            main_view(page, base)
            page.locator("#cards .card .body .price").nth(i).click()
            page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000); settle(page, 900)
        return go
    for i in (0, 1, 2, 5):
        try_view(run, page, f"details of card {i}", details(i))
    main_view(page, base)

    def status_and_note():
        details(3)()
        page.locator("#sheet select.chip-select").select_option(index=2); settle(page, 700)
        page.fill("#sheet textarea.notes", "A note for the test"); page.locator("#sheet .notes-box .btn").click(); settle(page, 900)
    try_view(run, page, "status changed, note added", status_and_note)
    main_view(page, base)

    def photos():
        page.locator("#cards .card .thumb-open").first.click(); page.wait_for_selector(".gallery-full:not([hidden])", timeout=8000); settle(page, 500)
    try_view(run, page, "photo gallery", photos)
    page.keyboard.press("Escape"); settle(page, 300)
    main_view(page, base)

    # compare
    def compare():
        for i in range(3):
            page.locator("#cards .card").nth(i).locator(".cmp-tog").click()
        settle(page, 400)
    try_view(run, page, "compare tray", compare)

    def compare_page():
        codes = page.evaluate("window.__compare.selection()")
        page.evaluate("c => { location.hash = '#comparer=' + c.join(','); }", codes)
        page.wait_for_function("() => document.querySelectorAll('#compare th.cmp-id').length >= 2 && !document.querySelector('#compare td.loading')", timeout=15000); settle(page, 500)
    try_view(run, page, "compare page", compare_page)
    page.evaluate("location.hash = ''"); settle(page, 500)
    page.evaluate("localStorage.clear()")

    # favourites
    def favourites():
        page.locator("#cards .card .fav").first.click(); settle(page, 400)
        page.locator("#tabbtn-fav").click(); page.wait_for_selector("#fav-cards .fcard"); settle(page, 500)
    try_view(run, page, "favourites", favourites)

    def map_tab():
        page.locator("#tabbtn-map").click(); settle(page, 1500)
    try_view(run, page, "map", map_tab)

    def map_peek():
        page.locator("#map-list .mini").first.click(); page.wait_for_selector("#map-peek:not([hidden])", timeout=8000); settle(page, 500)
    try_view(run, page, "map: a flat chosen", map_peek)

    def market():
        page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200)
    try_view(run, page, "market", market)

    def questions():
        page.locator("#tabbtn-questions").click(); page.wait_for_selector("#questions .qs-step", timeout=15000); settle(page, 600)
    try_view(run, page, "questions", questions)
    steps = page.evaluate("[...document.querySelectorAll('#questions .qs-step')].map(b => b.id)")
    for sid in steps:
        def step(sid=sid):
            page.locator(f"#{sid}").click(); settle(page, 700)
        try_view(run, page, f"questions {sid}", step)
    check(any(s == "q-step-duo" for s in steps), f"{L} the questions have a duo step ({steps})")
    page.locator("#tabbtn-list").click(); settle(page, 300)

    # account menu, My account, household settings, assistant
    def menu():
        open_menu(page); settle(page, 200)
    try_view(run, page, "account menu", menu)

    def account():
        open_menu(page); page.locator("#acct-account").click(); page.wait_for_selector("#acct-myname", timeout=8000); settle(page, 800)
    try_view(run, page, "my account", account)

    def account_made():
        page.locator("#acct-token-label").fill("my token"); page.locator("#acct-token-create").click(); page.wait_for_selector("#acct-token-secret", timeout=8000)
        page.locator("#acct-inv-create").click(); page.wait_for_selector("#acct-inv-link", timeout=8000); settle(page, 500)
    try_view(run, page, "my account (token and invitation made)", account_made)
    close_account(page)

    def settings():
        open_menu(page); page.locator("#acct-settings").click(); page.wait_for_selector("#settings-root .set-page h1", timeout=10000)
        page.wait_for_selector("#set-etat .set-dl", timeout=10000); settle(page, 2000)
    try_view(run, page, "household settings", settings)
    close_account(page)

    def assistant():
        open_menu(page); page.locator("#acct-assistant").click(); page.wait_for_selector("#account-body .as-log, #account-body .as-state, #account-body [class*='as-']", timeout=10000); settle(page, 1200)
    try_view(run, page, "assistant", assistant)
    close_account(page)

    def wizard():
        page.evaluate("sessionStorage.removeItem('appart.setup.later')")
        page.evaluate("window.__appart.S.household.setup = { done: false, missing: ['zone'] }")
        page.evaluate("""import('./static/js/accountview.js').then(m => m.maybeOpenSetup({ household: window.__appart.S.household, me: window.__appart.S.meResp, reload: async () => {} }))""")
        page.wait_for_selector("#setup-root .setup-chat, #setup-root .setup-card", timeout=10000); settle(page, 1200)
    try_view(run, page, "setup wizard", wizard)
    try:
        open_menu_reopened = False
        page.locator("#setup-root .setup-later").click(); settle(page, 600)
        _ = open_menu_reopened
    except Exception:  # noqa: BLE001
        pass
    # the menu entry of a household not set up yet
    def menu_setup():
        open_menu(page); settle(page, 200)
    try_view(run, page, "account menu (setup pending)", menu_setup)
    page.keyboard.press("Escape")
    report_findings(run, "walk")
    ctx.close()

    # duplicate review, on its own fixture (the demo has no pair to review)
    dups_walk(browser, tmp, servers)
    # the buy mode
    buy_walk(browser, tmp, servers)


def dups_walk(browser, tmp, servers):
    from test_dups import build_cases
    db = tmp / "dups.db"
    env = {"AFFUT_DB": str(db), "AFFUT_DASHBOARD_DB": str(tmp / "dups-dash.db"), "APPART_DEDUP_FORCE": "1"}
    srv = bc.Server("dash.app:app", env); servers.append(srv)
    base = f"http://127.0.0.1:{srv.port}/"
    build_cases(db, photos_base=base + "static/brand/icons/")
    ctx, page, run = new_run(browser, base)
    page.goto(base); wait_cards(page)

    def review():
        page.locator("#dups-badge").wait_for(state="visible", timeout=10000)
        page.click("#dups-badge"); page.wait_for_selector("#dupreview .dr-facts, #dupreview .dr-empty, #dupreview .dr-rows", timeout=10000); settle(page, 800)
    try_view(run, page, "duplicate review", review)

    def decided():
        page.evaluate("location.hash = '#doublons-tranches'"); settle(page, 900)
    try_view(run, page, "duplicate review (decided)", decided)
    report_findings(run, "walk")
    ctx.close()


def buy_walk(browser, tmp, servers):
    if not (bc_buy.DEMO / "var" / "appart.db").exists():
        bc.skip("[walk] buy mode", f"the buy demo is missing ({bc_buy.DEMO}); build it with make_demo_data.py --out ../demo/build-buy --kind buy")
        return
    d = tmp / "buy"; d.mkdir()
    srv = bc_buy.Server(d); servers.append(srv)
    base = srv.base
    ctx, page, run = new_run(browser, base, profile=None)
    page.goto(base); wait_cards(page)
    try_view(run, page, "buy: list", lambda: settle(page))

    def filters():
        page.locator("#filters-toggle").click(); page.wait_for_selector("#fsheet:not([hidden])"); settle(page, 600)
    try_view(run, page, "buy: filters", filters)
    page.keyboard.press("Escape"); settle(page, 400)

    def details():
        page.locator("#cards .card .body .price").first.click()
        page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000); settle(page, 900)
    try_view(run, page, "buy: details", details)
    page.locator("#sheet-close").click(); settle(page, 450)

    def market():
        page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200)
    try_view(run, page, "buy: market", market)
    page.locator("#tabbtn-list").click(); settle(page, 300)

    def settings():
        page.locator("#account-btn").click(); page.wait_for_selector("#account-pop:not([hidden])"); page.locator("#acct-settings").click()
        page.wait_for_selector("#settings-root .set-page h1", timeout=10000); page.wait_for_selector("#set-etat .set-dl", timeout=10000); settle(page, 1500)
    try_view(run, page, "buy: household settings", settings)
    report_findings(run, "walk")
    ctx.close()


WALKS: list[Run] = []


def report_findings(run: Run, tag: str):
    """The walk's verdict for one context: failures for the page's own French, warnings for the server's, none for the
    console."""
    own = [f for f in run.findings if not f["server"]]
    srv = [f for f in run.findings if f["server"]]
    for f in own:
        check(False, f"[{tag}] French in the page: {show(f)}")
    if SERVER_PENDING:
        for f in srv:
            SERVER_WARNINGS.append(show_server(f))
    else:
        for f in srv:
            check(False, f"[{tag}] French from the server: {show(f)}")
    check(not own and (SERVER_PENDING or not srv), f"[{tag}] no French left in the page's own texts ({len(own)} finding(s); {len(srv)} from the server)")
    errors = bc._own(run.errors)
    check(not errors, f"[{tag}] no console error, no failed request: {errors[:3]}")
    check(not run.warnings, f"[{tag}] no `i18n:` warning (missing or unknown key): {sorted(set(run.warnings))[:5]}")
    run.findings.clear(); run.errors.clear(); run.warnings.clear()


SERVER_WARNINGS: list[str] = []


# --------------------------------------------------------------------------------------------------------------- lang
def lang_section(browser, tmp, servers):
    L = "[lang]"
    srv, base = start_main(tmp, "lang"); servers.append(srv)
    for locale, accept, want in (("en-GB", "en-GB,en;q=0.9", "en"), ("fr-FR", "fr-FR,fr;q=0.9", "fr"), ("de-DE", "de-DE,de;q=0.9", "fr")):
        ctx = new_ctx(browser, profile="p2", locale=locale, extra_http_headers={"Accept-Language": accept})
        page = ctx.new_page(); page.goto(base); wait_cards(page)
        got = page.evaluate("document.documentElement.lang")
        check(got == want, f"{L} browser {locale}: <html lang> = {want!r} (got {got!r})")
        ctx.close()
    # the first supported language of a longer Accept-Language (the browser's locale option replaces the header, so: plain requests)
    for accept, want in (("de-DE,de;q=0.9,en;q=0.5", "en"), ("fr;q=0.4,en-GB;q=0.8", "en"), ("de", "fr"), ("en;q=0", "fr")):
        with urllib.request.urlopen(urllib.request.Request(base + "auth/login", headers={"Accept-Language": accept}), timeout=30) as r:
            m = re.search(r'<html lang="(\w+)"', r.read().decode())
        check(m and m.group(1) == want, f"{L} login page, Accept-Language {accept!r}: <html lang> = {want!r} (got {m and m.group(1)!r})")
    # the member's choice wins over the browser, in both directions
    for choice, locale, accept in (("fr", "en-GB", "en-GB,en;q=0.9"), ("en", "fr-FR", "fr-FR,fr;q=0.9")):
        patch(base, "p2", {"language": choice})
        ctx = new_ctx(browser, profile="p2", locale=locale, extra_http_headers={"Accept-Language": accept})
        page = ctx.new_page(); page.goto(base); wait_cards(page)
        got = page.evaluate("document.documentElement.lang")
        check(got == choice, f"{L} member's choice {choice!r} against a {locale} browser: <html lang> = {choice!r} (got {got!r})")
        title = page.locator("#tabbtn-list").inner_text()
        check(title == ("Listings" if choice == "en" else "Annonces"), f"{L} the tabs are written in {choice} ({title!r})")
        ctx.close()
    patch(base, "p2", {"language": None})


def patch(base, member, body):
    """PATCH api/household/members/{id} as that member (the checks' signed opener)."""
    req = urllib.request.Request(base + f"api/household/members/{member}", data=json.dumps({**body, "profile": member}).encode(), method="PATCH",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


# ------------------------------------------------------------------------------------------------------------ switch
def switch(browser, tmp, servers):
    L = "[switch]"
    srv, base = start_main(tmp, "switch"); servers.append(srv)
    # login page: the links write the cookie, the page comes back in that language
    ctx = new_ctx(browser, profile=None, locale="fr-FR", extra_http_headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    page = ctx.new_page(); page.goto(base + "auth/login")
    page.wait_for_selector("#langs button")
    check(page.evaluate("document.documentElement.lang") == "fr" and page.locator("#langs button").count() == 2,
          f"{L} login page: French for a French browser, two language buttons")
    page.locator("#langs button[lang=en]").click(); page.wait_for_function("document.documentElement.lang === 'en'", timeout=8000)
    cookie = [c for c in ctx.cookies() if c["name"] == "affut_lang"]
    check(cookie and cookie[0]["value"] == "en", f"{L} login page: the English button sets the cookie affut_lang=en ({cookie[:1]})")
    check(page.locator("#langs button[lang=en]").get_attribute("aria-pressed") == "true" and page.locator("#providers a").first.inner_text().startswith("Continue with"),
          f"{L} login page: English shown, the provider button reads 'Continue with …'")
    page.reload(); page.wait_for_selector("#langs button")
    check(page.evaluate("document.documentElement.lang") == "en", f"{L} login page: still English after a reload")
    page.locator("#langs button[lang=fr]").click(); page.wait_for_function("document.documentElement.lang === 'fr'", timeout=8000)
    check([c["value"] for c in ctx.cookies() if c["name"] == "affut_lang"] == ["fr"], f"{L} login page: back to French, the cookie follows")
    ctx.close()

    # signed in: the account-menu switch, stored for the member
    ctx = new_ctx(browser, profile="p2", locale="fr-FR", extra_http_headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    open_menu(page)
    check(page.locator("#acct-lang button").count() == 2 and page.locator("#acct-lang button[data-lang=fr]").get_attribute("aria-pressed") == "true",
          f"{L} account menu: a switch with both languages, French pressed")
    with page.expect_navigation(timeout=15000):
        page.locator("#acct-lang button[data-lang=en]").click()
    wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "en" and page.locator("#tabbtn-market").inner_text() == "Market", f"{L} account menu: English after the switch (tab {page.locator('#tabbtn-market').inner_text()!r})")
    page.reload(); wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "en", f"{L} still English after a reload")
    open_menu(page)
    check(page.locator("#acct-lang button[data-lang=en]").get_attribute("aria-pressed") == "true", f"{L} account menu: English is the pressed one")
    ctx.close()
    # a new browser of the same member, French: still English (stored per member)
    ctx = new_ctx(browser, profile="p2", locale="fr-FR", extra_http_headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    page = ctx.new_page(); page.goto(base); wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "en", f"{L} a new context of the same member with a French browser: English (stored per member)")
    check(page.locator("#tabbtn-list").inner_text() == "Listings", f"{L} … and the page is written in English ({page.locator('#tabbtn-list').inner_text()!r})")
    # the other member is not affected
    ctx2 = new_ctx(browser, profile="p1", locale="fr-FR", extra_http_headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    p2 = ctx2.new_page(); p2.goto(base); wait_cards(p2)
    check(p2.evaluate("document.documentElement.lang") == "fr", f"{L} the other member (French browser) still reads French")
    ctx2.close()
    # back to French
    open_menu(page)
    with page.expect_navigation(timeout=15000):
        page.locator("#acct-lang button[data-lang=fr]").click()
    wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "fr" and page.locator("#tabbtn-list").inner_text() == "Annonces", f"{L} switched back to French")
    ctx.close()
    ctx = new_ctx(browser, profile="p2", locale="en-GB", extra_http_headers={"Accept-Language": "en-GB,en;q=0.9"})
    page = ctx.new_page(); page.goto(base); wait_cards(page)
    check(page.evaluate("document.documentElement.lang") == "fr", f"{L} stored French wins over an English browser")
    ctx.close()
    check(not bc._own(errors), f"{L} no page error: {bc._own(errors)[:2]}")


# ------------------------------------------------------------------------------------------------------------ market
MARKET_SHOWN = "(() => { try { return localStorage.getItem('appart.marketShown'); } catch { return null; } })()"
CHIPS = "[...document.querySelectorAll('#market-legend .mk-chip')].map(b => [b.dataset.key, b.dataset.name, b.getAttribute('aria-pressed')])"


def open_market(page, dim):
    page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile"); settle(page, 300)
    bc.pick(page, "#market-dim", dim); page.wait_for_selector("#market-legend .mk-chip"); settle(page, 300)


def market_section(browser, tmp, servers):
    """The curves ticked on the Market page are kept by key: a change of language keeps them (static/js/series.js)."""
    L = "[market]"
    srv, base = start_main(tmp, "market"); servers.append(srv)
    ctx = new_ctx(browser, profile="p2", locale="fr-FR", extra_http_headers={"Accept-Language": "fr-FR,fr;q=0.9"})
    page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    # a choice stored by an older page, by its French names (two price bands ticked, one name of nothing): made keys
    page.evaluate("localStorage.setItem('appart.marketShown', JSON.stringify({ price: ['moins de 1 200 €', 'loyer inconnu', 'Ville inconnue'] }))")
    open_market(page, "price")
    chips = page.evaluate(CHIPS)
    on = sorted(k for k, _, p in chips if p == "true")
    check(on == ["low", "unknown"], f"{L} an older stored choice (French names) is read: the same two bands ticked ({chips})")
    stored = json.loads(page.evaluate(MARKET_SHOWN) or "{}")
    check(stored.get("price", [None])[:2] == ["low", "unknown"], f"{L} … and written back as keys ({stored})")
    # tick one more band in French
    page.locator("#market-legend .mk-chip[data-key=mid1]").click(); settle(page, 300)
    fr_value = page.evaluate(MARKET_SHOWN)
    fr_chips = page.evaluate(CHIPS)
    check(sorted(k for k, _, p in fr_chips if p == "true") == ["low", "mid1", "unknown"], f"{L} French: three bands ticked ({fr_chips})")
    # switch to English with the account menu: the same bands are ticked, the stored value has not changed
    open_menu(page)
    with page.expect_navigation(timeout=15000):
        page.locator("#acct-lang button[data-lang=en]").click()
    page.wait_for_selector("#splash", state="hidden", timeout=15000)      # back on the Market tab (the address keeps it)
    open_market(page, "price")
    en_chips = page.evaluate(CHIPS)
    check(page.evaluate("document.documentElement.lang") == "en" and sorted(k for k, _, p in en_chips if p == "true") == ["low", "mid1", "unknown"],
          f"{L} English: the same three bands ticked ({en_chips})")
    check([n for _, n, _ in en_chips] != [n for _, n, _ in fr_chips], f"{L} … under their English names")
    check(page.evaluate(MARKET_SHOWN) == fr_value, f"{L} the stored value is identical in French and in English ({fr_value})")
    # untick in English, back to French: still the same choice
    page.locator("#market-legend .mk-chip[data-key=low]").click(); settle(page, 300)
    en_value = page.evaluate(MARKET_SHOWN)
    open_menu(page)
    with page.expect_navigation(timeout=15000):
        page.locator("#acct-lang button[data-lang=fr]").click()
    page.wait_for_selector("#splash", state="hidden", timeout=15000)
    open_market(page, "price")
    back = page.evaluate(CHIPS)
    check(sorted(k for k, _, p in back if p == "true") == ["mid1", "unknown"] and page.evaluate(MARKET_SHOWN) == en_value,
          f"{L} back in French: the choice made in English is kept ({back})")
    # junk in storage: no error, the default choice
    page.evaluate("localStorage.setItem('appart.marketShown', '\"junk\"')")
    page.reload(); page.wait_for_selector("#splash", state="hidden", timeout=15000); open_market(page, "price")
    check(all(p == "true" for _, _, p in page.evaluate(CHIPS)), f"{L} junk stored: every band ticked, the default")
    ctx.close()
    check(not bc._own(errors), f"{L} no page error: {bc._own(errors)[:2]}")


# ----------------------------------------------------------------------------------------------------------- formats
MONEY = {"en": re.compile(r"^(≈\s?)?€\d{1,3}(,\d{3})*$"), "fr": re.compile(r"^(≈\s?)?\d{1,3}([   ]\d{3})*[  ]€$")}
DATES = {"en": re.compile(r"\b(\d{2}/\d{2}/\d{4}|\d{1,2} (January|February|March|April|May|June|July|August|September|October|November|December) \d{4})\b"),
         "fr": re.compile(r"\b(\d{2}/\d{2}/\d{4}|\d{1,2} (janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre) \d{4})\b")}


def formats(browser, tmp, servers):
    L = "[formats]"
    srv, base = start_main(tmp, "formats"); servers.append(srv)
    for lang in ("en", "fr"):
        ctx, page, run = new_run(browser, base, lang=lang)
        page.goto(base); wait_cards(page); settle(page, 600)
        price = page.evaluate("""() => { const b = [...document.querySelectorAll('#cards .card .price')].map(e => e.firstChild && e.firstChild.nodeType === 3 ? e.firstChild.nodeValue.trim() : '').filter(Boolean);
            return b.slice(0, 40); }""")
        ok = [p for p in price if MONEY[lang].match(p)]
        check(len(price) > 5 and len(ok) >= len(price) * 0.8, f"{L} {lang}: card prices written like {'€1,250' if lang == 'en' else '1 250 €'} ({len(ok)}/{len(price)}; e.g. {price[:3]})")
        big = [p for p in price if re.search(r"\d{1,3}[ ,  ]\d{3}", p)]
        check(bool(big), f"{L} {lang}: at least one price above 999 shows its thousands separator ({big[:2]})")
        # the sentence under the price and the facts line
        facts = page.evaluate("[...document.querySelectorAll('#cards .card .facts-line')].slice(0, 3).map(e => e.innerText)")
        check(all("m²" in f for f in facts), f"{L} {lang}: the facts line keeps m² ({facts[:1]})")
        # real dates: the details of a card, the market, the notes
        page.locator("#cards .card .body .price").first.click(); page.wait_for_selector("#sheet .sheet-col", timeout=10000); settle(page, 900)
        texts = page.evaluate("document.querySelector('#sheet').innerText")
        sheet_dates = [m.group(0) for m in DATES[lang].finditer(texts)]
        page.locator("#sheet-close").click(); settle(page, 450)
        page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200)
        mtext = page.evaluate("document.querySelector('#market').innerText")
        market_dates = [m.group(0) for m in DATES[lang].finditer(mtext)]
        mprices = [m.group(0) for m in re.finditer(r"€\s?\d[\d,]*|\d[\d   ]*\s?€", mtext)]
        check(sheet_dates or market_dates, f"{L} {lang}: a date written like {'26/11/2026 or 26 November 2026' if lang == 'en' else '26/11/2026 or 26 novembre 2026'} on the details or the market ({(sheet_dates + market_dates)[:3]})")
        sprices = re.findall(r"€\d{1,3},\d{3}\b|\b\d{1,3}\u202f\d{3} €", texts)
        right = [x for x in sprices if (x.startswith("€") if lang == "en" else x.endswith("€"))]
        check(sprices and len(right) == len(sprices), f"{L} {lang}: the details write euros above 999 the {lang} way ({sprices[:3]})")
        # the unit helpers on a fixed date and amount (the same code as the page's)
        got = page.evaluate("""import('./static/js/i18n.js').then(m => [m.money(1250), m.date(new Date(2026, 10, 26), 'date'), m.date(new Date(2026, 10, 26), 'long'), m.pct(0.42), m.num(1234.5, 1)])""")
        want = {"en": ["€1,250", "26/11/2026", "26 November 2026", "42%", "1,234.5"], "fr": ["1 250 €", "26/11/2026", "26 novembre 2026", "42 %", "1 234,5"]}[lang]
        norm = lambda xs: [x.replace(" ", " ").replace(" ", " ") for x in xs]
        check(norm(got) == norm(want), f"{L} {lang}: money / date / percent / number of i18n.js: {got}")
        ctx.close()


# -------------------------------------------------------------------------------------------------------------- gloss
GLOSS = """() => [...document.querySelectorAll('abbr.ac')].map(a => ({ text: a.textContent.trim(), tip: a.dataset.tip || '', nested: !!(a.parentElement && a.parentElement.closest('abbr')) || !!a.querySelector('abbr'),
  attrs: [...a.attributes].some(x => /[<>]/.test(x.value)), visible: a.checkVisibility() }))"""


def gloss_check(page, where, minimum, L, hover=False):
    page.evaluate("document.querySelectorAll('details').forEach(d => { d.open = true; })")
    items = page.evaluate(GLOSS)
    shown = [i for i in items if i["visible"]]
    check(len(shown) >= minimum, f"{L} {where}: {len(shown)} glossary term(s) on the page (at least {minimum})")
    check(all("<" not in i["tip"] and ">" not in i["tip"] and not i["attrs"] for i in items), f"{L} {where}: no markup in any hover")
    check(not any(i["nested"] for i in items), f"{L} {where}: no term inside another")
    check(all(i["tip"].strip() and i["text"] for i in items), f"{L} {where}: every term has a text and a hover text")
    if hover and shown:
        # the tip shows what the term says, as text: its definition may mention other terms and must not show markup
        ok = True
        loc = page.locator("abbr.ac")
        some = [loc.nth(k) for k in range(loc.count()) if loc.nth(k).is_visible()][:4]
        for a in some:
            a.scroll_into_view_if_needed(); a.hover(); page.wait_for_timeout(150)
            tip = page.locator("#tip")
            ok = ok and tip.is_visible() and tip.inner_text().strip() == (a.get_attribute("data-tip") or "").strip() and "<" not in tip.inner_text() and tip.locator("*").count() == 0
        check(ok and some, f"{L} {where}: hovering a term shows its definition as plain text (the first {len(some)} of {len(shown)})")
    return shown


def gloss_section(browser, tmp, servers):
    L = "[gloss]"
    srv, base = start_main(tmp, "gloss"); servers.append(srv)
    for lang in ("en", "fr"):
        ctx, page, run = new_run(browser, base, lang=lang)
        page.goto(base); wait_cards(page); settle(page, 500)
        gloss_check(page, f"{lang} list", 0, L)
        # the score settings: the glossary words in the help texts
        page.locator("#panel-toggle").click(); settle(page, 800)
        shown = gloss_check(page, f"{lang} score settings", 3, L, hover=True)
        terms = {i["text"] for i in shown}
        if lang == "en":
            check(not (terms & {"charges comprises", "CC", "hors charges", "HC", "médiane", "censurées", "seuils"}) and terms & {"incl. charges", "excl. charges", "hard limits"},
                  f"{L} en score settings: the terms are the English ones ({sorted(terms)[:6]})")
        else:
            check(terms & {"charges comprises", "hors charges", "seuils", "CC", "HC"}, f"{L} fr score settings: the terms are the French ones ({sorted(terms)[:6]})")
        page.locator("#panel-toggle").click(); settle(page, 500)
        page.locator("#cards .card .body .price").first.click(); page.wait_for_selector("#sheet .sheet-col", timeout=10000); settle(page, 900)
        gloss_check(page, f"{lang} details", 0, L)
        page.locator("#sheet-close").click(); settle(page, 450)
        page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200)
        shown = gloss_check(page, f"{lang} market", 1, L, hover=True)
        if lang == "en":
            terms = {i["text"] for i in shown}
            check(not (terms & {"médiane", "censurées", "Kaplan-Meier "}), f"{L} en market: the terms are the English ones ({sorted(terms)[:6]})")
        page.locator("#tabbtn-list").click(); settle(page, 300)
        page.locator("#filters-toggle").click(); page.wait_for_selector("#fsheet:not([hidden])"); settle(page, 500)
        gloss_check(page, f"{lang} filters", 0, L)
        page.keyboard.press("Escape"); settle(page, 300)
        check(not bc._own(run.errors) and not run.warnings, f"{L} {lang}: no console error, no i18n warning {(bc._own(run.errors) + run.warnings)[:2]}")
        ctx.close()
    # the buy glossary
    if (bc_buy.DEMO / "var" / "appart.db").exists():
        d = tmp / "gloss-buy"; d.mkdir()
        bsrv = bc_buy.Server(d); servers.append(bsrv)
        for lang in ("en", "fr"):
            ctx, page, run = new_run(browser, bsrv.base, profile=None, lang=lang)
            page.goto(bsrv.base); wait_cards(page); settle(page, 400)
            page.locator("#panel-toggle").click(); settle(page, 800)
            gloss_check(page, f"{lang} buy score settings", 1, L, hover=True)
            page.locator("#panel-toggle").click(); settle(page, 400)
            page.locator("#tabbtn-market").click(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200)
            gloss_check(page, f"{lang} buy market", 1, L, hover=True)
            ctx.close()


# -------------------------------------------------------------------------------------------------------------- phone
def phone(browser, tmp, servers):
    L = "[phone]"
    srv, base = start_main(tmp, "phone"); servers.append(srv)
    for scheme in ("light", "dark"):
        ctx, page, run = new_run(browser, base, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, color_scheme=scheme, user_agent=bc.PHONE_UA)
        page.goto(base); wait_cards(page); settle(page, 600)
        W = f"{L} {scheme}"

        def flat(where):
            o = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            wide = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(e => e.checkVisibility() && e.getBoundingClientRect().right > innerWidth + 1 && !e.closest('.cards, #map, .map-wrap, svg, .cmp-scroll, table, .tabs, .scroller, .strip')).slice(0, 3).map(e => e.tagName + '.' + e.className)""")
            check(o, f"{W}: {where}: no horizontal scroll (scrollWidth {page.evaluate('document.documentElement.scrollWidth')} / {page.evaluate('innerWidth')})" + ("" if o else f"; wide: {wide}"))
        flat("list")
        check(page.evaluate("document.documentElement.lang") == "en", f"{W}: English")
        lum = page.evaluate("""() => { const [r, g, b] = getComputedStyle(document.body).backgroundColor.match(/[\\d.]+/g).slice(0, 3).map(Number); return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255; }""")
        check(lum < 0.35 if scheme == "dark" else lum > 0.65, f"{W}: the theme is applied (page background lightness {lum:.2f})")
        page.locator("#filters-toggle").tap(); page.wait_for_selector("#fsheet:not([hidden])"); settle(page, 600); flat("filters"); page.locator("#fsheet-close").tap(); settle(page, 500)
        page.locator("#cards .card .body .price").first.tap(); page.wait_for_selector("#sheet .sheet-col", timeout=10000); settle(page, 900); flat("details")
        page.locator("#sheet-close").tap(); settle(page, 500)
        page.locator("#tabbtn-fav").tap(); settle(page, 600); flat("favourites")
        page.locator("#tabbtn-market").tap(); page.wait_for_selector("#market .tile", timeout=15000); settle(page, 1200); flat("market")
        page.locator("#tabbtn-questions").tap(); page.wait_for_selector("#questions .qs-step", timeout=15000); settle(page, 800); flat("questions")
        page.locator("#tabbtn-list").tap(); settle(page, 300)
        page.locator("#account-btn").tap(); page.wait_for_selector("#account-pop:not([hidden])"); settle(page, 300); flat("account menu")
        page.locator("#acct-settings").tap(); page.wait_for_selector("#settings-root .set-page h1", timeout=10000); page.wait_for_selector("#set-etat .set-dl", timeout=10000); settle(page, 1800)
        flat("household settings")
        inner = page.evaluate("(() => { const b = document.querySelector('#account'); return b.scrollWidth <= b.clientWidth + 1; })()")
        check(inner, f"{W}: settings: the dialog itself does not scroll sideways")
        errors = bc._own(run.errors)
        check(not errors and not run.warnings, f"{W}: no console error and no i18n warning ({(errors + run.warnings)[:3]})")
        ctx.close()


def main():
    SHOTS = bc.SHOTS
    SHOTS.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="affut-i18n-"))
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    servers: list = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for name, fn in (("walk", walk), ("lang", lang_section), ("switch", switch), ("market", market_section), ("formats", formats), ("gloss", gloss_section), ("phone", phone)):
                if only in ("", name):
                    print(f"== {name}", flush=True)
                    fn(browser, tmp, servers)
            browser.close()
    finally:
        for s in servers:
            s.stop()
    for s in bc.SKIPPED:
        print("  SKIP  " + s)
    if SERVER_WARNINGS:
        print(f"\nSERVER_PENDING (SERVER_PENDING = {SERVER_PENDING}): {len(SERVER_WARNINGS)} French text(s) written by the server, listed as warnings:")
        for w in sorted(set(SERVER_WARNINGS)):
            print("  WARN  " + w)
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} checks passed, {len(failed)} failed, {len(set(SERVER_WARNINGS))} server warning(s).")
    for w in failed:
        print("  FAIL  " + w)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    os.chdir(WEB)
    main()
