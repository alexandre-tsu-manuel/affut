"""Lots of one new-build programme (features/programme.py): which listings belong together, the table `programmes`
and its place in the read layer. Identity only since lot K: no pooled note is computed any more."""
import json

from appart import enrich
from appart.collect import run_source
from appart.features import programme as P
from appart.readlayer import get_listing, load_listings, load_listings_slim

from conftest import FakeClient, FakeSource, record
from test_enrich import Caller, good_answer, no_photos

NEW = "Appartement neuf dans une nouvelle résidence de standing, séjour lumineux, loggia, deux salles d'eau."
OLD = "Appartement de trois pièces dans une copropriété calme, séjour, cuisine séparée, deux chambres, cave."


def L(i, **kw):
    base = {"id": i, "source": "bienici", "title": "Appartement type 4", "description": NEW, "agency_name": "SERGIC EAUBONNE",
            "reference": None, "address": None, "insee": "78297", "lat": None, "lon": None, "geo_precision_m": None,
            "dpe": "A", "year_built": None}
    return {**base, **kw}


# ---- identity -------------------------------------------------------------------------------------------
def test_reference_stem():
    assert P.ref_stem("45_1321_01_0004") == P.ref_stem("45_1321_01_0012") == "45_1321_01"
    # a plain agency number, a long id, a free text, a generic stem: no programme in them
    for ref in ("1854", "331695592", "SNI_0000_389690", "MARLY LE ROI", "2_Velizy_T3_1er", "g-000k", "A-12", None):
        assert P.ref_stem(ref) is None, ref


def test_lots_of_one_new_programme_are_grouped_by_reference_stem_and_their_copies_follow():
    ls = [L(44, reference="45_1321_01_0014"), L(45, reference="45_1321_01_0012"), L(46, reference="45_1321_01_0004"),
          # a copy on another site, known only as a duplicate of 46 (no reference, other advertiser spelling)
          L(1345, source="leboncoin", agency_name=None, description="Appartement 5 pièces 99 m²", dpe=None),
          # same advertiser, same town, another programme (other stem) and an unrelated flat
          L(60, reference="45_2000_07_0001"), L(61, reference="12345")]
    dups = {46: {"group_id": 46, "flat_id": 46}, 1345: {"group_id": 46, "flat_id": 46}}
    assert P.group(ls, {}, dups, {46: "same"}) == {44: [44, 45, 46, 1345]}


def test_one_agency_with_unrelated_old_flats_is_never_a_programme():
    old = dict(description=OLD, year_built=1965, dpe="D")
    ls = [L(1, reference="45_1321_01_0004", lat=48.9040, lon=2.2435, geo_precision_m=0, address="12 rue de la Paix", **old),
          L(2, reference="45_1321_01_0012", lat=48.9040, lon=2.2435, geo_precision_m=0, address="12 rue de la Paix", **old),
          L(3, **old)]
    assert P.group(ls, {}, {}, {}) == {}
    # nor two NEW flats of one agency that merely share a commune ...
    assert P.group([L(1), L(2)], {}, {}, {}) == {}
    # ... or the same reference stem at two ends of the town, or in two towns
    far = [L(1, reference="45_1321_01_0004", lat=48.90, lon=2.24), L(2, reference="45_1321_01_0012", lat=48.93, lon=2.29)]
    assert P.group(far, {}, {}, {}) == {}
    assert P.group([L(1, reference="45_1321_01_0004"), L(2, reference="45_1321_01_0012", insee="95203")], {}, {}, {}) == {}
    # two publications of ONE flat are not a programme either (a programme has at least two flats)
    assert P.group([L(1), L(2)], {}, {1: {"group_id": 1, "flat_id": 1}, 2: {"group_id": 1, "flat_id": 1}}, {1: "same"}) == {}


def test_other_links_precise_position_street_address_lots_groups():
    near = dict(lat=48.9040, lon=2.2435, geo_precision_m=0)
    assert P.group([L(1, **near), L(2, lat=48.9043, lon=2.2437, geo_precision_m=50)], {}, {}, {}) == {1: [1, 2]}
    assert P.group([L(1, **near), L(2, **near, dpe="C")], {}, {}, {}) == {}                    # another DPE class: not the same building
    assert P.group([L(1, **near), L(2, **{**near, "geo_precision_m": 300})], {}, {}, {}) == {}         # a blurred position proves nothing
    assert P.group([L(1, **near), L(2, **near, agency_name="Autre agence")], {}, {}, {}) == {}  # another advertiser
    assert P.group([L(1, address="46 boulevard de Finlande"), L(2, address="46 Boulevard de Finlande")], {}, {}, {}) == {1: [1, 2]}
    assert P.group([L(1, address="Centre-ville"), L(2, address="Centre-ville")], {}, {}, {}) == {}   # a district is no address
    # the sheet says new-build when the text does not
    plain = dict(description=OLD, **near)
    assert P.group([L(1, **plain), L(2, **plain)], {1: {"building_period": {"value": "after_2015"}}, 2: {"building_period": {"value": "after_2015"}}}, {}, {}) == {1: [1, 2]}
    # an explicit `lots` group of the duplicate review is a programme whatever its age; a `same` group of old flats is not
    old = dict(description=OLD, year_built=1960)
    dups = {1: {"group_id": 7, "flat_id": 1}, 2: {"group_id": 7, "flat_id": 2}}
    assert P.group([L(1, **old), L(2, **old)], {}, dups, {7: "lots"}) == {1: [1, 2]}
    assert P.group([L(1, **old), L(2, **old)], {}, dups, {7: "same"}) == {}


def test_the_recent_year_comes_from_the_configuration():
    """`[dedup] programme_recent_year` (defaults.toml: 2012) decides which buildings count as recent."""
    built = dict(description=OLD, year_built=2015, address="12 rue de la Paix")
    ls = [L(1, **built), L(2, **built)]
    assert P.new_from_year({}) == P.NEW_FROM_YEAR == 2012
    assert P.new_from_year({"dedup": {"programme_recent_year": 2020}}) == 2020
    assert P.group(ls, {}, {}, {}) == {1: [1, 2]}
    assert P.group(ls, {}, {}, {}, from_year=2020) == {}
    assert P.compute(ls, {}, {}, {}, from_year=2014) == {i: {"id": "prg-1", "version": 2, "lots": 2, "listings": 2} for i in (1, 2)}


def test_rows_hold_the_identity_only_and_a_flat_published_twice_counts_once():
    ls = [L(44, reference="45_1321_01_0014"), L(45, reference="45_1321_01_0012"), L(46, reference="45_1321_01_0004"),
          L(1702, source="seloger"), L(1878, source="seloger")]
    dups = {44: {"group_id": 44, "flat_id": 44}, 1702: {"group_id": 44, "flat_id": 44},
            45: {"group_id": 45, "flat_id": 45}, 1878: {"group_id": 45, "flat_id": 45}}
    rows = P.compute(ls, {}, dups, {44: "same", 45: "same"})
    assert set(rows) == {44, 45, 46, 1702, 1878}
    assert all(r == {"id": "prg-44", "version": 2, "lots": 3, "listings": 5} for r in rows.values())
    assert P.of(rows[45]) == {"id": "prg-44", "lots": 3, "listings": 5} and P.of(None) is None
    # a row written before lot K (version 1, with a pooled note) is read as its identity
    assert P.of({"id": "prg-1", "version": 1, "lots": 2, "aesthetic": {"score": 0.7}, "floor": None}) == {
        "id": "prg-1", "lots": 2, "listings": None}
    for gone in ("aggregate", "pool_floor", "room_floors", "apply"):
        assert not hasattr(P, gone), gone


# ---- table and read layer ---------------------------------------------------------------------------------------
def test_refresh_follows_the_listings_and_the_read_layer_gives_each_lot_its_programme(conn, cfg, clock):
    src = FakeSource(cfg)
    new = dict(description=NEW, agency_name="SERGIC EAUBONNE", dpe="A")
    src.listings = {"A": record(reference="45_1321_01_0004", **new), "B": record(reference="45_1321_01_0012", surface=82.0, rent_cc=1400.0, **new),
                    "C": record(reference="45_1321_01_0014", surface=68.0, rent_cc=1130.0, **new), "Z": record(rent_cc=1700.0, year_built=1962)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    ids = {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM listings")}
    assert load_listings(cfg.db_path)[0]["programme"] is None                     # no table yet: nothing changes
    r = enrich.run(conn, cfg, call=Caller(good_answer()), photos=no_photos)       # the post-step runs at the end of the run
    assert r["ok"] == 4
    rows = P.load_rows(conn)
    pid = f"prg-{min(ids['A'], ids['B'], ids['C'])}"
    assert set(rows) == {ids["A"], ids["B"], ids["C"]} and {x["id"] for x in rows.values()} == {pid}
    assert all(set(x) == {"id", "version", "lots", "listings"} for x in rows.values())
    assert P.refresh(conn) == {"programmes": 1, "listings": 3}
    by = {l["source_id"]: l for l in load_listings(cfg.db_path)}
    for k in "ABC":
        assert by[k]["programme"] == {"id": pid, "lots": 3, "listings": 3}
        assert not {"aesthetic", "aesthetic_estimate", "aesthetic_basis", "floor_type", "wood_floor", "floor_note",
                    "parquet"} & set(by[k])
    assert by["Z"]["programme"] is None                                         # outside any programme
    # same thing through the single-listing reader and the slim view
    assert get_listing(ids["B"], cfg.db_path)["programme"] == by["B"]["programme"]
    s = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "B")
    assert s["programme"] == by["B"]["programme"]
    # a removed lot leaves the programme at the next refresh; under two flats there is no programme any more
    conn.execute("UPDATE listings SET status='removed' WHERE id IN (?,?)", (ids["A"], ids["C"]))
    conn.commit()
    assert P.refresh(conn) == {"programmes": 0, "listings": 0}
    assert {l["source_id"]: l["programme"] for l in load_listings(cfg.db_path)}["B"] is None
