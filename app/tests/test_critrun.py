"""The evaluation run of the criteria (appart/critrun.py, docs/ARCHITECTURE-K.md §12.2.5): shared questions, caps,
priority to the household's cuts, dry run, model disabled. No network: `llm.call` is a fake."""
import pytest

from appart import critrun, customcrit, llm

from test_analyzers import PhotoModel, photo_crit, with_photos
from test_customcrit import LONG, NOW, FakeModel, crit, dash, enable_model, enrich, evals, listing


def listings(conn, n, prefix="l", **kw):
    ids = []
    for i in range(n):
        lid = listing(conn, f"{prefix}{i}", n=i, description=f"Annonce numéro {i} : {LONG}", **kw)
        enrich(conn, lid)
        ids.append(lid)
    return ids


@pytest.fixture
def fake(monkeypatch):
    f = FakeModel()
    monkeypatch.setattr(llm, "call", f)
    return f


def test_two_criteria_same_question_one_call(cfg, conn, fake):
    enable_model(cfg)
    d = dash(cfg)
    customcrit.add(d, crit(label="Calme"), "alice", now=NOW)
    customcrit.add(d, crit(label="Tranquille"), "bruno", now=NOW)          # same phrase, same answer
    d.close()
    ids = listings(conn, 3)
    out = critrun.run(cfg)
    assert out["calls"] == 1 and len(fake.calls) == 1 and len(fake.calls[0]["crits"]) == 1
    served = customcrit.served(conn, customcrit.household_now(cfg))
    assert served == {i: {"x_calme": 1.0, "x_tranquille": 1.0} for i in ids}
    assert critrun.run(cfg)["calls"] == 0                                 # cached


def test_per_run_and_per_day_caps(cfg, conn, fake):
    enable_model(cfg)
    d = dash(cfg)
    customcrit.add(d, crit(), "alice", now=NOW)
    d.close()
    listings(conn, 30)
    cfg.raw["criteria"] = {**customcrit.DEFAULTS, "per_run_cap": 2, "calls_per_day": 3}
    out = critrun.run(cfg)
    assert out["calls"] == 2 and "plafond de 2" in out["stopped"]
    out = critrun.run(cfg)
    assert out["calls"] == 1 and "quotidien" in out["stopped"]
    assert conn.execute("SELECT SUM(n) FROM analyzer_calls").fetchone()[0] == 3
    assert critrun.run(cfg)["calls"] == 0 and len(fake.calls) == 3
    dry = critrun.run(cfg, dry_run=True)
    assert dry["by_analyzer"]["text"] == {"listings": 15, "calls": 3, "this_run": 0, "remaining": 3, "days": 1}


def test_photo_cap_and_photos_only_inside_the_cuts(cfg, conn, monkeypatch):
    enable_model(cfg)
    cid = photo_crit(cfg)
    inside = listings(conn, 3, prefix="in")
    outside = listings(conn, 2, prefix="out", rent_cc=2600.0)            # above the household's rent_max
    for lid in inside + outside:
        with_photos(cfg, conn, lid, n=2)
    m = PhotoModel()
    monkeypatch.setattr(llm, "call", m)
    cfg.raw["criteria"] = {**customcrit.DEFAULTS, "photo_per_run_cap": 2}
    out = critrun.run(cfg)
    assert out["calls"] == 2 and "photo" in out["stopped"]
    out = critrun.run(cfg)
    assert out["calls"] == 1
    asked = {int(c["workdir"].name) for c in m.calls}
    assert asked == set(inside)
    served = customcrit.served(conn, customcrit.household_now(cfg))
    assert set(served) == set(inside) and all(cid in served[i] for i in inside)


def test_dry_run_calls_and_writes_nothing(cfg, conn, fake):
    enable_model(cfg)
    d = dash(cfg)
    customcrit.add(d, crit(), "alice", now=NOW)
    customcrit.add(d, crit(label="Cour", method="keyword", spec={"any": ["sur cour"]}), "alice", now=NOW)
    d.close()
    listings(conn, 7)
    dry = critrun.run(cfg, dry_run=True)
    assert fake.calls == [] and evals(conn) == {} and dry["planned_calls"] == 2 and dry["model_listings"] == 7
    assert conn.execute("SELECT COUNT(*) FROM analyzer_answers").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM analyzer_calls").fetchone()[0] == 0
    assert dry["by_analyzer"]["text"]["this_run"] == 2 and dry["by_analyzer"]["photos"]["calls"] == 0


def test_model_disabled_plain_criteria_evaluated_the_others_left(cfg, conn, fake):
    cfg.raw["enrich"]["enabled"] = False
    d = dash(cfg)
    customcrit.add(d, crit(), "alice", now=NOW)
    customcrit.add(d, crit(label="Cour", method="keyword", spec={"any": ["sur cour"]}), "alice", now=NOW)
    d.close()
    ids = listings(conn, 2)
    out = critrun.run(cfg)
    assert fake.calls == [] and out["stopped"] == llm.DISABLED and out["evaluated"] == 2
    assert customcrit.served(conn, customcrit.household_now(cfg)) == {i: {"x_cour": 1.0} for i in ids}


def test_check_result_types():
    from appart.critapi import Result
    assert critrun.check_result("tri", {}, Result.yes("x"))["score"] == 1.0
    assert critrun.check_result("tri", {}, Result.score(0.3))["error"] == "bad_result"
    assert critrun.check_result("scale", {}, Result.score(0.3))["score"] == 0.3
    assert critrun.check_result("number", {}, Result.number(23.5))["num"] == 23.5
    assert critrun.check_result("number", {}, Result(float("nan")))["status"] == "failed"
    assert critrun.check_result("enum", {"a": 1, "b": 0}, Result.choice("a"))["cat"] == "a"
    assert critrun.check_result("enum", {"a": 1, "b": 0}, Result.choice("z"))["status"] == "failed"
    assert critrun.check_result("tri", {}, Result(None, 0.0))["value"] == "unknown"
    assert critrun.check_result("tri", {}, {"value": True})["status"] == "failed"
    assert critrun.check_result("tri", {}, Result(True, 2.0))["status"] == "failed"
