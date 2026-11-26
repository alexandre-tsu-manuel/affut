"""The site's dates of a listing (SCHEMA.md "Publication date and site refresh date"): `published_at` is the earliest
publication date ever reported and never after our first sighting; `site_updated_at` the latest date the site gave.
Synthetic data only."""
import json
import sqlite3

import capture_fixtures as fx
from appart import capture_parsers as cp
from appart import captures, readlayer
from appart.db import connect
from appart.sources import bienici, jinka
from appart.store import site_dates, site_time, upsert_listing

from test_captures import put, row
from test_parsers import ads  # noqa: F401  (fixture)

FIRST = "2026-11-12T10:00:00Z"


def run_id(conn, source="jinka") -> int:
    return conn.execute("INSERT INTO runs(source, started_at) VALUES (?,?)", (source, FIRST)).lastrowid


def store(conn, now, rec, source="jinka", sid="A"):
    lid, state = upsert_listing(conn, run_id(conn, source), now, source, sid, {"title": "T", **rec})
    return state, dict(conn.execute("SELECT published_at, site_updated_at, first_seen_at, updated_at FROM listings WHERE id=?",
                                    (lid,)).fetchone())


# ---- reading a site date --------------------------------------------------------------------------------------
def test_site_time_reads_every_format_of_the_sites():
    assert site_time("2026-11-12T13:08:20.000Z").isoformat() == "2026-11-12T13:08:20+00:00"           # Jinka, Bien'ici
    assert site_time("2026-11-12T11:52:00.1234567Z").isoformat() == "2026-11-12T11:52:00.123456+00:00"  # SeLoger, 7 digits
    assert site_time("2026-11-12 14:46:12").isoformat() == "2026-11-12T14:46:12+01:00"                # leboncoin: Paris time
    assert site_time("2026-11-17").isoformat() == "2026-11-17T00:00:00+01:00"                         # pap: the day
    assert site_time("1970-01-01T00:00:00.000Z") is None          # Bien'ici: the date of an older ad is hidden
    assert site_time("hier") is None and site_time(None) is None and site_time("") is None


# ---- the rule -------------------------------------------------------------------------------------------------
def test_an_earlier_date_replaces_the_stored_one_and_a_later_one_only_moves_the_refresh_date():
    pub, upd = site_dates("2026-11-10T08:00:00.000Z", "2026-11-10T08:00:00.000Z", FIRST, "2026-11-20T10:00:00Z",
                          "2026-11-01T08:00:00.000Z")
    assert (pub, upd) == ("2026-11-01T08:00:00.000Z", "2026-11-10T08:00:00.000Z")
    pub, upd = site_dates("2026-11-10T08:00:00.000Z", "2026-11-10T08:00:00.000Z", FIRST, "2026-11-20T10:00:00Z",
                          "2026-11-18T08:00:00.000Z")
    assert (pub, upd) == ("2026-11-10T08:00:00.000Z", "2026-11-18T08:00:00.000Z")      # never forward
    # the site's own refresh date (leboncoin index_date) goes to site_updated_at only
    assert site_dates("2026-11-10 09:00:00", None, FIRST, FIRST, "2026-11-10 09:00:00", "2026-11-11 10:00:00") == (
        "2026-11-10 09:00:00", "2026-11-11 10:00:00")


def test_a_date_after_our_first_sighting_is_no_publication_date():
    # new listing dated after the sighting itself
    assert site_dates(None, None, None, FIRST, "2026-11-12T11:00:00.000Z") == (None, "2026-11-12T11:00:00.000Z")
    # a couple of minutes of clock difference are accepted, an hour is not
    assert site_dates(None, None, None, FIRST, "2026-11-12T10:01:30.000Z")[0] == "2026-11-12T10:01:30.000Z"
    # leboncoin writes Paris time: 10:30 Paris is 09:30 UTC, before a sighting at 10:00 UTC
    assert site_dates(None, None, None, FIRST, "2026-11-12 10:30:00")[0] == "2026-11-12 10:30:00"
    # a re-dated ad (stored value moved by the old code) loses its date at the next sighting, kept as refresh date
    assert site_dates("2026-11-17T14:36:05.000Z", None, FIRST, "2026-11-22T10:00:00Z", "2026-11-17T14:36:05.000Z") == (
        None, "2026-11-17T14:36:05.000Z")
    # a capture processed late is an earlier first sighting: what is after it is refused too
    assert site_dates("2026-11-12T09:30:00.000Z", None, FIRST, "2026-11-12T09:00:00Z", None) == (
        None, "2026-11-12T09:30:00.000Z")


def test_a_date_not_given_or_unreadable_never_erases_a_stored_one():
    assert site_dates("2026-09-22T15:04:59.014Z", None, FIRST, "2026-11-20T10:00:00Z", "1970-01-01T00:00:00.000Z") == (
        "2026-09-22T15:04:59.014Z", "2026-09-22T15:04:59.014Z")
    assert site_dates("2026-09-22T15:04:59.014Z", "2026-10-01T00:00:00.000Z", FIRST, FIRST, None) == (
        "2026-09-22T15:04:59.014Z", "2026-10-01T00:00:00.000Z")
    assert site_dates(None, None, FIRST, FIRST, "1970-01-01T00:00:00.000Z") == (None, None)
    # the same instant written another way: the stored string stays
    assert site_dates("2026-11-10T08:00:00Z", None, FIRST, FIRST, "2026-11-10T08:00:00.000Z")[0] == "2026-11-10T08:00:00Z"


def test_upsert_keeps_the_earliest_date_and_counts_a_refresh_as_no_change(conn):
    st, r = store(conn, FIRST, {"published_at": "2026-11-10T08:00:00.000Z"})
    assert st == "new" and r["published_at"] == r["site_updated_at"] == "2026-11-10T08:00:00.000Z"
    st, r = store(conn, "2026-11-15T10:00:00Z", {"published_at": "2026-11-14T08:00:00.000Z"})   # re-dated by the site
    assert st == "same" and r["published_at"] == "2026-11-10T08:00:00.000Z"
    assert r["site_updated_at"] == "2026-11-14T08:00:00.000Z" and r["updated_at"] == FIRST
    st, r = store(conn, "2026-11-16T10:00:00Z", {"published_at": "2026-11-11T08:00:00.000Z"})   # back to the past
    assert st == "same" and r["published_at"] == "2026-11-10T08:00:00.000Z"
    st, r = store(conn, "2026-11-17T10:00:00Z", {"published_at": "2026-11-02T08:00:00.000Z"})   # earlier: believed
    assert st == "changed" and r["published_at"] == "2026-11-02T08:00:00.000Z" and r["site_updated_at"] == "2026-11-14T08:00:00.000Z"
    st, r = store(conn, "2026-11-18T10:00:00Z", {"published_at": None, "rent_cc": 1000})          # not given
    assert r["published_at"] == "2026-11-02T08:00:00.000Z"
    # a new listing whose site date is after the sighting: no publication date, the date kept as the refresh date
    st, r = store(conn, FIRST, {"published_at": "2026-11-12T12:00:00.000Z"}, sid="B")
    assert st == "new" and r["published_at"] is None and r["site_updated_at"] == "2026-11-12T12:00:00.000Z"


# ---- every source: the field it maps, then the rule through the store -----------------------------------------
def test_jinka_created_at_refreshed_by_the_aggregator_never_moves_the_publication_date(conn):
    ad = {"id": 1, "created_at": "2026-11-11T12:59:05.000Z", "city": "Trappes", "postal_code": "78190", "room": 3}
    assert jinka.normalize(ad)["published_at"] == "2026-11-11T12:59:05.000Z"
    store(conn, FIRST, jinka.normalize(ad))
    _, r = store(conn, "2026-11-20T10:00:00Z", jinka.normalize(dict(ad, created_at="2026-11-20T09:40:00.000Z")))
    assert (r["published_at"], r["site_updated_at"]) == ("2026-11-11T12:59:05.000Z", "2026-11-20T09:40:00.000Z")


def test_bienici_hidden_date_1970_never_replaces_the_real_one(conn, ads, cfg):
    ad = ads["exemple-agence-1002"]
    rec = bienici.normalize(ad, cfg.commune_index)
    assert rec["published_at"] == ad["publicationDate"]
    store(conn, "2026-11-12T10:00:00Z", rec, source="bienici")
    _, r = store(conn, "2026-11-20T10:00:00Z", bienici.normalize(dict(ad, publicationDate="1970-01-01T00:00:00.000Z"),
                                                                  cfg.commune_index), source="bienici")
    assert r["published_at"] == ad["publicationDate"]


def test_leboncoin_maps_first_publication_and_index_date():
    d = {x.external_id: x for x in cp.parse(fx.lbc_search_doc(ads=[fx.lbc_ad()], cards=[fx.lbc_card(9900000001)]))}["9900000001"]
    assert (d.record["published_at"], d.record["site_updated_at"]) == ("2026-11-10 09:00:00", "2026-11-11 10:00:00")


def test_leboncoin_renewal_through_the_captures_keeps_the_first_date(conn, cfg):
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad()], cards=[fx.lbc_card(9900000001)]))
    captures.run(conn, cfg, with_features=False)
    renewed = fx.lbc_ad(**{"first_publication_date": "2026-11-17 14:36:05", "index_date": "2026-11-17 14:36:05"})
    put(cfg, fx.lbc_search_doc(ads=[renewed], cards=[fx.lbc_card(9900000001)], cid="20261118T100000Z-aaaaaaab",
                               received="2026-11-18T10:00:00Z"))
    captures.run(conn, cfg, with_features=False)
    r = row(conn, "leboncoin", "9900000001")
    assert (r["published_at"], r["site_updated_at"], r["first_seen_at"]) == (
        "2026-11-10 09:00:00", "2026-11-17 14:36:05", "2026-11-12T10:00:00Z")


def test_seloger_maps_creation_date_on_search_and_ad_pages():
    d = {x.external_id: x for x in cp.parse(fx.sl_search_doc(entries=[fx.sl_entry()], cards=[fx.sl_card("26AAAAAAAAA1")]))}
    assert d["26AAAAAAAAA1"].record["published_at"] == "2026-11-03T14:49:00Z"
    ad = cp.parse(fx.sl_ad_doc())[0]
    assert ad.record["published_at"] == "2026-11-03T14:49:00Z" and ad.facts["updated_at"] == "2026-11-11T02:21:14.989Z"


def test_pap_republished_page_keeps_the_first_date(conn, cfg):
    d = cp.parse(fx.pap_real_ad_doc())[0]
    assert d.record["published_at"] == "2026-11-16"
    put(cfg, fx.pap_real_ad_doc())
    captures.run(conn, cfg, with_features=False)
    put(cfg, fx.pap_real_ad_doc(published="19 novembre 2026", cid="20261119T120000Z-0b0b0b0c", received="2026-11-19T12:00:00Z"))
    captures.run(conn, cfg, with_features=False)
    r = row(conn, "pap", d.external_id)
    assert (r["published_at"], r["site_updated_at"]) == ("2026-11-16", "2026-11-19")


# ---- migration and read layer ---------------------------------------------------------------------------------
def test_migration_adds_the_column_to_an_existing_database_and_the_read_layer_reads_both(tmp_path, cfg):
    path = tmp_path / "old.db"
    c = connect(path)
    c.execute("ALTER TABLE listings DROP COLUMN site_updated_at")          # a database of before 2026-11-22
    c.execute("INSERT INTO listings(source, source_id, status, first_seen_at, last_seen_at, updated_at, published_at, "
              "parking, housing_category, raw_json) VALUES ('jinka','A','active',?,?,?,?,'unknown','unknown','{}')",
              (FIRST, FIRST, FIRST, "2026-11-10T08:00:00.000Z"))
    c.commit()
    c.close()
    ro = readlayer.load_listings(path, cfg)                                 # not migrated yet: still readable
    assert ro[0]["published_at"] == "2026-11-10T08:00:00.000Z" and ro[0]["site_updated_at"] is None
    c = connect(path)                                                       # migrated on connection
    cols = {r[1] for r in c.execute("PRAGMA table_info(listings)")}
    assert "site_updated_at" in cols and c.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1
    upsert_listing(c, run_id(c), "2026-11-20T10:00:00Z", "jinka", "A", {"published_at": "2026-11-19T08:00:00.000Z"})
    c.commit()
    c.close()
    out = readlayer.load_listings(path, cfg)[0]
    assert (out["published_at"], out["site_updated_at"]) == ("2026-11-10T08:00:00.000Z", "2026-11-19T08:00:00.000Z")
    assert readlayer.slim(out)["site_updated_at"] == "2026-11-19T08:00:00.000Z"
    conn = sqlite3.connect(path)
    assert json.loads(conn.execute("SELECT raw_json FROM listings").fetchone()[0]) == {}
    conn.close()
