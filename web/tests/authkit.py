"""Authentication for the web tests (pytest plugin, loaded by `-p authkit` in pyproject.toml).

Every test runs with an affut.toml of its own (tmp dir): one fake OIDC provider `idp` (issuer https://idp.test, served
in memory by FakeIdP through oidc.transport: no network), the basic access of the transition on, and a household seed
equal to the former fixed cuts (rent 2000, surface 65, 3 rooms, 9 EUR/m2, drive 45 min, estimate margin 5) with the
two destinations of the current installation's seed (ARCHITECTURE.md §5.3): `drive` (by car) and `paris` (public
transport).

The tests written before the accounts send no credential. For them, a TestClient request without Authorization header
and without session cookie gets the session of an owner: the member named by the `profile` of the query or JSON body
(p1 or p2; p1 otherwise), created on the fly in the dashboard.db of the test. Writes get the Origin of public_url.
A Basic header on api/capture* gets the secret header of the reverse proxy instead. Nothing is weakened: the policy,
the origin check and the profile check all run. `bare(app)` gives a client without any of this (client.authkit_off).
"""
from __future__ import annotations

import base64
import json
import math
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from starlette.testclient import TestClient

ISSUER = "https://idp.test"
CLIENT_ID = "affut-tests"
PROVIDER = "idp"
PUBLIC_URL = "http://localhost/"
ORIGIN = "http://localhost"
SECRET_KEY = "tests-only-secret-key-" + "x" * 32
SERVICE_TOKEN = "afs_" + "T" * 43
LEGACY_SECRET = "tests-only-legacy-proxy-secret"
UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
OWNERS = ("p1", "p2")

SEED = """
[household.budget]
rent_max = 2000
surface_min = 65
rooms_min = 3
ppm_min = 9
[household.margins]
estimate_min = 5
[household.map]
emphasis_lines = ["RER A", "Transilien J"]
[[household.destinations]]
id = "drive"
label = "Travail"
lat = 48.85
lon = 2.35
mode = "drive"
role = "score"
max_minutes = 45
[[household.destinations]]
id = "paris"
label = "Centre"
lat = 48.86
lon = 2.347
mode = "transit"
role = "score"
"""


def config_text(var_dir: Path, public_url: str = PUBLIC_URL, providers: str | None = None, legacy: bool = True,
                logins: dict | None = None, extra: str = "", seed: str = SEED, server: str = "") -> str:
    prov = providers if providers is not None else (
        f'[auth.providers.{PROVIDER}]\npreset = "oidc"\nclient_id = "{CLIENT_ID}"\nissuer = "{ISSUER}"\n'
        'label = "Fournisseur de test"\n')
    lb = f"[auth.legacy_basic]\nenabled = {'true' if legacy else 'false'}\n"
    if logins:
        lb += "[auth.legacy_basic.logins]\n" + "".join(f'"{k}" = "{v}"\n' for k, v in logins.items())
    return (f'schema = 1\n[server]\npublic_url = "{public_url}"\n{server}[paths]\nvar_dir = "{var_dir.as_posix()}"\n'
            + prov + lb + seed + extra)


class Kit:
    """State of the current test: its config file, the fake provider."""

    def __init__(self, tmp: Path, monkeypatch):
        self.tmp, self.mp = tmp, monkeypatch
        self.config = tmp / "affut.toml"
        self.idp = FakeIdP()

    def configure(self, **kw) -> None:
        """Rewrite affut.toml (public_url=, providers=, legacy=, logins=, extra=, seed=, server= more lines of
        [server]) and forget the caches.
        `seed=""`: no [household] seed at all (a new installation, or a former one not migrated yet)."""
        from appart import deploy
        from dash import adapter, auth
        self.config.write_text(config_text(self.tmp / "var", **kw), encoding="utf-8")
        deploy.reset()
        auth.limiter.reset()
        adapter._read_cache.clear()                  # household and region read by the adapter (5 s and 60 s caches)


_current: dict = {"kit": None}
_seeded: set = set()
_lock = threading.Lock()


@pytest.fixture(autouse=True)
def authkit(tmp_path_factory, monkeypatch):
    from appart import deploy
    from dash import auth, oidc
    tmp = tmp_path_factory.mktemp("authkit")
    kit = Kit(tmp, monkeypatch)
    for k in ("AFFUT_AUTH_MODE", "AFFUT_DB", "AFFUT_DASHBOARD_DB", "AFFUT_CAPTURES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AFFUT_CONFIG", str(kit.config))
    monkeypatch.setenv("AFFUT_SECRET_KEY", SECRET_KEY)
    monkeypatch.setenv("AFFUT_SERVICE_TOKEN", SERVICE_TOKEN)
    monkeypatch.setenv("AFFUT_LEGACY_PROXY_SECRET", LEGACY_SECRET)
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp / "dashboard.db"))      # tests that set it override this
    monkeypatch.setenv("APPART_DB", str(tmp / "appart.db"))
    monkeypatch.setenv("APPART_CAPTURES_DIR", str(tmp / "captures"))
    kit.configure()
    monkeypatch.setattr(oidc, "transport", httpx.MockTransport(kit.idp.handle))
    oidc.reset()
    auth._legacy_touched[0] = -math.inf
    _current["kit"] = kit
    yield kit
    _current["kit"] = None
    oidc.reset()
    deploy.reset()


# ------------------------------------------------------------------------------------------------ automatic session
def dash_db() -> Path:
    from dash import adapter
    return adapter.dash_db_path()


def ensure_owners(path: Path | None = None) -> None:
    """Members p1 and p2, owners, in the dashboard.db of the test (created when missing; once per database file)."""
    from dash import auth, userdb
    path = Path(path or dash_db())
    key = (str(path), path.exists() and path.stat().st_ino)
    with _lock:
        if key in _seeded and path.exists():
            return
        conn = userdb.connect(path)
        try:
            with conn:
                t = auth.iso(auth._now())
                for i, pid in enumerate(OWNERS):
                    conn.execute("INSERT OR IGNORE INTO members(id, display_name, role, color, email, created_at, "
                                 "updated_at, disabled_at) VALUES (?, ?, 'owner', ?, NULL, ?, ?, NULL)",
                                 (pid, f"Membre {i + 1}", i, f"2026-01-01T00:00:0{i}Z", t))
                    conn.execute("UPDATE members SET role = 'owner' WHERE id = ?", (pid,))
        finally:
            conn.close()
        _seeded.add((str(path), path.stat().st_ino))


def session_for(member_id: str, path: Path | None = None) -> str:
    """A new session of `member_id`: the value of its cookie."""
    from dash import auth, userdb
    conn = userdb.connect(Path(path or dash_db()))
    try:
        with conn:
            sid = auth.create_session(conn, member_id, PROVIDER, "authkit")
    finally:
        conn.close()
    return auth.session_cookie_value(sid)


def cookie_name() -> str:
    from dash import auth
    return auth.session_cookie_name()


def _profile_of(request: httpx.Request) -> str | None:
    q = parse_qs(urlsplit(str(request.url)).query).get("profile")
    if q:
        return q[0]
    if "json" in request.headers.get("content-type", ""):
        try:
            body = json.loads(request.content or b"null")
        except (ValueError, UnicodeDecodeError, httpx.RequestNotRead):
            return None
        if isinstance(body, dict) and isinstance(body.get("profile"), str):
            return body["profile"]
    return None


def _prepare(client, request: httpx.Request) -> None:
    if _current["kit"] is None or getattr(client, "authkit_off", False):
        return
    h = request.headers
    if request.method in UNSAFE and "origin" not in h and "referer" not in h:
        h["origin"] = ORIGIN
    auth_h = h.get("authorization", "")
    if auth_h:
        if auth_h[:6].lower() == "basic " and "/api/capture" in request.url.path and "x-affut-legacy-secret" not in h:
            ensure_owners()
            h["x-affut-legacy-secret"] = LEGACY_SECRET
        return
    name = cookie_name()
    if name in h.get("cookie", "") or any(c.name == name for c in client.cookies.jar):
        return
    ensure_owners()
    who = _profile_of(request)
    member = who if who in OWNERS else "p1"
    cookie = f"{name}={session_for(member)}"
    h["cookie"] = (h["cookie"] + "; " + cookie) if h.get("cookie") else cookie


_orig_send = TestClient.send


def _send(self, request, *args, **kwargs):
    creds = kwargs.get("auth")
    if isinstance(creds, tuple) and len(creds) == 2:          # auth=(login, password): httpx would add it after us
        raw = f"{creds[0]}:{creds[1]}".encode()
        request.headers["authorization"] = "Basic " + base64.b64encode(raw).decode()
        kwargs["auth"] = None
    _prepare(self, request)
    return _orig_send(self, request, *args, **kwargs)


TestClient.send = _send


def bare(app, **kw) -> TestClient:
    """A client the automatic session leaves alone (no cookie, no Origin added)."""
    c = TestClient(app, **kw)
    c.authkit_off = True
    return c


# ------------------------------------------------------------------------------------------------ fake OIDC provider
class FakeIdP:
    """An OIDC provider in memory: discovery, keys, token endpoint; GitHub's /user and /user/emails too.

    `issue(nonce=..., **claims)` registers an authorization code whose id_token carries those claims (sub, email,
    email_verified, iss, aud, nonce, exp... each can be overridden or removed with None)."""

    def __init__(self):
        from joserfc import jwk
        self.key = jwk.RSAKey.generate_key(2048, {"kid": "k1", "use": "sig"}, private=True)
        self.other = jwk.RSAKey.generate_key(2048, {"kid": "k1", "use": "sig"}, private=True)   # same kid, not published
        self.codes: dict[str, dict] = {}
        self.github: dict[str, dict] = {}
        self.calls: list[str] = []
        self.discovery_issuer = ISSUER
        self.preset_keys: list = []           # more keys published by the preset issuers (rotation tests)
        self.token_forms: list[dict] = []     # the forms received by the preset token endpoints
        self.apple: dict | None = None        # {"key": public ECKey, "team_id", "key_id", "client_id"} (Apple's secret)

    def issue(self, nonce: str | None, sign_with=None, **claims) -> str:
        now = int(time.time())
        c = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "user-1", "email": "membre@exemple.test", "email_verified": True,
             "nonce": nonce, "iat": now, "exp": now + 300, "name": "Membre Test"}
        c.update(claims)
        c = {k: v for k, v in c.items() if v is not None}
        code = secrets.token_urlsafe(16)
        self.codes[code] = {"claims": c, "key": sign_with or self.key}
        return code

    def issue_github(self, user_id: int = 4242, login: str = "membre", emails=None) -> str:
        code = secrets.token_urlsafe(16)
        self.github[code] = {"user": {"id": user_id, "login": login, "name": None},
                             "emails": emails if emails is not None else
                             [{"email": "membre@exemple.test", "primary": True, "verified": True}]}
        return code

    def _json(self, doc, status=200):
        return httpx.Response(status, json=doc)

    def handle(self, request: httpx.Request) -> httpx.Response:
        from joserfc import jwt
        url = str(request.url)
        self.calls.append(f"{request.method} {url}")
        if url == ISSUER + "/.well-known/openid-configuration":
            return self._json({"issuer": self.discovery_issuer, "authorization_endpoint": ISSUER + "/authorize",
                               "token_endpoint": ISSUER + "/token", "jwks_uri": ISSUER + "/jwks"})
        if url == ISSUER + "/jwks":
            return self._json({"keys": [self.key.as_dict(private=False)]})
        if url == ISSUER + "/token" and request.method == "POST":
            form = parse_qs(request.content.decode())
            hit = self.codes.pop((form.get("code") or [""])[0], None)
            if hit is None or form.get("client_id") != [CLIENT_ID] or not form.get("code_verifier"):
                return self._json({"error": "invalid_grant"}, 400)
            token = jwt.encode({"alg": "RS256", "kid": "k1"}, hit["claims"], hit["key"])
            return self._json({"access_token": "at", "token_type": "Bearer", "id_token": token})
        if url == "https://github.com/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            code = (form.get("code") or [""])[0]
            if code not in self.github:
                return self._json({"error": "bad_verification_code"})
            return self._json({"access_token": "gh-" + code, "token_type": "bearer"})
        if url.startswith("https://api.github.com/user"):
            code = request.headers.get("authorization", "").removeprefix("Bearer gh-")
            hit = self.github.get(code)
            if hit is None:
                return self._json({"message": "Bad credentials"}, 401)
            return httpx.Response(200, json=hit["emails"] if url.endswith("/emails") else hit["user"])
        preset = self._preset(request, url)
        if preset is not None:
            return preset
        return httpx.Response(404, json={"error": "not found"})

    # ---- the issuers of the presets microsoft, apple, gitlab (PRESET_ISSUERS), at their own URLs
    def issue_kid(self, nonce: str | None, kid: str, key=None, **claims) -> str:
        """Like issue(), the id_token header naming `kid` (preset issuers only; the issuer `idp` always says k1)."""
        code = self.issue(nonce, sign_with=key, **claims)
        self.codes[code]["kid"] = kid
        return code

    def _apple_client_ok(self, form: dict) -> bool:
        """The client secret of Sign in with Apple: an ES256 JWT of the developer key (§5.2)."""
        from joserfc import errors, jwt
        a = self.apple
        if not a or not form.get("client_secret"):
            return False
        try:
            tok = jwt.decode(form["client_secret"], a["key"], algorithms=["ES256"])
        except (errors.JoseError, ValueError):
            return False
        c, now = tok.claims, int(time.time())
        return (tok.header.get("kid") == a["key_id"] and c.get("iss") == a["team_id"] and c.get("sub") == a["client_id"]
                and c.get("aud") == "https://appleid.apple.com" and now - 60 <= c.get("iat", 0) <= now + 60
                and now < c.get("exp", 0) <= now + 3600)

    def _preset(self, request: httpx.Request, url: str):
        from joserfc import jwt
        for base, doc in PRESET_ISSUERS.items():
            if url == base + "/.well-known/openid-configuration":
                return self._json(doc)
            if url == doc["jwks_uri"]:
                return self._json({"keys": [k.as_dict(private=False) for k in [self.key] + self.preset_keys]})
            if url == doc["token_endpoint"] and request.method == "POST":
                form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
                self.token_forms.append({"url": url, **form})
                hit = self.codes.pop(form.get("code", ""), None)
                if hit is None or form.get("client_id") != hit["claims"].get("aud") or not form.get("code_verifier"):
                    return self._json({"error": "invalid_grant"}, 400)
                if base == APPLE_ISSUER and not self._apple_client_ok(form):
                    return self._json({"error": "invalid_client"}, 400)
                token = jwt.encode({"alg": "RS256", "kid": hit.get("kid", "k1")}, hit["claims"], hit["key"])
                return self._json({"access_token": "at", "token_type": "Bearer", "id_token": token})
        return None


# The issuers of the presets (§5.2) served by FakeIdP too. Microsoft "common" declares the {tenantid} template, as the
# real one does; GitLab is a self-hosted one (base_url).
MS_TEMPLATE = "https://login.microsoftonline.com/{tenantid}/v2.0"
MS_COMMON = "https://login.microsoftonline.com/common/v2.0"
MS_PERSONAL_TID = "9188040d-6c67-4c5b-b112-36a304b66dad"
APPLE_ISSUER = "https://appleid.apple.com"
GITLAB_BASE = "https://gitlab.example.test"
PRESET_ISSUERS = {
    MS_COMMON: {"issuer": MS_TEMPLATE,
                "authorization_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                "token_endpoint": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                "jwks_uri": "https://login.microsoftonline.com/common/discovery/v2.0/keys"},
    APPLE_ISSUER: {"issuer": APPLE_ISSUER, "authorization_endpoint": APPLE_ISSUER + "/auth/authorize",
                   "token_endpoint": APPLE_ISSUER + "/auth/token", "jwks_uri": APPLE_ISSUER + "/auth/keys"},
    GITLAB_BASE: {"issuer": GITLAB_BASE, "authorization_endpoint": GITLAB_BASE + "/oauth/authorize",
                  "token_endpoint": GITLAB_BASE + "/oauth/token", "jwks_uri": GITLAB_BASE + "/oauth/discovery/keys"},
}


# ------------------------------------------------------------------------------------------------ login helpers
def start_login(client, prefix: str = "", next: str | None = None, provider: str = PROVIDER):  # noqa: A002
    """GET auth/login/{provider}: (response, query of the authorization URL)."""
    r = client.get(f"{prefix}/auth/login/{provider}", params={"next": next} if next else None, follow_redirects=False)
    assert r.status_code == 302, r.text
    return r, {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def login(client, idp: FakeIdP | None = None, prefix: str = "", next: str | None = None, invite: str | None = None,
          member: str | None = None, **claims):
    """The whole SSO login, as a browser does it; returns the answer of the callback (303 when it worked)."""
    idp = idp or _current["kit"].idp
    if invite:
        body = {"token": invite}
        if member:
            body["member_id"] = member
        r = client.post(f"{prefix}/auth/invite/accept", json=body, headers={"Origin": ORIGIN})
        assert r.status_code == 200, r.text
    _, q = start_login(client, prefix, next)
    code = idp.issue(nonce=q["nonce"], **claims)
    return client.get(f"{prefix}/auth/callback/{PROVIDER}", params={"code": code, "state": q["state"]},
                      follow_redirects=False)


def invitation(role: str = "member", email: str | None = None, member_id: str | None = None, hours: int = 72,
               bootstrap: bool = False, path: Path | None = None) -> str:
    """A new invitation secret written directly in the database."""
    from dash import auth, userdb
    conn = userdb.connect(Path(path or dash_db()))
    try:
        with conn:
            _, secret = auth.create_invitation(conn, "owner" if bootstrap else role, "bootstrap" if bootstrap else "p1",
                                               hours, email, member_id)
    finally:
        conn.close()
    return secret


def member_token(member_id: str = "p1", expires_in_days: int | None = None, path: Path | None = None) -> str:
    from dash import auth, userdb
    ensure_owners(path)
    conn = userdb.connect(Path(path or dash_db()))
    try:
        with conn:
            _, secret = auth.create_token(conn, member_id, "test", expires_in_days)
    finally:
        conn.close()
    return secret


def basic(login_name: str = "membre") -> str:
    return "Basic " + base64.b64encode(f"{login_name}:x".encode()).decode()


def sql(query: str, args=(), path: Path | None = None):
    conn = sqlite3.connect(str(path or dash_db()))
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            return conn.execute(query, args).fetchall()
    finally:
        conn.close()
