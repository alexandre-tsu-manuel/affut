"""Lot K, sub-lot K0 (docs/ARCHITECTURE-K.md §12.4.2): the tables and columns of the generic criteria framework are
added to a database of the former schema, twice without harm; the `model` rows of criteria_evals are copied once
into analyzer_answers; `paths.criteria_dir` is a known key of affut.toml."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from appart import deploy, household
from appart.analyzers import ask_fp
from appart.db import connect
from appart.store import upsert_listing

from conftest import record

NOW = "2026-11-26T10:00:00Z"
REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("dash_schema_k0", REPO / "web" / "dash" / "schema.py")
schema = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(schema)


def _evals(c):
    return [dict(r) for r in c.execute("SELECT listing_id, version, method, status, value, score, evidence "
                                       "FROM criteria_evals ORDER BY listing_id, version")]


def test_a_database_of_the_former_schema_gains_the_tables_and_keeps_its_evaluations(tmp_path):
    path = tmp_path / "old.db"
    c = connect(path)
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    ids = [upsert_listing(c, run_id, NOW, "bienici", s, record()) for s in "ab"]
    ids = [r[0] for r in c.execute("SELECT id FROM listings ORDER BY id")]
    for lid in ids:
        c.execute("INSERT INTO criteria_evals(listing_id, version, input_hash, method, status, value, score, "
                  "confidence, evidence, model, computed_at) VALUES (?, 'v_model', 'h', 'model', 'ok', 'yes', 1, 0.9, "
                  "'sans vis-à-vis', 'sonnet', ?)", (lid, NOW))
        c.execute("INSERT INTO criteria_evals(listing_id, version, input_hash, method, status, value, score, "
                  "confidence, evidence, model, computed_at) VALUES (?, 'v_field', 'h2', 'field', 'ok', 'no', 0, 1, "
                  "'2', NULL, ?)", (lid, NOW))
    c.commit()
    before = _evals(c)
    # back to the schema before lot K
    c.execute("DROP TABLE analyzer_answers")
    c.execute("DROP TABLE analyzer_calls")
    c.execute("ALTER TABLE criteria_evals DROP COLUMN num")
    c.execute("ALTER TABLE criteria_evals DROP COLUMN cat")
    c.execute("DELETE FROM meta WHERE key = 'analyzer_answers_v1'")
    c.commit()
    c.close()
    for _ in range(2):                                          # the migrations run twice: same result
        c = connect(path)
        cols = {r[1] for r in c.execute("PRAGMA table_info(criteria_evals)")}
        assert {"num", "cat"} <= cols
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"analyzer_answers", "analyzer_calls"} <= tables
        assert _evals(c) == before                              # counts and values of criteria_evals unchanged
        copied = [dict(r) for r in c.execute("SELECT listing_id, ask_fp, status, value, score, evidence, model "
                                             "FROM analyzer_answers ORDER BY listing_id")]
        assert [(r["listing_id"], r["ask_fp"], r["value"]) for r in copied] == [(i, "v_model", "yes") for i in ids]
        assert all(r["evidence"] == "sans vis-à-vis" and r["model"] == "sonnet" for r in copied)
        c.close()


def test_the_copy_runs_once(tmp_path):
    c = connect(tmp_path / "a.db")
    run_id = c.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (NOW,)).lastrowid
    upsert_listing(c, run_id, NOW, "bienici", "a", record())
    lid = c.execute("SELECT id FROM listings").fetchone()[0]
    c.execute("INSERT INTO criteria_evals(listing_id, version, input_hash, method, status, computed_at) "
              "VALUES (?, 'later', 'h', 'model', 'ok', ?)", (lid, NOW))
    c.commit()
    c.close()
    c = connect(tmp_path / "a.db")                              # flag already set at creation: nothing copied
    assert c.execute("SELECT count(*) FROM analyzer_answers").fetchone()[0] == 0
    c.close()


def test_local_criteria_table_and_read_local(tmp_path):
    conn = sqlite3.connect(tmp_path / "dashboard.db")
    conn.row_factory = sqlite3.Row
    schema.ensure(conn)
    schema.ensure(conn)                                         # idempotent
    d = {"label": "Grand séjour", "answer": "number", "unit": "m²", "curve": {"zero": 18, "full": 30},
         "ask": [{"id": "sejour", "analyzer": "field", "path": "home.living_m2"}]}
    conn.execute("INSERT INTO local_criteria(id, slug, version, state, position, def, synced_at) "
                 "VALUES ('x_grand_sejour', 'grand_sejour', 'abc', 'active', 1, ?, ?)", (json.dumps(d), NOW))
    conn.execute("INSERT INTO local_criteria(id, slug, version, state, position, def, synced_at, removed_at) "
                 "VALUES ('x_gone', 'gone', 'def', 'active', 2, '{\"label\": \"Gone\", \"answer\": \"tri\"}', ?, ?)",
                 (NOW, NOW))
    conn.commit()
    rows = household.read_local(conn)
    assert [r["id"] for r in rows] == ["x_grand_sejour"]
    r = rows[0]
    assert r["origin"] == "disk" and r["answer"] == "number" and r["method"] == "field" and r["label"] == "Grand séjour"
    assert set(household.CUSTOM_COLUMNS) <= set(r)
    assert [x["id"] for x in household.read_local(conn, removed=True)] == ["x_grand_sejour", "x_gone"]
    conn.close()


def test_criteria_dir_is_a_known_path(tmp_path):
    p = tmp_path / "affut.toml"
    p.write_text('schema = 1\n[paths]\ncriteria_dir = "my-criteria"\n', encoding="utf-8")
    d = deploy.load(p, env={})
    assert d.path("criteria_dir") == (tmp_path / "my-criteria").resolve()
    p.write_text("schema = 1\n", encoding="utf-8")
    assert deploy.load(p, env={}).path("criteria_dir") == (tmp_path / "criteria").resolve()
    assert deploy.load(p, env={"AFFUT_CRITERIA_DIR": str(tmp_path / "x")}).path("criteria_dir") == tmp_path / "x"
    p.write_text('schema = 1\n[paths]\ncriteria_folder = "x"\n', encoding="utf-8")
    with pytest.raises(deploy.ConfigError) as e:
        deploy.load(p, env={})
    assert {x["path"] for x in e.value.errors} == {"paths.criteria_folder"}


def test_criteria_budget_keys_are_known(tmp_path):
    p = tmp_path / "affut.toml"
    p.write_text("schema = 1\n[advanced.criteria]\nphoto_per_run_cap = 3\ncalls_per_day = 40\nmax_model = 2\n"
                 "max_total = 10\nmax_photos = 2\nmodule_seconds = 30\n", encoding="utf-8")
    deploy.load(p, env={})


def test_ask_fingerprint_ignores_spacing_and_changes_with_the_question():
    a = {"id": "q", "analyzer": "text", "question": "Une  pièce bureau.", "answer": "tri"}
    assert ask_fp(a) == ask_fp({**a, "question": " Une pièce bureau. "}) == ask_fp({**a, "id": "other"})
    assert ask_fp(a) != ask_fp({**a, "question": "Une pièce bureau ?"})
    assert len(ask_fp(a)) == 16


def test_old_sqlite_without_meta_flag_table_is_fine(tmp_path):
    # a database created by sqlite3 alone (no table at all) opens and gets everything
    sqlite3.connect(tmp_path / "empty.db").close()
    c = connect(tmp_path / "empty.db")
    assert c.execute("SELECT value FROM meta WHERE key = 'analyzer_answers_v1'").fetchone() is not None
    c.close()


def test_a_household_that_enabled_a_retired_criterion_still_loads(tmp_path):
    # lot K §12.1: office / pets / summer / layout / aesthetic left the registry; a former seed or stored household
    # that enabled one is valid, and the id is dropped when read
    p = tmp_path / "affut.toml"
    p.write_text('schema = 1\n[household.criteria]\nenabled = ["office", "pets"]\n', encoding="utf-8")
    d = deploy.load(p, env={})
    assert "office" not in household.seed(d)[0]["criteria"]["enabled"]
    s = household.default_settings(False)
    s["criteria"]["enabled"] = ["pets", "summer"]
    assert not [e for e in household.settings_errors(s, []) if e["path"].startswith("criteria.enabled")]
    assert household.drop_retired(s)["criteria"]["enabled"] == []


def test_disk_criteria_count_before_the_household_is_first_saved(tmp_path):
    # a fresh install: dashboard.db has local_criteria rows but no household_settings row yet
    p = tmp_path / "affut.toml"
    p.write_text("schema = 1\n", encoding="utf-8")
    d = deploy.load(p, env={})
    d.path("dashboard_db").parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(d.path("dashboard_db"))
    schema.ensure(conn)
    conn.execute("DELETE FROM household_settings")
    conn.execute("INSERT INTO local_criteria(id, slug, version, state, position, def, synced_at) VALUES "
                 "('x_wc', 'wc', 'v', 'active', 1, '{\"label\": \"WC\", \"answer\": \"tri\"}', ?)", (NOW,))
    conn.commit()
    conn.close()
    h = household.load(d)
    assert h.source == "default" and [c["id"] for c in h.custom] == ["x_wc"]
