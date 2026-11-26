"""Household settings and the single source of thresholds (appart/household.py), and the dashboard.db tables and
migrations that hold them (web/dash/schema.py). docs/ARCHITECTURE.md §2.1, §2.4, §5.3."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from appart import deploy, household

REPO = Path(__file__).resolve().parents[2]

# The seed of the current installation (§5.3), with its two destinations (§2.4). Neutral place names.
CURRENT_SEED = {
    "schema": 1, "name": "Notre foyer",
    "search": {"zone": {"kind": "isochrone", "destination": "drive", "minutes": 45}, "exclude_departments": ["75"],
               "furnished": False, "shared": False},
    "budget": {"rent_max": 2000, "surface_min": 65, "rooms_min": 3, "ppm_min": 9},
    "margins": {"collect": {"rent_max": 200, "surface_min": -5, "max_minutes": 10}, "enrich": {"surface_min": -5},
                "estimate_min": 5},
    "criteria": {"enabled": ["parking", "office", "pets", "rent_cap", "employer_reserved", "energy_cost"],
                 "params": {"employer_reserved": {"eligible": False}}},
    "default_weights": {"drive": 17, "paris": 18, "cost": 17, "surface": 7, "layout": 6, "parking": 6, "summer": 7,
                        "outdoor": 3, "aesthetic": 4, "capped": 2, "safety": 7, "supermarket": 4, "pharmacy": 2},
    "map": {"center": [2.2, 48.94], "zoom": 11, "emphasis_lines": ["RER A", "Transilien J"]},
    "prompt_context": "", "capture": {"autopilot_sites": []}, "setup": {"done": True, "done_at": "2026-11-25T20:00:00Z"},
    "destinations": [
        {"id": "drive", "label": "Ville-Exemple", "lat": 48.9, "lon": 2.1, "mode": "drive", "members": ["p1"],
         "max_minutes": 45, "role": "score"},
        {"id": "paris", "label": "Gare-Exemple", "lat": 48.86, "lon": 2.347, "mode": "transit", "members": [],
         "role": "score", "transit_stops": ["IDFM:474151", "IDFM:71264"]},
    ],
}

# §5.3, "Clé rendue" table, exactly
TABLE = {
    "collect": {"rent_max": 2200, "surface_min": 60, "rooms_min": 3, "furnished": False, "shared": False,
                "max_minutes": {"drive": 55}},
    "enrich": {"rent_max": 2000, "surface_min": 60, "rooms_min": 3, "furnished": False},
    "display": {"rent_max": 2000, "surface_min": 65, "rooms_min": 3, "ppm_min": 9, "furnished": False,
                "max_minutes": {"drive": 45}, "estimate_margin_min": 5},
}


def load_schema_module():
    spec = importlib.util.spec_from_file_location("dash_schema_under_test", REPO / "web" / "dash" / "schema.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


schema = load_schema_module()


def make_deploy(tmp_path: Path, seed: dict | None = CURRENT_SEED, packs=("fr",), **extra) -> deploy.Deploy:
    doc = {"schema": 1, "paths": {"var_dir": str(tmp_path / "var")}, "region": {"preset": "idf", "packs": list(packs)},
           **extra}
    if seed is not None:
        doc["household"] = seed
    p = tmp_path / "affut.toml"
    p.write_text(deploy.dump_toml(doc), encoding="utf-8")           # through TOML, as an installation would
    return deploy.load(p, env={})


def test_thresholds_of_the_current_seed_are_the_table(tmp_path):
    d = make_deploy(tmp_path)
    h = household.load(d)
    assert h.source == "seed" and not d.path("dashboard_db").exists()
    for usage, expected in TABLE.items():
        assert h.thresholds(usage) == expected, usage
        assert household.thresholds(usage, h) == expected


def test_thresholds_follow_the_stored_household(tmp_path, monkeypatch):
    d = make_deploy(tmp_path)
    db = d.path("dashboard_db")
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    schema.migrate(conn, db, deploy=d, now="2026-11-25T20:00:00Z")
    conn.close()
    h = household.load(d)
    assert h.source == "db" and h.revision == 1 and h.updated_by == "seed"
    assert [x["id"] for x in h.destinations] == ["drive", "paris"]
    assert h.destination("paris")["transit_stops"] == ["IDFM:474151", "IDFM:71264"]
    for usage, expected in TABLE.items():
        assert h.thresholds(usage) == expected
    # module-level call: the household of deploy.get()
    monkeypatch.setattr(deploy, "get", lambda: d)
    assert household.thresholds("collect") == TABLE["collect"]


def test_empty_table_gives_the_seed(tmp_path):
    d = make_deploy(tmp_path)
    db = d.path("dashboard_db")
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    schema.ensure(conn)                                               # tables created, no row
    conn.close()
    h = household.load(d)
    assert h.source == "seed"
    assert h.thresholds("display") == TABLE["display"]


def test_null_budget_cuts_nothing(tmp_path):
    seed = json.loads(json.dumps(CURRENT_SEED))
    seed["budget"] = {"rent_max": None, "surface_min": None, "rooms_min": None, "ppm_min": None}
    h = household.Household(household._split_seed(seed, True)[0], [], source="seed")
    for usage in household.USAGES:
        t = h.thresholds(usage)
        assert all(t[k] is None for k in ("rent_max", "surface_min", "rooms_min")), usage
        assert t.get("max_minutes", {}) == {}
    assert h.thresholds("display")["ppm_min"] is None
    # in Config.raw: the null keys are left out of [scope] and [enrich], nothing is cut
    from appart import config
    sections = config.household_sections(h)
    assert not {"rent_max", "surface_min", "rooms_min"} & set(sections["scope"])
    assert not {"rent_max", "surface_min", "rooms_min"} & set(sections["enrich"])


def test_new_installation_defaults(tmp_path):
    h = household.load(make_deploy(tmp_path, seed=None))
    assert h.source == "default" and h.destinations == []
    s = h.settings
    assert s["search"]["zone"] is None and s["search"]["exclude_departments"] == []
    assert s["budget"] == {"rent_max": None, "surface_min": None, "rooms_min": None, "ppm_min": 9}
    assert s["margins"] == {"collect": {"rent_max": 0, "surface_min": 0, "max_minutes": 10}, "enrich": {},
                            "estimate_min": 5}
    assert s["criteria"]["enabled"] == ["energy_cost"] and s["setup"]["done"] is False
    assert s["capture"]["autopilot_sites"] == []
    assert household.load(make_deploy(tmp_path, seed=None, packs=())).settings["criteria"]["enabled"] == []
    assert deploy.schema_errors(s, deploy.schema("household")) == []


def test_seed_without_destination_ids_is_stable(tmp_path):
    seed = {"destinations": [{"label": "Bureau", "lat": 48.85, "lon": 2.35, "mode": "bike", "role": "info"}]}
    d = make_deploy(tmp_path, seed=seed)
    a, b = household.seed(d)[1], household.seed(d)[1]
    assert a[0]["id"] == b[0]["id"] and a[0]["id"].startswith("d_") and len(a[0]["id"]) == 10
    assert a[0]["position"] == 0 and a[0]["members"] == []


def test_thresholds_rejects_an_unknown_usage(tmp_path):
    with pytest.raises(ValueError):
        household.thresholds("gallery", household.load(make_deploy(tmp_path)))


# ------------------------------------------------------------------------------------------------ web/dash/schema.py
def former_dashboard(path: Path, capture_columns: bool = False) -> None:
    """A dashboard.db as the two-profile version left it (neutral names)."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE profiles (id TEXT PRIMARY KEY, name TEXT, updated_at TEXT NOT NULL);
        CREATE TABLE listing_state (source TEXT, source_id TEXT, status TEXT, updated_at TEXT);
        INSERT INTO meta VALUES ('profiles_v1', '2026-01-01T00:00:00Z');
        INSERT INTO profiles VALUES ('p1', 'Alice', '2026-01-01T00:00:00Z'), ('p2', NULL, '2026-01-01T00:00:00Z');
        INSERT INTO listing_state VALUES ('bienici', 'a', 'contacte', '2026-01-02T00:00:00Z');
    """)
    if capture_columns:
        conn.executescript("""
            CREATE TABLE captures (id INTEGER PRIMARY KEY, profile TEXT, login TEXT, member_id TEXT, token_id TEXT);
            CREATE TABLE capture_walks (id INTEGER PRIMARY KEY, login TEXT, member_id TEXT);
            INSERT INTO captures(profile, login) VALUES ('p1', 'alice'), ('p9', 'x'), (NULL, 'bruno');
            INSERT INTO capture_walks(login) VALUES ('alice'), ('bruno'), ('autre');
        """)
    conn.commit()
    conn.close()


def flags(conn) -> dict:
    return dict(conn.execute("SELECT key, value FROM meta").fetchall())


def test_migrations_once(tmp_path):
    d = make_deploy(tmp_path, auth={"legacy_basic": {"enabled": True, "logins": {"alice": "p1", "bruno": "p2"}}})
    db = tmp_path / "var" / "dashboard.db"
    db.parent.mkdir(parents=True)
    former_dashboard(db, capture_columns=True)
    conn = sqlite3.connect(db)
    done = schema.migrate(conn, db, deploy=d, now="2026-11-25T20:00:00Z")
    assert done == ["backup_v1", "members_v1", "household_v1", "capture_members_v1"]
    backups = list((tmp_path / "var" / "backup").iterdir())
    assert [b.name for b in backups] == ["dashboard-20261125-200000.db"]
    copy = sqlite3.connect(backups[0])
    assert copy.execute("SELECT count(*) FROM listing_state").fetchone()[0] == 1
    copy.close()
    members = conn.execute("SELECT id, display_name, role, color FROM members ORDER BY id").fetchall()
    assert members == [("p1", "Alice", "member", 0), ("p2", "p2", "member", 1)]
    assert conn.execute("SELECT revision, updated_by FROM household_settings").fetchone() == (1, "seed")
    assert conn.execute("SELECT id, position, geo_rev FROM destinations ORDER BY position").fetchall() == [
        ("drive", 0, 1), ("paris", 1, 1)]
    assert conn.execute("SELECT member_id FROM captures ORDER BY id").fetchall() == [("p1",), (None,), (None,)]
    assert conn.execute("SELECT member_id FROM capture_walks ORDER BY id").fetchall() == [("p1",), ("p2",), (None,)]
    before = flags(conn)
    assert schema.migrate(conn, db, deploy=d, now="2026-11-26T20:00:00Z") == []        # replayed: nothing
    assert flags(conn) == before and len(list((tmp_path / "var" / "backup").iterdir())) == 1
    assert conn.execute("SELECT count(*) FROM members").fetchone()[0] == 2
    conn.close()


def test_capture_step_waits_for_its_columns(tmp_path):
    d = make_deploy(tmp_path)
    db = tmp_path / "var" / "dashboard.db"
    db.parent.mkdir(parents=True)
    former_dashboard(db)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE captures (id INTEGER PRIMARY KEY, profile TEXT)")       # before capture.MIGRATIONS
    assert "capture_members_v1" not in schema.migrate(conn, db, deploy=d)
    conn.execute("ALTER TABLE captures ADD COLUMN member_id TEXT")
    assert schema.migrate(conn, db, deploy=d) == ["capture_members_v1"]
    conn.close()


def test_new_database_is_not_backed_up(tmp_path):
    d = make_deploy(tmp_path, seed=None)
    db = tmp_path / "var" / "dashboard.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    assert schema.migrate(conn, db, deploy=d)[:3] == ["backup_v1", "members_v1", "household_v1"]
    assert not (tmp_path / "var" / "backup").exists()
    assert conn.execute("SELECT count(*) FROM members").fetchone()[0] == 0
    data = json.loads(conn.execute("SELECT data FROM household_settings").fetchone()[0])
    assert data["setup"]["done"] is False and conn.execute("SELECT count(*) FROM destinations").fetchone()[0] == 0
    conn.close()


def test_failed_backup_stops_the_migration(tmp_path):
    d = make_deploy(tmp_path)
    db = tmp_path / "var" / "dashboard.db"
    db.parent.mkdir(parents=True)
    former_dashboard(db)
    (tmp_path / "blocked").write_text("a file, not a directory")
    conn = sqlite3.connect(db)
    with pytest.raises(schema.MigrationError):
        schema.migrate(conn, db, deploy=d, backup_dir=tmp_path / "blocked" / "backup")
    assert "members_v1" not in flags(conn) and "backup_v1" not in flags(conn)
    conn.close()


def test_schema_ddl_is_idempotent(tmp_path):
    conn = sqlite3.connect(tmp_path / "d.db")
    schema.ensure(conn)
    schema.ensure(conn)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"members", "identities", "invitations", "sessions", "api_tokens", "household_settings", "destinations",
            "jobs"} <= names
    conn.execute("INSERT INTO jobs(kind, payload, dedup_key, requested_by, requested_at) "
                 "VALUES ('dest-features', '{}', 'k', 'seed', 'now')")
    with pytest.raises(sqlite3.IntegrityError):                       # one pending job per key
        conn.execute("INSERT INTO jobs(kind, payload, dedup_key, requested_by, requested_at) "
                     "VALUES ('dest-features', '{}', 'k', 'seed', 'now')")
    conn.close()


def test_new_installation_without_budget_collects_without_crashing(tmp_path, cfg, conn, clock):
    """A new installation (no seed, budget at null): [scope] holds no threshold, the sources send no budget filter,
    nothing is cut on rent, surface or rooms, and a run of a source stores the listings."""
    from appart import config
    from appart.collect import run_source
    from appart.sources.base import scope_check
    from appart.sources.bienici import Bienici
    from conftest import FakeClient, FakeSource, record
    h = household.load(make_deploy(tmp_path, seed=None))
    sections = config.household_sections(h)
    assert not {"rent_max", "surface_min", "rooms_min", "drive_max_store_min"} & set(sections["scope"])
    keep = {k: v for k, v in cfg.raw["scope"].items() if k not in ("rent_max", "surface_min", "rooms_min", "drive_max_store_min")}
    cfg.raw["scope"] = {**keep, **sections["scope"]}
    filters = Bienici(cfg).base_filters()
    assert not {"maxPrice", "minArea", "minRooms"} & set(filters)
    assert scope_check(cfg, record(rent_cc=9000.0, surface=12.0, rooms=1)) == (True, None)
    src = FakeSource(cfg)
    src.listings = {"A": record(rent_cc=9000.0, surface=12.0, rooms=1), "B": record()}
    run = run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    assert run["status"] == "ok" and run["n_new"] == 2 and run["n_out_of_scope"] == 0


# ------------------------------------------------------------------------------------------------ lot H (H0)
CUSTOM = [{"label": "Pas de vis-à-vis", "phrase": "Pas de vis-à-vis depuis le séjour", "polarity": "good",
           "cut": True, "weight": 5, "group": "Logement"},
          {"label": "Cuisine fermée", "phrase": "La cuisine est une pièce fermée", "method": "keyword",
           "spec": {"any": ["cuisine fermée"]}, "state": "off"}]


def lot_h_seed(**changes) -> dict:
    seed = json.loads(json.dumps(CURRENT_SEED))
    seed["search"]["kind"] = "rent"
    seed["custom_criteria"] = json.loads(json.dumps(CUSTOM))
    for k, v in changes.items():
        seed[k] = v
    return seed


def migrated(tmp_path, seed) -> tuple[deploy.Deploy, Path]:
    d = make_deploy(tmp_path, seed=seed)
    db = d.path("dashboard_db")
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    schema.migrate(conn, db, deploy=d, now="2026-11-25T20:00:00Z")
    conn.close()
    return d, db


def test_seed_with_custom_criteria_and_kind_is_accepted(tmp_path):
    d = make_deploy(tmp_path, seed=lot_h_seed())
    h = household.load(d)
    assert h.source == "seed" and h.kind == "rent"
    assert "custom_criteria" not in h.settings and "destinations" not in h.settings
    assert [c["id"] for c in h.custom] == ["x_pas_de_vis_a_vis", "x_cuisine_fermee"]
    for usage, expected in TABLE.items():                       # rent with custom criteria: the table, key for key
        assert h.thresholds(usage) == expected, usage


def test_unknown_key_still_refused(tmp_path):
    for bad in (lot_h_seed(colour="blue"),
                {**lot_h_seed(), "custom_criteria": [{**CUSTOM[0], "colour": "blue"}]},
                {**lot_h_seed(), "search": {**CURRENT_SEED["search"], "kind": "lease"}},
                {**lot_h_seed(), "finance": {"rate_pct": 3.6, "colour": "blue"}}):
        with pytest.raises(deploy.ConfigError):
            household.load(make_deploy(tmp_path, seed=bad))


def test_kind_absent_is_rent_and_thresholds_are_unchanged(tmp_path):
    h = household.load(make_deploy(tmp_path))
    assert "kind" not in h.settings["search"] and h.kind == "rent"
    for usage, expected in TABLE.items():
        assert h.thresholds(usage) == expected
    assert household.USAGE_KEYS == __import__("appart.deal", fromlist=["deal"]).usage_keys("rent")


def buy_household(price_max=450000, finance=None) -> household.Household:
    seed = lot_h_seed()
    seed["search"] = {**seed["search"], "kind": "buy"}
    seed["budget"] = {**seed["budget"], "price_max": price_max}
    seed["margins"] = {**seed["margins"], "collect": {**seed["margins"]["collect"], "price_max": 20000}}
    seed["finance"] = finance
    return household.Household(household._split_seed(seed, True)[0], [
        {"id": "drive", "mode": "drive", "max_minutes": 45, "role": "score"}], source="seed")


def test_thresholds_in_buy():
    h = buy_household()
    assert h.kind == "buy"
    assert h.thresholds("collect") == {"price_max": 470000, "surface_min": 60, "rooms_min": 3,
                                       "max_minutes": {"drive": 55}}
    assert h.thresholds("enrich") == {"price_max": 450000, "surface_min": 60, "rooms_min": 3}
    assert h.thresholds("display") == {"price_max": 450000, "surface_min": 65, "rooms_min": 3,
                                       "max_minutes": {"drive": 45}, "estimate_margin_min": 5}
    none = buy_household(price_max=None)
    for usage in household.USAGES:                              # a null price_max cuts nothing
        assert none.thresholds(usage)["price_max"] is None, usage


def test_setup_missing_by_kind(tmp_path):
    rent = household.load(make_deploy(tmp_path, seed=None))
    assert household.setup_missing(rent) == ["budget"]
    assert household.setup_missing(household.load(make_deploy(tmp_path))) == []
    assert household.setup_missing(buy_household(price_max=None)) == ["budget", "finance"]
    assert household.setup_missing(buy_household(finance={"rate_pct": None, "years": 25})) == ["finance"]
    assert household.setup_missing(buy_household(finance={"rate_pct": 3.6, "years": 25})) == []


def test_write_seed_writes_the_custom_criteria(tmp_path):
    from appart import customcrit
    d, db = migrated(tmp_path, lot_h_seed())
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM custom_criteria ORDER BY position")]
    conn.close()
    assert [(r["id"], r["state"], r["position"], r["created_by"]) for r in rows] == [
        ("x_pas_de_vis_a_vis", "active", 0, "seed"), ("x_cuisine_fermee", "off", 1, "seed")]
    assert rows[0]["cut_default"] == 1 and rows[0]["default_weight"] == 5 and rows[0]["grp"] == "Logement"
    assert json.loads(rows[1]["spec"]) == {"any": ["cuisine fermée"]} and rows[1]["method"] == "keyword"
    assert rows[0]["version"] == customcrit.version(rows[0]) and len(rows[0]["version"]) == 16
    h = household.load(d)
    assert h.source == "db" and [c["id"] for c in h.custom] == ["x_pas_de_vis_a_vis", "x_cuisine_fermee"]
    assert h.custom[1]["spec"] == {"any": ["cuisine fermée"]}
    for usage, expected in TABLE.items():
        assert h.thresholds(usage) == expected


def test_slug_id_and_version():
    from appart import customcrit
    assert customcrit.slug_id("Pas de vis-à-vis") == "x_pas_de_vis_a_vis"
    assert customcrit.slug_id("Pas de vis-à-vis", {"x_pas_de_vis_a_vis"}) == "x_pas_de_vis_a_vis_2"
    assert customcrit.slug_id("!!!") == "x_critere"
    long = customcrit.slug_id("Un très long libellé qui dépasse largement la limite")
    assert len(long) <= 32 and not long.endswith("_") and customcrit.ID_RE.match(long)
    a = {"label": "Calme", "phrase": "Un logement calme.", "method": "model", "answer": "tri"}
    assert customcrit.version(a) == customcrit.version({**a, "label": "Au calme", "weight": 9, "phrase": "un  LOGEMENT calme"})
    assert customcrit.version(a) != customcrit.version({**a, "phrase": "Un logement lumineux"})
    kw = {"phrase": "x", "method": "keyword", "spec": {"any": ["calme"]}}
    assert customcrit.version(kw) == customcrit.version({**kw, "phrase": "y", "spec": '{"any": ["calme"]}'})


# ------------------------------------------------------------------------------------------------ household set
def cli_db(tmp_path, seed=CURRENT_SEED):
    from appart import householdcli
    d, db = migrated(tmp_path, seed)
    return householdcli, householdcli.connect(db)


def revision(conn):
    return tuple(conn.execute("SELECT revision, updated_by FROM household_settings").fetchone())


def test_household_set_writes_a_valid_value(tmp_path):
    cli, conn = cli_db(tmp_path)
    out = cli.set_value(conn, "budget.rent_max", "1600")
    assert out["revision"] == 2 and out["jobs"] == [] and revision(conn) == (2, "cli")
    data = json.loads(conn.execute("SELECT data FROM household_settings").fetchone()[0])
    assert data["budget"]["rent_max"] == 1600 and data["budget"]["surface_min"] == 65
    out = cli.set_value(conn, "search.kind", '"buy"')
    assert out["settings"]["search"]["kind"] == "buy" and revision(conn) == (3, "cli")
    out = cli.set_value(conn, "finance", '{"rate_pct": 3.6, "years": 25, "down_payment": 60000}')
    assert out["settings"]["finance"]["rate_pct"] == 3.6 and revision(conn) == (4, "cli")
    conn.close()


def test_household_set_refuses_an_invalid_value_without_writing(tmp_path):
    cli, conn = cli_db(tmp_path)
    before = conn.execute("SELECT data, revision FROM household_settings").fetchone()
    for path, raw, where in (("budget.rent_max", '"cher"', "budget.rent_max"),
                             ("budget.colour", "1", "budget"),
                             ("search.kind", '"lease"', "search.kind"),
                             ("budget.rent_max", "pas du json", "budget.rent_max"),
                             ("budget..x", "1", "budget..x")):
        with pytest.raises(cli.Refused) as e:
            cli.set_value(conn, path, raw)
        assert any(err["path"].startswith(where) for err in e.value.errors), (path, e.value.errors)
    assert tuple(conn.execute("SELECT data, revision FROM household_settings").fetchone()) == tuple(before)
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    conn.close()


def test_household_set_zone_plans_scope_build(tmp_path):
    cli, conn = cli_db(tmp_path)
    out = cli.set_value(conn, "search.zone.minutes", "30")
    assert [j["kind"] for j in out["jobs"]] == ["scope-build"] and out["revision"] == 2
    assert [tuple(r) for r in conn.execute("SELECT kind, state, requested_by FROM jobs")] == [("scope-build", "pending", "cli")]
    out = cli.set_value(conn, "search.exclude_departments", '["75", "92"]')
    assert [j["kind"] for j in out["jobs"]] == ["scope-build"]
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1          # same pending job, not twice
    conn.close()


def test_household_destination_add_and_archive(tmp_path):
    cli, conn = cli_db(tmp_path)
    out = cli.add_destination(conn, {"label": "École", "lat": 48.85, "lon": 2.35, "mode": "bike", "role": "cut",
                                     "max_minutes": 20, "members": []})
    dest = out["destination"]
    assert dest["id"].startswith("d_") and dest["position"] == 2 and out["revision"] == 2
    assert revision(conn) == (2, "cli") and out["jobs"]
    with pytest.raises(cli.Refused):
        cli.add_destination(conn, {"label": "X", "lat": 48.85, "lon": 2.35, "mode": "boat", "role": "score",
                                   "members": []})
    with pytest.raises(cli.Refused):
        cli.archive_destination(conn, "drive")                                   # the zone's anchor
    out = cli.archive_destination(conn, dest["id"])
    assert out["archived"] == dest["id"] and revision(conn) == (3, "cli")
    assert [x["id"] for x in household.read_destinations(conn)] == ["drive", "paris"]
    conn.close()


def test_household_command_line(tmp_path, capsys):
    from appart import cli
    d, db = migrated(tmp_path, lot_h_seed())
    cfg = str(tmp_path / "affut.toml")
    assert cli.main(["--config", cfg, "household", "show", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["source"] == "db" and doc["kind"] == "rent" and len(doc["custom_criteria"]) == 2
    assert cli.main(["household", "--config", cfg, "set", "budget.rent_max", "1700"]) == 0
    assert json.loads(capsys.readouterr().out)["revision"] == 2
    assert cli.main(["household", "--config", cfg, "set", "budget.rent_max", '"x"']) == 1
    assert "budget.rent_max" in capsys.readouterr().err
    assert cli.main(["--config", cfg, "criteria"]) == 0                    # eval (sub-lot H1)
    assert "criteria eval" in capsys.readouterr().out
