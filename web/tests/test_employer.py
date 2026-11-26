"""Housing reserved through Action Logement (backend features/employer.py): the read layer exposes the flag, the
slim list carries it only when set, and the lean list's guess at what is cut reads the two cuts. Temp databases only."""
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


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    monkeypatch.setenv("APPART_CAPTURES_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr(capture, "_listings_cache", {"at": 0.0, "key": None, "items": []})
    return tmp_path


def add(env, sid, description):
    from appart.db import connect
    from appart.store import upsert_listing
    conn = connect(env / "appart.db")
    at = fixture.iso(fixture.NOW - timedelta(days=1))
    upsert_listing(conn, None, at, "leboncoin", sid, {
        "url": f"https://www.leboncoin.fr/ad/locations/{sid}", "title": "Appartement 4 pièces 80 m²", "description": description,
        "rent_cc": 1400.0, "surface": 80.0, "rooms": 4, "city": "Trappes", "postal_code": "78190", "insee": "78621"},
        raw={"search": {"ad_type": "offer"}})
    conn.commit()
    conn.close()


def test_the_flag_travels_only_when_set_with_its_quoted_sentence(env):
    fixture.build(env / "appart.db")
    add(env, "2900000801", "Bel appartement. Logement réservé aux salariés d'entreprises cotisant à Action Logement. Parking.")
    add(env, "2900000802", "LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT – PAS D'HONORAIRE DE LOCATION")
    add(env, "2900000803", "Sans frais d'agence, direct bailleur In'li. Garantie Visale acceptée.")
    c = TestClient(create_app())
    by = {l["key"]: l for l in c.get("/api/listings").json()["listings"]}
    assert by["leboncoin:2900000801"]["employer_scheme"] == "reserved"
    assert "Action Logement" in by["leboncoin:2900000801"]["employer_scheme_reason"]
    assert by["leboncoin:2900000802"]["employer_scheme"] == "probable"
    assert by["leboncoin:2900000802"]["employer_scheme_reason"] == "« LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »"
    assert "employer_scheme" not in by["leboncoin:2900000803"] and "employer_scheme_reason" not in by["leboncoin:2900000803"]
    assert sum(1 for l in by.values() if "employer_scheme" in l) == 2
    full = c.get("/api/listing", params={"key": "leboncoin:2900000801"}).json()
    assert full["employer_scheme"] == "reserved" and full["employer_scheme_reason"].startswith("«")
    assert c.get("/api/listing", params={"key": "leboncoin:2900000803"}).json()["employer_scheme"] is None


def test_surely_cut_reads_the_two_cuts():
    on = {"employer": {"on": True}, "employer_probable": {"on": True}}
    m = lambda k, s=None: {"key": k, "employer_scheme": s}        # noqa: E731
    cut = lambda members, cuts=on: adapter.surely_cut(members, cuts)     # noqa: E731
    assert cut([m("a:1", "reserved")]) and cut([m("a:1", "probable")]) and not cut([m("a:1")])
    assert cut([m("a:1", "reserved"), m("b:1")])                 # the page fills the flag from the other publication
    assert not cut([m("a:1", "probable")], {"employer": {"on": True}, "employer_probable": {"on": False}})
    assert not cut([m("a:1", "reserved"), m("b:1", "probable")], {"employer": {"on": True}, "employer_probable": {"on": False}})
    assert not cut([m("a:1", "reserved")], {}) and not cut([m("a:1", "reserved")], None)
    assert not cut([m("a:1", "none")])


def test_slim_carries_the_field_only_when_set():
    base = {k: None for k in adapter.SLIM_KEYS}
    assert "employer_scheme" not in adapter.slim({**base, "employer_scheme": None, "employer_scheme_reason": None})
    out = adapter.slim({**base, "employer_scheme": "probable", "employer_scheme_reason": "« x »"})
    assert out["employer_scheme"] == "probable" and out["employer_scheme_reason"] == "« x »"
