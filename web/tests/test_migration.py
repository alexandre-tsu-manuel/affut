"""The dashboard.db of the former version becomes a household (ARCHITECTURE §2.4): members p1 and p2, nothing lost."""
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
    backups = list((db.parent / "backup").glob("dashboard-*.db"))
    assert len(backups) == 1 and flags["backup_v1"].endswith(backups[0].name)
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
    assert counts(db) == once and len(list((db.parent / "backup").glob("dashboard-*.db"))) == 1


def test_a_new_database_has_no_ghost_member(db, authkit):
    conn = reopen(db)
    assert conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
    assert conn.execute("SELECT value FROM meta WHERE key = 'backup_v1'").fetchone()[0].endswith("empty")
    conn.close()
    assert not (db.parent / "backup").exists()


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
