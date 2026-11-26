"""Removal state machine, through the same runner as the real sources."""
import sqlite3

import pytest

from appart.collect import run_source
from appart.http import SourceBlocked
from appart.readlayer import load_listings
from appart.sources.base import Check

from conftest import FakeClient, FakeSource, record


def row(conn, sid):
    return conn.execute("SELECT * FROM listings WHERE source='fake' AND source_id=?", (sid,)).fetchone()


def history(conn, sid, field):
    return [(h["old_value"], h["new_value"]) for h in conn.execute(
        "SELECT h.* FROM listing_history h JOIN listings l ON l.id=h.listing_id "
        "WHERE l.source_id=? AND h.field=? ORDER BY h.id", (sid, field))]


@pytest.fixture
def src(cfg):
    s = FakeSource(cfg)
    s.listings = {"A": record(), "B": record(rent_cc=1700.0, surface=82.0)}
    return s


def run(conn, cfg, src, clock):
    return run_source(conn, cfg, src, FakeClient(), now_fn=clock)


def test_missing_then_confirmed_removed(conn, cfg, src, clock):
    r1 = run(conn, cfg, src, clock)
    assert (r1["status"], r1["n_new"], r1["n_seen"]) == ("ok", 2, 2)
    del src.listings["B"]
    src.checks["B"] = Check("removed", "detail_404")
    r2 = run(conn, cfg, src, clock)
    b = row(conn, "B")
    assert (b["status"], b["removal_evidence"]) == ("removed", "detail_404")
    assert b["removed_at"] == r2["started_at"]          # time of the first run where it was missing
    assert b["last_seen_at"] < b["removed_at"]
    assert (r2["n_missing"], r2["n_removed"]) == (1, 1)
    assert row(conn, "A")["status"] == "active"
    assert history(conn, "B", "status") == [(None, '"active"'), ('"active"', '"missing"'), ('"missing"', '"removed"')]
    # a removed listing is not checked again
    run(conn, cfg, src, clock)
    assert src.check_calls == ["B"]


def test_inconclusive_becomes_absent_after_three_complete_runs(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    del src.listings["B"]                                # default check answer: inconclusive
    r2 = run(conn, cfg, src, clock)
    b = row(conn, "B")
    assert (b["status"], b["miss_count"], b["removed_at"]) == ("missing", 1, None)
    assert b["missing_since"] == r2["started_at"] and b["last_check_result"] == "inconclusive: detail_http_500"
    run(conn, cfg, src, clock)
    assert (row(conn, "B")["status"], row(conn, "B")["miss_count"]) == ("missing", 2)
    r4 = run(conn, cfg, src, clock)
    b = row(conn, "B")
    assert (b["status"], b["removal_evidence"], b["removed_at"]) == ("removed", "absent", r2["started_at"])
    assert r4["n_removed"] == 1 and src.check_calls == ["B", "B", "B"]


def test_source_confirmation_on_a_later_run(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    del src.listings["B"]
    r2 = run(conn, cfg, src, clock)
    src.checks["B"] = Check("removed", "onTheMarket=false")
    run(conn, cfg, src, clock)
    b = row(conn, "B")
    assert (b["status"], b["removal_evidence"], b["removed_at"]) == ("removed", "onTheMarket=false", r2["started_at"])


def test_failed_or_partial_run_marks_nothing(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    del src.listings["B"]
    src.complete = False                                 # one search page failed
    r = run(conn, cfg, src, clock)
    assert r["status"] == "failed" and r["search_complete"] == 0 and "HTTP 500" in r["error"]
    assert (row(conn, "B")["status"], row(conn, "B")["miss_count"]) == ("active", 0)
    assert src.check_calls == []
    # failed runs do not count among the 3 consecutive runs either
    src.complete = True
    run(conn, cfg, src, clock)                           # missing, 1
    src.complete = False
    run(conn, cfg, src, clock)
    run(conn, cfg, src, clock)
    assert (row(conn, "B")["status"], row(conn, "B")["miss_count"]) == ("missing", 1)
    src.complete = True
    run(conn, cfg, src, clock)                           # 2
    assert row(conn, "B")["status"] == "missing"
    run(conn, cfg, src, clock)                           # 3
    assert (row(conn, "B")["status"], row(conn, "B")["removal_evidence"]) == ("removed", "absent")


def test_blocked_source_fails_the_run_and_marks_nothing(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    src.listings = {}
    src.search_error = SourceBlocked("HTTP 403 challenge on example.invalid")
    r = run(conn, cfg, src, clock)
    assert r["status"] == "failed" and r["error"].startswith("blocked:")
    assert {row(conn, s)["status"] for s in "AB"} == {"active"}


def test_crash_in_a_source_fails_the_run_and_marks_nothing(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    src.listings = {}
    src.search_error = RuntimeError("layout changed")
    r = run(conn, cfg, src, clock)
    assert r["status"] == "failed" and "layout changed" in r["error"]
    assert {row(conn, s)["status"] for s in "AB"} == {"active"}


def test_reappearance_reopens_and_keeps_the_episode(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    b_rec = src.listings.pop("B")
    src.checks["B"] = Check("removed", "detail_404")
    r2 = run(conn, cfg, src, clock)
    src.listings["B"] = b_rec
    r3 = run(conn, cfg, src, clock)
    b = row(conn, "B")
    assert (b["status"], b["removed_at"], b["removal_evidence"], b["miss_count"]) == ("active", None, None, 0)
    assert r3["n_reopened"] == 1 and b["last_seen_at"] == b["last_seen_at"] > r2["started_at"]
    assert history(conn, "B", "status")[-2:] == [('"missing"', '"removed"'), ('"removed"', '"active"')]
    assert history(conn, "B", "removed_at") == [(None, f'"{r2["started_at"]}"'), (f'"{r2["started_at"]}"', None)]
    assert history(conn, "B", "removal_evidence") == [(None, '"detail_404"'), ('"detail_404"', None)]
    # and a missing (not yet removed) listing that comes back is reopened too
    src.listings.pop("A")
    run(conn, cfg, src, clock)
    assert row(conn, "A")["status"] == "missing"
    src.listings["A"] = record()
    run(conn, cfg, src, clock)
    assert (row(conn, "A")["status"], row(conn, "A")["missing_since"]) == ("active", None)


def test_rent_change_goes_to_history_and_price_history(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    src.listings["A"] = record(rent_cc=1450.0, description="Bel appartement. Prix en baisse.")
    r2 = run(conn, cfg, src, clock)
    assert r2["n_changed"] == 1 and r2["n_new"] == 0
    assert history(conn, "A", "rent_cc") == [(None, "1500.0"), ("1500.0", "1450.0")]
    assert len(history(conn, "A", "description")) == 1
    a = next(l for l in load_listings(cfg.db_path) if l["source_id"] == "A")
    assert [(p["rent_cc"], p["charges"]) for p in a["price_history"]] == [(1500.0, 150.0), (1450.0, 150.0)]
    assert a["rent_cc"] == 1450.0 and a["status"] == "active"
    r3 = run(conn, cfg, src, clock)                      # nothing changed: nothing written
    assert r3["n_changed"] == 0 and len(history(conn, "A", "rent_cc")) == 2


def test_history_is_append_only(conn, cfg, src, clock):
    run(conn, cfg, src, clock)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE listing_history SET new_value='0'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM listing_history")


def test_detail_pages_only_for_new_or_changed(conn, cfg, clock):
    src = FakeSource(cfg, has_detail=True)
    src.listings = {"A": record(), "B": record(rent_cc=1700.0)}
    run(conn, cfg, src, clock)
    assert src.detail_calls == ["A", "B"]
    assert row(conn, "A")["description"] == "detail of A" and row(conn, "A")["parking"] == "yes"
    run(conn, cfg, src, clock)
    assert src.detail_calls == ["A", "B"]                # unchanged: no detail request
    src.listings["B"] = record(rent_cc=1650.0)
    src.listings["C"] = record(surface=90.0)
    run(conn, cfg, src, clock)
    assert src.detail_calls == ["A", "B", "B", "C"]


def test_out_of_scope_not_stored_but_known_listing_stays_tracked(conn, cfg, src, clock):
    src.listings["X"] = record(rent_cc=2500.0)           # above the collected range
    src.listings["Y"] = record(city="Limay", postal_code="78520")
    src.listings["Z"] = record(rooms=2)
    r1 = run(conn, cfg, src, clock)
    assert r1["n_new"] == 2 and r1["n_out_of_scope"] == 3 and row(conn, "X") is None
    reasons = {r["source_id"]: r["reason"] for r in conn.execute("SELECT * FROM scope_skips")}
    assert reasons == {"X": "rent>2200", "Y": "commune outside scope", "Z": "rooms<3"}
    # A's rent rises above the range while the source still shows it: it is neither lost nor "missing"
    src.listings["A"] = record(rent_cc=2300.0)
    run(conn, cfg, src, clock)
    assert (row(conn, "A")["status"], row(conn, "A")["rent_cc"]) == ("active", 2300.0)


def test_lock_prevents_overlap(cfg):
    from appart.collect import run_lock
    with run_lock(cfg.path("lock_file")) as first:
        assert first is True
        with run_lock(cfg.path("lock_file")) as second:
            assert second is False
    with run_lock(cfg.path("lock_file")) as again:
        assert again is True
