"""Bien'ici search filter (unknown furnished flag included) and the origin back-fill (appart/originfill.py): the ads a
Jinka row says it copied from Bien'ici that our search did not show, read by id inside the Bien'ici run.
No test reaches a site: the client is a fake that answers by URL and records every URL asked."""
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from appart import originfill
from appart.collect import run_source
from appart.features import dedup
from appart.http import Response, SourceBlocked
from appart.photosrc import blocked
from appart.sources import bienici
from appart.store import upsert_listing

T0 = "2026-11-20T08:00:00Z"


def ad(aid, **kw):
    """A Bien'ici ad object (search answer and detail answer have the same shape)."""
    base = {"id": aid, "status": {"onTheMarket": True}, "adType": "rent", "propertyType": "flat", "price": 1380,
            "charges": 230, "surfaceArea": 67.69, "roomsQuantity": 3, "bedroomsQuantity": 2, "city": "Trappes",
            "postalCode": "78190", "isFurnished": None, "description": "Appartement trois pièces lumineux, séjour, deux chambres.",
            "photos": [{"url": f"https://file.bienici.com/photo/{aid}/{n}.jpg"} for n in range(3)],
            "publicationDate": "2026-11-03T19:09:45.534Z", "energyClassification": "C", "accountDisplayName": "Agence"}
    base.update(kw)
    return base


class Client:
    """search: `self.search` (list of ads, one page); detail: `self.ads[id]` -> 200, an int -> that status,
    an exception -> raised; anything else 404."""

    def __init__(self, search=(), ads=None):
        self.search, self.ads, self.urls, self.requests_made = list(search), dict(ads or {}), [], 0

    def get(self, url, params=None, accept=None, retries=0, headers=None):
        self.requests_made += 1
        self.urls.append((url, dict(params or {})))
        assert not blocked(url), url
        if url == bienici.SEARCH_URL:
            return Response(url, 200, {}, json.dumps({"total": len(self.search), "realEstateAds": self.search}))
        if url == bienici.DETAIL_URL:
            a = self.ads.get(params["id"], 404)
            if isinstance(a, Exception):
                raise a
            if isinstance(a, int):
                return Response(url, a, {}, "")
            return Response(url, 200, {}, json.dumps(a))
        raise AssertionError(f"unexpected request {url}")

    def details(self):
        return [p["id"] for u, p in self.urls if u == bienici.DETAIL_URL]

    def filters(self):
        return [json.loads(p["filters"]) for u, p in self.urls if u == bienici.SEARCH_URL]


@pytest.fixture
def bcfg(cfg):
    """One Bien'ici zone (the first scope commune), every other commune already tried: one search request a run."""
    path = cfg.path("cache_dir") / "bienici_zones.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    zones = {c["insee"]: {"name": c["name"], "zoneIds": ["-1"] if i == 0 else None, "tried_at": time.time()}
             for i, c in enumerate(cfg.communes)}
    path.write_text(json.dumps(zones))
    return cfg


def jinka_row(conn, jid, origin, origin_id, at=T0, **kw):
    rec = {"url": f"https://www.jinka.fr/ad/{jid}", "title": "Appartement 3 pièces", "rent_cc": 1380.0, "surface": 68.0,
           "rooms": 3, "city": "Trappes", "postal_code": "78190", "origin": origin, "origin_id": origin_id,
           "agency_name": "bienici.com" if origin == "bienici" else origin, **kw}
    run = conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES ('jinka', ?, 'ok', 1)", (at,)).lastrowid
    lid, _ = upsert_listing(conn, run, at, "jinka", str(jid), rec, raw={"search": {"source": origin, "external_id": origin_id}})
    conn.commit()
    return lid


def run(conn, cfg, client, at):
    return run_source(conn, cfg, bienici.Bienici(cfg), client, now_fn=lambda: at)


def row(conn, sid, source="bienici"):
    r = conn.execute("SELECT * FROM listings WHERE source=? AND source_id=?", (source, sid)).fetchone()
    return dict(r) if r else None


def fetches(conn):
    return {r["source_id"]: dict(r) for r in conn.execute("SELECT * FROM origin_fetches")}


# ---- search filter -----------------------------------------------------------------------------------------------------
def test_search_keeps_the_unknown_furnished_flag_and_never_the_furnished_ads(conn, bcfg):
    client = Client(search=[ad("b-false", isFurnished=False), ad("b-null"), ad("b-true", isFurnished=True)])
    r = run(conn, bcfg, client, "2026-11-22T10:07:00Z")
    f = client.filters()[0]
    assert f["isNotFurnished"] is True and "isFurnished" not in f           # null and false, never true
    assert r["status"] == "ok" and r["n_new"] == 2
    assert row(conn, "b-null")["furnished"] is None and row(conn, "b-false")["furnished"] == 0
    # an ad stated furnished that the site would still return is set aside by the scope rule, as before
    assert row(conn, "b-true") is None
    assert conn.execute("SELECT reason FROM scope_skips WHERE source_id='b-true'").fetchone()[0] == "furnished"


def test_search_filter_rollback_switch_and_furnished_scope(cfg):
    cfg.raw["sources"]["bienici"]["unknown_furnished"] = False
    f = bienici.Bienici(cfg).base_filters()
    assert f["isFurnished"] is False and "isNotFurnished" not in f
    cfg.raw["scope"]["furnished"] = True                                    # furnished accepted: no filter at all
    f = bienici.Bienici(cfg).base_filters()
    assert "isFurnished" not in f and "isNotFurnished" not in f


# ---- origin back-fill --------------------------------------------------------------------------------------------------
def test_backfill_stores_skips_and_settles_what_jinka_names(conn, bcfg):
    j_found = jinka_row(conn, 1, "bienici", "ad-found", at="2026-11-19T08:00:00Z")
    jinka_row(conn, 2, "bienici", "ad-out")
    jinka_row(conn, 3, "bienici", "ad-gone")
    jinka_row(conn, 4, "bienici", "ad-off")
    jinka_row(conn, 5, "bienici", "ad-err")
    jinka_row(conn, 6, "bienici", "ad-shown")                               # the search shows it: no detail request
    jinka_row(conn, 7, "pap-456-3", "996100441")                             # sites never requested
    jinka_row(conn, 8, "seloger", "ABCDEF123456")
    jinka_row(conn, 9, "leboncoin", "2900000001")
    jinka_row(conn, 10, "orpi", "x-1")                                       # a site we do not collect
    jinka_row(conn, 11, "bienici", "ad-removed-jinka")
    conn.execute("UPDATE listings SET status='removed' WHERE source='jinka' AND source_id='11'")
    conn.execute("INSERT INTO scope_skips VALUES ('bienici', 'ad-skipped', 'x', 'rent>2200', ?)", (T0,))
    jinka_row(conn, 12, "bienici", "ad-skipped")
    conn.commit()
    client = Client(search=[ad("ad-shown", isFurnished=False)],
                    ads={"ad-found": ad("ad-found"), "ad-out": ad("ad-out", price=2500), "ad-gone": 410,
                         "ad-off": ad("ad-off", status={"onTheMarket": False}), "ad-err": 500})
    r = run(conn, bcfg, client, "2026-11-22T10:07:00Z")
    assert r["status"] == "ok" and r["n_new"] == 2 and r["n_out_of_scope"] == 1
    # the oldest Jinka row first; only Bien'ici is ever asked, and only for ids we know nowhere
    assert client.details() == ["ad-found", "ad-out", "ad-gone", "ad-off", "ad-err"]
    assert all("bienici.com" in u for u, _ in client.urls) and r["requests"] == 6
    b = row(conn, "ad-found")
    assert (b["status"], b["furnished"], b["rent_cc"], b["charges"], b["dpe"]) == ("active", None, 1380, 230, "C")
    assert b["url"] == "https://www.bienici.com/annonce/ad-found" and len(json.loads(b["photos"])) == 3
    assert conn.execute("SELECT reason FROM scope_skips WHERE source_id='ad-out'").fetchone()[0] == "rent>2200"
    f = fetches(conn)
    assert {k: (v["outcome"], v["done"], v["attempts"]) for k, v in f.items()} == {
        "ad-found": ("found", 1, 1), "ad-out": ("found", 1, 1), "ad-gone": ("gone: detail_410", 1, 1),
        "ad-off": ("gone: onTheMarket=false", 1, 1), "ad-err": ("error: detail_http_500", 0, 1)}
    assert f["ad-found"]["pointer_listing_id"] == j_found
    notes = json.loads(r["notes"])["origin_fill"]
    assert notes == {"asked": 5, "found": 2, "gone": 2, "errors": 1, "waiting": 1}
    # dedup's origin basis groups the Jinka row with the Bien'ici row
    res = dedup.regroup(conn, bcfg.raw, "2026-11-22T10:08:00Z")
    jid = row(conn, "1", "jinka")["id"]
    assert res.groups[jid] is not None and res.groups[jid] == res.groups[b["id"]]
    assert "origin" in {(res.evidence.get(i) or {}).get("basis") for i in (jid, b["id"])}


def test_backfill_is_idempotent_keeps_its_listing_alive_and_gives_up_after_max_attempts(conn, bcfg):
    jinka_row(conn, 1, "bienici", "ad-found")
    jinka_row(conn, 2, "bienici", "ad-err")
    jinka_row(conn, 3, "bienici", "ad-gone")
    client = Client(ads={"ad-found": ad("ad-found"), "ad-err": FetchErrorLike(), "ad-gone": 404})
    run(conn, bcfg, client, "2026-11-22T10:07:00Z")
    assert client.details() == ["ad-found", "ad-err", "ad-gone"]
    for h in (11, 12):
        client.urls.clear()
        r = run(conn, bcfg, client, f"2026-11-22T{h}:07:00Z")
        # the back-filled listing, still not in the search, is read again and counts as seen; the error is retried;
        # the gone id is never asked again
        assert client.details() == ["ad-found", "ad-err"]
        b = row(conn, "ad-found")
        assert (b["status"], b["miss_count"], b["last_seen_at"]) == ("active", 0, f"2026-11-22T{h}:07:00Z")
        assert json.loads(r["notes"])["origin_fill"]["kept"] == 1
    f = fetches(conn)
    assert (f["ad-err"]["attempts"], f["ad-err"]["done"], f["ad-err"]["outcome"]) == (3, 1, "failed: network down")
    client.urls.clear()
    run(conn, bcfg, client, "2026-11-22T13:07:00Z")
    assert client.details() == ["ad-found"]
    assert row(conn, "ad-found", "bienici")["first_seen_at"] == "2026-11-22T10:07:00Z"
    assert conn.execute("SELECT COUNT(*) FROM listings WHERE source='bienici'").fetchone()[0] == 1
    # an id read alive whose run died before storing it is asked again
    jinka_row(conn, 4, "bienici", "ad-lost")
    conn.execute("INSERT INTO origin_fetches VALUES ('bienici', 'ad-lost', 4, ?, ?, 1, 'found', 1)", (T0, T0))
    client.ads["ad-lost"] = ad("ad-lost", surfaceArea=80.0)
    client.urls.clear()
    run(conn, bcfg, client, "2026-11-22T13:30:00Z")
    assert client.details() == ["ad-found", "ad-lost"] and row(conn, "ad-lost")["status"] == "active"
    assert fetches(conn)["ad-lost"]["attempts"] == 2
    # gone at the origin: not added any more, the normal removal machine closes it with Bien'ici's own evidence
    client.ads["ad-found"] = 410
    client.urls.clear()
    run(conn, bcfg, client, "2026-11-22T14:07:00Z")
    b = row(conn, "ad-found")
    assert (b["status"], b["removal_evidence"]) == ("removed", "detail_410")
    client.urls.clear()
    run(conn, bcfg, client, "2026-11-22T15:07:00Z")
    assert client.details() == ["ad-lost"]                                  # only the other kept one: nothing new to ask


class FetchErrorLike(Exception):
    pass


@pytest.fixture(autouse=True)
def _fetch_error(monkeypatch):
    """`FetchErrorLike` stands for a network error of the polite client."""
    from appart.http import FetchError
    orig = Client.get

    def get(self, url, params=None, **kw):
        if url == bienici.DETAIL_URL and isinstance(self.ads.get((params or {}).get("id")), FetchErrorLike):
            self.requests_made += 1
            self.urls.append((url, dict(params)))
            raise FetchError("network down")
        return orig(self, url, params, **kw)
    monkeypatch.setattr(Client, "get", get)


def test_budget_oldest_first_and_switch_off(conn, bcfg):
    for i in range(5):
        jinka_row(conn, i + 1, "bienici", f"ad-{i}", at=f"2026-11-1{5 - i}T08:00:00Z")    # ad-4 is the oldest
    client = Client(ads={f"ad-{i}": ad(f"ad-{i}", surfaceArea=60 + i) for i in range(5)})
    bcfg.raw["sources"]["bienici"]["origin_fill_per_run"] = 2
    r = run(conn, bcfg, client, "2026-11-22T10:07:00Z")
    assert client.details() == ["ad-4", "ad-3"] and json.loads(r["notes"])["origin_fill"]["waiting"] == 3
    client.urls.clear()
    run(conn, bcfg, client, "2026-11-22T11:07:00Z")
    assert client.details() == ["ad-4", "ad-3"]                             # the two kept ones come first
    bcfg.raw["sources"]["bienici"]["origin_fill_per_run"] = 0
    client.urls.clear()
    r = run(conn, bcfg, client, "2026-11-22T12:07:00Z")
    assert "origin_fill" not in json.loads(r["notes"])
    # switched off: nothing new is asked, and the back-filled rows the search does not show follow the normal
    # removal machine (absent from a complete run, then their own removal check: these two requests)
    assert sorted(client.details()) == ["ad-3", "ad-4"]
    assert {row(conn, "ad-4")["status"], row(conn, "ad-3")["status"]} == {"missing"}
    assert row(conn, "ad-2") is None


def test_a_block_stops_the_backfill_and_keeps_the_search(conn, bcfg):
    jinka_row(conn, 1, "bienici", "ad-a")
    jinka_row(conn, 2, "bienici", "ad-b")
    client = Client(search=[ad("ad-shown", isFurnished=False)], ads={"ad-a": SourceBlocked("HTTP 403 challenge")})
    orig = client.get

    def get(url, params=None, **kw):
        if url == bienici.DETAIL_URL and isinstance(client.ads.get(params["id"]), SourceBlocked):
            client.urls.append((url, dict(params)))
            raise client.ads[params["id"]]
        return orig(url, params, **kw)
    client.get = get
    r = run(conn, bcfg, client, "2026-11-22T10:07:00Z")
    assert client.details() == ["ad-a"]                                     # stopped at once
    assert row(conn, "ad-shown") is not None                                # the search answer is stored
    assert json.loads(r["notes"])["origin_fill"]["stopped"].startswith("blocked")
    assert fetches(conn) == {}


def test_only_collected_sites_with_a_fetch_by_id_take_part():
    from appart.sources import SOURCES
    assert originfill.SERVER_ORIGINS == ("bienici",)
    assert not set(originfill.SERVER_ORIGINS) & {"leboncoin", "seloger", "pap"}
    assert all(not blocked(u) for u in (bienici.DETAIL_URL, bienici.SEARCH_URL))
    assert "bienici" in SOURCES


def test_dedup_points_cdc_habitat_copies_of_jinka_at_the_cdc_lot():
    from test_dedup import L, groups
    rows = [L(1, source="cdchabitat", source_id="1304627", surface=64.0, rent_cc=1200.0),
            L(2, source="jinka", origin="jkr-wpgo5jdafcywyunxkwsx", origin_id="1304627", agency_name="cdc-habitat",
              surface=64.5, rent_cc=1201.0, photos=[])]
    res = groups(rows)
    assert res.groups[1] == res.groups[2] == 1 and res.evidence[2]["basis"] == "origin"
    assert dedup.origin_key({"origin": "x-other", "origin_id": "5", "agency_name": "CDC-Habitat"}) == ("cdchabitat", "5")
    assert dedup.origin_key({"origin": "bienici", "origin_id": "ab-1"}) == ("bienici", "ab-1")
