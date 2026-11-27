"""Reception of the browser extension's captures (dash/capture.py). Everything goes to a temp db and a temp dir.
No request ever leaves the process: the two sites only appear as strings."""
import gzip
import hashlib
import io
import json
import re
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash import capture, capture_config  # noqa: E402
from dash.app import create_app  # noqa: E402

LBC_AD = "https://www.leboncoin.fr/ad/locations/2912345678"
SL_AD = "https://www.seloger.com/annonces/locations/appartement/poissy-78/centre/245123456.htm"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    monkeypatch.setenv("APPART_CAPTURES_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr(capture, "_listings_cache", {"at": 0.0, "key": None, "items": []})
    monkeypatch.delenv("APPART_CAPTURE_CONFIG", raising=False)
    capture_config.reset()
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(create_app())


def payload(url=LBC_AD, page_type="ad", **over):
    p = {"v": 1, "url": url, "canonical": url, "title": "Appartement 3 pièces", "captured_at": "2026-11-12T10:00:00.000Z",
         "page_type": page_type, "site": "leboncoin", "profile": "p2", "content_hash": "0123456789abcdef",
         "json": [{"kind": "next_data", "id": "__NEXT_DATA__", "type": "application/json", "text": '{"page":"/ad/[id]"}', "truncated": False}],
         "text": "Appartement 3 pièces\nLoyer 1 250 € cc", "images": ["https://img.example/1.jpg"], "html": "<main><h1>Appartement</h1></main>",
         "meta": {"og:title": "Appartement"}}
    p.update(over)
    return p


def rows(env):
    conn = sqlite3.connect(env / "dashboard.db")
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM captures ORDER BY id")]
    finally:
        conn.close()


def with_site_listings(env):
    """The 48-listing fixture, three of them turned into leboncoin / seloger listings (as the mail source stores them)."""
    fixture.build(env / "appart.db")
    conn = sqlite3.connect(env / "appart.db")
    ids = [r[0] for r in conn.execute("SELECT id FROM listings WHERE status='active' ORDER BY id LIMIT 3")]
    conn.execute("UPDATE listings SET source='leboncoin', source_id='2912345678', url=?, title='T3 Poissy centre' WHERE id=?", (LBC_AD, ids[0]))
    conn.execute("UPDATE listings SET source='seloger', source_id='245123456', url=?, title='Deux pièces' WHERE id=?", (SL_AD, ids[1]))
    conn.execute("UPDATE listings SET source='leboncoin', source_id='2900000001', url='https://www.leboncoin.fr/ad/locations/2900000001' WHERE id=?", (ids[2],))
    conn.commit()
    conn.close()


# ---- storage
def test_a_capture_is_stored_as_a_file_and_a_row(client, env):
    r = client.post("/api/capture", json=payload())
    assert r.status_code == 200
    out = r.json()
    assert out["ok"] is True and out["known"] is False and out["duplicate"] is False
    [row] = rows(env)
    assert row["id"] == out["id"] and row["site"] == "leboncoin" and row["page_type"] == "ad" and row["url"] == LBC_AD
    assert row["external_id"] == "2912345678" and row["profile"] == "p2" and row["processed_at"] is None
    assert row["received_at"].endswith("Z") and row["content_hash"] == "0123456789abcdef" and row["known"] == 0
    f = env / "captures" / row["path"]
    assert row["path"] == f"leboncoin/{row['received_at'][:10]}/{row['id']}.json"
    assert f.is_file() and f.stat().st_size == row["bytes"]
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert doc["id"] == row["id"] and doc["site"] == "leboncoin" and doc["external_id"] == "2912345678" and doc["login"] is None
    assert doc["capture"] == payload()                                  # what the extension sent, untouched
    assert "pièces" in f.read_text(encoding="utf-8")                    # stored as UTF-8, not \\u escapes


def test_directories_and_files_are_private(client, env):
    client.post("/api/capture", json=payload())
    [row] = rows(env)
    f = env / "captures" / row["path"]
    for d in (env / "captures", env / "captures" / "leboncoin", f.parent):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700, d
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert not list(f.parent.glob("*.tmp"))


def test_gzip_body_and_basic_login(client, env):
    body = gzip.compress(json.dumps(payload(SL_AD, profile="p1")).encode())
    r = client.post("/api/capture", content=body, headers={"Content-Encoding": "gzip", "Content-Type": "application/json",
                                                             "Authorization": "Basic YWxpY2U6eA=="})        # alice:x
    assert r.status_code == 200
    [row] = rows(env)
    assert row["site"] == "seloger" and row["external_id"] == "245123456" and row["profile"] == "p1"
    doc = capture.read(row)
    assert doc["login"] == "alice" and doc["capture"]["url"] == SL_AD


def test_search_page_has_no_external_id_and_unknown_profile_is_dropped(client, env):
    url = "https://www.leboncoin.fr/recherche?category=10&locations=Poissy_78300"
    assert client.post("/api/capture", json=payload(url, "search", profile="someone"), auth=("bruno", "x")).status_code == 200   # basic access, no login map
    [row] = rows(env)
    assert row["page_type"] == "search" and row["external_id"] is None and row["profile"] is None


# ---- size cap
def test_too_large_body_is_refused_and_nothing_is_stored(client, env):
    big = payload(html="x" * (capture.MAX_BYTES + 10))
    assert client.post("/api/capture", json=big).status_code == 413
    assert not (env / "captures").exists()


def test_just_under_the_cap_is_accepted(client, env):
    p = payload(html="x" * (capture.MAX_BYTES - 5000))
    assert len(json.dumps(p).encode()) < capture.MAX_BYTES
    assert client.post("/api/capture", json=p).status_code == 200


def test_gzip_bomb_is_refused(client, env):
    bomb = gzip.compress(json.dumps(payload(html="x" * (capture.MAX_BYTES * 4))).encode())
    assert len(bomb) < 100_000
    r = client.post("/api/capture", content=bomb, headers={"Content-Encoding": "gzip"})
    assert r.status_code == 413
    assert not (env / "captures").exists()


def test_unreadable_bodies(client):
    assert client.post("/api/capture", content=b"not gzip", headers={"Content-Encoding": "gzip"}).status_code == 400
    assert client.post("/api/capture", content=b"{not json").status_code == 400
    assert client.post("/api/capture", content=b"\xff\xfe").status_code == 400
    assert client.post("/api/capture", content=b"[]").status_code == 422
    assert client.post("/api/capture", content=b"{}", headers={"Content-Encoding": "br"}).status_code == 415


# ---- host allow-list
@pytest.mark.parametrize("url", [
    "https://example.org/ad/locations/2912345678",
    "https://www.leboncoin.fr.evil.example/ad/locations/2912345678",
    "https://evil-leboncoin.fr/ad/locations/2912345678",
    "http://www.leboncoin.fr/ad/locations/2912345678",                  # not https
    "https://user:pw@www.seloger.com/annonces/x/245123456.htm",
    "https://www.bienici.com/annonce/location/appartement-451234567",
    "https://affut.example.org/appart/",
    "javascript:alert(1)", "", None, 42,
])
def test_pages_outside_the_two_sites_are_refused(client, env, url):
    assert client.post("/api/capture", json=payload(url)).status_code == 422
    assert not (env / "captures").exists()


@pytest.mark.parametrize("url", [LBC_AD, SL_AD, "https://leboncoin.fr/ad/locations/2912345678", "https://m.seloger.com/annonces/x/245123456.htm",
                                 "https://WWW.LEBONCOIN.FR/ad/locations/2912345678"])
def test_the_two_sites_and_their_subdomains_are_accepted(client, url):
    assert client.post("/api/capture", json=payload(url)).status_code == 200


@pytest.mark.parametrize("url", ["https://www.leboncoin.fr/compte/part/mes-annonces", "https://www.leboncoin.fr/messages/id/123456789.htm",
                                 "https://www.seloger.com/mon-compte/", "https://www.seloger.com/messagerie"])
def test_account_and_message_pages_are_refused(client, env, url):
    assert client.post("/api/capture", json=payload(url)).status_code == 422
    assert not (env / "captures").exists()


def test_only_ad_and_search_pages(client):
    assert client.post("/api/capture", json=payload(page_type="other")).status_code == 422
    assert client.post("/api/capture", json=payload(page_type=None)).status_code == 422


# ---- duplicates
def test_same_page_and_content_within_ten_minutes_is_not_stored_twice(client, env):
    a = client.post("/api/capture", json=payload()).json()
    b = client.post("/api/capture", json=payload()).json()
    assert b == {"ok": True, "id": a["id"], "known": False, "duplicate": True}
    c = client.post("/api/capture", json=payload(content_hash="ffffffffffffffff")).json()        # content changed
    assert c["duplicate"] is False and c["id"] != a["id"]
    assert len(rows(env)) == 2 and len(list((env / "captures").rglob("*.json"))) == 2


def test_same_content_after_the_window_is_stored_again(env):
    t0 = datetime(2026, 11, 12, 10, 0, 0, tzinfo=timezone.utc)
    a = capture.store(payload(), now=t0)
    assert capture.store(payload(), now=t0 + timedelta(seconds=599))["duplicate"] is True
    b = capture.store(payload(), now=t0 + timedelta(seconds=601))
    assert b["duplicate"] is False and b["id"] != a["id"]
    assert [r["path"].split("/")[1] for r in rows(env)] == ["2026-11-12", "2026-11-12"]


# ---- todo, known, status
EMPTY_TODO = {"count": 0, "to_open": 0, "total": 0, "items": [], "problems": [], "criteria": "all", "counts": {}, "counts_by_site": {}, "unopenable": 0}


def test_todo_is_empty_without_database_and_without_site_listings(client, env):
    assert client.get("/api/capture/todo").json() == EMPTY_TODO
    fixture.build(env / "appart.db")                        # 48 listings, none from the two sites
    capture._listings_cache.update(key=None)
    assert client.get("/api/capture/todo").json() == EMPTY_TODO
    (env / "appart.db").write_text("not a database")
    capture._listings_cache.update(key=None)
    assert client.get("/api/capture/todo").json() == EMPTY_TODO


def backend(env, sql, *params):
    """One write in the temporary backend database (what `appart captures` does in the real one)."""
    conn = sqlite3.connect(env / "appart.db")
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def processed(env, capture_id, error=None, page_type="ad"):
    backend(env, "INSERT OR REPLACE INTO capture_log(capture_id, site, page_type, received_at, processed_at, parser_version, n_drafts,"
                 " n_stored, n_out_of_scope, error) VALUES (?, 'leboncoin', ?, '2026-11-12T10:00:00Z', '2026-11-12T11:00:00Z', 1, ?, ?, 0, ?)",
            capture_id, page_type, None if error else 1, 0 if error else 1, error)


def test_todo_lists_site_listings_until_the_backend_has_merged_their_ad_page(client, env):
    with_site_listings(env)
    d = client.get("/api/capture/todo").json()
    assert d["count"] == 3 and d["to_open"] == 3 and d["total"] == 3 and d["problems"] == []
    assert {it["url"] for it in d["items"]} == {LBC_AD, SL_AD, "https://www.leboncoin.fr/ad/locations/2900000001"}
    lbc = next(it for it in d["items"] if it["url"] == LBC_AD)
    assert set(lbc) == {"key", "source", "title", "city", "price", "url", "captured_at", "origin", "priority", "reason"}
    assert lbc["origin"] == "listing" and lbc["source"] == "leboncoin" and lbc["priority"] in (1, 2, 3) and lbc["reason"]
    assert lbc["key"] == "leboncoin:2912345678" and lbc["title"] == "T3 Poissy centre" and lbc["city"] and lbc["price"] > 0 and lbc["captured_at"] is None

    out = client.post("/api/capture", json=payload(LBC_AD + "?utm_source=mail")).json()
    assert out["known"] is True                              # the ad is one of our listings
    assert client.post("/api/capture", json=payload("https://www.leboncoin.fr/ad/locations/2999999999")).json()["known"] is False
    d = client.get("/api/capture/todo").json()
    assert d["count"] == 3 and d["to_open"] == 2             # captured, not processed by the backend: still listed, last, with its date
    assert d["items"][-1]["url"] == LBC_AD and d["items"][-1]["captured_at"]
    assert client.get("/api/capture/status").json()["todo"] == 2

    # the dashboard's own `processed_at` decides nothing: only the backend's listing does
    assert capture.mark_processed(out["id"]) is True and capture.mark_processed("nope") is False
    assert client.get("/api/capture/todo").json()["count"] == 3
    processed(env, out["id"])
    backend(env, "UPDATE listings SET detail_fetched_at='2026-11-12T11:00:00Z' WHERE source_id='2912345678'")
    d = client.get("/api/capture/todo").json()
    assert d["count"] == 2 and LBC_AD not in {it["url"] for it in d["items"]}


def test_other_sources_are_not_proposed_and_missing_listings_are_to_verify(client, env):
    with_site_listings(env)
    backend(env, "UPDATE listings SET status='missing', missing_since='2026-11-12T09:00:00Z' WHERE source='seloger'")
    backend(env, "UPDATE listings SET detail_fetched_at=NULL")           # also for the directly collected sources
    d = client.get("/api/capture/todo").json()
    assert {it["source"] for it in d["items"]} == {"leboncoin", "seloger"} and d["count"] == 3
    sl = next(it for it in d["items"] if it["source"] == "seloger")
    assert sl["verify"] is True and sl["reason"] == "à vérifier : absente du dernier parcours" and sl["origin"] == "listing"
    assert all("verify" not in it for it in d["items"] if it["source"] == "leboncoin")


def test_removed_listings_are_not_proposed(client, env):
    with_site_listings(env)
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("UPDATE listings SET status='removed' WHERE source='seloger'")
    conn.commit()
    conn.close()
    assert SL_AD not in {it["url"] for it in client.get("/api/capture/todo").json()["items"]}


def test_pending_read_and_mark_processed(client, env):
    a = client.post("/api/capture", json=payload()).json()["id"]
    b = client.post("/api/capture", json=payload(SL_AD)).json()["id"]
    client.post("/api/capture", json=payload("https://www.seloger.com/list.htm?projects=1", "search"))
    assert [r["id"] for r in capture.pending(page_type="ad")] == sorted([a, b])
    assert [r["id"] for r in capture.pending(site="seloger", page_type="ad")] == [b]
    assert capture.read(capture.pending(site="leboncoin")[0])["capture"]["title"] == "Appartement 3 pièces"
    capture.mark_processed(a, at="2026-11-12T12:00:00Z")
    assert a not in [r["id"] for r in capture.pending()] and len(capture.pending()) == 2


def test_status(client, env):
    s = client.get("/api/capture/status", headers={"Authorization": "Basic YnJ1bm86eA=="}).json()          # bruno:x
    assert s["ok"] is True and s["service"] == "affut" and s["login"] == "bruno" and s["max_bytes"] == capture.MAX_BYTES
    assert s["captures"] == {"total": 0, "unprocessed": 0, "last_received_at": None, "last_by_site": {"leboncoin": None, "seloger": None, "pap": None}} and s["todo"] == 0
    assert s["photos"] == {"ads": 0, "files": 0}
    cid = client.post("/api/capture", json=payload()).json()["id"]
    client.post("/api/capture", json=payload(SL_AD))
    capture.mark_processed(cid)
    s = client.get("/api/capture/status").json()
    assert s["login"] is None and s["captures"]["total"] == 2 and s["captures"]["unprocessed"] == 1 and s["captures"]["last_received_at"]
    by = s["captures"]["last_by_site"]          # the dashboard's freshness card shows the last capture of each site
    assert set(by) == {"leboncoin", "seloger", "pap"} and by.pop("pap") is None and all(by.values()) and max(by.values()) == s["captures"]["last_received_at"]



def test_status_with_a_token_api_2_and_the_member(client, env):
    """docs/ARCHITECTURE.md §4.4: `api: 2`, `member {id, name, color}` of the token's member, `login` null."""
    import authkit
    token = authkit.member_token("p2")
    c = authkit.bare(client.app)
    s = c.get("/api/capture/status", headers={"Authorization": f"Bearer {token}"}).json()
    assert s["api"] == 2 and s["login"] is None and s["member"] == {"id": "p2", "name": "Membre 2", "color": 1}
    cid = c.post("/api/capture", json=payload(profile="p1"), headers={"Authorization": f"Bearer {token}"}).json()["id"]
    (row,) = [r for r in capture.pending() if r["id"] == cid]
    assert row["member_id"] == row["profile"] == "p2" and row["token_id"]      # body's profile ignored


@pytest.mark.parametrize("path", ["/api/capture/status", "/api/capture/config", "/api/capture/todo"])
def test_401_never_asks_for_a_basic_password(client, env, path):
    """No `WWW-Authenticate: Basic` on a 401: the browser must not open its password box (extension 0.6.0, page)."""
    import authkit
    c = authkit.bare(client.app)
    for headers in ({}, {"Authorization": "Bearer afm_" + "x" * 43}, {"Authorization": authkit.basic("inconnu")}):
        r = c.get(path, headers=headers)
        assert r.status_code == 401, (headers, r.status_code)
        assert "basic" not in r.headers.get("www-authenticate", "").lower()
    r = c.post("/api/capture", json=payload())
    assert r.status_code in (401, 403) and "basic" not in r.headers.get("www-authenticate", "").lower()


def test_autopilot_consents_are_kept_and_read_back_by_the_owner(client, env):
    """§11: an `autopilot-consent` event (author, site, version of the wording, date) is stored for good; the owner
    reads them with GET api/capture/consents; a member does not."""
    import authkit
    token = authkit.member_token("p2")
    c = authkit.bare(client.app)
    bearer = {"Authorization": f"Bearer {token}"}
    ev = {"site": "pap", "kind": "autopilot-consent", "on": True, "text_version": 1, "text": "Je déclare  que le foyer\n a l'autorisation.",
          "at": "2026-11-25T08:00:00.000Z", "extension_version": "0.6.0", "profile": "p1"}
    assert c.post("/api/capture/event", json=ev, headers=bearer).status_code == 200
    assert c.post("/api/capture/event", json={**ev, "on": False, "at": "2026-11-25T09:00:00.000Z"}, headers=bearer).status_code == 200
    assert c.post("/api/capture/event", json={"site": "pap", "kind": "autopilot-stop"}, headers=bearer).status_code == 200
    assert c.get("/api/capture/consents", headers=bearer).status_code == 403            # a token: not the owner
    got = client.get("/api/capture/consents").json()                                    # automatic session: owner p1
    assert [(h["member_id"], h["site"], h["on"], h["text_version"]) for h in got["history"]] == [("p2", "pap", False, 1), ("p2", "pap", True, 1)]
    (cur,) = got["current"]
    assert cur["on"] is False and cur["member_name"] == "Membre 2" and cur["at"] == "2026-11-25T09:00:00.000Z" and cur["received_at"]
    assert got["history"][1]["text"] == "Je déclare que le foyer a l'autorisation." and cur["extension_version"] == "0.6.0"
    authkit.sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    p2 = authkit.bare(client.app)
    p2.cookies.set(authkit.cookie_name(), authkit.session_for("p2"))
    assert p2.get("/api/capture/consents").status_code == 403

# ---- photos (invented pictures, invented addresses: nothing is fetched)
IMG = "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc/%s.jpg?rule=ad-large"


def picture(fmt="JPEG", size=(640, 480), color=(180, 120, 60), mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, fmt)
    return out.getvalue()


def put(client, data=None, **q):
    params = {"site": "leboncoin", "external_id": "2912345678", "url": IMG % "p0", "order": 0, "kind": "gallery", **q}
    return client.post("/api/capture/photo", params=params, content=picture() if data is None else data,
                       headers={"Content-Type": "image/jpeg"})


def index(env, site="leboncoin", ext_id="2912345678"):
    return json.loads((env / "captures" / "photos" / site / ext_id / "index.json").read_text(encoding="utf-8"))


def test_a_photo_is_stored_under_the_contract_layout(client, env):
    url = IMG % "p0"
    r = put(client, capture_id="20261112T100000Z-0123abcd")
    assert r.status_code == 200, r.text
    name = hashlib.sha1(url.encode()).hexdigest()[:16] + ".jpg"
    assert r.json() == {"ok": True, "file": name, "duplicate": False, "count": 1}
    folder = env / "captures" / "photos" / "leboncoin" / "2912345678"
    f = folder / name
    assert f.read_bytes()[:3] == b"\xff\xd8\xff"
    for d in (folder, folder.parent, folder.parent.parent):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and stat.S_IMODE((folder / "index.json").stat().st_mode) == 0o600
    (it,) = index(env)
    assert set(it) == {"url", "file", "order", "kind", "width", "height", "bytes", "received_at"}
    assert (it["url"], it["file"], it["order"], it["kind"], it["width"], it["height"]) == (url, name, 0, "gallery", 640, 480)
    assert it["bytes"] == f.stat().st_size and it["received_at"].endswith("Z")
    assert not list(folder.glob("*.tmp"))
    assert capture.photo_index("leboncoin", "2912345678") == [it] and capture.photo_index("seloger", "2912345678") == []
    assert client.get("/api/capture/status").json()["captures"]["total"] == 0          # a photo is not a capture


def test_index_is_ordered_gallery_first_then_by_order(client, env):
    for name, order, kind in (("c", 2, "gallery"), ("t", 0, "thumb"), ("a", 0, "gallery"), ("b", 1, "gallery")):
        assert put(client, url=IMG % name, order=order, kind=kind).status_code == 200
    assert [(it["url"], it["order"], it["kind"]) for it in index(env)] == [
        (IMG % "a", 0, "gallery"), (IMG % "b", 1, "gallery"), (IMG % "c", 2, "gallery"), (IMG % "t", 0, "thumb")]
    assert [it["url"] for it in capture.photo_index("leboncoin", "2912345678")] == [IMG % n for n in "abct"]


def test_same_photo_again_is_not_stored_twice(client, env):
    a = put(client).json()
    before = (env / "captures" / "photos" / "leboncoin" / "2912345678" / a["file"]).stat().st_mtime_ns
    b = put(client, data=picture(color=(1, 2, 3))).json()
    assert b == {"ok": True, "file": a["file"], "duplicate": True, "count": 1}
    assert (env / "captures" / "photos" / "leboncoin" / "2912345678" / a["file"]).stat().st_mtime_ns == before
    assert len(index(env)) == 1
    assert put(client, external_id="2912345679").json()["duplicate"] is False       # same address, another ad: its own copy
    assert len(index(env, ext_id="2912345679")) == 1


def test_a_thumbnail_seen_again_in_the_gallery_becomes_a_gallery_photo(client, env):
    put(client, url=IMG % "a", order=0, kind="gallery")
    put(client, url=IMG % "t", order=0, kind="thumb")
    assert put(client, url=IMG % "t", order=3, kind="gallery").json()["duplicate"] is True
    assert [(it["url"], it["order"], it["kind"]) for it in index(env)] == [(IMG % "a", 0, "gallery"), (IMG % "t", 3, "gallery")]
    put(client, url=IMG % "a", order=0, kind="thumb")        # the reverse never downgrades
    assert index(env)[0]["kind"] == "gallery"


def test_png_and_webp_are_accepted_and_stored_as_jpeg(client, env):
    assert put(client, data=picture("PNG", mode="RGBA", color=(10, 20, 30, 0)), url=IMG % "png").status_code == 200
    assert put(client, data=picture("WEBP"), url=IMG % "webp").status_code == 200
    folder = env / "captures" / "photos" / "leboncoin" / "2912345678"
    for it in index(env):
        with Image.open(folder / it["file"]) as im:
            assert im.format == "JPEG" and im.size == (it["width"], it["height"]) == (640, 480)
        assert it["bytes"] == (folder / it["file"]).stat().st_size


@pytest.mark.parametrize("data", [
    b"", b"not an image at all", b"\xff\xd8\xff\xe0" + b"\x00" * 200, b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
    b"<html><script>alert(1)</script></html>"])
def test_content_that_is_not_a_jpeg_png_or_webp_is_refused(client, env, data):
    assert put(client, data=data).status_code == 422
    assert not (env / "captures" / "photos").exists()


def test_truncated_jpeg_is_refused(client, env):
    assert put(client, data=picture(size=(800, 600))[:400]).status_code == 422
    assert not (env / "captures" / "photos").exists()


def test_photo_size_cap(client, env):
    noise = Image.frombytes("RGB", (900, 900), __import__("os").urandom(900 * 900 * 3))
    out = io.BytesIO()
    noise.save(out, "PNG")
    assert len(out.getvalue()) > capture.PHOTO_MAX_BYTES
    assert put(client, data=out.getvalue()).status_code == 413
    assert put(client, data=b"x" * (capture.PHOTO_MAX_BYTES + 1)).status_code == 413
    assert not (env / "captures" / "photos").exists()


def test_declared_huge_picture_is_refused(client, env, monkeypatch):
    monkeypatch.setattr(capture, "PHOTO_MAX_PIXELS", 100 * 100)
    assert put(client, data=picture(size=(101, 100))).status_code == 422
    assert put(client, data=picture(size=(100, 100))).status_code == 200


def test_at_most_thirty_photos_per_ad(client, env):
    small = picture(size=(130, 130))
    for i in range(capture.PHOTOS_PER_AD):
        assert put(client, data=small, url=IMG % f"n{i}", order=i).status_code == 200
    r = put(client, data=small, url=IMG % "one-too-many", order=30)
    assert r.status_code == 409
    assert put(client, data=small, url=IMG % "n3", order=3).json() == {
        "ok": True, "file": capture.photo_file(IMG % "n3"), "duplicate": True, "count": 30}     # a known one is still answered
    folder = env / "captures" / "photos" / "leboncoin" / "2912345678"
    assert len(list(folder.glob("*.jpg"))) == 30 and len(index(env)) == 30
    assert put(client, data=small, url=IMG % "other-ad", external_id="2912345679").status_code == 200


@pytest.mark.parametrize("q", [
    {"site": "bienici"}, {"site": ""}, {"site": "../leboncoin"}, {"site": "photos"},
    {"external_id": ""}, {"external_id": ".."}, {"external_id": "../../etc"}, {"external_id": "a/b"}, {"external_id": "12"},
    {"external_id": "2912345678\n"}, {"external_id": "x" * 41}, {"external_id": ".hidden1"},
    {"url": ""}, {"url": "javascript:alert(1)"}, {"url": "file:///etc/passwd"}, {"url": "https://x/" + "a" * 2000},
    {"url": "https://img.leboncoin.fr/a b.jpg"},
    {"order": "-1"}, {"order": "1000"}, {"order": "abc"}, {"kind": "logo"}, {"kind": ""},
    {"capture_id": "../../x"}, {"capture_id": "20261112T100000Z-0123abcd\n"}])
def test_photo_metadata_is_validated(client, env, q):
    assert put(client, **q).status_code == 422
    assert not (env / "captures" / "photos").exists()


def test_serving_a_stored_photo(client, env):
    name = put(client).json()["file"]
    r = client.get(f"/api/capture/photo/leboncoin/2912345678/{name}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    assert "max-age=31536000" in r.headers["cache-control"] and "immutable" in r.headers["cache-control"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/capture/photo/leboncoin/2912345678/" + "0" * 16 + ".jpg").status_code == 404
    assert client.get(f"/api/capture/photo/seloger/2912345678/{name}").status_code == 404


def test_serving_refuses_anything_but_a_photo_file_name(client, env):
    name = put(client).json()["file"]
    (env / "secret.txt").write_text("SECRET")
    (env / "captures" / "photos" / "leboncoin" / "2912345678" / "aaaaaaaaaaaaaaaa.txt").write_text("SECRET")
    client.post("/api/capture", json=payload())
    for path in ("leboncoin/2912345678/index.json", "leboncoin/2912345678/aaaaaaaaaaaaaaaa.txt", f"leboncoin/2912345678/{name}.tmp",
                 f"leboncoin/2912345678/{name.upper()}",
                 "leboncoin/2912345678/..%2F..%2F..%2F..%2Fsecret.txt", "leboncoin/..%2F..%2F..%2Fsecret.txt/x/0123456789abcdef.jpg",
                 f"leboncoin/%2E%2E/{name}", f"..%2Fphotos%2Fleboncoin/2912345678/{name}", f"photos/2912345678/{name}",
                 f"leboncoin/2912345678/{name}%0A", f"leboncoin/2912345678/%2e%2e%2f{name}", "leboncoin/2026-11-12/0123456789abcdef.jpg"):
        r = client.get("/api/capture/photo/" + path)
        assert r.status_code in (404, 405), (path, r.status_code)
        assert b"SECRET" not in r.content and b"Appartement" not in r.content, path
    for path in (f"leboncoin/../leboncoin/2912345678/{name}", "leboncoin/2912345678/../../../../secret.txt"):     # the client resolves ".."
        assert b"SECRET" not in client.get("/api/capture/photo/" + path).content


def test_a_symlink_in_the_photo_folder_is_not_served(client, env):
    put(client)
    (env / "secret.jpg").write_bytes(picture())
    link = env / "captures" / "photos" / "leboncoin" / "2912345678" / "0123456789abcdef.jpg"
    link.symlink_to(env / "secret.jpg")
    assert client.get("/api/capture/photo/leboncoin/2912345678/0123456789abcdef.jpg").status_code == 404


def test_known_check(client, env):
    put(client, url=IMG % "a")
    put(client, url=IMG % "b", order=1)
    put(client, url=IMG % "t", external_id="2912345679", kind="thumb")
    items = [{"external_id": "2912345678", "url": IMG % "a"}, {"external_id": "2912345678", "url": IMG % "new"},
             {"external_id": "2912345679", "url": IMG % "a"}, {"external_id": "2912345679", "url": IMG % "t"},
             {"external_id": "2900000001", "url": IMG % "a"}, {"external_id": "2912345678", "url": IMG % "b"}]
    r = client.post("/api/capture/photos/known", json={"site": "leboncoin", "items": items})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "known": [True, False, False, True, False, True],
                        "counts": {"2912345678": 2, "2912345679": 1, "2900000001": 0}}
    assert client.post("/api/capture/photos/known", json={"site": "seloger", "items": items[:1]}).json()["known"] == [False]
    assert client.post("/api/capture/photos/known", json={"site": "leboncoin", "items": []}).json() == {"ok": True, "known": [], "counts": {}}
    assert not (env / "captures" / "photos" / "leboncoin" / "2900000001").exists()          # asking creates nothing
    body = gzip.compress(json.dumps({"site": "leboncoin", "items": items}).encode())
    r = client.post("/api/capture/photos/known", content=body, headers={"Content-Encoding": "gzip", "Content-Type": "application/json"})
    assert r.json()["known"][0] is True


@pytest.mark.parametrize("body", [
    {"site": "bienici", "items": []}, {"site": "leboncoin"}, {"site": "leboncoin", "items": "x"}, {"site": "leboncoin", "items": ["x"]},
    {"site": "leboncoin", "items": [{"external_id": "../..", "url": IMG % "a"}]}, {"site": "leboncoin", "items": [{"external_id": "2912345678"}]},
    {"site": "leboncoin", "items": [{"external_id": "2912345678", "url": IMG % "a"}] * 401}, ["x"]])
def test_known_check_is_validated(client, env, body):
    assert client.post("/api/capture/photos/known", json=body).status_code == 422
    assert client.post("/api/capture/photos/known", content=b"{nope").status_code == 400


def test_a_damaged_index_does_not_block_new_photos(client, env):
    put(client, url=IMG % "a")
    (env / "captures" / "photos" / "leboncoin" / "2912345678" / "index.json").write_text("{broken")
    assert put(client, url=IMG % "b", order=1).status_code == 200
    assert [it["url"] for it in index(env)] == [IMG % "b"]


def test_status_counts_photos_and_prefix(client, env):
    put(client, url=IMG % "a")
    put(client, url=IMG % "b", order=1)
    put(client, url="https://cdnihddipa.cloudimg.io/a/b/c/d/x.jpg?ci_seal=0", site="seloger", external_id="26FLKK77RQYG", kind="thumb")
    assert client.get("/api/capture/status").json()["photos"] == {"ads": 2, "files": 3}
    from starlette.applications import Starlette
    from starlette.routing import Mount
    c = TestClient(Starlette(routes=[Mount("/appart", app=create_app())]))
    name = capture.photo_file(IMG % "a")
    assert c.get(f"/appart/api/capture/photo/leboncoin/2912345678/{name}").status_code == 200


def test_seloger_ad_address_seen_on_the_real_site_gives_its_id(client, env):
    url = "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG?serp_view=list"
    assert capture.external_id("seloger", url) == "26FLKK77RQYG"
    assert capture.external_id("seloger", "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/massy-91300") is None
    assert capture.external_id("seloger", "https://www.seloger.com/annonce/location/ile-de-france/ESSONNE") is None
    cid = client.post("/api/capture", json=payload(url)).json()["id"]
    assert rows(env)[0]["id"] == cid and rows(env)[0]["external_id"] == "26FLKK77RQYG"


# ---- updated captures of the same page view
def test_an_updated_capture_supersedes_the_previous_one(client, env):
    a = client.post("/api/capture", json=payload(content_hash="h0", seq=0)).json()["id"]
    b = client.post("/api/capture", json=payload(content_hash="h1", text="plus long", seq=1, supersedes=a)).json()
    assert b["duplicate"] is False and b["id"] != a                     # the 10-minute rule does not block new content
    c = client.post("/api/capture", json=payload(content_hash="h2", seq=2, supersedes=b["id"])).json()["id"]
    by_id = {r["id"]: r for r in rows(env)}
    assert [by_id[i]["seq"] for i in (a, b["id"], c)] == [0, 1, 2]
    assert by_id[a]["superseded_by"] == c and by_id[b["id"]]["superseded_by"] == c and by_id[c]["superseded_by"] is None
    assert by_id[c]["supersedes"] == b["id"] and by_id[a]["supersedes"] is None
    assert [r["id"] for r in capture.pending()] == [c]                  # the newest version is the one to process
    assert all((env / "captures" / r["path"]).is_file() for r in rows(env))          # every version stays on disk
    doc = capture.read(by_id[c])
    assert doc["seq"] == 2 and doc["supersedes"] == b["id"]


def test_supersedes_must_name_a_capture_of_the_same_page(client, env):
    other = client.post("/api/capture", json=payload(SL_AD)).json()["id"]
    for bad in (other, "20261112T100000Z-ffffffff", "../../x", 12, None):
        r = client.post("/api/capture", json=payload(content_hash=f"h-{bad}", seq=1, supersedes=bad))
        assert r.status_code == 200
    assert all(r["superseded_by"] is None and r["supersedes"] is None for r in rows(env))
    assert len(capture.pending()) == 6
    assert client.post("/api/capture", json=payload(content_hash="hx", seq="7")).status_code == 200
    assert next(r for r in rows(env) if r["content_hash"] == "hx")["seq"] == 0


def test_columns_are_added_to_an_older_database(env):
    conn = sqlite3.connect(env / "dashboard.db")
    conn.executescript("CREATE TABLE captures (id TEXT PRIMARY KEY, site TEXT NOT NULL, page_type TEXT NOT NULL, url TEXT NOT NULL,"
                       " external_id TEXT, profile TEXT, received_at TEXT NOT NULL, bytes INTEGER NOT NULL, processed_at TEXT,"
                       " content_hash TEXT, known INTEGER NOT NULL DEFAULT 0, path TEXT NOT NULL);"
                       "INSERT INTO captures VALUES ('20261112T090000Z-00000000','leboncoin','ad','https://www.leboncoin.fr/ad/locations/2900000009',"
                       "'2900000009',NULL,'2026-11-12T09:00:00Z',10,NULL,NULL,0,'leboncoin/2026-11-12/x.json')")
    conn.commit(); conn.close()
    out = capture.store(payload(), db_path=env / "dashboard.db", root=env / "captures")
    assert out["ok"] and len(capture.pending(env / "dashboard.db")) == 2
    assert rows(env)[0]["seq"] == 0 and rows(env)[0]["superseded_by"] is None


# ---- to-complete list: order, filters, problems
def site_db(env, rows, dups=()):
    """A backend database of synthetic listings. rows: (source, source_id, values); `values` are listing columns,
    plus `drive` (minutes, stored in the features) and `dup` (duplicate group). Returns {source_id: listing id}."""
    from appart.db import connect
    conn = connect(env / "appart.db")
    ids = {}
    for n, (source, sid, kw) in enumerate(rows):
        kw = dict(kw)
        drive, dup = kw.pop("drive", None), kw.pop("dup", None)
        url = {"leboncoin": f"https://www.leboncoin.fr/ad/locations/{sid}",
               "seloger": f"https://www.seloger.com/annonce/location/ile-de-france/essonne-91/massy-91300/{sid}"}.get(source, f"https://example.org/{source}/{sid}")
        rec = {"source": source, "source_id": sid, "url": url, "title": f"Annonce {sid}", "city": "Poissy", "rent_cc": 1500, "surface": 75,
               "rooms": 3, "status": "active", "first_seen_at": f"2026-11-{10 + n % 10:02d}T08:00:00Z", "last_seen_at": "2026-11-12T08:00:00Z",
               "updated_at": "2026-11-12T08:00:00Z", "photos": "[]", **kw}
        ids[sid] = conn.execute(f"INSERT INTO listings({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values())).lastrowid
        if drive is not None or dup:
            conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?, '2026-11-12T08:00:00Z', 1, ?, ?)",
                         (ids[sid], dup, json.dumps({"workplace": {"drive_min": drive}} if drive is not None else {})))
    conn.commit()
    conn.close()
    capture._listings_cache.update(key=None)
    return ids


LONG = "Appartement traversant de trois pièces, séjour lumineux, cuisine séparée, deux chambres au calme, cave."


def keys(d):
    return [it["key"].split(":")[1] for it in d["items"]]


def test_todo_order_cuts_then_direct_duplicates_then_no_description_then_value_then_newest(client, env):
    site_db(env, [
        ("leboncoin", "1000001", dict(description=LONG, rent_cc=1500, surface=75)),                 # 20 €/m², described
        ("leboncoin", "1000002", dict(rent_cc=1600, surface=80, first_seen_at="2026-11-10T08:00:00Z")),   # 20 €/m², card only
        ("leboncoin", "1000003", dict(rent_cc=1400, surface=100)),                                  # 14 €/m², card only
        ("leboncoin", "1000004", dict(rent_cc=1600, surface=80, first_seen_at="2026-11-11T08:00:00Z")),   # as 1000002, newer
        ("leboncoin", "1000005", dict(rent_cc=None, surface=None, rooms=None)),                     # nothing known: no cut, value last
        ("seloger", "26AAAAAAAAA1", dict(description=LONG, rent_cc=1200, surface=100, dup="dup-7")),       # twin of a bienici listing
        ("seloger", "26AAAAAAAAA2", dict(description=LONG, rent_cc=1300, surface=100, dup="dup-8")),       # twin of a leboncoin one only
        ("seloger", "26AAAAAAAAA3", dict(description=LONG, rent_cc=1250, surface=100, dup="dup-9")),       # its bienici twin is removed
        ("bienici", "b7", dict(dup="dup-7", detail_fetched_at=None)), ("leboncoin", "1000008", dict(dup="dup-8", description=LONG, rent_cc=1900)),
        ("bienici", "b9", dict(dup="dup-9", status="removed", removed_at="2026-11-11T08:00:00Z")),
        ("leboncoin", "1000010", dict(rent_cc=2001, surface=200)),                                  # cut: rent
        ("leboncoin", "1000011", dict(rent_cc=900, surface=64)),                                    # cut: surface
        ("leboncoin", "1000012", dict(rent_cc=1000, surface=70, rooms=2)),                          # cut: rooms
        ("leboncoin", "1000013", dict(rent_cc=1000, surface=70, furnished=1)),                      # cut: furnished
        ("leboncoin", "1000014", dict(rent_cc=1000, surface=70, drive=51)),                         # cut: drive
        ("leboncoin", "1000015", dict(rent_cc=1000, surface=120)),                                  # cut: under 9 €/m²
        ("leboncoin", "1000016", dict(rent_cc=1000, surface=70, drive=49, furnished=0)),            # estimate near the limit: no cut
        ("leboncoin", "1000017", dict(rent_cc=2000, surface=65, rooms=3, drive=45)),                # every limit reached: no cut
    ])
    d = client.get("/api/capture/todo").json()
    by = {it["key"].split(":")[1]: it for it in d["items"]}
    assert d["count"] == d["to_open"] == d["total"] == 17 and d["problems"] == [] and "b7" not in by
    passing = ["1000003", "1000016", "1000004", "1000002", "1000017", "1000005",        # card only: by €/m², then newest, unknown last
               "26AAAAAAAAA3", "26AAAAAAAAA2", "1000001", "1000008"]                    # described: by €/m²
    assert keys(d)[:11] == passing + ["26AAAAAAAAA1"]                                   # then the twin of a direct listing
    assert [by[k]["priority"] for k in keys(d)] == [1] * 10 + [2] + [3] * 6
    assert keys(d)[11:] == ["1000015", "1000010", "1000011", "1000014", "1000013", "1000012"]      # failing the cuts: last, same inner order
    assert by["1000003"]["reason"] == "dans les critères, sans description" and by["1000001"]["reason"] == "dans les critères"
    assert by["26AAAAAAAAA1"]["reason"] == "dans les critères, doublon d'une annonce bienici"
    cut = lambda k: by[k]["reason"].removeprefix("hors critères : ").removesuffix(", sans description")
    assert [cut(k) for k in ("1000010", "1000011", "1000012", "1000013", "1000014", "1000015")] == [
        "loyer 2001 € > 2000 €", "surface 64 m² < 65 m²", "2 pièce(s) < 3", "meublé", "trajet 51 min > 45 min", "8.3 €/m² < 9 €/m²"]
    assert client.get("/api/capture/todo").json() == d                                  # deterministic
    # the reasons in English when the extension says it is in English (X-Affut-Lang), else by the request's language (lang.py)
    for headers in ({"X-Affut-Lang": "en"}, {"Accept-Language": "en-GB,en;q=0.8"}):
        en = {it["key"].split(":")[1]: it for it in client.get("/api/capture/todo", headers=headers).json()["items"]}
        assert en["1000003"]["reason"] == "within the criteria, no description" and en["1000001"]["reason"] == "within the criteria"
        assert en["26AAAAAAAAA1"]["reason"] == "within the criteria, duplicate of a listing bienici"
        assert [en[k]["reason"].removeprefix("outside the criteria: ").removesuffix(", no description") for k in ("1000010", "1000011", "1000012", "1000013", "1000014", "1000015")] == [
            "rent €2001 > €2000", "floor area 64 m² < 65 m²", "2 room(s) < 3", "furnished", "journey 51 min > 45 min", "€8.3/m² < €9/m²"]
    assert client.get("/api/capture/todo", headers={"X-Affut-Lang": "fr", "Accept-Language": "en"}).json() == d      # the extension's own language wins


def test_the_server_cuts_are_the_default_cuts_of_the_client_scoring(env):
    """The client formula (static/js/scoring.js) is the reference. Its default cuts are no longer constants of
    the first household but defaultsFor(household), derived from the thresholds GET api/household serves; the order of
    the capture list must cut exactly what those defaults cut, for the same household."""
    import shutil
    from appart import household as household_mod
    if not shutil.which("node"):
        pytest.skip("node not installed")
    h = household_mod.load()
    hh = {"thresholds": household_mod.thresholds("display", h),
          "destinations": [{k: x.get(k) for k in ("id", "mode", "role", "max_minutes", "position")} for x in h.destinations]}
    script = (f"import {{ defaultsFor }} from {json.dumps((WEB / 'static' / 'js' / 'scoring.js').as_uri())};\n"
              "let raw = ''; process.stdin.on('data', c => { raw += c; });\n"
              "process.stdin.on('end', () => { process.stdout.write(JSON.stringify(defaultsFor(JSON.parse(raw)).cuts)); });\n")
    r = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(hh), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    js = json.loads(r.stdout)
    val = lambda c, field: c[field] if c["on"] else None
    drive = h.primary("drive")
    want = {"rent_max": val(js["rent"], "max"), "surface_min": val(js["surface"], "min"), "rooms_min": val(js["rooms"], "min"),
            "ppm_min": val(js["ppm"], "min"), "furnished": not js["furnished"]["on"],
            "drive_max": val(js[drive["id"]], "max") if drive else None,
            "drive_margin": js[drive["id"]].get("margin", 0) if drive else js["drive"]["margin"]}
    got = capture.cuts()
    assert {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in got.items()} == \
        {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in want.items()}
    # the cuts that do not depend on the budget are still those of the neutral fallback (scoring.js DEFAULTS)
    src = (WEB / "static" / "js" / "scoring.js").read_text(encoding="utf-8")
    block = src[src.index("cuts: {"):src.index("weights:")]
    assert re.search(r"furnished: \{ on: true \}", block) and re.search(r"ppm: \{ on: true, min: \d+", block)
    assert re.search(r"drive: \{ on: true, max: \d+, margin: \d+", block)


def test_todo_site_filter_and_limit(client, env):
    site_db(env, [("leboncoin", "1000001", dict(rent_cc=1500)), ("leboncoin", "1000002", dict(rent_cc=1400)),
                  ("seloger", "26AAAAAAAAA1", dict(rent_cc=1300, description=LONG)), ("seloger", "26AAAAAAAAA2", dict(rent_cc=2500))])
    d = client.get("/api/capture/todo").json()
    assert keys(d) == ["1000002", "1000001", "26AAAAAAAAA1", "26AAAAAAAAA2"]
    d = client.get("/api/capture/todo?site=seloger").json()
    assert keys(d) == ["26AAAAAAAAA1", "26AAAAAAAAA2"] and d["total"] == 2
    d = client.get("/api/capture/todo?site=leboncoin&limit=1").json()
    assert keys(d) == ["1000002"] and (d["count"], d["to_open"], d["total"]) == (1, 1, 2)
    d = client.get("/api/capture/todo?limit=3").json()
    assert keys(d) == ["1000002", "1000001", "26AAAAAAAAA1"] and d["total"] == 4
    for q in ("site=bienici", "site=", "limit=0", "limit=501", "limit=x"):
        assert client.get("/api/capture/todo?" + q).status_code == 422, q
    assert client.get("/api/capture/todo?limit=500").status_code == 200


def test_ad_pages_captured_without_result_become_problems(client, env):
    site_db(env, [("leboncoin", "2912345678", {}), ("leboncoin", "1000002", {}),
                  ("seloger", "26AAAAAAAAA1", dict(description=LONG))])
    sl = "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/massy-91300/26AAAAAAAAA1"
    clock = iter(datetime(2026, 11, 12, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=n) for n in range(99))
    post = lambda url, h, **kw: capture.store(payload(url, content_hash=h, **kw), now=next(clock))["id"]
    a = post(LBC_AD, "a")
    processed(env, a, "ParseProblem: no ad in the page")
    b = post(LBC_AD, "b")
    processed(env, b, "ParseProblem: blob trimmed")
    d = client.get("/api/capture/todo").json()               # two failures: still proposed, to be opened again
    assert d["problems"] == [] and d["to_open"] == 3 and next(it for it in d["items"] if it["url"] == LBC_AD)["captured_at"] is None
    c = post(LBC_AD, "c")                                    # a third capture waits for the backend: not opened meanwhile
    d = client.get("/api/capture/todo").json()
    assert d["to_open"] == 2 and d["items"][-1]["url"] == LBC_AD and d["items"][-1]["captured_at"]
    processed(env, c, "ParseProblem: unknown page shape")
    for n in range(3):                                       # read without error, yet the listing was never completed
        processed(env, post(sl, f"s{n}"))
    processed(env, post("https://www.leboncoin.fr/recherche?category=10", "x", page_type="search"), "ParseProblem: other page", page_type="search")
    d = client.get("/api/capture/todo").json()
    assert keys(d) == ["1000002"] and (d["count"], d["total"]) == (1, 1)
    assert [(p["key"], p["url"], p["failures"], p["reason"]) for p in d["problems"]] == [
        ("seloger:26AAAAAAAAA1", sl, 3, "page capturée et lue, mais l'annonce n'a pas été complétée"),
        ("leboncoin:2912345678", LBC_AD, 3, "ParseProblem: unknown page shape")]
    assert set(d["problems"][0]) == {"key", "source", "origin", "title", "city", "price", "url", "failures", "last_capture_at", "reason"}
    assert [p["key"] for p in client.get("/api/capture/todo?site=leboncoin").json()["problems"]] == ["leboncoin:2912345678"]
    assert client.get("/api/capture/status").json()["todo"] == 1
    # the day a capture is merged, the listing is simply complete
    backend(env, "UPDATE listings SET detail_fetched_at='2026-11-12T12:00:00Z' WHERE source='seloger'")
    assert [p["key"] for p in client.get("/api/capture/todo").json()["problems"]] == ["leboncoin:2912345678"]


def test_an_older_version_of_a_page_view_is_not_counted_as_an_attempt(client, env):
    site_db(env, [("leboncoin", "2912345678", {})])
    ids = [client.post("/api/capture", json=payload(LBC_AD, content_hash="v0")).json()["id"]]
    for n in (1, 2, 3):                                      # the page grew: each capture replaces the previous one
        ids.append(client.post("/api/capture", json=payload(LBC_AD, content_hash=f"v{n}", seq=n, supersedes=ids[-1])).json()["id"])
    for i in ids:
        processed(env, i, "ParseProblem: nothing")
    d = client.get("/api/capture/todo").json()
    assert d["problems"] == [] and d["to_open"] == 1         # one page view, one failure


# ---- events (diagnostics of the extension)
def test_an_event_is_appended_to_events_jsonl_with_its_time(client, env):
    diag = {"rule": "frame-wall", "reason": "challenge", "title": "seloger.com", "textLength": 12, "text": "Vérification",
            "frames": [{"host": "geo.captcha-delivery.com", "w": 800, "h": 600, "visible": True, "cover": 0.7}], "status": 403, "path": "/classified-search"}
    r = client.post("/api/capture/event", json={"site": "seloger", "kind": "autopilot-stop", "reason": "challenge", "diag": diag})
    assert r.status_code == 200 and r.json() == {"ok": True}
    body = gzip.compress(json.dumps({"site": "leboncoin", "kind": "autopilot-stop", "reason": "http-error"}).encode())
    assert client.post("/api/capture/event", content=body, headers={"Content-Encoding": "gzip", "Content-Type": "application/json"}).status_code == 200
    f = env / "captures" / "events.jsonl"
    lines = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]
    assert [(l["site"], l["kind"]) for l in lines] == [("seloger", "autopilot-stop"), ("leboncoin", "autopilot-stop")]
    assert lines[0]["event"]["diag"] == diag and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", lines[0]["received_at"])
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert client.get("/api/capture/status").json()["captures"]["total"] == 0 and rows(env) == []        # not a capture


def test_event_refusals_site_kind_size_and_shape(client, env):
    post = lambda **k: client.post("/api/capture/event", **k).status_code
    assert post(json={"site": "bienici", "kind": "autopilot-stop"}) == 422          # allow-list of sites
    assert post(json={"kind": "autopilot-stop"}) == 422
    assert post(json={"site": "seloger"}) == 422
    assert post(json={"site": "seloger", "kind": "Not A Kind"}) == 422
    assert post(json=["seloger"]) == 422
    assert post(content=b"{not json", headers={"Content-Type": "application/json"}) == 400
    assert post(json={"site": "seloger", "kind": "autopilot-stop", "pad": "x" * 8200}) == 413
    bomb = gzip.compress(json.dumps({"site": "seloger", "kind": "autopilot-stop", "pad": "x" * 100000}).encode())
    assert len(bomb) < 8192 and post(content=bomb, headers={"Content-Encoding": "gzip"}) == 413
    assert post(content=b"x", headers={"Content-Encoding": "br"}) == 415
    assert not (env / "captures" / "events.jsonl").exists()
    just = {"site": "seloger", "kind": "autopilot-stop", "pad": ""}
    just["pad"] = "x" * (8192 - len(json.dumps(just).encode()))
    assert post(content=json.dumps(just).encode(), headers={"Content-Type": "application/json"}) == 200


def test_events_file_is_rotated_when_large(env, monkeypatch):
    monkeypatch.setattr(capture, "EVENTS_MAX_FILE", 200)
    for n in range(6):
        capture.store_event({"site": "seloger", "kind": "autopilot-stop", "n": n, "pad": "x" * 60})
    f = env / "captures" / "events.jsonl"
    assert f.exists() and (env / "captures" / "events.jsonl.1").exists() and f.stat().st_size < 600


# ---- install page
def test_install_page_and_zip_are_served_with_relative_links(client):
    assert 'href="static/ext/index.html"' in client.get("/").text            # footer of the dashboard
    page = client.get("/static/ext/index.html")
    assert page.status_code == 200 and 'data-i18n="ext.s3b"' in page.text and '<html lang="fr">' in page.text
    assert "Charger l\\'extension non empaquetée" in (WEB / "static" / "i18n" / "fr" / "ext.js").read_text(encoding="utf-8")    # the texts are in the catalogue
    assert 'href="affut-extension.zip"' in page.text and 'href="../../"' in page.text
    assert 'href="/' not in page.text and 'src="/' not in page.text
    if not (WEB / "static" / "ext" / "affut-extension.zip").exists():      # built file, not in the repository
        subprocess.run([sys.executable, str(WEB.parent / "extension" / "build.py")], check=True, capture_output=True)
    z = client.get("/static/ext/affut-extension.zip")
    assert z.status_code == 200 and z.content[:2] == b"PK"
    assert client.get("/static/brand/icons/favicon.svg").status_code == 200
    for short, target in (("/ext", "static/ext/index.html"), ("/ext/", "../static/ext/index.html")):
        r = client.get(short, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == target


def test_install_page_follows_the_language_of_the_request(client):
    """The page is served with <html lang> set (dash/lang.py: cookie, then Accept-Language, then the default), as the
    dashboard's page is; static/ext/index.js then fills its texts from the catalogue of that language."""
    assert '<html lang="fr">' in client.get("/static/ext/index.html").text
    assert '<html lang="en">' in client.get("/static/ext/index.html", headers={"Accept-Language": "en-GB,en;q=0.8"}).text
    assert '<html lang="en">' in client.get("/static/ext/index.html", headers={"Cookie": "affut_lang=en"}).text
    assert '<html lang="fr">' in client.get("/static/ext/index.html", headers={"Accept-Language": "de"}).text
    r = client.get("/static/ext/index.html", headers={"Accept-Language": "en"})
    assert r.headers["content-type"].startswith("text/html") and "Accept-Language" in r.headers["vary"]
    assert 'src="index.js"' in r.text and client.get("/static/ext/index.js").status_code == 200       # still relative: works under a prefix
    assert 'href="/' not in r.text and 'src="/' not in r.text


def test_reason_texts_exist_in_both_languages_with_the_same_fields():
    tables = [capture.VERIFY_REASON, capture.UNOPENABLE_REASON, capture.PHOTOS_REASON, capture.REASON_OUT, capture.REASON_IN, capture.REASON_DUP,
              capture.REASON_BARE, capture.REASON_PHOTOS_FAILED, capture.REASON_NOT_COMPLETED, *capture.RECHECK_REASONS.values()]
    for t in tables:
        assert set(t) == {"fr", "en"} and t["fr"] != t["en"]
        assert re.findall(r"\{\w+\}", t["fr"]) == re.findall(r"\{\w+\}", t["en"])
    assert capture._say(capture.VERIFY_REASON, "en") == "to re-check: missing from the last walk" and capture._say(capture.PHOTOS_REASON, "fr") == "photos à récupérer"
    assert capture._say(capture.REASON_PHOTOS_FAILED, "en").format(n=2) == "photos not fetched after 2 openings of the page"
    cuts = {"rent_max": 900, "surface_min": 40, "rooms_min": 2, "ppm_min": 10, "furnished": False, "drive_max": 30, "drive_margin": 0}
    flat = {"rent": 1000, "surface": 30, "rooms": 1, "furnished": True, "employer_scheme": "reserved", "drive": {"mid": 40}}
    fr, en = capture.hard_cuts(flat, cuts), capture.hard_cuts(flat, cuts, "en")
    assert len(fr) == len(en) == 6 and fr[3:5] == ["meublé", "réservé Action Logement"] and en[3:5] == ["furnished", "reserved for Action Logement"]


def test_under_the_appart_prefix(env):
    from starlette.applications import Starlette
    from starlette.routing import Mount
    c = TestClient(Starlette(routes=[Mount("/appart", app=create_app())]))
    assert c.post("/appart/api/capture", json=payload()).status_code == 200
    assert c.get("/appart/api/capture/status").json()["captures"]["total"] == 1
    assert c.get("/appart/ext/").status_code == 200 and c.get("/appart/ext").status_code == 200       # redirects followed


# ---- walks, gone events, listings to verify
SEARCH = "https://www.leboncoin.fr/recherche?category=10&locations=r_12"
SIG = "leboncoin /recherche?category=10&locations=r_12"


def walk_body(client, n_pages=3, **over):
    """A walk summary whose pages were really captured (each page: one search capture stored by this server)."""
    pages = []
    for n in range(1, n_pages + 1):
        url = SEARCH + (f"&page={n}" if n > 1 else "")
        cid = client.post("/api/capture", json=payload(url, page_type="search", content_hash=f"{n:016x}")).json()["id"]
        pages.append({"page": n, "capture_id": cid, "ads": [f"29000000{n}1", f"29000000{n}2"]})
    w = {"id": "w1abcdef-00112233", "site": "leboncoin", "signature": SIG, "url": SEARCH, "started_at": "2026-11-12T10:00:00.000Z",
         "ended_at": "2026-11-12T10:03:00.000Z", "first_page": 1, "end": "end", "complete": True, "why": None, "site_total": 6,
         "pages": pages, "extension_version": "0.3.0"}
    w.update(over)
    return w


def table(env, name):
    conn = capture.connect(env / "dashboard.db")
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY rowid")]
    finally:
        conn.close()


def test_a_complete_walk_is_stored_once_with_its_pages(client, env):
    w = walk_body(client)
    out = client.post("/api/capture/walk", json=w, auth=("alice", "x")).json()
    assert out == {"ok": True, "id": w["id"], "complete": True, "why": None, "duplicate": False, "replaced": False}
    assert client.post("/api/capture/walk", content=gzip.compress(json.dumps(w).encode()), headers={"Content-Encoding": "gzip"}).json()["duplicate"] is True
    (row,) = table(env, "capture_walks")
    assert (row["site"], row["signature"], row["url"], row["first_page"], row["n_pages"], row["n_ads"], row["site_total"], row["ended_by"],
            row["complete"], row["why"], row["login"], row["extension_version"]) == (
        "leboncoin", SIG, SEARCH, 1, 3, 6, 6, "end", 1, None, "alice", "0.3.0")
    assert row["started_at"] == "2026-11-12T10:00:00Z" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["received_at"])
    assert row["first_capture_at"] and row["first_capture_at"] <= row["last_capture_at"]
    assert json.loads(row["pages"]) == w["pages"]


@pytest.mark.parametrize("change, why", [
    ({"complete": False, "why": "stopped:run-cap", "end": "run-cap"}, "stopped:run-cap"),
    ({"first_page": 2}, "serveur : ne commence pas à la page 1"),
    ({"end": "run-cap"}, "serveur : interrompu"),
    ({"pages": "gap"}, "serveur : pages non consécutives depuis la page 1"),
    ({"pages": "unknown-capture"}, "serveur : une page sans capture reçue par ce serveur"),
    ({"pages": "no-capture"}, "serveur : une page sans capture reçue par ce serveur"),
    ({"pages": "no-ads"}, "serveur : aucune annonce"),
    ({"pages": "ad-capture"}, "serveur : une page sans capture reçue par ce serveur"),
])
def test_a_walk_is_complete_only_when_the_server_can_check_it(client, env, change, why):
    w = walk_body(client)
    kind = change.pop("pages", None)
    if kind == "gap":
        w["pages"][2]["page"] = 4
    elif kind == "unknown-capture":
        w["pages"][1]["capture_id"] = "20261112T100000Z-0badc0de"
    elif kind == "no-capture":
        w["pages"][1]["capture_id"] = None
    elif kind == "no-ads":
        for p in w["pages"]:
            p["ads"] = []
    elif kind == "ad-capture":                               # the capture named is not a search page
        w["pages"][0]["capture_id"] = client.post("/api/capture", json=payload()).json()["id"]
    w.update(change)
    out = client.post("/api/capture/walk", json=w).json()
    assert out["ok"] is True and out["complete"] is False and out["why"] == why
    assert table(env, "capture_walks")[0]["complete"] == 0


@pytest.mark.parametrize("change", [
    {"id": "x"}, {"id": "W1ABCDEF"}, {"site": "bienici"}, {"signature": "seloger /classified-search?"}, {"signature": ""},
    {"url": "https://example.org/recherche"}, {"url": "https://www.leboncoin.fr/compte/recherche"}, {"url": LBC_AD},
    {"started_at": "hier"}, {"ended_at": None}, {"first_page": 0}, {"first_page": "1"}, {"end": "END!"}, {"pages": None},
    {"pages": [{"page": 1, "capture_id": "nope", "ads": []}]}, {"pages": [{"page": 1, "capture_id": None, "ads": ["a b"]}]},
    {"pages": [{"page": 1, "capture_id": None, "ads": ["1"] * 201}]}, {"pages": [{"page": 1, "capture_id": None, "ads": []}] * 501},
    {"pages": ["x"]},
])
def test_walk_refusals(client, env, change):
    w = walk_body(client, n_pages=1)
    w.update(change)
    assert client.post("/api/capture/walk", json=w).status_code == 422
    assert table(env, "capture_walks") == []


def test_walk_size_cap_and_shape(client, env):
    assert client.post("/api/capture/walk", content=b"x" * 1_000_001, headers={"Content-Type": "application/json"}).status_code == 413
    assert client.post("/api/capture/walk", json=["x"]).status_code == 422
    assert client.post("/api/capture/walk", content=b"{nope").status_code == 400
    bomb = gzip.compress(b'{"id":"' + b"a" * 2_000_000 + b'"}')
    assert client.post("/api/capture/walk", content=bomb, headers={"Content-Encoding": "gzip"}).status_code == 413


def test_walks_endpoint_lists_the_last_walks_per_site_with_counts(client, env):
    empty = client.get("/api/capture/walks").json()
    assert empty["sites"]["leboncoin"] == {"counts": {"total": 0, "complete": 0}, "last": None, "last_complete": None, "walks": []}
    assert empty["gone"] == {"total": 0, "gone": 0, "unknown": 0, "last_received_at": None} and set(empty["sites"]) == {"leboncoin", "seloger", "pap"}
    w = walk_body(client)
    capture.store_walk(w, db_path=env / "dashboard.db", now=datetime(2026, 11, 12, 10, 5, tzinfo=timezone.utc))
    cut = dict(w, id="w2abcdef-00112233", complete=False, why="stopped:run-cap", end="run-cap")
    capture.store_walk(cut, db_path=env / "dashboard.db", now=datetime(2026, 11, 12, 11, 5, tzinfo=timezone.utc))
    d = client.get("/api/capture/walks").json()["sites"]
    lbc = d["leboncoin"]
    assert lbc["counts"] == {"total": 2, "complete": 1} and [x["id"] for x in lbc["walks"]] == [cut["id"], w["id"]]
    assert lbc["last"]["complete"] is False and lbc["last"]["why"] == "stopped:run-cap" and lbc["last"]["end"] == "run-cap"
    assert lbc["last_complete"]["id"] == w["id"] and lbc["last_complete"]["n_ads"] == 6 and lbc["last_complete"]["n_pages"] == 3
    assert "pages" not in lbc["last"] and lbc["last"]["signature"] == SIG
    assert d["seloger"]["counts"] == {"total": 0, "complete": 0}
    assert set(client.get("/api/capture/walks?site=seloger").json()["sites"]) == {"seloger"}
    assert len(client.get("/api/capture/walks?limit=1").json()["sites"]["leboncoin"]["walks"]) == 1
    assert client.get("/api/capture/walks?site=bienici").status_code == 422 and client.get("/api/capture/walks?limit=0").status_code == 422


def gone_body(**over):
    g = {"site": "leboncoin", "external_id": "2912345678", "path": "/ad/locations/2912345678", "state": "gone", "evidence": "http-410",
         "status": 410, "phrase": None, "title": "Annonce   désactivée", "at": "2026-11-12T10:00:00.000Z", "by": "autopilot",
         "extension_version": "0.3.0"}
    g.update(over)
    return g


def test_a_gone_event_is_stored_once_a_day_per_ad_and_verdict(client, env):
    out = client.post("/api/capture/gone", json=gone_body(), auth=("bruno", "x")).json()
    assert out["ok"] is True and out["state"] == "gone" and out["duplicate"] is False
    assert client.post("/api/capture/gone", json=gone_body()).json() == {"ok": True, "id": out["id"], "state": "gone", "duplicate": True}
    unknown = gone_body(state="unknown", evidence="text", status=200, phrase="annonce expirée", context="x " * 300, to="/recherche?q=1", by="someone")
    assert client.post("/api/capture/gone", json=unknown).json()["duplicate"] is False
    rows_ = table(env, "capture_gone")
    assert [(r["site"], r["external_id"], r["path"], r["state"], r["evidence"], r["status"], r["by"], r["login"]) for r in rows_] == [
        ("leboncoin", "2912345678", "/ad/locations/2912345678", "gone", "http-410", 410, "autopilot", "bruno"),
        ("leboncoin", "2912345678", "/ad/locations/2912345678", "unknown", "text", 200, "user", None)]
    assert rows_[0]["title"] == "Annonce désactivée" and rows_[0]["context"] is None and rows_[0]["at"] == "2026-11-12T10:00:00Z"
    assert len(rows_[1]["context"]) <= 200 and rows_[1]["phrase"] == "annonce expirée" and rows_[1]["to_path"] == "/recherche"
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    assert capture.store_gone(gone_body(), db_path=env / "dashboard.db", now=later)["duplicate"] is False
    assert client.get("/api/capture/walks").json()["gone"]["gone"] == 2


@pytest.mark.parametrize("change", [
    {"site": "bienici"}, {"external_id": "../etc"}, {"external_id": "2900000001"}, {"path": "/recherche"}, {"path": "ad/locations/2912345678"},
    {"path": "/ad/locations/2912345678?x=1"}, {"path": "/compte/ad/2912345678.htm"}, {"state": "removed"}, {"evidence": "text"},
    {"evidence": "http-404"}, {"state": "unknown", "evidence": "http-410"}, {"status": "410"}, {"status": 1000}, {"at": "tout à l'heure"},
])
def test_gone_refusals(client, env, change):
    assert client.post("/api/capture/gone", json=gone_body(**change)).status_code == 422
    assert table(env, "capture_gone") == []


def test_gone_size_cap(client, env):
    assert client.post("/api/capture/gone", json=gone_body(title="x" * 20000)).status_code == 413
    assert client.post("/api/capture/gone", json=[1]).status_code == 422


def test_todo_puts_the_listings_to_verify_after_priority_one_and_before_the_rest(client, env):
    site_db(env, [
        ("leboncoin", "2900000001", {"description": LONG}),                                   # priority 1
        ("leboncoin", "2900000002", {"rent_cc": 2300}),                                         # priority 3
        ("leboncoin", "2900000003", {"description": LONG, "dup": "g1"}),                        # priority 2 (duplicate of a direct listing)
        ("bienici", "b1", {"dup": "g1"}),
        ("leboncoin", "2900000004", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z", "detail_fetched_at": "2026-11-11T08:00:00Z"}),
        ("seloger", "26AAAAAAAAA1", {"status": "missing", "missing_since": "2026-11-11T09:00:00Z"}),
        ("leboncoin", "2900000005", {"status": "removed", "removed_at": "2026-11-11T09:00:00Z"}),
        ("leboncoin", "2900000006", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),            # active and complete: nothing to do
    ])
    d = client.get("/api/capture/todo").json()
    assert keys(d) == ["2900000001", "26AAAAAAAAA1", "2900000004", "2900000003", "2900000002"]
    assert [(it.get("verify", False), it["priority"]) for it in d["items"]] == [(False, 1), (True, 2), (True, 2), (False, 2), (False, 3)]
    assert all(it["reason"] == "à vérifier : absente du dernier parcours" and it["captured_at"] is None for it in d["items"] if it.get("verify"))
    assert d["to_open"] == 5 and keys(client.get("/api/capture/todo?site=seloger").json()) == ["26AAAAAAAAA1"]


def test_a_listing_to_verify_waits_once_its_page_was_captured_or_reported_gone(client, env):
    site_db(env, [("leboncoin", "2912345678", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z"}),
                  ("leboncoin", "2900000001", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z"}),
                  ("leboncoin", "2900000002", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z"}),
                  ("leboncoin", "2900000003", {"status": "missing", "missing_since": "2026-11-01T12:00:00Z"})])
    db = env / "dashboard.db"
    day = lambda *a: datetime(2026, 11, *a, tzinfo=timezone.utc)                  # noqa: E731
    # an ad-page capture older than the absence says nothing; a newer one waits for the backend
    capture.store(payload("https://www.leboncoin.fr/ad/locations/2900000001"), db_path=db, root=env / "captures", now=day(12, 8))
    capture.store(payload(LBC_AD), db_path=db, root=env / "captures", now=day(12, 10))
    # gone: waits for the backend; unknown: not asked again for a week, then proposed again
    capture.store_gone(gone_body(external_id="2900000002", path="/ad/locations/2900000002"), db_path=db, now=day(12, 10))
    recent = datetime.now(timezone.utc) - timedelta(days=1)
    capture.store_gone(gone_body(external_id="2900000003", path="/ad/locations/2900000003", state="unknown", evidence="redirect", status=200),
                       db_path=db, now=recent)
    d = client.get("/api/capture/todo").json()
    state = {it["key"].split(":")[1]: it["captured_at"] for it in d["items"]}
    assert state["2900000001"] is None and state["2912345678"] == "2026-11-12T10:00:00Z" and state["2900000002"] == "2026-11-12T10:00:00Z"
    assert state["2900000003"] == recent.strftime("%Y-%m-%dT%H:%M:%SZ") and d["to_open"] == 1 and keys(d)[0] == "2900000001"
    conn = sqlite3.connect(db)
    conn.execute("UPDATE capture_gone SET received_at='2026-11-02T10:00:00Z' WHERE state='unknown'")     # more than a week ago
    conn.commit(); conn.close()
    d = client.get("/api/capture/todo").json()
    assert {it["key"].split(":")[1] for it in d["items"] if it["captured_at"] is None} == {"2900000001", "2900000003"}


# ---- 2026-11-18: cross-site re-check — another publication of the same flat was removed elsewhere -------------------------
def ask_recheck(env, listing_id, source="leboncoin", site="bienici", status="removed", at="2026-11-12T09:00:00Z",
                requested="2026-11-12T09:30:00Z", channel="browser", trigger=999):
    """One request of the backend's queue (what `appart.recheck.enqueue` writes)."""
    what = "a été retirée" if status == "removed" else "n'est plus visible"
    backend(env, "INSERT INTO recheck_queue(listing_id, source, channel, reason, trigger_listing_id, trigger_site, trigger_status, trigger_at,"
                 " requested_at) VALUES (?,?,?,?,?,?,?,?,?)", listing_id, source, channel,
            f"une autre publication de ce logement {what} ({site}, {at[8:10]}/{at[5:7]}/{at[:4]})", trigger, site, status, at, requested)


def test_todo_puts_the_publications_to_recheck_before_everything_else(client, env):
    ids = site_db(env, [
        ("leboncoin", "2900000001", {"description": LONG}),                                   # priority 1
        ("leboncoin", "2900000002", {"rent_cc": 2300}),                                         # priority 3, and to re-check
        ("leboncoin", "2900000004", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z"}),      # to verify (priority 2)
        ("seloger", "26AAAAAAAAA1", {"status": "missing", "missing_since": "2026-11-11T09:00:00Z"}),      # to verify AND to re-check
        ("leboncoin", "2900000006", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),            # complete: nothing to do... but to re-check
        ("leboncoin", "2900000007", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),            # complete, request already answered
        ("leboncoin", "2900000008", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),            # complete, the request is not for the browser
        ("leboncoin", "2900000009", {"status": "removed", "removed_at": "2026-11-11T09:00:00Z"}),       # removed: never proposed
        ("bienici", "b1", {}),
    ])
    assert keys(client.get("/api/capture/todo").json()) == ["2900000001", "26AAAAAAAAA1", "2900000004", "2900000002"]
    ask_recheck(env, ids["2900000006"], requested="2026-11-12T12:30:00Z", site="jinka", at="2026-11-12T12:00:00Z")
    ask_recheck(env, ids["2900000002"], requested="2026-11-12T10:30:00Z")
    ask_recheck(env, ids["2900000002"], requested="2026-11-12T11:30:00Z", site="inli", at="2026-11-12T11:00:00Z", trigger=998)   # a second event: one item
    ask_recheck(env, ids["26AAAAAAAAA1"], source="seloger", requested="2026-11-12T11:00:00Z", site="pap", status="missing", at="2026-11-12T10:00:00Z")
    ask_recheck(env, ids["2900000007"])
    backend(env, "UPDATE recheck_queue SET done_at='2026-11-12T13:00:00Z', outcome='alive: seen 2026-11-12T12:00:00Z' WHERE listing_id=?", ids["2900000007"])
    ask_recheck(env, ids["2900000008"], channel="server")
    ask_recheck(env, ids["2900000009"])
    ask_recheck(env, ids["b1"], source="bienici")
    d = client.get("/api/capture/todo").json()
    # first the re-checks (oldest request first), then the usual order
    assert keys(d) == ["2900000002", "26AAAAAAAAA1", "2900000006", "2900000001", "2900000004"]
    assert [(it["priority"], it.get("recheck", False), it.get("verify", False)) for it in d["items"]] == [
        (0, True, False), (0, True, True), (0, True, False), (1, False, False), (2, False, True)]
    first, second, third = d["items"][:3]
    assert first["reason"] == "à vérifier : retirée sur inli (12/11/2026)" and first["recheck_site"] == "inli"      # the latest event
    assert first["recheck_requested_at"] == "2026-11-12T10:30:00Z" and first["recheck_status"] == "removed" and first["recheck_at"] == "2026-11-12T11:00:00Z"
    assert first["recheck_reason"] == "une autre publication de ce logement a été retirée (inli, 12/11/2026)"
    assert second["reason"] == "à vérifier : absente sur pap (12/11/2026)" and second["source"] == "seloger"
    assert third["reason"] == "à vérifier : retirée sur jinka (12/11/2026)" and third["captured_at"] is None
    en = client.get("/api/capture/todo", headers={"X-Affut-Lang": "en"}).json()["items"]
    assert [it["reason"] for it in en[:3]] == ["to re-check: withdrawn on inli (12/11/2026)", "to re-check: missing on pap (12/11/2026)", "to re-check: withdrawn on jinka (12/11/2026)"]
    assert set(third) == {"key", "source", "title", "city", "price", "url", "captured_at", "origin", "priority", "reason", "recheck",
                          "recheck_site", "recheck_status", "recheck_at", "recheck_requested_at", "recheck_reason"}
    assert d["to_open"] == 5 and keys(client.get("/api/capture/todo?site=seloger").json()) == ["26AAAAAAAAA1"]
    assert keys(client.get("/api/capture/todo?limit=2").json()) == ["2900000002", "26AAAAAAAAA1"]


def test_a_publication_to_recheck_waits_after_its_page_was_opened_then_leaves_or_comes_back_after_12_hours(client, env):
    now = datetime.now(timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")                              # noqa: E731
    ids = site_db(env, [("leboncoin", "2912345678", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),
                        ("leboncoin", "2900000002", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),
                        ("leboncoin", "2900000003", {"detail_fetched_at": "2026-11-11T08:00:00Z"}),
                        ("leboncoin", "2900000004", {"detail_fetched_at": "2026-11-11T08:00:00Z"})])
    requested = iso(now - timedelta(hours=30))
    for sid in ids:
        ask_recheck(env, ids[sid], requested=requested)
    db = env / "dashboard.db"
    # a capture older than the request says nothing
    capture.store(payload("https://www.leboncoin.fr/ad/locations/2900000004"), db_path=db, root=env / "captures", now=now - timedelta(hours=40))
    assert client.get("/api/capture/todo").json()["to_open"] == 4
    # its page captured an hour ago / reported gone an hour ago: waits for the backend, not opened again
    capture.store(payload(LBC_AD), db_path=db, root=env / "captures", now=now - timedelta(hours=1))
    capture.store_gone(gone_body(external_id="2900000002", path="/ad/locations/2900000002"), db_path=db, now=now - timedelta(hours=1))
    # opened 20 hours ago and the request is still there (the page settled nothing): proposed again — once per 12 h
    capture.store_gone(gone_body(external_id="2900000003", path="/ad/locations/2900000003", state="unknown", evidence="text", status=200),
                       db_path=db, now=now - timedelta(hours=20))
    d = client.get("/api/capture/todo").json()
    state = {it["key"].split(":")[1]: it["captured_at"] for it in d["items"]}
    assert state == {"2900000003": None, "2900000004": None, "2912345678": iso(now - timedelta(hours=1)), "2900000002": iso(now - timedelta(hours=1))}
    assert d["to_open"] == 2 and keys(d)[:2] == ["2900000003", "2900000004"] and all(it["priority"] == 0 for it in d["items"])
    # the backend read the capture (seen online) and the gone event (removed): both requests are closed, the items leave
    backend(env, "UPDATE recheck_queue SET done_at=?, outcome='alive: seen' WHERE listing_id=?", iso(now), ids["2912345678"])
    backend(env, "UPDATE recheck_queue SET done_at=?, outcome='removed: detail_410' WHERE listing_id=?", iso(now), ids["2900000002"])
    backend(env, "UPDATE listings SET status='removed', removed_at=? WHERE id=?", iso(now), ids["2900000002"])
    capture._listings_cache.update(key=None)
    assert keys(client.get("/api/capture/todo").json()) == ["2900000003", "2900000004"]


def test_todo_without_the_recheck_table_is_the_usual_list(client, env):
    site_db(env, [("leboncoin", "2900000001", {"description": LONG})])
    backend(env, "DROP TABLE recheck_queue")                                   # a backend database older than the queue
    assert capture._recheck_state() == {} and keys(client.get("/api/capture/todo").json()) == ["2900000001"]


def test_walk_and_gone_tables_are_added_to_an_older_database(env):
    conn = sqlite3.connect(env / "dashboard.db")
    conn.execute("CREATE TABLE captures (id TEXT PRIMARY KEY, site TEXT NOT NULL, page_type TEXT NOT NULL, url TEXT NOT NULL, external_id TEXT,"
                 " profile TEXT, received_at TEXT NOT NULL, bytes INTEGER NOT NULL, processed_at TEXT, content_hash TEXT,"
                 " known INTEGER NOT NULL DEFAULT 0, path TEXT NOT NULL)")
    conn.commit(); conn.close()
    assert capture.store_gone(gone_body(), db_path=env / "dashboard.db")["ok"] is True
    assert capture.walks_state(env / "dashboard.db")["gone"]["total"] == 1


# ---- 2026-11-13: photos of the ad itself, resumed walks, the page of a gone ad ------------------------------------------
K = ["11111111-aaaa-4aaa-8aaa-%012d" % n for n in range(6)]          # invented picture keys (the shape of SeLoger's)
MMS = "https://mms.seloger.com/1/1/1/1/%s.jpg?ci_seal=0f"
CLOUD = "https://cdnihddipa.cloudimg.io/9/9/9/9/%s.jpg?ci_seal=0f"
SL_ID = "26FLKK77RQYG"
SL_PAGE = "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/massy-91300/" + SL_ID


def sl_listing(env, **kw):
    """One SeLoger listing whose ad page is merged and whose own gallery is the pictures K[0..2]."""
    return site_db(env, [("seloger", SL_ID, {"detail_fetched_at": "2026-11-12T11:00:00Z", "description": LONG,
                                             "photos": json.dumps([MMS % k for k in K[:3]]), **kw})])


def test_todo_proposes_seloger_ads_without_a_photo_of_their_own_only_when_asked(client, env):
    sl_listing(env)
    # pictures of other ads (what the extension uploaded before 0.4.0) and a search thumbnail: not a gallery of this ad
    assert put(client, site="seloger", external_id=SL_ID, url=CLOUD % K[4], order=0).status_code == 200
    assert put(client, site="seloger", external_id=SL_ID, url=CLOUD % K[0], kind="thumb").status_code == 200
    assert client.get("/api/capture/todo").json() == EMPTY_TODO                # older extensions: never asked to open it again
    assert client.get("/api/capture/status").json()["todo"] == 0
    d = client.get("/api/capture/todo?photos=1").json()
    assert d["count"] == 1 and d["to_open"] == 1
    (it,) = d["items"]
    assert (it["key"], it["url"], it["priority"], it["reason"], it["photos"], it["captured_at"]) == (
        "seloger:" + SL_ID, SL_PAGE, 4, "photos à récupérer", True, None)
    # one photo of the ad itself arrives (the page capture itself may be a duplicate): no longer proposed
    assert put(client, site="seloger", external_id=SL_ID, url=MMS % K[1], order=1).status_code == 200
    assert client.get("/api/capture/todo?photos=1").json() == EMPTY_TODO


def test_photo_items_come_last_and_other_cases_are_not_proposed(client, env):
    site_db(env, [
        ("leboncoin", "2900000001", {}),                                                                        # to complete: priority 1
        ("seloger", "26AAAAAAAAA1", {"detail_fetched_at": "2026-11-12T11:00:00Z", "photos": json.dumps([MMS % K[0]])}),
        ("seloger", "26AAAAAAAAA2", {"detail_fetched_at": "2026-11-12T11:00:00Z", "photos": json.dumps([MMS % K[1]]), "rent_cc": 2600}),   # fails the cuts
        ("seloger", "26AAAAAAAAA3", {"detail_fetched_at": "2026-11-12T11:00:00Z", "photos": "[]"}),               # no picture known: nothing to fetch
        ("seloger", "26AAAAAAAAA4", {"photos": json.dumps([MMS % K[2]])}),                                      # ad page not merged: to complete
        ("seloger", "26AAAAAAAAA5", {"detail_fetched_at": "2026-11-12T11:00:00Z", "photos": json.dumps([MMS % K[3]]), "status": "removed"}),
        ("leboncoin", "2900000002", {"detail_fetched_at": "2026-11-12T11:00:00Z", "photos": json.dumps(["https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc/x.jpg"])}),
    ])
    d = client.get("/api/capture/todo?photos=1").json()
    assert sorted(keys(d)[:2]) == ["26AAAAAAAAA4", "2900000001"] and keys(d)[2:] == ["26AAAAAAAAA1", "26AAAAAAAAA2"]
    assert [it["priority"] for it in d["items"]] == [1, 1, 4, 4] and [bool(it.get("photos")) for it in d["items"]] == [False, False, True, True]
    assert keys(client.get("/api/capture/todo?photos=1&site=leboncoin").json()) == ["2900000001"]


def test_a_page_opened_twice_by_a_new_extension_without_photos_becomes_a_problem(client, env):
    sl_listing(env)
    old = client.post("/api/capture", json=payload(SL_PAGE, extension_version="0.3.1", content_hash="a" * 16)).json()
    assert rows(env)[0]["extension_version"] == "0.3.1"
    processed(env, old["id"])
    assert client.get("/api/capture/todo?photos=1").json()["count"] == 1          # an older extension's capture is not a try
    for n in (1, 2):
        cid = client.post("/api/capture", json=payload(SL_PAGE, extension_version="0.4.0", content_hash=f"{n:016x}")).json()["id"]
        processed(env, cid)
        d = client.get("/api/capture/todo?photos=1").json()
        assert d["count"] == (1 if n == 1 else 0)
    (prob,) = d["problems"]
    assert prob["key"] == "seloger:" + SL_ID and prob["failures"] == 2 and prob["reason"] == "photos non récupérées après 2 ouvertures de la page"
    assert client.get("/api/capture/todo").json()["problems"] == []
    assert sorted(r["extension_version"] for r in rows(env)) == ["0.3.1", "0.4.0", "0.4.0"]      # stored with each capture
    assert capture._version("0.4.0") == (0, 4, 0) and capture._version("0.10") > capture._version("0.4.0") and capture._version(None) == ()
    assert capture._version_in("<b>") is None and capture._version_in("0.4.0") == "0.4.0"


def test_a_photo_the_backend_set_aside_is_known_and_never_stored_again(client, env):
    url = CLOUD % K[4]
    assert put(client, site="seloger", external_id=SL_ID, url=url).json()["duplicate"] is False
    folder = env / "captures" / "photos" / "seloger" / SL_ID
    name = capture.photo_file(url)
    # what `appart captures --clean-photos --apply` does: the file moves to rejected/, its line to rejected/index.json
    (folder / "rejected").mkdir()
    (folder / name).rename(folder / "rejected" / name)
    (folder / "rejected" / "index.json").write_text(json.dumps([{**index(env, "seloger", SL_ID)[0], "rejected_at": "2026-11-13T00:00:00Z"}]))
    (folder / "index.json").write_text("[]")
    assert client.get(f"/api/capture/photo/seloger/{SL_ID}/{name}").status_code == 404        # no longer served
    assert client.get(f"/api/capture/photo/seloger/{SL_ID}/rejected/{name}").status_code == 404
    body = {"site": "seloger", "items": [{"external_id": SL_ID, "url": url}, {"external_id": SL_ID, "url": MMS % K[0]}]}
    assert client.post("/api/capture/photos/known", json=body).json()["known"] == [True, False]
    out = put(client, site="seloger", external_id=SL_ID, url=url).json()
    assert out["duplicate"] is True and out["rejected"] is True and out["count"] == 0
    assert index(env, "seloger", SL_ID) == [] and not (folder / name).exists()
    assert capture.rejected_files("seloger", "26NOTHING0000") == set()


def stored_pages(env, times):
    """Search captures of pages 1..n received at the given times -> the `pages` of a walk."""
    pages = []
    for n, at in enumerate(times, 1):
        out = capture.store(payload(SEARCH + (f"&page={n}" if n > 1 else ""), page_type="search", content_hash=f"{n:016x}"),
                            db_path=env / "dashboard.db", root=env / "captures", now=at)
        pages.append({"page": n, "capture_id": out["id"], "ads": [f"29000000{n}1", f"29000000{n}2"]})
    return pages


T0 = datetime(2026, 11, 12, 17, 31, tzinfo=timezone.utc)


def test_a_walk_cut_by_a_challenge_and_resumed_replaces_its_first_summary_and_is_complete(client, env):
    pages = stored_pages(env, [T0, T0 + timedelta(seconds=30), T0 + timedelta(minutes=40), T0 + timedelta(minutes=41)])
    cut = walk_body(client, 0, pages=pages[:2], complete=False, why="stopped:challenge", end="challenge", extension_version="0.4.0")
    out = client.post("/api/capture/walk", json=cut).json()
    assert (out["complete"], out["why"], out["duplicate"], out["replaced"]) == (False, "stopped:challenge", False, False)
    assert client.post("/api/capture/walk", json=cut).json()["duplicate"] is True          # the same summary again: nothing
    first_received = table(env, "capture_walks")[0]["received_at"]
    resumes = [{"page": 3, "stopped_at": "2026-11-12T17:32:00.000Z", "resumed_at": "2026-11-12T18:10:30.000Z", "reason": "challenge"}]
    done = walk_body(client, 0, pages=pages, extension_version="0.4.0", resumes=resumes)
    out = client.post("/api/capture/walk", json=done).json()
    assert out == {"ok": True, "id": cut["id"], "complete": True, "why": None, "duplicate": False, "replaced": True}
    (row,) = table(env, "capture_walks")                                             # one row: the walk kept its id
    assert (row["complete"], row["why"], row["n_pages"], row["n_ads"], row["ended_by"]) == (1, None, 4, 8, "end")
    assert json.loads(row["resumes"]) == [{"page": 3, "stopped_at": "2026-11-12T17:32:00Z", "resumed_at": "2026-11-12T18:10:30Z", "reason": "challenge"}]
    assert row["received_at"] >= first_received and row["first_capture_at"] == "2026-11-12T17:31:00Z"
    # a complete walk is never replaced
    again = client.post("/api/capture/walk", json={**done, "pages": pages[:3], "complete": False, "why": "x", "end": "user"}).json()
    assert again["duplicate"] is True and again["complete"] is True
    w = client.get("/api/capture/walks").json()["sites"]["leboncoin"]
    assert w["counts"] == {"total": 1, "complete": 1} and w["last"]["resumes"] == 1 and w["last_complete"]["resumes"] == 1


def test_a_resumed_walk_is_not_complete_after_too_long_a_pause_or_out_of_order(client, env):
    late = stored_pages(env, [T0, T0 + timedelta(seconds=30), T0 + timedelta(minutes=72)])
    out = client.post("/api/capture/walk", json=walk_body(client, 0, pages=late)).json()
    assert (out["complete"], out["why"]) == (False, "serveur : plus d'une heure entre deux pages")
    ok = stored_pages(env, [T0 + timedelta(hours=3), T0 + timedelta(hours=3, minutes=69)])   # within the hour, load time included
    assert client.post("/api/capture/walk", json=walk_body(client, 0, pages=ok, id="w2abcdef-00112233")).json()["complete"] is True
    swapped = [dict(ok[1], page=1), dict(ok[0], page=2)]
    out = client.post("/api/capture/walk", json=walk_body(client, 0, pages=swapped, id="w3abcdef-00112233")).json()
    assert (out["complete"], out["why"]) == (False, "serveur : pages capturées dans le désordre")
    # a shorter or other-search summary never replaces what is stored
    cut = walk_body(client, 0, pages=late[:1], id="w4abcdef-00112233", complete=False, why="stopped:challenge", end="challenge")
    assert client.post("/api/capture/walk", json={**cut, "pages": late[:2]}).json()["duplicate"] is False
    assert client.post("/api/capture/walk", json=cut).json()["duplicate"] is True
    assert [r["n_pages"] for r in table(env, "capture_walks") if r["id"] == "w4abcdef-00112233"] == [2]
    for bad in ({"resumes": "x"}, {"resumes": [{"page": 0, "stopped_at": "2026-11-12T17:32:00Z", "resumed_at": "2026-11-12T17:40:00Z"}]},
                {"resumes": [{"page": 2, "stopped_at": "hier", "resumed_at": "2026-11-12T17:40:00Z"}]}):
        assert client.post("/api/capture/walk", json=walk_body(client, 0, pages=late, id="w5abcdef-00112233", **bad)).status_code == 422


def test_a_gone_event_keeps_the_small_capture_of_the_page(client, env):
    text = "Oups !\n\n  Cette   page n'existe plus.\nRetour à l'accueil\n" + "é" * 3000
    page = {"title": "  Page   introuvable ", "text": text, "status": 410, "text_length": 4321, "html": "<b>x</b>"}
    out = client.post("/api/capture/gone", json=gone_body(page=page, extension_version="0.4.0")).json()
    assert out["duplicate"] is False
    (row,) = table(env, "capture_gone")
    assert (row["page_status"], row["page_title"], row["page_text_length"]) == (410, "Page introuvable", 4321)
    assert row["page_text"].startswith("Oups !\n\nCette page n'existe plus.\nRetour à l'accueil\n") and len(row["page_text"]) == 2000
    assert "html" not in row and row["state"] == "gone" and row["evidence"] == "http-410"       # the stop rules are unchanged
    # an event without it (older extension) is stored as before; the page text is never kept for an `unknown`
    assert client.post("/api/capture/gone", json=gone_body(external_id="2900000001", path="/ad/locations/2900000001")).json()["duplicate"] is False
    unknown = gone_body(state="unknown", evidence="text", status=200, phrase="annonce expirée", page=page)
    assert client.post("/api/capture/gone", json=unknown).json()["duplicate"] is False
    rows_ = table(env, "capture_gone")
    assert [(r["page_title"], r["page_text"], r["page_status"]) for r in rows_[1:]] == [(None, None, None), (None, None, None)]
    # the same verdict again within the day, this time with the page: the stored event gains it
    again = client.post("/api/capture/gone", json=gone_body(external_id="2900000001", path="/ad/locations/2900000001", page=page)).json()
    assert again["duplicate"] is True and table(env, "capture_gone")[1]["page_title"] == "Page introuvable"
    assert client.post("/api/capture/gone", json=gone_body(external_id="2900000003", path="/ad/locations/2900000003", page="x")).status_code == 200


def test_new_columns_are_added_to_the_tables_of_an_older_database(env):
    conn = sqlite3.connect(env / "dashboard.db")
    conn.executescript(
        "CREATE TABLE captures (id TEXT PRIMARY KEY, site TEXT NOT NULL, page_type TEXT NOT NULL, url TEXT NOT NULL, external_id TEXT,"
        " profile TEXT, received_at TEXT NOT NULL, bytes INTEGER NOT NULL, processed_at TEXT, content_hash TEXT,"
        " known INTEGER NOT NULL DEFAULT 0, path TEXT NOT NULL, seq INTEGER NOT NULL DEFAULT 0, supersedes TEXT, superseded_by TEXT);"
        "CREATE TABLE capture_walks (id TEXT PRIMARY KEY, site TEXT NOT NULL, signature TEXT NOT NULL, url TEXT NOT NULL, started_at TEXT NOT NULL,"
        " ended_at TEXT NOT NULL, received_at TEXT NOT NULL, first_page INTEGER NOT NULL, n_pages INTEGER NOT NULL, n_ads INTEGER NOT NULL,"
        " site_total INTEGER, ended_by TEXT NOT NULL, complete INTEGER NOT NULL, why TEXT, first_capture_at TEXT, last_capture_at TEXT, login TEXT,"
        " extension_version TEXT, pages TEXT NOT NULL);"
        "CREATE TABLE capture_gone (id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT NOT NULL, external_id TEXT NOT NULL, path TEXT NOT NULL,"
        " state TEXT NOT NULL, evidence TEXT NOT NULL, status INTEGER NOT NULL DEFAULT 0, phrase TEXT, title TEXT, context TEXT, to_path TEXT,"
        " at TEXT NOT NULL, received_at TEXT NOT NULL, by TEXT NOT NULL, login TEXT, extension_version TEXT);"
        "INSERT INTO capture_gone(site, external_id, path, state, evidence, status, at, received_at, by) VALUES"
        " ('seloger', '269CH4ZZF3B7', '/annonce/location/x/y/z/269CH4ZZF3B7', 'gone', 'http-410', 410, '2026-11-12T22:52:53Z', '2026-11-12T22:52:53Z', 'autopilot');")
    conn.commit(); conn.close()
    assert capture.store_gone(gone_body(page={"title": "t", "text": "x", "status": 410}), db_path=env / "dashboard.db")["ok"] is True
    old, new = table(env, "capture_gone")
    assert old["page_text"] is None and old["external_id"] == "269CH4ZZF3B7" and new["page_text"] == "x"
    pages = stored_pages(env, [T0])
    assert rows(env)[0]["extension_version"] is None
    assert capture.store_walk({**walk_body(None, 0, pages=pages)}, db_path=env / "dashboard.db")["complete"] is True
    assert table(env, "capture_walks")[0]["resumes"] is None


# ---- 0.5.3: what the autopilot tells about itself, criteria, addresses nothing can open
def test_status_gives_the_autopilot_summary_per_site_from_the_events(client, env):
    s = client.get("/api/capture/status").json()["autopilot"]
    assert set(s) == {"leboncoin", "seloger", "pap"}
    assert s["seloger"] == {"last_start": None, "last_stop": None, "last_refused": None, "pages_today": 0, "pages_today_at": None}
    today = datetime.now().strftime("%Y-%m-%d")
    base = {"site": "seloger", "day": today, "extension_version": "0.5.3", "run_cap": 80, "day_cap": 300, "interval_s": 30, "criteria": "in"}
    post = lambda **ev: client.post("/api/capture/event", json={**base, **ev})          # noqa: E731
    assert post(kind="autopilot-start", at="2026-11-19T08:00:00.000Z", today=12, queue_left=1, walk={"planned": True, "resumed": False}).status_code == 200
    assert post(kind="autopilot-stop", reason="run-cap", at="2026-11-19T09:00:00.000Z", today=92, pages_run=80, pages_done=80, queue_left=262,
                walk={"in_progress": False, "page": None, "pages": 0, "outcome": "end"}, title="NEVER", text="NEVER").status_code == 200
    assert post(kind="autopilot-stop", reason="blocked", refused_start=True, at="2026-11-19T09:05:00.000Z", today=92).status_code == 200
    assert post(kind="unmatched-page", path="/x").status_code == 200                    # another kind: not part of the summary
    client.post("/api/capture/event", json={"site": "leboncoin", "kind": "autopilot-stop", "reason": "challenge", "day": "2026-11-01", "today": 40,
                                            "resume_at": "2026-11-02T05:46:00.000Z", "diag": {"rule": "frame-wall", "title": "x", "text": "page words"}})
    a = client.get("/api/capture/status").json()["autopilot"]
    sl = a["seloger"]
    assert (sl["last_start"]["kind"], sl["last_start"]["at"], sl["last_start"]["today"], sl["last_start"]["walk"]) == (
        "autopilot-start", "2026-11-19T08:00:00.000Z", 12, {"planned": True, "resumed": False})
    assert {k: sl["last_stop"][k] for k in ("reason", "at", "pages_run", "queue_left", "run_cap", "day_cap", "today", "extension_version")} == {
        "reason": "run-cap", "at": "2026-11-19T09:00:00.000Z", "pages_run": 80, "queue_left": 262, "run_cap": 80, "day_cap": 300, "today": 92, "extension_version": "0.5.3"}
    assert sl["last_stop"]["walk"]["outcome"] == "end" and sl["last_stop"]["received_at"]
    assert "title" not in sl["last_stop"] and "text" not in sl["last_stop"] and "diag" not in sl["last_stop"]      # counters only
    assert sl["last_refused"]["reason"] == "blocked" and sl["pages_today"] == 92 and sl["pages_today_at"]
    lb = a["leboncoin"]                                      # an event of another day: nothing loaded today
    assert (lb["last_stop"]["reason"], lb["last_stop"]["rule"], lb["last_stop"]["resume_at"], lb["pages_today"], lb["last_start"]) == (
        "challenge", "frame-wall", "2026-11-02T05:46:00.000Z", 0, None)
    assert "diag" not in lb["last_stop"] and a["pap"]["last_stop"] is None
    assert post(kind="autopilot-resume", at="2026-11-19T10:00:00.000Z", today=93).status_code == 200             # the cache follows the file
    assert client.get("/api/capture/status").json()["autopilot"]["seloger"]["last_start"]["kind"] == "autopilot-resume"


def test_todo_criteria_parameter_and_counts_per_priority(client, env):
    site_db(env, [
        ("leboncoin", "2900000001", {"description": LONG}),                                   # priority 1
        ("leboncoin", "2900000002", {"rent_cc": 2300}),                                         # priority 3
        ("seloger", "26AAAAAAAAA3", {"rent_cc": 2400}),                                         # priority 3
        ("leboncoin", "2900000004", {"status": "missing", "missing_since": "2026-11-12T09:00:00Z"}),      # to verify (priority 2)
        ("leboncoin", "2900000005", {"rent_cc": 2500}),                                         # priority 3, page already captured: waits
    ])
    client.post("/api/capture", json=payload("https://www.leboncoin.fr/ad/locations/2900000005"))
    every = client.get("/api/capture/todo").json()
    assert every["criteria"] == "all" and keys(every) == ["2900000001", "2900000004", "2900000002", "26AAAAAAAAA3", "2900000005"]
    assert every["counts"] == {"1": 1, "2": 1, "3": 2} and every["to_open"] == 4 and every["total"] == 5
    assert every["counts_by_site"] == {"leboncoin": {"1": 1, "2": 1, "3": 1}, "seloger": {"3": 1}} and every["unopenable"] == 0
    assert client.get("/api/capture/todo?criteria=all").json()["items"] == every["items"]
    inside = client.get("/api/capture/todo?criteria=in").json()
    assert inside["criteria"] == "in" and keys(inside) == ["2900000001", "2900000004"] and (inside["count"], inside["to_open"], inside["total"]) == (2, 2, 2)
    assert inside["counts"] == every["counts"] and inside["counts_by_site"] == every["counts_by_site"]       # the counts are of everything
    assert keys(client.get("/api/capture/todo?criteria=in&site=seloger").json()) == []
    assert client.get("/api/capture/todo?criteria=in&site=seloger").json()["counts"] == {"3": 1}
    assert client.get("/api/capture/todo?criteria=out").status_code == 422


def test_a_publication_to_recheck_out_of_criteria_is_still_asked_with_criteria_in(client, env):
    ids = site_db(env, [("leboncoin", "2900000002", {"rent_cc": 2300})])
    ask_recheck(env, ids["2900000002"], requested=capture._iso(capture._now() - timedelta(minutes=5)))
    d = client.get("/api/capture/todo?criteria=in").json()
    assert keys(d) == ["2900000002"] and d["items"][0]["priority"] == 0 and d["counts"] == {"0": 1}


def test_an_address_the_extension_cannot_open_is_not_to_open_it_is_a_problem_with_its_reason(client, env):
    site_db(env, [
        ("seloger", "26AAAAAAAAA1", {"url": "https://click.by.seloger.com/?qs=0123456789abcdef"}),        # the link of an alert e-mail
        ("seloger", "26AAAAAAAAA2", {}),
        ("leboncoin", "2900000003", {"url": "https://www.leboncoin.fr/recherche?category=10"}),            # not an ad page
        ("leboncoin", "2900000004", {"url": "https://m.leboncoin.fr/ad/locations/2900000004"}),            # not a host the extension loads
    ])
    d = client.get("/api/capture/todo").json()
    assert keys(d) == ["26AAAAAAAAA2"] and d["to_open"] == 1 and d["counts"] == {"1": 1} and d["unopenable"] == 3
    p = {x["key"].split(":")[1]: x for x in d["problems"]}
    assert set(p) == {"26AAAAAAAAA1", "2900000003", "2900000004"} and all(x["kind"] == "unopenable" and x["failures"] == 0 for x in p.values())
    assert p["26AAAAAAAAA1"]["reason"] == "adresse non ouvrable par l'extension : click.by.seloger.com n'est pas une page d'annonce de SeLoger"
    pe = {x["key"].split(":")[1]: x for x in client.get("/api/capture/todo", headers={"X-Affut-Lang": "en"}).json()["problems"]}
    assert pe["26AAAAAAAAA1"]["reason"] == "address the extension cannot open: click.by.seloger.com is not a listing page of SeLoger"
    assert client.get("/api/capture/status").json()["todo"] == 1
    assert capture.openable("seloger", SL_AD) and capture.openable("leboncoin", LBC_AD) and not capture.openable("seloger", LBC_AD)
    assert not capture.openable("leboncoin", "https://www.leboncoin.fr/compte/part/2900000001") and not capture.openable("leboncoin", "http://www.leboncoin.fr/ad/locations/2900000001")


def test_photos_are_not_asked_for_an_ad_whose_page_was_reported_gone(client, env):
    sl_listing(env)
    before = [it for it in client.get("/api/capture/todo?photos=1").json()["items"] if it.get("photos")]
    assert len(before) == 1
    ext_id = before[0]["key"].split(":")[1]
    path = before[0]["url"].split("seloger.com", 1)[1]
    assert client.post("/api/capture/gone", json=gone_body(path=path, external_id=ext_id, site="seloger")).status_code == 200
    assert [it for it in client.get("/api/capture/todo?photos=1").json()["items"] if it.get("photos")] == []
