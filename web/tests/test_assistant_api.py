"""The conversation with the assistant, page side (dash/assistant_api.py, docs/ARCHITECTURE.md §14): owner only, off
until the owner turns it on, limits, cancel, and a round trip with the queue the agent reads (appart.assistant)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import ORIGIN, SERVICE_TOKEN, bare, member_token, sql  # noqa: E402
from dash import auth, userdb  # noqa: E402  (dash.adapter puts the backend on sys.path)
from dash.app import create_app  # noqa: E402
from appart import assistant as q  # noqa: E402,I001

O = {"Origin": ORIGIN}
ROUTES = [("GET", "/api/assistant", None), ("POST", "/api/assistant/messages", {"text": "Bonjour"}),
          ("POST", "/api/assistant/messages/1/cancel", None), ("PUT", "/api/assistant/enabled", {"enabled": True})]


@pytest.fixture
def app():
    return create_app()


def as_member(app, member_id: str):
    c = bare(app)
    c.cookies.set("affut_session", authkit.session_for(member_id))
    return c


@pytest.fixture
def house(app):
    """p1 owner, p2 member, v1 viewer: a client each."""
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    sql("INSERT INTO members(id, display_name, role, color, email, created_at, updated_at) "
        "VALUES ('v1', 'Lecteur', 'viewer', 5, 'lecteur@exemple.test', '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')")
    return {m: as_member(app, m) for m in ("p1", "p2", "v1")}


def call(c, method, path, body=None, headers=None):
    h = {**O, **(headers or {})}
    return c.request(method, path, json=body, headers=h) if body is not None else c.request(method, path, headers=h)


def turn_on(c):
    r = c.put("/api/assistant/enabled", json={"enabled": True}, headers=O)
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["source"] == "settings"


def db():
    return userdb.connect(authkit.dash_db())


# ------------------------------------------------------------------------------------------------ owner only
def test_policy_declared_owner_only():
    for method, path, _ in ROUTES:
        norm = path.replace("/1/", "/{}/")
        assert auth.POLICY[(method, norm)] is auth.P_OWNER, (method, path)


def test_members_viewers_tokens_and_anonymous_are_refused(app, house):
    turn_on(house["p1"])
    for who in ("p2", "v1"):
        for method, path, body in ROUTES:
            assert call(house[who], method, path, body).status_code == 403, (who, method, path)
    token = member_token("p1")                                       # even the owner's own API token
    for secret in (token, SERVICE_TOKEN):
        for method, path, body in ROUTES:
            r = call(bare(app), method, path, body, {"Authorization": f"Bearer {secret}"})
            assert r.status_code == 403, (method, path, r.status_code)
    for method, path, body in ROUTES:
        assert call(bare(app), method, path, body).status_code == 401
    # nothing was queued by any of them
    assert sql("SELECT COUNT(*) FROM assistant_messages")[0][0] == 0


def test_writes_need_the_origin(house):
    p1 = house["p1"]
    turn_on(p1)
    assert p1.post("/api/assistant/messages", json={"text": "x"}).status_code == 403
    assert p1.post("/api/assistant/messages", json={"text": "x"},
                   headers={"Origin": "https://evil.example.org"}).status_code == 403
    assert p1.put("/api/assistant/enabled", json={"enabled": False}).status_code == 403


# ------------------------------------------------------------------------------------------------ on and off
def test_off_by_default_then_turned_on_in_the_settings(house):
    p1 = house["p1"]
    r = p1.get("/api/assistant")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    doc = r.json()
    assert doc["enabled"] is False and doc["source"] == "default" and doc["presence"]["connected"] is False
    assert doc["launch"]["say"] == "Follow prompts/assistant.md" and doc["launch"]["prompt"] == "prompts/assistant.md"
    assert doc["messages"] == [] and doc["limits"]["text"] == q.MAX_USER_CHARS
    r = p1.post("/api/assistant/messages", json={"text": "Bonjour"}, headers=O)
    assert r.status_code == 409 and r.json()["detail"] == "assistant_off"
    rev = p1.get("/api/household/settings").json()["revision"]
    r = p1.put("/api/assistant/enabled", json={"enabled": True}, headers=O)
    assert r.status_code == 200 and r.json() == {"enabled": True, "source": "settings", "revision": rev + 1}
    assert p1.get("/api/household/settings").json()["settings"]["assistant"] == {"enabled": True}
    assert p1.post("/api/assistant/messages", json={"text": "Bonjour"}, headers=O).status_code == 201
    for bad in ({"enabled": "yes"}, {"enabled": True, "x": 1}, [], {"on": True}):
        assert p1.put("/api/assistant/enabled", json=bad, headers=O).status_code == 422
    r = p1.put("/api/assistant/enabled", json={"enabled": False}, headers=O)
    assert r.json()["enabled"] is False and r.json()["source"] == "settings"


def test_on_in_the_config(authkit, house):
    authkit.configure(extra="[assistant]\nenabled = true\n")
    doc = house["p1"].get("/api/assistant").json()
    assert doc["enabled"] is True and doc["source"] == "config"
    # the household's choice wins over the file
    house["p1"].put("/api/assistant/enabled", json={"enabled": False}, headers=O)
    assert house["p1"].get("/api/assistant").json()["source"] == "settings"


def test_spawned_refusal_shown(authkit, house):
    authkit.configure(extra='[assistant]\nenabled = true\ncommand = "agent -p"\n')
    doc = house["p1"].get("/api/assistant").json()
    assert doc["spawned"]["configured"] is True and "n'est pas en https" in doc["spawned"]["refused"]


# ------------------------------------------------------------------------------------------------ messages
def test_round_trip_with_the_queue(house):
    p1 = house["p1"]
    turn_on(p1)
    r = p1.post("/api/assistant/messages", json={"text": "Nous cherchons un 3 pièces"}, headers=O)
    assert r.status_code == 201
    mid = r.json()["message"]["id"]
    assert r.json()["message"]["author"] == "p1" and r.json()["message"]["state"] == "pending"
    conn = db()
    try:
        w = q.register(conn, "attached", "session de test")
        assert p1.get("/api/assistant").json()["presence"]["connected"] is True
        got = q.take(conn, w)
        assert got["message"]["id"] == mid
        q.progress(conn, w, mid, "Je regarde…")
        doc = p1.get(f"/api/assistant?after={mid}").json()
        assert [m["role"] for m in doc["messages"]] == ["progress"] and doc["states"][str(mid)] == "taken"
        assert doc["presence"]["working_on"] == mid
        q.answer(conn, w, mid, "**Bien noté.**")
    finally:
        conn.close()
    doc = p1.get("/api/assistant").json()
    assert [m["role"] for m in doc["messages"]] == ["user", "progress", "assistant"]
    assert doc["messages"][-1]["text"] == "**Bien noté.**" and doc["states"][str(mid)] == "answered"


def _post_lang(client, headers=None, cookie=None):
    if cookie:
        client.cookies.set("affut_lang", cookie)
    r = client.post("/api/assistant/messages", json={"text": "Bonjour ?"}, headers={**O, **(headers or {})})
    assert r.status_code == 201, r.text
    return r.json()["message"]


def _taken(msg_id):
    conn = db()
    try:
        w = q.register(conn, "attached", "session de test")
        got = q.take(conn, w)
        assert got["message"]["id"] == msg_id
        return got
    finally:
        conn.close()


def test_language_of_the_page_reaches_the_agent(house):
    """The server resolves the page language (member choice, cookie, Accept-Language) and gives it to the agent."""
    p1 = house["p1"]
    turn_on(p1)
    for headers, cookie, lang, note in [
            ({"Accept-Language": "en-GB,en;q=0.9"}, None, "en", "interface language is English (en): answer in English"),
            ({"Accept-Language": "fr-FR,fr;q=0.9"}, None, "fr", "interface language is French (fr): answer in French"),
            ({"Accept-Language": "fr-FR"}, "en", "en", "answer in English"),          # the cookie wins
            ({}, None, "fr", "answer in French")]:                                   # the installation default
        sql("DELETE FROM assistant_messages")
        sql("DELETE FROM assistant_workers")
        msg = _post_lang(p1, headers, cookie)
        assert msg["lang"] == lang
        got = _taken(msg["id"])
        assert got["message"]["lang"] == lang and note in q.language_note(got["message"]["lang"])
        p1.cookies.clear()
        p1.cookies.set("affut_session", authkit.session_for("p1"))


def test_member_language_wins_and_a_client_value_is_ignored(house):
    p1 = house["p1"]
    turn_on(p1)
    sql("UPDATE members SET language = 'en' WHERE id = 'p1'")
    msg = _post_lang(p1, {"Accept-Language": "fr-FR"}, "fr")
    assert msg["lang"] == "en" and _taken(msg["id"])["message"]["lang"] == "en"
    r = p1.post("/api/assistant/messages", json={"text": "x", "lang": "de"}, headers=O)       # no extra field
    assert r.status_code == 422


def test_cancel(house):
    p1 = house["p1"]
    turn_on(p1)
    mid = p1.post("/api/assistant/messages", json={"text": "Annule"}, headers=O).json()["message"]["id"]
    r = p1.post(f"/api/assistant/messages/{mid}/cancel", headers=O)
    assert r.status_code == 200 and r.json()["message"]["state"] == "cancelled"
    assert p1.post(f"/api/assistant/messages/{mid}/cancel", headers=O).status_code == 409
    assert p1.post("/api/assistant/messages/9999/cancel", headers=O).status_code == 404
    doc = p1.get("/api/assistant").json()
    assert doc["messages"][-1]["role"] == "notice"


def test_limits_and_no_attachment(house):
    p1 = house["p1"]
    turn_on(p1)
    r = p1.post("/api/assistant/messages", json={"text": "x" * (q.MAX_USER_CHARS + 1)}, headers=O)
    assert r.status_code == 413 and r.json()["detail"] == "too_long"
    r = p1.post("/api/assistant/messages", content=b'{"text": "' + b"x" * 40000 + b'"}',
                headers={**O, "Content-Type": "application/json"})
    assert r.status_code == 413
    for bad in ({"text": "x", "file": "data:image/png;base64,AAAA"}, {"text": 3}, {"attachments": []}, ["x"]):
        r = p1.post("/api/assistant/messages", json=bad, headers=O)
        assert r.status_code == 422 and "pièce jointe" in r.json()["message"]
    r = p1.post("/api/assistant/messages", content=b"not json", headers={**O, "Content-Type": "application/json"})
    assert r.status_code == 422
    assert p1.post("/api/assistant/messages", json={"text": "   "}, headers=O).status_code == 422
    for i in range(q.MAX_OPEN):
        assert p1.post("/api/assistant/messages", json={"text": f"m{i}"}, headers=O).status_code == 201
    r = p1.post("/api/assistant/messages", json={"text": "un de trop"}, headers=O)
    assert r.status_code == 429 and r.json()["detail"] == "busy"


def test_rate_limit(house):
    p1 = house["p1"]
    turn_on(p1)
    for i in range(q.RATE_PER_HOUR):
        r = p1.post("/api/assistant/messages", json={"text": f"m{i}"}, headers=O)
        assert r.status_code == 201
        p1.post(f"/api/assistant/messages/{r.json()['message']['id']}/cancel", headers=O)
    r = p1.post("/api/assistant/messages", json={"text": "encore"}, headers=O)
    assert r.status_code == 429 and r.json()["detail"] == "rate_limited"


def test_web_process_never_starts_a_program():
    """The page side only reads and writes rows: no subprocess, no os.system, no exec in the module."""
    src = (Path(__file__).resolve().parents[1] / "dash" / "assistant_api.py").read_text(encoding="utf-8")
    for word in ("subprocess", "os.system", "Popen", "exec(", "spawn"):
        assert word not in src.replace("spawned", "").replace("spawn_refusal", ""), word
