"""Accounts for the browser checks (docs/ARCHITECTURE.md §3): each test server gets an affut.toml of its own (public_url
on its own port, so the origin check of the writes passes as in production), its members, and one open session per
member with a fixed id. The session cookie is then the same for every server of a run: `cookies(member)` signs into
whichever server the page opens. Nothing is weakened: the server checks the session, the role and the origin.

Members: the two owners p1 (Chloé) and p2 (Bruno) by default, the ids the older checks use; `members=` for the
single-member and four-member households (Alice, Bruno, Chloé, David). No provider is reachable: the login page is only
ever shown, never followed.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
SECRET_KEY = "browser-checks-only-secret-key-" + "y" * 32
COOKIE = "affut_session"
TWO = (("p1", "Chloé", "owner", 0), ("p2", "Bruno", "owner", 1))
ONE = (("m_alice", "Alice", "owner", 0),)
FOUR = (("m_alice", "Alice", "owner", 0), ("m_bruno", "Bruno", "member", 1), ("m_chloe", "Chloé", "member", 2), ("m_david", "David", "viewer", 3))

# the seed of the household: the two destinations of the demo data (demo/household.toml: car to work, transit to Châtelet), the former cuts,
# the optional criteria of the former page turned on and the former weights of the two trips (a migrated install, so
# set up: the first-run wizard does not open by itself; browser_check_members.py `settings` checks it apart)
SEED = """
[household.setup]
done = true
[household.budget]
rent_max = 2000
surface_min = 65
rooms_min = 3
ppm_min = 9
[household.margins]
estimate_min = 5
[household.criteria]
enabled = ["parking", "office", "pets", "energy_cost", "rent_cap", "employer_reserved"]
[household.default_weights]
drive = 17
paris = 18
[[household.destinations]]
id = "drive"
label = "Travail"
lat = 48.892
lon = 2.237
mode = "drive"
role = "score"
max_minutes = 45
[[household.destinations]]
id = "paris"
label = "Châtelet"
lat = 48.86
lon = 2.347
mode = "transit"
role = "score"
"""


def config_text(var_dir: Path, port: int) -> str:
    return (f'schema = 1\n[server]\npublic_url = "http://127.0.0.1:{port}/"\n[paths]\nvar_dir = "{var_dir.as_posix()}"\n'
            '[auth.providers.idp]\npreset = "oidc"\nclient_id = "browser-checks"\nissuer = "https://idp.invalid"\n'
            'label = "Fournisseur de test"\n'
            # the enrichment service is declared (the criteria that need its fields, such as `pets`, are available, as on
            # an install that enriches); the web server itself never runs it, so nothing goes out
            '[enrich]\nenabled = true\n' + SEED)


def sid_of(member: str) -> str:
    """The fixed session id of a member, the same in every server of the run."""
    return "bc-" + hashlib.sha256(("browser-check|" + member).encode()).hexdigest()[:40]


def _mac(message: str) -> str:
    import base64
    import hmac
    raw = hmac.new(SECRET_KEY.encode(), message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def cookie_value(member: str) -> str:
    sid = sid_of(member)
    return f"v1.{sid}.{_mac('session|' + sid)}"


def prepare(env: dict, port: int, members=TWO) -> dict:
    """The environment of a test server on `port`: its config file, its members and their sessions in its dashboard.db."""
    dash = Path(env["AFFUT_DASHBOARD_DB"])
    dash.parent.mkdir(parents=True, exist_ok=True)
    conf = dash.with_suffix(".affut.toml")
    conf.write_text(config_text(dash.parent / (dash.stem + "-var"), port), encoding="utf-8")
    out = {**env, "AFFUT_CONFIG": str(conf), "AFFUT_SECRET_KEY": SECRET_KEY}
    for k in ("AFFUT_AUTH_MODE",):
        out.pop(k, None)
    seed(dash, members, out)
    return out


def seed(dash: Path, members, env: dict) -> None:
    """Members and one session each, through the server's own schema (dash/userdb.py creates and upgrades it)."""
    saved = {k: os.environ.get(k) for k in ("AFFUT_CONFIG", "AFFUT_SECRET_KEY", "AFFUT_DASHBOARD_DB", "AFFUT_DB")}
    os.environ.update({k: env[k] for k in saved if k in env})
    sys.path.insert(0, str(WEB))
    try:
        from dash import auth, userdb          # dash.adapter puts the backend (appart) on sys.path
        from appart import deploy
        deploy.reset()
        conn = userdb.connect(dash)
        try:
            with conn:
                t = "2026-11-01T00:00:00Z"
                for mid, name, role, color in members:
                    conn.execute("INSERT OR IGNORE INTO members(id, display_name, role, color, email, created_at, updated_at, disabled_at) "
                                 "VALUES (?, ?, ?, ?, NULL, ?, ?, NULL)", (mid, name, role, color, t, t))
                    conn.execute("UPDATE members SET display_name = ?, role = ?, color = ?, disabled_at = NULL WHERE id = ?", (name, role, color, mid))
                    conn.execute("DELETE FROM sessions WHERE member_id = ?", (mid,))
                    conn.execute("INSERT INTO sessions(id_hash, public_id, member_id, provider, created_at, last_seen_at, expires_at, user_agent) "
                                 "VALUES (?, ?, ?, 'idp', ?, ?, '2099-01-01T00:00:00Z', 'browser-check')",
                                 (auth.sha256(sid_of(mid)), "ses_" + hashlib.sha256(mid.encode()).hexdigest()[:8], mid, t, "2099-01-01T00:00:00Z"))
        finally:
            conn.close()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def end_session(dash: Path, member: str) -> None:
    """The session of a member ends on the server (expired, signed out elsewhere): the page's next call gets a 401."""
    conn = sqlite3.connect(str(dash))
    try:
        with conn:
            conn.execute("DELETE FROM sessions WHERE member_id = ?", (member,))
    finally:
        conn.close()


def cookies(member: str | None) -> list[dict]:
    """The session cookie of a member for every test server (cookies do not tell ports apart)."""
    if not member:
        return []
    return [{"name": COOKIE, "value": cookie_value(member), "domain": "127.0.0.1", "path": "/", "httpOnly": True, "sameSite": "Lax"}]


# ---- the checks' own calls to the API (urllib): signed in like the page, as the member the call names (`profile` of
# the query or of the JSON body, the way the older checks name it), else as p2; writes carry the server's origin.
class _Signed(__import__("urllib.request").request.BaseHandler):
    handler_order = 400

    def http_request(self, req):
        import json
        from urllib.parse import parse_qs, urlsplit
        u = urlsplit(req.full_url)
        if u.hostname != "127.0.0.1":
            return req
        who = (parse_qs(u.query).get("profile") or [None])[0]
        if who is None and req.data:
            try:
                body = json.loads(req.data)
                who = body.get("profile") if isinstance(body, dict) else None
            except (ValueError, TypeError):
                pass
        if not req.has_header("Cookie"):
            req.add_unredirected_header("Cookie", f"{COOKIE}={cookie_value(who if isinstance(who, str) and who else 'p2')}")
        if req.get_method() in ("POST", "PUT", "PATCH", "DELETE") and not req.has_header("Origin"):
            req.add_unredirected_header("Origin", f"{u.scheme}://{u.netloc}")
        return req


def _install() -> None:
    import urllib.request
    urllib.request.install_opener(urllib.request.build_opener(_Signed()))


_install()
