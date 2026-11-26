"""api/me, api/household, members, invitations, API tokens (docs/ARCHITECTURE.md §4)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import ORIGIN, bare, login, sql  # noqa: E402
from dash import auth  # noqa: E402
from dash.app import create_app  # noqa: E402

O = {"Origin": ORIGIN}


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


def test_me(house):
    j = house["p2"].get("/api/me").json()
    assert j["member"] == {"id": "p2", "name": "Membre 2", "role": "member", "color": 1, "scoring": True, "language": None}
    assert j["via"] == "session" and j["token"] is None
    assert j["capabilities"] == {"write": True, "score": True, "settings": False, "invite": False}
    v = house["v1"].get("/api/me").json()
    assert v["member"]["scoring"] is False and v["capabilities"]["write"] is False
    assert house["p1"].get("/api/me").json()["capabilities"]["invite"] is True


def test_household(house):
    r = house["v1"].get("/api/household")
    assert r.status_code == 200 and r.headers["etag"] == f'"{r.json()["revision"]}"'
    j = r.json()
    assert [d["id"] for d in j["destinations"]] == ["drive", "paris"] and j["destinations"][0]["state"] == "ready"
    t = j["thresholds"]
    assert (t["rent_max"], t["surface_min"], t["rooms_min"], t["max_minutes"]) == (2000, 65, 3, {"drive": 45})
    assert [m["id"] for m in j["members"]] == ["p1", "p2", "v1"] and "email" not in j["members"][2]
    assert set(j["services"]) == {"enrich", "routing", "journeys"} and "map" in j["region"]
    assert "destination" not in j["setup"]["missing"]


def test_members_privacy(house, app):
    seen = {m["id"]: m for m in house["p2"].get("/api/household/members").json()["members"]}
    assert "email" not in seen["v1"] and "email" in seen["p2"] and seen["v1"]["claimed"] is False
    seen = {m["id"]: m for m in house["p1"].get("/api/household/members").json()["members"]}
    assert seen["v1"]["email"] == "lecteur@exemple.test" and "identities" in seen["v1"]
    token = authkit.member_token("p2")
    j = bare(app).get("/api/household/members", headers={"Authorization": f"Bearer {token}"}).json()
    assert all(set(m) == {"id", "name", "color", "active"} for m in j["members"])


def test_patch_member(house):
    p1, p2, v1 = house["p1"], house["p2"], house["v1"]
    assert p2.patch("/api/household/members/p2", json={"name": " Moi ", "color": 4}, headers=O).json()["name"] == "Moi"
    assert p2.patch("/api/household/members/p1", json={"name": "X"}, headers=O).status_code == 403
    assert p2.patch("/api/household/members/p2", json={"role": "owner"}, headers=O).json() == {"detail": "forbidden", "need": "owner"}
    assert v1.patch("/api/household/members/v1", json={"name": "X"}, headers=O).status_code == 403
    assert p2.patch("/api/household/members/p2", json={"color": 9}, headers=O).status_code == 422
    assert p1.patch("/api/household/members/p9", json={"name": "X"}, headers=O).status_code == 404
    assert p1.patch("/api/household/members/p2", json={"name": "Autre"}, headers=O).status_code == 200
    # p2 becomes owner, p1 steps down: p2 is then the last active owner and can neither step down nor be disabled
    assert p1.patch("/api/household/members/p2", json={"role": "owner"}, headers=O).json()["role"] == "owner"
    assert p1.patch("/api/household/members/p1", json={"role": "member"}, headers=O).status_code == 200
    p2b = house["p2"]
    assert p2b.patch("/api/household/members/p2", json={"role": "viewer"}, headers=O).json() == {"detail": "last_owner"}
    assert p2b.patch("/api/household/members/p2", json={"disabled": True}, headers=O).json() == {"detail": "last_owner"}


def test_disabling_a_member_ends_its_sessions_and_tokens(house, app):
    token = authkit.member_token("p2")
    assert house["p1"].patch("/api/household/members/p2", json={"disabled": True}, headers=O).json()["active"] is False
    assert house["p2"].get("/api/me").status_code == 401
    assert bare(app).get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert sql("SELECT revoked_at FROM api_tokens")[0][0] is not None
    assert house["p1"].patch("/api/household/members/p2", json={"disabled": False}, headers=O).json()["active"] is True


def test_demoting_to_viewer_revokes_the_tokens(house):
    authkit.member_token("p2")
    house["p1"].patch("/api/household/members/p2", json={"role": "viewer"}, headers=O)
    assert sql("SELECT revoked_at FROM api_tokens")[0][0] is not None


def test_invitations(house, app):
    p1 = house["p1"]
    r = p1.post("/api/household/invitations", json={"role": "viewer", "email": " Invite@Exemple.test ", "expires_in_hours": 2}, headers=O)
    assert r.status_code == 201
    j = r.json()
    assert j["url"].startswith("http://localhost/auth/invite#t=afi_") and j["invitation"]["email"] == "invite@exemple.test"
    assert j["invitation"]["state"] == "pending" and j["invitation"]["role"] == "viewer"
    assert p1.post("/api/household/invitations", json={"role": "owner"}, headers=O).status_code == 422
    assert p1.post("/api/household/invitations", json={"email": "pas-une-adresse"}, headers=O).status_code == 422
    assert p1.post("/api/household/invitations", json={"member_id": "p2"}, headers=O).status_code == 201   # p2: no identity yet
    assert p1.post("/api/household/invitations", json={"member_id": "zz"}, headers=O).status_code == 422
    assert house["p2"].post("/api/household/invitations", json={}, headers=O).status_code == 403
    assert house["p2"].get("/api/household/invitations").status_code == 403
    secret = j["url"].split("#t=")[1]
    c = bare(app)
    assert login(c, invite=secret, sub="v2", email="invite@exemple.test").status_code == 303
    assert c.get("/api/me").json()["member"]["role"] == "viewer"
    inv_id = j["invitation"]["id"]
    assert p1.delete(f"/api/household/invitations/{inv_id}", headers=O).json() == {"detail": "invitation_used"}
    assert p1.delete("/api/household/invitations/inv_nope", headers=O).status_code == 404


def test_my_tokens(house, app):
    p2 = house["p2"]
    r = p2.post("/api/me/tokens", json={"label": "Extension", "expires_in_days": 30}, headers=O)
    assert r.status_code == 201
    secret, tok = r.json()["secret"], r.json()["token"]
    assert secret.startswith("afm_") and tok["prefix"] == secret[:12] and tok["scopes"] == ["capture"] and tok["expires_at"]
    listed = p2.get("/api/me/tokens").json()["tokens"]
    assert [t["id"] for t in listed] == [tok["id"]] and secret not in str(listed)
    assert house["p1"].get("/api/me/tokens").json()["tokens"] == []
    assert house["p1"].delete(f"/api/me/tokens/{tok['id']}", headers=O).status_code == 404       # not his
    assert house["v1"].post("/api/me/tokens", json={"label": "x"}, headers=O).status_code == 403
    assert p2.post("/api/me/tokens", json={"label": ""}, headers=O).status_code == 422
    b = {"Authorization": f"Bearer {secret}"}
    assert bare(app).post("/api/me/tokens", json={"label": "x"}, headers=b).status_code == 403   # a token makes no token
    assert p2.delete(f"/api/me/tokens/{tok['id']}", headers=O).json() == {"revoked": tok["id"]}
    assert bare(app).get("/api/me", headers=b).status_code == 401


def test_too_many_tokens(house):
    for i in range(auth.MAX_TOKENS_PER_MEMBER):
        assert house["p2"].post("/api/me/tokens", json={"label": f"t{i}"}, headers=O).status_code == 201
    assert house["p2"].post("/api/me/tokens", json={"label": "one more"}, headers=O).json() == {"detail": "too_many_tokens"}


def test_household_tokens_for_the_owner(house):
    authkit.member_token("p2")
    [t] = house["p1"].get("/api/household/tokens").json()["tokens"]
    assert t["member_id"] == "p2" and house["p2"].get("/api/household/tokens").status_code == 403
    assert house["p1"].delete(f"/api/household/tokens/{t['id']}", headers=O).json() == {"revoked": t["id"]}


# ---- language (dash/lang.py): the member's choice, else the cookie of the login pages, else Accept-Language, else
# [server] default_language
def test_language_choice_is_stored_per_member_and_served_in_the_page(house):
    p2, p1 = house["p2"], house["p1"]
    assert p2.get("/api/me", headers={"Accept-Language": "en-GB,en;q=0.9"}).json()["lang"] == "en"
    assert p2.get("/api/me", headers={"Accept-Language": "de-DE,fr;q=0.5"}).json()["lang"] == "fr"
    assert p2.get("/api/me", headers={"Accept-Language": "de-DE"}).json()["lang"] == "fr"           # the default
    r = p2.patch("/api/household/members/p2", json={"language": "en"}, headers=O)
    assert r.status_code == 200 and r.json()["language"] == "en"
    assert "affut_lang=en" in r.headers.get("set-cookie", "")
    p2.cookies.delete("affut_lang")
    j = p2.get("/api/me", headers={"Accept-Language": "fr-FR"}).json()
    assert j["member"]["language"] == "en" and j["lang"] == "en"                                   # the choice wins
    page = p2.get("/", headers={"Accept-Language": "fr-FR"}).text
    assert '<html lang="en">' in page
    # another member keeps their own language; nobody sets someone else's
    assert '<html lang="fr">' in p1.get("/", headers={"Accept-Language": "fr-FR"}).text
    assert p1.patch("/api/household/members/p2", json={"language": "fr"}, headers=O).status_code == 403
    assert p2.patch("/api/household/members/p2", json={"language": "de"}, headers=O).status_code == 422
    r = p2.patch("/api/household/members/p2", json={"language": "auto"}, headers=O)
    assert r.json()["language"] is None
    assert '<html lang="fr">' in p2.get("/", headers={"Accept-Language": "fr-FR"}).text


def test_login_pages_follow_the_cookie_then_the_browser(app):
    c = bare(app)
    assert '<html lang="en">' in c.get("/auth/login", headers={"Accept-Language": "en-US,en;q=0.8"}).text
    assert '<html lang="fr">' in c.get("/auth/login", headers={"Accept-Language": "fr"}).text
    c.cookies.set("affut_lang", "en")
    assert '<html lang="en">' in c.get("/auth/login", headers={"Accept-Language": "fr"}).text


def test_accept_language_parsing():
    from dash import lang
    assert lang.from_accept("de;q=0.9, en;q=0.8, fr;q=0.85") == "fr"
    assert lang.from_accept("en-GB") == "en" and lang.from_accept("pt-BR, es") is None
    assert lang.from_accept("fr;q=0, en") == "en" and lang.from_accept("") is None
    assert lang.norm("EN_us") == "en" and lang.norm(None) is None
