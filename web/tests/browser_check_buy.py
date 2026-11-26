"""Real-browser check of a household that BUYS (docs/ARCHITECTURE.md §10), on the buy demo (Playwright Chromium, headless).

Its own server on a free port (never 8767), in demo mode (AFFUT_AUTH_MODE=none, localhost only: every visitor is the
first owner, Alice), with an affut.toml of its own in a temporary directory: copies of the buy demo's databases
(demo/build-buy/var/appart.db and dashboard.db), its region files, criteria and pictures read in place. Never the live
installation. The browser contexts come from the suite's helper (browser_check.new_ctx): the listing sites are never
requested; every other request that leaves 127.0.0.1 (web fonts, map library, tiles) is answered here, empty, and
recorded.

    cd app && uv run python ../scripts/make_demo_data.py --out ../demo/build-buy --kind buy      # once
    cd web && uv run python tests/browser_check_buy.py [list|price|filters|sort|compare|settings|themes]
Screenshots go to web/screenshots/buy-*.png. Exit code 1 when a check fails.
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
import tomllib
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_check as bc  # noqa: E402
from browser_check import PHONE_UA, RESULTS, check, new_ctx, overflow, pick, val, wait_cards, watch  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
DEMO = Path(os.environ.get("AFFUT_BUY_DEMO") or REPO / "demo" / "build-buy")
SHOTS = WEB / "screenshots"
OUTSIDE = re.compile(r"^https?://(?!127\.0\.0\.1[:/])")
EMPTY = {"css": "text/css", "js": "application/javascript"}


def config(tmp: Path, port: int) -> Path:
    """An affut.toml of its own: the buy demo's household seed, copies of its two databases, its reference files,
    criteria and pictures read in place; nothing runs in the background (routing, journeys and enrichment off)."""
    (tmp / "var").mkdir(parents=True, exist_ok=True)
    for name in ("appart.db", "dashboard.db"):
        shutil.copy(DEMO / "var" / name, tmp / name)
    src = (DEMO / "affut.toml").read_text(encoding="utf-8")
    household = src[src.index("[household"):]                      # every [household.*] table of the demo
    text = (f'schema = 1\n[server]\npublic_url = "http://127.0.0.1:{port}/"\nhost = "127.0.0.1"\nport = {port}\n'
            f'[paths]\nvar_dir = "{(tmp / "var").as_posix()}"\ndata_dir = "{(DEMO / "data").as_posix()}"\n'
            f'routing_dir = "{(DEMO / "data").as_posix()}"\ncriteria_dir = "{(DEMO / "criteria").as_posix()}"\n'
            f'db = "{(tmp / "appart.db").as_posix()}"\ndashboard_db = "{(tmp / "dashboard.db").as_posix()}"\n'
            f'captures_dir = "{(DEMO / "var" / "captures").as_posix()}"\n'
            '[routing]\nenabled = false\n[journeys]\nenabled = false\n[enrich]\nenabled = false\n' + household)
    p = tmp / "affut.toml"
    p.write_text(text, encoding="utf-8")
    tomllib.loads(text)                                             # fails here, not in the server, on a bad file
    return p


class Server:
    def __init__(self, tmp: Path):
        self.port = bc.free_port()
        if self.port == 8767:                                        # the owner's live server: never
            self.port = bc.free_port()
        self.base = f"http://127.0.0.1:{self.port}/"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("APPART_", "AFFUT_"))}
        env.update(AFFUT_CONFIG=str(config(tmp, self.port)), AFFUT_AUTH_MODE="none",
                   AFFUT_SECRET_KEY=secrets.token_urlsafe(48), AFFUT_SERVICE_TOKEN="afs_" + secrets.token_urlsafe(32))
        self.log = open(tmp / "server.log", "w")
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "dash.app:app", "--host", "127.0.0.1", "--port",
                                      str(self.port), "--log-level", "warning"], cwd=WEB, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(150):
            try:
                urllib.request.urlopen(self.base + "api/me", timeout=1)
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


def context(browser, outside: list, width=1400, scheme="light"):
    """A browser context at a desktop (1400) or phone (390) width. The listing sites are blocked by new_ctx; any other
    request that leaves 127.0.0.1 is recorded and answered empty (a font, a script, a tile never reaches the network)."""
    phone = width < 500
    ctx = new_ctx(browser, profile=None, viewport={"width": width, "height": 844 if phone else 900}, color_scheme=scheme,
                  is_mobile=phone, has_touch=phone, user_agent=PHONE_UA if phone else None)
    def answer(route):
        outside.append(route.request.url)
        ext = route.request.url.split("?")[0].rsplit(".", 1)[-1]
        route.fulfill(status=200, content_type=EMPTY.get(ext, "text/css" if "fonts.googleapis" in route.request.url else "text/plain"), body="")
    ctx.route(OUTSIDE, answer)
    return ctx


def open_list(ctx, base, errors, hash_=""):
    page = ctx.new_page()
    watch(page, errors)
    page.goto(base + hash_)
    wait_cards(page)
    return page


L0 = "[achat]"
SALE_SITES = bc.BLOCKED                     # the listing sites: never a single request
# Rent-only notions a household that buys must never read (§10.3): rent, rent charges, the "all included" of a rent,
# rent caps, employer housing, housing benefit, furnished and shared rentals, the application for a lease.
RENT_WORDS = re.compile(r"loyer|charges comprises|tout compris|plafond légal|dessus du plafond|encadrement|Pinel|Action Logement|réservé aux salariés"
                        r"|\bAPL\b|\bCAF\b|hors charges|\bHC\b|\bCC\b|colocation|meublé|Candidaté", re.I)
# an amount of 0 € (never what an unknown part should show): "taxe foncière 0 €", not "1 000 €"
ZERO_EUR = re.compile(r"(?:^|[^\d   ])[   ]?0[   ]?€")
JUNK = re.compile(r"(^|[^\w])(null|undefined|NaN|\[object [A-Za-z]+\])(?!\w)")
# every title / aria-label / placeholder of the page: plain text, never markup (owner rule on hovers)
BAD_ATTR = """() => [...document.querySelectorAll('[title], [aria-label], [placeholder]')].flatMap(e => ['title', 'aria-label', 'placeholder']
  .map(a => e.getAttribute(a)).filter(v => v && /<|&lt;|&gt;|undefined|\\bnull\\b|NaN/.test(v))).slice(0, 3).join(' | ')"""
NB = lambda t: re.sub(r"[  ]", " ", t or "")


def words_ok(text: str, zero=True) -> str:
    """'' when the text holds no rent-only word, no junk value and (zero) no 0 €; else the first offending excerpt.
    zero=False for the settings, whose hints state real defaults ("apport 0 €")."""
    for rx in (RENT_WORDS, JUNK) + ((ZERO_EUR,) if zero else ()):
        m = rx.search(text)
        if m:
            return NB(text[max(0, m.start() - 50):m.end() + 40]).replace("\n", " | ")
    return ""


def api(base, path):
    import json
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read())


def monthly(l: dict, fin: dict, energy_on: bool) -> float:
    """The monthly cost of a sale, written again here from docs/ARCHITECTURE.md §10.2 (not the page's code)."""
    price = l["price"]
    pct = fin.get("notary_pct_new") if l.get("new_build") is True else fin.get("notary_pct")
    fees = price * (pct or 0) / 100
    capital = max(0.0, price + fees - (fin.get("down_payment") or 0))
    r, n = fin["rate_pct"] / 1200, round(fin["years"] * 12)
    pay = capital / n if r == 0 else capital * r / (1 - (1 + r) ** -n)
    total = pay + capital * (fin.get("insurance_pct") or 0) / 1200
    total += (l.get("condo_fees_year") or 0) / 12 + (l.get("property_tax_year") or 0) / 12
    if energy_on:
        total += l.get("energy_cost_month") or 0
    return total


def euros_in(text: str) -> list[int]:
    """Every amount in euros of a text, as integers: "≈ 2 077 € par mois" -> [2077]."""
    return [int(re.sub(r"\D", "", m)) for m in re.findall(r"(\d[\d   ]*)\s?€(?!/)", text)]


# the cards on screen with what the page knows of them (its own data, read only)
CARDS = """() => { const S = window.__appart.S; return [...document.querySelectorAll('#cards .card')].map(c => { const g = S.byKey.get(c.dataset.key), l = g.l;
  return { key: g.key, code: g.code || l.code, price: l.price, price_m2: l.price_m2, surface: l.surface, new_build: l.new_build, condo_fees_year: l.condo_fees_year,
    property_tax_year: l.property_tax_year, energy_cost_month: l.energy_cost_month, total_cost_month: l.total_cost_month, sale_kind: l.sale_kind, deal: l.deal,
    block: c.querySelector('.body .price') ? c.querySelector('.body .price').innerText : '', parts: c.querySelector('.cost-parts') ? c.querySelector('.cost-parts').innerText : '',
    text: c.innerText }; }); }"""
ENERGY_ON = "() => !(window.__appart.S.settings._off || []).includes('energy_cost')"


def finish(page, L, errors, outside, where):
    """The end of every pass: no console or page error, no listing site asked, no page wider than the screen."""
    sites = sorted({u for u in outside if SALE_SITES.match(u)})
    check(not errors, f"{L} {where} : aucune erreur de console ni de page" + (": " + " | ".join(errors[:3]) if errors else ""))
    check(not sites, f"{L} {where} : aucune requête vers un site d'annonces" + (": " + ", ".join(sites[:3]) if sites else ""))


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.wait_for_timeout(400)
    page.screenshot(path=str(SHOTS / f"buy-{name}.png"), full_page=full)


# ---- list: the cards of a sale ------------------------------------------------------------------------------------
def list_section(browser, srv, hh):
    L = f"{L0}[liste 1400 clair]"
    outside, errors = [], []
    ctx = context(browser, outside)
    page = open_list(ctx, srv.base, errors)
    cards = page.evaluate(CARDS)
    check(len(cards) >= 20 and all(c["deal"] == "buy" for c in cards), f"{L} {len(cards)} cartes, toutes des ventes (deal « buy »)")
    check(all(c["total_cost_month"] is None for c in cards),
          f"{L} l'API ne donne pas de coût par mois d'une vente (total_cost_month nul) : la page le calcule (deal.js buyCost)")
    fin, energy_on = hh["finance"], page.evaluate(ENERGY_ON)
    bad_cost, bad_price, bad_m2 = [], [], []
    for c in cards:
        block = NB(c["block"])
        shown = euros_in(block.split("par mois")[0]) if "par mois" in block else []
        want = monthly(c, fin, energy_on)
        if not shown or abs(shown[0] - want) > 1:
            bad_cost.append(f"{c['code']} : {shown[:1]} au lieu de {round(want)}")
        if c["price"] and f"{c['price']:,}".replace(",", " ") + " €" not in block:
            bad_price.append(c["code"])
        m2 = c["price_m2"] if c["price_m2"] is not None else (round(c["price"] / c["surface"]) if c["price"] and c["surface"] else None)
        if m2 is not None and f"{m2:,}".replace(",", " ") + " €/m²" not in block:
            bad_m2.append(c["code"])
    check(not bad_cost, f"{L} chaque carte : « ≈ … € par mois » = le coût du §10.2 recalculé ici (prêt, assurance, charges, taxe, énergie), à 1 € près"
          + (": " + "; ".join(bad_cost[:3]) if bad_cost else f" ({len(cards)} cartes)"))
    check(not bad_price and not bad_m2, f"{L} chaque carte : prix de vente et prix au m² sous le coût par mois"
          + (f" : manquent {bad_price[:3]} {bad_m2[:3]}" if bad_price or bad_m2 else ""))
    unknown_tax = [c for c in cards if c["property_tax_year"] is None]
    known_tax = [c for c in cards if c["property_tax_year"] is not None]
    check(unknown_tax and all("taxe foncière non précisée" in NB(c["parts"]) for c in unknown_tax)
          and all(re.search(r"taxe foncière \d", NB(c["parts"])) for c in known_tax),
          f"{L} taxe foncière : « non précisée » sur les {len(unknown_tax)} cartes qui ne la donnent pas, son montant sur les {len(known_tax)} autres")
    condo = [c for c in cards if c["condo_fees_year"] is not None]
    check(condo and all(re.search(r"charges copro \d", NB(c["parts"])) for c in condo)
          and all("charges copro non précisées" in NB(c["parts"]) for c in cards if c["condo_fees_year"] is None),
          f"{L} charges de copropriété : leur part par mois sur les {len(condo)} cartes qui les donnent, « non précisées » sinon")
    bad = [f"{c['code']} : …{w}…" for c in cards if (w := words_ok(c["text"]))]
    check(not bad, f"{L} cartes : aucun loyer, « charges comprises », « tout compris », plafond, logement réservé, APL, meublé ; ni null, NaN, undefined, 0 €"
          + (": " + " ; ".join(bad[:3]) if bad else ""))
    body = page.locator("main").inner_text() if page.locator("main").count() else page.locator("body").inner_text()
    w = words_ok(body)
    check(not w, f"{L} page de la liste entière : aucun mot de location ni valeur vide" + (f" : …{w}…" if w else ""))
    attrs = page.evaluate(BAD_ATTR)
    check(not attrs, f"{L} titres et aria-label en texte simple, sans balise ni valeur vide" + (f" : {attrs}" if attrs else ""))
    check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
    shot(page, "liste-desktop-clair")
    finish(page, L, errors, outside, "liste")
    ctx.close()


# ---- price block of the detail ------------------------------------------------------------------------------------
def open_card_detail(page, key, tap=False):
    loc = page.locator(f'#cards .card[data-key="{key}"] .body .price')
    loc.scroll_into_view_if_needed()
    (loc.tap if tap else loc.click)()
    page.wait_for_selector("#sheet.open"); page.wait_for_selector("#sheet .sheet-col", timeout=10000); page.wait_for_timeout(500)


def close_detail(page, tap=False):
    (page.locator("#sheet-close").tap if tap else page.locator("#sheet-close").click)()
    page.wait_for_timeout(450)


# the text of the open sheet, without the listing's own description (untrusted text, may say anything) and without the
# mini-map (its library is not served here: no CDN request, so it says why it is missing)
SHEET_TEXT = """() => { const out = [...document.querySelectorAll('#sheet .desc, #sheet .ai-text, #sheet .mini-map')]; out.forEach(e => { e.dataset.was = e.style.display; e.style.display = 'none'; });
  const t = document.querySelector('#sheet').innerText; out.forEach(e => { e.style.display = e.dataset.was; delete e.dataset.was; }); return t; }"""
COST_TABLE = "() => [...document.querySelectorAll('#sheet .cost-table tr')].map(r => [...r.cells].map(c => c.innerText))"


def price_section(browser, srv, hh):
    L = f"{L0}[fiche 1400 clair]"
    outside, errors = [], []
    ctx = context(browser, outside)
    page = open_list(ctx, srv.base, errors)
    cards, fin, energy_on = page.evaluate(CARDS), hh["finance"], page.evaluate(ENERGY_ON)
    picks = [("sans taxe foncière", next((c for c in cards if c["property_tax_year"] is None), None)),
             ("complète", next((c for c in cards if c["property_tax_year"] is not None and c["condo_fees_year"] is not None and c["energy_cost_month"] is not None), None))]
    for what, c in picks:
        if c is None:
            bc.skip(f"{L} fiche {what}", "aucune carte de ce genre dans le premier lot")
            continue
        open_card_detail(page, c["key"])
        head = NB(page.locator("#sheet .sheet-head .price").inner_text())
        want = monthly(c, fin, energy_on)
        got = euros_in(head.split("par mois")[0])
        check(got and abs(got[0] - want) <= 1 and f"{c['price']:,}".replace(",", " ") + " €" in head,
              f"{L} fiche {what} ({c['code']}) : en tête « ≈ {got[:1]} € par mois », le prix de vente dessous (attendu ≈ {round(want)} €)")
        rows = {NB(r[0]): NB(r[1]) for r in page.evaluate(COST_TABLE) if len(r) == 2}
        names = ["Prix", "Prix au m²", "Mensualité du prêt", "Assurance emprunteur", "Charges de copropriété", "Énergie, estimée", "Taxe foncière"]
        total_key = next((k for k in rows if k.startswith("Coût par mois estimé")), None)
        check(all(n in rows for n in names) and total_key and euros_in(rows[total_key]) and abs(euros_in(rows[total_key])[0] - want) <= 1,
              f"{L} fiche {what} : tableau du coût, ligne par ligne ({', '.join(rows)})")
        if c["property_tax_year"] is None:
            check(rows.get("Taxe foncière") == "non précisée" and total_key == "Coût par mois estimé, incomplet",
                  f"{L} fiche {what} : taxe foncière « {rows.get('Taxe foncière')} », total dit incomplet (« {total_key} »)")
        else:
            tax = euros_in(rows.get("Taxe foncière", ""))
            check(tax and abs(tax[0] - c["property_tax_year"] / 12) <= 1 and total_key == "Coût par mois estimé",
                  f"{L} fiche {what} : taxe foncière {tax[:1]} € par mois (soit {c['property_tax_year']} € par an / 12), total complet")
        condo = euros_in(rows.get("Charges de copropriété", ""))
        check((c["condo_fees_year"] is None and rows.get("Charges de copropriété") == "non précisées") or (condo and abs(condo[0] - c["condo_fees_year"] / 12) <= 1),
              f"{L} fiche {what} : charges de copropriété « {rows.get('Charges de copropriété')} » (par an : {c['condo_fees_year']})")
        w = words_ok(page.evaluate(SHEET_TEXT))
        check(not w, f"{L} fiche {what} : aucun mot de location (loyer, charges comprises, meublé, plafond…), ni null, NaN, undefined, 0 €" + (f" : …{w}…" if w else ""))
        facts = page.evaluate("() => [...document.querySelectorAll('#sheet dl.facts dt')].map(e => e.textContent)")
        hist = page.evaluate("() => [...document.querySelectorAll('#sheet h3')].map(e => e.textContent)")
        check("Prix" in facts and "Meublé" not in facts and "Loyer" not in facts and "Historique du prix" in hist,
              f"{L} fiche {what} : « L'essentiel » donne le prix, ni loyer ni meublé ; « Historique du prix »")
        attrs = page.evaluate(BAD_ATTR)
        check(not attrs, f"{L} fiche {what} : titres et aria-label en texte simple" + (f" : {attrs}" if attrs else ""))
        shot(page, f"fiche-{'sans-taxe' if c['property_tax_year'] is None else 'complete'}-desktop-clair")
        close_detail(page)
    finish(page, L, errors, outside, "fiches")
    ctx.close()


# ---- filters: price, price per m², sale kinds ---------------------------------------------------------------------
# the flats the list shows with no filter (live, not cut, not discarded) with what a filter reads, from the page's data
LIVE = """async () => { const S = window.__appart.S, { stateOf } = await import('./static/js/store.js');
  return S.groups.filter(g => g.status !== 'removed' && stateOf(g).status !== 'ecarte').map(g => ({ key: g.key, cut: !!g.result.cut, cuts: g.result.cuts,
    price: g.l.price, price_m2: g.l.price_m2, surface: g.l.surface, sale_kind: g.l.sale_kind, new_build: g.l.new_build, condo_fees_year: g.l.condo_fees_year,
    property_tax_year: g.l.property_tax_year, energy_cost_month: g.l.energy_cost_month, score: g.result.score })); }"""
SHEET_N = "() => { const t = document.getElementById('fsheet-count').textContent.replace(/[\\s\\u202f\\u00a0]/g, ''); const m = t.match(/\\d+/); return m ? +m[0] : 0; }"


def set_num(page, sel, value):
    page.locator(sel).fill(str(value)); page.locator(sel).blur(); page.wait_for_timeout(350)


def filters_section(browser, srv, width=1400):
    phone = width < 500
    L = f"{L0}[filtres {width} clair]"
    outside, errors = [], []
    ctx = context(browser, outside, width)
    page = open_list(ctx, srv.base, errors)
    hit = lambda sel: (page.locator(sel).tap() if phone else page.locator(sel).click())
    rows = page.evaluate(LIVE)
    live = [r for r in rows if not r["cut"]]
    hit("#filters-toggle"); page.wait_for_timeout(500)
    ids = page.evaluate("() => [...document.querySelectorAll('#fsheet input[id], #fsheet button[id]')].map(e => e.id)")
    check(all(i in ids for i in ("fn-price-max", "fn-price_m2-max", "fn-cost-max", "ff-plain_sale", "ff-new_build"))
          and not any(i.startswith(("fn-rent", "fn-ppm", "ff-capped", "ff-furnished", "ff-employer")) for i in ids),
          f"{L} panneau : prix, prix au m², coût par mois estimé, « Vente classique », « Logement neuf » ; aucun filtre de loyer, de plafond ni de meublé")
    w = words_ok(page.locator("#fsheet").inner_text())
    check(not w, f"{L} panneau des filtres : aucun mot de location" + (f" : …{w}…" if w else ""))
    n0 = page.evaluate(SHEET_N)
    check(n0 == len(live), f"{L} sans filtre : « Voir {n0} appartements » = les {len(live)} ventes en ligne qui passent les seuils")
    cap = 400000
    if not phone:
        set_num(page, "#fn-price-max", cap)
    else:
        set_num(page, "#fn-price-max", cap)
    n1, want1 = page.evaluate(SHEET_N), len([r for r in live if r["price"] is not None and r["price"] <= cap])
    check(0 < n1 < n0 and n1 == want1, f"{L} prix jusqu'à {cap} € : {n1} appartements (attendu {want1}, sur {n0})")
    set_num(page, "#fn-price_m2-max", 5000)
    m2 = lambda r: r["price_m2"] if r["price_m2"] is not None else (r["price"] / r["surface"] if r["price"] and r["surface"] else None)
    n2, want2 = page.evaluate(SHEET_N), len([r for r in live if r["price"] is not None and r["price"] <= cap and m2(r) is not None and m2(r) <= 5000])
    check(n2 == want2 and n2 <= n1, f"{L} et prix au m² jusqu'à 5 000 € : {n2} appartements (attendu {want2})")
    hit("#fsheet-count"); page.wait_for_timeout(600)
    shown = page.evaluate("() => [...document.querySelectorAll('#cards .card')].map(c => window.__appart.S.byKey.get(c.dataset.key).l.price)")
    check(shown and all(p is not None and p <= cap for p in shown), f"{L} la liste filtrée ne montre que des prix jusqu'à {cap} € ({len(shown)} cartes, le plus cher {max(shown) if shown else '?'} €)")
    chips = page.locator("#active-filters").inner_text() if page.locator("#active-filters").is_visible() else ""
    check("Prix" in chips and "€" in chips and not words_ok(chips), f"{L} pastilles des filtres actifs : « {NB(chips).replace(chr(10), ' | ')[:120]} »")
    shot(page, f"filtres-prix-{'mobile' if phone else 'desktop'}")
    check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
    # sale kinds: viager and sold with a tenant are cut by default (the cut « ventes classiques seulement », §10.3)
    special = [r for r in rows if r["sale_kind"] in ("viager", "occupied")]
    check(special and all(r["cut"] and any(("viager" in c or "vendu loué" in c) for c in r["cuts"]) for r in special),
          f"{L} les {len(special)} ventes en viager ou vendues louées sont exclues par le seuil « ventes classiques », raison dite ({special[0]['cuts'][:1] if special else ''})")
    if not phone:
        hit("#filters-toggle"); page.wait_for_timeout(450)
        hit("#fsheet-reset"); page.wait_for_timeout(350)
        check(page.evaluate(SHEET_N) == n0, f"{L} « Réinitialiser » : de nouveau {n0} appartements")
        page.locator("#f-cut").evaluate("e => e.click()"); page.wait_for_timeout(400)
        n3, want3 = page.evaluate(SHEET_N), len(rows)
        check(n3 == want3 and n3 >= n0 + len(special), f"{L} « Afficher les exclues par les seuils » : {n3} appartements, dont les ventes particulières (attendu {want3})")
        hit("#ff-plain_sale"); page.wait_for_timeout(400)
        n4, want4 = page.evaluate(SHEET_N), len([r for r in rows if r["sale_kind"] == "standard"])
        check(n4 == want4 and n4 == n3 - len([r for r in rows if r["sale_kind"] not in ("standard",)]),
              f"{L} filtre « Vente classique » : {n4} appartements, viager et vendu loué retirés (attendu {want4})")
        hit("#fsheet-count"); page.wait_for_timeout(500)
        keys = set(page.evaluate("() => [...document.querySelectorAll('#cards .card')].map(c => c.dataset.key)"))
        check(not any(r["key"] in keys for r in special), f"{L} aucune carte de viager ni de vente louée avec « Vente classique »")
        # the badge of a special sale, once the cut ones are shown and the flag is off again: price order (a viager is cheap)
        hit("#filters-toggle"); page.wait_for_timeout(400); hit("#ff-plain_sale"); page.wait_for_timeout(300); hit("#fsheet-count"); page.wait_for_timeout(400)
        check(page.evaluate("() => window.__appart.S.view.flags.length") == 0, f"{L} « Vente classique » de nouveau désactivé")
        pick(page, "#sort-key", "price"); page.wait_for_timeout(400)
        find = """(keys) => { for (const k of keys) { const c = document.querySelector(`#cards .card[data-key="${k}"]`); if (c) return c.querySelector('.badges') ? c.querySelector('.badges').innerText : ''; } return null; }"""
        badge = page.evaluate(find, [r["key"] for r in special])
        for _ in range(8):
            if badge is not None or not page.locator("#more-btn").is_visible():
                break
            page.locator("#more-btn").click(); page.wait_for_timeout(400)
            badge = page.evaluate(find, [r["key"] for r in special])
        check(badge is not None and ("viager" in badge.lower() or "vendu loué" in badge.lower()),
              f"{L} carte d'une vente particulière (exclues affichées) : badge « {NB(badge or 'carte introuvable').replace(chr(10), ' | ')[:120]} »")
    finish(page, L, errors, outside, "filtres")
    ctx.close()


# ---- sort: price, price per m², monthly cost ----------------------------------------------------------------------
def sort_section(browser, srv, hh):
    L = f"{L0}[tri 1400 clair]"
    outside, errors = [], []
    ctx = context(browser, outside)
    page = open_list(ctx, srv.base, errors)
    rows = [r for r in page.evaluate(LIVE) if not r["cut"]]
    fin, energy_on = hh["finance"], page.evaluate(ENERGY_ON)
    opts = page.evaluate("() => [...document.querySelectorAll('#sort-key-list [data-value]')].map(o => [o.dataset.value, o.textContent])")
    keys = [k for k, _ in opts]
    check(all(k in keys for k in ("price", "price_m2", "cost")) and not any(k in keys for k in ("rent", "ppm")) and not any(RENT_WORDS.search(t) for _, t in opts),
          f"{L} « Trier par » : Prix, Prix au m², Coût par mois estimé ; ni loyer ni loyer au m² ({len(opts)} choix)")
    m2 = lambda r: r["price_m2"] if r["price_m2"] is not None else (round(r["price"] / r["surface"]) if r["price"] and r["surface"] else None)
    value = {"price": lambda r: r["price"], "price_m2": m2, "cost": lambda r: monthly(r, fin, energy_on) if r["price"] is not None else None}
    def verify(key, direction, what):
        got = page.evaluate("() => [...document.querySelectorAll('#cards .card')].map(c => c.dataset.key)")
        by = {r["key"]: value[key](r) for r in rows}
        seq = [by.get(k) for k in got]
        known = sorted((v for v in by.values() if v is not None), reverse=direction == "desc")
        mono = all(a is not None and b is not None and (b - a if direction == "asc" else a - b) >= -0.01 for a, b in zip(seq, seq[1:]))
        same = all(abs(a - b) < 0.5 for a, b in zip(seq, known[:len(seq)]))
        check(len(got) >= 20 and mono and same, f"{L} {what} : les {len(got)} premières cartes dans l'ordre, et ce sont les {len(got)} {'moins' if direction == 'asc' else 'plus'} chères de {len(known)}"
              f" ({[round(v) for v in seq[:3]]} … {[round(v) for v in seq[-2:]]})")
    pick(page, "#sort-key", "price"); page.wait_for_timeout(500)
    verify("price", "asc", "tri par prix croissant")
    note = NB(page.locator("#cards .card .sort-note").first.inner_text()).splitlines()[-1]  # after its « TRI » label
    check(re.match(r"Prix : [\d ]+ €$", note), f"{L} chaque carte dit le prix lu par le tri (« {note} »)")
    page.locator("#sort-dir").click(); page.wait_for_timeout(500)
    verify("price", "desc", "prix décroissant")
    pick(page, "#sort-key", "price_m2"); page.wait_for_timeout(500)
    dir_now = page.evaluate("() => window.__appart.S.view.sort.dir")
    verify("price_m2", dir_now, f"tri par prix au m² ({'croissant' if dir_now == 'asc' else 'décroissant'})")
    if dir_now != "asc":
        page.locator("#sort-dir").click(); page.wait_for_timeout(500)
        verify("price_m2", "asc", "prix au m² croissant")
    note = NB(page.locator("#cards .card .sort-note").first.inner_text()).splitlines()[-1]  # after its « TRI » label
    check(re.match(r"Prix au m² : [\d ]+ €/m²$", note), f"{L} note du tri au m² : « {note} »")
    pick(page, "#sort-key", "cost"); page.wait_for_timeout(500)
    if page.evaluate("() => window.__appart.S.view.sort.dir") != "asc":
        page.locator("#sort-dir").click(); page.wait_for_timeout(500)
    verify("cost", "asc", "tri par coût par mois estimé croissant (coût recalculé ici, §10.2)")
    note = NB(page.locator("#cards .card .sort-note").first.inner_text()).splitlines()[-1]  # after its « TRI » label
    check(re.match(r"Coût par mois estimé : [\d ]+ € par mois$", note), f"{L} note du tri par coût : « {note} »")
    shot(page, "tri-prix-m2-desktop")
    finish(page, L, errors, outside, "tri")
    ctx.close()


# ---- comparison ---------------------------------------------------------------------------------------------------
CMP_ROWS = "() => Object.fromEntries([...document.querySelectorAll('#compare tbody tr[data-row]')].map(r => [r.dataset.row, [...r.querySelectorAll('td')].map(td => ({ t: td.innerText, best: td.classList.contains('best'), unk: td.classList.contains('unk') }))]))"


def compare_section(browser, srv, width=1400, scheme="light"):
    phone = width < 500
    L = f"{L0}[comparaison {width} {'clair' if scheme == 'light' else 'sombre'}]"
    outside, errors = [], []
    ctx = context(browser, outside, width, scheme)
    page = open_list(ctx, srv.base, errors)
    cards = page.evaluate(CARDS)
    pick3 = [c for c in cards if c["property_tax_year"] is not None][:2] + [c for c in cards if c["property_tax_year"] is None][:1]
    codes = [c["code"] for c in pick3]
    page.goto(srv.base + "#comparer=" + ",".join(codes))
    page.wait_for_function("document.querySelectorAll('#compare th.cmp-id').length === 3 && !document.querySelector('#compare td.loading')", timeout=20000)
    page.wait_for_timeout(400)
    rows = page.evaluate(CMP_ROWS)
    want = ["cost", "price", "price_m2", "loan", "insurance", "condo", "tax", "energy", "fees", "sale_kind"]
    rent = [r for r in ("rent_cc", "rent_hc", "charges", "ppm", "capped", "furnished") if r in rows]
    check(all(r in rows for r in want) and not rent, f"{L} lignes du coût d'un achat ({', '.join(r for r in want if r in rows)}) ; aucune ligne de loyer, charges, loyer au m², plafond, meublé" + (f" : {rent}" if rent else ""))
    prices = [c["price"] for c in pick3]
    cells = rows.get("price", [])
    best = [i for i, c in enumerate(cells) if c["best"]]
    check([euros_in(c["t"])[:1] for c in cells] == [[p] for p in prices] and best == [prices.index(min(prices))],
          f"{L} ligne Prix : {prices}, la moins chère marquée la meilleure (colonne {best})")
    tax = rows.get("tax", [])
    check(len(tax) == 3 and NB(tax[2]["t"]).strip() == "non précisé" and tax[2]["unk"] and all(euros_in(t["t"]) for t in tax[:2]),
          f"{L} taxe foncière : un montant par mois pour les deux qui la donnent, « non précisé » seul pour la troisième (« {NB(tax[2]['t']).strip() if len(tax) > 2 else '?'} »)")
    cost = rows.get("cost", [])
    check(len(cost) == 3 and "sans la taxe foncière" in NB(cost[2]["t"]) and all(euros_in(c["t"]) for c in cost),
          f"{L} coût par mois estimé : trois montants, le troisième dit « sans la taxe foncière »")
    pubs = " ".join(NB(c["t"]) for c in rows.get("pubs", []))
    check(pubs and "€" in pubs and "loyer" not in pubs.lower(), f"{L} « Sources et prix » : le prix de chaque publication (« {pubs[:80]} »)")
    w = words_ok(page.locator("#compare").inner_text())
    check(not w, f"{L} comparaison : aucun mot de location, ni null, NaN, undefined, 0 €" + (f" : …{w}…" if w else ""))
    attrs = page.evaluate(BAD_ATTR)
    check(not attrs, f"{L} titres et aria-label en texte simple" + (f" : {attrs}" if attrs else ""))
    check(overflow(page) <= 0, f"{L} pas de défilement horizontal de la page")
    shot(page, f"comparer-{'mobile' if phone else 'desktop'}-{'clair' if scheme == 'light' else 'sombre'}", full=not phone)
    finish(page, L, errors, outside, "comparaison")
    ctx.close()


# ---- settings: the « Louer ou acheter » section, no rent-only setting ------------------------------------------------
def settings_section(browser, srv, hh, width=1400):
    phone = width < 500
    L = f"{L0}[réglages {width} clair]"
    outside, errors = [], []
    ctx = context(browser, outside, width)
    page = open_list(ctx, srv.base, errors)
    hit = lambda sel: (page.locator(sel).tap() if phone else page.locator(sel).click())
    hit("#account-btn"); page.wait_for_timeout(300); hit("#acct-settings")
    page.wait_for_selector("#set-deal", timeout=15000); page.wait_for_selector("#set-criteres", timeout=15000); page.wait_for_timeout(800)
    deal_txt = page.locator("#set-deal").inner_text()
    checked = page.evaluate("() => (document.querySelector('#set-deal input[name=deal_kind]:checked') || {}).value")
    fin = hh["finance"]
    vals = page.evaluate("() => Object.fromEntries([...document.querySelectorAll('#set-deal input[name]')].filter(i => i.type !== 'radio' && i.type !== 'checkbox').map(i => [i.name, i.value]))")
    check(checked == "buy" and all(t in deal_txt for t in ("Budget", "Prix maximal", "Financement", "Apport", "Taux d", "Durée", "Assurance", "notaire", "Sources en achat")),
          f"{L} « Louer ou acheter » : Acheter coché ; budget (prix maximal) et financement (apport, taux, durée, assurance, notaire) ; sources en achat")
    check(vals.get("price_max", "").replace(" ", "") == str(hh["thresholds"]["price_max"]) and vals.get("fin_down_payment", "").replace(" ", "") in (str(fin["down_payment"]), "")
          and vals.get("fin_rate_pct", "").replace(",", ".") == str(fin["rate_pct"]),
          f"{L} valeurs du foyer dans les champs : prix maximal {vals.get('price_max')}, apport {vals.get('fin_down_payment')}, taux {vals.get('fin_rate_pct')} %")
    names = page.evaluate("() => [...document.querySelectorAll('#account-body input[name]')].map(i => i.name)")
    rent_fields = [n for n in names if n in ("rent_max", "ppm_min", "furnished", "shared", "m_collect_rent", "m_enrich_rent") or "rent" in n]
    check(not rent_fields, f"{L} aucun champ de location (loyer maximal, loyer au m², meublé, colocation, marges de loyer)" + (f" : {rent_fields}" if rent_fields else ""))
    crit = page.locator("#set-criteres").inner_text()
    check("plafonné" not in crit and "Action Logement" not in crit and "employer" not in crit,
          f"{L} « Critères » : ni plafond de loyer ni logement réservé aux salariés (critères de location, §10.3)")
    body = page.evaluate("() => { const b = document.getElementById('account-body').cloneNode(true); b.querySelectorAll('[hidden], .set-warn').forEach(e => e.remove()); return b.innerText; }")
    w = words_ok(body, zero=False)
    check(not w, f"{L} réglages entiers : aucun mot de location (loyer, charges comprises, meublé, colocation, APL…), ni null, NaN, undefined" + (f" : …{w}…" if w else ""))
    # switching the radio to « Louer » announces what changes, and the buy fields hide (nothing saved)
    page.locator("#set-deal input[name=deal_kind][value=rent]").check(); page.wait_for_timeout(300)
    warn_shown = page.locator("#set-deal .set-warn").is_visible()
    buy_hidden = not page.locator("#set-deal h3", has_text="Financement").is_visible()
    check(warn_shown and buy_hidden, f"{L} cocher « Louer » : l'avertissement du changement s'affiche, budget et financement d'achat se masquent (rien d'enregistré)")
    page.locator("#set-deal input[name=deal_kind][value=buy]").check(); page.wait_for_timeout(300)
    attrs = page.evaluate(BAD_ATTR)
    check(not attrs, f"{L} titres et aria-label en texte simple" + (f" : {attrs}" if attrs else ""))
    check(overflow(page) <= 0, f"{L} pas de défilement horizontal")
    page.locator("#set-deal").scroll_into_view_if_needed()
    shot(page, f"reglages-{'mobile' if phone else 'desktop'}")
    finish(page, L, errors, outside, "réglages")
    ctx.close()


# ---- phone 390 and dark theme: list, detail, panel of the score ---------------------------------------------------
def themes_section(browser, srv, hh):
    for width, scheme in ((390, "light"), (390, "dark"), (1400, "dark")):
        phone = width < 500
        tag = f"{width} {'clair' if scheme == 'light' else 'sombre'}"
        L = f"{L0}[{tag}]"
        outside, errors = [], []
        ctx = context(browser, outside, width, scheme)
        page = open_list(ctx, srv.base, errors)
        dark = page.evaluate("() => matchMedia('(prefers-color-scheme: dark)').matches && getComputedStyle(document.body).backgroundColor")
        check((scheme == "dark") == bool(dark) and (scheme == "light" or dark not in ("rgb(255, 255, 255)",)),
              f"{L} thème {('sombre : fond ' + str(dark)) if scheme == 'dark' else 'clair'}")
        check(overflow(page) <= 0, f"{L} liste : pas de défilement horizontal ({overflow(page)} px de trop)")
        cards = page.evaluate(CARDS)
        bad = [f"{c['code']} : …{w}…" for c in cards if (w := words_ok(c["text"]))]
        check(cards and not bad and all("par mois" in c["block"] for c in cards),
              f"{L} {len(cards)} cartes : coût par mois et prix, aucun mot de location" + (": " + " ; ".join(bad[:2]) if bad else ""))
        # the price block fits its card (no amount cut or pushed out at 390)
        clip = page.evaluate("() => [...document.querySelectorAll('#cards .card .body .price')].filter(e => e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().right > e.closest('.card').getBoundingClientRect().right + 1).length")
        check(clip == 0, f"{L} bloc du prix entier dans chaque carte ({clip} débordent)")
        shot(page, f"liste-{'mobile' if phone else 'desktop'}-{'clair' if scheme == 'light' else 'sombre'}")
        c = next((c for c in cards if c["property_tax_year"] is None), cards[0])
        open_card_detail(page, c["key"], tap=phone)
        check(overflow(page) <= 0, f"{L} fiche : pas de défilement horizontal")
        rows = {NB(r[0]): NB(r[1]) for r in page.evaluate(COST_TABLE) if len(r) == 2}
        check("Taxe foncière" in rows and "Mensualité du prêt" in rows, f"{L} fiche : tableau du coût d'un achat ({len(rows)} lignes)")
        w = words_ok(page.evaluate(SHEET_TEXT))
        check(not w, f"{L} fiche : aucun mot de location ni valeur vide" + (f" : …{w}…" if w else ""))
        unk = page.evaluate("() => { const e = document.querySelector('#sheet .cost-table tr.unk td.num'); if (!e) return null; const s = getComputedStyle(e); return [s.color, getComputedStyle(document.body).backgroundColor]; }")
        check(unk is not None, f"{L} fiche : la part non précisée est marquée (classe unk{', couleur ' + unk[0] if unk else ''})")
        shot(page, f"fiche-{'mobile' if phone else 'desktop'}-{'clair' if scheme == 'light' else 'sombre'}")
        close_detail(page, tap=phone)
        # the score's panel: the cost criterion is a monthly cost of buying, the cuts are those of a sale
        (page.locator("#panel-toggle").tap if phone else page.locator("#panel-toggle").click)(); page.wait_for_timeout(600)
        page.evaluate("() => document.querySelectorAll('#panel details').forEach(d => { d.open = true; })"); page.wait_for_timeout(300)
        ptxt = page.locator("#panel").inner_text()
        w = words_ok(ptxt, zero=False)
        check(not w and "Coût par mois estimé" in ptxt and "Prix maximum" in ptxt,
              f"{L} panneau de la note : « Coût par mois estimé », seuil « Prix maximum », aucun mot de location" + (f" : …{w}…" if w else ""))
        check(overflow(page) <= 0, f"{L} panneau de la note : pas de défilement horizontal")
        shot(page, f"note-{'mobile' if phone else 'desktop'}-{'clair' if scheme == 'light' else 'sombre'}")
        attrs = page.evaluate(BAD_ATTR)
        check(not attrs, f"{L} titres et aria-label en texte simple" + (f" : {attrs}" if attrs else ""))
        finish(page, L, errors, outside, tag)
        ctx.close()
    compare_section(browser, srv, 390, "dark")
    filters_section(browser, srv, 390)
    settings_section(browser, srv, hh, 390)


SECTIONS = {
    "list": lambda b, s, hh: list_section(b, s, hh),
    "price": lambda b, s, hh: price_section(b, s, hh),
    "filters": lambda b, s, hh: filters_section(b, s),
    "sort": lambda b, s, hh: sort_section(b, s, hh),
    "compare": lambda b, s, hh: compare_section(b, s),
    "settings": lambda b, s, hh: settings_section(b, s, hh),
    "themes": lambda b, s, hh: themes_section(b, s, hh),
}


def main() -> int:
    want = [a for a in sys.argv[1:] if not a.startswith("-")] or list(SECTIONS)
    unknown = [a for a in want if a not in SECTIONS]
    if unknown:
        print(f"sections inconnues : {unknown} (au choix : {' '.join(SECTIONS)})")
        return 2
    if not (DEMO / "var" / "appart.db").exists():
        print(f"pas de démo d'achat dans {DEMO} : cd app && uv run python ../scripts/make_demo_data.py --out ../demo/build-buy --kind buy")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="affut-buy-"))
    srv = Server(tmp)
    try:
        hh = api(srv.base, "api/household")
        settings = hh.get("settings") or hh
        check((settings.get("search") or {}).get("kind") == "buy", f"{L0} le foyer de la démo achète (search.kind = buy)")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for name in want:
                    print(f"== {name}", flush=True)
                    try:
                        SECTIONS[name](browser, srv, settings)
                    except Exception as e:                               # noqa: BLE001 - one section never stops the others
                        check(False, f"{L0}[{name}] la section s'est arrêtée : {type(e).__name__}: {str(e).splitlines()[0][:300]}")
            finally:
                browser.close()
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    fails = [r for r in RESULTS if not r[0]]
    print(f"\n{len(RESULTS) - len(fails)} vérifications passées, {len(fails)} en échec")
    for r in fails:
        print("  ÉCHEC", r[1])
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
