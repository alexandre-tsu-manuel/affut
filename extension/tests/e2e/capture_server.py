"""End-to-end check only: the dashboard app behind a stand-in for the server's token check (contract of
docs/ARCHITECTURE.md §3.7 / §4.4): every request, OPTIONS included (a CORS preflight would fail as in production),
must carry `Authorization: Bearer <E2E_TOKEN>`; anything else gets 401 (JSON, no basic-auth challenge). The token's member is
passed to the app as its login; `GET api/capture/status` gains `api: 2` and `member`; `GET api/capture/config` is
served by `capture_config.served()` with the sites listed in the file $E2E_ALLOWED (read at every request) as the
household's `capture.autopilot_sites`. Logs one JSON line per request to $E2E_LOG. Started by run_e2e.py with a temp
database and a temp captures directory."""
import base64
import json
import os
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[3] / "web"
sys.path.insert(0, str(WEB))

from dash import capture_config  # noqa: E402
from dash.app import create_app  # noqa: E402

inner = create_app()
EXPECT = "Bearer " + os.environ["E2E_TOKEN"]
MEMBER = json.loads(os.environ["E2E_MEMBER"])                   # {id, name, color}
# what the app reads as the login: the stand-in hands it the token's member this way
AS_MEMBER = (b"authorization", b"Basic " + base64.b64encode(MEMBER["id"].encode() + b":"))


def allowed_sites() -> frozenset:
    f = Path(os.environ["E2E_ALLOWED"])
    return frozenset(s.strip() for s in f.read_text().split(",") if s.strip()) if f.exists() else frozenset()


async def send_json(send, status: int, body: dict):
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": data})


async def app(scope, receive, send):
    if scope["type"] != "http":
        return await inner(scope, receive, send)
    headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
    auth = headers.get("authorization") or ""
    ok = auth == EXPECT
    with open(os.environ["E2E_LOG"], "a") as f:
        f.write(json.dumps({"method": scope["method"], "path": scope["path"], "auth": ok, "scheme": auth.split(" ", 1)[0] if auth else None,
                            "origin": headers.get("origin"), "encoding": headers.get("content-encoding"), "cookie": headers.get("cookie"),
                            "length": headers.get("content-length")}) + "\n")
    if not ok:
        return await send_json(send, 401, {"detail": "invalid token"})
    scope = dict(scope, headers=[h for h in scope["headers"] if h[0].lower() != b"authorization"] + [AS_MEMBER])
    if scope["method"] == "GET" and scope["path"] == "/api/capture/config":
        return await send_json(send, 200, capture_config.served(allowed_sites()))
    if scope["method"] == "GET" and scope["path"] == "/api/capture/status":
        start, chunks = {}, []

        async def keep(msg):
            if msg["type"] == "http.response.start":
                start.update(msg)
            else:
                chunks.append(msg.get("body", b""))
        await inner(scope, receive, keep)
        body = json.loads(b"".join(chunks))
        body.update(api=2, member=MEMBER)
        return await send_json(send, start.get("status", 200), body)
    await inner(scope, receive, send)
