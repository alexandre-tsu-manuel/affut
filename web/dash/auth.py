"""Authentication and authorisation of the dashboard (docs/ARCHITECTURE.md §3, §12).

Who is calling: `resolve(request)` gives an Actor, from (in this order) an `Authorization: Bearer` token (member API
token `afm_…` or the service token `afs_…`), the session cookie, or the basic access of the transition (nginx checked
the password and adds a secret header). Nothing else is an identity: the `profile` field of a request body only has
to agree with the actor (`own_profile`).

What may call a route: `POLICY[(method, path)]`, checked by the app-wide dependency `enforce` before the route runs.
A route missing from POLICY is refused (403); `test_every_route_has_policy` keeps the table complete.

The sessions come from the SSO login (dash/oidc.py): `auth/login/{provider}` then `auth/callback/{provider}`. A first
login needs an invitation (`invitations`); the first owner comes from the bootstrap invitation written in the log at
start-up, or printed by `python -m dash.auth bootstrap-token`.

Only hashes of the session ids, invitation and API tokens are stored. Cookies are signed with deploy.secret_key().
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import Headers

from . import adapter, oidc, userdb  # adapter first: it puts the backend (appart) on sys.path
from . import lang as lang_mod
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from appart import deploy as deploy_mod  # noqa: E402

log = logging.getLogger("affut.auth")

ROLE_RANK = {"viewer": 0, "member": 1, "owner": 2}
RESERVED_IDS = ("claude", "service", "cli", "bootstrap", "seed", "migration", "unknown")
MEMBER_ID = re.compile(r"^(p[12]|m_[a-hjkmnp-z2-9]{10})$")
ALPHABET = userdb.CODE_ALPHABET
SESSION_TOUCH_SECONDS = 300
TOKEN_TOUCH_SECONDS = 60
TRANSIENT_SECONDS = 600
LEGACY_TOUCH_SECONDS = 60
MAX_TOKENS_PER_MEMBER = 20
UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
AUTH_LIMIT, INVITE_LIMIT, TOKEN_FAIL_LIMIT = 20, 10, 20          # per minute and per client address
TRANSIENT_COOKIE = "affut_oidc"
LEGACY_HEADER = "x-affut-legacy-secret"
STATIC_AUTH = Path(__file__).resolve().parent.parent / "static" / "auth"
CAPTURE_PREFIX = "/api/capture"

# Content-Security-Policy of every HTML answer (§12.1 threat 14). Hosts: MapLibre and its style (cdnjs), the map tiles,
# Google Fonts (only while `[server] remote_fonts` is true, the default). blob: for the MapLibre workers and images.
# Styles keep 'unsafe-inline': the page sets style attributes from its scripts (once they no longer do, this word can go).
CSP_SCRIPT_HOSTS = ("https://cdnjs.cloudflare.com",)
CSP_CONNECT_HOSTS = ("https://tiles.openfreemap.org",)
FONT_CSS_HOST, FONT_FILE_HOST = "https://fonts.googleapis.com", "https://fonts.gstatic.com"


def remote_fonts() -> bool:
    """`[server] remote_fonts` of affut.toml: whether the pages load their two typefaces from Google Fonts (a
    third-party request on every visit) or use the system fonts. A configuration problem keeps the default (true): it
    is reported elsewhere, and the pages stay as they look."""
    try:
        return deploy_mod.get().raw.get("server", {}).get("remote_fonts", True) is not False
    except Exception:  # noqa: BLE001
        return True


def _csp(script_hashes: tuple[str, ...] = (), fonts: bool | None = None) -> str:
    fonts = remote_fonts() if fonts is None else fonts
    scripts = " ".join(("'self'",) + CSP_SCRIPT_HOSTS + tuple(f"'sha256-{h}'" for h in script_hashes))
    styles = " ".join(("'self'", "'unsafe-inline'") + ((FONT_CSS_HOST,) if fonts else ()) + CSP_SCRIPT_HOSTS)
    font_src = " ".join(("'self'",) + ((FONT_FILE_HOST,) if fonts else ()))
    return ("default-src 'self'; "
            f"script-src {scripts}; "
            f"style-src {styles}; "
            f"font-src {font_src}; "
            "img-src 'self' data: blob: https:; "
            f"connect-src 'self' {' '.join(CSP_CONNECT_HOSTS)}; "
            "worker-src 'self' blob:; child-src blob:; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


_FONT_LINK = re.compile(r'[ \t]*<link\b[^>]*\bhref="https://fonts\.(?:googleapis|gstatic)\.com[^"]*"[^>]*>[ \t]*\n?', re.I)


def csp() -> str:
    """The policy of an HTML answer without inline script, for the current configuration."""
    return _csp()


def fonts_html(html: str) -> str:
    """`html` as served: with `[server] remote_fonts = false`, without its <link>s to Google Fonts (the CSS then falls
    back to the system font stacks of tokens.css). Constant files of static/ only, never request data."""
    return html if remote_fonts() else _FONT_LINK.sub("", html)


# ================================================================================================ actor
@dataclass(frozen=True)
class Actor:
    kind: str                 # "member" | "service" | "legacy"
    via: str                  # "session" | "token" | "service" | "basic"
    member_id: str | None     # None for the service, and for a basic access without a matching member
    role: str | None          # role of the member; None for the service
    scopes: frozenset         # token: its scopes; session: {"*"}; service: {"service"}; basic: {"capture"}
    token_id: str | None
    login: str | None         # basic login, transition only


class AuthError(Exception):
    """An answer of the authorisation layer: 401, 403 (or 429), JSON body, optional headers."""

    def __init__(self, status: int, body: dict, headers: dict | None = None):
        super().__init__(body.get("detail"))
        self.status, self.body, self.headers = status, body, headers or {}


class AuthRedirect(Exception):
    def __init__(self, url: str):
        super().__init__(url)
        self.url = url


def unauthorized() -> AuthError:
    return AuthError(401, {"detail": "auth_required", "login": "auth/login"})


def forbidden(need: str) -> AuthError:
    return AuthError(403, {"detail": "forbidden", "need": need})


# ================================================================================================ small helpers
def _d() -> deploy_mod.Deploy:
    return deploy_mod.get()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(message: str) -> str:
    return _b64(hmac.new(_d().secret_key(), message.encode("utf-8"), hashlib.sha256).digest())


def rand_id(prefix: str, n: int) -> str:
    return prefix + "".join(secrets.choice(ALPHABET) for _ in range(n))


def _db() -> sqlite3.Connection:
    return userdb.connect(adapter.dash_db_path())


def _https() -> bool:
    return _d().public_url.startswith("https://")


def session_cookie_name() -> str:
    return "__Secure-affut_session" if _https() else "affut_session"


def route_path(scope) -> str:
    """Path inside the application (the reverse proxy, or a Mount in the tests, removed the prefix)."""
    path, root = scope.get("path", ""), scope.get("root_path", "")
    return path[len(root):] if root and path.startswith(root) else path


def _ip(text: str):
    """An address of X-Forwarded-For or of the connection, port and brackets removed; None when malformed."""
    t = text.strip()
    if t.startswith("["):                                     # [::1]:443
        t = t[1:].split("]", 1)[0]
    elif t.count(":") == 1:                                   # 192.0.2.1:443
        t = t.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(t)
    except ValueError:
        return None
    return ip.ipv4_mapped or ip if ip.version == 6 else ip


def trusted_networks() -> tuple:
    """server.trusted_proxies of affut.toml as networks (an address, or a CIDR block); a bad entry is skipped."""
    raw = tuple(str(v) for v in (_d().raw["server"].get("trusted_proxies") or ()))
    cached = _TRUSTED.get("v")
    if cached and cached[0] == raw:
        return cached[1]
    nets = []
    for v in raw:
        try:
            nets.append(ipaddress.ip_network(v.strip(), strict=False))
        except ValueError:
            log.warning("server.trusted_proxies: %r is not an address nor a network, ignored", v)
    _TRUSTED["v"] = (raw, tuple(nets))
    return _TRUSTED["v"][1]


_TRUSTED: dict = {}


def _is_trusted(ip, nets) -> bool:
    return ip is not None and any(ip.version == n.version and ip in n for n in nets)


def client_addr(scope) -> str:
    """Address of the client, for the rate limits and the logs (§3.5, §12.1 #10). X-Forwarded-For is read ONLY when the
    connection comes from server.trusted_proxies: its hops are walked from the right, and the first one that is not
    a trusted proxy is the client. A direct client that forges the header keeps its own connection address. The
    launchers start uvicorn with --no-proxy-headers so that this is the only place where the header is read."""
    c = scope.get("client")
    if not c or not c[0]:
        return "unknown"
    peer = c[0]
    nets = trusted_networks()
    if not _is_trusted(_ip(peer), nets):
        return peer
    hops = [h for k, v in scope.get("headers") or () if k.lower() == b"x-forwarded-for"
            for h in v.decode("latin-1").split(",") if h.strip()]
    for hop in reversed(hops):
        ip = _ip(hop)
        if ip is None:                                        # malformed: nothing further left can be believed
            return peer
        if not _is_trusted(ip, nets):
            return str(ip)
    return peer                                               # only proxies, or no header: the proxy itself


# ================================================================================================ configuration
def providers() -> dict:
    return _d().raw["auth"].get("providers") or {}


def configured() -> bool:
    return bool(providers())


def demo_requested() -> bool:
    d = _d()
    mode = d.env.get("AFFUT_AUTH_MODE") or d.raw["auth"].get("mode")
    return str(mode or "").lower() == "none"


def demo() -> bool:
    """Demo mode: no login at all, every visitor is the first owner. Only asked explicitly (AFFUT_AUTH_MODE=none)
    and only when both public_url and the listening address (server.host) are localhost ones."""
    d = _d()
    host = str(d.raw["server"].get("host") or "").strip("[]").lower()
    return demo_requested() and deploy_mod._is_local(d.public_url) and host in deploy_mod.LOCAL_HOSTS


def provider_list() -> list[dict]:
    d = _d()
    out = []
    for key in providers():
        p = d.provider(key)
        out.append({"id": key, "label": str(p.get("label") or key)})
    return out


# ================================================================================================ rate limits
class Limiter:
    """Sliding window per (bucket, address), in memory (one web process, §13)."""

    def __init__(self):
        self._hits: dict[tuple[str, str], deque] = {}
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def _window(self, key, now: float, window: float) -> deque:
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] >= window:
            q.popleft()
        return q

    def hit(self, bucket: str, addr: str, limit: int, window: float = 60.0) -> bool:
        """Records one hit; False when the limit was already reached (the hit is then not recorded)."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 20000:                     # never grows without bound
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] >= window]:
                    del self._hits[k]
            q = self._window((bucket, addr), now, window)
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def over(self, bucket: str, addr: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self._lock:
            return len(self._window((bucket, addr), now, window)) >= limit


limiter = Limiter()


# ================================================================================================ members
def member_row(conn, member_id: str | None):
    if not member_id:
        return None
    return conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()


def _next_color(conn) -> int:
    used = {r[0] for r in conn.execute("SELECT color FROM members WHERE disabled_at IS NULL")}
    free = [c for c in range(8) if c not in used]
    return free[0] if free else conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] % 8


def create_member(conn, name: str, role: str, email: str | None = None, now: datetime | None = None,
                  member_id: str | None = None) -> str:
    """A new member (in the caller's transaction). Returns its id."""
    if role not in ROLE_RANK:
        raise ValueError(role)
    t = iso(now or _now())
    mid = member_id
    while mid is None or member_row(conn, mid) is not None:
        mid = rand_id("m_", 10)
    if not MEMBER_ID.match(mid) or mid in RESERVED_IDS:
        raise ValueError(mid)
    conn.execute("INSERT INTO members(id, display_name, role, color, email, created_at, updated_at, disabled_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)", (mid, (name or "Membre")[:40], role, _next_color(conn), email, t, t))
    return mid


def active_owner_with_identity(conn) -> bool:
    return conn.execute("SELECT 1 FROM members m WHERE m.role = 'owner' AND m.disabled_at IS NULL AND EXISTS "
                        "(SELECT 1 FROM identities i WHERE i.member_id = m.id)").fetchone() is not None


def claimable(conn) -> list[dict]:
    """Active members without any identity (p1, p2 after the migration): what a bootstrap login may claim."""
    return [{"id": r["id"], "name": r["display_name"]} for r in conn.execute(
        "SELECT * FROM members m WHERE m.disabled_at IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM identities i WHERE i.member_id = m.id) ORDER BY created_at, id")]


# ================================================================================================ cookies
def session_cookie_value(sid: str) -> str:
    return f"v1.{sid}.{_mac('session|' + sid)}"


def parse_session_cookie(value: str | None) -> str | None:
    if not value or len(value) > 200:
        return None
    parts = value.split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1]:
        return None
    if not hmac.compare_digest(parts[2], _mac("session|" + parts[1])):
        return None
    return parts[1]


def transient_value(data: dict) -> str:
    body = _b64(json.dumps(data, separators=(",", ":")).encode("utf-8"))
    return f"v1.{body}.{_mac('oidc|' + body)}"


def parse_transient(value: str | None) -> dict | None:
    """The transient cookie of a login in progress, when its signature is good and it has not expired."""
    if not value or len(value) > 4000:
        return None
    parts = value.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return None
    if not hmac.compare_digest(parts[2], _mac("oidc|" + parts[1])):
        return None
    try:
        data = json.loads(_unb64(parts[1]).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("t"), (int, float)) or data["t"] < time.time():
        return None
    return data


def set_transient(response: Response, data: dict, form_post: bool = False) -> None:
    d = _d()
    response.set_cookie(TRANSIENT_COOKIE, transient_value(data), max_age=TRANSIENT_SECONDS, path=d.prefix + "auth/",
                        secure=_https(), httponly=True, samesite="none" if form_post and _https() else "lax")


def clear_transient(response: Response) -> None:
    response.delete_cookie(TRANSIENT_COOKIE, path=_d().prefix + "auth/", secure=_https(), httponly=True)


def set_session_cookie(response: Response, sid: str) -> None:
    d = _d()
    response.set_cookie(session_cookie_name(), session_cookie_value(sid), max_age=int(d.raw["auth"]["session_days"]) * 86400,
                        path=d.prefix, secure=_https(), httponly=True, samesite="lax")


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(session_cookie_name(), path=_d().prefix, secure=_https(), httponly=True, samesite="lax")


# ================================================================================================ sessions
def create_session(conn, member_id: str, provider: str, user_agent: str | None = None,
                   now: datetime | None = None) -> str:
    """A new session (in the caller's transaction). Returns the session id: only its hash is stored."""
    d, t = _d(), now or _now()
    sid = secrets.token_urlsafe(32)
    public = rand_id("ses_", 8)
    while conn.execute("SELECT 1 FROM sessions WHERE public_id = ?", (public,)).fetchone():
        public = rand_id("ses_", 8)
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (iso(t),))
    conn.execute("INSERT INTO sessions(id_hash, public_id, member_id, provider, created_at, last_seen_at, expires_at, "
                 "user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (sha256(sid), public, member_id, provider, iso(t), iso(t),
                  iso(t + timedelta(days=int(d.raw["auth"]["session_days"]))), (user_agent or "")[:200] or None))
    return sid


def _session(sid: str):
    """(Actor, session row) of a valid session, else None. Expired or idle sessions are deleted."""
    d, now = _d(), _now()
    idle = timedelta(days=int(d.raw["auth"]["session_idle_days"]))
    conn = _db()
    try:
        r = conn.execute("SELECT s.*, m.role AS m_role, m.disabled_at AS m_disabled FROM sessions s "
                         "JOIN members m ON m.id = s.member_id WHERE s.id_hash = ?", (sha256(sid),)).fetchone()
        if r is None:
            return None
        expires, seen = parse_iso(r["expires_at"]), parse_iso(r["last_seen_at"])
        if expires is None or seen is None or expires <= now or seen + idle <= now or r["m_disabled"]:
            with conn:
                conn.execute("DELETE FROM sessions WHERE id_hash = ?", (r["id_hash"],))
            return None
        if (now - seen).total_seconds() >= SESSION_TOUCH_SECONDS:
            with conn:
                conn.execute("UPDATE sessions SET last_seen_at = ? WHERE id_hash = ?", (iso(now), r["id_hash"]))
        actor = Actor("member", "session", r["member_id"], r["m_role"], frozenset({"*"}), None, None)
        return actor, {"provider": r["provider"], "public_id": r["public_id"]}
    finally:
        conn.close()


# ================================================================================================ API tokens
def new_token_secret() -> str:
    return "afm_" + secrets.token_urlsafe(32)


def create_token(conn, member_id: str, label: str, expires_in_days: int | None = None,
                 now: datetime | None = None) -> tuple[dict, str]:
    t = now or _now()
    secret = new_token_secret()
    tid = rand_id("tok_", 8)
    while conn.execute("SELECT 1 FROM api_tokens WHERE id = ?", (tid,)).fetchone():
        tid = rand_id("tok_", 8)
    expires = iso(t + timedelta(days=expires_in_days)) if expires_in_days else None
    conn.execute("INSERT INTO api_tokens(id, token_hash, prefix, member_id, label, scopes, created_at, last_used_at, "
                 "expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL)",
                 (tid, sha256(secret), secret[:12], member_id, label, json.dumps(["capture"]), iso(t), expires))
    return token_public(conn.execute("SELECT * FROM api_tokens WHERE id = ?", (tid,)).fetchone()), secret


def token_public(r) -> dict:
    return {"id": r["id"], "member_id": r["member_id"], "label": r["label"], "prefix": r["prefix"],
            "scopes": json.loads(r["scopes"]), "created_at": r["created_at"], "last_used_at": r["last_used_at"],
            "expires_at": r["expires_at"], "revoked_at": r["revoked_at"]}


def _token(secret: str):
    """(Actor, token row) of a valid member token, else None."""
    if not re.fullmatch(r"afm_[A-Za-z0-9_-]{43}", secret):
        return None
    now = _now()
    conn = _db()
    try:
        r = conn.execute("SELECT t.*, m.role AS m_role, m.disabled_at AS m_disabled FROM api_tokens t "
                         "JOIN members m ON m.id = t.member_id WHERE t.token_hash = ?", (sha256(secret),)).fetchone()
        if r is None or r["revoked_at"] or r["m_disabled"] or ROLE_RANK.get(r["m_role"], -1) < ROLE_RANK["member"]:
            return None
        exp = parse_iso(r["expires_at"])
        if r["expires_at"] and (exp is None or exp <= now):
            return None
        used = parse_iso(r["last_used_at"])
        if used is None or (now - used).total_seconds() >= TOKEN_TOUCH_SECONDS:
            with conn:
                conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (iso(now), r["id"]))
        try:
            scopes = frozenset(s for s in json.loads(r["scopes"]) if isinstance(s, str))
        except ValueError:
            scopes = frozenset()
        actor = Actor("member", "token", r["member_id"], r["m_role"], scopes, r["id"], None)
        return actor, {"id": r["id"], "label": r["label"], "scopes": sorted(scopes)}
    finally:
        conn.close()


def _service(secret: str) -> Actor | None:
    if not secret.startswith("afs_"):
        return None
    expected = _d().service_token()
    if expected and hmac.compare_digest(secret.encode("utf-8"), expected.encode("utf-8")):
        return Actor("service", "service", None, None, frozenset({"service"}), None, None)
    return None


# ================================================================================================ basic access (transition)
def basic_login(headers) -> str | None:
    h = headers.get("authorization", "")
    if not h[:6].lower() == "basic ":
        return None
    try:
        login = base64.b64decode(h[6:].strip(), validate=True).decode("utf-8", "replace").split(":", 1)[0]
    except (binascii.Error, ValueError):
        return None
    login = "".join(c for c in login if c.isprintable())[:64]
    return login or None


def legacy_ok(scope, headers) -> bool:
    """The four conditions of §3.7: mode on, proxy secret equal, path under api/capture, a Basic header."""
    d = _d()
    if not d.raw["auth"]["legacy_basic"].get("enabled"):
        return False
    expected = d.secret("AFFUT_LEGACY_PROXY_SECRET")
    got = headers.get(LEGACY_HEADER, "")
    if not expected or not got or not hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8")):
        return False
    path = route_path(scope)
    if not (path == CAPTURE_PREFIX or path.startswith(CAPTURE_PREFIX + "/")):
        return False
    return basic_login(headers) is not None


_legacy_touched = [-math.inf]       # never: time.monotonic() counts from boot, it can be under LEGACY_TOUCH_SECONDS


def _legacy(request: Request) -> Actor | None:
    if not legacy_ok(request.scope, request.headers):
        return None
    login = basic_login(request.headers)
    mapped = _d().raw["auth"]["legacy_basic"].get("logins", {}).get(login)
    conn = _db()
    try:
        r = member_row(conn, mapped)
        member = r["id"] if r is not None and not r["disabled_at"] else None
        role = r["role"] if member else None
        if time.monotonic() - _legacy_touched[0] >= LEGACY_TOUCH_SECONDS:
            _legacy_touched[0] = time.monotonic()
            with conn:
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('legacy_basic_last_used', ?)", (iso(_now()),))
    finally:
        conn.close()
    return Actor("legacy", "basic", member, role, frozenset({"capture"}), None, login)


# ================================================================================================ demo mode
def _demo_actor() -> Actor:
    conn = _db()
    try:
        r = conn.execute("SELECT * FROM members WHERE role = 'owner' AND disabled_at IS NULL "
                         "ORDER BY created_at, id LIMIT 1").fetchone()
        if r is None:
            conn.execute("BEGIN IMMEDIATE")
            try:
                r = conn.execute("SELECT * FROM members WHERE role = 'owner' AND disabled_at IS NULL "
                                 "ORDER BY created_at, id LIMIT 1").fetchone()
                mid = r["id"] if r is not None else create_member(conn, "Démo", "owner")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        else:
            mid = r["id"]
    finally:
        conn.close()
    return Actor("member", "session", mid, "owner", frozenset({"*"}), None, None)


# ================================================================================================ resolution
_NONE = object()


def resolve(request: Request) -> Actor | None:
    """The actor of the request (cached on it). Raises 401 for a bad Bearer token, 429 after too many."""
    st = request.state
    cached = getattr(st, "affut_actor", _NONE)
    if cached is not _NONE:
        return cached
    actor, info = None, {}
    h = request.headers.get("authorization", "")
    if h[:7].lower() == "bearer ":
        addr = client_addr(request.scope)
        if limiter.over("token", addr, TOKEN_FAIL_LIMIT):
            raise AuthError(429, {"detail": "rate_limited"}, {"Retry-After": "60"})
        secret = h[7:].strip()
        actor = _service(secret)
        if actor is None:
            hit = _token(secret)
            if hit is None:
                limiter.hit("token", addr, TOKEN_FAIL_LIMIT)
                raise AuthError(401, {"detail": "invalid_token", "login": "auth/login"},
                                {"WWW-Authenticate": 'Bearer error="invalid_token"'})
            actor, info = hit[0], {"token": hit[1]}
    else:
        sid = parse_session_cookie(request.cookies.get(session_cookie_name()))
        hit = _session(sid) if sid else None
        if hit is not None:
            actor, info = hit[0], {"session": hit[1]}
        else:
            actor = _legacy(request)
            if actor is None and demo():
                actor, info = _demo_actor(), {"session": {"provider": "demo", "public_id": None}}
    st.affut_actor = actor
    st.affut_info = info
    return actor


def actor_info(request: Request) -> dict:
    return getattr(request.state, "affut_info", {}) or {}


# ================================================================================================ policies
P_PUBLIC, P_VIEWER, P_MEMBER, P_SELF, P_AUTHOR, P_OWNER = "public", "viewer", "member", "self", "author", "owner"
P_SERVICE, P_CAPTURE, P_CAPTURE_READ = "service", "capture", "capture-read"
P_VIEWER_TOKEN = "viewer+token"          # GET api/me, GET api/household/members: also a token of scope capture
P_VIEWER_SERVICE = "viewer+service"      # GET api/answer-notes: also the service token
P_PAGE = "viewer-page"                   # GET a/{code}: without a session, a redirection to the login page

_V = P_VIEWER
POLICY: dict[tuple[str, str], str] = {
    # public
    ("GET", "/"): P_PUBLIC, ("GET", "/marque"): P_PUBLIC, ("GET", "/marque/"): P_PUBLIC,
    ("GET", "/ext"): P_PUBLIC, ("GET", "/ext/"): P_PUBLIC, ("GET", "/static/ext/index.html"): P_PUBLIC, ("GET", "/healthz"): P_PUBLIC,
    ("GET", "/auth/login"): P_PUBLIC, ("GET", "/auth/providers"): P_PUBLIC, ("GET", "/auth/login/{}"): P_PUBLIC,
    ("GET", "/auth/callback/{}"): P_PUBLIC, ("POST", "/auth/callback/{}"): P_PUBLIC,
    ("POST", "/auth/logout"): P_PUBLIC,                      # the route itself requires a session
    ("GET", "/auth/invite"): P_PUBLIC, ("POST", "/auth/invite/accept"): P_PUBLIC, ("GET", "/auth/bootstrap"): P_PUBLIC,
    # viewer: every GET api/* not listed elsewhere
    ("GET", "/api/listings"): _V, ("GET", "/api/listing"): _V, ("GET", "/api/search"): _V, ("GET", "/api/market"): _V,
    ("GET", "/api/reference"): _V, ("GET", "/api/bus-lines"): _V, ("GET", "/api/geo/{}"): _V,
    ("GET", "/api/settings"): _V, ("GET", "/api/formula"): _V, ("GET", "/api/state"): _V,
    ("GET", "/api/status-history"): _V, ("GET", "/api/contact"): _V, ("GET", "/api/profiles"): _V,
    ("GET", "/api/answers"): _V, ("GET", "/api/duels"): _V, ("GET", "/api/household"): _V,
    ("GET", "/api/dups/cases"): _V, ("GET", "/api/dups/sides"): _V, ("GET", "/api/dups/thumb/{}/{}"): _V,
    ("GET", "/api/dups/count"): _V, ("GET", "/api/capture/photo/{}/{}/{}"): _V,
    ("GET", "/api/answer-notes"): P_VIEWER_SERVICE,
    ("GET", "/api/me"): P_VIEWER_TOKEN, ("GET", "/api/household/members"): P_VIEWER_TOKEN,
    ("GET", "/a/{}"): P_PAGE,
    # member
    ("PUT", "/api/state"): P_MEMBER, ("PUT", "/api/favourite"): P_MEMBER, ("PUT", "/api/contact/rating"): P_MEMBER,
    ("POST", "/api/notes"): P_MEMBER, ("POST", "/api/dups/decisions"): P_MEMBER, ("POST", "/api/dups/separate"): P_MEMBER,
    ("PUT", "/api/dups/decisions/{}"): P_MEMBER, ("DELETE", "/api/dups/decisions/{}"): P_MEMBER,
    ("PATCH", "/api/household/members/{}"): P_MEMBER,        # §4.2: own name and colour; role, disabled: owner
    # self
    ("PUT", "/api/formula"): P_SELF, ("PUT", "/api/answers"): P_SELF, ("POST", "/api/duels"): P_SELF,
    ("PUT", "/api/duels/{}/reason"): P_SELF, ("DELETE", "/api/duels/{}"): P_SELF,
    ("POST", "/api/answer-notes"): P_SELF, ("PUT", "/api/answer-notes/{}/decisions"): P_SELF,
    ("DELETE", "/api/answer-notes/{}"): P_SELF,
    ("GET", "/api/me/tokens"): P_SELF, ("POST", "/api/me/tokens"): P_SELF, ("DELETE", "/api/me/tokens/{}"): P_SELF,
    # author
    ("DELETE", "/api/notes/{}"): P_AUTHOR, ("PUT", "/api/profiles/{}"): P_AUTHOR,
    # owner (the settings routes are in dash/settings_api.py)
    ("PUT", "/api/settings"): P_OWNER,
    ("GET", "/api/household/settings"): P_OWNER, ("PUT", "/api/household/settings"): P_OWNER,
    ("POST", "/api/household/destinations"): P_OWNER, ("PUT", "/api/household/destinations/{}"): P_OWNER,
    ("DELETE", "/api/household/destinations/{}"): P_OWNER, ("GET", "/api/household/jobs"): P_OWNER,
    ("GET", "/api/household/status"): P_OWNER, ("GET", "/api/household/places"): P_OWNER,     # Réglages page
    ("GET", "/api/household/invitations"): P_OWNER, ("POST", "/api/household/invitations"): P_OWNER,
    ("DELETE", "/api/household/invitations/{}"): P_OWNER,
    ("GET", "/api/household/tokens"): P_OWNER, ("DELETE", "/api/household/tokens/{}"): P_OWNER,
    # custom criteria (dash/criteria_api.py; docs/ARCHITECTURE.md §8.9): reading is for every member
    ("GET", "/api/household/criteria/custom"): _V, ("POST", "/api/household/criteria/custom"): P_OWNER,
    ("PUT", "/api/household/criteria/custom/{}"): P_OWNER, ("DELETE", "/api/household/criteria/custom/{}"): P_OWNER,
    ("POST", "/api/household/criteria/custom/test"): P_OWNER, ("GET", "/api/household/criteria/custom/test"): P_OWNER,
    # the conversation with the assistant (dash/assistant_api.py; docs/ARCHITECTURE.md §14): owners only, never a token
    ("GET", "/api/assistant"): P_OWNER, ("POST", "/api/assistant/messages"): P_OWNER,
    ("POST", "/api/assistant/messages/{}/cancel"): P_OWNER, ("PUT", "/api/assistant/enabled"): P_OWNER,
    # service
    ("GET", "/api/duel-reasons"): P_SERVICE, ("PUT", "/api/duels/{}/mapping"): P_SERVICE,
    ("PUT", "/api/answer-notes/{}/result"): P_SERVICE,
    # capture
    ("POST", "/api/capture"): P_CAPTURE, ("POST", "/api/capture/event"): P_CAPTURE,
    ("POST", "/api/capture/walk"): P_CAPTURE, ("POST", "/api/capture/walk-start"): P_CAPTURE,
    ("POST", "/api/capture/gone"): P_CAPTURE, ("POST", "/api/capture/photos/known"): P_CAPTURE,
    ("POST", "/api/capture/photo"): P_CAPTURE,
    ("GET", "/api/capture/status"): P_CAPTURE_READ, ("GET", "/api/capture/todo"): P_CAPTURE_READ,
    ("GET", "/api/capture/walks"): P_CAPTURE_READ, ("GET", "/api/capture/config"): P_CAPTURE_READ,
    ("GET", "/api/capture/consents"): P_OWNER,              # the members' autopilot declarations (§11)
}
NEED = {P_VIEWER: "viewer", P_VIEWER_TOKEN: "viewer", P_VIEWER_SERVICE: "viewer", P_PAGE: "viewer",
        P_MEMBER: "member", P_SELF: "member", P_AUTHOR: "member", P_OWNER: "owner", P_SERVICE: "service",
        P_CAPTURE: "capture", P_CAPTURE_READ: "capture"}


def norm_path(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


def policy_for(method: str, path: str | None) -> str | None:
    if path is None:
        return None
    return POLICY.get((method.upper(), norm_path(path)))


def allowed(policy: str, actor: Actor | None) -> bool:
    if policy == P_PUBLIC:
        return True
    if actor is None:
        return False
    session = actor.kind == "member" and actor.via == "session"
    rank = ROLE_RANK.get(actor.role or "", -1) if session else -1
    token_capture = actor.via == "token" and "capture" in actor.scopes and ROLE_RANK.get(actor.role or "", -1) >= 1
    if policy in (P_VIEWER, P_PAGE):
        return session
    if policy == P_VIEWER_TOKEN:
        return session or token_capture
    if policy == P_VIEWER_SERVICE:
        return session or actor.kind == "service"
    if policy in (P_MEMBER, P_SELF, P_AUTHOR):
        return rank >= ROLE_RANK["member"]
    if policy == P_OWNER:
        return rank >= ROLE_RANK["owner"]
    if policy == P_SERVICE:
        return actor.kind == "service" or rank >= ROLE_RANK["owner"]
    if policy == P_CAPTURE:
        return rank >= ROLE_RANK["member"] or token_capture or actor.kind == "legacy"
    if policy == P_CAPTURE_READ:
        return session or token_capture or actor.kind == "legacy"
    return False


def check(policy: str, actor: Actor | None) -> None:
    if allowed(policy, actor):
        return
    if actor is None:
        raise unauthorized()
    raise forbidden(NEED.get(policy, policy))


def enforce(request: Request) -> None:
    """App-wide dependency: the policy of the matched route, before the route runs. Fails closed."""
    route = request.scope.get("route")
    policy = policy_for(request.method, getattr(route, "path", None))
    if policy is None:
        log.error("route without policy: %s %s", request.method, getattr(route, "path", "?"))
        raise forbidden("policy")
    if policy == P_PUBLIC:
        return
    actor = resolve(request)
    if policy == P_PAGE and actor is None:
        code = request.path_params.get("code", "")
        ok = isinstance(code, str) and code.isalnum() and len(code) <= 16
        raise AuthRedirect("../auth/login" + (f"?next={quote('a/' + code.lower(), safe='')}" if ok else ""))
    check(policy, actor)


# ---- dependencies of the routes (§3.4)
def current_actor(request: Request) -> Actor:
    actor = resolve(request)
    if actor is None:
        raise unauthorized()
    return actor


def optional_actor(request: Request) -> Actor | None:
    return resolve(request)


def current_member(request: Request) -> Actor:
    actor = current_actor(request)
    if actor.kind != "member" or not actor.member_id:
        raise forbidden("member")
    return actor


def require_role(role: str):
    def dep(request: Request) -> Actor:
        actor = current_actor(request)
        if not (actor.kind == "member" and actor.via == "session" and ROLE_RANK.get(actor.role or "", -1) >= ROLE_RANK[role]):
            raise forbidden(role)
        return actor
    dep.__name__ = f"require_role_{role}"
    return dep


def require_scope(scope: str):
    policy = {"capture": P_CAPTURE, "capture-read": P_CAPTURE_READ, "service": P_SERVICE}[scope]

    def dep(request: Request) -> Actor:
        actor = current_actor(request)
        check(policy, actor)
        return actor
    dep.__name__ = f"require_scope_{scope}"
    return dep


def require_self_or_owner(member_id: str | None, actor: Actor) -> None:
    if actor.member_id and member_id == actor.member_id:
        return
    if actor.kind == "member" and actor.via == "session" and actor.role == "owner":
        return
    raise forbidden("owner")


def own_profile(actor: Actor, profile: str | None) -> str:
    """The member a write is made for: always the actor. `profile` of the body may only repeat it (absent or equal);
    an id that is no member at all: 422 (as before); another member: 403 profile_mismatch."""
    if profile is None or profile == actor.member_id:
        if not actor.member_id:
            raise forbidden("member")
        return actor.member_id
    if profile not in userdb.all_member_ids(adapter.dash_db_path()):
        from fastapi import HTTPException
        raise HTTPException(422, Bi(f"profil inconnu: {profile}", f"unknown profile: {profile}"))
    raise AuthError(403, {"detail": "profile_mismatch"})


# ============================================================================================= next (§12.1 threat 1)
_SCHEME = re.compile(r"^\s*[a-z][a-z0-9+.\-]*:", re.I)


def _next_shape_ok(value: str) -> bool:
    return not (value[:1] in ("/", "\\") or "://" in value or "\\" in value or ".." in value or _SCHEME.match(value)
                or any(ord(c) < 0x20 or 0x7f <= ord(c) <= 0x9f for c in value))


def safe_next(value: str | None) -> str:
    """A relative reference under public_url, else "./". Checked as given and once percent-decoded (an encoded
    scheme, slash, dot or backslash is refused like a plain one)."""
    if not value or not isinstance(value, str) or len(value) > 512:
        return "./"
    if not _next_shape_ok(value) or not _next_shape_ok(unquote(value)):
        return "./"
    low = value.lower()
    if "%2e" in low or "%2f" in low or "%5c" in low or "%25" in low:
        return "./"
    base = _d().public_url
    if not urljoin(base, value).startswith(base):
        return "./"
    return value


# ================================================================================================ invitations
def new_invitation_secret() -> str:
    return "afi_" + secrets.token_urlsafe(32)


def create_invitation(conn, role: str, created_by: str, ttl_hours: int, email: str | None = None,
                      member_id: str | None = None, now: datetime | None = None) -> tuple[dict, str]:
    t = now or _now()
    secret = new_invitation_secret()
    iid = rand_id("inv_", 8)
    while conn.execute("SELECT 1 FROM invitations WHERE id = ?", (iid,)).fetchone():
        iid = rand_id("inv_", 8)
    conn.execute("INSERT INTO invitations(id, token_hash, role, email, member_id, created_by, created_at, expires_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (iid, sha256(secret), role, email, member_id, created_by, iso(t), iso(t + timedelta(hours=ttl_hours))))
    return invitation_public(conn.execute("SELECT * FROM invitations WHERE id = ?", (iid,)).fetchone(), t), secret


def invitation_state(r, now: datetime | None = None) -> str:
    now = now or _now()
    if r["used_at"]:
        return "used"
    if r["revoked_at"]:
        return "revoked"
    exp = parse_iso(r["expires_at"])
    return "expired" if exp is None or exp <= now else "pending"


def invitation_public(r, now: datetime | None = None) -> dict:
    out = {k: r[k] for k in ("id", "role", "email", "member_id", "created_by", "created_at", "expires_at", "used_at",
                             "used_by", "revoked_at")}
    out["state"] = invitation_state(r, now)
    return out


def invitation_url(secret: str, bootstrap: bool = False) -> str:
    return f"{_d().public_url}auth/{'bootstrap' if bootstrap else 'invite'}#t={secret}"


def new_bootstrap(conn, revoke: bool = False) -> str:
    """A new bootstrap invitation (role owner); revoke=True first revokes the pending ones. Returns its URL."""
    d, now = _d(), _now()
    if revoke:
        conn.execute("UPDATE invitations SET revoked_at = ? WHERE created_by = 'bootstrap' AND used_at IS NULL "
                     "AND revoked_at IS NULL", (iso(now),))
    _, secret = create_invitation(conn, "owner", "bootstrap", int(d.raw["auth"]["bootstrap_ttl_hours"]), now=now)
    return invitation_url(secret, bootstrap=True)


def ensure_bootstrap() -> str | None:
    """At start-up (§3.2): without any active owner having an identity, and without a pending bootstrap invitation,
    one is created and its link written once in the log. Returns the URL when one was created."""
    if not configured() or demo():
        return None
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            url = None
            pending = conn.execute("SELECT 1 FROM invitations WHERE created_by = 'bootstrap' AND used_at IS NULL "
                                   "AND revoked_at IS NULL AND expires_at > ?", (iso(_now()),)).fetchone()
            if not active_owner_with_identity(conn) and not pending:
                url = new_bootstrap(conn)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    if url:
        hours = int(_d().raw["auth"]["bootstrap_ttl_hours"])
        log.warning("Affût: no owner yet. Open %s (valid %d h, single use)", url, hours)
    return url


def bootstrap_pending() -> bool:
    conn = _db()
    try:
        return not active_owner_with_identity(conn)
    finally:
        conn.close()


# ================================================================================================ the login flow
def login_outcome(provider: str, ident: dict, transient: dict, user_agent: str | None) -> tuple[str | None, str | None]:
    """Step 4 and 5 of §3.1, in one transaction: (session id, None) or (None, refusal reason)."""
    now = _now()
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            sid, reason = _login_tx(conn, provider, ident, transient, user_agent, now)
            conn.execute("COMMIT" if sid else "ROLLBACK")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return sid, reason


def _login_tx(conn, provider, ident, transient, user_agent, now):
    t = iso(now)
    found = conn.execute("SELECT * FROM identities WHERE provider = ? AND subject = ?",
                         (provider, ident["subject"])).fetchone()
    email, verified = ident.get("email"), bool(ident.get("email_verified"))
    if found is not None:
        if found["issuer"] != ident["issuer"]:
            return None, "issuer_mismatch"
        m = member_row(conn, found["member_id"])
        if m is None or m["disabled_at"]:
            return None, "member_disabled"
        conn.execute("UPDATE identities SET last_login_at = ?, email = ?, email_verified = ? WHERE provider = ? "
                     "AND subject = ?", (t, email, int(verified), provider, ident["subject"]))
        if email:
            conn.execute("UPDATE members SET email = ?, updated_at = ? WHERE id = ?", (email, t, m["id"]))
        return create_session(conn, m["id"], provider, user_agent, now), None
    inv_hash = transient.get("i")
    if not inv_hash:
        return None, "not_invited"
    inv = conn.execute("SELECT * FROM invitations WHERE token_hash = ?", (inv_hash,)).fetchone()
    if inv is None or invitation_state(inv, now) != "pending":
        return None, "invitation_invalid"
    if inv["email"] and not (verified and email and email.lower() == inv["email"].lower()):
        return None, "email_mismatch"
    bootstrap = inv["created_by"] == "bootstrap"
    target = inv["member_id"]
    if bootstrap:
        claimed = transient.get("m")
        target = claimed if claimed and any(c["id"] == claimed for c in claimable(conn)) else None
    elif target and not any(c["id"] == target for c in claimable(conn)):
        return None, "invitation_invalid"                   # the member got an identity or was disabled meanwhile
    member_id = target or None
    if member_id is None:
        member_id = create_member(conn, ident.get("name") or "Membre", inv["role"], email, now)
    else:
        conn.execute("UPDATE members SET role = ?, email = COALESCE(?, email), updated_at = ? WHERE id = ?",
                     (inv["role"], email, t, member_id))
    n = conn.execute("UPDATE invitations SET used_at = ?, used_by = ? WHERE token_hash = ? AND used_at IS NULL "
                     "AND revoked_at IS NULL AND expires_at > ?", (t, member_id, inv_hash, t)).rowcount
    if n != 1:
        return None, "invitation_invalid"
    conn.execute("INSERT INTO identities(provider, subject, issuer, member_id, email, email_verified, created_at, "
                 "last_login_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (provider, ident["subject"], ident["issuer"], member_id, email, int(verified), t, t))
    return create_session(conn, member_id, provider, user_agent, now), None


# ================================================================================================ pages
ERROR_REASONS = {
    "not_invited": 403, "member_disabled": 403, "email_mismatch": 403, "issuer_mismatch": 403,
    "invitation_invalid": 403, "state_mismatch": 400, "login_expired": 400, "unknown_provider": 404,
    "denied": 400, "bad_request": 400, "provider_error": 502, "provider_unreachable": 502, "token_refused": 502,
    "id_token_invalid": 502, "provider_config": 500, "rate_limited": 429, "not_configured": 503,
}


def page(name: str, root: str, status: int = 200, reason: str | None = None, request: Request | None = None) -> HTMLResponse:
    """A page of static/auth/ with its relative root (constant strings only, never request data) and the language of
    the request in <html lang> (dash/lang.py; the page's script translates itself from it)."""
    html = (STATIC_AUTH / name).read_text(encoding="utf-8").replace("__ROOT__", root)
    if reason is not None:
        html = html.replace("__REASON__", reason if reason in ERROR_REASONS else "bad_request")
    html = lang_mod.html(html, lang_mod.for_request(request) if request is not None else lang_mod.installation_default())
    return HTMLResponse(fonts_html(html), status_code=status, headers={"Cache-Control": "no-store"})


def error_page(reason: str, root: str = "../../", request: Request | None = None) -> HTMLResponse:
    reason = reason if reason in ERROR_REASONS else "bad_request"
    return page("error.html", root, ERROR_REASONS[reason], reason, request)


def setup_page(root: str = "", request: Request | None = None) -> HTMLResponse:
    """What the server shows instead of the application when no SSO provider is configured."""
    return page("setup.html", root, 503, request=request)


def html_with_hashes(html: str, status: int = 200, headers: dict | None = None) -> HTMLResponse:
    """An HTML answer whose inline <script> blocks are allowed by their hash in its own CSP."""
    hashes = tuple(base64.b64encode(hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
                   for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I))
    return HTMLResponse(html, status_code=status, headers={**(headers or {}), "Content-Security-Policy": _csp(hashes)})


# ================================================================================================ routes
router = APIRouter()


@router.get("/healthz")
def healthz():
    """Liveness for Docker and supervision (policy public): no session, and nothing revealed, neither version nor
    path nor configuration state."""
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@router.get("/auth/login")
def login_page(request: Request):
    if not configured():
        return setup_page("../", request)
    return page("login.html", "../", request=request)


@router.get("/auth/providers")
def get_providers():
    return {"providers": provider_list() if configured() else [], "bootstrap_pending": configured() and bootstrap_pending()}


@router.get("/auth/login/{provider}")
def login_start(provider: str, request: Request, next: str | None = None):  # noqa: A002
    if provider not in providers():
        return error_page("unknown_provider", request=request)
    p = _d().provider(provider)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, challenge = oidc.pkce_pair()
    try:
        url = oidc.authorize_url(p, state, nonce, challenge)
    except oidc.OIDCError as e:
        log.warning("login %s: %s", provider, e)
        return error_page(e.reason if e.reason in ERROR_REASONS else "provider_error", request=request)
    previous = parse_transient(request.cookies.get(TRANSIENT_COOKIE)) or {}
    data = {"p": provider, "s": state, "n": nonce, "v": verifier, "x": safe_next(next),
            "i": previous.get("i"), "m": previous.get("m"), "t": int(time.time()) + TRANSIENT_SECONDS}
    r = RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
    set_transient(r, data, form_post=p.get("response_mode") == "form_post")
    return r


async def _callback(provider: str, request: Request, params: dict) -> Response:
    transient = parse_transient(request.cookies.get(TRANSIENT_COOKIE))

    def refuse(reason: str) -> Response:
        r = error_page(reason, request=request)
        clear_transient(r)
        return r
    if provider not in providers():
        return refuse("unknown_provider")
    if transient is None or transient.get("p") != provider or not transient.get("s"):
        return refuse("login_expired")
    state = params.get("state") or ""
    if not isinstance(state, str) or not hmac.compare_digest(state.encode("utf-8"), str(transient["s"]).encode("utf-8")):
        return refuse("state_mismatch")
    if params.get("error"):
        return refuse("denied")
    p = _d().provider(provider)
    try:
        from fastapi.concurrency import run_in_threadpool
        ident = await run_in_threadpool(oidc.complete, p, params.get("code") or "", transient.get("v") or "",
                                        transient.get("n") or "")
        sid, reason = await run_in_threadpool(login_outcome, provider, ident, transient,
                                              request.headers.get("user-agent"))
    except oidc.OIDCError as e:
        log.warning("login %s refused: %s", provider, e)
        return refuse(e.reason if e.reason in ERROR_REASONS else "provider_error")
    if not sid:
        log.info("login %s refused: %s", provider, reason)
        return refuse(reason or "not_invited")
    r = RedirectResponse("../../" + safe_next(transient.get("x")), status_code=303, headers={"Cache-Control": "no-store"})
    clear_transient(r)
    set_session_cookie(r, sid)
    return r


@router.get("/auth/callback/{provider}")
async def callback_get(provider: str, request: Request):
    q = request.query_params
    return await _callback(provider, request, {k: q.get(k) for k in ("code", "state", "error")})


@router.post("/auth/callback/{provider}")
async def callback_post(provider: str, request: Request):
    body = await request.body()
    if len(body) > 65536:
        return error_page("bad_request", request=request)
    form = parse_qs(body.decode("utf-8", "replace"), max_num_fields=20)
    return await _callback(provider, request, {k: (form.get(k) or [None])[0] for k in ("code", "state", "error")})


@router.post("/auth/logout")
def logout(request: Request, all: int = 0):  # noqa: A002
    if request.headers.get("authorization"):          # the origin check let it through: never the cookie then
        raise unauthorized()
    sid = parse_session_cookie(request.cookies.get(session_cookie_name()))
    hit = _session(sid) if sid else None
    if hit is None:
        raise unauthorized()
    conn = _db()
    try:
        with conn:
            if all:
                conn.execute("DELETE FROM sessions WHERE member_id = ?", (hit[0].member_id,))
            else:
                conn.execute("DELETE FROM sessions WHERE id_hash = ?", (sha256(sid),))
    finally:
        conn.close()
    r = Response(status_code=204)
    clear_session_cookie(r)
    return r


@router.get("/auth/invite")
def invite_page(request: Request):
    return page("invite.html", "../", request=request) if configured() else setup_page("../", request)


@router.get("/auth/bootstrap")
def bootstrap_page(request: Request):
    return page("invite.html", "../", request=request) if configured() else setup_page("../", request)


@router.post("/auth/invite/accept")
async def invite_accept(request: Request):
    """Checks an invitation without consuming it and keeps it in the transient cookie for the login that follows."""
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"detail": "bad_request"}, status_code=422)
    token, wanted = body.get("token"), body.get("member_id")
    if not isinstance(token, str) or not re.fullmatch(r"afi_[A-Za-z0-9_-]{43}", token):
        return JSONResponse({"detail": "invitation_invalid", "reason": "unknown"}, status_code=400)
    if wanted is not None and (not isinstance(wanted, str) or len(wanted) > 20):
        return JSONResponse({"detail": "bad_request"}, status_code=422)
    if not configured():
        return JSONResponse({"detail": "not_configured"}, status_code=503)
    conn = _db()
    try:
        inv = conn.execute("SELECT * FROM invitations WHERE token_hash = ?", (sha256(token),)).fetchone()
        state = invitation_state(inv) if inv is not None else "unknown"
        if state != "pending":
            return JSONResponse({"detail": "invitation_invalid", "reason": state}, status_code=400)
        bootstrap = inv["created_by"] == "bootstrap"
        claim = claimable(conn) if bootstrap else []
    finally:
        conn.close()
    member = None
    if bootstrap and wanted not in (None, "", "new"):
        if not any(c["id"] == wanted for c in claim):
            return JSONResponse({"detail": "not_claimable"}, status_code=422)
        member = wanted
    out = {"ok": True, "role": inv["role"], "email_restricted": bool(inv["email"]), "claimable": claim,
           "providers": provider_list(), "bootstrap": bootstrap}
    r = JSONResponse(out, headers={"Cache-Control": "no-store"})
    set_transient(r, {"p": None, "s": None, "n": None, "v": None, "x": "./", "i": inv["token_hash"], "m": member,
                      "t": int(time.time()) + TRANSIENT_SECONDS})
    return r


# ================================================================================================ middleware
def _json(status: int, body: dict, headers: dict | None = None):
    return JSONResponse(body, status_code=status, headers=headers)


class Guard:
    """Pure ASGI middleware: rate limits of auth/*, the origin check of the writes (§3.6), security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = route_path(scope), scope["method"].upper()
        headers = Headers(scope=scope)
        addr = client_addr(scope)
        if path.startswith("/auth/"):
            if path == "/auth/invite/accept" and not limiter.hit("invite", addr, INVITE_LIMIT):
                return await _json(429, {"detail": "rate_limited"}, {"Retry-After": "60"})(scope, receive, send)
            if not limiter.hit("auth", addr, AUTH_LIMIT):
                return await _json(429, {"detail": "rate_limited"}, {"Retry-After": "60"})(scope, receive, send)
        if method in UNSAFE and not self._origin_ok(scope, headers, path, method):
            return await _json(403, {"detail": "bad_origin"})(scope, receive, send)
        is_auth = path.startswith("/auth/")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                hs = list(message.get("headers", []))
                names = {k.lower() for k, _ in hs}
                ctype = next((v for k, v in hs if k.lower() == b"content-type"), b"")
                if ctype.startswith(b"text/html") and b"content-security-policy" not in names:
                    hs.append((b"content-security-policy", csp().encode()))
                if b"x-content-type-options" not in names:
                    hs.append((b"x-content-type-options", b"nosniff"))
                if is_auth:
                    hs.append((b"referrer-policy", b"no-referrer"))
                    if b"cache-control" not in names:
                        hs.append((b"cache-control", b"no-store"))
                message = {**message, "headers": hs}
            await send(message)
        return await self.app(scope, receive, send_wrapper)

    @staticmethod
    def _origin_ok(scope, headers, path: str, method: str) -> bool:
        if method == "POST" and re.fullmatch(r"/auth/callback/[^/]+", path):
            return True                                        # form_post of the provider: protected by `state`
        if headers.get("authorization", "")[:7].lower() == "bearer ":
            return True                                        # no ambient credential
        origin = headers.get("origin")
        if legacy_ok(scope, headers) and (origin is None or origin.startswith("chrome-extension://")):
            return True                                        # extension 0.5.3 behind nginx (transition)
        d = _d()
        site = headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return False
        if origin is not None:
            return origin == d.origin
        referer = headers.get("referer")
        if not referer:
            return False
        try:
            u = urlsplit(referer)
        except ValueError:
            return False
        return f"{u.scheme}://{u.netloc}" == d.origin and (u.path or "/").startswith(d.prefix)


async def _auth_error(request: Request, exc: AuthError):
    return JSONResponse(exc.body, status_code=exc.status, headers=exc.headers)


async def _auth_redirect(request: Request, exc: AuthRedirect):
    return RedirectResponse(exc.url, status_code=302, headers={"Cache-Control": "no-store"})


def startup() -> None:
    d = _d()
    d.secret_key()                    # §3.3: a missing, short or corrupt key stops the start-up here (ConfigError)
    for path, mode in d.loose_secret_files():
        log.warning("Affût: %s is readable by others than its owner (mode %04o); "
                    "restrict it with: chmod 600 %s", path, mode, path)
    if d.raw["auth"]["legacy_basic"].get("enabled"):
        log.warning("Affût: transitional basic access enabled on api/capture ([auth.legacy_basic]); "
                    "turn it off as soon as the extensions use a token")
    if demo_requested() and not demo():
        log.error("Affût: demo mode refused (AFFUT_AUTH_MODE=none requires public_url and server.host on localhost)")
    elif demo():
        log.warning("Affût: demo mode, no authentication (localhost only)")
    elif not configured():
        log.error("Affût: no SSO provider in [auth.providers]; the application is not served")
    try:
        ensure_bootstrap()
    except Exception:  # noqa: BLE001  the server still starts; the command below gives a link
        log.exception("bootstrap invitation not created (python -m dash.auth bootstrap-token)")


def install(app) -> None:
    """Called by create_app: routes, error handlers, middleware, start-up checks."""
    app.include_router(router)
    app.add_exception_handler(AuthError, _auth_error)
    app.add_exception_handler(AuthRedirect, _auth_redirect)
    app.add_middleware(Guard)
    app.router.on_startup.append(startup)


# ================================================================================================ command line
def main(argv: list[str]) -> int:
    if argv[:1] != ["bootstrap-token"]:
        print("usage: python -m dash.auth bootstrap-token", file=sys.stderr)
        return 2
    if not configured():
        print("no SSO provider in [auth.providers] of affut.toml", file=sys.stderr)
        return 1
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            url = new_bootstrap(conn, revoke=True)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
