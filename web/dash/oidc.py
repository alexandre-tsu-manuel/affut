"""OIDC and OAuth2 client of the SSO login (docs/ARCHITECTURE.md §3.1, §12.1 threats 4, 7 and 9).

    p = deploy.get().provider("google")               # preset + affut.toml + secrets from the environment
    url = oidc.authorize_url(p, state, nonce, challenge)
    ident = oidc.complete(p, code, verifier, nonce)    # {"subject", "issuer", "email", "email_verified", "name"}

Rules kept here, whatever the provider:
- the issuer comes from affut.toml only; https is required (http only with allow_http_issuer, towards localhost);
- the discovery document must declare that same issuer and https endpoints;
- no redirect is followed, every call has a 5 s timeout and a 1 MB answer limit;
- the keys (jwks) are kept 1 h, read again at most once a minute when a token names an unknown key;
- the id_token is checked: signature (asymmetric algorithms only), iss, aud, exp, nonce;
- GitHub (OAuth2 without id_token): /user then /user/emails, the address counted only when primary and verified.

Tests replace `transport` by an httpx.MockTransport: nothing here reaches the network then.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from joserfc import errors as jose_errors
from joserfc import jwk, jwt

TIMEOUT = 5.0
MAX_BYTES = 1_000_000
DISCOVERY_SECONDS = 3600
JWKS_SECONDS = 3600
JWKS_RELOAD_SECONDS = 60
LEEWAY = 60
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
MS_TEMPLATE = "https://login.microsoftonline.com/{tenantid}/v2.0"
MS_SHARED_TENANTS = ("common", "organizations", "consumers")
MS_PERSONAL_TID = "9188040d-6c67-4c5b-b112-36a304b66dad"
APPLE_AUDIENCE = "https://appleid.apple.com"
GITHUB_ISSUER = "https://github.com"

transport: httpx.BaseTransport | None = None      # tests: httpx.MockTransport
_lock = threading.Lock()
_discovery: dict[str, tuple[float, dict]] = {}
_jwks: dict[str, dict] = {}


class OIDCError(Exception):
    """A provider call or check that failed. `reason` is a short code shown on the error page; the message stays in
    the server log (never a secret in it)."""

    def __init__(self, reason: str, message: str = ""):
        super().__init__(message or reason)
        self.reason = reason


def reset() -> None:
    """Forget the cached discovery documents and keys (tests, configuration change)."""
    with _lock:
        _discovery.clear()
        _jwks.clear()


# ------------------------------------------------------------------------------------------------ HTTP
def _url_ok(url: str, p: dict) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    if not u.hostname:
        return False
    if u.scheme == "https":
        return True
    return u.scheme == "http" and bool(p.get("allow_http_issuer")) and u.hostname in LOCAL_HOSTS


def _client() -> httpx.Client:
    return httpx.Client(transport=transport, timeout=TIMEOUT, follow_redirects=False,
                        headers={"User-Agent": "affut-sso/1"})


def _call(p: dict, method: str, url: str, **kw) -> tuple[int, dict]:
    """(status, JSON object) of one call. Refuses a URL that is not https (or allowed http), a redirect, an answer
    over 1 MB or that is not a JSON object."""
    if not _url_ok(url, p):
        raise OIDCError("provider_config", f"refused URL (https required): {url}")
    try:
        with _client() as c, c.stream(method, url, **kw) as r:
            if 300 <= r.status_code < 400:
                raise OIDCError("provider_error", f"{url}: redirect refused ({r.status_code})")
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise OIDCError("provider_error", f"{url}: answer over {MAX_BYTES} bytes")
            status = r.status_code
    except httpx.HTTPError as e:
        raise OIDCError("provider_unreachable", f"{url}: {type(e).__name__}") from None
    try:
        doc = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, ValueError):
        if 200 <= status < 300:
            raise OIDCError("provider_error", f"{url}: answer is not JSON") from None
        doc = {}
    if not isinstance(doc, dict):
        if 200 <= status < 300 and isinstance(doc, list):
            return status, {"items": doc}
        raise OIDCError("provider_error", f"{url}: answer is not a JSON object")
    return status, doc


# ------------------------------------------------------------------------------------------------ discovery, keys
def _is_github(p: dict) -> bool:
    return p.get("preset") == "github"


def _ms_shared(p: dict) -> bool:
    return p.get("preset") == "microsoft" and str(p.get("tenant", "common")) in MS_SHARED_TENANTS


def discover(p: dict) -> dict:
    """The provider's endpoints: {"issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"} (OIDC), or the
    GitHub ones from the preset. Cached 1 h per provider and issuer."""
    if _is_github(p):
        for k in ("authorize_url", "token_url", "api_url"):
            if not _url_ok(str(p.get(k) or ""), p):
                raise OIDCError("provider_config", f"github: {k} must be https")
        return {"issuer": GITHUB_ISSUER, "authorization_endpoint": p["authorize_url"], "token_endpoint": p["token_url"],
                "api_url": str(p["api_url"]).rstrip("/")}
    issuer = str(p.get("issuer") or "")
    if not issuer or not _url_ok(issuer, p):
        raise OIDCError("provider_config", "issuer missing or not https")
    key = f"{p.get('key')}|{issuer}"
    now = time.monotonic()
    with _lock:
        hit = _discovery.get(key)
        if hit and now - hit[0] < DISCOVERY_SECONDS:
            return hit[1]
    status, doc = _call(p, "GET", issuer.rstrip("/") + "/.well-known/openid-configuration",
                        headers={"Accept": "application/json"})
    if status != 200:
        raise OIDCError("provider_error", f"discovery: status {status}")
    declared = doc.get("issuer")
    if declared != issuer and not (_ms_shared(p) and declared == MS_TEMPLATE):
        raise OIDCError("provider_config", "discovery: the document declares another issuer")
    out = {"issuer": declared}
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        v = doc.get(k)
        if not isinstance(v, str) or not _url_ok(v, p):
            raise OIDCError("provider_config", f"discovery: {k} missing or not https")
        out[k] = v
    with _lock:
        _discovery[key] = (now, out)
    return out


def _keys(p: dict, jwks_uri: str, reload: bool = False) -> jwk.KeySet:
    now = time.monotonic()
    with _lock:
        hit = _jwks.get(jwks_uri)
        fresh = hit is not None and now - hit["at"] < JWKS_SECONDS
        if hit is not None and (fresh and not reload or reload and now - hit["loaded"] < JWKS_RELOAD_SECONDS):
            return hit["keys"]
    status, doc = _call(p, "GET", jwks_uri, headers={"Accept": "application/json"})
    if status != 200 or not isinstance(doc.get("keys"), list):
        raise OIDCError("provider_error", f"jwks: status {status}")
    usable = [k for k in doc["keys"] if isinstance(k, dict) and k.get("kty") in ("RSA", "EC", "OKP")
              and k.get("use", "sig") == "sig"]
    try:
        keys = jwk.KeySet.import_key_set({"keys": usable})
    except (jose_errors.JoseError, ValueError, TypeError) as e:
        raise OIDCError("provider_error", f"jwks: {type(e).__name__}") from None
    with _lock:
        _jwks[jwks_uri] = {"at": now, "loaded": now, "keys": keys}
    return keys


# ------------------------------------------------------------------------------------------------ the flow
def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _scopes(p: dict) -> list[str]:
    scopes = [str(s) for s in p.get("scopes") or []]
    if p.get("preset") == "apple":                        # Apple knows "name" and "email", not "profile"
        scopes = ["name" if s == "profile" else s for s in scopes]
    return scopes


def authorize_url(p: dict, state: str, nonce: str, challenge: str) -> str:
    d = discover(p)
    q = {"client_id": p["client_id"], "redirect_uri": p["callback_url"], "scope": " ".join(_scopes(p)),
         "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    if not _is_github(p):
        q.update(response_type="code", nonce=nonce)
        if p.get("response_mode"):
            q["response_mode"] = p["response_mode"]
    else:
        q["allow_signup"] = "false"
    base = d["authorization_endpoint"]
    return base + ("&" if "?" in base else "?") + urlencode(q)


def _apple_secret(p: dict) -> str:
    """The client secret of Sign in with Apple: an ES256 JWT signed with the key of the developer account."""
    pem = p.get("private_key")
    if not pem and p.get("private_key_file"):
        try:
            pem = Path(p["private_key_file"]).read_text(encoding="utf-8")
        except OSError:
            raise OIDCError("provider_config", "apple: private key file unreadable") from None
    if not pem or not p.get("team_id") or not p.get("key_id"):
        raise OIDCError("provider_config", "apple: team_id, key_id and the private key are required")
    try:
        key = jwk.ECKey.import_key(pem)
    except (jose_errors.JoseError, ValueError, TypeError):
        raise OIDCError("provider_config", "apple: private key unreadable") from None
    now = int(time.time())
    claims = {"iss": p["team_id"], "iat": now, "exp": now + 300, "aud": APPLE_AUDIENCE, "sub": p["client_id"]}
    return jwt.encode({"alg": "ES256", "kid": p["key_id"]}, claims, key)


def exchange(p: dict, code: str, verifier: str) -> dict:
    """The token answer of the provider for `code` (client_secret_post, PKCE verifier)."""
    d = discover(p)
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": p["callback_url"],
            "client_id": p["client_id"], "code_verifier": verifier}
    secret = _apple_secret(p) if p.get("preset") == "apple" else p.get("client_secret")
    if secret:
        data["client_secret"] = secret
    status, doc = _call(p, "POST", d["token_endpoint"], data=data, headers={"Accept": "application/json"})
    if status != 200 or doc.get("error"):
        raise OIDCError("token_refused", f"token endpoint: status {status}, error {str(doc.get('error'))[:60]}")
    return doc


def validate_id_token(p: dict, id_token: str, nonce: str) -> dict:
    """Claims of a valid id_token: signature by a key of the provider, iss, aud, exp, nonce."""
    d = discover(p)
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        raise OIDCError("id_token_invalid", "id_token missing")
    try:
        try:
            token = jwt.decode(id_token, _keys(p, d["jwks_uri"]), algorithms=ALGORITHMS)
        except jose_errors.InvalidKeyIdError:
            token = jwt.decode(id_token, _keys(p, d["jwks_uri"], reload=True), algorithms=ALGORITHMS)
    except (jose_errors.JoseError, ValueError, TypeError) as e:
        raise OIDCError("id_token_invalid", f"id_token: {type(e).__name__}") from None
    claims = dict(token.claims)
    expected = d["issuer"]
    if expected == MS_TEMPLATE:                     # common / organizations / consumers: the tenant of the account
        tid = str(claims.get("tid") or "")
        if not re.fullmatch(r"[0-9a-f-]{36}", tid):
            raise OIDCError("id_token_invalid", "id_token: tid missing")
        expected = MS_TEMPLATE.replace("{tenantid}", tid)
    registry = jwt.JWTClaimsRegistry(leeway=LEEWAY, iss={"essential": True, "value": expected},
                                     aud={"essential": True, "value": p["client_id"]},
                                     exp={"essential": True}, sub={"essential": True},
                                     nonce={"essential": True, "value": nonce})
    try:
        registry.validate(claims)
    except jose_errors.JoseError as e:
        raise OIDCError("id_token_invalid", f"id_token: {type(e).__name__} {getattr(e, 'claim', '')}") from None
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != p["client_id"]:
        raise OIDCError("id_token_invalid", "id_token: azp")
    return claims


def _truthy(v) -> bool:
    """A boolean claim: true, or the string "true" (Apple, Amazon Cognito and some others send strings). Any other
    value, "false", 1, "yes", "TRUE " included, is false."""
    return v is True or (isinstance(v, str) and v.lower() == "true")


def email_verified(p: dict, claims: dict) -> bool:
    """Whether the address of an OIDC id_token counts as verified (§3.1)."""
    preset = p.get("preset")
    if preset == "microsoft":
        return _truthy(claims.get("xms_edov")) or claims.get("tid") == MS_PERSONAL_TID
    if preset == "apple":
        return _truthy(claims.get("email_verified"))
    return _truthy(claims.get("email_verified")) or (preset in ("google", "gitlab", "oidc")
                                                     and bool(p.get("trust_email")))


def _clean(text, limit: int = 40) -> str | None:
    if not isinstance(text, str):
        return None
    text = "".join(c for c in text if c.isprintable()).strip()
    return text[:limit] or None


def _github(p: dict, access_token: str) -> dict:
    d = discover(p)
    h = {"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json"}
    status, user = _call(p, "GET", d["api_url"] + "/user", headers=h)
    if status != 200 or not isinstance(user.get("id"), int):
        raise OIDCError("provider_error", f"github /user: status {status}")
    status, emails = _call(p, "GET", d["api_url"] + "/user/emails", headers=h)
    email, verified = None, False
    if status == 200:
        for e in emails.get("items", []):
            if isinstance(e, dict) and e.get("primary") and isinstance(e.get("email"), str):
                email, verified = e["email"].lower(), e.get("verified") is True
    return {"subject": str(user["id"]), "issuer": d["issuer"], "email": email, "email_verified": verified,
            "name": _clean(user.get("name")) or _clean(user.get("login"))}


def complete(p: dict, code: str, verifier: str, nonce: str) -> dict:
    """The identity behind an authorization code: {"subject", "issuer", "email", "email_verified", "name"}."""
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise OIDCError("bad_request", "code missing")
    tokens = exchange(p, code, verifier)
    if _is_github(p):
        access = tokens.get("access_token")
        if not isinstance(access, str) or not access:
            raise OIDCError("token_refused", "github: no access token")
        return _github(p, access)
    claims = validate_id_token(p, tokens.get("id_token"), nonce)
    email = claims.get("email") if isinstance(claims.get("email"), str) else None
    name = (_clean(claims.get("name")) or _clean(claims.get("given_name"))
            or _clean(claims.get("preferred_username")) or (_clean(email.split("@")[0]) if email else None))
    return {"subject": str(claims["sub"]), "issuer": claims["iss"], "email": email.lower() if email else None,
            "email_verified": email_verified(p, claims) if email else False, "name": name}
