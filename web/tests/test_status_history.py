"""Status history: who put a flat in each status, and when (api/status-history, PUT api/state, dash/userdb.py)."""
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash import userdb  # noqa: E402
from dash.app import create_app  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(create_app())


def put(client, sid, status, profile=None, source="bienici", **more):
    return client.put("/api/state", json={"source": source, "source_id": sid, "status": status, **({"profile": profile} if profile else {}), **more})


def hist(client):
    return client.get("/api/status-history").json()["history"]


def test_empty_at_first(client):
    assert client.get("/api/status-history").json() == {"history": {}}


def test_each_change_is_recorded_with_its_profile_and_time(client):
    r = put(client, "b1", "a_contacter", "p1").json()
    assert r["status"] == "a_contacter" and r["profile"] == "p1"
    put(client, "b1", "contacte", "p2")
    h = hist(client)["bienici:b1"]
    assert [(e["status"], e["profile"]) for e in h] == [("a_contacter", "p1"), ("contacte", "p2")]
    assert h[0]["at"] == r["updated_at"] and all(e["at"].endswith("Z") for e in h)
    # the shared status itself is unchanged in shape
    assert client.get("/api/state").json()["states"]["bienici:b1"]["status"] == "contacte"


def test_same_status_again_adds_nothing_and_unknown_profile_is_kept_as_unknown(client):
    put(client, "b1", "a_contacter")                      # an old page: no profile sent (the member of the session)
    put(client, "b1", "a_contacter", "p2")                # same status: no new row
    assert put(client, "b1", "visite", "p9").status_code == 422      # not a member: refused (the author comes from the session)
    h = hist(client)["bienici:b1"]
    assert [(e["status"], e["profile"]) for e in h] == [("a_contacter", "p1")]


def test_publications_of_one_flat_are_recorded_each_so_duplicates_merge(client):
    for sid, src in (("b1", "bienici"), ("i1", "inli")):
        put(client, sid, "a_contacter", "p1", source=src)
    h = hist(client)
    assert set(h) == {"bienici:b1", "inli:i1"}
    assert h["bienici:b1"][0]["profile"] == h["inli:i1"][0]["profile"] == "p1"


def test_undo_drops_the_change_and_keeps_the_former_streak(client):
    put(client, "b1", "a_contacter", "p1")
    first = hist(client)["bienici:b1"][0]
    put(client, "b1", "ecarte", "p2")
    put(client, "b1", "a_contacter", "p2", undo=True)
    assert hist(client)["bienici:b1"] == [first]
    # undo back to "nouveau" (the flat had no status): no history left
    put(client, "b2", "ecarte", "p2"); put(client, "b2", "nouveau", "p2", undo=True)
    assert "bienici:b2" not in hist(client)
    # an "undo" that does not match the last change is an ordinary change
    put(client, "b3", "contacte", "p1"); put(client, "b3", "visite", "p1", undo=True)
    assert [e["status"] for e in hist(client)["bienici:b3"]] == ["contacte", "visite"]


def test_backfill_of_an_existing_database(env):
    """Statuses set before the history: one row each, author unknown, at their updated_at; 'nouveau' rows get none."""
    path = env / "dashboard.db"
    conn = sqlite3.connect(path)
    conn.executescript("""CREATE TABLE listing_state (source TEXT NOT NULL, source_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'nouveau',
        notes TEXT NOT NULL DEFAULT '', favourite INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY (source, source_id));
        INSERT INTO listing_state VALUES ('bienici', 'b1', 'contacte', '', 0, '2026-11-18T12:49:08Z');
        INSERT INTO listing_state VALUES ('inli', 'i1', 'contacte', '', 0, '2026-11-18T12:49:09Z');
        INSERT INTO listing_state VALUES ('bienici', 'b2', 'nouveau', '', 0, '2026-11-19T00:00:00Z');""")
    conn.commit(); conn.close()
    userdb._ready.discard(str(path))
    c = TestClient(create_app())
    h = hist(c)
    assert h == {"bienici:b1": [{"status": "contacte", "profile": None, "at": "2026-11-18T12:49:08Z"}],
                 "inli:i1": [{"status": "contacte", "profile": None, "at": "2026-11-18T12:49:09Z"}]}
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT origin, COUNT(*) FROM status_history GROUP BY origin").fetchall() == [("backfill", 2)]
    conn.close()
    # once only: a second start adds nothing
    userdb._ready.discard(str(path))
    TestClient(create_app()).get("/api/status-history")
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0] == 2
    conn.close()
    # a change keeps the backfilled entry as the former one
    put(c, "b1", "visite", "p2")
    assert [(e["status"], e["profile"]) for e in hist(c)["bienici:b1"]] == [("contacte", None), ("visite", "p2")]


def test_a_status_written_by_older_code_is_reconciled(env):
    """A server still running the older code changes listing_state without history: the read shows that status last
    (author unknown), and the next change stores it before itself."""
    path = env / "dashboard.db"
    c = TestClient(create_app())
    put(c, "b1", "a_contacter", "p1")
    conn = sqlite3.connect(path)
    conn.execute("UPDATE listing_state SET status='contacte', updated_at='2026-11-20T10:00:00Z' WHERE source_id='b1'"); conn.commit(); conn.close()
    assert [(e["status"], e["profile"], e["at"]) for e in hist(c)["bienici:b1"]][1:] == [("contacte", None, "2026-11-20T10:00:00Z")]
    put(c, "b1", "visite", "p2")
    assert [(e["status"], e["profile"]) for e in hist(c)["bienici:b1"]] == [("a_contacter", "p1"), ("contacte", None), ("visite", "p2")]
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0] == 3
    conn.close()


def test_old_tables_untouched_and_list_payload_unchanged(env):
    fixture.build(env / "appart.db")
    c = TestClient(create_app())
    put(c, "b4", "a_contacter", "p2")
    assert "bienici:b4" in userdb.stated_keys(env / "dashboard.db")
    listings = c.get("/api/listings?v=2").json()["listings"]
    assert listings and all("status_at" not in l and "status_by" not in l and "history" not in l for l in listings)
    cols = {r[1] for r in sqlite3.connect(env / "dashboard.db").execute("PRAGMA table_info(listing_state)")}
    assert cols == {"source", "source_id", "status", "notes", "favourite", "updated_at"}


def test_bad_status_is_refused_and_not_recorded(client):
    assert put(client, "b1", "zzz", "p1").status_code == 422
    assert hist(client) == {}
