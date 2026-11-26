"""Real-browser check of the page for 1..N members (Playwright Chromium, headless). Starts its own servers and stops them.

    uv run python tests/browser_check_members.py [single|four|viewer|expired]

single: a household of one (Alice): never "l'autre", no comparison with another member, no other score.
four:   Alice (owner), Bruno, Chloé (members), David (viewer), seen by Bruno: whom to compare with, the authors' filter,
        one colour per member.
viewer: David: no control that writes, "Voir avec la formule de" (the owner's by default), another member's formula.
settings: Alice (owner) opens « Réglages du foyer » (settingsview.js) from the account menu, follows its « Mon
        compte » link (#compte), lands on #compte from outside, and the first-run wizard (setupview.js) opens by itself
        when the household is not set up, then closes on « Je réglerai plus tard ».
expired: the session ends while the page is open: the next call goes to the sign-in page, which brings the page back.
Data: the demo database (browser_check.REAL_DB) when it has listings, else the fixture. Sessions: browser_check_auth.
Exit code 1 when a check fails.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
import browser_check_auth as bc_auth  # noqa: E402
from browser_check import check, new_ctx, wait_cards, watch, no_junk, overflow, shot  # noqa: E402

WEB = bc.WEB
OTHER = re.compile(r"l['’]autre|autre profil|vous deux", re.I)


def start(tmp: Path, name: str, members):
    """A server of its own on the demo data (else the fixture) with these members."""
    env = {"AFFUT_DASHBOARD_DB": str(tmp / f"{name}-dash.db")}
    if bc.real_count() > 0:
        env["AFFUT_DB"] = str(bc.REAL_DB)
        ref = bc.REAL_DB.parent.parent / "data"
        if (ref / "stations.json").exists():
            env.update({"AFFUT_DATA_DIR": str(ref), "AFFUT_ROUTING_DIR": str(ref)})
        srv = bc.Server("dash.app:app", env, members)
    else:
        import fixture
        db = tmp / f"{name}.db"
        env["AFFUT_DB"] = str(db)
        srv = bc.Server("dash.app:app", env, members)
        fixture.build(db, photos_base=f"http://127.0.0.1:{srv.port}/static/brand/icons/")
    return srv, f"http://127.0.0.1:{srv.port}/"


def open_menu(page):
    page.locator("#account-btn").click(); page.wait_for_selector("#account-pop:not([hidden])")


def close_menu(page):
    page.keyboard.press("Escape"); page.wait_for_timeout(150)


def single(browser, tmp, servers):
    srv, base = start(tmp, "single", bc_auth.ONE); servers.append(srv)
    for width in (1400, 390):
        L = f"[un membre {width}]"
        ctx = new_ctx(browser, profile="m_alice", viewport={"width": width, "height": 900 if width > 400 else 844}, is_mobile=width < 400, has_touch=width < 400)
        page = ctx.new_page(); errors = []; watch(page, errors)
        page.goto(base); wait_cards(page)
        st = page.evaluate("(() => { const S = window.__appart.S; return { me: S.me, profile: S.profile, peer: S.peer, other: S.groups.filter(g => g.other).length }; })()")
        check(st == {"me": "m_alice", "profile": "m_alice", "peer": None, "other": 0}, f"{L} session d'Alice, sa formule, personne avec qui comparer : {st}")
        text = page.evaluate("document.body.innerText")
        check(not OTHER.search(text), f"{L} jamais « l'autre » ni « vous deux » sur la liste" + (f" : …{OTHER.search(text).group(0)}…" if OTHER.search(text) else ""))
        check(page.locator("#cards .card .other-score, #cards .card .score-other").count() == 0, f"{L} pas de second score sur les cartes")
        page.locator("#filters-toggle").click(); page.wait_for_timeout(400)
        ftext = page.locator("#fsheet").inner_text()
        check(not OTHER.search(ftext) and "Score de" not in ftext, f"{L} filtres : pas de score d'un autre membre ni d'écart entre vous")
        page.keyboard.press("Escape"); page.wait_for_timeout(300)
        open_menu(page)
        pop = page.locator("#account-pop").inner_text()
        check("Alice" in pop and "Propriétaire" in pop and page.locator("#acct-peer").count() == 0 and page.locator("#acct-lens").count() == 0,
              f"{L} menu du compte : Alice, propriétaire, sans « Comparer avec » ni « Voir avec la formule de »")
        close_menu(page)
        no_junk(page, f"{L} liste")
        check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
        shot(page, f"members-single-{width}")
        check(not bc._own(errors), f"{L} aucune erreur de la page : {bc._own(errors)[:2]}")
        ctx.close()


def four(browser, tmp, servers):
    srv, base = start(tmp, "four", bc_auth.FOUR); servers.append(srv)
    L = "[quatre membres, Bruno]"
    ctx = new_ctx(browser, profile="m_bruno", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    st = page.evaluate("(() => { const S = window.__appart.S; return [S.me, S.profile, S.peer]; })()")
    check(st[0] == "m_bruno" and st[1] == "m_bruno" and st[2] in ("m_alice", "m_chloe"), f"{L} sa formule, comparée par défaut avec un autre membre qui note : {st}")
    open_menu(page)
    opts = page.locator("#acct-peer option").all_inner_texts()
    check(sorted(opts) == ["Alice", "Chloé"], f"{L} « Comparer avec » : les membres qui notent, sans lui ni la lecture seule ({opts})")
    page.locator("#acct-peer").select_option("m_chloe"); page.wait_for_timeout(500)
    stored = page.evaluate("localStorage.getItem('appart.peer.m_bruno')")
    check(page.evaluate("window.__appart.S.peer") == "m_chloe" and stored and "m_chloe" in stored, f"{L} Chloé choisie, gardée pour la prochaine visite ({stored})")
    close_menu(page)
    page.wait_for_timeout(300)
    text = page.evaluate("document.body.innerText")
    check("Chloé" in text and not re.search(r"l['’]autre profil", text), f"{L} le second score et les libellés nomment Chloé")
    # colours: one per member, distinct
    cls = page.evaluate("import('./static/js/store.js').then(m => ['m_alice', 'm_bruno', 'm_chloe', 'm_david'].map(id => m.memberClass(id)))")
    cols = page.evaluate("(cls) => cls.map(c => { const e = document.createElement('i'); e.className = 'ini ' + c; document.body.append(e); const v = getComputedStyle(e).backgroundColor; e.remove(); return v; })", cls)
    check(len(set(cls)) == 4 and len(set(cols)) == 4, f"{L} une couleur par membre : {cls}")
    # the authors' filter: the members (not "moi / l'autre")
    page.locator("#filters-toggle").click(); page.wait_for_timeout(450)
    ftext = page.locator("#fsheet").inner_text()
    check(not re.search(r"l['’]autre", ftext), f"{L} filtres : aucun « l'autre » avec quatre membres")
    by = page.evaluate("[...document.querySelectorAll('#fsheet [id^=\"fby-\"], #fsheet [data-who]')].map(e => e.textContent.trim()).filter(Boolean)")
    if by:
        check(any("Alice" in b for b in by) and any("Chloé" in b for b in by), f"{L} filtre par auteur : un choix par membre ({by[:6]})")
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    no_junk(page, f"{L} liste")
    shot(page, "members-four")
    check(not bc._own(errors), f"{L} aucune erreur de la page : {bc._own(errors)[:2]}")
    ctx.close()
    viewer(browser, base)


def viewer(browser, base):
    for width in (1400, 390):
        L = f"[lecture seule, David {width}]"
        ctx = new_ctx(browser, profile="m_david", viewport={"width": width, "height": 900 if width > 400 else 844}, is_mobile=width < 400, has_touch=width < 400)
        page = ctx.new_page(); errors = []; watch(page, errors); writes = []
        page.on("request", lambda r: writes.append(f"{r.method} {r.url}") if r.method in ("POST", "PUT", "PATCH", "DELETE") else None)
        page.goto(base); wait_cards(page)
        st = page.evaluate("(() => { const S = window.__appart.S; return [S.me, S.profile]; })()")
        check(st == ["m_david", "m_alice"], f"{L} vu avec la formule de la propriétaire par défaut : {st}")
        n_w = page.evaluate("""[...document.querySelectorAll('#cards .fav, #cards .chip-select:not(.status-ro), #cards textarea.notes, #panel-toggle, #save')]
          .filter(e => e.checkVisibility({ visibilityProperty: true })).length""")
        check(n_w == 0 and page.evaluate("document.body.classList.contains('read-only')"), f"{L} aucun contrôle qui écrit : étoile, statut, note, formule ({n_w} visibles)")
        if width > 400:
            bc.open_detail(page)
            n_d = page.evaluate("[...document.querySelectorAll('#sheet .fav, #sheet select.chip-select, #sheet textarea, #sheet .rate button:not([disabled])')].filter(e => e.checkVisibility({ visibilityProperty: true })).length")
            check(n_d == 0, f"{L} fiche : ni étoile, ni statut, ni note, ni appréciation modifiables ({n_d})")
            page.keyboard.press("Escape"); page.wait_for_timeout(400)
        open_menu(page)
        opts = page.locator("#acct-lens option").all_inner_texts()
        check(sorted(opts) == ["Alice", "Bruno", "Chloé"] and page.locator("#acct-readonly").is_visible(), f"{L} « Voir avec la formule de » : les membres qui notent ({opts}), accès en lecture seule dit")
        s0 = page.evaluate("window.__appart.S.groups.slice(0, 40).map(g => Math.round(g.result.score * 10)).join()")
        page.locator("#acct-lens").select_option("m_bruno"); page.wait_for_timeout(600)
        st2 = page.evaluate("[window.__appart.S.profile, localStorage.getItem('appart.lens.m_david')]")
        check(st2[0] == "m_bruno" and st2[1] and "m_bruno" in st2[1], f"{L} formule de Bruno choisie et gardée ({st2})")
        close_menu(page)
        check(not writes, f"{L} aucune écriture envoyée au serveur ({writes[:3]})")
        no_junk(page, f"{L} liste")
        check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
        shot(page, f"members-viewer-{width}")
        check(not bc._own(errors), f"{L} aucune erreur de la page : {bc._own(errors)[:2]}")
        _ = s0
        ctx.close()


def settings(browser, tmp, servers):
    srv, base = start(tmp, "settings", bc_auth.ONE); servers.append(srv)
    L = "[réglages, Alice]"
    ctx = new_ctx(browser, profile="m_alice", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base); wait_cards(page)
    done = page.evaluate("(() => { const s = window.__appart.S.household.setup; return !!(s && s.done); })()")
    check(page.locator("#setup-root").count() == 0 if done else True, f"{L} foyer déjà réglé : l'assistant ne s'ouvre pas tout seul")
    # « Réglages du foyer »: the settings page in the account dialog
    open_menu(page); page.locator("#acct-settings").click()
    page.wait_for_selector("#settings-root .set-page h1", timeout=10000)
    h1 = page.locator("#settings-root .set-page h1").inner_text()
    check(h1 == "Réglages" and page.locator("#settings-missing").count() == 0 and page.locator("#account").is_visible(),
          f"{L} « Réglages du foyer » : la page du lot G dans la fenêtre du compte ({h1!r})")
    links = page.locator("#settings-root a[href='#compte']")
    check(links.count() >= 1, f"{L} la page des réglages renvoie à « Mon compte » par #compte ({links.count()} lien(s))")
    links.first.click(); page.wait_for_selector("#acct-myname", timeout=8000)
    check(page.locator("#account-title").inner_text() == "Mon compte" and page.locator("#settings-root").count() == 0 and "#compte" not in page.url,
          f"{L} le lien « Mon compte » ouvre le compte dans la même fenêtre, sans changer l'adresse ({page.url[len(base) - 1:][:40]!r})")
    page.locator("#account-close").click(); page.wait_for_timeout(400)
    # #compte from outside (a bookmark, the settings link in a new tab): the account over the list
    page.goto(base + "#compte"); wait_cards(page); page.wait_for_selector("#acct-myname", timeout=8000)
    check(page.locator("#account").is_visible() and page.locator("#account-title").inner_text() == "Mon compte" and "#compte" not in page.url,
          f"{L} l'adresse #compte ouvre « Mon compte » au chargement, puis l'adresse redevient celle de la liste")
    page.locator("#account-close").click(); page.wait_for_timeout(400)
    # a household not set up yet: the wizard opens by itself for the owner (maybeOpenSetup, as at start), closes when put off
    page.evaluate("sessionStorage.removeItem('appart.setup.later')")
    page.evaluate("""window.__appart.S.household.setup = { done: false, missing: ['zone'] }""")
    opened = page.evaluate("""import('./static/js/accountview.js').then(m => m.maybeOpenSetup({ household: window.__appart.S.household, me: window.__appart.S.meResp, reload: async () => {} }))""")
    page.wait_for_selector("#setup-root .setup-chat, #setup-root .setup-card", timeout=10000)   # the conversation first
    check(opened and page.locator("#account-title").inner_text() == "Premiers réglages" and page.locator("#setup-missing").count() == 0,
          f"{L} foyer pas encore réglé : l'assistant du lot G s'ouvre tout seul pour la propriétaire")
    page.locator("#setup-root .setup-later").click(); page.wait_for_timeout(700)
    later = page.evaluate("sessionStorage.getItem('appart.setup.later')")
    check(not page.locator("#account").is_visible() and later == "1", f"{L} « Je réglerai plus tard » : la fenêtre se ferme, l'assistant ne revient pas dans cet onglet")
    again = page.evaluate("""import('./static/js/accountview.js').then(m => m.maybeOpenSetup({ household: window.__appart.S.household, me: window.__appart.S.meResp, reload: async () => {} }))""")
    page.wait_for_timeout(400)
    check(again is False and not page.locator("#account").is_visible(), f"{L} remis à plus tard : pas de nouvelle ouverture dans cet onglet")
    no_junk(page, f"{L} page")
    shot(page, "members-settings")
    check(not bc._own(errors), f"{L} aucune erreur de la page : {bc._own(errors)[:2]}")
    ctx.close()


def expired(browser, tmp, servers):
    srv, base = start(tmp, "expired", bc_auth.TWO); servers.append(srv)
    L = "[session expirée]"
    ctx = new_ctx(browser, profile="p2", viewport={"width": 1400, "height": 900}); page = ctx.new_page(); errors = []; watch(page, errors)
    page.goto(base + "#tab=fav"); wait_cards(page) if page.locator("#cards .card").count() else page.wait_for_timeout(1500)
    page.locator("#tabbtn-list").click(); page.wait_for_timeout(300)
    page.evaluate("location.hash = '#x=1'")
    bc_auth.end_session(Path(srv.env["AFFUT_DASHBOARD_DB"]), "p2")
    # the next call of the page (a star) gets a 401: the sign-in page, which will bring the page back (next)
    with page.expect_navigation(timeout=10000):
        page.locator("#cards .card .fav").first.click()
    u = urlsplit(page.url)
    nxt = unquote((parse_qs(u.query).get("next") or [""])[0])
    check(u.path.endswith("/auth/login") and nxt.startswith("#"), f"{L} page de connexion, avec le retour à la page ({page.url[len(base) - 1:][:80]})")
    check(any("Fournisseur de test" in t for t in page.locator("#providers a").all_text_contents()), f"{L} la page de connexion propose le fournisseur")
    ctx.close()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="appart-members-"))
    servers = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            only = sys.argv[1] if len(sys.argv) > 1 else ""
            if only in ("", "single"):
                single(browser, tmp, servers)
            if only in ("", "four", "viewer"):
                four(browser, tmp, servers)
            if only in ("", "settings"):
                settings(browser, tmp, servers)
            if only in ("", "expired"):
                expired(browser, tmp, servers)
            browser.close()
    finally:
        for s in servers:
            s.stop()
    failed = [w for ok, w in bc.RESULTS if not ok]
    print(f"\n{len(bc.RESULTS) - len(failed)} vérifications réussies, {len(failed)} en échec.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    os.chdir(WEB)
    main()
