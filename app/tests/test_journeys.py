"""Door-to-door journeys (features/gtfsroute.py, features/journeys.py) on a tiny synthetic GTFS.

Network (all on one west-east street, 1 km = 0.01366 deg of longitude at this latitude):
  RER A   : Gare A (H) -> Châtelet, every 10 min, 20 min ride
  train J : Gare J (S) -> Hub (X), every 15 min, 10 min; métro 14: Hub métro (X2) -> Châtelet, every 5 min, 5 min;
            X -> X2 on foot in 3 min (transfers.txt)
  bus 272 : Arrêt Loin (B1) -> Arrêt Gare A (B2), 6 min, every 10 min in the peak, every 30 min off-peak;
            B2 -> H on foot in 2 min (transfers.txt)
  a train of another service day and a night bus that must never be used.
"""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from appart.db import connect
from appart.features import gtfsroute as g
from appart.features import journeys as J

LAT = 48.9
KM = 1 / (111.32 * np.cos(np.radians(LAT)))          # degrees of longitude per km
H, S, B1 = 2.2, 2.2 + 6 * KM, 2.2 - 2.5 * KM
STOPS = [("H", "Gare A", H, "P_H"), ("C", "Châtelet", 2.35, "P_C"), ("S", "Gare J", S, "P_S"), ("X", "Hub", 2.3, "P_X"),
         ("X2", "Hub métro", 2.3005, "P_X"), ("B1", "Arrêt Loin", B1, "P_B1"), ("B2", "Arrêt Gare A", H + 0.0004, "P_H"),
         ("CB", "Châtelet bus", 2.3501, "P_C")]
t = lambda sec: f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


@pytest.fixture(scope="module")
def gtfs(tmp_path_factory):
    d = tmp_path_factory.mktemp("gtfs")
    (d / "stops.txt").write_text("stop_id,stop_name,stop_lon,stop_lat,location_type,parent_station\n" + "".join(
        f"{i},{n},{lon},{LAT},0,{p}\n" for i, n, lon, p in STOPS) + "P_H,Gare A,2.2,48.9,1,\n", encoding="utf-8")
    (d / "routes.txt").write_text("route_id,route_short_name,route_long_name,route_type,route_color,route_text_color\n"
                                  "RA,A,A,2,eb2132,ffffff\nRJ,J,J,2,cec73d,000000\nM14,14,14,1,640082,ffffff\nB272,272,272,3,82c8e6,000000\nBN,N1,N1,3,000000,ffffff\n", encoding="utf-8")
    (d / "calendar.txt").write_text("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                                    "WD,1,1,1,1,1,0,0,20261101,20261130\nSUN,0,0,0,0,0,0,1,20261101,20261130\nEXC,1,1,1,1,1,0,0,20261101,20261130\n", encoding="utf-8")
    (d / "calendar_dates.txt").write_text("service_id,date,exception_type\nEXC,20261117,2\n", encoding="utf-8")
    (d / "transfers.txt").write_text("from_stop_id,to_stop_id,transfer_type,min_transfer_time\nX,X2,2,180\nX2,X,2,180\nB2,H,2,120\nH,B2,2,120\n", encoding="utf-8")
    trips, times = ["route_id,service_id,trip_id\n"], ["trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n"]

    def trip(route, service, name, legs):
        trips.append(f"{route},{service},{name}\n")
        for k, (stop, sec) in enumerate(legs):
            times.append(f"{name},{t(sec)},{t(sec)},{stop},{k},0,0\n")
    for dep in range(6 * 3600, 19 * 3600, 600):
        trip("RA", "WD", f"a{dep}", [("H", dep), ("C", dep + 1200)])
    for dep in range(6 * 3600, 19 * 3600, 900):
        trip("RJ", "WD", f"j{dep}", [("S", dep), ("X", dep + 600)])
    for dep in range(6 * 3600, 19 * 3600, 300):
        trip("M14", "WD", f"m{dep}", [("X2", dep), ("C", dep + 300)])
    for dep in list(range(6 * 3600 + 420, 9 * 3600, 600)) + list(range(9 * 3600 + 420, 19 * 3600, 1800)):
        trip("B272", "WD", f"b{dep}", [("B1", dep), ("B2", dep + 360)])
    trip("RA", "SUN", "sunday", [("B1", 8 * 3600), ("C", 8 * 3600 + 60)])           # another day: a 1 min miracle
    trip("RA", "EXC", "cancelled", [("B1", 8 * 3600), ("C", 8 * 3600 + 60)])        # removed that day by calendar_dates
    trip("BN", "WD", "night", [("B1", 23 * 3600), ("CB", 23 * 3600 + 60)])
    (d / "trips.txt").write_text("".join(trips), encoding="utf-8")
    (d / "stop_times.txt").write_text("".join(times), encoding="utf-8")
    return d


@pytest.fixture(scope="module")
def net(gtfs):
    tt = g.build_timetable(gtfs, "20261117", window=(6 * 3600 + 1800, 19 * 3600))
    targets = J.find_targets(tt, J.DEFAULTS | {"target_parents": ["P_C"]})
    return tt, g.scan(tt, targets, True, 120), g.scan(tt, targets, False, 120), targets


@pytest.fixture(scope="module")
def jj(net):
    tt, p_all, p_rail, _ = net
    return J.Journeys(tt, p_all, p_rail, {"target_parents": ["P_C"]}, {"walk_kmh": 4.8, "walk_detour": 1.3, "bike_kmh": 15.0, "bike_detour": 1.3})


def test_timetable_keeps_only_the_service_day_and_the_window(net):
    tt, *_ = net
    assert tt.meta["trips"] == sum(1 for _ in range(6 * 3600, 19 * 3600, 600)) + 52 + 156 + 38 + 1          # no Sunday, no cancelled trip
    routes = set(tt.route_short[tt.trip_route[tt.c_trip]].tolist())
    assert routes == {"A", "J", "14", "272"}                              # the night bus leaves outside the window
    assert int(tt.c_dep.min()) >= 6 * 3600 + 1800 and np.all(np.diff(tt.c_dep) >= 0)
    hw = tt.headways(tt.stop_index["B1"], tt.route_id.tolist().index("B272"))
    assert hw["headway_peak_min"] == 10 and hw["headway_offpeak_min"] == 30 and hw["last_departure"] == "18:37"


def test_targets_are_the_rail_platforms_of_the_destination(net):
    tt, _, _, targets = net
    assert [str(tt.stop_id[s]) for s in targets] == ["C"]                 # not "Châtelet bus"


def test_direct_ride_and_profile_lookup(net):
    tt, p_all, *_ = net
    r = g.Router(tt, p_all)
    h = tt.stop_index["H"]
    arr, latest, stop, sec, enter, exit_ = r.best([(h, 60)], 8 * 3600 + 60)      # at the door 08:01, platform 08:02 -> the 08:10
    assert (g.fmt_time(arr), g.fmt_time(latest)) == ("08:30", "08:09")
    legs = r.legs(stop, enter, exit_, arr)
    assert [(l["kind"], l.get("dep"), l.get("arr")) for l in legs] == [("ride", 8 * 3600 + 600, 8 * 3600 + 1800)]
    assert r.best([(h, 0)], 8 * 3600)[0] == 8 * 3600 + 1200                       # exactly on time: caught
    assert p_all.lookup(h, 19 * 3600) is None                                     # after the last train


def test_transfer_needs_the_walk_plus_the_buffer(net):
    tt, p_all, *_ = net
    r = g.Router(tt, p_all)
    b = r.best([(tt.stop_index["S"], 0)], 8 * 3600)
    legs = r.legs(b[2], b[4], b[5], b[0])
    # J 08:00-08:10, 3 min walk + 2 min buffer -> métro of 08:15, Châtelet 08:20
    assert [l["kind"] for l in legs] == ["ride", "walk", "ride"] and legs[1]["sec"] == 180
    assert (legs[2]["dep"], b[0]) == (8 * 3600 + 900, 8 * 3600 + 1200)
    strict = g.Router(tt, g.scan(tt, {tt.stop_index["C"]: 0}, True, 180))        # 3 + 3 min: the 08:15 is missed
    assert strict.best([(tt.stop_index["S"], 0)], 8 * 3600)[0] == 8 * 3600 + 1500


def test_rail_only_profile_never_rides_a_bus(net):
    tt, p_all, p_rail, _ = net
    b1 = tt.stop_index["B1"]
    assert g.Router(tt, p_all).best([(b1, 0)], 8 * 3600) is not None
    assert g.Router(tt, p_rail).best([(b1, 0)], 8 * 3600) is None


def test_next_to_the_station_regular_line_average_wait_is_half_the_headway(jj):
    d = jj.compute(LAT, H)                                                        # at the platform: no walk
    for mode in ("walk_only", "walk_no_bus"):
        for period in J.PERIODS:
            x = d[mode][period]
            # a train every 10 min: 5 min of wait on average + 1 min margin + 20 min ride
            assert x["minutes"] == x["minutes_average"] == 26.0 and x["wait_first_min"] == 6.0 and x["wait_transfer_min"] == 0
            assert (x["walk_min"], x["wait_min"], x["ride_min"]) == (0, 6.0, 20) and x["transfers"] == 0 and x["bus_legs"] == 0 and x["penalty_min"] == 0
            # with the timetable in hand: the wait before leaving counts up to 5 min (median of 0.25 ... 9.75 capped) + margin
            assert 25.0 <= x["minutes_planned"] <= 26.0 and x["minutes_planned"] <= x["minutes_average"]
            assert x["minutes_lo"] < x["minutes"] < x["minutes_hi"] and x["minutes_hi"] - x["minutes_lo"] == pytest.approx(8, abs=0.6)
            ride = x["legs"][1]
            assert (ride["line"], ride["headway_min"], ride["wait_avg_min"], ride["first"]) == ("RER A", 10, 5, True)
            assert x["summary"].endswith("RER A Gare A")
    assert d["headline"]["offpeak"] == {"mode": "walk_no_bus", "minutes": 26.0, "minutes_scored": 26.0, "minutes_average": 26.0,
                                        "minutes_planned": d["walk_no_bus"]["offpeak"]["minutes_planned"], "bike_minutes": None}
    assert d["access_method"] == "estimate" and "target" not in d and d["service_date"] == "20261117"


def test_irregular_gaps_cost_more_than_half_the_mean_headway(jj, net):
    tt = net[0]
    b1, b2, r = tt.stop_index["B1"], tt.stop_index["B2"], tt.route_id.tolist().index("B272")
    assert jj.line_wait(b1, b2, r, "peak") == {"headway_min": 10, "wait_avg_min": 5, "departures": 12}
    assert jj.line_wait(b1, b2, r, "offpeak") == {"headway_min": 30, "wait_avg_min": 15, "departures": 12}
    assert jj.line_wait(b2, b1, r, "peak") == {"headway_min": None, "wait_avg_min": None, "departures": 0}      # the line does not go that way
    # gaps of 2 and 18 min: 10 min of mean headway, but (4 + 324) / (2 x 20) = 8.2 min of mean wait, not 5
    odd = J.Journeys(tt, jj.r_all.p, jj.r_rail.p, {"target_parents": ["P_C"]}, {})
    deps = np.array([0, 120, 1200, 1320, 2400], dtype=np.float64)
    gaps = np.diff(deps)
    assert round(float((gaps ** 2).sum() / (2 * gaps.sum())) / 60, 1) == 8.2 and odd.samples["peak"][0] == 7 * 3600 + 15
    # off-peak the bus runs every 30 min: the journey from its stop waits 15 min on average for it
    x = jj.compute(LAT, B1)["walk_only"]["offpeak"]
    assert x["wait_first_min"] == pytest.approx(16.0, abs=0.01) and x["legs"][1]["wait_avg_min"] == 15 and x["minutes_planned"] < x["minutes_average"] - 8


def test_with_a_transfer(net):
    tt, p_all, p_rail, _ = net
    # walking out of reach of the other stations: only Gare J can be used
    jj = J.Journeys(tt, p_all, p_rail, {"target_parents": ["P_C"], "walk_max_min": 10}, {})
    x = jj.compute(LAT, S)["walk_only"]["peak"]
    assert x["transfers"] == 1 and [l["line"] for l in x["legs"] if l["kind"] == "ride"] == ["Transilien J", "Métro 14"]
    assert x["summary"].endswith("Transilien J Gare J → Métro 14 Hub métro")
    # J every 15 min: 7.5 min + 1 min margin before it; the change: 3 min of walk, then the 2 min buffer make the métro
    # of 5 min later every time (J arrives at :10, the métro leaves at :15): 2 min of wait, the same for every departure
    assert (x["walk_min"], x["ride_min"], x["wait_first_min"], x["wait_transfer_min"]) == (3, 15, 8.5, 2)
    assert x["minutes_average"] == 28.5 == x["walk_min"] + x["wait_min"] + x["ride_min"]
    first, second = [l for l in x["legs"] if l["kind"] == "ride"]
    assert (first["headway_min"], first["wait_avg_min"], first["first"]) == (15, 7.5, True) and (second["headway_min"], second["first"]) == (5, False)


def test_wait_mode_planned_is_the_configured_time(net):
    tt, p_all, p_rail, _ = net
    avg = J.Journeys(tt, p_all, p_rail, {"target_parents": ["P_C"]}, {})
    plan = J.Journeys(tt, p_all, p_rail, {"target_parents": ["P_C"], "wait_mode": "planned"}, {})
    assert avg.version != plan.version                                            # the cache of positions is not shared
    a, b = avg.compute(LAT, B1)["walk_only"]["offpeak"], plan.compute(LAT, B1)["walk_only"]["offpeak"]
    assert (a["minutes_average"], a["minutes_planned"]) == (b["minutes_average"], b["minutes_planned"])
    assert a["minutes"] == a["minutes_average"] and b["minutes"] == b["minutes_planned"] and b["minutes_scored"] == b["minutes"] + 3
    assert plan.compute(LAT, B1)["headline"]["offpeak"]["minutes"] == b["minutes_planned"]


def test_bus_feeder_far_from_rail_bike_alternative_and_penalty(jj):
    d = jj.compute(LAT, B1 + 0.0003)                                              # 2.5 km from Gare A, bus stop at the door
    assert d["walk_no_bus"] == {"peak": None, "offpeak": None}                    # 40 min on foot: out of reach
    pk, of = d["walk_only"]["peak"], d["walk_only"]["offpeak"]
    assert pk["bus_legs"] == 1 and pk["transfers"] == 1 and pk["summary"].endswith("bus 272 (6 min) → RER A Gare A")
    assert pk["penalty_min"] == 3 and pk["minutes_scored"] == pytest.approx(pk["minutes"] + 3)       # a bus every 10 min
    assert of["penalty_min"] == 3                                                 # flat: the 30 min headway is in the minutes, not in the penalty
    assert of["minutes"] > pk["minutes"] + 8                                      # ... 15 min of average wait instead of 5
    bus = next(l for l in pk["legs"] if l.get("mode") == "bus")
    assert (bus["headway_peak_min"], bus["headway_offpeak_min"], bus["last_departure"]) == (10, 30, "18:37")
    # bus 6 + walk 2 + buffer 2 + RER 20 and the waits: about 40 min; by bike 13 min + lock + RER: faster
    assert 38 <= pk["minutes"] <= 50
    bike = d["bike"]["peak"]
    assert bike["access_mode"] == "bike" and bike["bus_legs"] == 0 and bike["legs"][0]["kind"] == "bike" and 12.5 < bike["access_min"] < 13.5
    assert d["headline"]["peak"] == {"mode": "walk_only", "minutes": pk["minutes"], "minutes_scored": pk["minutes_scored"],
                                     "minutes_average": pk["minutes_average"], "minutes_planned": pk["minutes_planned"],
                                     "bike_minutes": bike["minutes"] if bike["minutes"] < pk["minutes"] else None}
    assert bike["wait_first_min"] == pytest.approx(8.0, abs=0.3)                  # same rule for the first train: 5 min + lock 2 + margin 1
    assert [b["line"] for b in d["bus_near"]] == ["272"] and d["bus_near"][0]["stop"] == "Arrêt Loin"


def test_bus_beats_a_long_walk_but_the_headline_counts_the_penalty(jj):
    # 1.8 km from the station (29 min on foot, allowed here up to 35), a bus stop 700 m away (11 min): the bus journey is the fastest
    far = J.Journeys(jj.tt, jj.r_all.p, jj.r_rail.p, {"target_parents": ["P_C"], "walk_max_min": 35}, {})
    d = far.compute(LAT, B1 + 0.7 * KM)
    a, b = d["walk_only"]["peak"], d["walk_no_bus"]["peak"]
    assert b["bus_legs"] == 0 and 28 < b["access_min"] < 31
    assert a["bus_legs"] == 1 and a["minutes"] < b["minutes"] - 3 and 11 < a["access_min"] < 12
    best = min((a, b), key=lambda x: x["minutes_scored"])
    assert d["headline"]["peak"]["minutes"] == best["minutes"]


def test_routed_access_times_replace_the_estimates(jj):
    lat, lon = LAT, H - 1.0 * KM
    cand = jj.candidates(lat, lon)
    item = jj.routing_item(lat, lon, cand)
    h = jj.tt.stop_index["H"]
    assert h in item["_walk"] and h in item["_bike"]
    routed = {"walk": [1500.0 if s == h else None for s in item["_walk"]], "bike": [400.0 for _ in item["_bike"]]}
    d = jj.compute(lat, lon, routed, cand, item)
    assert d["walk_no_bus"]["peak"]["access_min"] == 25.0 and d["access_method"] in ("valhalla", "mixed")
    assert d["bike"]["peak"]["access_min"] == pytest.approx(6.7, abs=0.05)
    assert jj.compute(lat, lon)["walk_no_bus"]["peak"]["access_min"] == pytest.approx(16.25, abs=0.11)      # 1 km x 1.3 at 4.8 km/h
    # a routed time impossibly short for the distance (wrong snap) is ignored
    bad = {"walk": [10.0 for _ in item["_walk"]], "bike": [1.0 for _ in item["_bike"]]}
    assert jj.compute(lat, lon, bad, cand, item)["walk_no_bus"]["peak"]["access_min"] == pytest.approx(16.25, abs=0.11)


def test_encoded_path():
    assert J.encode_path([[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]]) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"


def test_feature_step_cache_and_approx_flag(gtfs, tmp_path, monkeypatch):
    stations = [{"lat": LAT - 0.02, "lon": B1 - 0.02}, {"lat": LAT + 0.02, "lon": 2.36}]
    raw = {"journeys": {"gtfs_dir": str(gtfs), "data_dir": str(tmp_path / "transit"), "target_parents": ["P_C"]},
           "routing": {"enabled": False}, "features": {"walk_kmh": 4.8, "walk_detour": 1.3, "bike_kmh": 15.0, "bike_detour": 1.3}}
    cfg = SimpleNamespace(raw=raw, base=tmp_path, stations=stations, features=raw["features"])
    conn = connect(tmp_path / "t.db")
    locs = [{"lat": LAT, "lon": H, "basis": "exact"}, {"lat": None, "lon": None, "basis": "none"}, {"lat": LAT, "lon": H, "basis": "commune_centroid"}]
    assert J.door_to_door(conn, cfg, locs) == [None, None, None]                  # no timetable built yet: nothing, no error
    info = J.build(cfg)
    assert info["targets"] == 1 and info["connections"] > 300
    out = J.door_to_door(conn, cfg, locs, now="2026-11-13T00:00:00Z")
    assert out[1] is None and out[0]["approx"] is False and out[2]["approx"] is True and out[2]["loc_basis"] == "commune_centroid"
    assert out[0]["walk_only"]["peak"]["minutes"] == out[2]["walk_only"]["peak"]["minutes"]
    rows = conn.execute("SELECT loc_key, version, data FROM journey_cache2 WHERE destination_id='paris'").fetchall()
    assert sorted(r["loc_key"] for r in rows) == ["48.90000,2.20000", "48.90000,2.20000~"]       # exact and approximate positions apart
    assert "approx" not in json.loads(rows[0]["data"])                             # the flag is the listing's, not the position's
    # served from the cache: the computation is not called again
    monkeypatch.setattr(J.Journeys, "compute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("recomputed")))
    assert J.door_to_door(conn, cfg, locs)[0]["walk_only"] == out[0]["walk_only"]
    # other parameters: another version, computed again
    raw["journeys"]["bus_leg_penalty_min"] = 5
    assert J.door_to_door(conn, cfg, locs) == [None, None, None]                  # (the failing stub is caught: feature left empty)
    conn.close()


def test_read_layer_slim_keeps_the_numbers_only(jj):
    from appart.readlayer import _brief_door
    d = {**jj.compute(LAT, B1 + 0.0003), "approx": True, "loc_basis": "commune_centroid"}
    b = _brief_door(d)
    assert b["approx"] is True and b["headline"] == d["headline"] and "bus_near" not in b
    assert set(b["walk_only"]["peak"]) == {"minutes", "minutes_average", "minutes_planned", "minutes_scored", "bus_legs", "transfers", "summary"}
    assert b["walk_no_bus"] == {"peak": None, "offpeak": None} and len(json.dumps(b)) < 1500
