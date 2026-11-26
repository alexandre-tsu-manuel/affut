"""The additive migrations of appart.db (db.migrate_destinations, docs/ARCHITECTURE.md §2.4): features_dest_v1 and
journey_cache_v2 copy the former keys once, a replay changes nothing, the former tables are left as they were."""
import json
import sqlite3

from appart.db import connect
from appart.features import journeys as J
from appart.store import upsert_listing

from conftest import record

NOW = "2026-11-12T00:00:00Z"
LABEL = "Gare Centrale"
JOURNEY = {"minutes": 41.0, "summary": f"6 min à pied, A Gare Ouest → {LABEL}",
           "legs": [{"kind": "walk", "min": 6.0, "to": "Gare Ouest"}, {"kind": "walk", "min": 3.0, "transfer": True, "to": LABEL}]}
DOOR = {"version": "20261117/2026-11-10T00:00:00Z|abc", "target": LABEL, "headline": {"peak": {"mode": "walk_only", "minutes": 41.0}},
        "walk_only": {"peak": JOURNEY, "offpeak": None}}
WP = {"drive_min": 22.5, "drive_min_min": 20.0, "drive_min_max": 25.0, "drive_method": "estimate"}


def old_database(path):
    """A database of the former version: features with workplace / door_to_door, journey_cache, no features_dest."""
    c = connect(path)
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    ids = [upsert_listing(c, run_id, NOW, "bienici", s, record())[0] for s in "abc"]
    feats = [{"workplace": WP, "door_to_door": DOOR}, {"workplace": WP}, {"location": {}}]
    for i, f in zip(ids, feats):
        c.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, ?, 1, ?)", (i, NOW, json.dumps(f)))
    c.executescript("""DROP TABLE features_dest; DROP TABLE journey_cache2;
        DELETE FROM meta WHERE key IN ('features_dest_v1', 'journey_cache_v2');
        CREATE TABLE journey_cache (loc_key TEXT PRIMARY KEY, version TEXT NOT NULL, computed_at TEXT NOT NULL, data TEXT NOT NULL);""")
    c.execute("INSERT INTO journey_cache VALUES ('48.90000,2.20000', ?, ?, ?)",
              (DOOR["version"], NOW, json.dumps({k: v for k, v in DOOR.items() if k != "approx"})))
    c.commit()
    c.close()
    return ids


def dump(c, table):
    return sorted(tuple(r) for r in c.execute(f"SELECT * FROM {table}"))


def test_both_migrations_copy_once_and_are_idempotent(tmp_path):
    path = tmp_path / "old.db"
    ids = old_database(path)
    raw = sqlite3.connect(path)
    features_before, cache_before = dump(raw, "features"), dump(raw, "journey_cache")
    raw.close()
    c = connect(path)                                     # the migration runs here
    rows = {(r["listing_id"], r["destination_id"]): r for r in c.execute("SELECT * FROM features_dest")}
    assert set(rows) == {(ids[0], "drive"), (ids[0], "paris"), (ids[1], "drive")}
    assert all(r["geo_rev"] == 1 and r["computed_at"] == NOW for r in rows.values())
    drive = json.loads(rows[(ids[0], "drive")]["data"])
    assert (drive["minutes"], drive["minutes_min"], drive["minutes_max"], drive["method"]) == (22.5, 20.0, 25.0, "estimate")
    paris = json.loads(rows[(ids[0], "paris")]["data"])
    assert "target" not in paris and LABEL not in json.dumps(paris)
    assert paris["walk_only"]["peak"]["legs"][-1] == {"kind": "walk", "min": 3.0, "transfer": True, "to": None, "to_dest": True}
    cache = c.execute("SELECT * FROM journey_cache2").fetchall()
    assert [(r["destination_id"], r["loc_key"], r["version"]) for r in cache] == [("paris", "48.90000,2.20000", DOOR["version"])]
    once = dump(c, "features_dest"), dump(c, "journey_cache2")
    # the former tables are untouched; a second and a third connection change nothing
    assert dump(c, "features") == features_before and dump(c, "journey_cache") == cache_before
    c.close()
    for _ in range(2):
        c = connect(path)
        assert (dump(c, "features_dest"), dump(c, "journey_cache2")) == once
        assert c.execute("SELECT COUNT(*) FROM features").fetchone()[0] == 3
        c.close()


def test_a_row_written_after_the_migration_is_never_overwritten(tmp_path):
    path = tmp_path / "old.db"
    ids = old_database(path)
    c = connect(path)
    c.execute("UPDATE features_dest SET data='{\"minutes\": 9}', geo_rev=2 WHERE listing_id=? AND destination_id='drive'", (ids[0],))
    c.execute("DELETE FROM meta WHERE key='features_dest_v1'")             # even if the flag were lost
    c.commit()
    c.close()
    c = connect(path)
    assert tuple(c.execute("SELECT geo_rev, data FROM features_dest WHERE listing_id=? AND destination_id='drive'",
                           (ids[0],)).fetchone()) == (2, '{"minutes": 9}')
    c.close()


def test_the_former_version_string_still_serves_paris():
    """A cached row keeps its former version: the router of `paris` at geo_rev 1 accepts it (no recomputation at the
    switch), another destination or a moved one does not."""
    tt = type("TT", (), {"meta": {"service_date": "20261117", "built_at": "2026-11-10T00:00:00Z"}})()
    conf = {**J.DEFAULTS, "target_parents": ["P_C"], "target_label": LABEL}
    feat = {"walk_kmh": 4.8}
    legacy = J.legacy_version_of(tt, conf, feat)
    assert legacy.startswith("20261117/2026-11-10T00:00:00Z/") and "|" not in legacy
    assert J.version_of(tt, conf, feat, 1) != legacy and J.version_of(tt, conf, feat, 1).endswith("|1")
    assert J.version_of(tt, conf, feat, 2).endswith("|2")


LOT_H_COLUMNS = ("deal", "price", "price_kind", "price_excl_fees", "fees_pct", "fees_payer", "condo_fees_year",
                 "property_tax_year", "condo_lots", "condo_procedure", "new_build")


def rows(c, table):
    return sorted((dict(r) for r in c.execute(f"SELECT * FROM {table}")), key=lambda r: r["id"])


def test_a_rental_database_without_the_columns_of_lot_h_reads_identically_once_migrated(tmp_path):
    """The columns of a sale are added (NULL) to a former database, nothing else moves."""
    path = tmp_path / "old.db"
    c = connect(path)
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    for s in "ab":
        upsert_listing(c, run_id, NOW, "bienici", s, record())
    c.commit()
    before = {t: rows(c, t) for t in ("listings", "listing_history")}
    for name in LOT_H_COLUMNS:
        c.execute(f"ALTER TABLE listings DROP COLUMN {name}")
    c.execute("DROP TABLE sale_kinds")
    c.commit()
    c.close()
    c = connect(path)
    after = {t: rows(c, t) for t in before}
    assert after == before                                      # same rows, the added columns NULL
    assert all(r[k] is None for r in after["listings"] for k in LOT_H_COLUMNS)
    assert c.execute("SELECT count(*) FROM sale_kinds").fetchone()[0] == 0
    c.close()


def test_values_the_former_version_computed_are_kept_frozen(tmp_path):
    """legacy_fields_v1: surface_eff, layout.office_room and outdoor.cat_safe of the former features.data.home are
    copied once, before the current code rewrites `home` without them; a later rewrite leaves the copy as it was."""
    path = tmp_path / "old.db"
    c = connect(path)
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    ids = [upsert_listing(c, run_id, NOW, "bienici", s, record())[0] for s in "abc"]
    homes = [{"surface_eff": 61.5, "layout": {"office_room": True, "bedrooms": 2}, "outdoor": {"cat_safe": False}},
             {"layout": {"bedrooms": 1}}, None]
    for i, h in zip(ids, homes):
        c.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, ?, 1, ?)",
                  (i, NOW, json.dumps({"home": h} if h is not None else {})))
    c.executescript("DROP TABLE legacy_fields; DELETE FROM meta WHERE key = 'legacy_fields_v1';")
    c.commit()
    c.close()
    c = connect(path)                                     # the migration runs here
    rows = {r["listing_id"]: (json.loads(r["data"]), r["computed_at"]) for r in c.execute("SELECT * FROM legacy_fields")}
    assert rows == {ids[0]: ({"surface_eff": 61.5, "office_room": True, "cat_safe": False}, NOW)}
    c.execute("UPDATE features SET data = ? WHERE listing_id = ?", (json.dumps({"home": {"layout": {}}}), ids[0]))
    c.execute("DELETE FROM meta WHERE key = 'legacy_fields_v1'")         # even if the flag were lost
    c.commit()
    c.close()
    c = connect(path)
    assert {r["listing_id"]: json.loads(r["data"]) for r in c.execute("SELECT * FROM legacy_fields")} \
        == {ids[0]: {"surface_eff": 61.5, "office_room": True, "cat_safe": False}}
    c.close()
