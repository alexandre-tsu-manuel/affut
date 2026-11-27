"""The texts the server writes for the page, in French and in English (appart.texts.Bi, dash/langjson.py): the same
route answers in the language of the request (Accept-Language or the cookie affut_lang), French output unchanged."""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import authkit  # noqa: E402
import fixture  # noqa: E402
from authkit import ORIGIN, bare, sql  # noqa: E402
from dash import adapter  # noqa: E402
from dash.app import create_app  # noqa: E402
from appart.texts import Bi, has_bi  # noqa: E402

O = {"Origin": ORIGIN}
EN = {"Accept-Language": "en-GB,en;q=0.9"}
FR = {"Accept-Language": "fr-FR,fr;q=0.9"}


@pytest.fixture
def app():
    return create_app()


@pytest.fixture
def owner(app):
    authkit.ensure_owners()
    c = bare(app)
    c.cookies.set("affut_session", authkit.session_for("p1"))
    return c


def by_id(rows):
    return {r["id"]: r for r in rows}


# ---- the registry and the household
def test_household_registry_in_both_languages(owner):
    fr = owner.get("/api/household", headers=FR).json()
    en = owner.get("/api/household", headers=EN).json()
    assert [c["id"] for c in fr["criteria"]] == [c["id"] for c in en["criteria"]]
    assert fr["criteria"][0].keys() == en["criteria"][0].keys()
    f, e = by_id(fr["criteria"]), by_id(en["criteria"])
    assert f["cost"]["label"] == "Coût total" and e["cost"]["label"] == "Total cost"
    assert f["cost"]["group"] == e["cost"]["group"] == "Prix"            # the group stays the code
    assert f["cost"]["group_label"] == "Prix" and e["cost"]["group_label"] == "Price"
    assert all(c["label"] and c["group_label"] for c in en["criteria"])
    # French is the default: no language asked, a language that is not supported
    assert by_id(owner.get("/api/household").json()["criteria"])["cost"]["label"] == "Coût total"
    assert by_id(owner.get("/api/household", headers={"Accept-Language": "de"}).json()["criteria"])["cost"]["label"] == "Coût total"


def test_language_by_cookie_and_by_member_choice(owner):
    owner.cookies.set("affut_lang", "en")
    assert by_id(owner.get("/api/household").json()["criteria"])["cost"]["label"] == "Total cost"
    owner.cookies.set("affut_lang", "fr")
    assert by_id(owner.get("/api/household", headers=EN).json()["criteria"])["cost"]["label"] == "Coût total"
    owner.cookies.delete("affut_lang")
    sql("UPDATE members SET language = 'en' WHERE id = 'p1'")            # the member's own choice wins over the header
    assert by_id(owner.get("/api/household", headers=FR).json()["criteria"])["cost"]["label"] == "Total cost"


def test_every_label_of_the_registry_has_both_languages():
    from appart import criteria
    for c in criteria.registry():
        assert isinstance(c["label"], Bi) and c["label"].en, c["id"]
    assert set(criteria.GROUP_EN) == set(criteria.GROUPS)
    assert not has_bi(json.loads(json.dumps(criteria.registry(), ensure_ascii=False)))      # written without a language: French


# ---- error details and validation messages
def test_http_exception_detail_in_both_languages(owner):
    fr = owner.get("/api/listing", params={"key": "nope:1"}, headers=FR)
    en = owner.get("/api/listing", params={"key": "nope:1"}, headers=EN)
    assert fr.status_code == en.status_code == 404
    assert fr.json() == {"detail": "annonce introuvable"} and en.json() == {"detail": "listing not found"}
    bad = {"role": "member", "email": "pas-un-mail"}
    fr = owner.post("/api/household/invitations", json=bad, headers={**O, **FR})
    en = owner.post("/api/household/invitations", json=bad, headers={**O, **EN})
    assert fr.status_code == en.status_code == 422
    assert fr.json()["detail"] == "adresse e-mail invalide" and en.json()["detail"] == "invalid e-mail address"


def test_error_codes_stay_codes(owner):
    r = owner.put("/api/household/settings", json={}, headers={**O, **EN})
    assert r.status_code == 428 and r.json() == {"detail": "if_match_required"}


def test_settings_validation_messages(owner):
    cur = owner.get("/api/household/settings").json()
    h = {**O, "If-Match": f'"{cur["revision"]}"'}
    body = {**cur["settings"], "search": 3}
    fr = owner.put("/api/household/settings", json=body, headers={**h, **FR})
    en = owner.put("/api/household/settings", json=body, headers={**h, **EN})
    assert fr.status_code == en.status_code == 422
    ef, ee = fr.json()["errors"], en.json()["errors"]
    assert [e["path"] for e in ef] == [e["path"] for e in ee] and ef
    assert ef[0]["message"].startswith("doit être de type") and ee[0]["message"].startswith("must be of type")
    assert fr.json()["detail"] == en.json()["detail"] == "invalid"
    # a destination: unknown member
    dest = next(d for d in owner.get("/api/household").json()["destinations"] if d["id"] == "drive")
    r = owner.put("/api/household/destinations/drive", json={**dest, "members": ["m_aaaaaaaaaa"]}, headers={**h, **EN})
    assert r.json()["errors"][0]["message"] == "unknown member"
    r = owner.put("/api/household/destinations/drive", json={**dest, "members": ["m_aaaaaaaaaa"]}, headers={**h, **FR})
    assert r.json()["errors"][0]["message"] == "membre inconnu"


def test_custom_criterion_validation_messages(owner):
    cur = owner.get("/api/household/criteria/custom").json()
    body = {"label": "Calme", "method": "keyword", "answer": "tri", "spec": {"any": []}}
    h = {**O, "If-Match": f'"{cur["revision"]}"'}
    fr = owner.post("/api/household/criteria/custom", json=body, headers={**h, **FR})
    en = owner.post("/api/household/criteria/custom", json=body, headers={**h, **EN})
    assert fr.status_code == en.status_code == 422
    ef, ee = fr.json()["errors"], en.json()["errors"]
    assert [e["path"] for e in ef] == [e["path"] for e in ee]
    assert any("au moins une expression" in e["message"] for e in ef)
    assert any("at least one expression" in e["message"] for e in ee)
    listed = owner.get("/api/household/criteria/custom", headers=EN)
    assert listed.status_code == 200


def test_timetable_advice_and_schema_messages():
    from datetime import date
    from dash import settings_api
    out = settings_api.timetable_advice({"to": "2026-11-01"}, today=date(2026, 11, 20))
    assert out["advice"].startswith("Les horaires ont expiré le 2026-11-01") and "puis python -m appart journeys" in out["advice"]
    assert out["advice"].en.startswith("The timetables expired on 2026-11-01") and "then python -m appart journeys" in out["advice"].en
    from appart import deploy
    errs = deploy.schema_errors({"search": 3}, deploy.schema("household"))
    assert errs and all(isinstance(e["message"], Bi) for e in errs)
    assert any(e["message"].en != str(e["message"]) for e in errs)


# ---- the listings
SAFETY = {"commune": "Valmont-sur-Seine", "composites": {
    "violence_personnes": {"index": 0.5, "band": 1, "reliable": True, "band_label": "parmi les plus calmes de la zone"},
    "atteintes_biens": {"index": 1.4, "band": 5, "reliable": True, "band_label": "parmi les plus exposées de la zone"}}}


@pytest.fixture
def filled(tmp_path, monkeypatch):
    """The fixture database, every listing with a safety composite in its features (what the page reads from them)."""
    import sqlite3
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    fixture.build(tmp_path / "appart.db")
    conn = sqlite3.connect(tmp_path / "appart.db")
    for lid, data in conn.execute("SELECT listing_id, data FROM features").fetchall():
        d = json.loads(data)
        d["safety"] = SAFETY
        conn.execute("UPDATE features SET data = ? WHERE listing_id = ?", (json.dumps(d), lid))
    conn.commit()
    conn.close()
    return TestClient(create_app())


def test_listing_payloads_in_both_languages(filled):
    """Same keys, same listings; the safety words in the language of the request; the French list is the same bytes
    whichever language was asked before (one cache per language)."""
    v = {"v": adapter.LEAN_VERSION}
    fr1 = filled.get("/api/listings", params=v, headers=FR)
    en = filled.get("/api/listings", params=v, headers=EN)
    fr2 = filled.get("/api/listings", params=v, headers=FR)
    assert fr1.content == fr2.content and fr1.content != en.content
    assert len(fr1.json()["listings"]) == len(en.json()["listings"]) > 0
    assert "parmi les plus calmes de la zone" in fr1.text and "among the calmest in the area" in en.text
    assert "parmi les plus calmes" not in en.text and "parmi les plus exposées" not in en.text
    assert "among the calmest" not in fr1.text
    # a page that sends the tag of its first part gets the second part of its own language
    first = en.json()
    if first.get("rest"):
        rest = filled.get("/api/listings", params={**v, "part": "rest", "tag": first["rest"]["tag"]}, headers=EN)
        assert rest.status_code == 200 and "parmi les plus" not in rest.text
    slim_fr, slim_en = filled.get("/api/listings", headers=FR), filled.get("/api/listings", headers=EN)
    assert "parmi les plus exposées" in slim_fr.text and "among the most exposed in the area" in slim_en.text
    assert "parmi les plus" not in slim_en.text


def test_detail_of_a_listing_in_both_languages(filled):
    key = filled.get("/api/listings").json()["listings"][0]["key"]
    fr = filled.get("/api/listing", params={"key": key}, headers=FR).json()
    en = filled.get("/api/listing", params={"key": key}, headers=EN).json()
    assert fr.keys() == en.keys() and fr["title"] == en["title"]           # a listing's own words are never translated
    assert fr["area"]["safety"]["violence"]["label"] == "parmi les plus calmes de la zone"
    assert en["area"]["safety"]["violence"]["label"] == "among the calmest in the area"


def test_energy_assumptions_in_both_languages(filled, tmp_path):
    """The assumptions of the energy cost: French as stored when asked in French, the English twin in English; a row
    without `assumptions_en` (stored before it existed), or with a list of another length, stays French."""
    import sqlite3
    fr = filled.get("/api/listing", params={"key": "bienici:b1"}, headers=FR).json()["energy_cost_detail"]["assumptions"]
    en = filled.get("/api/listing", params={"key": "bienici:b1"}, headers=EN).json()["energy_cost_detail"]["assumptions"]
    assert fr == fixture.NEW_B1["energy_cost_detail"]["assumptions"]
    assert en == fixture.NEW_B1["energy_cost_detail"]["assumptions_en"] and len(en) == len(fr) == 3
    old_fr = filled.get("/api/listing", params={"key": "bienici:b2"}, headers=FR).json()["energy_cost_detail"]["assumptions"]
    old_en = filled.get("/api/listing", params={"key": "bienici:b2"}, headers=EN).json()["energy_cost_detail"]["assumptions"]
    assert old_fr == old_en == ["Chauffage collectif compris dans les charges"]
    conn = sqlite3.connect(tmp_path / "appart.db")
    lid, data = conn.execute("SELECT listing_id, data FROM features WHERE json_extract(data, '$.home.energy.assumptions_en') IS NOT NULL").fetchone()
    d = json.loads(data)
    d["home"]["energy"]["assumptions_en"] = d["home"]["energy"]["assumptions_en"][:2]
    conn.execute("UPDATE features SET data = ? WHERE listing_id = ?", (json.dumps(d), lid))
    conn.commit()
    conn.close()
    from dash.app import create_app as _create
    again = TestClient(_create())
    short = again.get("/api/listing", params={"key": "bienici:b1"}, headers=EN).json()["energy_cost_detail"]["assumptions"]
    assert short == fr


def test_adapter_assumptions_cut_and_cap():
    fr = [f"phrase {i} " + "x" * 500 for i in range(15)]
    en = [f"sentence {i} " + "y" * 500 for i in range(15)]
    out = adapter._assumptions(fr, en)
    assert len(out) == 12 and all(isinstance(a, Bi) and len(a) == 400 and len(a.en) == 400 for a in out)
    assert out[0] == fr[0][:400] and out[0].en == en[0][:400]
    plain = adapter._assumptions(fr, None)
    assert len(plain) == 12 and not any(isinstance(a, Bi) for a in plain) and plain[0] == fr[0][:400]


def test_area_texts_come_from_the_band_code():
    f = {"safety": {"commune": "X", "note": "faits enregistrés par la police et la gendarmerie dans la commune, "
                    "moyenne 2023-2025; aucune donnée sous la commune",
                    "composites": {"violence_personnes": {"index": 0.5, "band": 1, "reliable": True,
                                                          "band_label": "parmi les plus calmes de la zone"},
                                   "atteintes_biens": {"index": 1.4, "band": 5, "reliable": True,
                                                       "band_label": "parmi les plus exposées de la zone"}}},
         "neighbourhood": {"within_10min": {"market": 1, "bakeries": 3}, "within_5min": {"bakeries": 1}}}
    area = adapter.adapt({"source": "s", "source_id": "1", "features": f})["area"]
    v, p = area["safety"]["violence"]["label"], area["safety"]["property"]["label"]
    assert v == "parmi les plus calmes de la zone" and v.en == "among the calmest in the area"
    assert p == "parmi les plus exposées de la zone" and p.en == "among the most exposed in the area"
    assert area["safety"]["note"].en.startswith("facts recorded by the police")
    items = {i["key"]: i for i in area["life"]["items"]}
    assert items["market"]["label"] == "marché" and items["market"]["label"].en == "market"
    assert items["bakeries"]["label"].en == "bakeries"
    # a stored text that is not the known one is left as it is
    f["safety"]["composites"]["violence_personnes"]["band_label"] = "autre chose"
    assert adapter.adapt({"source": "s", "source_id": "1", "features": f})["area"]["safety"]["violence"]["label"] == "autre chose"


def test_via_is_french_with_its_english_version():
    j = {"legs": [{"kind": "walk", "min": 6.2}, {"kind": "ride", "mode": "bus", "line": "272"},
                  {"kind": "ride", "mode": "rail", "line": "RER A", "from": "Gare-Nord"}]}
    via = adapter._via(j)
    assert via == "6 min à pied, 272, RER A Gare-Nord" and via.en == "6 min on foot, 272, RER A Gare-Nord"
    assert adapter._via({"legs": [{"kind": "bike", "min": 3}]}).en == "3 min by bike"
    assert adapter._via({"legs": []}) == ""
