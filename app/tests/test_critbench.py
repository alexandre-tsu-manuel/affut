"""The bench of a criterion written on the server (appart/critbench.py, docs/ARCHITECTURE-K.md §12.2.6): nothing
written in the served tables, no call without --calls, failed rows for a bad module."""
from appart import critbench, llm

from test_critlocal import setup_dirs, write
from test_critrun import DISK_TOML, YES_MODULE, listings
from test_customcrit import FakeModel, enable_model


def counts(conn):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("criteria_evals", "analyzer_answers", "analyzer_calls")}


def test_bench_writes_nothing_served_and_calls_only_when_allowed(cfg, conn, tmp_path, monkeypatch):
    enable_model(cfg)
    write(setup_dirs(cfg, tmp_path), toml=DISK_TOML, module=YES_MODULE)
    ids = listings(conn, 6)
    f = FakeModel()
    monkeypatch.setattr(llm, "call", f)
    rep = critbench.bench(cfg, "piece_bureau", sample=4)
    assert f.calls == [] and rep["calls"] == 0 and rep["listings"] == 4 and rep["missing"] == 4
    assert rep["calls_needed"] == 1 and counts(conn)["criteria_evals"] == 0
    assert all(r["answers"][0]["reason"] == "not_yet" for r in rep["rows"])
    text = critbench.render(rep)
    assert "--calls 1" in text and "not asked yet" in text
    rep = critbench.bench(cfg, "piece_bureau", listing_ids=ids[:2], calls=1)
    assert len(f.calls) == 1 and rep["calls"] == 1 and [r["id"] for r in rep["rows"]] == ids[:2]
    assert {r["value"] for r in rep["rows"]} == {"yes"} and rep["missing"] == 0
    c = counts(conn)
    assert c["criteria_evals"] == 0 and c["analyzer_answers"] == 2 and c["analyzer_calls"] == 1
    assert "one single value everywhere (yes)" in rep["warnings"]
    md = critbench.render_md(rep)
    assert md.startswith("### x_piece_bureau") and "| #" in md
    # the cache is read: no new call
    rep = critbench.bench(cfg, "piece_bureau", listing_ids=ids[:2], calls=3)
    assert len(f.calls) == 1 and rep["calls"] == 0


def test_a_bad_result_or_an_exception_is_a_failed_row(cfg, conn, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=DISK_TOML, module="""from appart.critapi import Result


def evaluate(listing, answers, params):
    if listing.fields.get("floor") == 1:
        raise ValueError("boom")
    if listing.fields.get("floor") == 2:
        return Result.score(0.5)                 # a scale value for a tri criterion: refused
    return Result.no("rien")
""")
    ids = [*listings(conn, 1, prefix="a", floor=1), *listings(conn, 1, prefix="b", floor=2),
           *listings(conn, 1, prefix="c", floor=3)]
    rep = critbench.bench(cfg, "piece_bureau", listing_ids=ids)
    by = {r["id"]: r for r in rep["rows"]}
    assert by[ids[0]]["status"] == "failed" and "boom" in by[ids[0]]["error"]
    assert by[ids[1]]["status"] == "failed" and by[ids[1]]["error"].startswith("bad_result")
    assert by[ids[2]]["status"] == "ok" and by[ids[2]]["value"] == "no"
    assert "2 result(s) refused or failed" in rep["warnings"]
    assert counts(conn)["criteria_evals"] == 0
