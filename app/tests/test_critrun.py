"""The evaluation run of the criteria (appart/critrun.py, docs/ARCHITECTURE.md §8.6): shared questions, caps,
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


def test_scale_keeps_full_precision(cfg, conn, fake, tmp_path):
    from appart.critapi import Result
    from test_critlocal import setup_dirs, write
    assert critrun.check_result("scale", {}, Result.score(1 / 3))["score"] == 1 / 3          # not rounded
    cfg.raw["enrich"]["enabled"] = False
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, slug="tiers", toml='label = "Tiers"\nanswer = "scale"\n[value]\nmodule = "evaluate.py"\n',
          module="from appart.critapi import Result\n\n\ndef evaluate(listing, answers, params):\n"
                 "    return Result.score(1 / 3, evidence='un tiers')\n")
    ids = listings(conn, 2)
    assert critrun.run(cfg)["evaluated"] == 2
    assert {r[0] for r in conn.execute("SELECT score FROM criteria_evals")} == {1 / 3}
    assert critrun.run(cfg)["evaluated"] == 0                    # the stored value compares equal: no rewrite
    assert customcrit.served(conn, customcrit.household_now(cfg)) == {i: {"x_tiers": 1 / 3} for i in ids}


# ------------------------------------------------------------------------------------------------ disk criteria
DISK_TOML = """label = "Une pièce bureau"
answer = "tri"
[params]
occupied = 1
[[ask]]
id = "office"
analyzer = "text"
question = "L'annonce décrit une pièce bureau."
[value]
module = "evaluate.py"
"""
YES_MODULE = """from appart.critapi import Result


def evaluate(listing, answers, params):
    a = answers["office"]
    return Result.yes(a.evidence) if a.known and a.value else Result.no("no office")
"""


def test_module_changed_no_call_whole_stock_recomputed(cfg, conn, fake, tmp_path):
    from test_critlocal import setup_dirs, write
    enable_model(cfg)
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=DISK_TOML, module=YES_MODULE)
    ids = listings(conn, 3)
    out = critrun.run(cfg)
    assert out["calls"] == 1 and out["evaluated"] == 3 and out["synced"]["new"] == ["x_piece_bureau"]
    h = customcrit.household_now(cfg)
    assert customcrit.served(conn, h) == {i: {"x_piece_bureau": 1.0} for i in ids}
    write(cdir, toml=DISK_TOML, module=YES_MODULE.replace("Result.yes(a.evidence) if", "Result.no('') if"))
    out = critrun.run(cfg)
    assert out["calls"] == 0 and out["evaluated"] == 3 and len(fake.calls) == 1
    h = customcrit.household_now(cfg)
    assert customcrit.served(conn, h) == {i: {"x_piece_bureau": 0.0} for i in ids}
    d = customcrit.detail(conn, h, ids[0])["x_piece_bureau"]
    assert d["origin"] == "disk" and d["answers"][0]["id"] == "office" and d["answers"][0]["known"] is True
    # the same question in another criterion: answered from the cache
    write(cdir, slug="bureau_bis", toml=DISK_TOML, module=YES_MODULE)
    out = critrun.run(cfg)
    assert out["calls"] == 0                    # same version as the first module's: its rows are still there
    served = customcrit.served(conn, customcrit.household_now(cfg))
    assert all(served[i]["x_bureau_bis"] == 1.0 and served[i]["x_piece_bureau"] == 0.0 for i in ids)


def test_a_failing_module_gives_failed_rows_and_is_suspended(cfg, conn, fake, tmp_path, monkeypatch):
    from test_critlocal import setup_dirs, write
    enable_model(cfg)
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=DISK_TOML, module=YES_MODULE.replace('a = answers["office"]', "raise ValueError('boom')"))
    write(cdir, slug="wc", module=None, toml='label = "WC"\nanswer = "tri"\n[[ask]]\nid = "wc"\n'
                                              'analyzer = "field"\npath = "floor"\nop = ">="\nvalue = 0\n')
    listings(conn, 4, floor=2)
    monkeypatch.setattr(critrun, "FAILURES_IN_A_ROW", 2)
    out = critrun.run(cfg)
    assert "suspended" in out["errors"]["x_piece_bureau"] and out["failed"] == 2
    assert out["by_criterion"]["x_wc"] == 4                                 # the other criterion goes on
    rows = [dict(r) for r in conn.execute("SELECT * FROM criteria_evals WHERE status = 'failed'")]
    assert len(rows) == 2 and all("boom" in r["error"] for r in rows)


def test_unless_known_saves_the_photo_call(cfg, conn, tmp_path, monkeypatch):
    from test_critlocal import setup_dirs, write
    enable_model(cfg)
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml="""label = "Sans vis-à-vis"
answer = "tri"
[[ask]]
id = "said"
analyzer = "text"
question = "L'annonce dit que la vue est dégagée, sans vis-à-vis."
[[ask]]
id = "seen"
analyzer = "photos"
question = "Les fenêtres donnent-elles sur un vis-à-vis proche ?"
unless_known = ["said"]
[value]
module = "evaluate.py"
""", module="""from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    if answers["said"].known:
        return Result.yes("text") if answers["said"].value else Result.no("text")
    if answers["seen"].known:
        return Result.no("photo") if answers["seen"].value else Result.yes("photo")
    return unknown()
""")
    a = listing(conn, "a", description=f"Vue dégagée sans vis-à-vis. {LONG}")
    b = listing(conn, "b", n=1, description=f"Annonce simple. {LONG}")
    for lid in (a, b):
        enrich(conn, lid)
        with_photos(cfg, conn, lid, n=2)
    calls = []

    def model(cfg_, *, system, prompt, schema, section="enrich", read_tool=False, workdir=None, images=(), **kw):
        from test_customcrit import blocks
        crits, docs = blocks(prompt)
        calls.append(("photos" if read_tool else "text", [d["ref"] for d in docs], workdir))
        res = []
        for d in docs:
            if read_tool:
                ans = {"value": "yes", "evidence": "photo 1: immeuble en face"}
            elif "Vue dégagée" in d["description"]:
                ans = {"value": "yes", "evidence": "Vue dégagée sans vis-à-vis"}
            else:
                ans = {"value": "unknown", "evidence": ""}
            res.append({"ref": d["ref"], "answers": [dict(ans, id=c["id"], score=None, confidence=0.9)
                                                     for c in crits]})
        return llm.Result(structured={"results": res}, model_resolved="fake", tools_used=["Read"] if read_tool else [])
    monkeypatch.setattr(llm, "call", model)
    out = critrun.run(cfg)
    assert [c[0] for c in calls] == ["text", "photos"] and int(calls[1][2].name) == b
    served = customcrit.served(conn, customcrit.household_now(cfg))
    assert served == {a: {"x_piece_bureau": 1.0}, b: {"x_piece_bureau": 0.0}}
    assert out["calls"] == 2 and critrun.run(cfg)["calls"] == 0


def test_model_disabled_disk_criteria_without_model_are_evaluated(cfg, conn, fake, tmp_path):
    from pathlib import Path
    from test_critlocal import setup_dirs, write
    cfg.raw["enrich"]["enabled"] = False
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=DISK_TOML, module=YES_MODULE)
    write(cdir, slug="grand_sejour", module=None, toml='label = "Grand séjour"\nanswer = "number"\nunit = "m²"\n'
                                                        '[curve]\nzero = 18\nfull = 30\n[[ask]]\nid = "s"\n'
                                                        'analyzer = "field"\npath = "surface"\n')
    ids = listings(conn, 2)
    out = critrun.run(cfg)
    assert fake.calls == [] and out["stopped"] == llm.DISABLED
    h = customcrit.household_now(cfg)
    assert customcrit.served(conn, h) == {i: {"x_grand_sejour": {"n": 70.0}} for i in ids}
    deploy = type("D", (), {"service_enabled": lambda self, n: n != "enrich",
                            "path": lambda self, n: Path(cfg.db_path) if n == "db" else cdir})()
    customcrit._coverage_cache.clear()
    es = {e["id"]: e for e in customcrit.entries(h, deploy)}
    assert es["x_piece_bureau"]["available"] is False
    assert es["x_piece_bureau"]["custom"]["unavailable_reason"] == "enrich_disabled"
    g = es["x_grand_sejour"]["custom"]
    assert es["x_grand_sejour"]["available"] is True and g["origin"] == "disk" and g["unit"] == "m²"
    assert g["curve"] == {"zero": 18, "full": 30} and g["asks"] == [{"id": "s", "analyzer": "field", "question": ""}]
    assert g["path"] == str(cdir / "grand_sejour") and g["answer"] == "number"
