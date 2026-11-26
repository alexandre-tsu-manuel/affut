"""`python -m appart setup status` (docs/ARCHITECTURE.md §5.4): seven lines on an empty install and
exit 1; exit 0 on a complete one; a secret never appears in the output, --json included; the --json shape is stable;
read only (no file created, no local criterion module imported, no network request without --online)."""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

from appart import deploy, setupcli
from appart.db import connect

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("dash_schema_kc", REPO / "web" / "dash" / "schema.py")
dash_schema = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dash_schema)

NOW = "2026-11-26T10:00:00Z"
SECRETS = {"AFFUT_AUTH_GOOGLE_CLIENT_SECRET": "gsecret-Zq81-never-printed",
           "AFFUT_IMAP_USER": "alerts@example.org", "AFFUT_IMAP_PASSWORD": "imap-pw-Kx29-never-printed",
           "AFFUT_SECRET_KEY": "k" * 48}
STEP_IDS = ["public_url", "sign_in", "mailbox", "search", "criteria", "region", "start"]

COMPLETE = """
schema = 1
[server]
public_url = "https://homes.example.org/affut/"
[paths]
var_dir = "./var"
data_dir = "./data"
[auth.providers.google]
preset = "google"
client_id = "1234-example.apps.googleusercontent.com"
[sources]
enabled = ["captures", "mail"]
[sources.mail]
host = "imap.example.org"
authserv_id = "mx.example.org"
sites = ["leboncoin", "seloger"]
[enrich]
enabled = false
[routing]
enabled = false
[journeys]
enabled = false
[household]
name = "Alice and Bruno"
[household.search]
kind = "{kind}"
zone = {{ kind = "isochrone", destination = "d_k3f9zq2m", minutes = 40 }}
exclude_departments = []
[household.budget]
{budget}
[[household.destinations]]
id = "d_k3f9zq2m"
label = "Office"
lat = 48.85
lon = 2.35
mode = "drive"
members = []
max_minutes = 40
role = "score"
"""


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network request during setup status")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    deploy.reset()


def _files(root: Path) -> set[str]:
    """The files under root; the -wal / -shm companions that SQLite keeps next to a WAL database, even for a
    read-only reader, are not data."""
    return {str(p.relative_to(root)) for p in root.rglob("*") if not p.name.endswith(("-wal", "-shm"))}


def empty_install(tmp_path) -> Path:
    p = tmp_path / "affut.toml"
    p.write_text('schema = 1\n[paths]\nvar_dir = "./var"\ndata_dir = "./data"\n', encoding="utf-8")
    return p


def complete_install(tmp_path, kind="rent") -> Path:
    budget = "price_max = 350000" if kind == "buy" else "rent_max = 1500"
    p = tmp_path / "affut.toml"
    p.write_text(COMPLETE.format(kind=kind, budget=budget), encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    for name in setupcli.REGION_FILES:
        (data / name).write_text("{}", encoding="utf-8")
    var = tmp_path / "var"
    var.mkdir()
    d = sqlite_dash(var / "dashboard.db")
    d.execute("INSERT INTO members(id, display_name, role, color, created_at, updated_at) "
              "VALUES ('p1', 'Alice', 'owner', 0, ?, ?)", (NOW, NOW))
    d.execute("INSERT INTO identities(provider, subject, issuer, member_id, created_at) "
              "VALUES ('google', 'sub-1', 'https://accounts.google.com', 'p1', ?)", (NOW,))
    d.commit()
    d.close()
    c = connect(var / "appart.db")
    for source in ("leboncoin", "seloger"):
        c.execute("INSERT INTO runs(source, started_at, finished_at, status) VALUES (?, ?, ?, 'ok')", (source, NOW, NOW))
    for i, kind_ in enumerate(("lbc_alert", "lbc_alert", "seloger_alert")):
        c.execute("INSERT INTO mail_messages(folder, uidvalidity, uid, size, sha256, fetched_at, kind, parsed_at, "
                  "n_listings) VALUES ('INBOX', 7, ?, 10, ?, ?, ?, ?, 2)", (i + 1, f"h{i}", NOW, kind_, NOW))
    c.commit()
    c.close()
    (tmp_path / "criteria-wishlist.md").write_text(
        "# Criteria requested\n\n| # | Date | Request, in the user's words | Decision | Criterion | State | Notes |\n"
        "|---|---|---|---|---|---|---|\n"
        "| 1 | 2026-11-26 | \"no ground floor\" | core | `ground_floor` | active | set by each member |\n"
        "| 2 | 2026-11-26 | \"10 minutes from a school\" | impossible | | refused | no school in the data |\n",
        encoding="utf-8")
    return p


def sqlite_dash(path: Path):
    import sqlite3
    c = sqlite3.connect(path)
    c.executescript(dash_schema.DDL)
    return c


def run(capsys, *args) -> tuple[int, str]:
    code = setupcli.main(list(args))
    return code, capsys.readouterr().out


# ---- empty and complete installations ------------------------------------------------------------
def test_empty_install_seven_lines_and_exit_1(tmp_path, capsys, monkeypatch):
    for v in SECRETS:
        monkeypatch.delenv(v, raising=False)
    cfg = empty_install(tmp_path)
    before = _files(tmp_path)
    code, out = run(capsys, "--config", str(cfg), "status")
    assert code == 1
    numbered = [line for line in out.splitlines()[1:] if line[:2].strip().isdigit()]
    assert [int(line[:2]) for line in numbered] == [1, 2, 3, 4, 5, 6, 7]
    assert out.splitlines()[0].startswith("Affût: installation status (")
    assert "missing" in out
    assert _files(tmp_path) == before                       # read only: no database, no folder created


def test_complete_install_exit_0(tmp_path, capsys, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    before = _files(tmp_path)
    code, out = run(capsys, "--config", str(cfg), "status")
    assert code == 0, out
    assert "missing" not in out
    assert "a***@example.org" in out and "1 owner(s) signed in" in out
    assert "40 min around \"Office\"" in out and "rent max 1500" in out
    assert "wish list: 2 request(s)" in out
    assert _files(tmp_path) == before


def test_a_secret_never_appears_in_the_output(tmp_path, capsys, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    for args in (("status",), ("status", "--json")):
        _, out = run(capsys, "--config", str(cfg), *args)
        for v in SECRETS.values():
            assert v not in out
    # a missing secret is named, never shown
    monkeypatch.delenv("AFFUT_IMAP_PASSWORD")
    code, out = run(capsys, "--config", str(cfg), "status")
    assert code == 1 and "AFFUT_IMAP_PASSWORD is not set" in out
    assert SECRETS["AFFUT_IMAP_USER"] not in out


def test_json_shape_is_stable(tmp_path, capsys, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    for cfg, code in ((empty_install(a), 1), (complete_install(b), 0)):
        rc, out = run(capsys, "--config", str(cfg), "status", "--json")
        rep = json.loads(out)
        assert rc == code == rep["exit"]
        assert set(rep) == {"schema", "config", "exit", "errors", "steps"} and rep["schema"] == 1
        assert [s["id"] for s in rep["steps"]] == STEP_IDS
        assert [s["n"] for s in rep["steps"]] == list(range(1, 8))
        for s in rep["steps"]:
            assert set(s) == {"n", "id", "title", "rows"} and s["rows"]
            for r in s["rows"]:
                assert set(r) == {"status", "text"} and r["status"] in ("done", "missing", "todo")


def test_invalid_affut_toml_exit_2(tmp_path, capsys):
    p = tmp_path / "affut.toml"
    p.write_text("schema = 1\n[server]\nnot_a_key = 1\n", encoding="utf-8")
    code, out = run(capsys, "--config", str(p), "status")
    assert code == 2 and "invalid" in out
    code, out = run(capsys, "--config", str(p), "status", "--json")
    rep = json.loads(out)
    assert code == 2 and rep["exit"] == 2 and rep["errors"] and [s["id"] for s in rep["steps"]] == STEP_IDS


# ---- the steps ------------------------------------------------------------------------------------
def _step(rep, key):
    return next(s for s in rep["steps"] if s["id"] == key)


def test_buy_checks_the_mailbox_and_says_sale_alerts_are_not_validated(tmp_path, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    rep = setupcli.status(str(complete_install(tmp_path, kind="buy")))
    rows = _step(rep, "mailbox")["rows"]
    assert rows[0] == {"status": "todo", "text": "this search is a purchase: the sale alerts are read with rules not "
                                                 "validated yet (docs/SOURCES.md, sale mode of the mail alerts)"}
    texts = " | ".join(r["text"] for r in rows[1:])
    assert "a***@example.org" in texts and "skipped" not in texts       # the mailbox is checked as in rent


def test_mailbox_reports_a_silent_site_and_the_deprecated_env_file(tmp_path, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AFFUT_IMAP_USER")
    cfg = complete_install(tmp_path)
    text = cfg.read_text(encoding="utf-8").replace('sites = ["leboncoin", "seloger"]',
                                                   'sites = ["leboncoin", "seloger", "pap"]\nenv_file = "imap.env"')
    cfg.write_text(text, encoding="utf-8")
    (tmp_path / "imap.env").write_text("IMAP_USER=bruno@example.org\n", encoding="utf-8")
    rep = setupcli.status(str(cfg))
    rows = _step(rep, "mailbox")["rows"]
    texts = " | ".join(r["text"] for r in rows)
    assert "user b***@example.org" in texts and "bruno@example.org" not in json.dumps(rep)
    assert any(r["status"] == "todo" and "env_file is deprecated" in r["text"] for r in rows)
    assert any(r["status"] == "todo" and r["text"].startswith("pap: no alert received (leboncoin 2, seloger 1)")
               for r in rows)


def test_wishlist_rows_without_decision_french_or_english(tmp_path):
    p = tmp_path / "criteria-wishlist.md"
    p.write_text("| # | Date | Demande | Décision | Critère | État | Notes |\n|---|---|---|---|---|---|---|\n"
                 "| 1 | 2026-11-26 | « pas de rez-de-chaussée » | noyau | ground_floor | actif | |\n"
                 "| 2 | 2026-11-26 | « une pièce pour télétravailler » | module | x_office | à l'essai | |\n"
                 "| 4 | 2026-11-26 | \"a quiet street\" | | | requested | |\n", encoding="utf-8")
    rows = setupcli.read_wishlist(p)
    assert [(r["n"], r["decision"], r["state"]) for r in rows] == [
        ("1", "core", "active"), ("2", "module", "trial"), ("4", None, "requested")]


def test_local_criteria_are_read_without_importing_their_module(tmp_path, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    crit = tmp_path / "criteria" / "quiet_street"
    crit.mkdir(parents=True)
    (crit / "criterion.toml").write_text('schema = 1\nlabel = "Quiet street"\nstate = "off"\n', encoding="utf-8")
    (crit / "evaluate.py").write_text("raise SystemExit('imported')\n", encoding="utf-8")
    broken = tmp_path / "criteria" / "broken"
    broken.mkdir()
    (broken / "criterion.toml").write_text("label = \n", encoding="utf-8")
    before = set(sys.modules)
    rep = setupcli.status(str(cfg))
    assert not [m for m in set(sys.modules) - before if "quiet_street" in m or m.startswith("affut_local")]
    rows = _step(rep, "criteria")["rows"]
    assert rows[0]["status"] == "done" and "local: 0 active" in rows[0]["text"]
    assert any(r["status"] == "missing" and r["text"].startswith("broken:") for r in rows)
    assert rep["exit"] == 1


def test_online_is_the_only_way_to_the_network(tmp_path, monkeypatch):
    """Without --online nothing connects (the autouse fixture refuses it); with it, healthz is asked."""
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    asked = []

    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=0: asked.append(url) or Answer())
    from appart import mail
    monkeypatch.setattr(mail, "check_report", lambda cfg: {
        "folders": {"INBOX": {"messages": 3, "error": None}}, "sites": {"leboncoin": 2, "seloger": 0}})
    rep = setupcli.status(str(cfg), online=True)
    assert asked == ["http://127.0.0.1:8767/healthz"]
    start = " | ".join(r["text"] for r in _step(rep, "start")["rows"])
    assert "answers" in start
    mailbox = _step(rep, "mailbox")["rows"]
    assert any(r["text"] == "online: login ok · messages INBOX 3" for r in mailbox)
    assert any(r["text"].startswith("online: seloger: no alert") for r in mailbox)


@pytest.mark.parametrize("days, words", [(5, "only"), (-1, "expired"), (60, None)])
def test_region_says_when_the_timetable_is_ending(tmp_path, monkeypatch, days, words):
    from datetime import date, timedelta

    from appart import region
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    d = deploy.load(cfg)
    g = region.gtfs_dirs(region.load(d), d.path("data_dir"))[0]
    Path(g["dir"]).mkdir(parents=True)
    end = date.today() + timedelta(days=days)
    (Path(g["dir"]) / "calendar.txt").write_text(
        f"service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
        f"S,1,1,1,1,1,0,0,20260101,{end:%Y%m%d}\n", encoding="utf-8")
    rows = _step(setupcli.status(str(cfg)), "region")["rows"]
    todo = [r["text"] for r in rows if r["status"] == "todo"]
    if words is None:
        assert todo == [] and any(f"timetable valid until {end:%Y-%m-%d}" in r["text"] for r in rows)
    else:
        assert len(todo) == 1 and words in todo[0] and "region build --step gtfs" in todo[0], todo


def test_region_files_named_in_advanced_paths_are_the_ones_checked(tmp_path, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    (tmp_path / "data" / "communes_scope.json").unlink()
    elsewhere = tmp_path / "zone"
    elsewhere.mkdir()
    (elsewhere / "my_communes.json").write_text("{}", encoding="utf-8")
    cfg.write_text(cfg.read_text(encoding="utf-8") + '\n[advanced.paths]\ncommunes = "zone/my_communes.json"\n',
                   encoding="utf-8")
    rows = _step(setupcli.status(str(cfg)), "region")["rows"]
    assert not any(r["status"] == "missing" for r in rows), rows
    (elsewhere / "my_communes.json").unlink()
    missing = [r["text"] for r in _step(setupcli.status(str(cfg)), "region")["rows"] if r["status"] == "missing"]
    assert len(missing) == 1 and "my_communes.json" in missing[0], missing


def test_start_names_the_frozen_legacy_data_and_the_former_formulas(tmp_path, monkeypatch):
    import sqlite3
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    c = connect(tmp_path / "var" / "appart.db")
    from appart.store import upsert_listing
    from conftest import record
    run_id = c.execute("SELECT id FROM runs LIMIT 1").fetchone()[0]
    lid = upsert_listing(c, run_id, NOW, "bienici", "a", record())[0]
    c.execute("INSERT INTO legacy_fields VALUES (?, '{\"surface_eff\": 50.0}', ?)", (lid, NOW))
    c.commit()
    c.close()
    d = sqlite3.connect(tmp_path / "var" / "dashboard.db")
    d.execute("CREATE TABLE IF NOT EXISTS formulas (profile TEXT PRIMARY KEY, settings TEXT NOT NULL, base TEXT, "
              "state TEXT NOT NULL, updated_at TEXT NOT NULL)")             # web/dash/userdb.py
    d.execute("INSERT INTO formulas(profile, settings, state, updated_at) VALUES ('p1', ?, 'settled', ?)",
              (json.dumps({"version": 5, "weights": {"cost": 50, "layout": 10}}), NOW))
    d.commit()
    d.close()
    rows = [r["text"] for r in _step(setupcli.status(str(cfg)), "start")["rows"]]
    assert any(t.startswith("1 listing(s) keep values of the former version") and "frozen legacy data" in t
               for t in rows), rows
    assert any("former member formulas bound to retired lines" in t and "migrate-formulas" in t for t in rows), rows


def test_start_says_when_the_former_values_are_not_copied_yet(tmp_path, monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    cfg = complete_install(tmp_path)
    c = connect(tmp_path / "var" / "appart.db")
    from appart.store import upsert_listing
    from conftest import record
    lid = upsert_listing(c, c.execute("SELECT id FROM runs LIMIT 1").fetchone()[0], NOW, "bienici", "a", record())[0]
    c.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, ?, 1, ?)",
              (lid, NOW, json.dumps({"home": {"layout": {"office_room": True}}})))
    c.execute("DELETE FROM meta WHERE key = 'legacy_fields_v1'")
    c.commit()
    c.close()
    rows = _step(setupcli.status(str(cfg)), "start")["rows"]
    assert any(r["status"] == "todo" and "not copied yet: start the server" in r["text"] for r in rows), rows
    c = connect(tmp_path / "var" / "appart.db")                     # what the server's start-up does
    c.close()
    rows = _step(setupcli.status(str(cfg)), "start")["rows"]
    assert any(r["text"].startswith("1 listing(s) keep values of the former version") for r in rows), rows
