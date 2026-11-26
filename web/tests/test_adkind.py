"""Ads of people LOOKING FOR a dwelling ("demandes de location", backend features/adkind.py): the backend's read layer
leaves them out, so the list, the map, the Marché statistics and the autopilot's to-complete list never see them; a
doubtful ad stays, with one short field for the card's badge. Temp databases only."""
import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash import adapter, capture  # noqa: E402
from dash.app import create_app  # noqa: E402

WANTED_URL = "https://www.leboncoin.fr/ad/locations/2900000777"
SUSPECT_URL = "https://www.leboncoin.fr/ad/locations/2900000778"
OFFER_URL = "https://www.leboncoin.fr/ad/locations/2900000779"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    monkeypatch.setenv("APPART_CAPTURES_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr(capture, "_listings_cache", {"at": 0.0, "key": None, "items": []})
    return tmp_path


def add(env, sid, url, title, description=None, *, days=1.0, removed=False, rent=1400.0):
    """One leboncoin listing stored the way the backend stores it (store.upsert_listing classifies it)."""
    from appart.db import connect
    from appart.store import upsert_listing
    conn = connect(env / "appart.db")
    at = fixture.iso(fixture.NOW - timedelta(days=days))
    lid, _ = upsert_listing(conn, None, at, "leboncoin", sid, {
        "url": url, "title": title, "description": description, "rent_cc": rent, "surface": 80.0, "rooms": 4,
        "city": "Trappes", "postal_code": "78190", "insee": "78621"}, raw={"search": {"ad_type": "offer"}})
    if removed:
        gone = fixture.iso(fixture.NOW - timedelta(hours=5))
        conn.execute("UPDATE listings SET status='removed', removed_at=? WHERE id=?", (gone, lid))
    conn.commit()
    kind = conn.execute("SELECT kind FROM ad_kinds WHERE listing_id=?", (lid,)).fetchone()[0]
    conn.close()
    return kind


def test_wanted_ads_never_reach_the_page_and_a_doubtful_one_carries_one_short_field(env):
    fixture.build(env / "appart.db")
    client = TestClient(create_app())
    before = client.get("/api/listings").json()
    assert add(env, "2900000777", WANTED_URL, "Recherche maison à louer", "Bonjour, je recherche une maison à louer avec 3 chambres.") == "wanted"
    assert add(env, "2900000778", SUSPECT_URL, "Échange de logement", "Demande d'échange de logement social. F4 de 82 m².") == "unknown-suspect"
    assert add(env, "2900000779", OFFER_URL, "Maison 4 pièces 80 m²", "Belle maison de ville avec jardin. Recherche locataire sérieux.") == "offer"
    after = TestClient(create_app()).get("/api/listings").json()
    keys = {l["key"] for l in after["listings"]}
    assert "leboncoin:2900000777" not in keys and {"leboncoin:2900000778", "leboncoin:2900000779"} <= keys
    assert len(after["listings"]) == len(before["listings"]) + 2
    by = {l["key"]: l for l in after["listings"]}
    assert by["leboncoin:2900000778"]["ad_kind"] == "unknown-suspect"
    # size budget of the list: the field travels only when the ad is not a plain offer, and the reason not at all
    assert "ad_kind" not in by["leboncoin:2900000779"] and "ad_kind" not in by["bienici:b1"]
    assert all("ad_kind_reason" not in l for l in after["listings"])
    assert sum(1 for l in after["listings"] if "ad_kind" in l) == 1
    c = TestClient(create_app())
    full = c.get("/api/listing", params={"key": "leboncoin:2900000778"}).json()
    assert full["ad_kind"] == "unknown-suspect" and full["ad_kind_reason"] == "Échange de logement"
    assert c.get("/api/listing", params={"key": "leboncoin:2900000779"}).json()["ad_kind"] is None
    assert c.get("/api/listing", params={"key": "leboncoin:2900000777"}).status_code == 404
    assert "leboncoin:2900000777" not in c.get("/api/search", params={"q": "recherche maison"}).json()["keys"]
    # the source line counts what is shown
    lbc = next(s for s in after["sources"] if s["source"] == "leboncoin")
    assert lbc["counts"]["active"] == 2


def test_adapter_passes_the_kind_only_when_it_is_not_an_offer():
    base = {"id": 1, "source": "leboncoin", "source_id": "1", "status": "active", "first_seen_at": "2026-11-12T09:00:00Z", "last_seen_at": "2026-11-12T09:00:00Z"}
    for kind, reason, want in (("offer", None, (None, None)), (None, None, (None, None)), ("offer", "x", (None, None)),
                               ("unknown-suspect", "notre budget", ("unknown-suspect", "notre budget")),
                               ("unknown-suspect", "<b>x</b>" * 100, ("unknown-suspect", ("<b>x</b>" * 100)[:200]))):
        d = adapter.adapt({**base, "ad_kind": kind, "ad_kind_basis": "text", "ad_kind_reason": reason})
        assert (d["ad_kind"], d["ad_kind_reason"]) == want
        s = adapter.slim(d)
        assert s.get("ad_kind") == want[0] and ("ad_kind" in s) == (want[0] is not None) and "ad_kind_reason" not in s
    assert "ad_kind" not in adapter.slim(adapter.adapt(base))             # a backend older than the field


def test_market_statistics_do_not_count_wanted_ads(env):
    fixture.build(env / "appart.db")
    m0 = TestClient(create_app()).get("/api/market").json()
    # two wanted ads: one online since yesterday (an "arrival"), one already gone (a "removal")
    assert add(env, "2900000777", WANTED_URL, "Recherche maison à louer") == "wanted"
    assert add(env, "2900000780", WANTED_URL[:-3] + "780", "Famille recherche T3 ou T4 à louer", days=2.0, removed=True) == "wanted"
    m1 = TestClient(create_app()).get("/api/market").json()
    drop = lambda m: {k: v for k, v in m.items() if k not in ("generated_at",)}
    assert json.dumps(drop(m1), sort_keys=True) == json.dumps(drop(m0), sort_keys=True)
    assert m1["n_listings"] == m0["n_listings"] and m1["n_removed"] == m0["n_removed"]
    # a real offer does count: the test would see a wanted ad that slipped through
    assert add(env, "2900000779", OFFER_URL, "Maison 4 pièces 80 m²", "Belle maison de ville avec jardin.") == "offer"
    m2 = TestClient(create_app()).get("/api/market").json()
    assert m2["n_listings"] == m0["n_listings"] + 1


def test_the_to_complete_list_never_proposes_a_wanted_ad(env):
    fixture.build(env / "appart.db")
    assert add(env, "2900000777", WANTED_URL, "Recherche maison à louer") == "wanted"
    assert add(env, "2900000778", SUSPECT_URL, "Échange de logement") == "unknown-suspect"
    assert add(env, "2900000779", OFFER_URL, "Maison 4 pièces 80 m²") == "offer"
    client = TestClient(create_app())
    d = client.get("/api/capture/todo").json()
    urls = {it["url"] for it in d["items"]}
    assert WANTED_URL not in urls and urls == {SUSPECT_URL, OFFER_URL} and d["total"] == 2
    assert client.get("/api/capture/status").json()["todo"] == 2
    # classified later (its ad page brought the description): it leaves the list
    from appart.db import connect
    from appart.store import upsert_listing
    conn = connect(env / "appart.db")
    upsert_listing(conn, None, fixture.iso(fixture.NOW), "leboncoin", "2900000779", {"description": "Bonjour, je recherche une maison à louer à Trappes."})
    conn.commit(); conn.close()
    capture._listings_cache.update(key=None)
    d = TestClient(create_app()).get("/api/capture/todo").json()
    assert {it["url"] for it in d["items"]} == {SUSPECT_URL}
    # nothing was deleted
    raw = sqlite3.connect(env / "appart.db")
    assert raw.execute("SELECT COUNT(*) FROM listings WHERE source='leboncoin'").fetchone()[0] == 3
    raw.close()
