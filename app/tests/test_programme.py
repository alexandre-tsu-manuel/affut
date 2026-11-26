"""Programme-level finish (features/programme.py): which listings are lots of one new-build programme, the pooled
aesthetic note and floor, the deviation rule, the table `programmes` and its place in the read layer."""
import json

from appart import enrich
from appart.collect import run_source
from appart.features import programme as P
from appart.readlayer import get_listing, load_listings, load_listings_slim

from conftest import FakeClient, FakeSource, record
from test_enrich import Caller, F, good_answer, no_photos

NEW = "Appartement neuf dans une nouvelle résidence de standing, séjour lumineux, loggia, deux salles d'eau."
OLD = "Appartement de trois pièces dans une copropriété calme, séjour, cuisine séparée, deux chambres, cave."


def L(i, **kw):
    base = {"id": i, "source": "bienici", "title": "Appartement type 4", "description": NEW, "agency_name": "SERGIC EAUBONNE",
            "reference": None, "address": None, "insee": "78297", "lat": None, "lon": None, "geo_precision_m": None,
            "dpe": "A", "year_built": None}
    return {**base, **kw}


def sheet(score, basis, floor="inconnu", conf=0.6, note="", evidence=""):
    s = good_answer()
    s["aesthetic"] = {"score": score, "confidence": conf, "justification": "x", "basis": basis}
    s["floor_type"] = {"value": floor, "confidence": 0.6, "evidence": evidence, "note": note}
    return s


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


# ---- pool -------------------------------------------------------------------------------------------------
def owners_case():
    ls = [L(44, reference="45_1321_01_0014"), L(45, reference="45_1321_01_0012"), L(46, reference="45_1321_01_0004"),
          L(1702, source="seloger"), L(1878, source="seloger")]
    sheets = {44: sheet(0.68, "photos_interieur", "parquet", evidence="photo 4: parquet dans la chambre",
                        note="carrelage gris dans la cuisine et carrelage dans la loggia"),
              45: sheet(0.80, "photos_partielles", conf=0.45),
              46: sheet(0.75, "photos_interieur", "carrelage", evidence="photo 2: séjour, carrelage gris",
                        note="Parquet dans la chambre vue en photo (séjour en carrelage gris) ; salle d'eau en carrelage gris."),
              1702: sheet(0.80, "texte", conf=0.4), 1878: sheet(0.82, "texte", conf=0.4)}
    dups = {44: {"group_id": 44, "flat_id": 44}, 1702: {"group_id": 44, "flat_id": 44},
            45: {"group_id": 45, "flat_id": 45}, 1878: {"group_id": 45, "flat_id": 45}}
    return ls, sheets, dups, {44: "same", 45: "same"}


def test_every_lot_of_the_programme_gets_the_same_note_from_the_pool_of_interior_photos():
    rows = P.compute(*owners_case())
    assert set(rows) == {44, 45, 46, 1702, 1878}
    assert {r["aesthetic"]["score"] for r in rows.values()} == {0.72}            # median of the two lots with interior photos
    assert all(r["aesthetic"]["basis"] == "programme" and r["id"] == "prg-44" and r["lots"] == 3 and r["photo_lots"] == 2
               and r["from"] == "photos_interieur" for r in rows.values())
    # traceability: what each listing's own sheet said
    assert rows[45]["own"] == {"score": 0.80, "basis": "photos_partielles"} and rows[44]["own"] == {"score": 0.68, "basis": "photos_interieur"}
    assert rows[45]["aesthetic"]["note"] == "Esthétique de la résidence (3 lots), d'après les photos de 2 autres lots de la résidence."
    assert "dont celui-ci" in rows[46]["aesthetic"]["note"] and "dont celui-ci" in rows[1702]["aesthetic"]["note"]      # 1702: a copy of lot 44


def test_floor_of_the_programme_the_living_room_decides_and_the_mix_is_recorded():
    rows = P.compute(*owners_case())
    fl = rows[45]["floor"]
    assert all(r["floor"] == fl for r in rows.values())
    assert (fl["floor_type"], fl["wood_floor"]) == ("carrelage", False)
    assert fl["note"] == "Résidence : carrelage dans le séjour, parquet dans les chambres (d'après 2 annonces de la résidence)"
    assert rows[44]["own_floor"] == "parquet" and rows[45]["own_floor"] is None
    # sheets that agree: that floor, a laminate and a parquet are one wood-look answer
    f = P.pool_floor([sheet(0.7, "photos_interieur", "stratifie"), sheet(0.7, "photos_interieur", "stratifie"), sheet(0.7, "texte", "parquet"), None])
    assert (f["floor_type"], f["wood_floor"], f["lots"]) == ("stratifie", True, 3) and "stratifié dans les pièces de vie" in f["note"]
    # verdicts that disagree while nothing names a room: no common floor (each lot keeps its own)
    assert P.pool_floor([sheet(0.7, "photos_interieur", "carrelage"), sheet(0.7, "photos_interieur", "parquet")]) is None
    assert P.pool_floor([sheet(0.7, "texte"), None]) is None
    # one sheet only names the bedrooms' floor: the other verdict is the living room's
    f = P.pool_floor([sheet(0.7, "photos_interieur", "parquet", evidence="photo 3: parquet dans la chambre"), sheet(0.7, "photos_interieur", "carrelage")])
    assert f["floor_type"] == "carrelage" and "parquet dans les chambres" in f["note"]


def test_without_interior_photos_the_text_estimates_are_pooled_and_stay_capped():
    ls = [L(1, reference="45_1321_01_0004"), L(2, reference="45_1321_01_0012"), L(3, reference="45_1321_01_0014")]
    rows = P.compute(ls, {1: sheet(0.80, "texte", conf=0.4), 2: sheet(0.82, "photos_partielles", conf=0.45)}, {}, {})
    assert {r["aesthetic"]["score"] for r in rows.values()} == {0.81} and rows[3]["from"] == "texte"
    assert rows[3]["own"]["basis"] == "regle" and "aucune ne montre l'intérieur" in rows[3]["aesthetic"]["note"]
    assert all(r["floor"] is None for r in rows.values())
    # no sheet at all: the rule estimates, pooled
    rows = P.compute(ls, {}, {}, {})
    assert len({r["aesthetic"]["score"] for r in rows.values()}) == 1 and rows[1]["from"] == "regle" and rows[1]["aesthetic"]["score"] <= 0.85


def test_a_lot_deviates_only_on_its_own_clear_interior_photos_and_the_note_says_why():
    ls = [L(i, reference=f"45_1321_01_{i:04d}") for i in (1, 2, 3, 4)]
    sheets = {1: sheet(0.75, "photos_interieur"), 2: sheet(0.72, "photos_interieur"), 3: sheet(0.70, "photos_interieur"),
              4: sheet(0.40, "photos_interieur", conf=0.7)}                # a raw flat, clearly seen
    rows = P.compute(ls, sheets, {}, {})
    assert [rows[i]["aesthetic"]["score"] for i in (1, 2, 3)] == [0.71, 0.71, 0.71] and rows[4]["score"] == 0.71
    dev = rows[4]["aesthetic"]
    assert (dev["score"], dev["basis"], dev["deviates"]) == (0.40, "photos_interieur", True)
    assert dev["note"].startswith("Les photos de ce lot montrent un niveau différent du reste de la résidence (40 % contre 71 %")
    # the same gap seen with a low confidence, or from the text only, is noise: the programme's note
    for other in (sheet(0.40, "photos_interieur", conf=0.4), sheet(0.40, "texte", conf=0.4)):
        rows = P.compute(ls, {**sheets, 4: other}, {}, {})
        assert rows[4]["aesthetic"]["basis"] == "programme" and abs(rows[4]["aesthetic"]["score"] - rows[1]["aesthetic"]["score"]) <= 0.02
    # an ordinary gap (0.10) never deviates
    rows = P.compute(ls, {**sheets, 4: sheet(0.62, "photos_interieur", conf=0.8)}, {}, {})
    assert len({r["aesthetic"]["score"] for r in rows.values()}) == 1 and not any(r["aesthetic"]["deviates"] for r in rows.values())


# ---- table and read layer ---------------------------------------------------------------------------------------
def test_refresh_follows_the_sheets_and_the_read_layer_lays_the_programme_over_each_lot(conn, cfg, clock):
    src = FakeSource(cfg)
    new = dict(description=NEW, agency_name="SERGIC EAUBONNE", dpe="A")
    src.listings = {"A": record(reference="45_1321_01_0004", **new), "B": record(reference="45_1321_01_0012", surface=82.0, rent_cc=1400.0, **new),
                    "C": record(reference="45_1321_01_0014", surface=68.0, rent_cc=1130.0, **new), "Z": record(rent_cc=1700.0, year_built=1962)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    ids = {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM listings")}
    assert load_listings(cfg.db_path)[0]["programme"] is None                     # no table yet: nothing changes
    answers = {ids["A"]: sheet(0.75, "photos_interieur", "carrelage", note="Parquet dans la chambre (séjour en carrelage gris)"),
               ids["B"]: sheet(0.80, "photos_partielles", conf=0.45),
               ids["C"]: sheet(0.68, "photos_interieur", "parquet", evidence="photo 4: parquet dans la chambre"),
               ids["Z"]: sheet(0.50, "photos_interieur", "parquet")}

    class PerListing(Caller):
        def __call__(self, cfg_, prompt, workdir, mode="full"):
            self.answer = answers[int(workdir.name)]
            return super().__call__(cfg_, prompt, workdir)

    r = enrich.run(conn, cfg, call=PerListing(good_answer()), photos=no_photos)       # the post-step runs at the end of the run
    assert r["ok"] == 4
    rows = P.load_rows(conn)
    assert set(rows) == {ids["A"], ids["B"], ids["C"]} and {x["id"] for x in rows.values()} == {f"prg-{min(ids['A'], ids['B'], ids['C'])}"}
    by = {l["source_id"]: l for l in load_listings(cfg.db_path)}
    assert P.refresh(conn) == {"programmes": 1, "listings": 3}
    by = {l["source_id"]: l for l in load_listings(cfg.db_path)}
    for k in "ABC":
        l = by[k]
        assert l["aesthetic_estimate"]["score"] == 0.72 and l["aesthetic_basis"] == "programme"
        assert l["aesthetic_estimate"]["note"].startswith("Esthétique de la résidence (3 lots), d'après les photos de 2")
        assert (l["floor_type"], l["wood_floor"], l["parquet"]) == ("carrelage", False, "no") and "parquet dans les chambres" in l["floor_note"]
        assert l["programme"]["lots"] == 3 and l["programme"]["photo_lots"] == 2 and l["programme"]["deviates"] is False
    # the lot's own values stay in its sheet and in the row
    assert by["B"]["aesthetic"] == 0.80 and by["B"]["ai"]["aesthetic"]["basis"] == "photos_partielles" and by["B"]["programme"]["own"] == {"score": 0.80, "basis": "photos_partielles"}
    assert by["C"]["ai"]["floor_type"]["value"] == "parquet" and by["C"]["programme"]["own_floor"] == "parquet"
    # a listing outside any programme is untouched
    assert by["Z"]["programme"] is None and by["Z"]["aesthetic_basis"] == "photos_interieur" and by["Z"]["floor_type"] == "parquet"
    # same thing through the single-listing reader and the slim view
    one = get_listing(ids["B"], cfg.db_path)
    assert one["aesthetic_estimate"] == by["B"]["aesthetic_estimate"] and one["programme"]["id"] == by["B"]["programme"]["id"] and one["floor_type"] == "carrelage"
    s = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "B")
    assert s["aesthetic_estimate"]["score"] == 0.72 and s["aesthetic_basis"] == "programme" and s["programme"]["lots"] == 3
    # a removed lot leaves the programme at the next refresh; under two flats there is no programme any more
    conn.execute("UPDATE listings SET status='removed' WHERE id IN (?,?)", (ids["A"], ids["C"]))
    conn.commit()
    assert P.refresh(conn) == {"programmes": 0, "listings": 0}
    assert {l["source_id"]: l["aesthetic_basis"] for l in load_listings(cfg.db_path)}["B"] == "photos_partielles"
