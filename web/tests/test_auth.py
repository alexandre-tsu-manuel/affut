"""Accounts and login (docs/ARCHITECTURE.md §3). A fake OIDC provider in memory (authkit.FakeIdP): no network."""
import json
import logging
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import ORIGIN, PROVIDER, bare, invitation, login, member_token, sql, start_login  # noqa: E402
from dash import auth, userdb  # noqa: E402
from dash.app import create_app  # noqa: E402

UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
O = {"Origin": ORIGIN}


def ago(**kw) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def kit(authkit):
    """The state of authkit for this test (its fake provider, its configuration)."""
    return authkit


@pytest.fixture
def app():
    return create_app()


@pytest.fixture
def c(app):
    """A browser: no automatic session (authkit off)."""
    return bare(app)


def me(client):
    return client.get("/api/me")


def owners_with_p1_identity():
    """p1 and p2 owners; p1 holds the identity user-1 of the fake provider (the household is set up)."""
    authkit.ensure_owners()
    sql("INSERT INTO identities(provider, subject, issuer, member_id, email, email_verified, created_at, last_login_at) "
        "VALUES (?, 'user-1', ?, 'p1', NULL, 0, ?, ?)", (PROVIDER, authkit.ISSUER, ago(days=1), ago(days=1)))


# ------------------------------------------------------------------------------------------------ the SSO login
def test_full_login_with_an_invitation(c, kit):
    owners_with_p1_identity()
    secret = invitation("member")
    r = login(c, invite=secret, next="a/abc123", sub="new-1", email="Nouveau@Exemple.test", name="Nouveau membre")
    assert r.status_code == 303 and r.headers["location"] == "../../a/abc123"
    cookie = r.headers["set-cookie"]
    assert "affut_session=v1." in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    j = me(c).json()
    assert j["member"]["role"] == "member" and j["member"]["name"] == "Nouveau membre" and j["via"] == "session"
    assert j["email"] == "nouveau@exemple.test" and j["provider"] == PROVIDER
    [inv] = sql("SELECT * FROM invitations WHERE used_at IS NOT NULL")
    assert inv["used_by"] == j["member"]["id"]
    # the second login with the same account: no invitation needed, same member
    c2 = bare(c.app)
    assert login(c2, sub="new-1").status_code == 303 and me(c2).json()["member"]["id"] == j["member"]["id"]
    # the authorisation request: code flow, PKCE S256, state and nonce, redirect to the callback of public_url
    _, q = start_login(c2)
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256" and q["client_id"] == authkit.CLIENT_ID
    assert q["redirect_uri"] == "http://localhost/auth/callback/idp" and len(q["state"]) >= 40 and len(q["nonce"]) >= 40


def test_the_form_post_callback_needs_no_origin(c, kit):
    owners_with_p1_identity()
    _, q = start_login(c)
    code = kit.idp.issue(nonce=q["nonce"])
    r = c.post(f"/auth/callback/{PROVIDER}", content=f"code={code}&state={q['state']}",
               headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert r.status_code == 303 and me(c).json()["member"]["id"] == "p1"


@pytest.mark.parametrize("case", ["state", "nonce", "iss", "aud", "expired", "unknown_key", "no_cookie", "denied"])
def test_a_forged_or_replayed_callback_is_refused(c, kit, case):
    owners_with_p1_identity()
    _, q = start_login(c)
    claims = {"nonce": {"nonce": "another"}, "iss": {"iss": "https://evil.test"}, "aud": {"aud": "someone-else"},
              "expired": {"exp": 1_000_000}}.get(case, {})
    code = kit.idp.issue(nonce=claims.pop("nonce", q["nonce"]), sign_with=kit.idp.other if case == "unknown_key" else None,
                             **claims)
    params = {"code": code, "state": "x" * 43 if case == "state" else q["state"]}
    if case == "denied":
        params = {"error": "access_denied", "state": q["state"]}
    client = bare(c.app) if case == "no_cookie" else c
    r = client.get(f"/auth/callback/{PROVIDER}", params=params, follow_redirects=False)
    want = {"state": 400, "no_cookie": 400, "denied": 400}.get(case, 502)
    assert r.status_code == want and "affut_session" not in r.headers.get("set-cookie", "").replace("affut_oidc", "")
    csp = r.headers["content-security-policy"]
    assert r.headers["content-type"].startswith("text/html") and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert me(client).status_code == 401
    assert "afi_" not in r.text and code not in r.text


def test_the_transient_cookie_serves_once(c, kit):
    owners_with_p1_identity()
    _, q = start_login(c)
    code = kit.idp.issue(nonce=q["nonce"])
    assert c.get(f"/auth/callback/{PROVIDER}", params={"code": code, "state": q["state"]}, follow_redirects=False).status_code == 303
    code2 = kit.idp.issue(nonce=q["nonce"])
    c.cookies.clear()
    r = c.get(f"/auth/callback/{PROVIDER}", params={"code": code2, "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 400                                      # cleared: login_expired


def test_an_account_not_invited_is_refused(c, kit):
    owners_with_p1_identity()
    r = login(c, sub="stranger")
    assert r.status_code == 403 and 'data-reason="not_invited"' in r.text and me(c).status_code == 401
    assert sql("SELECT COUNT(*) FROM members")[0][0] == 2 and sql("SELECT COUNT(*) FROM identities")[0][0] == 1


def test_an_identity_bound_to_another_issuer_is_refused(c, kit):
    owners_with_p1_identity()
    sql("UPDATE identities SET issuer = 'https://old.test'")
    r = login(c)
    assert r.status_code == 403 and 'data-reason="issuer_mismatch"' in r.text


@pytest.mark.parametrize("nxt", ["https://evil.test/", "//evil.test/x", "/\\evil.test", "javascript:alert(1)", "../x",
                                 "%2e%2e/x", "a\\b", "x" * 600, "\nhttp://evil.test"])
def test_a_hostile_next_lands_on_the_home_page(c, kit, nxt):
    owners_with_p1_identity()
    r = login(c, next=nxt)
    assert r.status_code == 303 and r.headers["location"] == "../.././"


def test_a_page_link_without_session_goes_to_the_login_with_next(c):
    r = c.get("/a/AbC234", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "../auth/login?next=a%2Fabc234"
    assert c.get("/a/<x>", follow_redirects=False).headers["location"] == "../auth/login"


# ------------------------------------------------------------------------------------------------ bootstrap
def bootstrap_secret() -> str:
    url = auth.ensure_bootstrap()
    assert url and url.startswith("http://localhost/auth/bootstrap#t=afi_")
    return url.split("#t=")[1]


def test_bootstrap_the_first_login_becomes_owner(c, kit, caplog):
    with caplog.at_level(logging.WARNING, "affut.auth"):
        secret = bootstrap_secret()
    assert f"auth/bootstrap#t={secret}" in caplog.text           # the link is written in the log (§3.2), once,
    #                                                               whole: appart/logsafe.py keeps this one
    assert auth.ensure_bootstrap() is None                        # still pending: no second one
    assert c.get("/auth/providers").json()["bootstrap_pending"] is True
    r = c.post("/auth/invite/accept", json={"token": secret}, headers=O).json()
    assert r["bootstrap"] is True and r["role"] == "owner" and r["claimable"] == []
    assert login(c, sub="first").status_code == 303
    j = me(c).json()
    assert j["member"]["role"] == "owner" and j["capabilities"]
    assert auth.ensure_bootstrap() is None and c.get("/auth/providers").json()["bootstrap_pending"] is False
    assert bare(c.app).post("/auth/invite/accept", json={"token": secret}, headers=O).json()["reason"] == "used"


def test_bootstrap_claims_the_member_p2_of_the_former_version(c, kit):
    userdb.connect(authkit.dash_db()).close()                     # a database of the former version: p1, p2 without identity
    for i, pid in enumerate(("p1", "p2")):
        sql("INSERT INTO members(id, display_name, role, color, created_at, updated_at) VALUES (?, ?, 'member', ?, ?, ?)",
            (pid, f"Membre {i + 1}", i, ago(days=9 - i), ago(days=9)))
    secret = bootstrap_secret()
    r = c.post("/auth/invite/accept", json={"token": secret}, headers=O).json()
    assert [m["id"] for m in r["claimable"]] == ["p1", "p2"]
    assert c.post("/auth/invite/accept", json={"token": secret, "member_id": "p9"}, headers=O).status_code == 422
    assert login(c, invite=secret, member="p2", sub="second").status_code == 303
    assert me(c).json()["member"] == {**me(c).json()["member"], "id": "p2", "role": "owner"}
    assert [(r["id"], r["role"]) for r in sql("SELECT id, role FROM members ORDER BY id")] == [("p1", "member"), ("p2", "owner")]
    # p1 can then be claimed by an invitation that names it
    secret = invitation("member", member_id="p1")
    c3 = bare(c.app)
    assert login(c3, invite=secret, sub="third").status_code == 303 and me(c3).json()["member"]["id"] == "p1"


def test_bootstrap_token_command(kit, capsys):
    assert auth.main(["bootstrap-token"]) == 0
    out = capsys.readouterr().out
    assert "auth/bootstrap#t=afi_" in out
    assert auth.main(["nope"]) == 2


# ------------------------------------------------------------------------------------------------ invitations
def test_an_invitation_serves_once_even_when_two_logins_race(app, kit):
    owners_with_p1_identity()
    secret = invitation("member")
    clients = [bare(app), bare(app)]
    calls = []
    for i, cl in enumerate(clients):
        assert cl.post("/auth/invite/accept", json={"token": secret}, headers=O).status_code == 200
        _, q = start_login(cl)
        calls.append((cl, {"code": kit.idp.issue(nonce=q["nonce"], sub=f"racer-{i}"), "state": q["state"]}))
    out, gate = [], threading.Barrier(2)

    def run(cl, params):
        gate.wait()
        out.append(cl.get(f"/auth/callback/{PROVIDER}", params=params, follow_redirects=False).status_code)
    threads = [threading.Thread(target=run, args=a) for a in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(out) == [303, 403]
    assert sql("SELECT COUNT(*) FROM members")[0][0] == 3


def test_expired_and_revoked_invitations_are_refused(c, kit):
    owners_with_p1_identity()
    assert c.post("/auth/invite/accept", json={"token": invitation(hours=-1)}, headers=O).json() == \
        {"detail": "invitation_invalid", "reason": "expired"}
    assert c.post("/auth/invite/accept", json={"token": "afi_" + "x" * 43}, headers=O).json()["reason"] == "unknown"
    assert c.post("/auth/invite/accept", json={"token": "nope"}, headers=O).status_code == 400
    secret = invitation()
    owner = bare(c.app)
    owner.cookies.set(authkit_cookie(), authkit.session_for("p1"))
    invs = owner.get("/api/household/invitations").json()["invitations"]
    assert sorted(i["state"] for i in invs) == ["expired", "pending"] and not any("token" in json.dumps(i) for i in invs)
    [inv] = [i for i in invs if i["state"] == "pending"]
    assert owner.delete(f"/api/household/invitations/{inv['id']}", headers=O).status_code == 200
    assert c.post("/auth/invite/accept", json={"token": secret}, headers=O).json()["reason"] == "revoked"
    # revoked between the acceptance and the callback
    secret = invitation()
    assert c.post("/auth/invite/accept", json={"token": secret}, headers=O).status_code == 200
    sql("UPDATE invitations SET revoked_at = ? WHERE used_at IS NULL", (ago(seconds=1),))
    _, q = start_login(c)
    r = c.get(f"/auth/callback/{PROVIDER}", params={"code": kit.idp.issue(nonce=q["nonce"], sub="late"),
                                                    "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 403 and 'data-reason="invitation_invalid"' in r.text


def authkit_cookie():
    return authkit.cookie_name()


def test_an_invitation_restricted_to_an_address_needs_it_verified(c, kit):
    owners_with_p1_identity()
    secret = invitation(email="invite@exemple.test")
    assert c.post("/auth/invite/accept", json={"token": secret}, headers=O).json()["email_restricted"] is True
    r = login(c, invite=secret, sub="x1", email="invite@exemple.test", email_verified=False)
    assert r.status_code == 403 and 'data-reason="email_mismatch"' in r.text
    assert login(bare(c.app), invite=secret, sub="x2", email="autre@exemple.test").status_code == 403
    assert login(bare(c.app), invite=secret, sub="x3", email="INVITE@exemple.test").status_code == 303


def test_github_login(c, kit):
    kit.configure(providers='[auth.providers.gh]\npreset = "github"\nclient_id = "gh-client"\n')
    authkit.ensure_owners()
    secret = invitation()
    assert c.post("/auth/invite/accept", json={"token": secret}, headers=O).status_code == 200
    _, q = start_login(c, provider="gh")
    assert "nonce" not in q and q["allow_signup"] == "false"
    code = kit.idp.issue_github(user_id=77, emails=[{"email": "gh@exemple.test", "primary": True, "verified": True}])
    r = c.get("/auth/callback/gh", params={"code": code, "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 303
    [ident] = sql("SELECT * FROM identities")
    assert (ident["provider"], ident["subject"], ident["issuer"], ident["email"]) == ("gh", "77", "https://github.com", "gh@exemple.test")


# ------------------------------------------------------------------------------------------------ sessions
@pytest.mark.parametrize("how", ["expired", "idle", "disabled", "deleted", "forged"])
def test_a_dead_session_is_refused(c, kit, how):
    owners_with_p1_identity()
    assert login(c).status_code == 303 and me(c).status_code == 200
    if how == "expired":
        sql("UPDATE sessions SET expires_at = ?", (ago(seconds=1),))
    elif how == "idle":
        sql("UPDATE sessions SET last_seen_at = ?", (ago(days=15),))
    elif how == "disabled":
        sql("UPDATE members SET disabled_at = ? WHERE id = 'p1'", (ago(seconds=1),))
    elif how == "deleted":
        sql("DELETE FROM sessions")
    else:
        value = c.cookies.get("affut_session")
        c.cookies.set("affut_session", value[:-2] + ("AA" if not value.endswith("AA") else "BB"))
    r = me(c)
    assert r.status_code == 401 and r.json() == {"detail": "auth_required", "login": "auth/login"}


def test_the_session_id_is_only_stored_hashed(c, kit):
    owners_with_p1_identity()
    login(c)
    sid = c.cookies.get("affut_session").split(".")[1]
    [row] = sql("SELECT * FROM sessions")
    assert sid not in json.dumps(dict(row)) and row["id_hash"] == auth.sha256(sid)


def test_logout(c, kit):
    owners_with_p1_identity()
    login(c)
    other = bare(c.app)
    login(other)
    assert c.post("/auth/logout").status_code == 403                  # no Origin
    r = c.post("/auth/logout", headers=O)
    assert r.status_code == 204 and "Max-Age=0" in r.headers["set-cookie"]
    assert me(other).status_code == 200
    assert other.post("/auth/logout?all=1", headers=O).status_code == 204 and sql("SELECT COUNT(*) FROM sessions")[0][0] == 0
    assert bare(c.app).post("/auth/logout", headers=O).status_code == 401


# ------------------------------------------------------------------------------------------------ origin (§3.6)
def test_writes_need_the_origin_of_public_url(c, kit):
    authkit.ensure_owners()
    c.cookies.set("affut_session", authkit.session_for("p1"))
    body = {"source": "bienici", "source_id": "b1", "status": "visite"}
    assert c.put("/api/state", json=body).json() == {"detail": "bad_origin"}
    assert c.put("/api/state", json=body, headers={"Origin": "https://evil.test"}).status_code == 403
    assert c.put("/api/state", json=body, headers={"Origin": "null"}).status_code == 403
    assert c.put("/api/state", json=body, headers={**O, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.put("/api/state", json=body, headers={"Referer": "https://evil.test/x"}).status_code == 403
    assert c.put("/api/state", json=body, headers=O).status_code == 200
    assert c.put("/api/state", json=body, headers={"Referer": "http://localhost/a/x", "Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert c.get("/api/state").status_code == 200                       # reads need none


# ------------------------------------------------------------------------------------------------ API tokens
def test_member_token(c, kit):
    secret = member_token("p1")
    b = {"Authorization": f"Bearer {secret}"}
    j = c.get("/api/me", headers=b).json()
    assert j["via"] == "token" and j["member"]["id"] == "p1" and j["token"]["scopes"] == ["capture"]
    assert c.get("/api/capture/status", headers=b).json()["member"]["id"] == "p1"
    assert c.get("/api/household/members", headers=b).status_code == 200
    assert c.get("/api/listings", headers=b).json() == {"detail": "forbidden", "need": "viewer"}     # out of its scope
    assert c.put("/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"}, headers=b).status_code == 403
    assert c.get("/api/me/tokens", headers=b).status_code == 403                                     # sessions only
    [row] = sql("SELECT * FROM api_tokens")
    assert row["token_hash"] == auth.sha256(secret) and secret not in json.dumps(dict(row)) and row["last_used_at"]


@pytest.mark.parametrize("how", ["revoked", "expired", "viewer", "disabled", "unknown", "malformed"])
def test_a_dead_token_is_refused(c, kit, how):
    secret = member_token("p1")
    if how == "revoked":
        sql("UPDATE api_tokens SET revoked_at = ?", (ago(seconds=1),))
    elif how == "expired":
        sql("UPDATE api_tokens SET expires_at = ?", (ago(seconds=1),))
    elif how == "viewer":
        sql("UPDATE members SET role = 'viewer' WHERE id = 'p1'")
    elif how == "disabled":
        sql("UPDATE members SET disabled_at = ? WHERE id = 'p1'", (ago(seconds=1),))
    elif how == "unknown":
        secret = "afm_" + "Z" * 43
    else:
        secret = "afm_short"
    r = c.get("/api/capture/status", headers={"Authorization": f"Bearer {secret}"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_token" and "Bearer" in r.headers["www-authenticate"]


def test_bad_tokens_are_rate_limited(c, kit):
    h = {"Authorization": "Bearer afm_" + "Q" * 43}
    codes = [c.get("/api/capture/status", headers=h).status_code for _ in range(auth.TOKEN_FAIL_LIMIT + 2)]
    assert codes[0] == 401 and codes[-1] == 429


def test_the_profile_of_a_capture_sent_with_a_token_is_ignored(c, kit):
    h = {"Authorization": f"Bearer {member_token('p2')}"}
    body = {"url": "https://www.leboncoin.fr/ad/locations/1234567890", "page_type": "ad", "html": "<html></html>",
            "content_hash": "0" * 16, "captured_at": "2026-11-12T10:00:00.000Z", "extension_version": "0.6.0", "profile": "p1"}
    r = c.post("/api/capture", json=body, headers=h)
    assert r.status_code == 200, r.text
    conn = sqlite3.connect(authkit_db())
    row = conn.execute("SELECT profile, member_id, token_id FROM captures").fetchone()
    conn.close()
    assert row[0] == row[1] == "p2" and row[2].startswith("tok_")


def authkit_db():
    return str(authkit.dash_db())


# ------------------------------------------------------------------------------------------------ service token
def test_the_service_token_opens_its_four_routes_only(c, kit):
    authkit.ensure_owners()
    s = {"Authorization": f"Bearer {authkit.SERVICE_TOKEN}"}
    assert c.get("/api/duel-reasons", headers=s).status_code == 200
    assert c.get("/api/answer-notes", headers=s).status_code == 200
    assert c.put("/api/duels/999/mapping", json={}, headers=s).status_code not in (401, 403)
    assert c.put("/api/answer-notes/999/result", json={"error": "x"}, headers=s).status_code == 404
    assert c.get("/api/listings", headers=s).status_code == 403
    assert c.get("/api/me", headers=s).status_code == 403
    assert c.put("/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"}, headers=s).status_code == 403
    assert c.post("/api/capture", json={}, headers=s).status_code == 403
    assert c.get("/api/duel-reasons", headers={"Authorization": "Bearer afs_" + "x" * 43}).status_code == 401


def test_the_service_routes_are_open_to_an_owner_not_to_a_member(c, kit):
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    c.cookies.set("affut_session", authkit.session_for("p2"))
    assert c.get("/api/duel-reasons").json() == {"detail": "forbidden", "need": "service"}
    c.cookies.set("affut_session", authkit.session_for("p1"))
    assert c.get("/api/duel-reasons").status_code == 200


# ------------------------------------------------------------------------------------------------ basic access (§3.7)
def test_basic_access_needs_the_proxy_secret_and_stays_under_api_capture(c, kit):
    kit.configure(logins={"membre": "p2"})
    authkit.ensure_owners()
    h = {"Authorization": authkit.basic("membre"), "X-Affut-Legacy-Secret": authkit.LEGACY_SECRET}
    j = c.get("/api/capture/status", headers=h).json()
    assert j["login"] == "membre" and j["member"]["id"] == "p2"
    assert c.post("/api/capture/walk-start", json={}, headers=h).status_code != 403          # no Origin needed (extension)
    assert sql("SELECT value FROM meta WHERE key = 'legacy_basic_last_used'")
    assert c.get("/api/capture/status", headers={"Authorization": authkit.basic("membre")}).status_code == 401
    assert c.get("/api/capture/status", headers={**h, "X-Affut-Legacy-Secret": "wrong"}).status_code == 401
    assert c.get("/api/listings", headers=h).status_code == 401
    assert c.post("/api/capture", json={}, headers={**h, "Origin": "https://evil.test"}).status_code == 403
    kit.configure(legacy=False)
    assert c.get("/api/capture/status", headers=h).status_code == 401


# ------------------------------------------------------------------------------------------------ policies
class Flat:
    def __init__(self, path, route):
        self.path, self.route = path, route


def flat_routes(routes, prefix=""):
    """Every APIRoute, the ones of the included routers too (FastAPI keeps those behind an _IncludedRouter)."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield Flat(prefix + r.path, r)
        elif hasattr(r, "original_router"):
            yield from flat_routes(r.original_router.routes, prefix + (r.include_context.prefix or ""))


def api_routes(app):
    for r in flat_routes(app.routes):
        for m in sorted(r.route.methods - {"HEAD"}):
            yield m, r


def test_every_route_has_policy(app):
    missing = [(m, r.path) for m, r in api_routes(app) if auth.policy_for(m, r.path) is None]
    assert missing == []
    assert set(auth.POLICY.values()) <= set(auth.NEED) | {"public"}


def test_a_route_without_policy_is_closed(app, monkeypatch):
    monkeypatch.delitem(auth.POLICY, ("GET", "/api/listings"))
    r = bare(app).get("/api/listings")
    assert r.status_code == 403 and r.json() == {"detail": "forbidden", "need": "policy"}


def fill(path: str) -> str:
    return "/" + "/".join("1" if p.startswith("{") else p for p in path.strip("/").split("/"))


def test_viewer_cannot_write(app, kit):
    authkit.ensure_owners()
    sql("INSERT INTO members(id, display_name, role, color, created_at, updated_at) VALUES ('v1', 'Lecteur', 'viewer', 3, ?, ?)",
        (ago(days=1), ago(days=1)))
    v = bare(app)
    v.cookies.set("affut_session", authkit.session_for("v1"))
    checked = 0
    for m, r in api_routes(app):
        if m == "GET" or auth.policy_for(m, r.path) == "public":
            continue
        res = v.request(m, fill(r.path), json={}, headers=O)
        assert res.status_code == 403, (m, r.path, res.status_code, res.text)
        checked += 1
    assert checked > 30
    assert v.get("/api/listings").status_code == 200 and v.get("/api/me").json()["member"]["role"] == "viewer"


def test_nothing_is_served_without_an_actor(app):
    anon = bare(app)
    for m, r in api_routes(app):
        if auth.policy_for(m, r.path) in ("public", "viewer-page"):
            continue
        res = anon.request(m, fill(r.path), json={}, headers=O)
        assert res.status_code == 401, (m, r.path, res.status_code)


def test_profile_from_session(c, kit):
    authkit.ensure_owners()
    c.cookies.set("affut_session", authkit.session_for("p1"))
    for m, path, body in (("PUT", "/api/answers", {"profile": "p2", "question": "parking", "value": 50}),
                          ("PUT", "/api/formula?profile=p2", {"settings": {"weights": {"drive": 1}}}),
                          ("PUT", "/api/favourite", {"profile": "p2", "source": "bienici", "source_id": "b1", "on": True}),
                          ("POST", "/api/notes", {"profile": "p2", "source": "bienici", "source_id": "b1", "text": "x"}),
                          ("PUT", "/api/state", {"profile": "p2", "source": "bienici", "source_id": "b1", "status": "visite"}),
                          ("POST", "/api/answer-notes", {"profile": "p2", "prompt": "x", "text": "y"})):
        r = c.request(m, path, json=body, headers=O)
        assert r.status_code == 403 and r.json() == {"detail": "profile_mismatch"}, (path, r.text)
    assert c.put("/api/answers", json={"profile": "p1", "question": "parking", "value": 50}, headers=O).status_code == 200
    assert c.put("/api/answers", json={"question": "parking", "value": 40}, headers=O).status_code == 200
    assert c.get("/api/answers").json()["answers"]["p1"]["parking"]["value"] == 40


def test_an_owner_may_rename_another_member_a_member_may_not(c, kit):
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    c.cookies.set("affut_session", authkit.session_for("p2"))
    assert c.put("/api/profiles/p1", json={"name": "X"}, headers=O).status_code == 403
    assert c.put("/api/profiles/p2", json={"name": "Moi"}, headers=O).status_code == 200
    c.cookies.set("affut_session", authkit.session_for("p1"))
    assert c.put("/api/profiles/p2", json={"name": "Toi"}, headers=O).status_code == 200


# ------------------------------------------------------------------------------------------------ setup, demo, pages
def test_without_provider_the_setup_page_and_nothing_else(c, kit):
    kit.configure(providers="")
    r = c.get("/")
    assert r.status_code == 503 and "AFFUT_AUTH_MODE=none" in r.text and "app.js" not in r.text
    assert c.get("/auth/login").status_code == 503
    assert c.get("/api/listings").status_code == 401 and c.get("/api/me").status_code == 401
    assert c.get("/auth/providers").json() == {"providers": [], "bootstrap_pending": False}
    assert auth.ensure_bootstrap() is None


def test_demo_mode_on_localhost_only(c, kit, monkeypatch):
    kit.configure(providers="")
    monkeypatch.setenv("AFFUT_AUTH_MODE", "none")
    assert c.get("/").status_code == 200
    j = me(c).json()
    assert j["member"]["role"] == "owner" and j["member"]["name"] == "Démo"
    kit.configure(providers="", public_url="https://maison.exemple.test/")
    assert c.get("/").status_code == 503 and c.get("/api/me").status_code == 401


def test_the_login_pages(c, kit):
    r = c.get("/auth/login")
    assert r.status_code == 200 and 'src="../static/auth/login.js"' in r.text and "__ROOT__" not in r.text
    assert "<script>" not in r.text and r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert c.get("/auth/providers").json()["providers"] == [{"id": PROVIDER, "label": "Fournisseur de test"}]
    for page in ("/auth/invite", "/auth/bootstrap"):
        assert 'src="../static/auth/invite.js"' in c.get(page).text
    assert c.get("/auth/login/nope", follow_redirects=False).status_code == 404
    for f in ("login.js", "invite.js", "error.js", "common.js", "auth.css"):
        assert c.get(f"/static/auth/{f}").status_code == 200
    assert c.get("/healthz").json()["ok"] is True


def test_the_auth_pages_insert_text_only_with_textcontent():
    root = Path(__file__).resolve().parents[1] / "static" / "auth"
    for js in root.glob("*.js"):
        src = js.read_text(encoding="utf-8")
        assert "innerHTML" not in src and "insertAdjacentHTML" not in src and "document.write" not in src, js.name


def test_auth_routes_are_rate_limited(c):
    codes = [c.get("/auth/providers").status_code for _ in range(auth.AUTH_LIMIT + 1)]
    assert codes[0] == 200 and codes[-1] == 429


def test_no_secret_in_the_log(c, kit, caplog):
    owners_with_p1_identity()
    secret = invitation()
    token = member_token("p1")
    with caplog.at_level(logging.DEBUG):
        login(c, invite=secret, sub="new")
        c.get("/api/me", headers={"Authorization": f"Bearer {token}"})
        login(bare(c.app), sub="stranger")
    sid = c.cookies.get("affut_session").split(".")[1]
    for s in (secret, token, sid, authkit.SERVICE_TOKEN, authkit.SECRET_KEY):
        assert s not in caplog.text


def test_https_cookie_names_and_flags(app, kit):
    kit.configure(public_url="https://maison.exemple.test/")
    owners_with_p1_identity()
    cl = bare(app, base_url="https://maison.exemple.test")
    _, q = start_login(cl)
    code = kit.idp.issue(nonce=q["nonce"])
    r = cl.get(f"/auth/callback/{PROVIDER}", params={"code": code, "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 303
    cookie = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("__Secure-affut_session=")][0]
    assert "Secure" in cookie and "HttpOnly" in cookie
    assert cl.get("/api/me").status_code == 200
    assert cl.put("/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"},
                  headers={"Origin": "http://maison.exemple.test"}).status_code == 403
    assert cl.put("/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"},
                  headers={"Origin": "https://maison.exemple.test"}).status_code == 200
