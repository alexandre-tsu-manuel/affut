"""The conversation with the household's assistant, for the page (docs/ARCHITECTURE.md §14). Owner only.

    GET  api/assistant?after=<id>               state, presence, launch instructions, messages after <id>
    POST api/assistant/messages                 {"text": "..."} -> 201 {"message"}
    POST api/assistant/messages/{id}/cancel     stops a pending or running message -> {"message"}
    PUT  api/assistant/enabled                  {"enabled": true|false} -> {"enabled", "source", "revision"}

The web process only writes and reads rows of dashboard.db (appart.assistant): it never starts a program. The agent
that answers runs on the server, attached (`python -m appart assistant wait`) or spawned (`assistant serve`), and reads
the same tables. Every route has the policy `owner` (dash/auth.py): a member, a viewer, an API token or the service
token gets 403 (401 without a session). Errors: 409 {"detail": "assistant_off"} while the conversation is off; 413
{"detail": "too_long", "max"}; 429 {"detail": "rate_limited" | "busy"}; 422 {"detail": "invalid"} for any body other
than {"text": string} (no attachment in this version).
"""
from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from appart import assistant as q
from appart import deploy as deploy_mod

from . import adapter, auth, lang as lang_mod, settings_api, userdb
from .auth import Actor

router = APIRouter()
OWNER = Depends(auth.require_role("owner"))
MAX_BODY_BYTES = 32 * 1024
STATUS = {"too_long": 413, "empty": 422, "invalid": 422, "busy": 429, "rate_limited": 429, "unknown": 404,
          "closed": 409}


def _db() -> sqlite3.Connection:
    return userdb.connect(adapter.dash_db_path())


def _no_store(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


async def _json_body(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return None, _no_store({"detail": "too_long", "max": q.MAX_USER_CHARS}, 413)
    try:
        return json.loads(raw.decode("utf-8")), None
    except (UnicodeDecodeError, ValueError):
        return None, _no_store({"detail": "invalid", "message": "JSON attendu."}, 422)


def _state(conn) -> dict:
    d = deploy_mod.get()
    settings = settings_api._read_settings(conn)[0]
    on, source = q.effective_enabled(d, settings)
    conf = q.configured(d)
    refusal = q.spawn_refusal(d, "fr") if str(conf.get("command") or "").strip() else None
    return {"enabled": on, "source": source,
            "presence": q.presence(conn),
            "spawned": {"configured": bool(str(conf.get("command") or "").strip()), "refused": refusal},
            "launch": {"folder": str(deploy_mod.REPO_ROOT), "say": q.SAY_TO_AGENT, "prompt": q.PROMPT_FILE,
                       "example": f'claude "{q.SAY_TO_AGENT}"'},
            "limits": {"text": q.MAX_USER_CHARS, "open": q.MAX_OPEN, "per_hour": q.RATE_PER_HOUR}}


@router.get("/api/assistant")
def get_assistant(after: int = 0, actor: Actor = OWNER):
    conn = _db()
    try:
        out = _state(conn)
        out["messages"] = q.history(conn, after=max(0, after))
        out["states"] = {str(k): v for k, v in q.open_states(conn).items()}
    finally:
        conn.close()
    return _no_store(out)


@router.post("/api/assistant/messages")
async def post_message(request: Request, actor: Actor = OWNER):
    body, err = await _json_body(request)
    if err is not None:
        return err
    if not isinstance(body, dict) or set(body) != {"text"} or not isinstance(body["text"], str):
        return _no_store({"detail": "invalid", "message": "Seul un texte est accepté (pas de pièce jointe)."}, 422)
    conn = _db()
    try:
        if not _state(conn)["enabled"]:
            return _no_store({"detail": "assistant_off", "message": "La conversation avec l'assistant est désactivée."},
                             409)
        try:
            msg = q.post(conn, actor.member_id, body["text"], lang=lang_mod.for_request(request))
        except q.QueueError as e:
            return _no_store({"detail": e.code, "message": e.message, **e.extra}, STATUS.get(e.code, 400))
    finally:
        conn.close()
    return _no_store({"message": msg}, 201)


@router.post("/api/assistant/messages/{msg_id}/cancel")
def cancel_message(msg_id: int, actor: Actor = OWNER):
    conn = _db()
    try:
        try:
            msg = q.cancel(conn, msg_id)
        except q.QueueError as e:
            return _no_store({"detail": e.code, "message": e.message, **e.extra}, STATUS.get(e.code, 400))
    finally:
        conn.close()
    return _no_store({"message": msg})


@router.put("/api/assistant/enabled")
async def put_enabled(request: Request, actor: Actor = OWNER):
    """The owner turns the conversation on or off: the household setting `assistant.enabled`, one revision."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    if not isinstance(body, dict) or set(body) != {"enabled"} or not isinstance(body["enabled"], bool):
        return _no_store({"detail": "invalid", "message": "{\"enabled\": true|false} attendu."}, 422)
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            settings, revision, _, _ = settings_api._read_settings(conn)
            settings.setdefault("assistant", {})["enabled"] = body["enabled"]
            revision = settings_api._bump(conn, settings, revision, actor.member_id)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        settings_api._changed()
        state = _state(conn)
    finally:
        conn.close()
    return _no_store({"enabled": state["enabled"], "source": state["source"], "revision": revision})
