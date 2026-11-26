"""dashboard.db: one scoring formula per member, shared listing status, notes thread, per-member favourites and answers, short codes,
shared contact rating. Everything about a listing is keyed by source + source_id, so it survives a rebuild of the main database.

The members of the household are the table `members` (docs/ARCHITECTURE.md §2.1, written by dash/auth.py and
dash/members_api.py). The columns still called `profile` hold a member id. The former table `profiles` is frozen: only
the one-time migrations read it."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

STATUSES = ("nouveau", "a_contacter", "contacte", "visite_prevue", "visite", "ecarte", "candidate")
LEGACY_PROFILES = ("p1", "p2")               # the two profiles of the version without accounts (migration only)
LEGACY_NAMES = {"p1": "Membre 1", "p2": "Membre 2"}
# tables of the version without accounts: a database with a row in one of them gets the members p1 and p2
LEGACY_DATA_TABLES = ("listing_state", "favourites", "notes", "formulas", "answers", "duels", "status_history",
                      "contact_ratings", "settings")
DUEL_CHOICES = ("a", "b", "tie", "none", "skip")
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"       # no 0/o, 1/i/l
DDL = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS listing_state (
    source TEXT NOT NULL, source_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'nouveau', notes TEXT NOT NULL DEFAULT '', favourite INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL, PRIMARY KEY (source, source_id));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, name TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS favourites (profile TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (profile, source, source_id));
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, source_id TEXT NOT NULL,
    profile TEXT, text TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS short_codes (code TEXT PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL, UNIQUE (source, source_id));
CREATE TABLE IF NOT EXISTS duels (id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, at TEXT NOT NULL,
    a_key TEXT NOT NULL, b_key TEXT NOT NULL, choice TEXT NOT NULL, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answers (profile TEXT NOT NULL, question TEXT NOT NULL, value TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (profile, question));
CREATE TABLE IF NOT EXISTS formulas (profile TEXT PRIMARY KEY, settings TEXT NOT NULL, base TEXT, state TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contact_ratings (source TEXT NOT NULL, source_id TEXT NOT NULL, rating INTEGER NOT NULL, profile TEXT, at TEXT NOT NULL,
    PRIMARY KEY (source, source_id));
CREATE TABLE IF NOT EXISTS status_history (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, source_id TEXT NOT NULL,
    status TEXT NOT NULL, profile TEXT, at TEXT, origin TEXT NOT NULL DEFAULT 'live');
CREATE INDEX IF NOT EXISTS status_history_key ON status_history(source, source_id, id);
"""
FORMULA_STATES = ("copy", "recomputed", "settled")


_lock = threading.Lock()
_ready: set[str] = set()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(DDL)
    if str(path) not in _ready:
        with _lock:                                   # schema upgrades once per process, never two threads at a time
            if not conn.execute("SELECT 1 FROM meta WHERE key='profiles_v1'").fetchone():
                _migrate(conn)
            conn.commit()
            have = {r[1] for r in conn.execute("PRAGMA table_info(duels)")}
            for col in ("reason_text", "chips", "mapping"):      # why a duel was answered that way (added later)
                if col not in have:
                    try:
                        conn.execute(f"ALTER TABLE duels ADD COLUMN {col} TEXT")
                    except sqlite3.OperationalError:              # added meanwhile by another process
                        pass
            conn.commit()
            if not conn.execute("SELECT 1 FROM meta WHERE key='status_history_v1'").fetchone():
                _backfill_history(conn)
            from . import schema                          # members, identities, sessions… and their migrations (§2.4)
            schema.migrate(conn, path)
            with conn:                                    # a profile without a name: a neutral one, never a first name
                for pid, name in LEGACY_NAMES.items():
                    conn.execute("UPDATE members SET display_name=? WHERE id=? AND display_name=id", (name, pid))
            _ready.add(str(path))
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Once: a database of the single-user version gets the two profiles p1 and p2 (they become the members p1 and p2,
    schema.members_v1) and its data is carried over. Status stays shared. The old shared favourites go to BOTH
    profiles (each can then unstar); the old single note becomes the first entry of the notes thread, without an
    author. The old columns are left as they are. A new database gets no profile at all (its members come from the
    invitations)."""
    now = _now()
    legacy = any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in LEGACY_DATA_TABLES)
    with conn:
        if legacy:
            for pid, name in LEGACY_NAMES.items():
                conn.execute("INSERT OR IGNORE INTO profiles(id, name, updated_at) VALUES (?, ?, ?)", (pid, name, now))
        for r in conn.execute("SELECT * FROM listing_state").fetchall():
            if r["favourite"]:
                for p in LEGACY_PROFILES:
                    conn.execute("INSERT OR IGNORE INTO favourites(profile, source, source_id, at) VALUES (?,?,?,?)",
                                 (p, r["source"], r["source_id"], r["updated_at"]))
            if (r["notes"] or "").strip():
                conn.execute("INSERT INTO notes(source, source_id, profile, text, at) VALUES (?,?,NULL,?,?)",
                             (r["source"], r["source_id"], r["notes"], r["updated_at"]))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('profiles_v1', ?)", (now,))


# ---- status history: one row per change of the shared status of a publication (who, when). Keyed by source +
# source_id like the statuses, so the publications of one flat merge (the page reads them together) and survive a
# regrouping. origin: 'live' (written by a change made in the page), 'backfill' (a status found without a history row:
# set before the history existed, or by code that did not record it; author unknown, time = listing_state.updated_at,
# i.e. the last time that status was written).
def _backfill_history(conn: sqlite3.Connection) -> None:
    """Once: every status other than 'nouveau' already stored gets a history row (author unknown, its updated_at)."""
    with conn:
        conn.execute("INSERT INTO status_history(source, source_id, status, profile, at, origin) "
                     "SELECT s.source, s.source_id, s.status, NULL, s.updated_at, 'backfill' FROM listing_state s WHERE s.status != 'nouveau' "
                     "AND NOT EXISTS (SELECT 1 FROM status_history h WHERE h.source=s.source AND h.source_id=s.source_id)")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('status_history_v1', ?)", (_now(),))


def _last_history(conn, source: str, source_id: str, n: int = 1) -> list:
    return conn.execute("SELECT * FROM status_history WHERE source=? AND source_id=? ORDER BY id DESC LIMIT ?", (source, source_id, n)).fetchall()


def _reconcile(conn, row, source: str, source_id: str) -> None:
    """A stored status that the history does not end with (written by older code, or by hand): recorded first, author
    unknown, at its updated_at, so the change about to be written does not erase what it replaces."""
    if row is None:
        return
    last = _last_history(conn, source, source_id)
    if (last and last[0]["status"] != row["status"]) or (not last and row["status"] != "nouveau"):
        conn.execute("INSERT INTO status_history(source, source_id, status, profile, at, origin) VALUES (?,?,?,NULL,?,'backfill')",
                     (source, source_id, row["status"], row["updated_at"]))


def get_status_history(path: Path) -> dict:
    """{"history": {"source:source_id": [{status, profile (null: unknown), at}, ...oldest first]}}. A publication whose
    stored status is not the last one of its history (changed by code that does not record it) gets that status as a
    last entry, author unknown, at its updated_at (read only: not stored)."""
    conn = connect(path)
    try:
        out: dict[str, list] = {}
        for r in conn.execute("SELECT * FROM status_history ORDER BY id"):
            out.setdefault(f"{r['source']}:{r['source_id']}", []).append({"status": r["status"], "profile": r["profile"], "at": r["at"]})
        for r in conn.execute("SELECT source, source_id, status, updated_at FROM listing_state"):
            k, cur = f"{r['source']}:{r['source_id']}", r["status"]
            log = out.get(k)
            if (log and log[-1]["status"] != cur) or (not log and cur != "nouveau"):
                out.setdefault(k, []).append({"status": cur, "profile": None, "at": r["updated_at"]})
        return {"history": out}
    finally:
        conn.close()


def get_settings(path: Path) -> dict:
    conn = connect(path)
    try:
        r = conn.execute("SELECT value, updated_at FROM settings WHERE key='scoring'").fetchone()
        return {"settings": json.loads(r["value"]) if r else None, "updated_at": r["updated_at"] if r else None}
    finally:
        conn.close()


def put_settings(path: Path, settings: dict) -> dict:
    conn = connect(path)
    try:
        now = _now()
        with conn:
            conn.execute("INSERT INTO settings(key, value, updated_at) VALUES ('scoring', ?, ?) ON CONFLICT(key) "
                         "DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                         (json.dumps(settings, ensure_ascii=False), now))
        return {"settings": settings, "updated_at": now}
    finally:
        conn.close()


# ---- one scoring formula per profile (weights, curves, likes, hard cuts): each profile's score is its own, never a
# blend. The former shared formula (settings 'scoring') is left as it is: a server still running the older code keeps
# reading and writing it, and it is what each profile started from.
#   settings   the profile's formula
#   base       the shared formula as it was when the profile got its copy (what "undo" goes back to)
#   state      "copy": still that copy, the profile's own answers not applied yet; "recomputed": recomputed by the
#              page from the profile's answers alone, the one-time notice not acknowledged yet; "settled": nothing pending
def _formula(r) -> dict:
    if not r:
        return {"settings": None, "base": None, "state": "settled", "updated_at": None}
    return {"settings": json.loads(r["settings"]), "base": json.loads(r["base"]) if r["base"] else None, "state": r["state"], "updated_at": r["updated_at"]}


def _formulas_walk_only(conn) -> int:
    """Migration, idempotent, run at every read of the formulas: the score's \"Accès Paris\" is always the walk + bus +
    public-transport time (owner, 13/11/2026). A stored formula (settings or its base) with paris.access = \"walk_bike\"
    gets \"walk\"; nothing else changes, not even updated_at (the page's conflict check compares states, not dates).
    Returns the number of rows rewritten."""
    def fix(text):
        if not text or '"walk_bike"' not in text:
            return None
        try:
            doc = json.loads(text)
        except ValueError:
            return None
        if isinstance(doc, dict) and isinstance(doc.get("paris"), dict) and doc["paris"].get("access") == "walk_bike":
            doc["paris"]["access"] = "walk"
            return json.dumps(doc, ensure_ascii=False)
        return None
    n = 0
    for r in conn.execute("SELECT profile, settings, base FROM formulas").fetchall():
        s, b = fix(r["settings"]), fix(r["base"])
        if s is not None or b is not None:
            with conn:
                conn.execute("UPDATE formulas SET settings=?, base=? WHERE profile=?", (s if s is not None else r["settings"], b if b is not None else r["base"], r["profile"]))
            n += 1
    return n


def get_formulas(path: Path) -> dict:
    """{member id: {settings, base, state, updated_at}}, every scoring member present (active, not viewer). The
    members p1 and p2 of the former version, without a formula, get once a COPY of the shared formula (so nothing
    jumps); any other member without a formula has settings null (the page's defaults)."""
    conn = connect(path)
    try:
        members = _member_ids(conn, scoring=True)
        have = {r["profile"] for r in conn.execute("SELECT profile FROM formulas")}
        missing = [p for p in members if p in LEGACY_PROFILES and p not in have]
        if missing:
            shared = conn.execute("SELECT value FROM settings WHERE key='scoring'").fetchone()
            if shared:
                now = _now()
                with conn:
                    for p in missing:      # OR IGNORE: another process may have made the copy meanwhile
                        conn.execute("INSERT OR IGNORE INTO formulas(profile, settings, base, state, updated_at) VALUES (?,?,?,'copy',?)",
                                     (p, shared["value"], shared["value"], now))
        _formulas_walk_only(conn)
        rows = {r["profile"]: r for r in conn.execute("SELECT * FROM formulas")}
        return {p: _formula(rows.get(p)) for p in members}
    finally:
        conn.close()


def put_formula(path: Path, profile: str, settings: dict, state: str | None = None, expect: str | None = None) -> dict:
    """Replace one profile's formula; the other profile's row is never touched. state: the new state (default: kept; "settled" for a
    first formula and for a copy the profile edits itself). expect: only write when the stored state is this one (two pages doing the same
    one-time step: the second one gets the stored formula back, "applied": false)."""
    conn = connect(path)
    try:
        now, value = _now(), json.dumps(settings, ensure_ascii=False)
        with conn:
            cur = conn.execute("SELECT * FROM formulas WHERE profile=?", (profile,)).fetchone()
            if expect is not None and (cur["state"] if cur else "settled") != expect:
                return {**_formula(cur), "profile": profile, "applied": False}
            if cur:
                conn.execute("UPDATE formulas SET settings=?, state=?, updated_at=? WHERE profile=?", (value, state or ("settled" if cur["state"] == "copy" else cur["state"]), now, profile))
            else:
                conn.execute("INSERT INTO formulas(profile, settings, base, state, updated_at) VALUES (?,?,NULL,?,?)", (profile, value, state or "settled", now))
            row = conn.execute("SELECT * FROM formulas WHERE profile=?", (profile,)).fetchone()
        return {**_formula(row), "profile": profile, "applied": True}
    finally:
        conn.close()


def _readonly(path: Path) -> sqlite3.Connection | None:
    """Read-only connection for the split of the list (never creates nor migrates the database); None when absent."""
    try:
        if not Path(path).exists():
            return None
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def stored_formulas(path: Path) -> list[dict] | None:
    """The settings every page may be scoring with: each profile's formula and the shared one (a profile without a
    formula gets a copy of it). None when one of them is unknown here (no database yet, nothing stored: the page then
    uses its built-in defaults, which the server does not know). Read-only: api/listings never writes."""
    conn = _readonly(path)
    if conn is None:
        return None
    try:
        shared = conn.execute("SELECT value FROM settings WHERE key='scoring'").fetchone()
        rows = {r["profile"]: r["settings"] for r in conn.execute("SELECT profile, settings FROM formulas")}
        if not shared:
            return None
        try:                                          # every stored formula but those of viewers and disabled members
            silent = {r[0] for r in conn.execute("SELECT id FROM members WHERE disabled_at IS NOT NULL "
                                                 "OR role = 'viewer'")}
        except sqlite3.Error:                         # no members table yet
            silent = set()
        out = [json.loads(shared["value"])] + [json.loads(v) for p, v in sorted(rows.items()) if v and p not in silent]
        return out if all(isinstance(f, dict) for f in out) else None
    except (sqlite3.Error, ValueError, TypeError):
        return None
    finally:
        conn.close()


def stated_keys(path: Path) -> set[str]:
    """Keys (source:source_id) of the listings somebody starred, annotated or gave a status. Read-only."""
    conn = _readonly(path)
    if conn is None:
        return set()
    out: set[str] = set()
    try:
        for table in ("listing_state", "favourites", "notes", "contact_ratings"):
            try:
                out.update(f"{r[0]}:{r[1]}" for r in conn.execute(f"SELECT source, source_id FROM {table}"))
            except sqlite3.Error:
                pass
        return out
    finally:
        conn.close()


def get_states(path: Path) -> dict:
    """{"source:source_id": {status (shared), favs: [profile ids], fav_at: {profile: time}, thread: [notes], updated_at}}.
    `favourite` and `notes` are kept for readers of the old shape."""
    conn = connect(path)
    try:
        out: dict[str, dict] = {}

        def entry(source, source_id):
            return out.setdefault(f"{source}:{source_id}", {"status": "nouveau", "favs": [], "fav_at": {}, "thread": [],
                                                           "updated_at": None, "favourite": False, "notes": ""})
        for r in conn.execute("SELECT * FROM listing_state"):
            e = entry(r["source"], r["source_id"]); e["status"] = r["status"]; e["updated_at"] = r["updated_at"]
        for r in conn.execute("SELECT * FROM favourites ORDER BY profile"):
            e = entry(r["source"], r["source_id"]); e["favs"].append(r["profile"]); e["fav_at"][r["profile"]] = r["at"]; e["favourite"] = True
        for r in conn.execute("SELECT * FROM notes ORDER BY id"):
            e = entry(r["source"], r["source_id"])
            e["thread"].append({"id": r["id"], "profile": r["profile"], "text": r["text"], "at": r["at"]}); e["notes"] = r["text"]
        return out
    finally:
        conn.close()


def put_status(path: Path, source: str, source_id: str, status: str, profile: str | None = None, undo: bool = False) -> dict:
    """Shared status of one publication. A change (new status differs from the stored one) adds a history row with the
    profile that made it (None: unknown) and the time. undo: the change being cancelled is the last row of the history
    and it goes back to the status before it: that row is deleted instead (the former streak keeps its author and date)."""
    conn = connect(path)
    try:
        now = _now()
        with conn:
            row = conn.execute("SELECT status, updated_at FROM listing_state WHERE source=? AND source_id=?", (source, source_id)).fetchone()
            _reconcile(conn, row, source, source_id)
            prev = row["status"] if row else "nouveau"
            conn.execute("INSERT INTO listing_state(source, source_id, status, updated_at) VALUES (?,?,?,?) "
                         "ON CONFLICT(source, source_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at",
                         (source, source_id, status, now))
            if status != prev:
                last = _last_history(conn, source, source_id, 2)
                if undo and last and last[0]["status"] == prev and ((len(last) > 1 and last[1]["status"] == status) or (len(last) == 1 and status == "nouveau")):
                    conn.execute("DELETE FROM status_history WHERE id=?", (last[0]["id"],))
                else:
                    conn.execute("INSERT INTO status_history(source, source_id, status, profile, at, origin) VALUES (?,?,?,?,?,'live')",
                                 (source, source_id, status, profile, now))
        return {"status": status, "updated_at": now, "profile": profile}
    finally:
        conn.close()


def set_favourite(path: Path, profile: str, source: str, source_id: str, on: bool) -> dict:
    conn = connect(path)
    try:
        now = _now()
        with conn:
            if on:
                conn.execute("INSERT OR IGNORE INTO favourites(profile, source, source_id, at) VALUES (?,?,?,?)", (profile, source, source_id, now))
            else:
                conn.execute("DELETE FROM favourites WHERE profile=? AND source=? AND source_id=?", (profile, source, source_id))
        return {"profile": profile, "on": bool(on), "at": now}
    finally:
        conn.close()


def add_note(path: Path, profile: str | None, source: str, source_id: str, text: str) -> dict:
    conn = connect(path)
    try:
        now = _now()
        with conn:
            cur = conn.execute("INSERT INTO notes(source, source_id, profile, text, at) VALUES (?,?,?,?,?)", (source, source_id, profile, text, now))
        return {"id": cur.lastrowid, "profile": profile, "text": text, "at": now}
    finally:
        conn.close()


def get_note(path: Path, note_id: int) -> dict | None:
    conn = connect(path)
    try:
        r = conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def delete_note(path: Path, note_id: int) -> bool:
    conn = connect(path)
    try:
        with conn:
            return conn.execute("DELETE FROM notes WHERE id=?", (note_id,)).rowcount > 0
    finally:
        conn.close()


# ---- contact rating: ONE rating out of 5 per flat, common to both profiles (either may set, change or clear it: the
# last write wins, and who wrote it and when is kept). Keyed by source + source_id like the stars and the statuses.
def get_contact(path: Path) -> dict:
    """{"ratings": {"source:source_id": {rating 1..5, profile (who set it last), at}}}."""
    conn = connect(path)
    try:
        return {"ratings": {f"{r['source']}:{r['source_id']}": {"rating": r["rating"], "profile": r["profile"], "at": r["at"]}
                            for r in conn.execute("SELECT * FROM contact_ratings")}}
    finally:
        conn.close()


def set_rating(path: Path, profile: str | None, items: list[tuple[str, str]], rating: int, at: str | None = None) -> dict:
    """The shared rating of one flat = of every publication of it (items), in one transaction. 0 clears it.
    `at`: only when a change is undone (the rating comes back with its author and its date)."""
    conn = connect(path)
    try:
        now = at or _now()
        with conn:
            for source, source_id in items:
                if rating:
                    conn.execute("INSERT INTO contact_ratings(source, source_id, rating, profile, at) VALUES (?,?,?,?,?) ON CONFLICT(source, source_id) "
                                 "DO UPDATE SET rating=excluded.rating, profile=excluded.profile, at=excluded.at", (source, source_id, rating, profile, now))
                else:
                    conn.execute("DELETE FROM contact_ratings WHERE source=? AND source_id=?", (source, source_id))
        return {"rating": rating, "profile": profile if rating else None, "at": now if rating else None}
    finally:
        conn.close()


# ---- members (the former "profiles")
def _member_ids(conn, scoring: bool = False) -> list[str]:
    sql = "SELECT id FROM members WHERE disabled_at IS NULL" + (" AND role != 'viewer'" if scoring else "")
    return [r[0] for r in conn.execute(sql + " ORDER BY created_at, id")]


def member_ids(path: Path, scoring: bool = False) -> list[str]:
    """Ids of the active members, oldest first; scoring=True leaves the viewers out (they have no formula)."""
    conn = connect(path)
    try:
        return _member_ids(conn, scoring)
    finally:
        conn.close()


def all_member_ids(path: Path) -> set[str]:
    """Every member id ever created, disabled ones included."""
    conn = connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT id FROM members")}
    finally:
        conn.close()


def get_members(path: Path) -> list[dict]:
    """Every member (disabled ones included), oldest first: rows of the table members."""
    conn = connect(path)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM members ORDER BY created_at, id")]
    finally:
        conn.close()


def get_profiles(path: Path) -> list[dict]:
    """[{id, name}] of the active members (legacy shape of api/profiles)."""
    conn = connect(path)
    try:
        return [{"id": r["id"], "name": r["display_name"]} for r in
                conn.execute("SELECT * FROM members WHERE disabled_at IS NULL ORDER BY created_at, id")]
    finally:
        conn.close()


def rename_profile(path: Path, pid: str, name: str) -> dict:
    conn = connect(path)
    try:
        with conn:
            conn.execute("UPDATE members SET display_name=?, updated_at=? WHERE id=?", (name, _now(), pid))
        return {"id": pid, "name": name}
    finally:
        conn.close()


# ---- short codes: a stable short link per listing (keyed by source + source_id, so it survives a rebuild)
def _code(source: str, source_id: str, length: int) -> str:
    n = int.from_bytes(hashlib.sha256(f"{source}:{source_id}".encode()).digest()[:10], "big")
    out = ""
    for _ in range(length):
        n, r = divmod(n, len(CODE_ALPHABET)); out += CODE_ALPHABET[r]
    return out


def ensure_codes(path: Path, keys: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Code of every (source, source_id), created when missing. 6 characters, longer only on a collision."""
    conn = connect(path)
    try:
        known = {(r["source"], r["source_id"]): r["code"] for r in conn.execute("SELECT * FROM short_codes")}
        taken = set(known.values())
        new = []
        for k in keys:
            if k in known:
                continue
            length = 6
            while (code := _code(k[0], k[1], length)) in taken:
                length += 1
            known[k] = code; taken.add(code); new.append((code, k[0], k[1]))
        if new:
            with conn:
                conn.executemany("INSERT OR IGNORE INTO short_codes(code, source, source_id) VALUES (?,?,?)", new)
        return known
    finally:
        conn.close()


def resolve_code(path: Path, code: str) -> tuple[str, str] | None:
    conn = connect(path)
    try:
        r = conn.execute("SELECT source, source_id FROM short_codes WHERE code=?", (code,)).fetchone()
        return (r["source"], r["source_id"]) if r else None
    finally:
        conn.close()


# ---- answers of the Questions page: one row per profile and question, the last answer wins
# value: euros a month (number), "must" (indispensable) or "skip". The duels tables above are kept but no longer used.
def get_answers(path: Path) -> dict:
    """{member id: {question id: {"value": number | "must" | "skip", "at": time}}} with every scoring member present."""
    conn = connect(path)
    try:
        out: dict[str, dict] = {p: {} for p in _member_ids(conn, scoring=True)}
        for r in conn.execute("SELECT * FROM answers ORDER BY profile, question"):
            out.setdefault(r["profile"], {})[r["question"]] = {"value": json.loads(r["value"]), "at": r["at"]}
        return out
    finally:
        conn.close()


def set_answer(path: Path, profile: str, question: str, value) -> dict:
    """value None deletes the answer."""
    conn = connect(path)
    try:
        now = _now()
        with conn:
            if value is None:
                conn.execute("DELETE FROM answers WHERE profile=? AND question=?", (profile, question))
            else:
                conn.execute("INSERT INTO answers(profile, question, value, at) VALUES (?,?,?,?) ON CONFLICT(profile, question) "
                             "DO UPDATE SET value=excluded.value, at=excluded.at", (profile, question, json.dumps(value), now))
        return {"profile": profile, "question": question, "value": value, "at": now}
    finally:
        conn.close()


# ---- duels
def add_duel(path: Path, profile: str, a_key: str, b_key: str, choice: str, snapshot: dict) -> dict:
    conn = connect(path)
    try:
        now = _now()
        with conn:
            cur = conn.execute("INSERT INTO duels(profile, at, a_key, b_key, choice, snapshot) VALUES (?,?,?,?,?,?)",
                               (profile, now, a_key, b_key, choice, json.dumps(snapshot, ensure_ascii=False)))
        return {"id": cur.lastrowid, "profile": profile, "at": now, "a_key": a_key, "b_key": b_key, "choice": choice, "snapshot": snapshot,
                "reason_text": "", "chips": [], "mapping": None}
    finally:
        conn.close()


def _duel(r) -> dict:
    return {"id": r["id"], "profile": r["profile"], "at": r["at"], "a_key": r["a_key"], "b_key": r["b_key"], "choice": r["choice"],
            "snapshot": json.loads(r["snapshot"]), "reason_text": r["reason_text"] or "",
            "chips": json.loads(r["chips"]) if r["chips"] else [], "mapping": json.loads(r["mapping"]) if r["mapping"] else None}


def get_duels(path: Path) -> list[dict]:
    conn = connect(path)
    try:
        return [_duel(r) for r in conn.execute("SELECT * FROM duels ORDER BY id")]
    finally:
        conn.close()


def set_duel_reason(path: Path, duel_id: int, profile: str, text: str, chips: list[str]) -> dict | None:
    """The optional "why" of a duel: raw free text + shortcut chips. Only the profile that answered can set it."""
    conn = connect(path)
    try:
        with conn:
            n = conn.execute("UPDATE duels SET reason_text=?, chips=? WHERE id=? AND profile=?",
                             (text, json.dumps(chips, ensure_ascii=False), duel_id, profile)).rowcount
        r = conn.execute("SELECT * FROM duels WHERE id=?", (duel_id,)).fetchone()
        return _duel(r) if n and r else None
    finally:
        conn.close()


def set_duel_mapping(path: Path, duel_id: int, mapping: list[dict]) -> dict | None:
    """Written by the separate analysis job: what the free text means, as criteria or new themes."""
    conn = connect(path)
    try:
        with conn:
            n = conn.execute("UPDATE duels SET mapping=? WHERE id=?", (json.dumps(mapping, ensure_ascii=False), duel_id)).rowcount
        r = conn.execute("SELECT * FROM duels WHERE id=?", (duel_id,)).fetchone()
        return _duel(r) if n and r else None
    finally:
        conn.close()


def delete_duel(path: Path, duel_id: int, profile: str) -> bool:
    conn = connect(path)
    try:
        with conn:
            return conn.execute("DELETE FROM duels WHERE id=? AND profile=?", (duel_id, profile)).rowcount > 0
    finally:
        conn.close()
