"""Access to Paris by any line: options, door-to-hub times, weighted summary."""
import pytest

from appart.features.compute import FeatureComputer
from appart.features.transit import Transit

HUBS = ["La Défense", "Charles de Gaulle-Étoile", "Auber/Saint-Lazare", "Châtelet-les-Halles", "Gare du Nord"]


@pytest.fixture(scope="module")
def T():
    from appart.config import load_config
    cfg = load_config()
    return Transit(cfg.stations, cfg.raw["transit"], cfg.features)


def station(T, name):
    return next(s for s in T.stations if s["name"] == name)


def near(T, name, dlat=0.0015):
    s = station(T, name)
    return s["lat"] + dlat, s["lon"]            # about 170 m north of the station


def test_listing_next_to_a_t2_stop(T):
    r = T.compute(*near(T, "Pont des Gabariers"), 0)
    b = r["transit_hubs"]["La Défense"]["walk"]["offpeak"]
    assert (b["station"], b["line"], b["mode"], b["transfer"]) == ("Pont des Gabariers", "T2", "tram", None)
    assert b["ride_min"] == 15 and b["wait_min"] == pytest.approx(30 / 8.0, abs=0.06) and b["access_mode"] == "walk"
    assert b["minutes"] == pytest.approx(b["access_min"] + b["wait_min"] + b["ride_min"], abs=0.11)
    assert b["minutes_min"] == b["minutes_max"] == b["minutes"]            # exact position
    peak = r["transit_hubs"]["La Défense"]["walk"]["peak"]
    assert peak["wait_min"] == pytest.approx(30 / 15.0, abs=0.06) and peak["minutes"] < b["minutes"]
    opt = next(o for o in r["transit_options"] if o["line"] == "T2")
    assert opt["used_by_best_route"] and opt["walk_reachable"] and opt["direct_hubs"] == ["La Défense"]
    assert opt["wait_offpeak_min"] == pytest.approx(30 / opt["offpeak_trains_per_hour"], abs=0.06)
    assert opt["walk_min"] == pytest.approx(opt["distance_km"] * 1.3 / 4.8 * 60, abs=0.06)


def test_line_that_needs_a_transfer(T):
    r = T.compute(*near(T, "Pont des Gabariers"), 0)
    b = r["transit_hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]         # T2 stops at La Défense
    assert b["line"] == "T2" and b["transfer"]["via"] == "La Défense" and b["transfer"]["line"] == "RER A"
    assert b["transfer"]["penalty_min"] == 6 and b["transfer"]["source"] == "timetable"
    assert b["transfer"]["board_station"] == "La Défense" and b["transfer"]["walk_min"] == 0
    assert b["minutes"] == pytest.approx(b["access_min"] + b["wait_min"] + b["ride_min"] + 6
                                         + b["transfer"]["wait_min"] + b["transfer"]["ride_min"], abs=0.11)
    direct = r["transit_hubs"]["La Défense"]["walk"]["offpeak"]["minutes"]
    assert b["minutes"] > direct + 6


def test_listing_next_to_an_rer_a_station(T):
    r = T.compute(*near(T, "Mont-Clairet"), 0)
    for hub, ride in (("La Défense", 9), ("Charles de Gaulle-Étoile", 14), ("Châtelet-les-Halles", 19)):
        b = r["transit_hubs"][hub]["walk"]["offpeak"]
        assert (b["line"], b["ride_min"], b["transfer"]) == ("RER A", ride, None)
    sl = r["transit_hubs"]["Auber/Saint-Lazare"]["walk"]["peak"]            # Auber by RER A or Saint-Lazare by J/L
    assert sl["transfer"] is None and sl["line"] in ("RER A", "Transilien J", "Transilien L")
    assert {o["line"] for o in r["transit_options"] if o["station"] == "Mont-Clairet"} >= {
        "RER A", "Transilien J", "Transilien L"}
    p = r["paris_minutes"]["walk"]                     # default weights: Châtelet only
    assert p["paris_minutes_offpeak"]["value"] == r["transit_hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["minutes"]
    assert p["paris_minutes_peak"]["value"] <= p["paris_minutes_offpeak"]["value"]


def test_weights_are_configurable(T):
    from appart.config import load_config
    import copy
    cfg = load_config()
    conf = copy.deepcopy(cfg.raw["transit"])
    for h in conf["hubs"]:
        conf["hubs"][h]["weight"] = 0.0 if h == "Gare du Nord" else 1.0
    r = Transit(cfg.stations, conf, cfg.features).compute(*near(T, "Mont-Clairet"), 0)
    hubs = [r["transit_hubs"][h]["walk"]["offpeak"]["minutes"] for h in HUBS[:4]]
    assert r["paris_minutes"]["walk"]["paris_minutes_offpeak"]["value"] == pytest.approx(sum(hubs) / 4, abs=0.06)


def test_transilien_j_to_chatelet_changes_at_saint_lazare_by_metro_14(T):
    s = station(T, "Mont-Clairet")
    j = next(l for l in s["lines"] if l["line"] == "Transilien J")
    t = T._to_hub(s, j, "Châtelet-les-Halles", "offpeak")
    tr = t["transfer"]
    assert (tr["via"], tr["from_station"], tr["board_station"], tr["line"]) == (
        "Auber/Saint-Lazare", "Gare Saint-Lazare", "Gare Saint-Lazare", "Métro 14")
    assert tr["walk_min"] == 0 and tr["ride_min"] == 4 and tr["wait_min"] == pytest.approx(30 / 20.0, abs=0.06)
    assert tr["source"] == "timetable"
    assert t["minutes"] == pytest.approx(t["wait_min"] + t["ride_min"] + 6 + tr["wait_min"] + 4, abs=0.11)
    # the walk inside the complex is charged when the change needs it: RER E arrives at Haussmann
    assert T._transfer("Auber/Saint-Lazare", "Haussmann Saint-Lazare", "Châtelet-les-Halles", "offpeak")["walk_min"] == 4
    a = next(l for l in s["lines"] if l["line"] == "RER A")
    direct = T._to_hub(s, a, "Châtelet-les-Halles", "offpeak")
    assert direct["transfer"] is None and direct["ride_min"] == 19 and direct["minutes"] < t["minutes"]


def test_listing_between_two_lines_picks_per_hub(T):
    a, b = station(T, "Pont des Gabariers"), station(T, "Mont-Clairet")
    lat, lon = (a["lat"] + b["lat"]) / 2, (a["lon"] + b["lon"]) / 2
    r = T.compute(lat, lon, 0)
    stations = {o["station"] for o in r["transit_options"]}
    assert len(stations) >= 2 and len({o["line"] for o in r["transit_options"]}) >= 2
    walk = r["transit_hubs"]["La Défense"]["walk"]["offpeak"]
    bike = r["transit_hubs"]["La Défense"]["bike"]["offpeak"]
    assert bike["minutes"] <= (walk["minutes"] if walk else 999)           # a bike never makes it worse
    assert bike["access_mode"] in ("walk", "bike") and bike["access_min"] <= 15
    for o in r["transit_options"]:
        assert o["walk_reachable"] == (o["walk_min"] <= 25) and o["bike_reachable"] == (o["bike_min"] <= 15)


def test_blurred_location_gives_ranges(T):
    lat, lon = near(T, "Mont-Clairet", 0.004)
    exact, blur = T.compute(lat, lon, 0), T.compute(lat, lon, 300)
    e = exact["transit_hubs"]["La Défense"]["walk"]["offpeak"]
    b = blur["transit_hubs"]["La Défense"]["walk"]["offpeak"]
    assert b["minutes"] == e["minutes"] and b["minutes_min"] < b["minutes"] < b["minutes_max"]
    assert b["minutes_max"] - b["minutes"] == pytest.approx(0.3 * 1.3 / 4.8 * 60, abs=0.15)
    p = blur["paris_minutes"]["walk"]["paris_minutes_offpeak"]
    assert p["min"] < p["value"] < p["max"]
    o = blur["transit_options"][0]
    assert o["walk_min_min"] < o["walk_min"] < o["walk_min_max"] and o["bike_min_min"] < o["bike_min_max"]
    city = T.compute(lat, lon, None)["paris_minutes"]["walk"]["paris_minutes_offpeak"]
    assert city["value"] == p["value"] and city["min"] is None and city["max"] is None


def test_nothing_within_reach(T):
    r = T.compute(49.20, 1.60, 0)                                           # countryside, no station
    assert r["transit_options"] == [] and r["transit_hubs"]["La Défense"]["walk"]["offpeak"] is None
    assert r["paris_minutes"]["bike"]["paris_minutes_offpeak"] == {"value": None, "min": None, "max": None}


def test_station_inside_a_hub_and_in_paris_stations_count(T):
    r = T.compute(*near(T, "La Défense"), 0)
    b = r["transit_hubs"]["La Défense"]["walk"]["offpeak"]
    assert b["wait_min"] == 0 and b["ride_min"] == 0 and b["minutes"] == b["access_min"]
    r = T.compute(*near(T, "Gare Saint-Lazare"), 0)
    assert any(o["in_paris"] for o in r["transit_options"])
    assert r["transit_hubs"]["Auber/Saint-Lazare"]["walk"]["offpeak"]["ride_min"] == 0


def test_hub_table_and_weights(T):
    links = {(l["from_station"], l["to"]): l for l in T.hub_table() if l["period"] == "offpeak"}
    assert links[("La Défense", "Châtelet-les-Halles")]["lines"] == ["RER A"]
    gdn = links[("Gare du Nord", "Châtelet-les-Halles")]
    assert gdn["lines"] == ["RER B", "RER D"] and gdn["ride"] == 3 and gdn["source"] == "timetable"
    assert gdn["wait"] == pytest.approx(30 / gdn["trains_per_hour"], abs=0.06)           # combined frequency
    assert links[("Auber", "Châtelet-les-Halles")]["ride"] == 2
    assert links[("Auber", "Gare du Nord")]["source"] == "constant"       # no direct link in the data
    assert T.weights == {"La Défense": 0.0, "Charles de Gaulle-Étoile": 0.0, "Auber/Saint-Lazare": 0.0,
                         "Châtelet-les-Halles": 1.0, "Gare du Nord": 0.0}
    assert T._wait(1.0) == 20 and T._wait(0) is None and T._wait(None) is None       # capped average wait


def test_existing_station_fields_are_unchanged(cfg):
    f = FeatureComputer(cfg).compute({"lat": 48.9230, "lon": 2.1880, "geo_precision_m": 0.0})
    assert f["stations"]["rer_a"]["station"] == "Mont-Clairet"
    assert f["stations"]["rer_a"]["minutes_to"]["La Défense"] == {"minutes": 9, "line": "RER A"}
    assert f["paris_minutes"]["walk"]["paris_minutes_offpeak"]["value"] > 0
    none = FeatureComputer(cfg).compute({"lat": None, "lon": None})
    assert none["transit_options"] is None and none["paris_minutes"] is None


def test_listing_beyond_the_station_data_is_flagged_not_reported_as_without_train(cfg):
    fc = FeatureComputer(cfg)
    assert fc.compute({"lat": 48.9230, "lon": 2.1880, "geo_precision_m": 0.0})["transit_data_complete"] is True
    # about 20 km away: beyond the 15 km disc but inside the 45-minute driving zone that stations.json now covers
    assert fc.compute({"lat": 49.036, "lon": 2.076, "geo_precision_m": 0.0})["transit_data_complete"] is True
    # far outside both (about 45 km south-east)
    assert fc.compute({"lat": 48.54, "lon": 2.66, "geo_precision_m": 0.0})["transit_data_complete"] is False
    # without the isochrone file, only the disc around the workplace counts
    cfg.raw["transit"]["coverage_iso_file"] = "missing.geojson"
    assert FeatureComputer(cfg).compute({"lat": 49.036, "lon": 2.076, "geo_precision_m": 0.0}
                                        )["transit_data_complete"] is False
