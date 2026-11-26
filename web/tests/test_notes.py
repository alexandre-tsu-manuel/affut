"""Free-text answers of the Questions page: storage per profile, the job's write-back, decisions, ideas of criteria."""
import pytest
from fastapi.testclient import TestClient

from dash.app import create_app

CATALOG = [{"id": "c_drive", "label": "Un trajet en voiture court"}, {"id": "parking", "label": "Une place de parking incluse"}, {"id": "ground_floor", "label": "Un rez-de-chaussée sans jardin"}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return TestClient(create_app())


def post(client, **kw):
    return client.post("/api/answer-notes", json={"profile": "p2", "prompt": "Décris l'appartement idéal en deux phrases", "text": "Calme, lumineux, pas au rez-de-chaussée.", "catalog": CATALOG, **kw})


def test_a_note_is_stored_per_profile_and_waits_for_the_job(client):
    assert client.get("/api/answer-notes").json() == {"notes": [], "themes": []}
    n = post(client).json()
    assert (n["id"], n["profile"], n["status"], n["result"], n["decisions"], n["data"]) == (1, "p2", "pending", None, {}, None) and "catalog" not in n
    post(client, profile="p1", text="Une cuisine fermée.")
    got = TestClient(create_app()).get("/api/answer-notes").json()["notes"]            # a new app instance: it is on disk
    assert [(x["profile"], x["text"]) for x in got] == [("p2", "Calme, lumineux, pas au rez-de-chaussée."), ("p1", "Une cuisine fermée.")]
    pending = client.get("/api/answer-notes?status=pending&catalog=1").json()["notes"]
    assert len(pending) == 2 and pending[0]["catalog"] == CATALOG                      # what the job may refer to, and nothing about listings
    assert set(pending[0]) == {"id", "profile", "prompt", "text", "created_at", "status", "error", "result", "decisions", "catalog", "data"}


def test_bad_input_is_refused(client):
    for body in ({"profile": "p9", "prompt": "x", "text": "y"}, {"profile": "p2", "prompt": "x", "text": "  "}, {"profile": "p2", "prompt": "", "text": "y"},
                 {"profile": "p2", "prompt": "x", "text": "y" * 4001}):
        assert client.post("/api/answer-notes", json=body).status_code == 422, body
    assert client.get("/api/answer-notes").json()["notes"] == []
    assert client.put("/api/answer-notes/7/result", json={"error": "x"}).status_code == 404
    post(client)
    assert client.put("/api/answer-notes/1/result", json={}).status_code == 422
    assert client.put("/api/answer-notes/1/result", json={"result": {}, "error": "x"}).status_code == 422
    assert client.put("/api/answer-notes/1/decisions", json={"profile": "p2", "decisions": {"a0": "maybe"}}).status_code == 422
    assert client.put("/api/answer-notes/1/decisions", json={"profile": "p1", "decisions": {"a0": "accepted"}}).status_code == 404      # not the author
    assert client.delete("/api/answer-notes/1?profile=p1").status_code == 404


def test_the_job_writes_back_suggestions_that_are_only_shown(client):
    post(client)
    res = {"adjustments": [{"item": "ground_floor", "direction": "dislike", "strength": 3, "quote": "pas au rez-de-chaussée"},
                           {"item": "parking", "direction": "more", "strength": 9, "quote": "x" * 500},
                           {"item": "unknown_item", "direction": "more", "strength": 1, "quote": "?"}, {"item": "parking", "direction": "sideways", "strength": 1}],
           "new_themes": [{"label": "calme", "quote": "Calme"}, {"label": "Luminosité", "quote": "lumineux"}, {"label": "", "quote": "?"}],
           "filters": [{"item": "ground_floor", "quote": "pas au rez-de-chaussée"}, {"item": "nope", "quote": "?"}], "something_else": "<script>"}
    n = client.put("/api/answer-notes/1/result", json={"result": res}).json()
    assert n["status"] == "done" and n["error"] is None
    assert n["result"]["adjustments"] == [{"item": "ground_floor", "direction": "dislike", "strength": 3, "quote": "pas au rez-de-chaussée"},
                                          {"item": "parking", "direction": "more", "strength": 1, "quote": "x" * 300}]            # unknown items and directions dropped, sizes bounded
    assert n["result"]["new_themes"] == [{"label": "calme", "quote": "Calme"}, {"label": "Luminosité", "quote": "lumineux"}]
    assert n["result"]["filters"] == [{"item": "ground_floor", "quote": "pas au rez-de-chaussée"}] and set(n["result"]) == {"adjustments", "new_themes", "filters", "injection_attempt"}
    assert client.get("/api/answer-notes?status=pending").json()["notes"] == []
    # nothing was applied anywhere: no answer, no setting
    assert client.get("/api/answers").json()["answers"] == {"p1": {}, "p2": {}} and client.get("/api/settings").json()["settings"] is None
    # the author accepts one and refuses the other: a record
    d = client.put("/api/answer-notes/1/decisions", json={"profile": "p2", "decisions": {"a0": "accepted"}}).json()
    d = client.put("/api/answer-notes/1/decisions", json={"profile": "p2", "decisions": {"a1": "rejected"}}).json()
    assert d["decisions"] == {"a0": "accepted", "a1": "rejected"}
    # ideas of criteria that do not exist yet, for both profiles together
    post(client, profile="p1", text="Du calme surtout.")
    client.put("/api/answer-notes/2/result", json={"result": {"adjustments": [], "new_themes": [{"label": "Calme", "quote": "Du calme surtout"}], "filters": []}})
    themes = client.get("/api/answer-notes").json()["themes"]
    assert themes == [{"label": "calme", "count": 2, "profiles": ["p2", "p1"], "quotes": ["Calme", "Du calme surtout"]}, {"label": "Luminosité", "count": 1, "profiles": ["p2"], "quotes": ["lumineux"]}]


def test_a_failed_analysis_is_kept_as_such_and_a_listing_can_be_marked_seen_without_text(client):
    post(client)
    n = client.put("/api/answer-notes/1/result", json={"error": "timeout"}).json()
    assert (n["status"], n["error"], n["result"]) == ("failed", "timeout", None)
    assert [x["id"] for x in client.get("/api/answer-notes?status=failed").json()["notes"]] == [1]
    seen = client.post("/api/answer-notes", json={"profile": "p2", "prompt": "listing:bienici:abc-123", "text": ""}).json()
    assert seen["status"] == "none" and client.get("/api/answer-notes?status=pending").json()["notes"] == []
    assert client.delete("/api/answer-notes/1?profile=p2").json() == {"deleted": 1}
    assert [x["id"] for x in client.get("/api/answer-notes").json()["notes"]] == [2]


def test_notes_work_behind_the_prefix(client):
    from starlette.applications import Starlette
    from starlette.routing import Mount
    app = TestClient(Starlette(routes=[Mount("/appart", app=create_app())]))
    assert app.post("/appart/api/answer-notes", json={"profile": "p1", "prompt": "Autre chose à dire ?", "text": "Rien."}).status_code == 200
    assert len(app.get("/appart/api/answer-notes").json()["notes"]) == 1


def test_a_reaction_to_a_listing_is_kept_as_data_and_an_older_table_gains_the_column(client, tmp_path):
    import sqlite3
    post(client)                                                                         # creates the table
    c = sqlite3.connect(tmp_path / "dashboard.db"); c.execute("ALTER TABLE answer_notes DROP COLUMN data"); c.commit(); c.close()      # the table as first deployed
    react = {"appeal": 0.8, "pros": ["drive", "parking"], "cons": ["ground_floor"], "score": 71.5}
    n = client.post("/api/answer-notes", json={"profile": "p1", "prompt": "listing:bienici:abc", "text": "", "data": react}).json()
    assert n["status"] == "none" and n["data"] == react
    got = client.get("/api/answer-notes").json()["notes"]
    assert [x["data"] for x in got] == [None, react]
    assert client.post("/api/answer-notes", json={"profile": "p1", "prompt": "listing:x", "text": "", "data": {"x": "y" * 5000}}).status_code == 422
    # the reaction is not something to analyse, and with a text only the text is
    t = client.post("/api/answer-notes", json={"profile": "p1", "prompt": "listing:bienici:def", "text": "Trop sombre.", "data": react}).json()
    assert t["status"] == "pending" and t["data"] == react
