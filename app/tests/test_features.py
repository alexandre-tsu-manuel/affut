import json

import pytest

from appart.features import dedup
from appart.features.commute import drive_time
from appart.features.compute import FeatureComputer, compute_for
from appart.features.geo import haversine_km
from appart.store import upsert_listing

from conftest import record

MAIN_STATION = (48.9211, 2.1849)       # "Mont-Clairet" of the fictional demo network


@pytest.fixture
def fc(cfg):
    return FeatureComputer(cfg)


def listing(**kw):
    base = dict(record(), id=1, source="bienici", source_id="x", parking="unknown", housing_category="unknown")
    base.update(kw)
    return base


def test_exact_location_gives_a_single_value(fc):
    f = fc.compute(listing(lat=48.9230, lon=2.1880, geo_precision_m=0.0))
    a = f["stations"]["rer_a"]
    assert a["station"] == "Mont-Clairet" and a["line"] == "RER A"
    d = haversine_km(48.9230, 2.1880, *MAIN_STATION)
    assert a["distance_km"] == pytest.approx(d, abs=0.001)
    assert a["distance_km_min"] == a["distance_km_max"] == a["distance_km"]
    assert a["walk_min"] == pytest.approx(d * 1.3 / 4.8 * 60, abs=0.06)
    assert a["bike_min"] == pytest.approx(d * 1.3 / 15 * 60, abs=0.06)
    assert a["walk_min_min"] == a["walk_min_max"] == a["walk_min"]
    assert a["peak_trains_per_hour"] == 10.0
    assert a["minutes_to"]["La Défense"] == {"minutes": 9, "line": "RER A"}
    assert a["minutes_to"]["Châtelet-les-Halles"]["minutes"] == 18
    assert a["minutes_to"]["Paris Saint-Lazare"] == {"minutes": 11, "line": "Transilien J"}
    assert f["location"]["basis"] == "exact"


def test_blurred_location_gives_a_min_max_range(fc):
    f = fc.compute(listing(lat=48.9230, lon=2.1880, geo_precision_m=500.0))
    a = f["stations"]["rer_a"]
    assert a["distance_km_min"] == pytest.approx(max(0, a["distance_km"] - 0.5), abs=0.001)
    assert a["distance_km_max"] == pytest.approx(a["distance_km"] + 0.5, abs=0.001)
    assert a["walk_min_min"] < a["walk_min"] < a["walk_min_max"]
    assert a["walk_min_max"] - a["walk_min"] == pytest.approx(0.5 * 1.3 / 4.8 * 60, abs=0.1)
    assert a["bike_min_min"] < a["bike_min_max"]
    w = f["workplace"]
    assert w["distance_km_min"] < w["distance_km"] < w["distance_km_max"]
    assert w["drive_min_min"] < w["drive_min"] < w["drive_min_max"]
    assert f["location"] == {"lat": 48.9230, "lon": 2.1880, "precision_m": 500.0, "basis": "blurred"}


def test_blur_larger_than_the_distance_floors_at_zero(fc):
    f = fc.compute(listing(lat=MAIN_STATION[0], lon=MAIN_STATION[1] + 0.001, geo_precision_m=500.0))
    assert f["stations"]["rer_a"]["distance_km_min"] == 0 and f["stations"]["rer_a"]["walk_min_min"] == 0


def test_city_level_location_has_no_range(fc):
    f = fc.compute(listing(lat=48.92, lon=2.185, geo_precision_m=None))
    a = f["stations"]["rer_a"]
    assert f["location"]["basis"] == "city_level"
    assert a["distance_km"] is not None and a["distance_km_min"] is None and a["walk_min_max"] is None
    f = fc.compute(listing(lat=None, lon=None, geo_precision_m=None, city="Chatou", postal_code="78400"))
    assert f["location"]["basis"] == "commune_centroid" and f["stations"]["rer_a"]["station"] == "Île des Saulaies"
    f = fc.compute(listing(lat=None, lon=None, city=None, postal_code=None))
    assert f["location"]["basis"] == "none" and f["stations"] is None and f["workplace"] is None


def test_three_station_slots(fc):
    f = fc.compute(listing(lat=48.9460, lon=2.2300))          # about 500 m from Val Bruneval
    s = f["stations"]
    assert s["transilien_j"]["station"] == "Val Bruneval"
    assert s["transilien_j"]["peak_trains_per_hour"] == 12.0
    assert s["transilien_j"]["minutes_to"]["Paris Saint-Lazare"]["minutes"] == 13
    assert s["transilien_j"]["minutes_to"]["La Défense"] is None      # not served directly
    assert s["rer_a"]["line"] == "RER A"
    assert s["other_heavy_rail"]["line"] not in ("RER A", "Transilien J")
    assert s["other_heavy_rail"]["line"].startswith(("RER", "Transilien", "TER"))


def test_station_slots_follow_the_emphasised_lines(cfg):
    """No line is built in: the slots are the household's emphasised lines plus the best other heavy rail line."""
    from types import SimpleNamespace
    from appart.features.stations import StationFinder, emphasis_lines, slot_key
    assert slot_key("RER A") == "rer_a" and slot_key("Transilien J") == "transilien_j" and slot_key("Métro 3bis") == "metro_3bis"
    only_j = StationFinder(cfg.stations, cfg.features, ["Transilien J"]).nearest(48.9460, 2.2300, 0)
    assert set(only_j) == {"transilien_j", "other_heavy_rail"}
    assert only_j["other_heavy_rail"]["line"] != "Transilien J"
    none = StationFinder(cfg.stations, cfg.features, []).nearest(48.9230, 2.1880, 0)
    assert set(none) == {"other_heavy_rail"}
    # the household decides; a new installation's region preset names no line; a former config.toml keeps its two
    household = SimpleNamespace(settings={"map": {"emphasis_lines": ["RER B"]}})
    region = SimpleNamespace(legacy=False, region=lambda: {"map": {"emphasis_lines": []}})
    assert emphasis_lines(SimpleNamespace(household=household, deploy=region)) == ["RER B"]
    assert emphasis_lines(SimpleNamespace(household=None, deploy=region)) == []
    assert emphasis_lines(SimpleNamespace(household=None, deploy=None)) == ["RER A", "Transilien J"]


def test_workplace_estimate(fc, cfg):
    f = fc.compute(listing(lat=48.9230, lon=2.1880))
    km = haversine_km(48.9230, 2.1880, cfg.workplace["lat"], cfg.workplace["lon"])
    assert f["workplace"]["distance_km"] == pytest.approx(km, abs=0.001)
    assert f["workplace"]["drive_min"] == pytest.approx(km * 1.35 / 22 * 60, abs=0.06)
    assert f["workplace"]["drive_method"] == "estimate"
    assert drive_time((48.9, 2.2), (48.9, 2.2), cfg.features) == {"minutes": 0.0, "method": "estimate"}


def test_price_per_m2_and_flag(fc):
    assert fc.compute(listing(rent_cc=1500.0, surface=75.0))["price"] == {
        "per_m2": 20.0, "basis": "rent_cc", "flagged": False, "charges_known": None}
    p = fc.compute(listing(rent_cc=None, rent_hc=1400.0, surface=70.0))["price"]
    assert p["per_m2"] == 20.0 and p["basis"] == "rent_hc" and p["flagged"] is True
    assert fc.compute(listing(rent_cc=None, rent_hc=None))["price"]["per_m2"] is None


def test_source_and_text_stay_separate_with_origin(fc):
    f = fc.compute(listing(parking="unknown", cellar=None, air_conditioning=None,
                           description="T3 dont 2 chambres. Une place de parking en sous-sol et une cave. "
                                       "Climatisation réversible. Logement soumis à plafonds de ressources."))
    assert f["merged"]["parking"] == {"value": "yes", "origin": "text"}
    assert f["merged"]["cellar"] == {"value": True, "origin": "text"}
    assert f["summer"]["air_conditioning"] == {"value": True, "origin": "text"}
    assert f["merged"]["rent_capped"] == {"value": "plafonds de ressources", "origin": "text"}
    assert f["merged"]["bedrooms"] == {"value": 2, "origin": "text"}
    f = fc.compute(listing(parking="no", air_conditioning=0, bedrooms=1, housing_category="intermediaire",
                           description="Parking en sous-sol. Climatisation. Deux chambres."))
    assert f["merged"]["parking"] == {"value": "no", "origin": "source"}      # the source field wins...
    assert f["text"]["parking"]["value"] == "yes"                             # ...and the text stays visible
    assert f["summer"]["air_conditioning"] == {"value": False, "origin": "source"}
    assert f["merged"]["bedrooms"] == {"value": 1, "origin": "source"}
    assert f["merged"]["rent_capped"] == {"value": "category_intermediaire", "origin": "source"}


def test_summer_inputs(fc):
    f = fc.compute(listing(floor=4, floors_in_building=4, dpe="B", year_built=2019, exposition="Sud Ouest",
                           description="Appartement traversant, volets roulants électriques."))["summer"]
    assert f["top_floor"] == {"value": True, "origin": "source"}
    assert (f["dpe"], f["year_built"]) == ("B", 2019)
    assert f["through"] == {"value": True, "origin": "text"}
    assert f["exposure"] == {"value": "Sud Ouest", "directions": ["O", "S"], "origin": "source"}
    assert f["shutters"] == {"value": True, "kinds": ["volets"], "origin": "text"}
    f = fc.compute(listing(floor=2, floors_in_building=5, description="Au 2ème étage, exposé plein sud."))["summer"]
    assert f["top_floor"] == {"value": False, "origin": "source"}
    assert f["exposure"]["directions"] == ["S"] and f["exposure"]["origin"] == "text"
    f = fc.compute(listing(floor=5, floors_in_building=None, description="Au 5ème et dernier étage."))["summer"]
    assert f["top_floor"] == {"value": True, "origin": "text"}
    assert "score" not in json.dumps(fc.compute(listing()))                   # inputs only, never a score


def test_furnished_contradiction(fc):
    f = fc.compute(listing(furnished=0, description="Appartement loué meublé, chambre en colocation."))
    assert f["merged"]["furnished_contradiction"] is True and f["text"]["flat_sharing"]["value"] == "yes"
    assert fc.compute(listing(furnished=0, description="Cuisine aménagée et meublée.")
                      )["merged"]["furnished_contradiction"] is False


def L(i, source, **kw):
    return dict({"id": i, "source": source, "postal_code": "78190", "surface": 70.0, "rooms": 3, "rent_cc": 1500.0,
                 "rent_hc": None, "reference": None}, **kw)


def test_duplicate_grouping_rules():
    """The rule itself (photos, description, twin lots, chaining) is covered in test_dedup.py."""
    g = dedup.group([
        L(1, "bienici"), L(2, "inli", surface=70.8, rent_cc=1515.0),             # alike, same price: no evidence, no group
        L(4, "cdchabitat", postal_code="78280"),
        L(7, "bienici", postal_code="95100", surface=90, reference="A000-900155"),
        L(8, "cdchabitat", postal_code="95100", surface=90.5, rent_cc=900.0, reference="a000 900155"),
        L(9, "jinka", postal_code="95100", surface=55, reference="A000-900155"),  # same reference, other surface
    ])
    assert g[1] is None and g[2] is None and g[4] is None
    assert g[7] == g[8] == "dup-7" and g[9] is None                              # same agency reference, whatever the rent


def test_duplicates_never_within_the_landlords_own_site():
    g = dedup.group([L(1, "inli", reference="LOT-123456"), L(2, "inli", reference="LOT-123456")])
    assert g == {1: None, 2: None}


def test_compute_for_stores_features_apart_and_is_recomputable(conn, cfg):
    now = "2026-11-12T00:00:00Z"
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (now,)).lastrowid
    a, _ = upsert_listing(conn, run_id, now, "bienici", "a", record(geo_precision_m=50.0, reference="LOT-123456"))
    b, _ = upsert_listing(conn, run_id, now, "inli", "b", record(rent_cc=1510.0, reference="LOT-123456"))
    before = [tuple(r) for r in conn.execute("SELECT * FROM listings ORDER BY id")]
    assert compute_for(conn, cfg, [a]) == 1
    assert compute_for(conn, cfg, None) == 2
    rows = {r["listing_id"]: r for r in conn.execute("SELECT * FROM features")}
    assert rows[a]["dup_group"] == rows[b]["dup_group"] == f"dup-{a}"
    data = json.loads(rows[a]["data"])
    assert set(data) == {"location", "stations", "workplace", "text", "merged", "summer", "price", "transit_options",
                         "transit_hubs", "paris_minutes", "transit_weights", "transit_data_complete",
                         "safety", "qpv_context", "shops", "neighbourhood", "town", "home", "door_to_door"}
    assert [tuple(r) for r in conn.execute("SELECT * FROM listings ORDER BY id")] == before   # source data untouched
