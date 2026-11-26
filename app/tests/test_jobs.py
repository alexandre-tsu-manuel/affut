"""Jobs of the household's changes (appart/jobs.py, docs/ARCHITECTURE.md §6.3): planning, deduplication, order,
stuck jobs, and the stale value served until the recomputation. Synthetic data, no network."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from appart import household as household_mod
from appart import jobs, readlayer
from appart.features.compute import compute_for
from appart.store import upsert_listing

from conftest import record

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web"))
from dash import adapter  # noqa: E402

NOW = "2026-11-12T00:00:00Z"
WORK = {"id": "d_aaaaaaaa", "label": "Bureau", "lat": 48.90, "lon": 2.25, "mode": "drive", "role": "score",
        "transit_stops": [], "position": 0, "geo_rev": 1, "archived_at": None}


def kinds(plan):
    return [k for k, _ in plan["jobs"]]


def test_plan_follows_the_invalidation_table():
    moved = {**WORK, "lat": 48.95}
    p = jobs.plan_destination_change(WORK, moved)
    assert p["geo_rev"] == 2 and kinds(p) == ["dest-features"]
    assert jobs.plan_destination_change(WORK, {**WORK, "label": "Atelier", "role": "info"}) == {"geo_rev": 1, "jobs": []}
    t = {**WORK, "mode": "transit", "transit_stops": ["S1"]}
    p = jobs.plan_destination_change(WORK, t, anchor_id="d_aaaaaaaa")
    assert p["geo_rev"] == 2 and kinds(p) == ["transit-profile", "dest-features", "scope-build"]
    assert jobs.plan_destination_change(t, {**t, "transit_stops": '["S1"]'})["jobs"] == []   # same stops, stored as JSON
    new = jobs.plan_destination_change(None, WORK, anchor_id="d_aaaaaaaa")
    assert new["geo_rev"] == 1 and kinds(new) == ["dest-features", "scope-build"]
    gone = jobs.plan_destination_change(WORK, {**WORK, "archived_at": NOW})
    assert gone["geo_rev"] == 1 and gone["jobs"] == [("dest-features", {"destination_id": "d_aaaaaaaa"})]
    assert jobs.plan_new_timetable([WORK, t, {**t, "id": "d_x", "archived_at": NOW}]) == [
        ("transit-profile", {"destination_id": "d_aaaaaaaa"}), ("dest-features", {"destination_id": "d_aaaaaaaa"})]


def test_one_pending_job_per_key(tmp_path):
    c = jobs.connect(tmp_path / "dashboard.db")
    first = jobs.enqueue(c, "dest-features", {"destination_id": "d_a"}, "p1")
    assert first and jobs.enqueue(c, "dest-features", {"destination_id": "d_a"}, "p2") is None
    assert jobs.enqueue(c, "dest-features", {"destination_id": "d_b"}, "p1")
    assert c.execute("SELECT COUNT(*) FROM jobs WHERE state='pending'").fetchone()[0] == 2
    res = jobs.run(None, conn=c, handler=lambda cfg, kind, payload: "ok")
    assert res == {"done": 2, "failed": 0, "reset": 0}
    assert jobs.enqueue(c, "dest-features", {"destination_id": "d_a"}, "p1")          # done: a new request is taken


def test_profile_first_failure_recorded_and_stuck_job_reset(tmp_path):
    c = jobs.connect(tmp_path / "dashboard.db")
    jobs.enqueue(c, "dest-features", {"destination_id": "d_t"})
    jobs.enqueue(c, "transit-profile", {"destination_id": "d_t"})
    jobs.enqueue(c, "scope-build", {})
    seen = []

    def handler(cfg, kind, payload):
        seen.append(kind)
        if kind == "scope-build":
            raise RuntimeError("no isochrone")
        return "ok"
    res = jobs.run(None, conn=c, handler=handler)
    assert seen == ["transit-profile", "dest-features", "scope-build"] and res["failed"] == 1
    assert c.execute("SELECT error FROM jobs WHERE kind='scope-build'").fetchone()[0] == "RuntimeError: no isochrone"
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    c.execute("INSERT INTO jobs(kind, payload, dedup_key, state, requested_by, requested_at, started_at) "
              "VALUES ('dest-features', '{\"destination_id\": \"d_s\"}', 'dest-features:d_s', 'running', 'p1', ?, ?)", (old, old))
    c.commit()
    assert jobs.reset_stuck(c) == 1
    assert c.execute("SELECT state FROM jobs WHERE dedup_key='dest-features:d_s'").fetchone()[0] == "pending"
    assert jobs.run(None, conn=c, once=True, kinds=("transit-profile",), handler=handler)["done"] == 0   # other kinds wait


def test_stale_value_is_served_then_the_new_one(conn, cfg, tmp_path):
    cfg.household = household_mod.Household(household_mod.default_settings(), [dict(WORK)], source="db")
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    a = upsert_listing(conn, run_id, NOW, "bienici", "a", record())[0]
    compute_for(conn, cfg, [a])

    def served():
        l = readlayer.get_listing(a, cfg.db_path)
        dests = cfg.household.destinations
        return adapter.adapt(l, {"dests": dests, "drive": dests[0], "transit": None, "hub": None})["dest"]["d_aaaaaaaa"]
    before = served()
    # the household moves its destination (the Réglages page): geo_rev + 1 and one job
    moved = {**WORK, "lat": 48.80, "lon": 2.10}
    plan = jobs.plan_destination_change(WORK, moved)
    cfg.household.destinations[0] = {**moved, "geo_rev": plan["geo_rev"]}
    c = jobs.connect(tmp_path / "dashboard.db")
    jobs.enqueue_all(c, plan["jobs"], "p1")
    stale = served()
    assert stale["stale"] is True and stale["mid"] == before["mid"]                    # the former value, flagged
    assert jobs.run(cfg, conn=c) == {"done": 1, "failed": 0, "reset": 0}
    fresh = served()
    assert "stale" not in fresh and fresh["mid"] != before["mid"]
    row = conn.execute("SELECT geo_rev, data FROM features_dest WHERE listing_id=?", (a,)).fetchone()
    assert row["geo_rev"] == 2 and json.loads(row["data"])["minutes"] == fresh["mid"]


def test_dashboard_path_of_a_former_configuration(cfg, tmp_path):
    assert jobs.dash_path(cfg) == tmp_path / "dashboard.db"


def test_run_starts_with_the_sync_of_the_criterion_folders(cfg, tmp_path, monkeypatch):
    """jobs.run reads criteria_dir first (critlocal.sync, no module imported): a new active folder gets its
    criteria-eval job in the same run; a refused criteria_dir is a warning, the other jobs still run."""
    from appart import critlocal
    from test_critlocal import setup_dirs, write

    def no_import(*a, **k):
        raise AssertionError("sync imported a module")
    monkeypatch.setattr(critlocal, "load_module", no_import)
    write(setup_dirs(cfg, tmp_path))
    c = jobs.connect(jobs.dash_path(cfg))
    seen = []
    res = jobs.run(cfg, conn=c, handler=lambda cfg, kind, payload: seen.append((kind, payload)) or "ok")
    assert res["synced"]["new"] == ["x_piece_bureau"] and res["done"] == 1
    assert seen and seen[0][0] == "criteria-eval"
    assert jobs.run(cfg, conn=c, handler=lambda *a: "ok") == {"done": 0, "failed": 0, "reset": 0}
    cfg.raw["paths"]["var_dir"] = str(tmp_path)                    # criteria_dir now under var_dir: refused
    jobs.enqueue(c, "dest-features", {"destination_id": "d_a"}, "p1")
    assert jobs.run(cfg, conn=c, handler=lambda *a: "ok")["done"] == 1
