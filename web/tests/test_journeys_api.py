"""Door-to-door journeys to Châtelet in the dashboard's payloads: `paris.door` (list and detail), `paris.journeys`
(detail only), and the bus lines of the map's "bus près du logement" layer."""
import json
import sqlite3
import sys
from pathlib import Path

from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash import adapter  # noqa: E402
from dash.app import create_app  # noqa: E402


def J(minutes, legs, scored=None, bus=0):
    return {"minutes": minutes, "minutes_average": minutes, "minutes_planned": minutes - 4, "minutes_scored": scored if scored is not None else minutes, "bus_legs": bus, "transfers": 1, "legs": legs,
            "wait_first_min": 6.0, "wait_transfer_min": 2.0, "margin_min": 1.0,
            "summary": "s", "walk_min": 8.0, "wait_min": 4.0, "ride_min": 20.0, "minutes_lo": minutes - 2, "minutes_hi": minutes + 3,
            "penalty_min": (scored or minutes) - minutes, "access_min": 6.0, "access_mode": "walk", "depart": "10:02", "arrive": "10:40"}


WALK = {"kind": "walk", "min": 6.4, "to": "Mairie", "path": "_p~iF~ps|U"}
BUS = {"kind": "ride", "mode": "bus", "line": "bus 272", "short": "272", "route_id": "IDFM:C272", "color": "#82c8e6", "text": "#000000", "from": "Mairie", "to": "Gare",
       "dep": "10:10", "arr": "10:16", "min": 6.0, "stops": 4, "path": "_p~iF~ps|U_ulLnnqC", "headway_peak_min": 10.0, "headway_offpeak_min": 20.0, "last_departure": "21:40", "first_departure": "05:50"}
CHANGE = {"kind": "walk", "min": 2.0, "transfer": True, "to": "Trappes", "path": "_p~iF~ps|U"}
RER = {"kind": "ride", "mode": "rer", "line": "RER A", "short": "A", "route_id": "IDFM:C01742", "color": "#eb2132", "text": "#ffffff", "from": "Trappes - Gare", "to": "Châtelet - Les Halles",
       "dep": "10:22", "arr": "10:40", "min": 18.0, "stops": 5, "path": "_p~iF~ps|U_ulLnnqC"}
M14 = {**RER, "mode": "metro", "line": "Métro 14", "short": "14", "from": "Saint-Lazare"}
DOOR = {
    "version": "v", "target": "Châtelet", "service_date": "20261117", "access_method": "valhalla", "approx": True, "loc_basis": "commune_centroid",
    "walk_only": {"offpeak": J(38.2, [WALK, BUS, CHANGE, RER], scored=41.2, bus=1), "peak": J(36.0, [WALK, BUS, CHANGE, RER], scored=39.0, bus=1)},
    "walk_no_bus": {"offpeak": J(47.0, [{**WALK, "min": 21.0, "to": "Trappes"}, RER, CHANGE, M14]), "peak": None},
    "bike": {"offpeak": J(29.4, [{"kind": "bike", "min": 7.0, "to": "Trappes", "path": "_p~iF~ps|U"}, RER]), "peak": None},
    "headline": {"offpeak": {"mode": "walk_only", "minutes": 38.2, "minutes_scored": 41.2, "bike_minutes": 29.4}, "peak": {"mode": "walk_only", "minutes": 36.0, "minutes_scored": 39.0, "bike_minutes": None}},
    "bus_near": [{"route_id": "IDFM:C272", "line": "272", "color": "#82c8e6", "text": "#000000", "stop": "Mairie", "dist_m": 120, "headway_peak_min": 10.0, "headway_offpeak_min": 20.0,
                  "first_departure": "05:50", "last_departure": "21:40"}],
}


def test_door_summary_is_short_and_keeps_only_what_differs():
    d = adapter._door(DOOR)
    assert d == {"offpeak": {"min": 38, "via": "6 min à pied, bus 272, RER A Trappes - Gare", "plan": 34, "scored": 41, "bus": 1, "bike": 29},
                 "peak": {"min": 36, "plan": 32, "scored": 39, "bus": 1}, "approx": True}              # same text in the peak: not repeated; no bike there
    no_bus = adapter._door({**DOOR, "approx": False, "headline": {"offpeak": {"mode": "walk_no_bus", "minutes": 47.0, "minutes_scored": 47.0, "bike_minutes": 29.4}, "peak": None}})
    assert no_bus == {"offpeak": {"min": 47, "via": "21 min à pied, RER A Trappes - Gare, Métro 14", "plan": 43, "bike": 29}, "peak": None}
    same = {**DOOR, "walk_only": {"offpeak": {**DOOR["walk_only"]["offpeak"], "minutes_planned": 38.2}, "peak": None}, "bike": {"offpeak": None, "peak": None},
            "headline": {"offpeak": DOOR["headline"]["offpeak"], "peak": None}}
    assert set(adapter._door(same)["offpeak"]) == {"min", "via", "scored", "bus"}                  # equal times are not sent twice
    assert adapter._door(None) is None and adapter._door({}) is None
    assert adapter._door({**DOOR, "headline": {"offpeak": None, "peak": None}}) is None


def test_list_carries_the_numbers_and_the_detail_everything(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    fixture.build(tmp_path / "appart.db")
    conn = sqlite3.connect(tmp_path / "appart.db")
    lid, data = conn.execute("SELECT listing_id, data FROM features ORDER BY listing_id LIMIT 1").fetchone()
    conn.execute("UPDATE features SET data=? WHERE listing_id=?", (json.dumps({**json.loads(data), "door_to_door": DOOR}), lid))
    conn.commit()
    src, sid = conn.execute("SELECT source, source_id FROM listings WHERE id=?", (lid,)).fetchone()
    conn.close()
    c = TestClient(create_app())
    key = f"{src}:{sid}"
    listings = c.get("/api/listings").json()["listings"]
    slim = next(l for l in listings if l["key"] == key)
    assert slim["paris"]["door"]["offpeak"] == {"min": 38, "via": "6 min à pied, bus 272, RER A Trappes - Gare", "plan": 34, "scored": 41, "bus": 1, "bike": 29}
    assert "journeys" not in slim["paris"] and "legs" not in json.dumps(slim["paris"])
    # the station option of the main destination is reduced to its minutes once the journey numbers are there
    main = slim["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]
    assert main is None or set(main) == {"min"}
    other = next(l for l in listings if l["key"] != key and l.get("paris"))
    assert "door" not in other["paris"]                                           # nothing computed: the older model, untouched
    assert any("station" in (o or {}) for m in other["paris"]["hubs"]["Châtelet-les-Halles"].values() for o in m.values())
    full = c.get("/api/listing", params={"key": key}).json()
    assert full["paris"]["door"] == slim["paris"]["door"]
    jn = full["paris"]["journeys"]
    assert jn["walk_only"]["offpeak"]["legs"][1]["headway_offpeak_min"] == 20.0 and jn["bus_near"][0]["line"] == "272" and jn["approx"] is True


def test_bus_lines_by_route_id(tmp_path, monkeypatch):
    f = lambda i: {"type": "Feature", "properties": {"id": i, "short": i[-3:], "color": "#112233", "text": "#ffffff"}, "geometry": {"type": "MultiLineString", "coordinates": [[[2.1, 48.9], [2.2, 48.9]]]}}
    (tmp_path / "bus_lines.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [f("IDFM:C272"), f("IDFM:C367"), f("IDFM:C140")]}), encoding="utf-8")
    monkeypatch.setattr(adapter, "DATA_DIR", tmp_path)
    adapter._bus_cache.clear()
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    c = TestClient(create_app())
    r = c.get("/api/bus-lines", params={"ids": "IDFM:C367,IDFM:C272,nope,IDFM:C367"}).json()
    assert r["available"] is True and [x["properties"]["id"] for x in r["geojson"]["features"]] == ["IDFM:C367", "IDFM:C272"]
    assert c.get("/api/bus-lines").json()["geojson"]["features"] == []
    (tmp_path / "bus_lines.geojson").unlink()
    adapter._bus_cache.clear()
    assert c.get("/api/bus-lines", params={"ids": "IDFM:C272"}).json() == {"available": False, "geojson": {"type": "FeatureCollection", "features": []}, "reason": "FileNotFoundError"}


def test_stored_formulas_never_score_the_bike(tmp_path, monkeypatch):
    """Migration run by the server at every read of the formulas: paris.access "walk_bike" becomes "walk", once, and
    nothing else of the formula moves."""
    from dash import userdb
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    c = TestClient(create_app())
    profiles = list(userdb.LEGACY_PROFILES)
    old = {"weights": {"paris": 30, "drive": 10}, "paris": {"access": "walk_bike", "bike_factor": 0.9, "wait": "planned", "full": 22}}
    keep = {"weights": {"paris": 12}, "paris": {"access": "walk", "bike_factor": 0.5}}
    conn = userdb.connect(tmp_path / "dashboard.db")
    with conn:
        conn.execute("INSERT OR REPLACE INTO formulas(profile, settings, base, state, updated_at) VALUES (?,?,?,'settled','2026-11-01T00:00:00Z')", (profiles[0], json.dumps(old), json.dumps(old)))
        conn.execute("INSERT OR REPLACE INTO formulas(profile, settings, base, state, updated_at) VALUES (?,?,NULL,'settled','2026-11-02T00:00:00Z')", (profiles[1], json.dumps(keep)))
    conn.close()
    got = c.get("/api/formula").json()["formulas"]
    a, b = got[profiles[0]], got[profiles[1]]
    assert a["settings"] == {**old, "paris": {**old["paris"], "access": "walk"}} and a["base"]["paris"]["access"] == "walk"
    assert a["updated_at"] == "2026-11-01T00:00:00Z" and a["state"] == "settled" and b["settings"] == keep and b["updated_at"] == "2026-11-02T00:00:00Z"
    raw = sqlite3.connect(tmp_path / "dashboard.db").execute("SELECT count(*) FROM formulas WHERE settings LIKE '%walk_bike%' OR base LIKE '%walk_bike%'").fetchone()[0]
    assert raw == 0                                                               # written in the table, not only in the answer
    conn = userdb.connect(tmp_path / "dashboard.db")
    assert userdb._formulas_walk_only(conn) == 0                                  # idempotent: nothing left to do
    conn.close()
    assert c.get("/api/formula", params={"profile": profiles[0]}).json()["settings"]["paris"] == {"access": "walk", "bike_factor": 0.9, "wait": "planned", "full": 22}
