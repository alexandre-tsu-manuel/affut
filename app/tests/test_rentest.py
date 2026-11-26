"""Rent stated without charges only: the estimated rent with charges (appart/rentest.py), in the read layer and in the
selection of `enrich`. Synthetic listings in a temporary database."""
import pytest

from appart import enrich
from appart.readlayer import export_slim, get_listing, load_listings
from appart.rentest import MIN_SAMPLE, ChargesModel
from appart.store import upsert_listing
from conftest import record

NOW = "2026-11-12T10:00:00Z"


def add(conn, source, sid, **kw):
    run = conn.execute("INSERT INTO runs(source, started_at) VALUES (?,?)", (source, NOW)).lastrowid
    rec = record(**kw)
    for k in [k for k, v in rec.items() if v is None]:
        del rec[k]
    lid, _ = upsert_listing(conn, run, NOW, source, sid, rec)
    conn.commit()
    return lid


def hc_only(conn, sid="hc1", **kw):
    """A listing whose rent is stated without charges and whose charges are unknown."""
    return add(conn, "seloger", sid, **{"rent_cc": None, "charges": None, "rent_hc": 1800.0, "surface": 80.0, "rooms": 4, **kw})


@pytest.fixture
def market(conn):
    """Listings that state both: Trappes (78621) at 2, 2, 2.5, 3, 4 EUR/m² (median 2.5); other communes at 3.5."""
    for n, per_m2 in enumerate((2.0, 2.0, 2.5, 3.0, 4.0)):
        add(conn, "bienici", f"h{n}", rent_cc=1400.0 + 70 * per_m2, rent_hc=1400.0, charges=70 * per_m2, surface=70.0, insee="78621")
    for n in range(MIN_SAMPLE):
        add(conn, "seloger", f"s{n}", rent_cc=1700.0, rent_hc=1490.0, charges=210.0, surface=60.0, city="Guyancourt", postal_code="78280", insee=f"7858{n}")
    add(conn, "bienici", "absurd", rent_cc=1500.0, rent_hc=1400.0, charges=1500.0, surface=70.0, insee="78621")      # a yearly amount: ignored
    return conn


def test_charges_are_estimated_from_the_commune_then_the_source_then_everything(market):
    m = ChargesModel.from_conn(market)
    assert m.commune == {"78621": (2.5, 5)} and m.source["seloger"] == (3.5, 5) and m.all[1] == 10
    base = {"rent_cc": None, "rent_hc": 1800.0, "charges": None, "surface": 80.0}
    assert m.estimate({**base, "insee": "78621", "source": "seloger"}) == {
        "rent_cc": 2000, "charges": 200, "per_m2": 2.5, "basis": "commune", "of": "78621", "n": 5}
    assert m.estimate({**base, "insee": "92050", "source": "seloger"}) == {
        "rent_cc": 2080, "charges": 280, "per_m2": 3.5, "basis": "source", "of": "seloger", "n": 5}
    every = m.estimate({**base, "insee": None, "source": "leboncoin"})
    assert (every["basis"], every["of"], every["n"]) == ("all", None, 10) and every["rent_cc"] == 1800 + every["charges"]
    # nothing to estimate: the rent with charges is stated, or the charges are, or the surface is unknown
    assert m.estimate({**base, "rent_cc": 1900.0}) is None and m.estimate({**base, "charges": 100.0}) is None
    assert m.estimate({**base, "surface": None}) is None and m.estimate({**base, "rent_hc": None}) is None
    assert ChargesModel().estimate(base) is None                                       # no listing states both
    assert m.rent({**base, "rent_cc": 1900.0}) == 1900.0 and m.rent({**base, "charges": 100.0}) == 1900.0
    assert m.rent({**base, "insee": "78621"}) == 2000 and m.rent({"rent_cc": None, "rent_hc": None}) is None


def test_read_layer_flags_the_estimate_and_never_writes_it(market, cfg):
    conn = market
    lid = hc_only(conn, insee="78621", dpe=None)
    plain = add(conn, "bienici", "plain", rent_cc=1500.0, rent_hc=1350.0, charges=150.0)
    by = {l["id"]: l for l in load_listings(cfg=cfg)}
    l = by[lid]
    assert (l["rent_cc"], l["rent_hc"], l["charges"]) == (None, 1800.0, None), "the facts stay as stated"
    assert l["rent_cc_estimated"] is True and l["rent_cc_estimate"] == 2000
    assert l["charges_estimate"] == {"charges": 200, "per_m2": 2.5, "basis": "commune", "of": "78621", "n": 5}
    assert l["total_cost_month"] == 2000 + (l["energy_cost_month"] or 0) and l["total_cost_complete"] is False
    p = by[plain]
    assert (p["rent_cc_estimated"], p["rent_cc_estimate"], p["charges_estimate"]) == (False, None, None)
    assert p["total_cost_month"] == 1500 + (p["energy_cost_month"] or 0)
    # the slim view and the single-listing read carry the same keys
    slim = {x["id"]: x for x in export_slim(cfg=cfg)["listings"]}[lid]
    assert slim["rent_cc_estimated"] is True and slim["rent_cc_estimate"] == 2000 and slim["charges_estimate"]["basis"] == "commune"
    assert slim["total_cost_month"] == l["total_cost_month"]
    one = get_listing(lid, cfg=cfg)
    assert one["rent_cc_estimate"] == 2000 and one["rent_cc_estimated"] is True
    # nothing was written in the database
    row = conn.execute("SELECT rent_cc, charges FROM listings WHERE id=?", (lid,)).fetchone()
    assert tuple(row) == (None, None)
    assert conn.execute("SELECT COUNT(*) FROM listing_history WHERE listing_id=? AND field IN ('rent_cc','charges')", (lid,)).fetchone()[0] == 0
    # without anything to estimate from, the keys are still there
    conn.execute("UPDATE listings SET surface=NULL WHERE id=?", (lid,))
    conn.commit()
    l = get_listing(lid, cfg=cfg)
    assert (l["rent_cc_estimated"], l["rent_cc_estimate"], l["charges_estimate"], l["total_cost_month"]) == (False, None, None, None)


def test_enrich_selects_listings_whose_estimated_rent_is_under_the_limit(market, cfg):
    conn = market
    enrich.ensure_table(conn)
    cfg.raw["enrich"].update(rent_max=2000, rooms_min=3, surface_min=60)
    inside = hc_only(conn, "in", insee="78621")                              # 1800 + 200 = 2000: inside
    outside = hc_only(conn, "out", insee="78621", rent_hc=1900.0)            # 1900 + 200 = 2100: outside
    summed = add(conn, "seloger", "sum", rent_cc=None, rent_hc=1700.0, charges=250.0, surface=70.0)      # stated: 1950
    ids = {l["id"] for l in enrich.select_listings(conn, cfg)}
    assert inside in ids and summed in ids and outside not in ids
    assert all(l["rent_cc"] is None for l in enrich.select_listings(conn, cfg) if l["id"] in (inside, summed))
