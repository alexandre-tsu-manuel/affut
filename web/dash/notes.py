"""Free-text answers of the Questions page ("avec tes mots") and their interpretation.

The page stores what a person typed, per profile (POST api/answer-notes). The server never interprets the text.
A backend job (`python -m appart answer-notes`, in app/) reads the pending notes, asks a model what each one says
about the items of the Questions page, and writes the answer back (PUT api/answer-notes/{id}/result). The page then
shows the answer as suggestions to accept or refuse one by one: nothing is ever applied by this file or by the job.

Table `answer_notes` in dashboard.db: id, profile, prompt, text, created_at, status, result (JSON), error,
catalog (JSON: the ids and labels of the items at the time, what the model may refer to), decisions (JSON),
data (JSON, optional: a reaction to a listing: appeal 0..1, pros, cons, the score at the time; never sent to the model).
status: pending (to analyse), done, failed, none (nothing to analyse: an empty text, e.g. a listing only marked as seen).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import adapter, auth, userdb
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from .auth import Actor

router = APIRouter()
DDL = """CREATE TABLE IF NOT EXISTS answer_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, prompt TEXT NOT NULL,
    text TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', result TEXT, error TEXT, catalog TEXT, decisions TEXT);"""
DIRECTIONS = ("more", "less", "like", "dislike")
DECISIONS = ("accepted", "rejected")


class NoteIn(BaseModel):
    profile: str | None = None            # only repeats the member of the session (docs/ARCHITECTURE.md §3.4)
    prompt: str = Field(min_length=1, max_length=300)
    text: str = Field(default="", max_length=4000)
    catalog: list[dict] = Field(default_factory=list, max_length=120)
    data: dict | None = None


class ResultIn(BaseModel):
    result: dict | None = None
    error: str | None = Field(default=None, max_length=500)


class DecisionsIn(BaseModel):
    profile: str | None = None            # only repeats the member of the session (docs/ARCHITECTURE.md §3.4)
    decisions: dict[str, str]


def _conn():
    conn = userdb.connect(adapter.dash_db_path())
    conn.executescript(DDL)
    if "data" not in {r[1] for r in conn.execute("PRAGMA table_info(answer_notes)")}:      # added after the first version
        try:
            conn.execute("ALTER TABLE answer_notes ADD COLUMN data TEXT")
            conn.commit()
        except Exception:                                  # another request added it meanwhile
            pass
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(r, catalog=False) -> dict:
    out = {k: r[k] for k in ("id", "profile", "prompt", "text", "created_at", "status", "error")}
    out["result"] = json.loads(r["result"]) if r["result"] else None
    out["decisions"] = json.loads(r["decisions"]) if r["decisions"] else {}
    out["data"] = json.loads(r["data"]) if r["data"] else None
    if catalog:
        out["catalog"] = json.loads(r["catalog"]) if r["catalog"] else []
    return out


def _profile(actor: Actor, pid: str | None) -> str:
    """The member of the session; `pid` from the request may only repeat it."""
    pid = auth.own_profile(actor, pid)
    return pid


def _text(v, n: int) -> str:
    return str(v or "").strip()[:n]


def clean_result(result: dict, catalog: list[dict]) -> dict:
    """The job's answer, reduced to what the page shows: known items only, bounded sizes, plain strings."""
    known = {str(c.get("id")) for c in catalog if isinstance(c, dict)}
    adj = []
    for a in (result.get("adjustments") or [])[:12]:
        if not isinstance(a, dict) or str(a.get("item")) not in known or a.get("direction") not in DIRECTIONS:
            continue
        s = a.get("strength")
        adj.append({"item": str(a["item"]), "direction": a["direction"], "strength": s if isinstance(s, int) and 1 <= s <= 3 else 1,
                    "quote": _text(a.get("quote"), 300)})
    themes = [{"label": _text(t.get("label"), 60), "quote": _text(t.get("quote"), 300)}
              for t in (result.get("new_themes") or [])[:8] if isinstance(t, dict) and _text(t.get("label"), 60)]
    filters = [{"item": str(f["item"]), "quote": _text(f.get("quote"), 300)}
               for f in (result.get("filters") or [])[:5] if isinstance(f, dict) and str(f.get("item")) in known]
    return {"adjustments": adj, "new_themes": themes, "filters": filters, "injection_attempt": bool(result.get("injection_attempt"))}


def themes_of(rows) -> list[dict]:
    """Ideas of criteria that do not exist yet, over every analysed note: [{label, count, profiles, quotes}]."""
    out: dict[str, dict] = {}
    for r in rows:
        for t in ((json.loads(r["result"]) if r["result"] else {}) or {}).get("new_themes") or []:
            e = out.setdefault(t["label"].lower(), {"label": t["label"], "count": 0, "profiles": [], "quotes": []})
            e["count"] += 1
            if r["profile"] not in e["profiles"]:
                e["profiles"].append(r["profile"])
            if t.get("quote") and len(e["quotes"]) < 3:
                e["quotes"].append(t["quote"])
    return sorted(out.values(), key=lambda e: (-e["count"], e["label"]))


@router.get("/api/answer-notes")
def get_notes(status: str | None = None, catalog: int = 0):
    """Every note, oldest first (or those of one status), and the ideas of new criteria found so far."""
    conn = _conn()
    try:
        rows = conn.execute("SELECT * FROM answer_notes ORDER BY id").fetchall()
        return {"notes": [_row(r, bool(catalog)) for r in rows if status is None or r["status"] == status], "themes": themes_of(rows)}
    finally:
        conn.close()


@router.post("/api/answer-notes")
def post_note(n: NoteIn, actor: Actor = Depends(auth.current_actor)):
    text = n.text.strip()
    if not text and not n.prompt.startswith("listing:"):
        raise HTTPException(422, Bi("texte vide", "empty text"))
    catalog = [{"id": _text(c.get("id"), 40), "label": _text(c.get("label"), 120)} for c in n.catalog if isinstance(c, dict) and c.get("id")]
    data = json.dumps(n.data, ensure_ascii=False) if n.data is not None else None
    if data is not None and len(data) > 4000:
        raise HTTPException(422, Bi("data trop volumineux", "data too large"))
    conn = _conn()
    try:
        with conn:
            cur = conn.execute("INSERT INTO answer_notes(profile, prompt, text, created_at, status, catalog, data) VALUES (?,?,?,?,?,?,?)",
                               (_profile(actor, n.profile), n.prompt.strip(), text, _now(), "pending" if text else "none", json.dumps(catalog, ensure_ascii=False), data))
        return _row(conn.execute("SELECT * FROM answer_notes WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        conn.close()


@router.put("/api/answer-notes/{note_id}/result")
def put_result(note_id: int, body: ResultIn):
    """Written by the analysis job: the interpretation of one note, or why it failed. Never applies anything."""
    if (body.result is None) == (body.error is None):
        raise HTTPException(422, "exactly one of result or error")
    conn = _conn()
    try:
        r = conn.execute("SELECT * FROM answer_notes WHERE id=?", (note_id,)).fetchone()
        if not r:
            raise HTTPException(404, Bi("note introuvable", "note not found"))
        with conn:
            if body.error is not None:
                conn.execute("UPDATE answer_notes SET status='failed', error=? WHERE id=?", (body.error.strip()[:500], note_id))
            else:
                res = clean_result(body.result, json.loads(r["catalog"]) if r["catalog"] else [])
                conn.execute("UPDATE answer_notes SET status='done', error=NULL, result=?, decisions=NULL WHERE id=?", (json.dumps(res, ensure_ascii=False), note_id))
        return _row(conn.execute("SELECT * FROM answer_notes WHERE id=?", (note_id,)).fetchone())
    finally:
        conn.close()


@router.put("/api/answer-notes/{note_id}/decisions")
def put_decisions(note_id: int, body: DecisionsIn, actor: Actor = Depends(auth.current_actor)):
    """What the author did with each suggestion ("a0": adjustment 0, "f1": filter 1): accepted or rejected. A record only."""
    if any(v not in DECISIONS for v in body.decisions.values()) or any(len(k) > 8 for k in body.decisions):
        raise HTTPException(422, Bi("décision inconnue", "unknown decision"))
    conn = _conn()
    try:
        r = conn.execute("SELECT * FROM answer_notes WHERE id=? AND profile=?", (note_id, _profile(actor, body.profile))).fetchone()
        if not r:
            raise HTTPException(404, Bi("note introuvable pour ce profil", "note not found for this profile"))
        merged = {**(json.loads(r["decisions"]) if r["decisions"] else {}), **body.decisions}
        with conn:
            conn.execute("UPDATE answer_notes SET decisions=? WHERE id=?", (json.dumps(merged), note_id))
        return _row(conn.execute("SELECT * FROM answer_notes WHERE id=?", (note_id,)).fetchone())
    finally:
        conn.close()


@router.delete("/api/answer-notes/{note_id}")
def delete_note(note_id: int, profile: str | None = None, actor: Actor = Depends(auth.current_actor)):
    conn = _conn()
    try:
        with conn:
            n = conn.execute("DELETE FROM answer_notes WHERE id=? AND profile=?", (note_id, _profile(actor, profile))).rowcount
        if not n:
            raise HTTPException(404, Bi("note introuvable pour ce profil", "note not found for this profile"))
        return {"deleted": note_id}
    finally:
        conn.close()
