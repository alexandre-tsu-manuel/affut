"""Destinations of the household (docs/ARCHITECTURE.md §6.2, §6.3, §6.5): one row of features_dest per listing and
destination, the former keys of features.data kept for the primary ones, the read fallback of a database without
features_dest, and the shape the dashboard adapter builds from them. Synthetic data only, no network."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from appart import household as household_mod
from appart import readlayer
from appart.db import clean_journey, connect, dest_from_door
from appart.features import compute
from appart.features.compute import compute_dest, compute_for
from appart.store import upsert_listing

from conftest import record

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web"))
from dash import adapter  # noqa: E402

NOW = "2026-11-12T00:00:00Z"
LABEL = "Gare Centrale"


def dest(i, mode, lat, lon, **kw):
    return {"id": i, "label": f"Lieu {i[-1]}", "lat": lat, "lon": lon, "address": None, "mode": mode, "members": [],
            "max_minutes": None, "role": "score", "transit_stops": kw.pop("transit_stops", []), "position": 0,
            "geo_rev": 1, "archived_at": None, **kw}


DESTS = [dest("d_aaaaaaaa", "drive", 48.90, 2.25), dest("d_bbbbbbbb", "drive", 48.80, 2.10),
         dest("d_cccccccc", "transit", 48.86, 2.35, transit_stops=["P_C"])]


def walk(to):
    return {"kind": "walk", "min": 3.0, "transfer": True, "to": to, "path": ""}


def door(label=LABEL):
    """A computed door_to_door as features/journeys.py writes it (with the former label when `label` is set)."""
    j = {"minutes": 41.0, "minutes_average": 41.0, "minutes_planned": 39.0, "bus_legs": 0, "transfers": 0,
         "summary": "6 min à pied, A Gare Ouest" + (f" → {label}" if label else ""),
         "legs": [{"kind": "walk", "min": 6.0, "to": "Gare Ouest", "path": ""},
                  {"kind": "ride", "mode": "rer", "line": "RER A", "from": "Gare Ouest", "to": "Gare Est", "min": 30.0},
                  walk(label) if label else {**walk(None), "to_dest": True}]}
    out = {"version": "v", "service_date": "20261117", "access_method": "estimate", "approx": False, "loc_basis": "exact",
           "headline": {"offpeak": {"mode": "walk_only", "minutes": 41.0}, "peak": {"mode": "walk_only", "minutes": 41.0}},
           "walk_only": {"offpeak": j, "peak": j}, "walk_no_bus": {"offpeak": None, "peak": None}, "bike": {}}
    if label:
        out["target"] = label
    return out


@pytest.fixture
def home(cfg, monkeypatch):
    """cfg with a household of two drive destinations and one transit destination (journeys stubbed)."""
    cfg.household = household_mod.Household(household_mod.default_settings(), [dict(d) for d in DESTS], source="db")
    monkeypatch.setattr(compute, "door_to_door", lambda conn, cfg, locs, **kw: [door() for _ in locs])
    return cfg


def add(conn, sid="a", **kw):
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    return upsert_listing(conn, run_id, NOW, "bienici", sid, record(**kw))[0]


def test_two_drive_and_one_transit_destination_give_three_rows(conn, home):
    a = add(conn)
    assert compute_for(conn, home, [a]) == 1
    rows = {r["destination_id"]: r for r in conn.execute("SELECT * FROM features_dest WHERE listing_id=?", (a,))}
    assert set(rows) == {"d_aaaaaaaa", "d_bbbbbbbb", "d_cccccccc"}
    near, far = (json.loads(rows[i]["data"]) for i in ("d_aaaaaaaa", "d_bbbbbbbb"))
    assert near["minutes"] != far["minutes"] and {"minutes", "minutes_min", "minutes_max", "method", "distance_km"} <= set(near)
    transit = json.loads(rows["d_cccccccc"]["data"])
    assert rows["d_cccccccc"]["mode"] == "transit" and "target" not in transit
    assert LABEL not in json.dumps(transit)                         # the label is never written in computed data
    assert transit["walk_only"]["peak"]["legs"][-1] == {**walk(None), "to_dest": True}
    # the former keys of features.data follow the primary destination of each mode
    f = json.loads(conn.execute("SELECT data FROM features WHERE listing_id=?", (a,)).fetchone()[0])
    assert f["workplace"]["drive_min"] == near["minutes"] and f["door_to_door"]["headline"] == transit["headline"]


def test_a_job_recomputes_one_destination_and_purges_an_archived_one(conn, home):
    a = add(conn)
    compute_for(conn, home, [a])
    home.household.destinations[1].update(lat=48.95, lon=2.30, geo_rev=2)
    assert compute_dest(conn, home, "d_bbbbbbbb") == 1
    row = conn.execute("SELECT geo_rev FROM features_dest WHERE destination_id='d_bbbbbbbb'").fetchone()
    assert row["geo_rev"] == 2
    home.household.destinations.pop(1)                               # archived: no longer in the household
    assert compute_dest(conn, home, "d_bbbbbbbb") == 0
    assert not conn.execute("SELECT 1 FROM features_dest WHERE destination_id='d_bbbbbbbb'").fetchone()


def test_a_database_without_features_dest_reads_through_the_former_keys(tmp_path):
    path = tmp_path / "old.db"
    c = connect(path)
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    a = upsert_listing(c, run_id, NOW, "bienici", "a", record())[0]
    wp = {"drive_min": 22.5, "drive_min_min": 20.0, "drive_min_max": 25.0, "drive_method": "estimate", "distance_km": 9.0}
    c.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, ?, 1, ?)",
              (a, NOW, json.dumps({"workplace": wp, "door_to_door": door()})))
    c.execute("DROP TABLE features_dest")                            # a database of the former version
    c.commit()
    c.close()
    l = readlayer.get_listing(a, path)
    assert l["dest"]["drive"] == {"mode": "drive", "geo_rev": 1, "data": {
        "minutes": 22.5, "minutes_min": 20.0, "minutes_max": 25.0, "method": "estimate", "free_flow_min": None,
        "road_km": None, "back_minutes": None, "snap_m": None, "distance_km": 9.0, "distance_km_min": None,
        "distance_km_max": None}}
    assert l["dest"]["paris"]["mode"] == "transit" and "target" not in l["dest"]["paris"]["data"]
    assert [x["dest"]["drive"]["data"]["minutes"] for x in readlayer.load_listings(path)] == [22.5]
    # the read layer's slim export keeps the numbers only, the former `target` out
    s = readlayer.slim(l)
    assert "target" not in s["features"]["door_to_door"] and set(s["dest"]) == {"drive", "paris"}


def test_a_former_summary_and_last_walk_are_cleaned():
    old = door()["walk_only"]["peak"]
    j = clean_journey(old, LABEL)
    assert j["summary"] == "6 min à pied, A Gare Ouest" and j["legs"][-1] == {**walk(None), "to_dest": True}
    assert j["legs"][:2] == old["legs"][:2] and clean_journey(j, LABEL) == j          # a second pass changes nothing
    assert dest_from_door(door()) == door(label=None)


def ctx(dests):
    return {"dests": dests, "drive": adapter._primary(dests, "drive"), "transit": adapter._primary(dests, "transit"),
            "hub": None}


def test_adapter_dest_stale_and_aliases(conn, home, cfg):
    a = add(conn)
    compute_for(conn, home, [a])
    l = readlayer.get_listing(a, cfg.db_path)
    dests = [dict(d) for d in DESTS] + [dest("d_dddddddd", "bike", 48.9, 2.2)]          # never computed
    d = adapter.adapt(l, ctx(dests))
    near = d["dest"]["d_aaaaaaaa"]
    assert near["mode"] == "drive" and near["estimate"] is True and "stale" not in near
    assert d["dest"]["d_dddddddd"] is None
    assert (d["drive"]["mid"], d["drive"]["lo"], d["drive"]["hi"]) == (near["mid"], near["lo"], near["hi"])
    t = d["dest"]["d_cccccccc"]
    assert t["door"]["offpeak"]["min"] == 41 and d["paris"]["door"] == t["door"]
    # alias l.paris.journeys: the former shape (label in the last walk and the summary) for the page in place
    leg = d["paris"]["journeys"]["walk_only"]["peak"]["legs"][-1]
    assert leg["to"] == "Lieu c" and d["paris"]["journeys"]["walk_only"]["peak"]["summary"].endswith(" → Lieu c")
    assert t["journeys"]["walk_only"]["peak"]["legs"][-1]["to"] is None               # the destination's own data is untouched
    # a destination moved since the row was computed: served, flagged stale, alias too
    dests[0] = {**dests[0], "geo_rev": 2}
    d = adapter.adapt(l, ctx(dests))
    assert d["dest"]["d_aaaaaaaa"]["stale"] is True and d["drive"]["stale"] is True
    # the list: no full journeys, no method
    s = adapter.slim_dest(d["dest"])
    assert "journeys" not in s["d_cccccccc"] and "method" not in s["d_aaaaaaaa"] and s["d_dddddddd"] is None


def test_adapter_former_installation_keeps_drive_and_paris(tmp_path):
    l = {"features": {"workplace": {"drive_min": 30.0, "drive_method": "estimate"}, "door_to_door": door()}}
    legacy = [{"id": "drive", "mode": "drive", "geo_rev": 1}, {"id": "paris", "mode": "transit", "geo_rev": 1, "label": LABEL}]
    rows = adapter._dest_rows(l, l["features"])
    c = ctx(legacy)
    out = {x["id"]: adapter._dest_value(x, rows.get(x["id"]), l["features"]) for x in legacy}
    assert out["drive"]["mid"] == 30.0 and out["paris"]["door"]["peak"]["min"] == 41
    j = adapter._labelled(out["paris"]["journeys"], c["transit"]["label"])
    assert j["walk_only"]["peak"] == door()["walk_only"]["peak"]                       # exactly the former journeys


def test_bike_destination_has_no_rush_hour_fields(conn, cfg, monkeypatch):
    cfg.household = household_mod.Household(household_mod.default_settings(), [dest("d_eeeeeeee", "bike", 48.90, 2.25)],
                                             source="db")
    a = add(conn)
    compute_for(conn, cfg, [a])
    data = json.loads(conn.execute("SELECT data FROM features_dest WHERE listing_id=?", (a,)).fetchone()[0])
    assert data["minutes"] > 0 and data["free_flow_min"] is None and data["back_minutes"] is None


def test_features_dest_table_is_readable_raw(conn, home):
    """The DDL of §2.3: primary key (listing, destination), one row replaced, not duplicated."""
    a = add(conn)
    compute_for(conn, home, [a])
    compute_for(conn, home, [a])
    assert conn.execute("SELECT COUNT(*) FROM features_dest").fetchone()[0] == 3
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO features_dest(listing_id, destination_id, geo_rev, mode, computed_at, data) "
                     "VALUES (?, 'd_aaaaaaaa', 1, 'drive', ?, '{}')", (a, NOW))
