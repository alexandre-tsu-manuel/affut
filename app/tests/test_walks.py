"""Removal tracking of leboncoin / seloger listings: complete walks of a search by the extension's autopilot and ad
pages found gone in the owner's browser (appart/captures.py, "absences"). Everything is synthetic and local: a temp
main database, a temp dashboard database, temp capture files. Nothing here touches the network or a live file."""
import itertools
import json
import sqlite3

import pytest

import capture_fixtures as fx
from appart import captures
from appart.readlayer import export_slim, load_listings
from appart.store import apply_removals, upsert_listing
from test_captures import put, row

S1 = "https://www.leboncoin.fr/recherche?category=10&locations=r_12"
S2 = "https://www.leboncoin.fr/recherche?category=10&locations=r_13"
A, B, C, D = 9900000001, 9900000002, 9900000003, 9900000004
_n = itertools.count(1)

# the two tables as the dashboard creates them (web/dash/capture.py)
DASH = """
CREATE TABLE IF NOT EXISTS capture_walks (id TEXT PRIMARY KEY, site TEXT NOT NULL, signature TEXT NOT NULL, url TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT NOT NULL, received_at TEXT NOT NULL, first_page INTEGER NOT NULL, n_pages INTEGER NOT NULL,
 n_ads INTEGER NOT NULL, site_total INTEGER, ended_by TEXT NOT NULL, complete INTEGER NOT NULL, why TEXT, first_capture_at TEXT,
 last_capture_at TEXT, login TEXT, extension_version TEXT, pages TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS capture_gone (id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT NOT NULL, external_id TEXT NOT NULL,
 path TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL, status INTEGER NOT NULL DEFAULT 0, phrase TEXT, title TEXT,
 context TEXT, to_path TEXT, at TEXT NOT NULL, received_at TEXT NOT NULL, by TEXT NOT NULL, login TEXT, extension_version TEXT);
"""


def dash(cfg, sql="", params=()):
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    try:
        db.executescript(DASH)
        db.execute(sql, params) if sql else None
        db.commit()
    finally:
        db.close()


def cid_at(when: str) -> str:
    return when.replace("-", "").replace(":", "") + f"-{next(_n):08x}"


def search(cfg, ids, when, url=S1):
    """A captured search page that displays these ads (blob + result cards), received at `when`."""
    cid = cid_at(when)
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad(i) for i in ids], cards=[fx.lbc_card(i) for i in ids], cid=cid, received=when, url=url))
    return cid


def ad_page(cfg, ad_id, when):
    put(cfg, fx.lbc_ad_doc(fx.lbc_ad(ad_id, body="Texte complet de l'annonce. " * 5), cid=cid_at(when), received=when))


def walk(cfg, wid, ids, when, url=S1, complete=True, total=None, capture=True, why=None):
    """A walk summary as the dashboard stores it; its one page is captured too unless `capture` is False."""
    cid = search(cfg, ids, when, url) if capture else cid_at(when)
    pages = [{"page": 1, "capture_id": cid, "ads": [str(i) for i in ids]}]
    dash(cfg, "INSERT INTO capture_walks(id, site, signature, url, started_at, ended_at, received_at, first_page, n_pages, n_ads, site_total,"
              " ended_by, complete, why, first_capture_at, last_capture_at, pages) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
         (wid, "leboncoin", captures.search_signature(url), url, when, when, when[:17] + "30Z", 1, 1, len(ids), total,
          "end" if complete else "run-cap", int(complete), why, when, when, json.dumps(pages)))


def gone(cfg, ad_id, when, state="gone", evidence="http-410"):
    dash(cfg, "INSERT INTO capture_gone(site, external_id, path, state, evidence, status, at, received_at, by) VALUES (?,?,?,?,?,?,?,?,?)",
         ("leboncoin", str(ad_id), f"/ad/locations/{ad_id}", state, evidence, 410 if evidence == "http-410" else 200, when, when, "autopilot"))


def state(conn, ad_id):
    l = row(conn, "leboncoin", str(ad_id))
    return l and (l["status"], l["missing_since"], l["removed_at"], l["removal_evidence"])


def history(conn, ad_id):
    return [(r["field"], json.loads(r["old_value"]) if r["old_value"] else None, json.loads(r["new_value"]) if r["new_value"] else None)
            for r in conn.execute("SELECT h.* FROM listing_history h JOIN listings l ON l.id=h.listing_id WHERE l.source_id=? "
                                  "AND h.field IN ('status','removed_at','removal_evidence') ORDER BY h.id", (str(ad_id),))]


# same vectors as the extension's tests (extension/tests/core.test.js, SIGNATURES): the two rules must agree
LBC, SL = "https://www.leboncoin.fr", "https://www.seloger.com"
SEARCH = LBC + "/recherche?category=10&locations=r_12&real_estate_type=2%2C1&sort=time"
SIGNATURES = [
    (SEARCH, "leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time"),
    (SEARCH + "&page=7&from=ms&sa=2026-11-12T12%3A33%3A41.6Z&saved_id_view=4cfb39b1&utm_source=x#top", "leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time"),
    (LBC + "/recherche?sort=time&locations=r_12&real_estate_type=1,2&category=10", "leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time"),
    (LBC + "/Recherche/?text=3+pi%C3%A8ces", "leboncoin /recherche?text=3 pièces"),
    (SL + "/classified-search?distributionTypes=Rent&estateTypes=House,Apartment&priceMax=2100&m=homepage_relaunch&page=3", "seloger /classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2100"),
    (SL + "/classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2000", "seloger /classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2000"),
    (SL + "/immobilier/locations/immo-poissy-78/", "seloger /immobilier/locations/immo-poissy-78?"),
]


@pytest.mark.parametrize("url, sig", SIGNATURES)
def test_search_signature_is_the_extension_s(url, sig):
    assert captures.search_signature(url) == sig


def test_search_signature_refuses_what_is_not_a_search():
    for url in (LBC + "/ad/locations/2912345678", "https://example.org/recherche?x=1", LBC + "/", "nonsense", None, "",
                "http://www.leboncoin.fr/recherche?category=10", LBC + "/recherche?q=" + "x" * 2100):
        assert captures.search_signature(url) is None, url


def test_a_search_capture_records_the_search_that_displayed_each_listing(conn, cfg):
    search(cfg, [A, B], "2026-11-10T10:00:00Z", S1 + "&page=2&from=ms")
    search(cfg, [B], "2026-11-10T11:00:00Z", S2)
    captures.run(conn, cfg)
    rows = {(r["source_id"], r["signature"]): r for r in conn.execute(
        "SELECT l.source_id, s.* FROM listing_searches s JOIN listings l ON l.id=s.listing_id")}
    sig1, sig2 = captures.search_signature(S1), captures.search_signature(S2)
    assert set(rows) == {(str(A), sig1), (str(B), sig1), (str(B), sig2)}
    assert rows[(str(B), sig2)]["last_seen_at"] == "2026-11-10T11:00:00Z" and rows[(str(A), sig1)]["absent_since"] is None
    search(cfg, [A], "2026-11-10T12:00:00Z")
    captures.run(conn, cfg)
    r = conn.execute("SELECT s.* FROM listing_searches s JOIN listings l ON l.id=s.listing_id WHERE l.source_id=?", (str(A),)).fetchone()
    assert (r["first_seen_at"], r["last_seen_at"], r["n_seen"]) == ("2026-11-10T10:00:00Z", "2026-11-10T12:00:00Z", 2)
    assert all(state(conn, i) == ("active", None, None, None) for i in (A, B))            # one page proves nothing by itself


def test_complete_walk_marks_missing_then_two_walks_twelve_hours_apart_remove(conn, cfg):
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    walk(cfg, "walk-0001", [A, B], "2026-11-11T10:00:00Z")
    r = captures.run(conn, cfg)
    (w,) = r["absences"]["walks"]
    assert (w["outcome"], w["n_ads"], w["n_known"], w["n_missing"], w["n_removed"]) == ("applied", 2, 3, 1, 0)
    assert state(conn, C) == ("missing", "2026-11-11T10:00:00Z", None, None)
    assert row(conn, "leboncoin", str(C))["last_seen_at"] == "2026-11-10T10:00:00Z"       # the last sighting is kept
    assert state(conn, A) == state(conn, B) == ("active", None, None, None)
    assert history(conn, C) == [("status", None, "active"), ("status", "active", "missing")]
    run = conn.execute("SELECT * FROM runs WHERE id=?", (w["run_id"],)).fetchone()
    assert (run["source"], run["search_complete"], run["n_missing"], run["status"]) == ("leboncoin", 0, 1, "ok")
    assert json.loads(run["notes"])["walks"] == ["walk-0001"]

    # idempotent: the same walk is never applied twice
    r = captures.run(conn, cfg)
    assert r["absences"]["walks"] == [] and conn.execute("SELECT COUNT(*) FROM walk_log").fetchone()[0] == 1
    assert row(conn, "leboncoin", str(C))["miss_count"] == 1

    # absent again 5 hours later: too soon to conclude
    walk(cfg, "walk-0002", [A, B], "2026-11-11T15:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, C) == ("missing", "2026-11-11T10:00:00Z", None, None)

    # and again the next day (24 h after the first absence): removed, inferred, dated from the first evidence of absence
    walk(cfg, "walk-0003", [A, B], "2026-11-12T10:00:00Z")
    r = captures.run(conn, cfg)
    assert r["absences"]["walks"][0]["n_removed"] == 1 and r["sites"]["leboncoin"]["n_removed"] == 1
    assert state(conn, C) == ("removed", "2026-11-11T10:00:00Z", "2026-11-11T10:00:00Z", "absent_2_walks")
    assert row(conn, "leboncoin", str(C))["last_seen_at"] == "2026-11-10T10:00:00Z"       # interval: (last_seen_at, removed_at]
    assert history(conn, C)[-3:] == [("status", "missing", "removed"), ("removed_at", None, "2026-11-11T10:00:00Z"),
                                     ("removal_evidence", None, "absent_2_walks")]
    assert state(conn, A) == ("active", None, None, None)

    # the read layer and the slim export keep working, and show the removal
    by_id = {l["source_id"]: l for l in load_listings(cfg=cfg)}
    assert by_id[str(C)]["status"] == "removed" and by_id[str(C)]["removed_at"] == "2026-11-11T10:00:00Z"
    assert by_id[str(C)]["removal_evidence"] == "absent_2_walks" and by_id[str(A)]["status"] == "active"
    slim = {l["source_id"]: l for l in export_slim(cfg=cfg)["listings"]}
    assert slim[str(C)]["status"] == "removed" and slim[str(A)]["status"] == "active"


def test_incomplete_walk_changes_nothing(conn, cfg):
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z", complete=False, why="stopped:run-cap")
    r = captures.run(conn, cfg)
    (w,) = r["absences"]["walks"]
    assert (w["outcome"], w["note"], w["n_missing"]) == ("incomplete", "stopped:run-cap", 0)
    assert all(state(conn, i) == ("active", None, None, None) for i in (A, B, C))
    assert conn.execute("SELECT COUNT(*) FROM listing_searches WHERE absent_since IS NOT NULL").fetchone()[0] == 0


def test_suspect_walk_marks_nothing_and_is_a_problem_of_status(conn, cfg, capsys, monkeypatch):
    ids = list(range(9900000001, 9900000011))
    walk(cfg, "walk-0001", ids, "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    walk(cfg, "walk-0002", ids[:5], "2026-11-11T10:00:00Z")                    # 5 of 10: under 60 % of the previous walk
    r = captures.run(conn, cfg)
    (w,) = r["absences"]["walks"]
    assert w["outcome"] == "suspect" and "walk-0001" in w["note"] and w["n_missing"] == 0
    assert all(state(conn, i) == ("active", None, None, None) for i in ids)
    st = captures.status(conn, cfg)
    assert [x["walk_id"] for x in st["walks"]["suspect"]] == ["walk-0002"] and st["walks"]["outcomes"] == {"applied": 1, "suspect": 1}

    from appart import cli
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: cfg)                # `status` of the temp databases
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "PROBLEM    walk walk-0002 leboncoin" in out and "no listing was marked missing" in out

    # the same small walk again: now it is what the previous complete walk said too -> applied
    walk(cfg, "walk-0003", ids[:5], "2026-11-12T10:00:00Z")
    r = captures.run(conn, cfg)
    assert r["absences"]["walks"][0]["outcome"] == "applied" and r["absences"]["walks"][0]["n_missing"] == 5
    assert captures.status(conn, cfg)["walks"]["suspect"] == []


def test_walk_far_under_the_number_of_results_announced_or_empty_is_suspect(conn, cfg):
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z", total=40)
    walk(cfg, "walk-0002", [], "2026-11-11T12:00:00Z")
    r = captures.run(conn, cfg)
    assert [(w["outcome"], w["note"]) for w in r["absences"]["walks"]] == [
        ("suspect", "1 ads, the site announced 40 results"), ("suspect", "no ad listed")]
    assert all(state(conn, i) == ("active", None, None, None) for i in (A, B, C))


def test_a_walk_only_speaks_for_listings_seen_in_the_same_search(conn, cfg):
    search(cfg, [A, B], "2026-11-10T10:00:00Z", S1)
    search(cfg, [D], "2026-11-10T10:05:00Z", S2)                                # another search
    captures.run(conn, cfg)
    # known from an alert e-mail only: never displayed by a search
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('leboncoin', '2026-11-09T08:00:00Z')").lastrowid
    upsert_listing(conn, rid, "2026-11-09T08:00:00Z", "leboncoin", "9900000077", {"url": "https://www.leboncoin.fr/ad/locations/9900000077",
                                                                                 "title": "Alerte", "rent_cc": 1400.0, "city": "Trappes"})
    conn.commit()
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z", S1 + "&page=1&utm_source=x")
    r = captures.run(conn, cfg)
    assert r["absences"]["walks"][0]["n_known"] == 2 and r["absences"]["walks"][0]["n_missing"] == 1
    assert state(conn, B)[0] == "missing" and state(conn, D)[0] == "active" and state(conn, 9900000077)[0] == "active"
    assert row(conn, "leboncoin", "9900000077")["missing_since"] is None


def test_missing_listing_seen_again_is_reopened_by_a_search_or_an_ad_page(conn, cfg):
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, B)[0] == state(conn, C)[0] == "missing"
    search(cfg, [B], "2026-11-11T18:00:00Z")                                    # B is back in the search
    ad_page(cfg, C, "2026-11-11T19:00:00Z")                                     # C's own page is online
    captures.run(conn, cfg)
    assert state(conn, B) == state(conn, C) == ("active", None, None, None)
    assert row(conn, "leboncoin", str(C))["last_seen_at"] == "2026-11-11T19:00:00Z"
    assert history(conn, C)[-1] == ("status", "missing", "active")
    b = conn.execute("SELECT s.* FROM listing_searches s JOIN listings l ON l.id=s.listing_id WHERE l.source_id=?", (str(B),)).fetchone()
    assert b["absent_since"] is None and b["last_seen_at"] == "2026-11-11T18:00:00Z"

    # next walk, a day later: B (seen in the search since) is absent -> missing again, a first absence;
    # C was shown online by its own page after the search stopped listing it: it left the search, not the site
    walk(cfg, "walk-0002", [A], "2026-11-12T19:30:00Z")
    r = captures.run(conn, cfg)
    w = r["absences"]["walks"][0]
    assert (w["n_missing"], w["n_removed"], w["n_left"]) == (1, 0, 1)
    assert state(conn, B) == ("missing", "2026-11-12T19:30:00Z", None, None) and state(conn, C) == ("active", None, None, None)
    walk(cfg, "walk-0003", [A], "2026-11-13T19:30:00Z")
    r = captures.run(conn, cfg)
    assert state(conn, B)[0] == "removed" and state(conn, C)[0] == "active" and r["absences"]["walks"][0]["n_known"] == 2


def test_gone_event_removes_with_the_first_evidence_of_absence_as_date(conn, cfg):
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    walk(cfg, "walk-0001", [A, B], "2026-11-11T10:00:00Z")                      # C missing since the walk
    captures.run(conn, cfg)
    gone(cfg, C, "2026-11-11T12:00:00Z")                                        # a walk had already missed it
    gone(cfg, B, "2026-11-11T12:05:00Z", evidence="text-start")                 # still active: the event is the first evidence
    gone(cfg, A, "2026-11-11T12:06:00Z", state="unknown", evidence="text")
    gone(cfg, 9900000099, "2026-11-11T12:07:00Z")                               # not one of our listings
    r = captures.run(conn, cfg)
    assert [g["outcome"] for g in r["absences"]["gone"]] == ["removed", "removed", "unknown", "no_listing"]
    assert state(conn, C) == ("removed", "2026-11-11T10:00:00Z", "2026-11-11T10:00:00Z", "detail_410")
    assert state(conn, B) == ("removed", "2026-11-11T12:05:00Z", "2026-11-11T12:05:00Z", "page_expired")
    assert row(conn, "leboncoin", str(B))["last_seen_at"] == "2026-11-11T10:00:00Z"       # seen by the walk, gone 2 h later
    assert state(conn, A) == ("active", None, None, None)
    assert history(conn, B)[-4:] == [("status", "active", "missing"), ("status", "missing", "removed"),
                                     ("removed_at", None, "2026-11-11T12:05:00Z"), ("removal_evidence", None, "page_expired")]
    assert r["sites"]["leboncoin"]["n_removed"] == 2
    # idempotent
    r = captures.run(conn, cfg)
    assert r["absences"]["gone"] == [] and conn.execute("SELECT COUNT(*) FROM gone_log").fetchone()[0] == 4
    # removed, then displayed again by a later page: reopened, the episode stays in the history
    search(cfg, [B], "2026-11-12T09:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, B) == ("active", None, None, None) and ("removed_at", "2026-11-11T12:05:00Z", None) in history(conn, B)


def test_gone_event_older_than_the_last_sighting_is_ignored(conn, cfg):
    search(cfg, [A], "2026-11-10T10:00:00Z")
    gone(cfg, A, "2026-11-10T11:00:00Z")
    ad_page(cfg, A, "2026-11-10T12:00:00Z")                                     # received after the event, same run
    r = captures.run(conn, cfg)
    assert r["absences"]["gone"][0]["outcome"] == "seen_later" and state(conn, A) == ("active", None, None, None)


def test_a_mail_only_listing_is_removed_by_a_gone_event_only(conn, cfg):
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('leboncoin', '2026-11-09T08:00:00Z')").lastrowid
    upsert_listing(conn, rid, "2026-11-09T08:00:00Z", "leboncoin", str(D), {"url": f"https://www.leboncoin.fr/ad/locations/{D}", "title": "Alerte"})
    conn.commit()
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, D) == ("active", None, None, None)
    gone(cfg, D, "2026-11-11T12:00:00Z", evidence="http-404")
    captures.run(conn, cfg)
    assert state(conn, D) == ("removed", "2026-11-11T12:00:00Z", "2026-11-11T12:00:00Z", "detail_404")


def test_reprocessing_older_captures_never_reopens(conn, cfg):
    search(cfg, [A, B], "2026-11-10T10:00:00Z")
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z")
    gone(cfg, A, "2026-11-11T12:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, A)[0] == "removed" and state(conn, B)[0] == "missing"
    r = captures.run(conn, cfg, reprocess=True)                                 # every capture again, e.g. a better parser
    assert r["captures"] == 2 and r["absences"]["walks"] == [] and r["absences"]["gone"] == []
    assert state(conn, A) == ("removed", "2026-11-11T12:00:00Z", "2026-11-11T12:00:00Z", "detail_410")
    assert state(conn, B) == ("missing", "2026-11-11T10:00:00Z", None, None)


def test_a_walk_waits_until_the_older_captures_of_its_site_are_processed(conn, cfg, monkeypatch):
    search(cfg, [A, B], "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    search(cfg, [B], "2026-11-11T09:59:00Z")                                    # B was displayed a minute before...
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z")                         # ... a walk that does not list it
    monkeypatch.setattr(captures, "MAX_CAPTURES_PER_RUN", 0)                    # this run processes no capture at all
    r = captures.run(conn, cfg)
    assert r["absences"] == {"walks": [], "gone": [], "deferred": 1} and state(conn, B)[0] == "active"
    monkeypatch.setattr(captures, "MAX_CAPTURES_PER_RUN", 400)
    r = captures.run(conn, cfg)
    assert r["absences"]["deferred"] == 0 and r["absences"]["walks"][0]["n_missing"] == 1
    assert state(conn, B) == ("missing", "2026-11-11T10:00:00Z", None, None)


def test_listings_stored_before_the_table_existed_are_backfilled_once(conn, cfg):
    search(cfg, [A, B], "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    conn.execute("DELETE FROM listing_searches")                                # as in a database older than this table
    conn.commit()
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z")
    r = captures.run(conn, cfg)
    assert conn.execute("SELECT value FROM meta WHERE key='listing_searches_backfill'").fetchone()[0] == "2"
    assert r["absences"]["walks"][0]["n_missing"] == 1 and state(conn, B)[0] == "missing"


def test_no_walk_table_in_an_older_dashboard_database_is_fine(conn, cfg):
    search(cfg, [A], "2026-11-10T10:00:00Z")                                    # only `captures` exists there
    r = captures.run(conn, cfg)
    assert r["absences"] == {"walks": [], "gone": [], "deferred": 0} and not r["errors"]
    assert captures.status(conn, cfg)["walks"]["outcomes"] == {}


def test_a_run_of_these_sources_is_still_refused_without_explicit_evidence(conn, cfg):
    search(cfg, [A], "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    rid = conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES ('leboncoin', '2026-11-12T08:00:00Z', 'ok', 1)").lastrowid
    assert apply_removals(conn, rid, "2026-11-12T08:00:00Z") == {"missing": 0, "removed": 0, "checks": 0}
    assert apply_removals(conn, rid, "2026-11-12T08:00:00Z", only_ids=[]) == {"missing": 0, "removed": 0, "checks": 0}
    assert state(conn, A) == ("active", None, None, None)
    lid = row(conn, "leboncoin", str(A))["id"]
    assert apply_removals(conn, rid, "2026-11-12T08:00:00Z", only_ids=[lid], missing_at="2026-11-11T07:00:00Z", absent_after=10 ** 9)["missing"] == 1
    assert state(conn, A) == ("missing", "2026-11-11T07:00:00Z", None, None)


def test_a_walk_resumed_after_a_challenge_is_applied_once_its_longer_summary_replaced_the_first(conn, cfg):
    """The dashboard stores the walk first as cut by a challenge (incomplete), then — same id — complete once the
    extension went on from the refused page (web/dash/capture.py, store_walk). The backend looks at it again."""
    search(cfg, [A, B, C], "2026-11-10T10:00:00Z")
    captures.run(conn, cfg)
    walk(cfg, "walk-0001", [A], "2026-11-11T10:00:00Z", complete=False, why="stopped:challenge")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["note"]) == ("incomplete", "stopped:challenge")
    assert captures.run(conn, cfg)["absences"]["walks"] == []                           # unchanged summary: not looked at again
    assert state(conn, C) == ("active", None, None, None)
    # resumed 20 minutes later: page 2 lists B; the dashboard replaces the row (later reception, both pages, complete)
    cid2 = search(cfg, [B], "2026-11-11T10:20:00Z", url=S1 + "&page=2")
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    pages = json.loads(db.execute("SELECT pages FROM capture_walks WHERE id='walk-0001'").fetchone()[0])
    pages.append({"page": 2, "capture_id": cid2, "ads": [str(B)]})
    db.execute("UPDATE capture_walks SET complete=1, why=NULL, ended_by='end', n_pages=2, n_ads=2, pages=?, received_at='2026-11-11T10:21:00Z',"
               " last_capture_at='2026-11-11T10:20:00Z' WHERE id='walk-0001'", (json.dumps(pages),))
    db.commit(); db.close()
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["walk_id"], w["outcome"], w["n_ads"], w["n_known"], w["n_missing"]) == ("walk-0001", "applied", 2, 3, 1)
    assert state(conn, C) == ("missing", "2026-11-11T10:00:00Z", None, None)            # absent since the walk's first page
    assert state(conn, A) == state(conn, B) == ("active", None, None, None)
    assert conn.execute("SELECT COUNT(*), MAX(outcome) FROM walk_log").fetchone()[:] == (1, "applied")
    assert captures.run(conn, cfg)["absences"]["walks"] == []                           # an applied walk is never applied again
