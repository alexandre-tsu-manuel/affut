"""Contact rating: ONE rating out of 5 per flat, common to both profiles (api/contact, dash/userdb.py)."""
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

B1, I1, B2 = {"source": "bienici", "source_id": "b1"}, {"source": "inli", "source_id": "i1"}, {"source": "bienici", "source_id": "b2"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(create_app())


def rate(client, profile, items, rating, **more):
    return client.put("/api/contact/rating", json={"profile": profile, "items": items, "rating": rating, **more})


def test_no_rating_at_first(client):
    assert client.get("/api/contact").json() == {"ratings": {}}


def test_the_rating_is_shared_and_says_who_set_it_last(client):
    r = rate(client, "p1", [B2], 4).json()
    assert r["rating"] == 4 and r["profile"] == "p1" and r["at"]
    got = client.get("/api/contact").json()["ratings"]
    assert got == {"bienici:b2": {"rating": 4, "profile": "p1", "at": r["at"]}}        # one entry per flat: no profile dimension
    # the other profile changes it: last write wins, and it is now signed by the other
    assert rate(client, "p2", [B2], 2).status_code == 200
    got = client.get("/api/contact").json()["ratings"]
    assert list(got) == ["bienici:b2"] and got["bienici:b2"]["rating"] == 2 and got["bienici:b2"]["profile"] == "p2"


def test_every_publication_of_a_flat_gets_the_rating_so_duplicates_merge(client):
    assert rate(client, "p2", [B1, I1], 5).status_code == 200
    got = client.get("/api/contact").json()["ratings"]
    assert {k: v["rating"] for k, v in got.items()} == {"bienici:b1": 5, "inli:i1": 5}
    assert got["bienici:b1"]["at"] == got["inli:i1"]["at"]
    # keyed by source + source_id like the stars and the statuses: nothing depends on the group of the moment
    assert rate(client, "p1", [I1], 3).status_code == 200
    got = client.get("/api/contact").json()["ratings"]
    assert got["inli:i1"]["rating"] == 3 and got["bienici:b1"]["rating"] == 5


def test_zero_clears_for_everybody(client):
    rate(client, "p1", [B1, I1], 4)
    r = rate(client, "p2", [B1, I1], 0).json()
    assert r == {"rating": 0, "profile": None, "at": None}
    assert client.get("/api/contact").json() == {"ratings": {}}


def test_undo_puts_the_rating_back_with_its_author_and_date(client):
    first = rate(client, "p1", [B2], 4).json()
    rate(client, "p2", [B2], 1)
    assert rate(client, "p1", [B2], 4, at="2026-11-10T08:00:00Z").status_code == 200
    assert client.get("/api/contact").json()["ratings"]["bienici:b2"] == {"rating": 4, "profile": "p1", "at": "2026-11-10T08:00:00Z"}
    assert first["at"] != "2026-11-10T08:00:00Z"
    assert rate(client, "p1", [B2], 4, at="hier").status_code == 422


def test_bad_requests_are_refused(client):
    assert rate(client, "p9", [B2], 3).status_code == 422                 # unknown profile
    assert rate(client, "p1", [B2], 6).status_code == 422
    assert rate(client, "p1", [B2], -1).status_code == 422
    assert rate(client, "p1", [B2], 2.5).status_code == 422               # no half steps
    assert rate(client, "p1", [], 3).status_code == 422
    assert rate(client, "p1", [{"source": "", "source_id": "x"}], 3).status_code == 422
    assert client.get("/api/contact").json() == {"ratings": {}}


def test_rating_changes_neither_status_nor_favourites(client):
    rate(client, "p1", [B2], 5)
    states = client.get("/api/state").json()["states"]
    assert "bienici:b2" not in states or (states["bienici:b2"]["status"] == "nouveau" and states["bienici:b2"]["favs"] == [])


def test_the_table_is_added_to_an_existing_database_and_old_tables_are_untouched(env):
    path = env / "dashboard.db"
    userdb.set_favourite(path, "p1", "bienici", "b2", True)
    conn = sqlite3.connect(path); conn.execute("DROP TABLE contact_ratings"); conn.commit(); conn.close()       # a database made before the feature
    userdb._ready.discard(str(path))
    c = TestClient(create_app())
    assert c.get("/api/contact").json() == {"ratings": {}}
    assert rate(c, "p2", [B2], 3).status_code == 200
    s = c.get("/api/state").json()["states"]["bienici:b2"]
    assert s["favs"] == ["p1"] and s["status"] == "nouveau"


def test_a_rated_flat_comes_in_the_first_part_of_the_list(env):
    fixture.build(env / "appart.db")
    c = TestClient(create_app())
    assert "bienici:b4" not in userdb.stated_keys(env / "dashboard.db")
    rate(c, "p1", [{"source": "bienici", "source_id": "b4"}], 2)
    assert "bienici:b4" in userdb.stated_keys(env / "dashboard.db")
    assert all("rating" not in l for l in c.get("/api/listings").json()["listings"])       # never a per-listing field of the list
