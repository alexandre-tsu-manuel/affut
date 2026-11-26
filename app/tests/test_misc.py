import json

from appart.http import looks_like_challenge
from appart.readlayer import export
from appart.collect import run_source

from conftest import FakeClient, FakeSource, record


def test_challenge_detection():
    assert looks_like_challenge(403, {}, "Forbidden")
    assert looks_like_challenge(429, {}, "")
    assert looks_like_challenge(200, {}, '<html><script src="https://geo.captcha-delivery.com/captcha/"></script>')
    assert not looks_like_challenge(200, {}, '{"total": 0, "realEstateAds": []}')
    assert not looks_like_challenge(404, {}, "<html>Page introuvable</html>")
    assert not looks_like_challenge(301, {"location": "/recherche/location"}, "")


def test_scope_excludes_paris_and_matches_the_brief(cfg):
    assert len(cfg.communes) == 268 and not any(c["department"] == "75" for c in cfg.communes)
    assert {c["department"] for c in cfg.communes} == {"77", "78", "91", "92", "93", "94", "95"}
    assert cfg.scope["drive_max_store_min"] == 55
    assert (cfg.scope["rooms_min"], cfg.scope["surface_min"], cfg.scope["rent_max"]) == (3, 60, 2200)
    from appart.sources import SOURCES
    assert set(SOURCES["inli"](cfg).departments()) == set(SOURCES["cdchabitat"](cfg).departments()) == {
        "77", "78", "91", "92", "93", "94", "95"}


def test_export_is_plain_json_with_the_documented_keys(conn, cfg, clock):
    src = FakeSource(cfg)
    src.listings = {"A": record(photos=["https://example.invalid/1.jpg"]), "B": record(rent_cc=1700.0)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    payload = json.loads(json.dumps(export(cfg=cfg)))
    assert payload["count"] == 2 and payload["sources"][0]["counts"] == {"active": 2, "missing": 0, "removed": 0}
    l = next(x for x in payload["listings"] if x["source_id"] == "A")
    for k in ("id", "source", "source_id", "url", "status", "first_seen_at", "last_seen_at", "removed_at",
              "removal_evidence", "rent_cc", "rent_hc", "charges", "charges_known", "surface", "rooms", "bedrooms",
              "city", "postal_code", "insee", "address", "lat", "lon", "geo_precision_m", "floor",
              "floors_in_building", "elevator", "parking", "parking_rent", "cellar", "balcony", "terrace",
              "furnished", "dpe", "ges", "year_built", "heating", "air_conditioning", "exposition", "description",
              "photos", "published_at", "available_at", "agency_name", "reference", "housing_category",
              "rent_capped_hint", "features", "dup_group", "price_history", "history"):
        assert k in l, k
    assert l["photos"] == ["https://example.invalid/1.jpg"] and l["insee"] is None or l["insee"]
    assert l["charges_known"] is True and l["parking"] == "unknown" and "raw" not in l
    assert l["features"]["stations"]["rer_a"]["station"]
    assert l["price_history"] == [{"at": l["first_seen_at"], "rent_cc": 1500.0, "rent_hc": None, "charges": 150.0}]


def test_new_listing_beyond_the_drive_limit_is_not_stored(conn, cfg, clock, monkeypatch):
    import appart.collect as collect
    answers = {48.92: {"minutes": 20.0, "method": "valhalla+road_class"},
               48.80: {"minutes": 61.0, "method": "valhalla+road_class"},
               48.70: {"minutes": 80.0, "method": "estimate"}}          # engine could not route: never excluded
    calls = []
    monkeypatch.setattr(collect, "drive_times", lambda pts, c: calls.append(pts) or [answers[p[0]] for p in pts])
    src = FakeSource(cfg)
    src.listings = {"near": record(), "far": record(lat=48.80), "unrouted": record(lat=48.70)}
    r = run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    stored = {x[0] for x in conn.execute("SELECT source_id FROM listings")}
    assert stored == {"near", "unrouted"} and r["n_out_of_scope"] == 1
    assert conn.execute("SELECT reason FROM scope_skips WHERE source_id='far'").fetchone()[0] == "drive 61 min > 55"
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    assert len(calls) == 1                     # known and already-skipped listings are not routed again


def test_additive_migration_adds_missing_columns(tmp_path):
    import sqlite3
    from appart.db import connect
    c = connect(tmp_path / "m.db")
    c.execute("ALTER TABLE listings DROP COLUMN origin_url")
    c.commit(); c.close()
    c = connect(tmp_path / "m.db")
    assert "origin_url" in {r[1] for r in c.execute("PRAGMA table_info(listings)")}


def test_slim_view_keeps_paths_and_drops_weight(conn, cfg, clock):
    from appart.readlayer import export_slim, get_listing, load_listings, load_listings_slim
    src = FakeSource(cfg)
    long_text = "Bel appartement traversant avec parking. " * 40
    src.listings = {"A": record(photos=[f"https://example.invalid/{i}.jpg" for i in range(9)], description=long_text)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    full = load_listings(cfg.db_path)[0]
    s = load_listings_slim(cfg.db_path)[0]
    assert json.loads(json.dumps(s)) == s
    assert len(s["photos"]) == 3 and s["photo_count"] == 9
    assert len(s["description"]) == 200 and s["description_truncated"] is True
    assert "history" not in s and "raw" not in s and s["price_history"] == full["price_history"]
    for k in ("id", "source", "url", "rent_cc", "surface", "rooms", "city", "insee", "lat", "lon", "geo_precision_m",
              "status", "first_seen_at", "last_seen_at", "removed_at", "dup_group", "renovated_or_recent", "ai", "ai_status"):
        assert s[k] == full[k], k
    f, g = full["features"], s["features"]
    assert g["workplace"] == f["workplace"] and g["paris_minutes"] == f["paris_minutes"] and g["price"] == f["price"]
    assert g["summer"] == f["summer"] and g["merged"] == f["merged"]          # summer facts (no composite score)
    assert not {"aesthetic", "parquet", "surface_eff", "surface_eff_detail"} & set(s)
    assert g["shops"]["pharmacy"]["walk_min"] == f["shops"]["pharmacy"]["walk_min"]
    assert g["shops"]["supermarkets_within_10min"] == f["shops"]["supermarkets_within_10min"]
    assert g["text"]["parking"]["value"] == f["text"]["parking"]["value"] and "evidence" not in g["text"]["parking"]
    assert len(g["transit_options"]) <= 2 < len(f["transit_options"])
    chatelet = g["transit_hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]
    assert chatelet["minutes"] == f["transit_hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["minutes"]
    assert "access_min" in chatelet
    assert set(g["transit_hubs"]["La Défense"]["walk"]["offpeak"]) == {"minutes", "line"}
    assert set(g["transit_hubs"]["Châtelet-les-Halles"]["walk"]["peak"]) == {"minutes", "line"}
    assert export_slim(cfg=cfg)["transit_weights"]["Châtelet-les-Halles"] == 1.0
    assert g["safety"]["composites"] == f["safety"]["composites"] and "note" not in g["safety"]
    assert g["safety"]["rates"]["violences_sexuelles"]["rate_3y"] == f["safety"]["rates"]["violences_sexuelles"]["rate_3y"]
    assert g["neighbourhood"]["within_10min"] == f["neighbourhood"]["within_10min"]
    assert len(json.dumps(s)) < 0.6 * len(json.dumps(full))
    assert export_slim(cfg=cfg)["view"] == "slim" and export_slim(cfg=cfg)["count"] == 1
    assert get_listing(full["id"], cfg.db_path) == full and get_listing(99999, cfg.db_path) is None


# ---- galleries: only the ad's own photos (CDC Habitat stored the "similar housings" of its detail pages, 11/2026) ----
def _photos(conn, sid, source="fake"):
    return json.loads(conn.execute("SELECT photos FROM listings WHERE source=? AND source_id=?", (source, sid)).fetchone()[0])


def test_collect_accepts_a_gallery_that_shrinks(conn, cfg, clock):
    """The detail page read again gives fewer photos (the foreign ones are gone): the stored gallery is replaced,
    silently: no history row, no removal, the listing stays active."""
    own = [f"https://example.invalid/own{n}.jpg" for n in range(3)]
    foreign = [f"https://example.invalid/other{n}.jpg" for n in range(20)]

    class Src(FakeSource):
        gallery = own + foreign

        def fetch_detail(self, client, source_id, record):
            return {"photos": list(self.gallery)}, {"photos": list(self.gallery)}
    src = Src(cfg, has_detail=True)
    src.listings = {"A": record()}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    assert _photos(conn, "A") == own + foreign
    Src.gallery = own
    src.listings = {"A": record(rent_cc=1510.0)}             # the search answer changes: the detail page is read again
    r = run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    assert (r["status"], r["n_changed"], r["n_missing"], r["n_removed"]) == ("ok", 1, 0, 0)
    assert _photos(conn, "A") == own
    row = conn.execute("SELECT status, raw_json FROM listings WHERE source_id='A'").fetchone()
    assert row["status"] == "active" and json.loads(row["raw_json"])["detail"]["photos"] == own
    assert [h["field"] for h in conn.execute("SELECT field FROM listing_history WHERE note IS NULL OR note != 'first seen'")] == ["rent_cc"]


def test_status_reports_a_photo_stored_on_two_distant_listings(conn, cfg, clock, capsys, monkeypatch):
    from appart.sources.base import foreign_photo_suspects
    from appart.store import upsert_listing
    prog = ["https://example.invalid/programme1.jpg", "https://example.invalid/programme2.jpg"]

    def put(source, sid, photos, lat, lon, precision=0.0, **kw):
        run = conn.execute("INSERT INTO runs(source, started_at) VALUES (?, '2026-11-12T00:00:00Z')", (source,)).lastrowid
        return upsert_listing(conn, run, "2026-11-12T00:00:00Z", source, sid,
                              record(photos=photos, lat=lat, lon=lon, geo_precision_m=precision, **kw))[0]
    # two lots of one programme, 250 m apart, share its pictures: legitimate
    a = put("cdchabitat", "1", prog + ["https://example.invalid/a.jpg"], 48.9200, 2.1850)
    b = put("cdchabitat", "2", prog + ["https://example.invalid/b.jpg"], 48.9222, 2.1855)
    # an aggregator's blurred positions (300 m each) 1.2 km apart: may be one building
    put("jinka", "1", prog, 48.9200, 2.1850, 300.0)
    put("jinka", "2", prog, 48.9308, 2.1850, 300.0)
    conn.commit()
    assert foreign_photo_suspects(conn) == {}
    # a lot 3.5 km away stores pictures of lot 1: what the detail parser did with the cards of other lots
    c = put("cdchabitat", "3", ["https://example.invalid/c.jpg", "https://example.invalid/a.jpg"] + prog, 48.9515, 2.1850)
    # without a position: only another commune counts
    put("inli", "1", ["https://example.invalid/i.jpg"], None, None, None, insee="78311")
    put("inli", "2", ["https://example.invalid/i.jpg"], None, None, None, insee="78311")
    conn.commit()
    got = foreign_photo_suspects(conn)
    assert set(got) == {"cdchabitat"} and (got["cdchabitat"]["listings"], got["cdchabitat"]["pairs"]) == (3, 2)
    assert got["cdchabitat"]["examples"][0][:3] == (a, c, 3) and got["cdchabitat"]["examples"][1][:3] == (b, c, 2)
    put("inli", "3", ["https://example.invalid/i.jpg"], None, None, None, insee="92025")
    conn.commit()
    assert foreign_photo_suspects(conn)["inli"]["pairs"] == 2

    from appart import cli
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: cfg)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "PROBLEM    photos: 3 listings store a photo that another cdchabitat listing more than 1 km away" in out
    assert f"{a}/{c}: 3" in out and "PROBLEM    photos: 3 listings store a photo that another inli listing" in out
    # a removed listing is out of the check
    conn.execute("UPDATE listings SET status='removed' WHERE id=?", (c,))
    conn.commit()
    assert "cdchabitat" not in foreign_photo_suspects(conn)
