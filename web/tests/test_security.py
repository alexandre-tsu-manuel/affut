"""Threats of docs/ARCHITECTURE.md §12.1, one by one: the counter-measures not already covered by test_auth.py and
test_members_api.py. The provider presets (§3.1, §5.2) are served in memory by authkit.FakeIdP at their own issuer URLs:
no network. The Apple key is generated here, never a real one."""
import base64
import hashlib
import json
import logging
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import APIRouter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import (APPLE_ISSUER, CLIENT_ID, GITLAB_BASE, ISSUER, MS_PERSONAL_TID, ORIGIN, PROVIDER, bare,  # noqa: E402
                     invitation, login, member_token, sql, start_login)
from dash import auth, oidc  # noqa: E402  (dash first: it puts the backend on sys.path)
from appart import deploy  # noqa: E402
from dash.app import create_app  # noqa: E402
from test_auth import api_routes, owners_with_p1_identity  # noqa: E402

O = {"Origin": ORIGIN}
HTTPS = "https://maison.example.test"
ORG_TID = "11111111-2222-3333-4444-555555555555"
OTHER_TID = "66666666-7777-8888-9999-aaaaaaaaaaaa"


@pytest.fixture
def kit(authkit):
    return authkit


@pytest.fixture
def app():
    return create_app()


@pytest.fixture
def c(app):
    return bare(app)


def me(client):
    return client.get("/api/me")


def accept(client, secret: str, origin: str = ORIGIN):
    r = client.post("/auth/invite/accept", json={"token": secret}, headers={"Origin": origin})
    assert r.status_code == 200, r.text
    return r


def callback(client, provider: str, q: dict, code: str, form_post: bool = False, **headers):
    if form_post:
        return client.post(f"/auth/callback/{provider}", content=f"code={code}&state={q['state']}",
                           headers={"Content-Type": "application/x-www-form-urlencoded", **headers},
                           follow_redirects=False)
    return client.get(f"/auth/callback/{provider}", params={"code": code, "state": q["state"]}, follow_redirects=False)


def transient_cookie(r) -> str:
    return [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("affut_oidc=")][0]


# ================================================================================================ presets (§3.1)
GITLAB = f'[auth.providers.gl]\npreset = "gitlab"\nclient_id = "gl-client"\nbase_url = "{GITLAB_BASE}/"\n'
MICROSOFT = '[auth.providers.ms]\npreset = "microsoft"\nclient_id = "ms-client"\n'
APPLE = ('[auth.providers.apple]\npreset = "apple"\nclient_id = "org.example.affut"\nteam_id = "TEAM123456"\n'
         'key_id = "KEY1234567"\n')


def test_gitlab_preset_end_to_end(c, kit):
    kit.configure(providers=GITLAB)
    authkit.ensure_owners()
    accept(c, invitation(email="alice@example.org"))
    r, q = start_login(c, provider="gl")
    assert r.headers["location"].startswith(GITLAB_BASE + "/oauth/authorize?")
    assert q["redirect_uri"] == "http://localhost/auth/callback/gl" and q["code_challenge_method"] == "S256"
    code = kit.idp.issue(nonce=q["nonce"], iss=GITLAB_BASE, aud="gl-client", sub="42", email="Alice@example.org",
                         email_verified=True)
    assert callback(c, "gl", q, code).status_code == 303
    [ident] = sql("SELECT * FROM identities")
    assert (ident["provider"], ident["subject"], ident["issuer"], ident["email_verified"]) == ("gl", "42", GITLAB_BASE, 1)
    assert f"GET {GITLAB_BASE}/.well-known/openid-configuration" in kit.idp.calls
    # the id_token of another issuer (gitlab.com) is refused even though the keys are the same
    c2 = bare(c.app)
    _, q = start_login(c2, provider="gl")
    code = kit.idp.issue(nonce=q["nonce"], iss="https://gitlab.com", aud="gl-client", sub="42")
    assert callback(c2, "gl", q, code).status_code == 502


@pytest.mark.parametrize("value, ok", [
    ("true", True), ("True", True),                            # a string, as some providers send it
    ("false", False), (False, False), (None, False), ("yes", False), (1, False), ("1", False), (" true", False),
])
def test_gitlab_address_with_email_verified_as_a_string(c, kit, value, ok):
    kit.configure(providers=GITLAB)
    authkit.ensure_owners()
    accept(c, invitation(email="alice@example.org"))
    _, q = start_login(c, provider="gl")
    code = kit.idp.issue(nonce=q["nonce"], iss=GITLAB_BASE, aud="gl-client", sub="42", email="alice@example.org",
                         email_verified=value)
    r = callback(c, "gl", q, code)
    if ok:
        assert r.status_code == 303
        assert sql("SELECT email_verified FROM identities")[0][0] == 1
    else:
        assert r.status_code == 403 and 'data-reason="email_mismatch"' in r.text


@pytest.mark.parametrize("preset, value, ok", [
    ("oidc", "true", True), ("oidc", "false", False), ("google", "true", True), ("google", "nope", False),
    ("apple", "true", True), ("apple", "false", False), ("microsoft", "true", False),
])
def test_email_verified_string_by_preset(preset, value, ok):
    claims = {"email_verified": value, "tid": ORG_TID}
    assert oidc.email_verified({"preset": preset}, claims) is ok


@pytest.mark.parametrize("claims, ok", [
    ({"tid": ORG_TID, "xms_edov": True}, True),
    ({"tid": ORG_TID, "xms_edov": "true"}, True),
    ({"tid": MS_PERSONAL_TID}, True),                          # personal account: Microsoft verified the address
    ({"tid": ORG_TID}, False),                                 # work account without xms_edov: not verified
    ({"tid": ORG_TID, "email_verified": True}, False),         # Microsoft does not vouch for email_verified
    ({"tid": ORG_TID, "xms_edov": False}, False),
])
def test_microsoft_preset_and_its_verified_address(c, kit, claims, ok):
    kit.configure(providers=MICROSOFT)
    authkit.ensure_owners()
    accept(c, invitation(email="bruno@example.org"))
    r, q = start_login(c, provider="ms")
    assert r.headers["location"].startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?")
    iss = f"https://login.microsoftonline.com/{claims['tid']}/v2.0"
    claims = {"email_verified": None, **claims}
    code = kit.idp.issue(nonce=q["nonce"], iss=iss, aud="ms-client", sub="ms-bruno", email="bruno@example.org", **claims)
    r = callback(c, "ms", q, code)
    if ok:
        assert r.status_code == 303
        [ident] = sql("SELECT * FROM identities")
        assert ident["issuer"] == iss and ident["provider"] == "ms"
    else:
        assert r.status_code == 403 and 'data-reason="email_mismatch"' in r.text
        assert sql("SELECT COUNT(*) FROM identities")[0][0] == 0


@pytest.mark.parametrize("case", ["iss_of_another_tenant", "no_tid", "iss_template"])
def test_microsoft_common_checks_the_issuer_against_the_tenant(c, kit, case):
    kit.configure(providers=MICROSOFT)
    authkit.ensure_owners()
    accept(c, invitation())
    _, q = start_login(c, provider="ms")
    claims = {"iss_of_another_tenant": {"tid": ORG_TID, "iss": f"https://login.microsoftonline.com/{OTHER_TID}/v2.0"},
              "no_tid": {"iss": f"https://login.microsoftonline.com/{ORG_TID}/v2.0"},
              "iss_template": {"tid": ORG_TID, "iss": authkit.MS_TEMPLATE}}[case]
    code = kit.idp.issue(nonce=q["nonce"], aud="ms-client", sub="ms-x", **claims)
    r = callback(c, "ms", q, code)
    assert r.status_code == 502 and 'data-reason="id_token_invalid"' in r.text and me(c).status_code == 401


@pytest.fixture
def apple(kit, monkeypatch):
    """Apple configured on an https public_url, its private key generated for the test (environment variable)."""
    from joserfc import jwk
    key = jwk.ECKey.generate_key("P-256", private=True)
    monkeypatch.setenv("AFFUT_AUTH_APPLE_PRIVATE_KEY", key.as_pem(private=True).decode())
    kit.configure(public_url=HTTPS + "/", providers=APPLE)
    kit.idp.apple = {"key": jwk.ECKey.import_key(key.as_dict(private=False)), "team_id": "TEAM123456",
                     "key_id": "KEY1234567", "client_id": "org.example.affut"}
    authkit.ensure_owners()
    return key


def apple_start(app, email: str | None = "alice@example.org"):
    cl = bare(app, base_url=HTTPS)
    accept(cl, invitation(email=email), origin=HTTPS)
    r, q = start_login(cl, provider="apple")
    return cl, r, q


@pytest.mark.parametrize("verified, ok", [(True, True), ("true", True), (False, False), ("false", False), (None, False)])
def test_apple_preset_form_post_end_to_end(app, kit, apple, verified, ok):
    cl, r, q = apple_start(app)
    assert r.headers["location"].startswith(APPLE_ISSUER + "/auth/authorize?")
    assert q["response_mode"] == "form_post" and q["scope"] == "openid email name"
    tc = transient_cookie(r)
    assert "SameSite=none" in tc and "Secure" in tc and "HttpOnly" in tc and "Path=/auth/" in tc
    code = kit.idp.issue(nonce=q["nonce"], iss=APPLE_ISSUER, aud="org.example.affut", sub="001234.apple",
                         email="alice@example.org", email_verified=verified)
    # the provider's page posts the form: cross-site, Origin of Apple; the origin check does not apply, state does
    r = callback(cl, "apple", q, code, form_post=True, Origin=APPLE_ISSUER, **{"Sec-Fetch-Site": "cross-site"})
    if ok:
        assert r.status_code == 303 and r.headers["location"] == "../.././"
        assert cl.get("/api/me").json()["member"]["role"] == "member"
        [ident] = sql("SELECT * FROM identities")
        assert (ident["provider"], ident["subject"], ident["issuer"]) == ("apple", "001234.apple", APPLE_ISSUER)
    else:
        assert r.status_code == 403 and 'data-reason="email_mismatch"' in r.text
    # the client secret was an ES256 JWT of the test key (checked by the fake token endpoint), never the PEM itself
    [form] = kit.idp.token_forms
    assert form["client_secret"].count(".") == 2 and "PRIVATE KEY" not in json.dumps(form)
    header = json.loads(base64.urlsafe_b64decode(form["client_secret"].split(".")[0] + "=="))
    assert header["alg"] == "ES256" and header["kid"] == "KEY1234567"


@pytest.mark.parametrize("case", ["state", "no_cookie"])
def test_apple_form_post_is_protected_by_state(app, kit, apple, case):
    cl, _, q = apple_start(app)
    code = kit.idp.issue(nonce=q["nonce"], iss=APPLE_ISSUER, aud="org.example.affut", sub="001234.apple",
                         email="alice@example.org", email_verified=True)
    if case == "state":
        q = {**q, "state": "x" * 43}
    elif case == "no_cookie":
        cl = bare(app, base_url=HTTPS)
    r = callback(cl, "apple", q, code, form_post=True, Origin=APPLE_ISSUER)
    assert r.status_code == 400 and me(cl).status_code == 401
    assert kit.idp.token_forms == []                          # refused before the code was exchanged


def test_apple_without_its_private_key_refuses_cleanly(app, kit, apple, monkeypatch):
    monkeypatch.delenv("AFFUT_AUTH_APPLE_PRIVATE_KEY")
    kit.configure(public_url=HTTPS + "/", providers=APPLE)
    cl, _, q = apple_start(app)
    code = kit.idp.issue(nonce=q["nonce"], iss=APPLE_ISSUER, aud="org.example.affut", sub="001234.apple")
    r = callback(cl, "apple", q, code, form_post=True, Origin=APPLE_ISSUER)
    assert r.status_code == 500 and 'data-reason="provider_config"' in r.text and kit.idp.token_forms == []


def test_the_transient_cookie_is_lax_for_the_other_providers(app, kit):
    kit.configure(public_url=HTTPS + "/")
    r, _ = start_login(bare(app, base_url=HTTPS))
    assert "SameSite=lax" in transient_cookie(r)


# ================================================================================================ 1. open redirect
HOSTILE_NEXT = [
    "https://evil.test/", "http://evil.test", "//evil.test", "//evil.test/a/x", "/\\evil.test", "\\\\evil.test",
    "/evil", "\\evil", "a\\b", "%2f%2fevil.test", "%2F%2Fevil.test", "%5c%5cevil.test", "..", "../x", "a/../../x",
    "%2e%2e/x", "%2E%2E%2Fx", ".%2e/x", "a/%252e%252e/x", "\x00a", "a\tb", "\nhttp://evil.test", "a\rb", "a\x7fb",
    "a\x85b", "x" * 513, "a/" + "b" * 600, "javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1)",
    "javascript%3aalert(1)", "javascript%3Aalert(1)", "data:text/html,x", "http:evil.test", "https:%2f%2fevil.test",
    "vbscript:x", "%68ttp://evil.test", "ht%74p%3a//evil.test",
]


@pytest.mark.parametrize("nxt", HOSTILE_NEXT)
def test_a_hostile_next_ends_at_the_home_page_after_a_full_login(c, kit, nxt):
    owners_with_p1_identity()
    r = login(c, next=nxt)
    assert r.status_code == 303 and r.headers["location"] == "../.././"
    assert auth.safe_next(nxt) == "./"


@pytest.mark.parametrize("nxt", ["a/abc123", "#a:abc123", "?x=1", "a/abc123#x", "marque/"])
def test_a_plain_relative_next_is_kept(nxt):
    assert auth.safe_next(nxt) == nxt


def test_a_hostile_next_under_a_prefix(kit):
    kit.configure(public_url="https://maison.example.test/appart/")
    for nxt in ("../x", "%2e%2e/", "/appart/../x", "javascript:x"):
        assert auth.safe_next(nxt) == "./"
    assert auth.safe_next("a/abc") == "a/abc"


# ================================================================================================ 2. sessions
def test_a_signed_session_id_unknown_to_the_server_is_refused(c, kit):
    owners_with_p1_identity()
    c.cookies.set("affut_session", auth.session_cookie_value("A" * 43))     # well signed, never issued
    assert me(c).status_code == 401
    c.cookies.set("affut_session", "v1." + "A" * 43 + ".forged")
    assert me(c).status_code == 401


def test_a_cookie_planted_before_the_login_is_never_upgraded(c, kit):
    owners_with_p1_identity()
    planted = authkit.session_for("p2")                         # the attacker's own session, set in the victim's browser
    c.cookies.set("affut_session", planted)
    r = login(c)                                                # the victim logs in as p1 (user-1)
    assert r.status_code == 303
    fresh = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("affut_session=")][0]
    assert planted not in fresh
    sid = planted.split(".")[1]
    assert sql("SELECT member_id FROM sessions WHERE id_hash = ?", (auth.sha256(sid),))[0][0] == "p2"


def test_disabling_a_member_deletes_its_session_rows(kit, app):
    authkit.ensure_owners()
    authkit.session_for("p2")
    authkit.session_for("p2")
    owner = bare(app)
    owner.cookies.set("affut_session", authkit.session_for("p1"))
    assert owner.patch("/api/household/members/p2", json={"disabled": True}, headers=O).status_code == 200
    assert sql("SELECT COUNT(*) FROM sessions WHERE member_id = 'p2'")[0][0] == 0


def test_the_session_cookie_flags(c, kit):
    owners_with_p1_identity()
    r = login(c)
    cookie = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("affut_session=")][0]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=2592000" in cookie


# ================================================================================================ 3. CSRF
def test_logout_with_an_authorization_header_never_reads_the_cookie(c, kit):
    owners_with_p1_identity()
    login(c)
    # a Bearer header lifts the origin check: the cookie must then not count
    assert c.post("/auth/logout", headers={"Authorization": "Bearer afm_" + "x" * 43}).status_code == 401
    assert me(c).status_code == 200


# ================================================================================================ 4. login CSRF
def test_pkce_verifier_matches_the_challenge(c, kit, monkeypatch):
    owners_with_p1_identity()
    seen = []

    def handler(request):
        if request.url.path == "/token":
            seen.append(parse_qs(request.content.decode()))
        return kit.idp.handle(request)
    monkeypatch.setattr(oidc, "transport", httpx.MockTransport(handler))
    _, q = start_login(c)
    code = kit.idp.issue(nonce=q["nonce"])
    assert c.get(f"/auth/callback/{PROVIDER}", params={"code": code, "state": q["state"]},
                 follow_redirects=False).status_code == 303
    verifier = seen[0]["code_verifier"][0]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert digest == q["code_challenge"] and seen[0]["redirect_uri"] == ["http://localhost/auth/callback/idp"]


def test_the_transient_cookie_cannot_be_forged_or_replayed_late(c, kit):
    owners_with_p1_identity()
    _, q = start_login(c)
    value = c.cookies.get("affut_oidc")
    body = json.loads(base64.urlsafe_b64decode(value.split(".")[1] + "=="))
    forged = auth._b64(json.dumps({**body, "x": "https://evil.test/"}).encode())
    c.cookies.clear()
    c.cookies.set("affut_oidc", f"v1.{forged}.{value.split('.')[2]}", path="/auth/")
    code = kit.idp.issue(nonce=q["nonce"])
    assert callback(c, PROVIDER, q, code).status_code == 400
    late = auth.transient_value({**body, "t": 1})                 # well signed, expired
    c.cookies.clear()
    c.cookies.set("affut_oidc", late, path="/auth/")
    assert callback(c, PROVIDER, q, kit.idp.issue(nonce=q["nonce"])).status_code == 400


# ================================================================================================ 5. invitations
def test_invitation_secrets_are_long_random_and_stored_hashed(kit):
    authkit.ensure_owners()
    a, b = invitation(), invitation()
    assert a != b and a.startswith("afi_") and len(a) == 47
    rows = sql("SELECT * FROM invitations")
    assert {r["token_hash"] for r in rows} == {auth.sha256(a), auth.sha256(b)}
    assert not any(s in json.dumps([dict(r) for r in rows]) for s in (a, b))


def test_invite_accept_is_limited_to_10_a_minute(c):
    codes = [c.post("/auth/invite/accept", json={"token": "afi_" + "x" * 43}, headers=O).status_code
             for _ in range(auth.INVITE_LIMIT + 1)]
    assert codes[:auth.INVITE_LIMIT] == [400] * auth.INVITE_LIMIT and codes[-1] == 429
    assert auth.INVITE_LIMIT == 10 and auth.AUTH_LIMIT == 20 and auth.TOKEN_FAIL_LIMIT == 20


def test_the_rate_limits_are_per_address(app):
    a, b = bare(app, client=("192.0.2.1", 1000)), bare(app, client=("192.0.2.2", 1000))
    assert [a.get("/auth/providers").status_code for _ in range(auth.AUTH_LIMIT + 1)][-1] == 429
    assert b.get("/auth/providers").status_code == 200


def test_auth_pages_send_no_referrer(c):
    for path in ("/auth/invite", "/auth/bootstrap", "/auth/login", "/auth/providers"):
        assert c.get(path).headers["referrer-policy"] == "no-referrer", path
    r = c.get(f"/auth/callback/{PROVIDER}", params={"code": "x", "state": "y"})
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"


# ================================================================================================ 6. API tokens, logs
def test_no_credential_reaches_the_log(c, kit, caplog):
    owners_with_p1_identity()
    good = member_token("p1")
    bad = "afm_" + "S" * 43
    basic = authkit.basic("membre-secret-login")
    with caplog.at_level(logging.DEBUG):
        c.get("/api/me", headers={"Authorization": f"Bearer {good}"})
        c.get("/api/me", headers={"Authorization": f"Bearer {bad}"})
        c.get("/api/capture/status", headers={"Authorization": basic, "X-Affut-Legacy-Secret": "wrong-secret"})
        c.get("/api/duel-reasons", headers={"Authorization": f"Bearer {authkit.SERVICE_TOKEN}"})
        _, q = start_login(c)
        c.get(f"/auth/callback/{PROVIDER}", params={"code": "code-never-issued", "state": q["state"]})
    # the server's records (httpx's own are the test client's request lines: the code and state of an authorization
    # response travel in the URL by OAuth design, PKCE makes a leaked code useless)
    server = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))
    assert "login idp refused" in server
    for s in (good, bad, basic.split()[1], "wrong-secret", authkit.SERVICE_TOKEN, "code-never-issued", q["state"]):
        assert s not in server
    for s in (good, bad, basic.split()[1], "wrong-secret", authkit.SERVICE_TOKEN):
        assert s not in caplog.text


def test_a_token_is_never_read_from_the_url(c, kit):
    token = member_token("p1")
    assert c.get("/api/me", params={"token": token}).status_code == 401
    assert c.get("/api/me", params={"access_token": token}).status_code == 401


# ================================================================================================ 7. SSRF by the issuer
def _wrap(kit, monkeypatch, override):
    def handler(request):
        r = override(request)
        return r if r is not None else kit.idp.handle(request)
    monkeypatch.setattr(oidc, "transport", httpx.MockTransport(handler))


DISCOVERY = ISSUER + "/.well-known/openid-configuration"


def _discovery(**over):
    return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize",
                                     "token_endpoint": ISSUER + "/token", "jwks_uri": ISSUER + "/jwks", **over})


@pytest.mark.parametrize("case, status, reason", [
    ("other_issuer", 500, "provider_config"),
    ("http_token_endpoint", 500, "provider_config"),
    ("http_jwks", 500, "provider_config"),
    ("redirect", 502, "provider_error"),
    ("too_big", 502, "provider_error"),
    ("timeout", 502, "provider_unreachable"),
    ("not_json", 502, "provider_error"),
])
def test_the_discovery_document_is_checked(c, kit, monkeypatch, case, status, reason):
    def override(request):
        url = str(request.url)
        if url.startswith("https://evil.test"):
            raise AssertionError("a redirect was followed")
        if url != DISCOVERY:
            return None
        if case == "other_issuer":
            return _discovery(issuer="https://evil.test")
        if case == "http_token_endpoint":
            return _discovery(token_endpoint="http://idp.test/token")
        if case == "http_jwks":
            return _discovery(jwks_uri="http://169.254.169.254/keys")
        if case == "redirect":
            return httpx.Response(302, headers={"Location": "https://evil.test/.well-known/openid-configuration"})
        if case == "too_big":
            return httpx.Response(200, content=b'{"issuer": "' + b"x" * (oidc.MAX_BYTES + 10) + b'"}')
        if case == "timeout":
            raise httpx.ConnectTimeout("slow", request=request)
        return httpx.Response(200, content=b"<html>")
    _wrap(kit, monkeypatch, override)
    r = c.get(f"/auth/login/{PROVIDER}", follow_redirects=False)
    assert r.status_code == status and f'data-reason="{reason}"' in r.text and "affut_oidc" not in r.headers.get("set-cookie", "")


def test_the_outgoing_client_settings():
    with oidc._client() as cl:
        assert cl.timeout == httpx.Timeout(5.0) and cl.follow_redirects is False
    assert oidc.TIMEOUT == 5.0 and oidc.MAX_BYTES == 1_000_000
    assert oidc.JWKS_SECONDS == 3600 and oidc.JWKS_RELOAD_SECONDS == 60


@pytest.mark.parametrize("issuer, allow, ok", [
    ("https://idp.test", False, True), ("http://idp.test", False, False), ("http://idp.test", True, False),
    ("http://localhost:9000", False, False), ("http://localhost:9000", True, True), ("ftp://idp.test", True, False),
    ("https://", False, False), ("file:///etc/passwd", True, False),
])
def test_only_https_issuers_or_http_to_localhost_when_allowed(issuer, allow, ok):
    assert oidc._url_ok(issuer, {"allow_http_issuer": allow}) is ok
    if not ok:
        with pytest.raises(oidc.OIDCError) as e:
            oidc.discover({"key": "x", "preset": "oidc", "issuer": issuer, "allow_http_issuer": allow})
        assert e.value.reason == "provider_config"


def test_an_http_issuer_is_refused_by_the_configuration(kit):
    kit.configure(providers='[auth.providers.x]\npreset = "oidc"\nclient_id = "c"\nissuer = "http://idp.test"\n')
    with pytest.raises(deploy.ConfigError) as e:
        deploy.get()
    assert any(err["path"] == "auth.providers.x.issuer" for err in e.value.errors)


def test_the_keys_are_cached_and_reloaded_at_most_once_a_minute(app, kit):
    from joserfc import jwk
    kit.configure(providers=GITLAB)
    authkit.ensure_owners()
    jwks = f"GET {GITLAB_BASE}/oauth/discovery/keys"

    def attempt(kid="k1", key=None, sub="gl-1"):
        auth.limiter.reset()                                    # 3 hits of auth/* each: not the subject here
        cl = bare(app)
        accept(cl, invitation())
        _, q = start_login(cl, provider="gl")
        code = kit.idp.issue_kid(q["nonce"], kid, key, iss=GITLAB_BASE, aud="gl-client", sub=sub)
        return callback(cl, "gl", q, code).status_code
    assert attempt(sub="a") == 303 and kit.idp.calls.count(jwks) == 1
    assert attempt(sub="b") == 303 and kit.idp.calls.count(jwks) == 1           # cached
    k2 = jwk.RSAKey.generate_key(2048, {"kid": "k2", "use": "sig"}, private=True)
    assert attempt("k2", k2, "c") == 502 and kit.idp.calls.count(jwks) == 1     # unknown kid: loaded < 1 min ago
    kit.idp.preset_keys.append(k2)                                              # the provider rotates its keys
    for entry in oidc._jwks.values():
        entry["loaded"] -= 61
    assert attempt("k2", k2, "d") == 303 and kit.idp.calls.count(jwks) == 2     # reloaded once
    k3 = jwk.RSAKey.generate_key(2048, {"kid": "k3", "use": "sig"}, private=True)
    for _ in range(3):
        assert attempt("k3", k3, "e") == 502
    assert kit.idp.calls.count(jwks) == 2                                       # at most once a minute
    for entry in oidc._jwks.values():
        entry["at"] -= 3601
    assert attempt(sub="f") == 303 and kit.idp.calls.count(jwks) == 3           # 1 h: read again
    assert kit.idp.calls.count(f"GET {GITLAB_BASE}/.well-known/openid-configuration") == 1


def test_a_symmetric_or_unsigned_id_token_is_refused(c, kit, monkeypatch):
    import time
    from joserfc import jwk, jwt
    owners_with_p1_identity()
    for alg in ("HS256", "none"):
        cl = bare(c.app)
        _, q = start_login(cl)
        claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "user-1", "nonce": q["nonce"], "exp": int(time.time()) + 300}
        if alg == "HS256":
            token = jwt.encode({"alg": "HS256"}, claims, jwk.OctKey.import_key("k" * 32))
        else:
            token = (base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode() + "."
                     + base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + ".")
        _wrap(kit, monkeypatch, lambda r, t=token: httpx.Response(200, json={"id_token": t, "access_token": "a"})
              if r.url.path == "/token" else None)
        r = cl.get(f"/auth/callback/{PROVIDER}", params={"code": "c", "state": q["state"]}, follow_redirects=False)
        assert r.status_code == 502 and 'data-reason="id_token_invalid"' in r.text and me(cl).status_code == 401


# ================================================================================================ 8. short links
def test_short_links_reveal_nothing_without_a_session(c, kit):
    assert c.get("/a/" + "a" * 16, follow_redirects=False).headers["location"] == "../auth/login?next=a%2F" + "a" * 16
    assert c.get("/a/" + "a" * 17, follow_redirects=False).headers["location"] == "../auth/login"
    authkit.ensure_owners()
    c.cookies.set("affut_session", authkit.session_for("p1"))
    r = c.get("/a/zzzzzz", follow_redirects=False)
    assert r.status_code == 404 and "frame-ancestors 'none'" in r.headers["content-security-policy"]


# ================================================================================================ 9. identity by email
def test_an_address_never_links_an_account(c, kit):
    authkit.ensure_owners()
    sql("INSERT INTO identities(provider, subject, issuer, member_id, email, email_verified, created_at, last_login_at) "
        "VALUES (?, 'alice-sub', ?, 'p1', 'alice@example.org', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (PROVIDER, ISSUER))
    r = login(c, sub="someone-else", email="alice@example.org", email_verified=True)
    assert r.status_code == 403 and 'data-reason="not_invited"' in r.text
    # the same subject at another issuer (same provider key) is not the same identity either
    sql("UPDATE identities SET issuer = 'https://previous-idp.test'")
    assert login(bare(c.app), sub="alice-sub", email="alice@example.org").status_code == 403
    assert sql("SELECT COUNT(*) FROM identities")[0][0] == 1


# ================================================================================================ 10. Host, X-Forwarded-*
def test_absolute_urls_come_from_public_url_only(app, kit):
    authkit.ensure_owners()
    evil = {"Host": "evil.test", "X-Forwarded-Host": "evil.test", "X-Forwarded-Proto": "https",
            "X-Forwarded-Prefix": "/evil/", "Forwarded": "host=evil.test;proto=https"}
    cl = bare(app, base_url="http://evil.test")
    r = cl.get(f"/auth/login/{PROVIDER}", headers=evil, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["redirect_uri"] == "http://localhost/auth/callback/idp"
    cl.cookies.set("affut_session", authkit.session_for("p1"))
    j = cl.post("/api/household/invitations", json={}, headers={**evil, "Origin": ORIGIN}).json()
    assert j["url"].startswith("http://localhost/auth/invite#t=afi_")
    assert cl.post("/api/household/invitations", json={}, headers={**evil, "Origin": "http://evil.test"}).status_code == 403
    for v in (r.headers["location"], json.dumps(j)):
        assert "evil" not in v


# ================================================================================================ 11. privileges
def test_a_route_added_without_policy_is_closed_and_caught(kit):
    app = create_app()
    extra = APIRouter()

    @extra.get("/api/forgotten")
    def forgotten():
        return {"secret": "data"}

    @app.post("/api/forgotten-write")
    def forgotten_write():
        return {"ok": True}
    app.include_router(extra)
    authkit.ensure_owners()
    owner = bare(app)
    owner.cookies.set("affut_session", authkit.session_for("p1"))
    for m, path in (("GET", "/api/forgotten"), ("POST", "/api/forgotten-write")):
        r = owner.request(m, path, headers=O)
        assert r.status_code == 403 and r.json() == {"detail": "forbidden", "need": "policy"}
    # what test_every_route_has_policy computes finds both
    missing = {(m, r.path) for m, r in api_routes(app) if auth.policy_for(m, r.path) is None}
    assert missing == {("GET", "/api/forgotten"), ("POST", "/api/forgotten-write")}


def test_a_token_actor_manages_no_token_nor_member(app, kit):
    authkit.ensure_owners()
    h = {"Authorization": f"Bearer {member_token('p1')}"}               # p1 is an owner
    t = bare(app)
    for m, path, body in (("GET", "/api/me/tokens", None), ("POST", "/api/me/tokens", {"label": "x"}),
                          ("DELETE", "/api/me/tokens/tok_x", None), ("GET", "/api/household/tokens", None),
                          ("DELETE", "/api/household/tokens/tok_x", None), ("GET", "/api/household/invitations", None),
                          ("POST", "/api/household/invitations", {}), ("PATCH", "/api/household/members/p1",
                                                                         {"name": "X"}),
                          ("PATCH", "/api/household/members/p2", {"disabled": True})):
        r = t.request(m, path, json=body, headers=h)
        assert r.status_code == 403, (m, path, r.status_code)
    assert sql("SELECT COUNT(*) FROM api_tokens")[0][0] == 1 and sql("SELECT COUNT(*) FROM invitations")[0][0] == 0


def test_the_last_owner_cannot_disable_or_demote_itself(app, kit):
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    o = bare(app)
    o.cookies.set("affut_session", authkit.session_for("p1"))
    for body in ({"disabled": True}, {"role": "member"}, {"role": "viewer"}):
        assert o.patch("/api/household/members/p1", json=body, headers=O).json() == {"detail": "last_owner"}
    assert tuple(sql("SELECT role, disabled_at FROM members WHERE id = 'p1'")[0]) == ("owner", None)


# ================================================================================================ 12. basic access
def test_basic_access_warns_at_start_up(kit, caplog):
    with caplog.at_level(logging.WARNING, "affut.auth"):
        auth.startup()
    assert "transitional basic access enabled" in caplog.text
    caplog.clear()
    kit.configure(legacy=False)
    with caplog.at_level(logging.WARNING, "affut.auth"):
        auth.startup()
    assert "basic access" not in caplog.text


def test_basic_access_needs_a_basic_header_and_counts_for_capture_only(c, kit):
    authkit.ensure_owners()
    s = {"X-Affut-Legacy-Secret": authkit.LEGACY_SECRET}
    assert c.get("/api/capture/status", headers=s).status_code == 401                  # secret alone
    h = {**s, "Authorization": authkit.basic("membre")}
    for m, path in (("GET", "/api/me"), ("GET", "/api/household/members"), ("GET", "/api/capturex"),
                    ("PUT", "/api/state")):
        assert c.request(m, path, headers=h, json={}).status_code in (401, 403, 404), path


# ================================================================================================ 14. XSS headers
def test_html_answers_carry_csp_and_nosniff(c, kit):
    authkit.ensure_owners()
    c.cookies.set("affut_session", authkit.session_for("p1"))
    for path in ("/", "/auth/login", "/auth/invite", "/marque/"):
        r = c.get(path)
        csp = r.headers["content-security-policy"]
        assert r.headers["content-type"].startswith("text/html"), path
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp, path
        assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0], path
        assert r.headers["x-content-type-options"] == "nosniff", path
    r = c.get("/api/me")
    assert r.headers["x-content-type-options"] == "nosniff"


GOOGLE_FONTS = ("fonts.googleapis.com", "fonts.gstatic.com")


@pytest.mark.parametrize("remote", [None, True, False])
def test_remote_fonts_decides_the_font_links_and_the_csp(c, kit, remote):
    """[server] remote_fonts (default true): the Google Fonts links of the served pages and the two hosts in their
    CSP; false: neither, on any HTML page the server serves (docs/SECURITY.md, "What the browser asks of third
    parties")."""
    if remote is not None:
        kit.configure(server=f"remote_fonts = {'true' if remote else 'false'}\n")
    on = remote is not False
    assert auth.remote_fonts() is on and deploy.get().raw["server"]["remote_fonts"] is on
    authkit.ensure_owners()
    c.cookies.set("affut_session", authkit.session_for("p1"))
    with_links = ("/", "/marque/")                        # the pages whose files link to Google Fonts
    for path in with_links + ("/auth/login", "/auth/invite", "/auth/bootstrap", "/static/ext/index.html",
                     f"/auth/callback/{PROVIDER}?code=x&state={'x' * 43}"):
        r = c.get(path)
        assert r.headers["content-type"].startswith("text/html"), path
        csp = dict(d.strip().split(" ", 1) for d in r.headers["content-security-policy"].split(";"))
        if on:
            assert "https://fonts.googleapis.com" in csp["style-src"].split() and "https://fonts.gstatic.com" in csp["font-src"].split(), path
            if path in with_links:
                assert 'href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque' in r.text, path
                assert 'rel="preconnect" href="https://fonts.gstatic.com"' in r.text, path
        else:
            assert not any(h in r.headers["content-security-policy"] or h in r.text for h in GOOGLE_FONTS), path
            assert csp["font-src"] == "'self'" and csp["style-src"] == "'self' 'unsafe-inline' https://cdnjs.cloudflare.com", path
        assert csp["default-src"] == "'self'" and csp["frame-ancestors"] == "'none'", path
    if not on:                                            # the page keeps everything else it needs
        page = c.get("/").text
        assert 'href="static/brand/tokens.css"' in page and 'href="static/css/app.css"' in page


def test_remote_fonts_is_a_boolean_of_the_schema(kit):
    kit.configure(server='remote_fonts = "no"\n')
    with pytest.raises(deploy.ConfigError):
        deploy.get()


# ================================================================================================ 15. secret key (§3.3)
def test_a_short_secret_key_stops_the_start_up(app, kit, monkeypatch):
    assert auth.startup in app.router.on_startup
    monkeypatch.setenv("AFFUT_SECRET_KEY", "x" * 31)
    kit.configure()
    with pytest.raises(deploy.ConfigError) as e:
        auth.startup()
    assert e.value.errors[0]["path"] == "AFFUT_SECRET_KEY" and "x" * 31 not in str(e.value)
    monkeypatch.setenv("AFFUT_SECRET_KEY", "x" * 32)
    kit.configure()
    auth.startup()


@pytest.mark.parametrize("content", [b"", b"\n", b"short-key\n", b"\xff\xfe" * 40])
def test_a_short_or_corrupt_secret_key_file_stops_the_start_up(kit, monkeypatch, content):
    monkeypatch.delenv("AFFUT_SECRET_KEY")
    kit.configure()
    f = kit.tmp / "var" / "secret.key"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(content)
    with pytest.raises(deploy.ConfigError) as e:
        auth.startup()
    assert e.value.errors[0]["path"].endswith("secret.key")


def test_without_the_variable_the_key_file_is_created_0600_and_reused(kit, monkeypatch):
    import stat
    monkeypatch.delenv("AFFUT_SECRET_KEY")
    kit.configure()
    auth.startup()
    f = kit.tmp / "var" / "secret.key"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    first = deploy.get().secret_key()
    assert len(first) >= 32
    deploy.reset()
    assert deploy.get().secret_key() == first


# ================================================================================================ demo mode
DEMO_HOSTS = [("127.0.0.1", True), ("localhost", True), ("::1", True), ("0.0.0.0", False), ("::", False),
              ("192.0.2.10", False)]


@pytest.mark.parametrize("host, ok", DEMO_HOSTS)
def test_demo_mode_needs_localhost_url_and_listening_address(c, kit, monkeypatch, caplog, host, ok):
    monkeypatch.setenv("AFFUT_AUTH_MODE", "none")
    kit.config.write_text(authkit.config_text(kit.tmp / "var", providers="")
                          .replace("[server]\n", f'[server]\nhost = "{host}"\n'), encoding="utf-8")
    deploy.reset()
    assert auth.demo() is ok
    assert me(c).status_code == (200 if ok else 401)
    with caplog.at_level(logging.WARNING, "affut.auth"):
        auth.startup()
    assert ("demo mode refused" in caplog.text) is (not ok)


def test_demo_mode_is_refused_on_a_public_url(c, kit, monkeypatch):
    monkeypatch.setenv("AFFUT_AUTH_MODE", "none")
    kit.configure(providers="", public_url="https://maison.example.test/")
    assert auth.demo() is False and me(c).status_code == 401
    kit.configure(public_url="https://maison.example.test/")           # with a provider: the login is required
    assert auth.demo() is False and me(c).status_code == 401


# ------------------------------------------------------------------------- 10 bis. client address behind a proxy
def _with_proxies(kit, proxies: str) -> None:
    kit.config.write_text(authkit.config_text(kit.tmp / "var").replace("[server]\n", f"[server]\ntrusted_proxies = {proxies}\n", 1),
                          encoding="utf-8")
    deploy.reset()
    auth.limiter.reset()


def _scope(peer: str, xff: str | None = None) -> dict:
    return {"client": (peer, 40000), "headers": [(b"x-forwarded-for", xff.encode())] if xff is not None else []}


def test_client_address_comes_from_the_header_only_through_a_trusted_proxy(kit):
    _with_proxies(kit, '["10.0.0.5", "172.30.57.0/24"]')
    assert auth.client_addr(_scope("10.0.0.5", "198.51.100.1")) == "198.51.100.1"
    assert auth.client_addr(_scope("172.30.57.1", "198.51.100.1, 10.0.0.5")) == "198.51.100.1"   # two proxies chained
    assert auth.client_addr(_scope("10.0.0.5", "6.6.6.6, 198.51.100.1")) == "198.51.100.1"      # forged left part
    assert auth.client_addr(_scope("10.0.0.5", "[2001:db8::1]:443")) == "2001:db8::1"
    assert auth.client_addr(_scope("10.0.0.5", "garbage")) == "10.0.0.5"
    assert auth.client_addr(_scope("10.0.0.5")) == "10.0.0.5"
    assert auth.client_addr(_scope("203.0.113.9", "198.51.100.1")) == "203.0.113.9"           # direct: header ignored
    assert auth.client_addr(_scope("::ffff:10.0.0.5", "198.51.100.7")) == "198.51.100.7"
    _with_proxies(kit, "[]")
    assert auth.client_addr(_scope("127.0.0.1", "198.51.100.1")) == "127.0.0.1"


def test_rate_limits_count_each_client_behind_the_same_proxy(app, kit):
    _with_proxies(kit, '["10.0.0.5"]')
    proxy = bare(app, client=("10.0.0.5", 40000))
    for _ in range(auth.AUTH_LIMIT):
        assert proxy.get("/auth/providers", headers={"X-Forwarded-For": "198.51.100.1"}).status_code != 429
    assert proxy.get("/auth/providers", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 429
    assert proxy.get("/auth/providers", headers={"X-Forwarded-For": "198.51.100.2"}).status_code != 429   # own counter
    # a direct client that forges the header still has one counter, its own address
    direct = bare(app, client=("203.0.113.9", 40000))
    for i in range(auth.AUTH_LIMIT):
        assert direct.get("/auth/providers", headers={"X-Forwarded-For": f"192.0.2.{i}"}).status_code != 429
    assert direct.get("/auth/providers", headers={"X-Forwarded-For": "192.0.2.200"}).status_code == 429


# ------------------------------------------------------------------------- secret files readable by others
def test_start_up_warns_about_secret_files_readable_by_others(kit, caplog):
    kit.mp.delenv("AFFUT_SECRET_KEY")
    kit.mp.delenv("AFFUT_SERVICE_TOKEN")
    deploy.reset()
    d = deploy.get()
    key, tok = d.secret_key().decode(), d.service_token()
    var = d.path("var_dir")
    caplog.set_level(logging.WARNING, logger="affut.auth")
    auth.startup()
    assert "readable by others" not in caplog.text                  # created 0600: nothing to say
    (var / "secret.key").chmod(0o644)
    (var / "service.token").chmod(0o604)
    caplog.clear()
    auth.startup()                                                    # a warning, not a refusal
    for name, mode in (("secret.key", "0644"), ("service.token", "0604")):
        assert f"{var / name} is readable by others than its owner (mode {mode})" in caplog.text
        assert f"chmod 600 {var / name}" in caplog.text
    assert key not in caplog.text and tok not in caplog.text


# ------------------------------------------------------------------------- healthz
@pytest.mark.parametrize("providers", [None, ""])               # with a provider, and before any is declared
def test_healthz_is_public_and_reveals_nothing(app, kit, providers):
    if providers is not None:
        kit.configure(providers=providers)
    r = bare(app).get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers["cache-control"] == "no-store" and "set-cookie" not in r.headers
    assert auth.POLICY[("GET", "/healthz")] == auth.P_PUBLIC
    compose = (Path(__file__).resolve().parents[2] / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    assert "/healthz'" in compose and "healthcheck:" in compose
