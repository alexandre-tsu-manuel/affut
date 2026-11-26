"""One scoring formula per profile (api/formula): storage, the one-time copy of the former shared formula, independence
of the two profiles, and an additive schema that the older code keeps working with. Temp databases only."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

from dash import userdb  # noqa: E402
from dash.app import create_app  # noqa: E402

SHARED = {"version": 4, "weights": {"drive": 13, "cost": 19, "parking": 9}, "cuts": {"office": {"on": True}}, "likes": {"cellar": 2}, "drive": {"curve": [[8, 1], [45, 0]]}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(create_app())


def test_no_shared_formula_no_copy_defaults_for_both(client):
    f = client.get("/api/formula").json()["formulas"]
    assert set(f) == {"p1", "p2"}
    assert f["p1"] == f["p2"] == {"settings": None, "base": None, "state": "settled", "updated_at": None}
    assert client.get("/api/formula?profile=p2").json() == {"profile": "p2", **f["p2"]}
    assert client.get("/api/formula?profile=p3").status_code == 422


def test_first_read_copies_the_shared_formula_to_each_profile_once(client, env):
    assert client.put("/api/settings", json={"settings": SHARED}).status_code == 200
    f = client.get("/api/formula").json()["formulas"]
    for p in ("p1", "p2"):                       # nothing jumps: each starts from the same formula, kept as `base` for the undo
        assert f[p]["settings"] == SHARED and f[p]["base"] == SHARED and f[p]["state"] == "copy" and f[p]["updated_at"]
    # the shared formula is left as it was, and changing it later (a page of the older version) no longer reaches the copies
    later = {**SHARED, "weights": {**SHARED["weights"], "cost": 60}}
    client.put("/api/settings", json={"settings": later})
    again = TestClient(create_app()).get("/api/formula").json()["formulas"]
    assert again["p1"]["settings"] == SHARED and again["p2"]["base"] == SHARED and again == f
    assert client.get("/api/settings").json()["settings"] == later


def test_each_profile_formula_is_stored_alone_and_persists(client, env):
    client.put("/api/settings", json={"settings": SHARED})
    before = client.get("/api/formula").json()["formulas"]
    mine = {**SHARED, "weights": {"drive": 40, "cost": 5, "parking": 1}, "cuts": {"office": {"on": False}, "parking": {"on": True}}, "likes": {"cellar": -5}}
    r = client.put("/api/formula?profile=p2", json={"settings": mine, "state": "recomputed", "expect": "copy"}).json()
    assert r["applied"] is True and r["profile"] == "p2" and r["settings"] == mine and r["state"] == "recomputed" and r["base"] == SHARED
    after = TestClient(create_app()).get("/api/formula").json()["formulas"]               # a new app instance: any device finds it
    assert after["p2"]["settings"] == mine and after["p2"]["state"] == "recomputed" and after["p2"]["base"] == SHARED
    assert after["p1"] == before["p1"]                                                   # the other profile: not one byte moved
    assert client.get("/api/settings").json()["settings"] == SHARED                      # nor the former shared formula
    # the one-time step done by two pages at once: the second one is told, and gets the stored formula back
    late = client.put("/api/formula?profile=p2", json={"settings": SHARED, "state": "settled", "expect": "copy"}).json()
    assert late["applied"] is False and late["settings"] == mine and late["state"] == "recomputed"
    # closing the notice keeps the formula; the undo puts the copy of the shared formula back; `base` stays for good
    assert client.put("/api/formula?profile=p2", json={"settings": mine, "state": "settled"}).json()["state"] == "settled"
    undone = client.put("/api/formula?profile=p2", json={"settings": SHARED, "state": "settled"}).json()
    assert undone["settings"] == SHARED and undone["base"] == SHARED
    # an ordinary save keeps the state; saving a formula still in state "copy" makes it the profile's own ("settled")
    assert client.put("/api/formula?profile=p2", json={"settings": mine}).json()["state"] == "settled"
    assert client.put("/api/formula?profile=p1", json={"settings": mine}).json()["state"] == "settled"
    assert client.get("/api/formula?profile=p1").json()["base"] == SHARED


def test_formula_of_a_profile_without_shared_formula(client):
    s = {"weights": {"drive": 33}}
    r = client.put("/api/formula?profile=p1", json={"settings": s}).json()
    assert r["applied"] is True and r["state"] == "settled" and r["base"] is None
    f = client.get("/api/formula").json()["formulas"]
    assert f["p1"]["settings"] == s and f["p2"]["settings"] is None
    assert client.get("/api/settings").json() == {"settings": None, "updated_at": None}
    # with `expect` and no stored formula the state is "settled": a one-time step for a copy does nothing
    assert client.put("/api/formula?profile=p2", json={"settings": s, "state": "recomputed", "expect": "copy"}).json()["applied"] is False
    assert client.get("/api/formula?profile=p2").json()["settings"] is None


def test_formula_validation(client):
    ok = {"weights": {"drive": 1}}
    assert client.put("/api/formula?profile=p9", json={"settings": ok}).status_code == 422
    assert client.put("/api/formula", json={"settings": ok}).status_code == 200                      # no profile: the member of the session
    assert client.put("/api/formula?profile=p1", json={"settings": "x"}).status_code == 422
    assert client.put("/api/formula?profile=p1", json={"settings": {"cuts": {}}}).status_code == 422
    assert client.put("/api/formula?profile=p1", json={"settings": ok, "state": "mixed"}).status_code == 422
    assert client.put("/api/formula?profile=p1", json={"settings": ok, "expect": "nope"}).status_code == 422
    assert client.get("/api/formula").json()["formulas"]["p1"]["settings"] == ok


def test_migration_is_additive_on_a_database_of_the_older_version(env):
    """A dashboard.db created by the older code (no `formulas` table), with data: opening it adds the table and nothing
    else changes; the older code's reads and writes (settings 'scoring', answers) keep working beside the new ones."""
    path = env / "dashboard.db"
    old_ddl = userdb.DDL.split("CREATE TABLE IF NOT EXISTS formulas")[0]
    conn = sqlite3.connect(path); conn.executescript(old_ddl)
    conn.execute("INSERT INTO settings(key, value, updated_at) VALUES ('scoring', ?, '2026-11-13T12:47:32Z')", (json.dumps(SHARED),))
    conn.execute("INSERT INTO profiles(id, name, updated_at) VALUES ('p1', 'Alice', 'x'), ('p2', 'Bruno', 'x')")
    conn.execute("INSERT INTO meta(key, value) VALUES ('profiles_v1', 'x')")
    conn.execute("INSERT INTO answers(profile, question, value, at) VALUES ('p1', 'iv_c_drive', '500', 'x'), ('p2', 'mw_parking', '1', 'x')")
    conn.execute("INSERT INTO favourites(profile, source, source_id, at) VALUES ('p1', 'inli', 'i1', 'x')")
    conn.commit()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    dump = {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in tables}
    conn.close()
    assert "formulas" not in tables
    client = TestClient(create_app())
    f = client.get("/api/formula").json()["formulas"]
    assert f["p1"]["settings"] == SHARED and f["p2"]["settings"] == SHARED and f["p1"]["state"] == "copy"
    conn = sqlite3.connect(path)
    now = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    accounts = {"members", "identities", "invitations", "sessions", "api_tokens", "household_settings", "destinations", "jobs",
                "custom_criteria", "local_criteria", "assistant_messages", "assistant_workers"}
    assert now - tables == {"formulas", "contact_ratings", "status_history"} | accounts                       # tables added, none changed or dropped
    # every existing row as it was (the status history only adds its one-time marker to meta, and its counter)
    after = {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in tables}
    after["meta"] = [r for r in after["meta"] if r[0] not in ("status_history_v1", "backup_v1", "members_v1", "household_v1", "capture_members_v1")]
    after["sqlite_sequence"] = [r for r in after["sqlite_sequence"] if r[0] != "status_history"]
    assert after == dump
    conn.close()
    # the older code path beside the new one: the shared formula, the answers and the favourites still read and write
    assert client.get("/api/settings").json()["settings"] == SHARED
    assert client.get("/api/answers").json()["answers"]["p1"]["iv_c_drive"]["value"] == 500
    assert client.put("/api/answers", json={"profile": "p1", "question": "iv_c_drive", "value": 300}).status_code == 200
    assert client.get("/api/state").json()["states"]["inli:i1"]["favs"] == ["p1"]
    assert userdb.get_settings(path)["settings"] == SHARED and userdb.put_settings(path, SHARED)["settings"] == SHARED


def test_formulas_stay_out_of_the_listings_payload(client, env):
    client.put("/api/settings", json={"settings": SHARED}); client.get("/api/formula")
    body = client.get("/api/listings").json()
    assert "formulas" not in body and "formula" not in body and "settings" not in body
