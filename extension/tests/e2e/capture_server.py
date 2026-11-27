"""End-to-end check only: the real dashboard app, with its real token check (docs/ARCHITECTURE.md §3.7), on a temp
database where a member and one API token of scope `capture` are seeded: $E2E_MEMBER ({id, name}) and the secret
$E2E_TOKEN; the household's budget is set to $E2E_BUDGET (JSON merged into `budget`: the cuts that make a listing
"out of criteria", which would otherwise depend on whatever affut.toml the machine has). Every request goes to the
app untouched, so a missing or unknown token gets the server's own 401 and the extension reads what the server
really answers (`api: 2` and the token's `member` in `GET api/capture/status`).
Two test hooks only: the household's `capture.autopilot_sites` is read from the file $E2E_ALLOWED (at every request,
so the test can change it), and one JSON line per request is logged to $E2E_LOG. Started by run_e2e.py with a temp
database and a temp captures directory."""
import json
import os
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[3] / "web"
sys.path.insert(0, str(WEB))

from dash import adapter, auth, capture_config, settings_api, userdb  # noqa: E402
from dash.app import create_app  # noqa: E402

inner = create_app()
TOKEN = os.environ["E2E_TOKEN"]
EXPECT = "Bearer " + TOKEN
MEMBER = json.loads(os.environ["E2E_MEMBER"])                   # {id, name}
BUDGET = json.loads(os.environ["E2E_BUDGET"])                   # e.g. {"rent_max": 2000}


def seed() -> None:
    """The token's member (role member), the token itself as `auth.create_token` stores it but with a known secret, and
    the household's budget."""
    conn = userdb.connect(adapter.dash_db_path())
    try:
        with conn:
            if auth.member_row(conn, MEMBER["id"]) is None:
                auth.create_member(conn, MEMBER["name"], "member", member_id=MEMBER["id"])
            if not conn.execute("SELECT 1 FROM api_tokens WHERE token_hash = ?", (auth.sha256(TOKEN),)).fetchone():
                tok, _ = auth.create_token(conn, MEMBER["id"], "e2e")
                conn.execute("UPDATE api_tokens SET token_hash = ?, prefix = ? WHERE id = ?", (auth.sha256(TOKEN), TOKEN[:12], tok["id"]))
            settings, revision, _, _ = settings_api._read_settings(conn)
            settings["budget"].update(BUDGET)
            settings_api._bump(conn, settings, revision, "e2e")
    finally:
        conn.close()


def allowed_sites() -> frozenset:
    f = Path(os.environ["E2E_ALLOWED"])
    return frozenset(s.strip() for s in f.read_text().split(",") if s.strip()) if f.exists() else frozenset()


seed()
capture_config.autopilot_sites = allowed_sites                  # served() reads the household's list through this name


async def app(scope, receive, send):
    if scope["type"] == "http":
        headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        auth_h = headers.get("authorization") or ""
        with open(os.environ["E2E_LOG"], "a") as f:
            f.write(json.dumps({"method": scope["method"], "path": scope["path"], "auth": auth_h == EXPECT,
                                "scheme": auth_h.split(" ", 1)[0] if auth_h else None, "origin": headers.get("origin"),
                                "encoding": headers.get("content-encoding"), "cookie": headers.get("cookie"),
                                "length": headers.get("content-length")}) + "\n")
    await inner(scope, receive, send)
