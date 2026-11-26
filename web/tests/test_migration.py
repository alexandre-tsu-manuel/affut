"""The dashboard.db of the former version becomes a household (ARCHITECTURE.md §2.4): members p1, p2, nothing lost."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from dash import capture, schema, userdb  # noqa: E402

COUNTED = ("formulas", "favourites", "status_history", "notes", "answers", "settings", "listing_state", "duels")


def old_database(path: Path) -> None:
    """A dashboard.db at the schema of the version before the accounts, with data of both profiles."""
    conn = sqlite3.connect(path)
    conn.executescript(userdb.DDL)
    conn.executescript(capture.DDL)
    t = "2026-11-01T10:00:00Z"
    conn.execute("INSERT INTO meta(key, value) VALUES ('profiles_v1', ?), ('status_history_v1', ?)", (t, t))
    conn.execute("INSERT INTO profiles(id, name, updated_at) VALUES ('p1', 'Profil A', ?), ('p2', 'Profil B', ?)", (t, t))
    conn.execute("INSERT INTO settings(key, value, updated_at) VALUES ('scoring', '{\"weights\": {\"drive\": 3}}', ?)", (t,))
    conn.execute("INSERT INTO formulas(profile, settings, base, state, updated_at) VALUES ('p1', '{\"weights\": {}}', NULL, 'settled', ?)", (t,))
    conn.execute("INSERT INTO favourites(profile, source, source_id, at) VALUES ('p1', 'bienici', 'b1', ?), ('p2', 'bienici', 'b1', ?)", (t, t))
    conn.execute("INSERT INTO listing_state(source, source_id, status, updated_at) VALUES ('bienici', 'b1', 'visite', ?)", (t,))
    conn.execute("INSERT INTO status_history(source, source_id, status, profile, at) VALUES ('bienici', 'b1', 'visite', 'p2', ?)", (t,))
    conn.execute("INSERT INTO notes(source, source_id, profile, text, at) VALUES ('bienici', 'b1', 'p1', 'calme', ?)", (t,))
    conn.execute("INSERT INTO answers(profile, question, value, at) VALUES ('p2', 'parking', '50', ?)", (t,))
    conn.execute("INSERT INTO duels(profile, at, a_key, b_key, choice, snapshot) VALUES ('p1', ?, 'a:1', 'b:2', 'a', '{}')", (t,))
    conn.execute("INSERT INTO captures(site, page_type, url, profile, received_at, bytes, path) "
                 "VALUES ('leboncoin', 'ad', 'https://www.leboncoin.fr/ad/locations/1', 'p2', ?, 10, 'x.json')", (t,))
    conn.execute("INSERT INTO capture_walk_start(site, url, set_at, login) VALUES ('leboncoin', 'https://www.leboncoin.fr/recherche', ?, 'membre')", (t,))
    conn.commit()
    conn.close()


def counts(path: Path) -> dict:
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNTED}
    finally:
        conn.close()


def reopen(path: Path) -> sqlite3.Connection:
    userdb._ready.discard(str(path))              # a new process: the migrations are looked at again
    return userdb.connect(path)


def backup_dir() -> Path:
    """[paths] backup_dir of the test deploy (<var_dir>/backup), where backup_v1 copies dashboard.db."""
    from appart import deploy
    return deploy.get().path("backup_dir")


@pytest.fixture
def db(tmp_path):
    return tmp_path / "dashboard.db"


def test_the_former_database_becomes_members_p1_p2(db, authkit):
    authkit.configure(logins={"membre": "p1"})
    old_database(db)
    before = counts(db)
    conn = reopen(db)
    members = [dict(r) for r in conn.execute("SELECT id, display_name, role, color, disabled_at FROM members ORDER BY id")]
    flags = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM meta")}
    conn.close()
    assert members == [{"id": "p1", "display_name": "Profil A", "role": "member", "color": 0, "disabled_at": None},
                       {"id": "p2", "display_name": "Profil B", "role": "member", "color": 1, "disabled_at": None}]
    assert counts(db) == before
    assert {"backup_v1", "members_v1", "household_v1"} <= set(flags)
    backups = list(backup_dir().glob("dashboard-*.db"))
    assert len(backups) == 1 and flags["backup_v1"].endswith(backups[0].name)
    assert backup_dir().parent != db.parent and not (db.parent / "backup").exists()   # <var_dir>/backup, not beside the db
    assert counts(backups[0]) == before                                              # the copy holds the data
    # the capture tables get their member_id once capture.connect added the columns
    conn = capture.connect(db)
    assert conn.execute("SELECT member_id FROM captures").fetchone()[0] == "p2"
    assert conn.execute("SELECT member_id FROM capture_walk_start").fetchone()[0] == "p1"   # from the basic login map
    assert conn.execute("SELECT value FROM meta WHERE key = 'capture_members_v1'").fetchone()
    conn.close()
    # nobody has an identity: the bootstrap may claim p1 or p2; the former profiles table is left as it was
    assert [r[0] for r in authkit_sql(db, "SELECT id FROM profiles ORDER BY id")] == ["p1", "p2"]


def authkit_sql(db, q):
    return authkit.sql(q, path=db)


def test_the_migrations_run_once(db, authkit):
    old_database(db)
    reopen(db).close()
    capture.connect(db).close()
    once = counts(db)
    conn = reopen(db)
    assert schema.migrate(conn, db) == []                                            # every step already flagged
    assert conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] == 2
    conn.close()
    capture.connect(db).close()
    assert counts(db) == once and len(list(backup_dir().glob("dashboard-*.db"))) == 1


def test_a_new_database_has_no_ghost_member(db, authkit):
    conn = reopen(db)
    assert conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
    assert conn.execute("SELECT value FROM meta WHERE key = 'backup_v1'").fetchone()[0].endswith("empty")
    conn.close()
    assert not backup_dir().exists()


def test_a_single_user_database_gets_neutral_member_names(db, authkit):
    """The version before the profiles: a status, a favourite and a note in listing_state only."""
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE listing_state (source TEXT NOT NULL, source_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'nouveau', "
                 "notes TEXT NOT NULL DEFAULT '', favourite INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY (source, source_id))")
    conn.execute("INSERT INTO listing_state VALUES ('bienici', 'b1', 'visite', 'au calme', 1, '2026-10-01T00:00:00Z')")
    conn.commit()
    conn.close()
    conn = reopen(db)
    assert [tuple(r) for r in conn.execute("SELECT id, display_name FROM members ORDER BY id")] == [("p1", "Membre 1"), ("p2", "Membre 2")]
    assert conn.execute("SELECT COUNT(*) FROM favourites").fetchone()[0] == 2
    conn.close()


# ---- capture_members_v1 at start-up (§2.4): profile -> member, basic login -> member via [auth.legacy_basic.logins]
def gone_rows(path: Path, *logins) -> None:
    """Ad pages found gone, one per basic login given (the capture tables of the version before the accounts)."""
    conn = sqlite3.connect(path)
    for i, login in enumerate(logins):
        conn.execute("INSERT INTO capture_gone(site, external_id, path, state, evidence, at, received_at, by, login) "
                     "VALUES ('leboncoin', ?, '/ad/locations/1', 'gone', 'http-404', ?, ?, 'user', ?)",
                     (str(100 + i), "2026-11-01T10:00:00Z", "2026-11-01T10:00:00Z", login))
    conn.commit()
    conn.close()


def dbsql(path: Path, q: str) -> list:
    return [tuple(r) for r in authkit.sql(q, path=path)]


def gone_members(path: Path) -> list:
    return dbsql(path, "SELECT login, member_id FROM capture_gone ORDER BY id")


def start(db: Path) -> None:
    """What the server does at start-up for the database (create_app registers capture.startup), in a new process."""
    userdb._ready.discard(str(db))
    capture.startup()


@pytest.fixture
def served(db, monkeypatch):
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(db))
    return db


def test_capture_members_run_at_start_up_even_with_legacy_access_off(served, authkit, caplog):
    from dash import auth
    from dash.app import create_app
    assert capture.startup in create_app().router.on_startup
    db = served
    authkit.configure(legacy=False, logins={"membre": "p1", "ancien": "m_abcdefghjk"})
    old_database(db)                                           # captures without member_id columns: the step waits
    gone_rows(db, "membre", "membre", "inconnu", "ancien", None)
    reopen(db).close()
    assert "member_id" not in {r[1] for r in dbsql(db, "PRAGMA table_info(captures)")}
    caplog.set_level("INFO", logger="affut.migrate")
    start(db)                                                  # no capture connection, no request
    assert dbsql(db, "SELECT member_id FROM captures") == [("p2",)]
    assert dbsql(db, "SELECT member_id FROM capture_walk_start") == [("p1",)]
    assert gone_members(db) == [("membre", "p1"), ("membre", "p1"), ("inconnu", None), ("ancien", None), (None, None)]
    assert dbsql(db, "SELECT 1 FROM meta WHERE key = 'capture_members_v1'")
    text = caplog.text
    assert "'inconnu' is not in [auth.legacy_basic.logins]; 1 capture row(s) left without member" in text
    assert "'ancien' maps to 'm_abcdefghjk', which is not a member; 1 capture row(s)" in text
    assert "'membre'" not in text
    assert not auth.legacy_ok({"type": "http", "path": "/api/capture", "root_path": ""},
                              {"authorization": "Basic bWVtYnJlOng=", auth.LEGACY_HEADER: authkit_secret()})


def authkit_secret() -> str:
    return authkit.LEGACY_SECRET


def test_a_database_that_never_captured_starts(served, authkit):
    db = served
    authkit.configure(legacy=False)
    conn = sqlite3.connect(db)
    conn.executescript(userdb.DDL)                             # the accounts' predecessor, no capture table at all
    conn.execute("INSERT INTO profiles(id, name, updated_at) VALUES ('p1', 'Profil A', '2026-11-01T10:00:00Z')")
    conn.commit()
    conn.close()
    start(db)
    tables = {r[0] for r in dbsql(db, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"captures", "capture_walks", "capture_gone", "capture_walk_start"} <= tables
    assert "member_id" in {r[1] for r in dbsql(db, "PRAGMA table_info(capture_gone)")}
    assert dbsql(db, "SELECT 1 FROM meta WHERE key = 'capture_members_v1'")


def test_a_login_mapped_after_the_first_start_is_caught_up_and_starts_are_idempotent(served, authkit, caplog):
    db = served
    authkit.configure(legacy=False)                            # no mapping at the first start
    old_database(db)
    gone_rows(db, "bruno", "alice")
    start(db)
    flags = dict(dbsql(db, "SELECT key, value FROM meta"))
    assert gone_members(db) == [("bruno", None), ("alice", None)]
    conn = sqlite3.connect(db)                                 # a row already attributed is never overwritten
    conn.execute("UPDATE capture_gone SET member_id = 'p1' WHERE login = 'alice'")
    conn.commit()
    conn.close()
    authkit.configure(legacy=False, logins={"bruno": "p2", "alice": "p2"})
    caplog.set_level("INFO", logger="affut.migrate")
    start(db)
    assert gone_members(db) == [("bruno", "p2"), ("alice", "p1")]
    assert "1 capture row(s) of basic login 'bruno' attributed to member 'p2'" in caplog.text
    assert dict(dbsql(db, "SELECT key, value FROM meta")) == flags   # no flag replayed
    before = dbsql(db, "SELECT * FROM capture_gone ORDER BY id")
    caplog.clear()
    start(db)                                                  # a second start: nothing changes
    conn = reopen(db)
    assert schema.migrate(conn, db) == []
    conn.close()
    assert dbsql(db, "SELECT * FROM capture_gone ORDER BY id") == before
    assert "attributed" not in caplog.text
    assert len(list(backup_dir().glob("dashboard-*.db"))) == 1


def test_server_start_up_copies_the_former_computed_values_of_appart_db(tmp_path, monkeypatch):
    """legacy_fields_v1 runs at server start (create_app registers migrate_main_db), not at the first command."""
    import json
    from dash import app as app_mod
    from appart import db as appdb
    assert app_mod.migrate_main_db in app_mod.create_app().router.on_startup
    path = tmp_path / "appart.db"
    c = appdb.connect(path)
    lid = c.execute("INSERT INTO listings(source, source_id, first_seen_at, last_seen_at, updated_at) "
                    "VALUES ('bienici', 'a', '2026-01-01', '2026-01-01', '2026-01-01')").lastrowid
    c.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, '2026-01-01', 1, ?)",
              (lid, json.dumps({"home": {"surface_eff": 48.0}})))
    c.executescript("DELETE FROM legacy_fields; DELETE FROM meta WHERE key = 'legacy_fields_v1';")
    c.commit()
    c.close()
    ro = appdb.connect_readonly(path)
    assert appdb.legacy_pending(ro)
    ro.close()
    monkeypatch.setattr(app_mod.adapter, "main_db_path", lambda: path)
    app_mod.migrate_main_db()
    ro = appdb.connect_readonly(path)
    assert [tuple(r) for r in ro.execute("SELECT listing_id, data FROM legacy_fields")] == [(lid, '{"surface_eff": 48.0}')]
    assert not appdb.legacy_pending(ro)
    ro.close()
    missing = tmp_path / "none.db"
    monkeypatch.setattr(app_mod.adapter, "main_db_path", lambda: missing)
    app_mod.migrate_main_db()
    assert not missing.exists()                                  # never created by the server
