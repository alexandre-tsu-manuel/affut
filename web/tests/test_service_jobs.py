"""The jobs of app/ against the real web routes (docs/ARCHITECTURE.md §3.7): duel-reasons and answer-notes reach the
dashboard with the service token through appart.duelreasons.Dashboard / appart.answernotes.Dashboard; without the
token the same calls get a 401 (logged as a WARNING, the token never written). The web app is mounted in memory."""
import logging
import sys
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

import authkit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dash.app import create_app  # noqa: E402  first: it puts app/ on sys.path (dash/schema.py)
from appart import answernotes, config, duelreasons          # noqa: E402

SNAP = {"a": {"subs": {"rent": 0.8}, "rent": 1200}, "b": {"subs": {"rent": 0.3}, "rent": 1700}}


class InMemory:
    """requests' `request(method, url, **kw)` answered by the web app in memory (no network, no server)."""

    def __init__(self, app):
        self.client = authkit.bare(app, base_url="http://localhost")

    def request(self, method, url, headers=None, timeout=None, **kw):
        r = self.client.request(method, url, headers=headers or {}, **kw)
        out = requests.Response()
        out.status_code, out._content, out.url = r.status_code, r.content, url
        out.headers.update(r.headers)
        return out


class NoToken:
    """A deploy whose service token cannot be found: the client sends its requests without Authorization."""
    internal_url = "http://localhost"

    def service_token(self):
        return ""


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    authkit.ensure_owners()
    app = create_app()
    owner = TestClient(app)                                  # the automatic owner session (authkit)
    d = owner.post("/api/duels", json={"profile": "p2", "a_key": "x:1", "b_key": "y:2", "choice": "a",
                                       "snapshot": SNAP}).json()
    owner.put(f"/api/duels/{d['id']}/reason", json={"profile": "p2", "text": "Le balcon, et moins cher"})
    owner.post("/api/answer-notes", json={"profile": "p2", "prompt": "Décris l'appartement idéal",
                                          "text": "Calme, lumineux.", "catalog": [{"id": "parking", "label": "Parking"}]})
    cfg = config.load_config(authkit._current["kit"].config)
    cfg.raw.setdefault("enrich", {})["enabled"] = True
    return app, owner, cfg, d["id"]


def test_the_jobs_reach_their_routes_with_the_service_token(setup):
    app, owner, cfg, duel_id = setup
    dash = duelreasons.Dashboard(cfg, session=InMemory(app))
    doc = dash.reasons()
    assert [r["id"] for r in doc["reasons"]] == [duel_id] and "cost" in doc["criteria"] and "paris" in doc["criteria"]
    dash.put_mapping(duel_id, [{"criterion": "cost", "theme": None, "polarity": 1, "confidence": 0.9}])
    assert owner.get("/api/duels").json()["duels"][0]["mapping"][0]["criterion"] == "cost"

    def call(cfg, prompt, items):
        return {"error": None, "model": "test", "structured": {
            "adjustments": [{"item": "parking", "direction": "less", "strength": 1, "quote": "Calme"}],
            "new_themes": [], "filters": [], "injection_attempt": False}}
    out = answernotes.run(cfg, dashboard=answernotes.Dashboard(cfg, session=InMemory(app)), call=call)
    assert out["dashboard"] == "ok" and out["done"] == 1, out
    note = owner.get("/api/answer-notes").json()["notes"][0]
    assert note["status"] == "done" and note["result"]["adjustments"][0]["item"] == "parking"


def test_without_the_token_the_routes_answer_401_and_the_job_says_so(setup, caplog):
    app, owner, cfg, duel_id = setup
    cfg.deploy = NoToken()
    dash = duelreasons.Dashboard(cfg, session=InMemory(app))
    with caplog.at_level(logging.WARNING, logger="appart"):
        with pytest.raises(requests.HTTPError) as e:
            dash.reasons()
        assert e.value.response.status_code == 401
        with pytest.raises(requests.HTTPError):
            dash.put_mapping(duel_id, [{"criterion": "cost"}])
        out = answernotes.run(cfg, dashboard=answernotes.Dashboard(cfg, session=InMemory(app)),
                              call=lambda *a: pytest.fail("no model call when the dashboard refuses"))
    assert out["dashboard"].startswith("down") and out["done"] == 0
    assert any("401" in r.getMessage() for r in caplog.records)
    assert authkit.SERVICE_TOKEN not in caplog.text
    assert owner.get("/api/duels").json()["duels"][0]["mapping"] is None
