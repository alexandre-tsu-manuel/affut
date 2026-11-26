"""The demo data (scripts/make_demo_data.py): door-to-door journeys and map lines of the FICTIONAL network.

The generator runs twice in a subprocess (same seed, two output directories): the database holds per-destination
features for the two demo destinations, the transit one with journeys in the shape web/dash/adapter.py reads, the
map files are in the shape of data/build/, and both runs give the same content.
"""
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "make_demo_data.py"
HEX = re.compile(r"^#[0-9a-f]{6}$")
SEED, LISTINGS = 11, 70


def _run(out: Path) -> float:
    t0 = time.time()
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(out), "--listings", str(LISTINGS), "--seed", str(SEED)],
                   check=True, cwd=REPO / "app", capture_output=True, timeout=300)
    return time.time() - t0


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    a, b = tmp_path_factory.mktemp("demo-a"), tmp_path_factory.mktemp("demo-b")
    return {"a": a, "b": b, "seconds": _run(a), "seconds_b": _run(b)}


def _rows(db: Path, sql: str) -> list:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def _paris(out: Path) -> list[dict]:
    return [json.loads(d) for (d,) in _rows(out / "var" / "appart.db",
                                            "SELECT data FROM features_dest WHERE destination_id='paris' ORDER BY listing_id")]


def test_generation_is_quick(runs):
    # interpreter start and the whole pipeline (collect, GTFS, timetable, two scans, journeys) included
    assert runs["seconds"] < 30 and runs["seconds_b"] < 30, (runs["seconds"], runs["seconds_b"])


def test_both_destinations_for_every_listing(runs):
    db = runs["a"] / "var" / "appart.db"
    n = _rows(db, "SELECT COUNT(*) FROM features")[0][0]
    per = dict(_rows(db, "SELECT destination_id || '/' || mode, COUNT(*) FROM features_dest GROUP BY 1"))
    assert n > 20 and per == {"drive/drive": n, "paris/transit": n}
    drive = [json.loads(d) for (d,) in _rows(db, "SELECT data FROM features_dest WHERE destination_id='drive'")]
    assert all(isinstance(d["minutes"], (int, float)) and d["minutes"] > 0 for d in drive)
    assert _rows(db, "SELECT COUNT(*) FROM journey_cache2 WHERE destination_id='paris'")[0][0] >= 0.9 * n
    seed = (runs["a"] / "household.toml").read_text(encoding="utf-8")
    assert 'id = "drive"' in seed and 'id = "paris"' in seed and 'mode = "transit"' in seed


def test_journeys_have_the_shape_the_adapter_reads(runs):
    rows = _paris(runs["a"])
    shown = [d[d["headline"]["offpeak"]["mode"]]["offpeak"] for d in rows if d["headline"]["offpeak"]]
    assert len(shown) >= 0.9 * len(rows)
    assert {"version", "service_date", "access_method", "walk_only", "walk_no_bus", "bike", "headline", "bus_near"} <= set(rows[0])
    assert all(d["version"].startswith("20261117/") for d in rows)
    with_bus = 0
    for j in shown:
        legs = j["legs"]
        assert legs[0]["kind"] == "walk" and isinstance(legs[0]["to"], str) and legs[0]["min"] >= 0
        assert legs[-1]["kind"] == "walk" and legs[-1]["to"] is None and legs[-1]["to_dest"] is True
        rides = [l for l in legs if l["kind"] == "ride"]
        assert rides and all(r["mode"] in ("train", "metro", "tram", "bus") and HEX.match(r["color"]) and r["path"]
                             and r["from"] and r["to"] and r["min"] > 0 and r["dep"] and r["arr"] for r in rides)
        assert any(r["mode"] != "bus" for r in rides)                     # a rail line on every journey
        assert 10 <= j["minutes"] <= 150
        assert abs(j["minutes_average"] - (j["walk_min"] + j["wait_min"] + j["ride_min"])) <= 0.5
        with_bus += j["bus_legs"] > 0
    assert with_bus >= 3, "some journeys take a bus to the station"
    assert any(d["bus_near"] for d in rows)


def test_adapter_reads_the_demo_rows(runs, monkeypatch):
    sys.path.insert(0, str(REPO / "web"))
    from appart import readlayer
    from dash import adapter
    dests = [{"id": "drive", "label": "Travail", "mode": "drive", "role": "score", "geo_rev": 1},
             {"id": "paris", "label": "Châtelet", "mode": "transit", "role": "score", "geo_rev": 1}]
    ctx = {"dests": dests, "drive": dests[0], "transit": dests[1], "hub": None}
    out = [adapter.adapt(l, ctx) for l in readlayer.load_listings(runs["a"] / "var" / "appart.db")]
    doors = [l["dest"]["paris"] for l in out if l["dest"].get("paris") and l["dest"]["paris"]["door"]]
    assert out and len(doors) >= 0.9 * len(out)
    p = doors[0]["door"]["offpeak"]
    assert isinstance(p["min"], int) and re.match(r"^\d+ min à pied, ", p["via"])
    assert all(isinstance(l["dest"]["drive"]["mid"], (int, float)) for l in out)
    j = next(l["paris"]["journeys"] for l in out if (l.get("paris") or {}).get("journeys"))
    legs = j[j["headline"]["offpeak"]["mode"]]["offpeak"]["legs"]
    assert legs[-1]["to"] == "Châtelet" and "to_dest" not in legs[-1]          # the §6.3 alias names the destination


def test_map_lines(runs):
    data = runs["a"] / "data"
    lines = json.loads((data / "lines.geojson").read_text(encoding="utf-8"))
    props = [f["properties"] for f in lines["features"]]
    assert {p["mode"] for p in props} == {"rer", "transilien", "train", "tram", "metro"}
    assert all(p["id"] and p["name"] and HEX.match(p["color"]) and HEX.match(p["text"]) and isinstance(p["slot"], int)
               for p in props)
    assert all(f["geometry"]["type"] == "MultiLineString" and all(len(part) >= 2 for part in f["geometry"]["coordinates"])
               for f in lines["features"])
    bus = json.loads((data / "bus_lines.geojson").read_text(encoding="utf-8"))
    bus_ids = {f["properties"]["id"] for f in bus["features"]}
    assert len(bus_ids) >= 5 and all(HEX.match(f["properties"]["color"]) for f in bus["features"])
    # every line of a journey is drawn on the map: rail lines by name (raillines.lineIds), buses by route id
    names = {p["name"] for p in props}
    for d in _paris(runs["a"]):
        for mode in ("walk_only", "walk_no_bus", "bike"):
            for j in (d.get(mode) or {}).values():
                for leg in (j or {}).get("legs", []):
                    if leg["kind"] == "ride":
                        assert (leg["route_id"] in bus_ids) if leg["mode"] == "bus" else (leg["line"] in names), leg["line"]
        assert all(b["route_id"] in bus_ids for b in d["bus_near"])
    # the station labels of stations.json are those of the map
    stations = json.loads((data / "stations.json").read_text(encoding="utf-8"))["stations"]
    assert names - {"Train V"} <= {l["line"] for s in stations for l in s["lines"]}


def _digest(out: Path) -> str:
    db = out / "var" / "appart.db"
    h = hashlib.sha256()
    for sql in ("SELECT source, source_id, status, rent_cc, surface, lat, lon, first_seen_at FROM listings ORDER BY source, source_id",
                "SELECT listing_id, destination_id, geo_rev, mode, data FROM features_dest ORDER BY listing_id, destination_id",
                "SELECT destination_id, loc_key, version, computed_at, data FROM journey_cache2 ORDER BY destination_id, loc_key"):
        h.update(json.dumps(_rows(db, sql)).encode())
    for name in ("lines.geojson", "bus_lines.geojson", "gtfs/stop_times.txt", "gtfs/stops.txt", "gtfs/routes.txt"):
        h.update((out / "data" / name).read_bytes())
    return h.hexdigest()


def test_same_seed_same_content(runs):
    assert _digest(runs["a"]) == _digest(runs["b"])
