"""Housing reserved through an employer-funded scheme: Action Logement, the "1 % logement".

Only an employee of a private company of 10 staff or more that pays into Action Logement can rent such a dwelling: it
is flagged here, and the dashboard cuts it ("seuils éliminatoires") for a household that turned the criterion
`employer_reserved` on without being eligible (its parameter `eligible`). One row per
listing that is flagged, or decided by hand, in the table `employer_schemes` (SCHEMA.md, "Employer scheme"):

    scheme  reserved   the ad makes the employer a condition ("réservé aux salariés d'entreprises cotisant à Action
                       Logement", "contingent Action Logement", "vous devez être employé par une entreprise participant
                       au dispositif du 1 % logement", "via la plateforme AL'in")
            probable   let under Foncière Logement's rules ("soumis au barème Foncière Logement"), or "réservé aux
                       salariés" without saying more: the employer condition may not be strict
            none       only by hand: not flagged although a rule says so
    basis   text       the wording of the title and of the description (textrules.employer_scheme)
            ai         the AI sheet: `home.employer_scheme` (optional, filled by the hourly enrichment over time)
            human      set by hand (`python -m appart employer --set ID SCHEME`): never recomputed
    reason  the sentence of the ad, quoted; the model's reason; the note of a decision made by hand

No row: not flagged. Text rule and AI sheet: the STRONGER verdict wins (reserved > probable > nothing), the text
rule on a tie: the model can add a flag, never take one away (a decision by hand does that). Merely naming Action
Logement flags nothing: in'li, 3F, Seqens or Foncière Logement as a landlord, the Visale guarantee, the Loca-Pass
aid. Refreshed whenever a listing is stored and whenever its AI sheet is written, like features/adkind.py.
"""
from __future__ import annotations

import json
import sqlite3

from ..db import EMPLOYER_DDL as DDL, utcnow
from . import textrules

SCHEMES = ("reserved", "probable")
HUMAN_SCHEMES = ("reserved", "probable", "none")
RULE_VERSION = 1
_RANK = {None: 0, "probable": 1, "reserved": 2}


def _quote(s: str | None) -> str | None:
    s = (s or "").strip()
    if not s:
        return None
    return s if s.startswith("«") else f"« {s} »"


def resolve(listing, ai: dict | None = None) -> dict | None:
    """{scheme, basis, reason} of one listing (`title`, `description`), without any decision made by hand, or None
    when it is not flagged. `ai`: its validated AI sheet when there is one."""
    get = listing.get if isinstance(listing, dict) else (lambda k: listing[k] if k in listing.keys() else None)
    text = textrules.employer_scheme(get("title"), get("description"))
    home = (ai or {}).get("home") or {}
    said = home.get("employer_scheme")
    said = said if said in SCHEMES else None
    if _RANK[said] > _RANK[text["value"]]:
        return {"scheme": said, "basis": "ai", "reason": _quote((home.get("employer_scheme_reason") or "")[:200])}
    if text["value"]:
        return {"scheme": text["value"], "basis": "text", "reason": _quote(text["evidence"])}
    return None


def has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='employer_schemes'").fetchone() is not None


def rows(conn) -> dict[int, dict]:
    """{listing id: {scheme, basis, reason}} of every row (`none` set by hand included); {} without the table."""
    try:
        return {r[0]: {"scheme": r[1], "basis": r[2], "reason": r[3]}
                for r in conn.execute("SELECT listing_id, scheme, basis, reason FROM employer_schemes")}
    except sqlite3.OperationalError:
        return {}


def row(conn, listing_id: int) -> dict | None:
    try:
        r = conn.execute("SELECT scheme, basis, reason FROM employer_schemes WHERE listing_id=?", (listing_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return {"scheme": r[0], "basis": r[1], "reason": r[2]} if r else None


def exposed(stored: dict | None, listing=None, ai: dict | None = None) -> dict:
    """{employer_scheme, employer_scheme_basis, employer_scheme_reason} for the read layer: the stored row (a `none`
    set by hand gives scheme None, basis "human"); computed from `listing` / `ai` when there is no row and the
    database has no table yet (`stored` False)."""
    v = stored if stored else (resolve(listing, ai) if stored is False and listing is not None else None)
    if not v:
        return {"employer_scheme": None, "employer_scheme_basis": None, "employer_scheme_reason": None}
    scheme = v["scheme"] if v["scheme"] in SCHEMES else None
    return {"employer_scheme": scheme, "employer_scheme_basis": v["basis"], "employer_scheme_reason": v["reason"]}


def _has_field(data: str) -> bool:
    return '"employer_scheme"' in data


def _sheet(conn, listing_id: int) -> dict | None:
    try:
        r = conn.execute("SELECT data FROM enrichments WHERE listing_id=? AND status='ok' AND data IS NOT NULL",
                         (listing_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if not r or not _has_field(r[0]):
        return None
    try:
        return json.loads(r[0])
    except ValueError:
        return None


def _write(conn, listing_id: int, verdict: dict | None, current: dict | None, now: str) -> bool:
    if current is not None and current["basis"] == "human":
        return False                         # set by hand: kept
    if verdict is None:
        if current is None:
            return False
        conn.execute("DELETE FROM employer_schemes WHERE listing_id=? AND basis<>'human'", (listing_id,))
        return True
    if current is not None and current == verdict:
        return False
    conn.execute("INSERT INTO employer_schemes(listing_id, scheme, basis, reason, rule_version, decided_at) "
                 "VALUES (?,?,?,?,?,?) ON CONFLICT(listing_id) DO UPDATE SET scheme=excluded.scheme, "
                 "basis=excluded.basis, reason=excluded.reason, rule_version=excluded.rule_version, "
                 "decided_at=excluded.decided_at",
                 (listing_id, verdict["scheme"], verdict["basis"], verdict["reason"], RULE_VERSION, now))
    return True


def refresh_one(conn, listing_id: int, now: str | None = None) -> str | None:
    """Recompute and store the verdict of one listing inside the caller's transaction (no commit). Returns the
    scheme in force (None: not flagged, or no such listing / table). Never raises on an older database."""
    try:
        r = conn.execute("SELECT title, description FROM listings WHERE id=?", (listing_id,)).fetchone()
        if r is None:
            return None
        cur = row(conn, listing_id)
        if cur is not None and cur["basis"] == "human":
            return cur["scheme"] if cur["scheme"] in SCHEMES else None
        verdict = resolve({"title": r[0], "description": r[1]}, _sheet(conn, listing_id))
        _write(conn, listing_id, verdict, cur, now or utcnow())
        return verdict["scheme"] if verdict else None
    except sqlite3.OperationalError:
        return None


def refresh_all(conn, now: str | None = None) -> dict:
    """Verdict of every listing, written where it changed, in short transactions (live database). Creates the table
    when needed. Returns {"listings", "changed", "counts": {source: {scheme: {basis: n}}}}."""
    conn.executescript(DDL)
    now = now or utcnow()
    current = rows(conn)
    sheets = {}
    try:
        for lid, data in conn.execute("SELECT listing_id, data FROM enrichments WHERE status='ok' AND data IS NOT NULL"):
            if _has_field(data):
                try:
                    sheets[lid] = json.loads(data)
                except ValueError:
                    pass
    except sqlite3.OperationalError:
        pass
    todo, n = [], 0
    for lid, title, description in conn.execute("SELECT id, title, description FROM listings").fetchall():
        n += 1
        cur = current.get(lid)
        if cur is not None and cur["basis"] == "human":
            continue
        verdict = resolve({"title": title, "description": description}, sheets.get(lid))
        if cur != verdict:
            todo.append((lid, verdict, cur))
    for k in range(0, len(todo), 200):
        for lid, verdict, cur in todo[k:k + 200]:
            _write(conn, lid, verdict, cur, now)
        conn.commit()
    return {"listings": n, "changed": len(todo), "counts": counts(conn)}


def set_human(conn, listing_id: int, scheme: str | None, note: str | None = None, now: str | None = None) -> dict | None:
    """Decision by hand: `scheme` reserved | probable | none, or None ("auto") to give the listing back to the rule.
    Returns the row in force ({scheme, basis, reason}; {"scheme": None} when not flagged), None when the listing
    does not exist."""
    if scheme is not None and scheme not in HUMAN_SCHEMES:
        raise ValueError(f"scheme must be one of {', '.join(HUMAN_SCHEMES)} or auto")
    conn.executescript(DDL)
    if conn.execute("SELECT 1 FROM listings WHERE id=?", (listing_id,)).fetchone() is None:
        return None
    now = now or utcnow()
    if scheme is None:
        conn.execute("DELETE FROM employer_schemes WHERE listing_id=? AND basis='human'", (listing_id,))
        refresh_one(conn, listing_id, now)
    else:
        conn.execute("INSERT OR REPLACE INTO employer_schemes(listing_id, scheme, basis, reason, rule_version, decided_at) "
                     "VALUES (?,?,?,?,?,?)",
                     (listing_id, scheme, "human", (note or "décidé à la main")[:200], RULE_VERSION, now))
    conn.commit()
    return row(conn, listing_id) or {"scheme": None, "basis": None, "reason": None}


def counts(conn) -> dict:
    """{source: {scheme: {basis: n}}} of the stored rows ({} without the table)."""
    out: dict = {}
    try:
        for source, scheme, basis, n in conn.execute(
                "SELECT l.source, e.scheme, e.basis, COUNT(*) FROM employer_schemes e JOIN listings l ON l.id = e.listing_id "
                "GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"):
            out.setdefault(source, {}).setdefault(scheme, {})[basis] = n
    except sqlite3.OperationalError:
        pass
    return out
