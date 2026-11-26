"""Buy mode of the mail alerts, the browser captures and Jinka (app/appart/sale_rules.py, NOT VALIDATED).
Hand-written minimal fixtures (tests/fixtures/sale/): the shape of the rental pages, with the sale values the tables
ASSUME. No network: no test reads a real page."""
import copy
import json
from pathlib import Path

import pytest

import capture_fixtures as fx
from appart import capture_parsers as cp
from appart import captures, mail, sale_rules
from appart.sources import jinka
from appart.store import upsert_listing

from conftest import FIXTURES, read_fixture
from test_buy import buy_cfg
from test_captures import n, put, row
from test_mail import FakeMailbox

SALE = FIXTURES / "sale"
RENT_KEYS = set(sale_rules.RENT_RECORD_KEYS)


def doc(name):
    return json.loads((SALE / f"{name}.json").read_text(encoding="utf-8"))


def drafts(name):
    return {d.external_id: d for d in cp.parse(doc(name))}


def sale_box(*names):
    return FakeMailbox({"INBOX": (7, {i + 1: (SALE / f"{x}.eml").read_bytes() for i, x in enumerate(names)}),
                        "Spam": (9, {})})


@pytest.fixture
def bcfg(cfg):
    b = buy_cfg(cfg, price_max=2_000_000)
    b.raw["mail"]["sites"] = ["leboncoin", "seloger", "pap"]
    return b


# ---- the tables: one per site, all flagged ------------------------------------------------------------------------------
def test_every_sale_table_is_flagged_not_validated():
    assert set(sale_rules.TABLES) == {"leboncoin", "seloger", "pap", "jinka"} == set(sale_rules.SALE_VALIDATED)
    assert not any(sale_rules.SALE_VALIDATED.values())
    assert sale_rules.unvalidated(("leboncoin", "pap")) == ["leboncoin", "pap"]
    assert "NOT VALIDATED" in sale_rules.warning("seloger")
    assert len(sale_rules.fingerprint("pap")) == 12 and sale_rules.fingerprint("pap") != sale_rules.fingerprint("seloger")


# ---- parsers: sale pages ------------------------------------------------------------------------------------------------
def test_leboncoin_sale_ad_fills_the_sale_columns_only():
    d = drafts("lbc_sale_ad")["9900000101"]
    r = d.record
    assert (r["deal"], r["price_kind"], r["price"]) == ("buy", "sale", 249000.0)
    assert not RENT_KEYS & set(r)                                   # never a sale price in a rent column
    assert (r["condo_lots"], r["condo_fees_year"], r["property_tax_year"]) == (42, 1800.0, 950.0)
    assert r["fees_payer"] == "seller" and r["condo_procedure"] is False and r["new_build"] is False
    sale = d.extra["sale"]
    assert sale["validated"] is False and sale["rules"] == sale_rules.fingerprint("leboncoin")
    assert set(sale["missing"]) == {"price_excl_fees", "fees_pct"}  # unknown, not invented
    assert "price_excl_fees" not in r and "fees_pct" not in r


def test_leboncoin_sale_search_keeps_the_rental_shown_among_the_sales_a_rent():
    ds = drafts("lbc_sale_search")
    card = ds["9900000104"].record                                  # 1 250 000 €: above the rent ceiling, a price
    assert (card["deal"], card["price"], card["property_type"]) == ("buy", 1250000.0, "house")
    blob = ds["9900000102"].record                                  # no price in the blob: unknown, ad kept
    assert blob["deal"] == "buy" and "price" not in blob and "price" in ds["9900000102"].extra["sale"]["missing"]
    rental = ds["9900000103"].record                                # category 10 on a sale page: a rental
    assert rental["rent_cc"] == 990.0 and "deal" not in rental and "price" not in rental


def test_seloger_sale_search_blob_and_card():
    ds = drafts("seloger_sale_search")
    blob, card = ds["26SALEAAAA01"].record, ds["26SALEAAAA02"].record
    assert (blob["deal"], blob["price"], blob["new_build"]) == ("buy", 312000.0, True)      # "Programme neuf"
    assert (card["deal"], card["price"], card["title"]) == ("buy", 1250000.0, "Maison à vendre")
    assert not RENT_KEYS & (set(blob) | set(card))


def test_pap_sale_ad_reads_the_cost_lines():
    d = drafts("pap_sale_ad")["r461000101"]
    r = d.record
    assert (r["deal"], r["price"], r["surface"], r["rooms"]) == ("buy", 289000.0, 64.0, 3)
    assert (r["condo_fees_year"], r["property_tax_year"], r["condo_lots"]) == (1440.0, 1100.0, 25)
    assert not RENT_KEYS & set(r) and "fees_payer" in d.extra["sale"]["missing"]
    assert sale_rules.page_deal_why("pap", doc("pap_sale_ad")) == ("buy", "blob")        # sku "vente-…"


def test_pap_price_of_a_sale_above_a_million():
    d = doc("pap_sale_ad")
    for k in ("text", "html"):
        d["capture"][k] = d["capture"][k].replace("289.000", "1.250.000")
    ld = json.loads(d["capture"]["json"][0]["text"])
    ld["offers"]["price"] = "1250000"
    d["capture"]["json"][0]["text"] = json.dumps(ld)
    assert cp.parse(d)[0].record["price"] == 1250000.0


def test_a_sale_field_absent_or_out_of_bounds_is_unknown():
    d = doc("lbc_sale_ad")
    nd = json.loads(d["capture"]["json"][0]["text"])
    ad = nd["props"]["pageProps"]["ad"]
    ad["body"] = "Bel appartement. Taxe foncière : 250 000 €."                # out of bounds: dropped
    ad["price"], ad["price_cents"] = [50], 5000                               # a sale at 50 €: no price
    d["capture"]["json"][0]["text"] = json.dumps(nd)
    r = cp.parse(d)[0].record
    assert r["deal"] == "buy" and "price" not in r and "property_tax_year" not in r and "condo_lots" not in r
    assert sale_rules.bounded("condo_fees_year", "abc") is None and sale_rules.bounded("price", None) is None


def test_the_rental_fixtures_are_read_exactly_as_before():
    docs = [fx.lbc_ad_doc(fx.lbc_ad()), fx.lbc_search_doc(ads=[fx.lbc_ad(9900000002)], cards=[fx.lbc_card(9900000003)]),
            fx.sl_search_doc(entries=[fx.sl_entry()]), fx.sl_ad_doc(), fx.pap_real_search_doc(), fx.pap_real_ad_doc()]
    for d in docs:
        assert sale_rules.page_deal(d["site"], d) != "buy"
        for dr in cp.parse(d):
            assert "deal" not in dr.record and "price_kind" not in dr.record and "sale" not in dr.extra


# ---- pipeline: run, set aside, pending ----------------------------------------------------------------------------------
def test_a_buying_household_stores_the_sale_and_sets_the_rental_aside(conn, bcfg):
    put(bcfg, doc("lbc_sale_search"))
    out = captures.run(conn, bcfg, with_features=False)
    assert out["errors"] == [] and out["sale_unvalidated"] == ["leboncoin", "seloger", "pap"]
    sale = row(conn, "leboncoin", "9900000104")
    assert (sale["deal"], sale["price"], sale["price_kind"], sale["rent_cc"]) == ("buy", 1250000.0, "sale", None)
    assert row(conn, "leboncoin", "9900000103") is None
    assert n(conn, "scope_skips", "source='leboncoin' AND source_id='9900000103' AND reason='deal:rent'") == 1
    log = conn.execute("SELECT deal_kind, household_kind, sale_rules FROM capture_log").fetchone()
    assert tuple(log) == ("buy", "buy", sale_rules.fingerprint("leboncoin"))


def test_a_renting_household_sets_the_sale_aside(conn, cfg):
    put(cfg, doc("lbc_sale_ad"))
    out = captures.run(conn, cfg, with_features=False)
    assert out["errors"] == [] and "sale_unvalidated" not in out
    assert row(conn, "leboncoin", "9900000101") is None
    assert n(conn, "scope_skips", "source_id='9900000101' AND reason='deal:buy'") == 1


def test_an_existing_row_of_the_other_kind_is_not_overwritten(conn, bcfg):
    rec = {"url": "https://www.leboncoin.fr/ad/locations/9900000101", "title": "T3", "rent_cc": 1200.0,
           "surface": 70.0, "rooms": 3, "city": "Trappes", "postal_code": "78190"}
    upsert_listing(conn, None, "2026-11-20T00:00:00Z", "leboncoin", "9900000101", rec)
    conn.commit()
    put(bcfg, doc("lbc_sale_ad"))
    captures.run(conn, bcfg, with_features=False)
    r = row(conn, "leboncoin", "9900000101")
    assert r["rent_cc"] == 1200.0 and r["price"] is None and (r["deal"] or "rent") == "rent"


def test_a_sale_page_not_understood_stays_pending_and_is_read_again_when_the_rules_change(conn, bcfg, monkeypatch):
    d = doc("pap_sale_search_unknown")
    put(bcfg, d)
    out = captures.run(conn, bcfg, with_features=False)
    assert len(out["errors"]) == 1 and n(conn, "listings") == 0
    stored = json.loads(next(Path(bcfg.raw["captures"]["dir"]).rglob("*.json")).read_text(encoding="utf-8"))
    assert stored == d                                                 # the capture itself is intact
    assert captures.pending(conn, bcfg) == []                          # same rules: not re-read for nothing
    table = copy.deepcopy(sale_rules.PAP)
    table["title"] = {**table["title"], "buy": table["title"]["buy"] + r"|Nouvelle\s+mise"}
    monkeypatch.setitem(sale_rules.TABLES, "pap", table)
    monkeypatch.setattr(sale_rules, "PAP", table)
    assert [r["id"] for r in captures.pending(conn, bcfg)] == [d["id"]]   # corrected rules: picked again


def test_a_household_that_changes_kind_reads_its_pages_again(conn, cfg, bcfg):
    put(cfg, doc("lbc_sale_ad"))
    captures.run(conn, cfg, with_features=False)                       # renting: the sale is set aside
    assert row(conn, "leboncoin", "9900000101") is None
    assert [r["id"] for r in captures.pending(conn, bcfg)] == [doc("lbc_sale_ad")["id"]]
    captures.run(conn, bcfg, with_features=False)
    assert row(conn, "leboncoin", "9900000101")["price"] == 249000.0


def test_status_and_diagnose(conn, bcfg):
    put(bcfg, doc("lbc_sale_ad"))
    put(bcfg, doc("pap_sale_search_unknown"))
    captures.run(conn, bcfg, with_features=False)
    st = captures.status(conn, bcfg)
    assert st["sale_unvalidated"] == ["leboncoin", "seloger", "pap"] and st["sale_pages"]["leboncoin"] == 1
    before = conn.total_changes
    diag = {x["site"]: x for x in captures.diagnose(bcfg)}
    assert conn.total_changes == before
    lbc = diag["leboncoin"]
    assert (lbc["page_kind"], lbc["page_rule"]) == ("buy", "url")
    (dr,) = lbc["drafts"]
    assert dr["kind"] == "buy" and dr["price"] == 249000.0 and dr["found"]["condo_lots"] == 42 and dr["rent_keys"] == []
    assert diag["pap"]["error"].startswith("ParseProblem")


def test_the_diagnose_command(conn, bcfg, monkeypatch, capsys):
    from appart import cli
    put(bcfg, doc("seloger_sale_search"))
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: bcfg, raising=False)
    monkeypatch.setattr("appart.config.load_config", lambda *a, **k: bcfg)
    assert cli.main(["captures", "--diagnose", "--site", "seloger"]) == 0
    text = capsys.readouterr().out
    assert "NOT VALIDATED" in text and "26SALEAAAA01" in text and "312000" in text
    assert n(conn, "listings") == 0 and n(conn, "capture_log") == 0       # read only


# ---- mail alerts --------------------------------------------------------------------------------------------------------
def test_sale_alert_mails_fill_the_sale_columns(conn, bcfg):
    r = mail.poll(conn, bcfg, mailbox=sale_box("lbc_sale_alert", "pap_sale_alert"))
    assert r["errors"] == []
    lbc = row(conn, "leboncoin", "2900000101")
    assert (lbc["deal"], lbc["price"], lbc["rent_cc"], lbc["condo_lots"]) == ("buy", 249000.0, None, 42)
    pap = row(conn, "pap", "r451000101")
    assert (pap["deal"], pap["price"], pap["rent_cc"], pap["surface"]) == ("buy", 289000.0, None, 64.0)


def test_a_sale_alert_is_set_aside_by_a_renting_household(conn, cfg):
    cfg.raw["mail"]["sites"] = ["leboncoin", "seloger", "pap"]
    mail.poll(conn, cfg, mailbox=sale_box("lbc_sale_alert"))
    assert row(conn, "leboncoin", "2900000101") is None
    assert n(conn, "scope_skips", "source_id='2900000101' AND reason='deal:buy'") == 1


def test_mail_deal_of_each_site():
    assert sale_rules.mail_deal("leboncoin", "https://www.leboncoin.fr/ad/ventes_immobilieres/1", "") == "buy"
    assert sale_rules.mail_deal("leboncoin", "https://www.leboncoin.fr/ad/locations/1", "") == "rent"
    assert sale_rules.mail_deal("seloger", "https://www.seloger.com/annonces/achat/appartement/x/1", "") == "buy"
    assert sale_rules.mail_deal("pap", "https://www.pap.fr/annonces/appartement-x-r1", "Vente appartement 3 pièces") == "buy"
    assert sale_rules.mail_deal("pap", "https://www.pap.fr/annonces/appartement-x-r1", "Bonjour") is None


# ---- jinka --------------------------------------------------------------------------------------------------------------
def test_jinka_sale_ad_and_unchanged_rental(cfg):
    page = json.loads(read_fixture("jinka_dashboard.json"))
    ad = next(a for a in page["ads"] if a["id"] == 900000002)
    rent = jinka.normalize(ad, cfg.commune_index, 300)
    assert "deal" not in rent and rent["rent_cc"] == 1840
    sale = {**ad, "search_type": "for_sale", "price": 275000, "rent": None,
            "description": "Copropriété de 30 lots. Taxe foncière : 1 000 €."}
    r = jinka.normalize(sale, cfg.commune_index, 300)
    assert (r["deal"], r["price"], r["price_kind"], r["condo_lots"], r["property_tax_year"]) == ("buy", 275000, "sale", 30, 1000.0)
    assert not RENT_KEYS & set(r)
    assert jinka.normalize({**sale, "price": None}, cfg.commune_index)["price"] is None     # unknown, kept
