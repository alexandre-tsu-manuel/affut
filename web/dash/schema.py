"""New tables of dashboard.db (members, identities, invitations, sessions, api_tokens, household_settings, destinations,
jobs, custom_criteria) and the one-time migrations of the dashboard side. docs/ARCHITECTURE.md §2.1 and §2.4.

    schema.ensure(conn)                     # the DDL, idempotent
    schema.migrate(conn, db_path)           # backup_v1, members_v1, household_v1, capture_members_v1

Called by userdb.connect. Each step is guarded by a flag of `meta` (the profiles_v1 pattern): a step replayed does
nothing. Standalone module (no relative import): app/tests load it by path.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

_APP = Path(__file__).resolve().parents[2] / "app"
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS members (
    id           TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    color        INTEGER NOT NULL,
    email        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    disabled_at  TEXT,
    language     TEXT
);

CREATE TABLE IF NOT EXISTS identities (
    provider      TEXT NOT NULL,
    subject       TEXT NOT NULL,
    issuer        TEXT NOT NULL,
    member_id     TEXT NOT NULL REFERENCES members(id),
    email         TEXT,
    email_verified INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_login_at TEXT,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS identities_member ON identities(member_id);

CREATE TABLE IF NOT EXISTS invitations (
    id          TEXT PRIMARY KEY,
    token_hash  TEXT NOT NULL UNIQUE,
    role        TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    email       TEXT,
    member_id   TEXT REFERENCES members(id),
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    used_by     TEXT,
    revoked_at  TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id_hash      TEXT PRIMARY KEY,
    public_id    TEXT NOT NULL UNIQUE,
    member_id    TEXT NOT NULL REFERENCES members(id),
    provider     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    user_agent   TEXT
);
CREATE INDEX IF NOT EXISTS sessions_member ON sessions(member_id);

CREATE TABLE IF NOT EXISTS api_tokens (
    id           TEXT PRIMARY KEY,
    token_hash   TEXT NOT NULL UNIQUE,
    prefix       TEXT NOT NULL,
    member_id    TEXT NOT NULL REFERENCES members(id),
    label        TEXT NOT NULL,
    scopes       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_used_at TEXT,
    expires_at   TEXT,
    revoked_at   TEXT
);
CREATE INDEX IF NOT EXISTS api_tokens_member ON api_tokens(member_id);

CREATE TABLE IF NOT EXISTS household_settings (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    data       TEXT NOT NULL,
    revision   INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS destinations (
    id            TEXT PRIMARY KEY,
    label         TEXT NOT NULL,
    lat           REAL NOT NULL,
    lon           REAL NOT NULL,
    address       TEXT,
    mode          TEXT NOT NULL CHECK (mode IN ('drive', 'transit', 'bike')),
    members       TEXT NOT NULL DEFAULT '[]',
    max_minutes   INTEGER,
    role          TEXT NOT NULL CHECK (role IN ('score', 'cut', 'info')),
    transit_stops TEXT,
    position      INTEGER NOT NULL,
    geo_rev       INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    archived_at   TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,
    payload      TEXT NOT NULL,
    dedup_key    TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'done', 'failed')),
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    error        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_pending ON jobs(dedup_key) WHERE state = 'pending';

CREATE TABLE IF NOT EXISTS custom_criteria (
    id             TEXT PRIMARY KEY,
    label          TEXT NOT NULL,
    phrase         TEXT NOT NULL,
    grp            TEXT NOT NULL DEFAULT 'Logement',
    answer         TEXT NOT NULL CHECK (answer IN ('tri', 'scale')),
    polarity       TEXT NOT NULL CHECK (polarity IN ('good', 'bad')),
    method         TEXT NOT NULL CHECK (method IN ('model', 'keyword', 'field', 'poi')),
    spec           TEXT NOT NULL DEFAULT '{}',
    uses_photos    INTEGER NOT NULL DEFAULT 0,
    cut_default    INTEGER NOT NULL DEFAULT 0,
    default_weight REAL NOT NULL DEFAULT 4,
    version        TEXT NOT NULL,
    state          TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'off')),
    position       INTEGER NOT NULL,
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    archived_at    TEXT
);

-- Criteria written on the server, in <criteria_dir>/<slug>/ (docs/ARCHITECTURE.md §8.4). A read-only copy for
-- the page, written by `critlocal.sync` only: `def` is the validated criterion.toml as JSON, never the code, and no
-- row ever names a file that is loaded. `removed_at`: the folder left the disk (the criterion is no longer served).
CREATE TABLE IF NOT EXISTS local_criteria (
    id          TEXT PRIMARY KEY,
    slug        TEXT NOT NULL,
    version     TEXT,
    state       TEXT NOT NULL DEFAULT 'active',
    position    INTEGER NOT NULL DEFAULT 0,
    def         TEXT NOT NULL DEFAULT '{}',
    source_hash TEXT,
    error       TEXT,
    synced_at   TEXT NOT NULL,
    removed_at  TEXT
);
"""

FLAGS = ("backup_v1", "members_v1", "household_v1", "capture_members_v1")
MEMBER_COLORS = {"p1": 0, "p2": 1}
# tables whose rows are the household's own data: a database without any row in them is new, nothing to back up
USER_TABLES = ("profiles", "listing_state", "favourites", "notes", "formulas", "answers", "duels", "status_history",
               "captures", "settings")
CAPTURE_TABLES = ("capture_walks", "capture_gone", "capture_walk_start")      # those with a basic `login` column
log = logging.getLogger("affut.migrate")


class MigrationError(RuntimeError):
    pass


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure(conn: sqlite3.Connection) -> None:
    """Create the tables of §2.1 when missing (no other change)."""
    from appart import assistant              # the assistant's conversation (§14): its DDL lives with its queue
    conn.executescript(DDL)
    assistant.ensure_schema(conn)
    # added later: the language a member chose for the page (NULL: the browser's, dash/lang.py)
    if "language" not in _columns(conn, "members"):
        try:
            conn.execute("ALTER TABLE members ADD COLUMN language TEXT")
        except sqlite3.OperationalError:              # added meanwhile by another process
            pass


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _flag(conn, key: str) -> bool:
    return conn.execute("SELECT 1 FROM meta WHERE key = ?", (key,)).fetchone() is not None


def _set_flag(conn, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))


def _has_user_data(conn) -> bool:
    have = _tables(conn)
    return any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in USER_TABLES if t in have)


def backup(conn: sqlite3.Connection, backup_dir: Path, now: str) -> Path:
    """A copy of the database by the SQLite backup API: <backup_dir>/dashboard-YYYYMMDD-HHMMSS.db (mode 0600)."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.replace("-", "").replace(":", "").replace("T", "-").rstrip("Z")
    dest = backup_dir / f"dashboard-{stamp}.db"
    n = 1
    while dest.exists():
        dest = backup_dir / f"dashboard-{stamp}-{n}.db"
        n += 1
    out = sqlite3.connect(str(dest))
    try:
        conn.backup(out)
    finally:
        out.close()
    dest.chmod(0o600)
    return dest


def _backup_dir(deploy, db_path: Path | None) -> Path:
    """[paths] backup_dir of affut.toml (default <var_dir>/backup, whatever directory dashboard.db is in: a migrated
    installation keeps its database where it was). Without a deploy only (tests), next to the database."""
    if deploy is not None:
        return deploy.path("backup_dir")
    return Path(db_path).resolve().parent / "backup"


def _members_v1(conn, now: str) -> None:
    if "profiles" not in _tables(conn):
        return
    for r in conn.execute("SELECT id, name FROM profiles ORDER BY id").fetchall():
        pid, name = r[0], r[1]
        conn.execute("INSERT OR IGNORE INTO members(id, display_name, role, color, email, created_at, updated_at) "
                     "VALUES (?, ?, 'member', ?, NULL, ?, ?)",
                     (pid, name or pid, MEMBER_COLORS.get(pid, len(MEMBER_COLORS) % 8), now, now))


def write_seed(conn, settings: dict, destinations: list[dict], now: str, by: str = "seed",
               custom: list[dict] | None = None) -> None:
    """household_settings row 1 (revision 1), the destinations and the custom criteria ([[household.custom_criteria]],
    as in the seed: id derived from the label when absent) of a seed, in the caller's transaction."""
    conn.execute("INSERT INTO household_settings(id, data, revision, updated_at, updated_by) VALUES (1, ?, 1, ?, ?)",
                 (json.dumps(settings, ensure_ascii=False, separators=(",", ":")), now, by))
    for i, d in enumerate(destinations):
        conn.execute(
            "INSERT OR IGNORE INTO destinations(id, label, lat, lon, address, mode, members, max_minutes, role, "
            "transit_stops, position, geo_rev, created_at, updated_at, archived_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)",
            (d["id"], d["label"], float(d["lat"]), float(d["lon"]), d.get("address"), d["mode"],
             json.dumps(d.get("members") or []), d.get("max_minutes"), d["role"],
             json.dumps(d["transit_stops"]) if d.get("transit_stops") else None, d.get("position", i), now, now))
    if custom:
        from appart import household
        taken = {r[0] for r in conn.execute("SELECT id FROM custom_criteria")}       # an id is never reused
        cols = household.CUSTOM_COLUMNS
        for r in household.custom_rows(custom, by, now, taken):
            conn.execute(f"INSERT OR IGNORE INTO custom_criteria({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(r[k] for k in cols))


def _household_v1(conn, deploy, now: str) -> None:
    if conn.execute("SELECT 1 FROM household_settings").fetchone():
        return
    from appart import household
    settings, dests = household.seed(deploy)
    write_seed(conn, settings, dests, now, custom=household.seed_custom_list(deploy))


def _capture_members_ready(conn) -> bool:
    have = _tables(conn)
    return all("member_id" in _columns(conn, t) for t in ("captures",) + CAPTURE_TABLES if t in have)


def _login_map(conn, deploy) -> tuple[dict[str, str], dict[str, str]]:
    """`[auth.legacy_basic.logins]` (basic login -> member id), read whatever `enabled` says: it is data that tells who
    sent the rows recorded under a login, never an access (legacy_ok checks `enabled`). Split into the logins whose
    member exists and those naming no member (their rows are left without member, never guessed)."""
    raw = ((deploy.raw.get("auth") or {}).get("legacy_basic") or {}) if deploy is not None else {}
    logins = {str(k): str(v) for k, v in (raw.get("logins") or {}).items()}
    members = {r[0] for r in conn.execute("SELECT id FROM members")}
    return ({k: v for k, v in logins.items() if v in members}, {k: v for k, v in logins.items() if v not in members})


def _login_tables(conn) -> list[str]:
    have = _tables(conn)
    return [t for t in CAPTURE_TABLES if t in have and {"login", "member_id"} <= _columns(conn, t)]


def _attribute_logins(conn, mapped: dict[str, str]) -> dict[str, int]:
    """member_id of the capture rows still without one, from their basic login. Returns the rows filled per login."""
    filled: dict[str, int] = {}
    for t in _login_tables(conn):
        for login, member in mapped.items():
            n = conn.execute(f"UPDATE {t} SET member_id = ? WHERE member_id IS NULL AND login = ?", (member, login)).rowcount
            if n:
                filled[login] = filled.get(login, 0) + n
    return filled


def _capture_members_v1(conn, deploy) -> None:
    """captures.member_id <- captures.profile when it is a member; capture_walks, capture_gone, capture_walk_start:
    member_id <- the member of their `login` in [auth.legacy_basic.logins]. Rows left without member are logged."""
    have = _tables(conn)
    if "captures" in have and "profile" in _columns(conn, "captures"):
        conn.execute("UPDATE captures SET member_id = profile WHERE member_id IS NULL "
                     "AND profile IN (SELECT id FROM members)")
        for profile, n in conn.execute("SELECT profile, COUNT(*) FROM captures WHERE member_id IS NULL "
                                       "AND profile IS NOT NULL GROUP BY profile ORDER BY profile").fetchall():
            log.warning("capture_members_v1: profile %r is not a member; %d capture(s) left without member", profile, n)
    mapped, unknown = _login_map(conn, deploy)
    _attribute_logins(conn, mapped)
    left: dict[str, int] = {}
    for t in _login_tables(conn):
        for login, n in conn.execute(f"SELECT login, COUNT(*) FROM {t} WHERE member_id IS NULL AND login IS NOT NULL "
                                     "GROUP BY login").fetchall():
            left[login] = left.get(login, 0) + n
    for login, n in sorted(left.items()):
        why = (f"maps to {unknown[login]!r}, which is not a member" if login in unknown
               else "is not in [auth.legacy_basic.logins]")
        log.warning("capture_members_v1: basic login %r %s; %d capture row(s) left without member "
                    "(map it to a member and restart: such rows are filled at each start)", login, why, n)


def _capture_logins_catch_up(conn, deploy) -> None:
    """At each start once capture_members_v1 has run: rows still without member whose basic login has since been
    mapped to an existing member get it (a mapping added after the first start). Fills NULLs only; nothing when the
    map is empty. A few UPDATEs on small tables (walks, gone pages, pinned searches)."""
    mapped, _ = _login_map(conn, deploy)
    if not mapped or not _login_tables(conn):
        return
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        filled = _attribute_logins(conn, mapped)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    for login, n in sorted(filled.items()):
        log.info("capture_members_v1: %d capture row(s) of basic login %r attributed to member %r", n, login, mapped[login])


def migrate(conn: sqlite3.Connection, db_path: Path | None = None, deploy=None, backup_dir: Path | None = None,
            now: str | None = None) -> list[str]:
    """The dashboard migrations of §2.4, each once (flag in meta). Returns the flags set by this call.

    backup_v1 first: when the copy fails, MigrationError and nothing else runs. A database without any household row
    is not copied (the flag is still set). capture_members_v1 waits (no flag) until the member_id columns exist
    (capture.startup adds them at server start); once flagged, a login mapped since is caught up at each call."""
    if deploy is None:
        from appart import deploy as deploy_mod
        deploy = deploy_mod.get()
    now = now or now_utc()
    ensure(conn)
    done: list[str] = []
    if not _flag(conn, "backup_v1"):
        if _has_user_data(conn):
            try:
                dest = backup(conn, backup_dir or _backup_dir(deploy, db_path), now)
            except (OSError, sqlite3.Error) as e:
                raise MigrationError(f"backup_v1: copy of dashboard.db failed ({e}); migration stopped") from e
            value = f"{now} {dest.name}"
        else:
            value = f"{now} empty"
        with conn:
            _set_flag(conn, "backup_v1", value)
        done.append("backup_v1")
    steps = (("members_v1", lambda: _members_v1(conn, now)),
             ("household_v1", lambda: _household_v1(conn, deploy, now)),
             ("capture_members_v1", lambda: _capture_members_v1(conn, deploy)))
    for flag, step in steps:
        if flag == "capture_members_v1" and not _capture_members_ready(conn):
            continue
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            if not _flag(conn, flag):                  # another process may have run it meanwhile
                step()
                _set_flag(conn, flag, now)
                done.append(flag)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    if "capture_members_v1" not in done and _flag(conn, "capture_members_v1"):
        _capture_logins_catch_up(conn, deploy)
    return done
