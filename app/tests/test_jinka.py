"""Jinka: parser on a synthetic dashboard page, token handling, and the 'absence proves nothing' rule."""
import base64
import json
import logging
import time

import pytest

from appart.collect import run_source
from appart.features import dedup
from appart.http import Response
from appart.sources import jinka
from appart.sources.base import Check, scope_check

from conftest import FakeClient, FakeSource, read_fixture, record


@pytest.fixture(scope="module")
def page():
    return json.loads(read_fixture("jinka_dashboard.json"))


def jwt(exp):
    b = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
    return f"{b({'alg': 'HS256'})}.{b({'id': 1, 'exp': int(exp)})}.sig"


def test_fixture_holds_no_account_data():
    text = read_fixture("jinka_dashboard.json")
    assert "@" not in text.replace("@id", "") and "eyJ" not in text and "Bearer" not in text


def test_normalize(page, cfg):
    ads = {a["id"]: a for a in page["ads"]}
    r = jinka.normalize(ads[900000002], cfg.commune_index, 300)
    assert (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (1840, None, None, False)
    assert (r["surface"], r["rooms"], r["bedrooms"]) == (72, 3, 2)
    assert (r["city"], r["postal_code"], r["insee"]) == ("Rueil-Malmaison", "92500", "92063")
    assert (r["lat"], r["lon"], r["geo_precision_m"]) == (48.8771, 2.1802, 300)
    assert r["floor"] is None                                   # -1 means "not given"
    assert r["parking"] == "yes" and r["cellar"] is True and r["elevator"] is True
    assert r["balcony"] is False and r["terrace"] is True and r["air_conditioning"] is False
    assert r["year_built"] == 1978 and r["dpe"] == "D" and r["furnished"] is False
    assert r["published_at"] == "2026-11-11T12:59:05.000Z"      # Jinka's created_at
    assert r["origin"] == "agence-exemple" and r["origin_id"] == "70000002" and r["reference"] == "R-1234"
    assert r["agency_name"] == "AGENCE EXEMPLE - Location"
    assert r["url"] == "https://www.jinka.fr/ad/00000000-0000-4000-8000-000000000002" and r["origin_url"] is None
    assert len(r["photos"]) == 4 and r["photos"][0].startswith("https://img.example.invalid/")
    assert all("api.jinka.fr" not in p for p in r["photos"])
    assert r["title"] == "Appartement 3 pièces 72 m² Rueil-Malmaison"
    assert scope_check(cfg, r) == (True, None)


def test_bienici_origin_links_to_the_direct_row(page, cfg):
    ad = next(a for a in page["ads"] if a["source"] == "bienici")
    r = jinka.normalize(ad, cfg.commune_index)
    assert r["origin"] == "bienici" and r["origin_id"] == "exemple-agence-5001"
    assert r["url"] == f"https://www.jinka.fr/ad/{ad['uuid']}"          # public Jinka page
    assert r["origin_url"] == "https://www.bienici.com/annonce/exemple-agence-5001"
    assert r["parking"] == "unknown" and r["floor"] == 0
    rows = [
        {"id": 1, "source": "bienici", "source_id": "exemple-agence-5001", "postal_code": "78400",
         "surface": 112.0, "rooms": 6, "rent_cc": 1950.0, "rent_hc": None, "reference": None},
        dict(id=2, source="jinka", source_id="900000001", rent_hc=None, **{k: r[k] for k in (
            "postal_code", "surface", "rooms", "rent_cc", "reference", "origin", "origin_id")}),
        {"id": 3, "source": "bienici", "source_id": "other", "postal_code": "78400", "surface": 80.0, "rooms": 4,
         "rent_cc": 1500.0, "rent_hc": None, "reference": None},
    ]
    assert dedup.group(rows) == {1: "dup-1", 2: "dup-1", 3: None}     # linked although surface/rooms/rent differ


def test_images_split():
    s = ("https://api.jinka.fr/apiv2/media/imgsrv?url=https%3A%2F%2Fa.example%2F1.jpg%3Fx%3D1%2C2,"
         "https://api.jinka.fr/apiv2/media/imgsrv?url=https%3A%2F%2Fa.example%2F2.jpg,https://b.example/3.jpg")
    assert jinka.split_images(s) == ["https://a.example/1.jpg?x=1,2", "https://a.example/2.jpg",
                                     "https://b.example/3.jpg"]
    assert jinka.split_images(None) == [] and jinka.split_images("") == []


class JinkaClient:
    """Serves the fixture; records what was asked and with which headers."""

    def __init__(self, page, status=200, ad_answers=None):
        self.page, self.status, self.calls, self.requests_made = page, status, [], 0
        self.ad_answers = ad_answers or {}

    def get(self, url, params=None, accept=None, retries=0, headers=None):
        self.requests_made += 1
        self.calls.append((url, dict(headers or {})))
        if self.status != 200:
            return Response(url, self.status, {}, '{"error": "Unauthorized"}')
        if url.endswith("/alert"):
            body = [{"id": "ALERT0", "active": 1, "deleted": None}, {"id": "OLD", "active": 0}]
        elif "/dashboard" in url:
            body = self.page
        else:
            sid = url.rsplit("/", 1)[1]
            if sid not in self.ad_answers:
                return Response(url, 404, {}, "{}")
            body = {"ad": {"id": sid, "expired_at": self.ad_answers[sid]}, "alert": {}}
        return Response(url, 200, {}, json.dumps(body))


@pytest.fixture(autouse=True)
def _no_token_env(monkeypatch):
    monkeypatch.delenv("AFFUT_JINKA_TOKEN", raising=False)


@pytest.fixture
def jcfg(cfg, tmp_path):
    (tmp_path / "jinka.env").write_text(f"# comment\nJINKA_TOKEN={jwt(time.time() + 30 * 86400)}\n")
    cfg.raw["sources"]["jinka"]["token_file"] = str(tmp_path / "jinka.env")
    return cfg


def test_search_filters_locally_and_reads_only_active_alerts(page, jcfg, conn, clock):
    client = JinkaClient(page)
    run = run_source(conn, jcfg, jinka.Jinka(jcfg), client, now_fn=clock)
    assert run["status"] == "ok" and run["requests"] == 2 and run["error"] is None
    assert [u for u, _ in client.calls] == ["https://api.jinka.fr/apiv2/alert",
                                            "https://api.jinka.fr/apiv2/alert/ALERT0/dashboard?page=1"]
    assert all(h["Authorization"].startswith("Bearer ") for _, h in client.calls)
    stored = {r["source_id"]: r for r in conn.execute("SELECT * FROM listings")}
    assert set(stored) == {"900000001", "900000002", "900000004"}          # Arcueil and Paris 13e are out
    assert (run["n_new"], run["n_out_of_scope"]) == (3, 2)
    row = stored["900000002"]
    assert row["origin"] == "agence-exemple" and row["published_at"] == "2026-11-11T12:59:05.000Z"
    assert row["first_seen_at"] != row["published_at"]                     # our own detection time
    assert "Bearer" not in (row["raw_json"] or "") and json.loads(row["raw_json"])["search"]["alert_id"] == "ALERT0"


def test_http_401_fails_the_run_with_a_clear_error(page, jcfg, conn, clock):
    run = run_source(conn, jcfg, jinka.Jinka(jcfg), JinkaClient(page, status=401), now_fn=clock)
    assert run["status"] == "failed" and "token expired or rejected (HTTP 401)" in run["error"]


def test_expired_or_missing_token_fails_without_any_request(page, jcfg, conn, clock, tmp_path):
    (tmp_path / "jinka.env").write_text(f"JINKA_TOKEN={jwt(time.time() - 60)}\n")
    client = JinkaClient(page)
    run = run_source(conn, jcfg, jinka.Jinka(jcfg), client, now_fn=clock)
    assert run["status"] == "failed" and "token expired on" in run["error"] and client.calls == []
    (tmp_path / "jinka.env").unlink()
    run = run_source(conn, jcfg, jinka.Jinka(jcfg), client, now_fn=clock)
    assert run["status"] == "failed" and "token file not readable" in run["error"]
    assert "eyJ" not in run["error"]


def test_token_comes_from_the_environment_first(page, cfg, conn, clock, monkeypatch, caplog):
    token = jwt(time.time() + 10 * 86400)
    monkeypatch.setenv("AFFUT_JINKA_TOKEN", token)
    cfg.raw["sources"]["jinka"].pop("token_file", None)
    client = JinkaClient(page)
    with caplog.at_level(logging.WARNING, "appart.sources.jinka"):
        run = run_source(conn, cfg, jinka.Jinka(cfg), client, now_fn=clock)
    assert run["status"] == "ok", run
    assert client.calls and all(h["Authorization"] == f"Bearer {token}" for _, h in client.calls)
    assert "deprecated" not in caplog.text and token not in caplog.text
    assert 9.9 < jinka.token_info(cfg)["days_left"] <= 10


def test_token_file_is_a_deprecated_fallback(jcfg, caplog):
    jinka._warned_token_file.clear()
    with caplog.at_level(logging.WARNING, "appart.sources.jinka"):
        assert "days_left" in jinka.token_info(jcfg)
    assert "token_file is deprecated" in caplog.text and "AFFUT_JINKA_TOKEN" in caplog.text


def test_no_token_at_all_names_the_variable(cfg):
    cfg.raw["sources"]["jinka"].pop("token_file", None)
    assert jinka.token_info(cfg) == {"error": "AFFUT_JINKA_TOKEN not set (secrets file of the deploy)"}


def test_token_info_shows_only_the_expiry(jcfg):
    info = jinka.token_info(jcfg)
    assert set(info) == {"expires_at", "days_left"} and 29.9 < info["days_left"] <= 30


def test_ad_gone_from_the_list_is_closed_only_by_the_source(page, jcfg, conn, clock):
    run_source(conn, jcfg, jinka.Jinka(jcfg), JinkaClient(page), now_fn=clock)
    shorter = dict(page, ads=[a for a in page["ads"] if a["id"] not in (900000002, 900000004)])
    # 900000002 aged out of the list but is still online; 900000004 now carries expired_at
    answers = {"900000002": None, "900000004": "2026-11-12T09:00:00.000Z"}
    src = jinka.Jinka(jcfg)
    r2 = run_source(conn, jcfg, src, JinkaClient(shorter, ad_answers=answers), now_fn=clock)
    rows = {r["source_id"]: r for r in conn.execute("SELECT * FROM listings")}
    assert (rows["900000002"]["status"], rows["900000002"]["last_check_result"]) == (
        "active", "alive: detail_expired_at_null")
    assert rows["900000002"]["last_seen_at"] > rows["900000002"]["first_seen_at"]
    gone = rows["900000004"]
    assert (gone["status"], gone["removal_evidence"]) == ("removed", "expired_at=2026-11-12T09:00:00.000Z")
    assert gone["removed_at"] == r2["started_at"] and r2["n_removed"] == 1
    # many more runs: the aged-out ad is never counted "absent", and is not asked again before recheck_hours
    for _ in range(5):
        client = JinkaClient(shorter, ad_answers=answers)
        run_source(conn, jcfg, jinka.Jinka(jcfg), client, now_fn=clock)
        assert len(client.calls) == 2
    row = conn.execute("SELECT * FROM listings WHERE source_id='900000002'").fetchone()
    assert (row["status"], row["miss_count"], row["removed_at"]) == ("active", 0, None)


def test_expired_at_in_the_list_closes_a_known_ad_without_a_request(page, jcfg, conn, clock):
    run_source(conn, jcfg, jinka.Jinka(jcfg), JinkaClient(page), now_fn=clock)
    expired = json.loads(json.dumps(page))
    next(a for a in expired["ads"] if a["id"] == 900000002)["expired_at"] = "2026-11-12T08:00:00.000Z"
    client = JinkaClient(expired)
    run_source(conn, jcfg, jinka.Jinka(jcfg), client, now_fn=clock)
    row = conn.execute("SELECT * FROM listings WHERE source_id='900000002'").fetchone()
    assert (row["status"], row["removal_evidence"]) == ("removed", "expired_at=2026-11-12T08:00:00.000Z")
    assert len(client.calls) == 2


def test_absence_without_an_answer_changes_nothing(conn, cfg, clock):
    src = FakeSource(cfg)
    src.absence_is_evidence = False
    src.listings = {"A": record(), "B": record(rent_cc=1700.0)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    del src.listings["B"]                                    # default check answer: inconclusive
    for _ in range(5):
        run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    b = conn.execute("SELECT * FROM listings WHERE source_id='B'").fetchone()
    assert (b["status"], b["miss_count"], b["removed_at"]) == ("active", 0, None)
    src.checks["B"] = Check("removed", "detail_404")
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    b = conn.execute("SELECT * FROM listings WHERE source_id='B'").fetchone()
    assert (b["status"], b["removal_evidence"]) == ("removed", "detail_404")
