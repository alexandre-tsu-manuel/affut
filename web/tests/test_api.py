import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import authkit  # noqa: E402
import fixture  # noqa: E402
from dash import adapter, market  # noqa: E402
from dash.app import create_app  # noqa: E402
from dash.plafonds import Plafonds  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(create_app())


@pytest.fixture
def filled(env):
    fixture.build(env / "appart.db")
    return TestClient(create_app())


# ---- empty / absent database
def test_absent_database_is_an_explicit_empty_state(client):
    d = client.get("/api/listings").json()
    assert d["db"] == {"present": False, "error": None} and d["listings"] == [] and d["count"] == 0
    m = client.get("/api/market").json()
    assert m["days"] == [] and m["n_listings"] == 0


def test_empty_database_gives_no_listing(env):
    from appart.db import connect
    connect(env / "appart.db").close()
    d = TestClient(create_app()).get("/api/listings").json()
    assert d["db"]["present"] is True and d["db"]["error"] is None and d["listings"] == []


def test_unreadable_database_reports_the_error(env):
    (env / "appart.db").write_text("not a database")
    d = TestClient(create_app()).get("/api/listings").json()
    assert d["listings"] == [] and d["db"]["error"]


def test_a_failed_read_keeps_the_last_good_listings(filled, env, monkeypatch):
    from dash import app as app_module
    assert filled.get("/api/listings").json()["count"] == 48
    monkeypatch.setattr(app_module, "CACHE_SECONDS", 0)
    (env / "appart.db").write_text("not a database any more")
    d = filled.get("/api/listings").json()
    assert d["count"] == 48 and d["db"]["error"] is None and d["db"]["stale"]


def test_main_database_is_opened_read_only(filled, env):
    before = (env / "appart.db").stat().st_mtime_ns
    filled.get("/api/listings"); filled.get("/api/market")
    assert (env / "appart.db").stat().st_mtime_ns == before
    from appart.db import connect_readonly
    conn = connect_readonly(env / "appart.db")
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM listings")


# ---- adapter shape
def test_listing_shape(filled):
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    assert len(ls) == 48
    b1 = ls["bienici:b1"]
    assert b1["rent"] == 1450 and b1["parking"] == "yes" and b1["cellar"] is True and b1["bedrooms"] == 2
    ch = b1["paris"]["hubs"]["Châtelet-les-Halles"]
    b1 = {**b1, **{k: v for k, v in filled.get("/api/listing", params={"key": "bienici:b1"}).json().items() if k in ("paris",)}}
    assert b1["paris"]["complete"] is True and ch["walk"]["offpeak"]["station"] == "Valmont-sur-Seine" and ch["walk"]["offpeak"]["line"] == "RER A"
    assert ch["walk"]["offpeak"]["min"]["mid"] == pytest.approx(34.3) and ch["walk"]["offpeak"]["access"] == pytest.approx(7.3) and ch["walk"]["peak"]["min"]["mid"] < 34.3
    assert ch["bike"]["offpeak"]["access_mode"] == "bike" and b1["paris"]["stations"][0]["direct"] == ["Châtelet-les-Halles"]
    assert b1["drive"] == {"mid": 9, "lo": 7.2, "hi": 10.8, "method": "valhalla+road_class", "loc_basis": "exact", "estimate": True}
    assert b1["dup_group"] == ls["inli:i1"]["dup_group"] == "dup-1"
    assert ls["inli:i1"]["capped"]["kind"] == "intermediate" and ls["inli:i1"]["rent_hc"] == 1140
    b2 = ls["bienici:b2"]
    assert b2["loc_precision_m"] == 400 and b2["summer"]["ac"] is True and b2["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["min"]["hi"] > b2["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["min"]["lo"]
    c1 = ls["cdchabitat:c1"]
    assert c1["loc_basis"] == "commune_centroid" and c1["lat"] == pytest.approx(48.9478) and c1["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["min"]["hi"] is None and c1["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["transfer"]["line"] == "Métro 14"


def test_unknown_stays_unknown_never_false(filled):
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    j1 = ls["jinka:j1"]                      # no features computed
    assert j1["parking"] is None and j1["cellar"] is None and j1["paris"] is None and j1["drive"] is None
    assert j1["summer"]["ac"] is None and j1["dpe"] is None and j1["has_features"] is False
    # nothing known: the backend's neutral estimate (never zero), marked as a rule estimate
    assert j1["aesthetic"] == {"score": 0.5, "parquet": None, "renovated_or_recent": None, "basis": "regle"}


def test_neighbourhood_inputs_are_optional_and_read_when_present():
    none = adapter.adapt({"source": "s", "source_id": "1"})["area"]
    assert none["safety"]["violence"] is None and none["life"]["quartier"] is None and none["life"]["items"] == [] and none["supermarket"] is None and none["pharmacy"] is None
    full = adapter.adapt({"source": "s", "source_id": "2", "features": {
        "safety": {"commune": "Valmont-sur-Seine", "note": "moyenne 2023-2025", "composites": {
            "violence_personnes": {"index": 0.667, "reliable": True, "band": 2, "band_label": "plutôt calme pour la zone", "percentile_among_reliable": 33.1},
            "atteintes_biens": {"index": 1.3, "reliable": False, "band": 5, "band_label": "parmi les plus exposées de la zone"}},
            "rates": {"violences_sexuelles": {"rate_3y": 1.26, "estimated": False, "ratio_idf": 0.71, "percentile_scope": 38.7}}},
        "qpv_context": {"value": "near", "nearest": {"code": "Q1", "name": "Plateau"}, "distance_m": 220},
        "shops": {"supermarket": {"name": "Intermarché", "class": "supermarche", "source": "bpe", "walk_min": 14.4, "walk_min_max": 16.0}, "superette": None,
                  "pharmacy": {"name": "Pharmacie de la Place", "class": "pharmacie", "source": "osm", "walk_min": 4.3}},
        "neighbourhood": {"vie_quartier": 0.28, "within_10min": {"bakeries": 1, "restaurants_cafes_bars": 0, "parks_gardens": 2, "market": 1}, "within_5min": {"bakeries": 1},
                          "nearest_park": {"name": "Parc Youri Gagarine", "walk_min": 6.2}},
        "town": {"vie_commune": 0.541}}})["area"]
    assert full["safety"]["violence"] == {"ratio": 0.667, "band": 2, "label": "plutôt calme pour la zone", "reliable": True, "percentile": 33.1}
    assert full["safety"]["property"]["reliable"] is False and full["safety"]["sexual"]["rate"] == 1.26 and full["safety"]["qpv"] == {"value": "near", "name": "Plateau", "distance_m": 220}
    assert full["life"]["quartier"] == 0.28 and full["life"]["commune"] == 0.541 and full["life"]["park"] == {"name": "Parc Youri Gagarine", "walk_min": 6.2}
    assert [(i["label"], i["n10"], i["n5"]) for i in full["life"]["items"]] == [("boulangeries", 1, 1), ("marché", 1, None), ("parcs et jardins", 2, None)]
    assert full["supermarket"]["walk_min"] == 14.4 and full["supermarket"]["unverified"] is True and full["superette"] is None and full["pharmacy"]["unverified"] is False
    assert adapter.adapt({"source": "s", "source_id": "3", "features": {"qpv_context": {"value": "no"}}})["area"]["safety"]["qpv"] is None


def test_list_is_slim_and_the_full_listing_is_served_on_demand(filled):
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    b1 = ls["bienici:b1"]
    assert b1["slim"] is True and "description" not in b1 and "price_history" not in b1 and "evidence" not in b1 and b1["code"]
    assert b1["rent"] == 1450 and b1["paris"]["hubs"]["Châtelet-les-Halles"]["walk"]["offpeak"]["station"] == "Valmont-sur-Seine"
    assert set(b1["paris"]["hubs"]["La Défense"]["walk"]["offpeak"]) == {"min"}                  # other destinations: minutes only
    full = filled.get("/api/listing", params={"key": "bienici:b1"}).json()
    assert "<script>" in full["description"] and full["price_history"] and full["code"] == b1["code"] and "slim" not in full
    assert full["paris"]["hubs"]["La Défense"]["walk"]["offpeak"]["station"] and full["paris"]["stations"]
    assert filled.get("/api/listing", params={"key": "nope:1"}).status_code == 404
    assert "bienici:b3" in filled.get("/api/search", params={"q": "lumineux poissy"}).json()["keys"]          # descriptions are searched server-side
    assert "bienici:b3" in filled.get("/api/search", params={"q": "lumineux poissy"}).json()["words"]["lumineux"]       # and per word (static/js/search.js)
    assert filled.get("/api/search", params={"q": "zzzz"}).json()["keys"] == [] and filled.get("/api/search").json()["keys"] == []


# (the size budget of the list, and everything about its lean shape: tests/test_lean.py)


def test_aesthetic_estimate_floor_and_basis_reach_the_page():
    """Backend features.look: every listing has an aesthetic estimate; the page gets it as the note, with a short
    `basis` when it is not a note of interior photos, and the floor of the living areas (parquet = wood-look floor)."""
    base = {"source": "s", "source_id": "1"}
    # a laminate floor seen on interior photos: counts like a parquet, no basis key (the list payload stays small)
    a = adapter.adapt({**base, "aesthetic": 0.7, "parquet": "yes", "wood_floor": True, "floor_type": "stratifie", "aesthetic_basis": "photos_interieur",
                       "aesthetic_estimate": {"score": 0.7, "basis": "photos_interieur", "confidence": 0.6, "note": "x"}})
    assert a["aesthetic"] == {"score": 0.7, "parquet": "yes", "renovated_or_recent": None, "floor": "stratifie"}
    assert adapter.slim(a)["aesthetic"] == {"score": 0.7, "parquet": "yes", "renovated_or_recent": None}     # list: the kind of wood-look floor stays in the detail
    # the model's estimate from the text, tiles
    a = adapter.adapt({**base, "aesthetic": 0.82, "parquet": "no", "wood_floor": False, "floor_type": "carrelage",
                       "aesthetic_estimate": {"score": 0.82, "basis": "texte", "confidence": 0.4, "note": "x"}})
    assert a["aesthetic"] == {"score": 0.82, "parquet": "no", "renovated_or_recent": None, "basis": "texte", "floor": "carrelage"}
    assert adapter.adapt({**base, "aesthetic": 0.6, "aesthetic_estimate": {"score": 0.6, "basis": "photos_partielles"}})["aesthetic"]["basis"] == "partiel"
    # not enriched (or a sheet without a score): the backend rule is the note, marked "regle"; unknown floor: no key
    a = adapter.adapt({**base, "aesthetic": None, "parquet": None, "wood_floor": None, "floor_type": None,
                       "aesthetic_estimate": {"score": 0.75, "basis": "regle", "confidence": 0.4, "note": "x"}})
    assert a["aesthetic"] == {"score": 0.75, "parquet": None, "renovated_or_recent": None, "basis": "regle"}
    assert adapter.slim(a)["aesthetic"] == a["aesthetic"]
    # a lot of a new-build programme: the note of the residence replaces the lot's own, with the number of lots
    a = adapter.adapt({**base, "aesthetic": 0.8, "parquet": "no", "wood_floor": False, "floor_type": "carrelage", "floor_note": "Résidence : carrelage dans le séjour, parquet dans les chambres",
                       "aesthetic_estimate": {"score": 0.72, "basis": "programme", "confidence": 0.6, "note": "Esthétique de la résidence (3 lots), d'après les photos de 2 autres lots de la résidence."},
                       "programme": {"id": "prg-44", "lots": 3, "photo_lots": 2, "own": {"score": 0.8, "basis": "photos_partielles"}, "deviates": False},
                       "ai": {"summary_fr": "x", "aesthetic": {"score": 0.8, "justification": "Estimation sans photo intérieure : neuf, DPE A."}}})
    assert a["aesthetic"] == {"score": 0.72, "parquet": "no", "renovated_or_recent": None, "basis": "programme", "floor": "carrelage", "lots": 3}
    assert adapter.slim(a)["aesthetic"] == a["aesthetic"] and a["floor_note"].startswith("Résidence : carrelage")
    assert a["ai"]["aesthetic_note"] == ("Esthétique de la résidence (3 lots), d'après les photos de 2 autres lots de la résidence. Cette annonce seule : 80 %. "
                                         "Estimation sans photo intérieure : neuf, DPE A.")
    # a lot that deviates on its own interior photos keeps its note; the reason is in the note
    a = adapter.adapt({**base, "aesthetic": 0.4, "aesthetic_estimate": {"score": 0.4, "basis": "photos_interieur", "note": "Les photos de ce lot montrent un niveau différent du reste de la résidence (40 % contre 71 % pour 4 lots) : sa propre note est gardée."},
                       "programme": {"id": "prg-1", "lots": 4, "own": {"score": 0.4, "basis": "photos_interieur"}, "deviates": True}, "ai": {"summary_fr": "x", "aesthetic": {"score": 0.4, "justification": "Brut."}}})
    assert a["aesthetic"] == {"score": 0.4, "parquet": None, "renovated_or_recent": None} and a["ai"]["aesthetic_note"].startswith("Les photos de ce lot montrent un niveau différent")
    # a backend without the estimate: as before
    assert adapter.adapt(base)["aesthetic"] == {"score": None, "parquet": None, "renovated_or_recent": None}


def test_optional_enrichment_fields_are_read_when_present():
    base = {"source": "s", "source_id": "1", "features": {"enrichment": {"aesthetic": 0.8, "parquet": "yes"}, "text": {"renovated_or_recent": {"value": False}}}}
    assert adapter.adapt(base)["aesthetic"] == {"score": 0.8, "parquet": "yes", "renovated_or_recent": "no"}
    assert adapter.adapt(base)["ai"] is None
    # documented shape (SCHEMA.md): top-level shortcuts + the `ai` sheet
    doc = {"source": "s", "source_id": "2", "aesthetic": 0.65, "parquet": "unknown", "renovated_or_recent": "yes",
           "ai": {"summary_fr": "Grand T4 clair. Proche du RER.", "flooring": {"value": "mixed", "confidence": 0.8, "evidence": "photo 1"},
                  "aesthetic": {"score": 0.65, "confidence": 0.7, "justification": "Séjour lumineux, cuisine datée."},
                  "red_flags": [{"flag": "cuisine à aménager", "evidence": "cuisine séparée à aménager"}], "questions_for_visit": ["Le parking est-il inclus ?"],
                  "living_room": {"value": "unknown"}}}
    a = adapter.adapt(doc)
    assert a["aesthetic"] == {"score": 0.65, "parquet": None, "renovated_or_recent": "yes"}
    assert a["ai"]["summary"].startswith("Grand T4") and a["ai"]["flooring"] == "mixed" and a["ai"]["living_room"] is None
    assert a["ai"]["questions"] == ["Le parking est-il inclus ?"] and a["ai"]["red_flags"][0]["flag"] == "cuisine à aménager"
    assert a["ai"]["aesthetic_note"] == "Séjour lumineux, cuisine datée."


# ---- rent caps
LOCAL_ZONES = {"zones": [{"name": "Valmont-sur-Seine", "insee": "78991", "dep": "78", "zone": "A"},
                         {"name": "Bois-Clairet", "insee": "78992", "dep": "78", "zone": "A bis"},
                         {"name": "Paris", "insee": "75056", "dep": "75", "zone": "B1"}]}   # replaces the pack's row


def test_rent_cap_examples_from_the_pack_and_local_zones(tmp_path):
    from dash import plafonds
    pack = Plafonds()
    assert pack.parsed and pack.caps == {"A bis": 19.71, "A": 14.64, "B1": 11.80}
    assert pack.cap(80, "75056", None)["zone"] == "A bis" and pack.cap(80, None, "LYON")["zone"] == "A"
    assert pack.cap(80, "78991", None) is None                        # the pack holds no household's communes
    (tmp_path / "rent_caps.json").write_text(json.dumps(LOCAL_ZONES), encoding="utf-8")
    p = Plafonds(plafonds.PACK_FILE, (tmp_path / "rent_caps.json",))
    assert p.cap(80, "78991", None) == {"zone": "A", "year": "2026", "coef": 0.94, "cap_m2": 13.76, "max_hc": 1100.80}
    assert p.cap(80, None, "BOIS CLAIRET")["max_hc"] == 1482.40 and p.cap(75, "78991", None)["max_hc"] == 1043.25
    assert p.cap(10, "78991", None)["coef"] == 1.2                    # coefficient capped at 1.2
    assert p.cap(80, None, "Ailleurs") is None and p.cap(None, "78991", None) is None
    assert p.cap(80, "75056", None)["zone"] == "B1"                   # a local row wins
    # a former installation's markdown table is still read for its zones
    (tmp_path / "regles_plafonds.md").write_text("| Commune | Code INSEE | Dép. | Zone |\n|---|---|---|---|\n"
                                                 "| Bois-Clairet | 78992 | 78 | A bis |\n", encoding="utf-8")
    old = Plafonds(plafonds.PACK_FILE, (tmp_path / "regles_plafonds.md",))
    assert old.cap(85, "78992", None)["max_hc"] == 1541.05
    assert Plafonds(None).cap(80, "75056", None) is None              # pack "fr" off: no cap at all


def test_cap_is_attached_to_listings(filled, tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "rent_caps.json").write_text(json.dumps(LOCAL_ZONES), encoding="utf-8")
    monkeypatch.setenv("AFFUT_DATA_DIR", str(data))                  # paths.data_dir, through deploy
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    assert ls["inli:i1"]["cap"]["zone"] == "A" and ls["inli:i1"]["cap"]["max_hc"] == 1100.80
    assert ls["bienici:b2"]["cap"]["zone"] == "A bis"


def test_data_dir_comes_from_affut_toml(tmp_path, monkeypatch):
    from appart import deploy
    for k in ("AFFUT_DATA_DIR", "APPART_DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "affut.toml").write_text('[paths]\ndata_dir = "ref"\n', encoding="utf-8")
    monkeypatch.setenv("AFFUT_CONFIG", str(tmp_path / "affut.toml"))
    deploy.reset()
    assert adapter.data_dir() == tmp_path / "ref"
    monkeypatch.setenv("APPART_DATA_DIR", str(tmp_path / "old"))     # the former variable still overrides
    assert adapter.data_dir() == tmp_path / "old"
    monkeypatch.setenv("AFFUT_DATA_DIR", str(tmp_path / "new"))
    assert adapter.data_dir() == tmp_path / "new"


# ---- settings and user state persist in dashboard.db
def test_settings_roundtrip_and_persistence(client, env):
    assert client.get("/api/settings").json() == {"settings": None, "updated_at": None}
    s = {"weights": {"drive": 33}, "cuts": {"drive": {"on": True, "max": 45}}}
    assert client.put("/api/settings", json={"settings": s}).status_code == 200
    assert TestClient(create_app()).get("/api/settings").json()["settings"] == s          # a new app instance
    assert client.put("/api/settings", json={"settings": "x"}).status_code == 422
    assert (env / "dashboard.db").exists() and not (env / "appart.db").exists()


def test_user_state_roundtrip_and_persistence(client):
    body = {"source": "bienici", "source_id": "ag/123:é", "status": "visite_prevue", "notes": "Rappeler <b>lundi</b>", "favourite": True}
    assert client.put("/api/state", json=body).status_code == 200
    st = TestClient(create_app()).get("/api/state").json()
    got = st["states"]["bienici:ag/123:é"]
    assert got["status"] == "visite_prevue" and got["notes"] == "Rappeler <b>lundi</b>" and got["favourite"] is True
    assert "ecarte" in st["statuses"] and len(st["statuses"]) == 7
    body["status"] = "ecarte"; client.put("/api/state", json=body)
    assert client.get("/api/state").json()["states"]["bienici:ag/123:é"]["status"] == "ecarte"
    assert client.put("/api/state", json={**body, "status": "nimporte"}).status_code == 422


def test_user_state_survives_a_rebuild_of_the_main_database(filled, env):
    filled.put("/api/state", json={"source": "bienici", "source_id": "b1", "status": "contacte", "notes": "", "favourite": False})
    fixture.build(env / "appart.db")
    assert TestClient(create_app()).get("/api/state").json()["states"]["bienici:b1"]["status"] == "contacte"


# ---- duplicate publications: one flat, several listings
def test_duplicate_group_names_the_cheapest_publication_as_primary(filled):
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    b1, i1 = ls["bienici:b1"], ls["inli:i1"]
    assert b1["rent"] == 1450 and i1["rent"] == 1490
    assert b1["dup"] == {"kind": "same", "primary": True, "n": 2, "basis": None, "n_photos": None, "desc_sim": None}
    assert i1["dup"]["primary"] is False and i1["dup_group"] == b1["dup_group"] and "floor" in b1
    assert ls["bienici:b2"]["dup"] is None
    full = filled.get("/api/listing", params={"key": "inli:i1"}).json()
    assert full["dup"] == i1["dup"] and full["url"] == "https://example.org/inli/i1"


def test_duplicate_group_evidence_comes_from_the_backend_tables(env):
    fixture.build(env / "appart.db")
    conn = sqlite3.connect(env / "appart.db")
    ids = dict(conn.execute("SELECT source_id, id FROM listings WHERE source_id IN ('b1', 'i1')").fetchall())
    conn.execute("UPDATE listings SET rent_cc=1400 WHERE source_id='i1'")            # the in'li copy becomes the cheapest
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (1, 'same', 2, 'x', 'x')")
    conn.executemany("INSERT INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, updated_at) VALUES (?, 1, ?, 'photos', 4, 0.91, 'x')",
                     [(ids["b1"], ids["i1"]), (ids["i1"], ids["b1"])])
    conn.commit(); conn.close()
    ls = {l["key"]: l for l in TestClient(create_app()).get("/api/listings").json()["listings"]}
    assert ls["inli:i1"]["dup"] == {"kind": "same", "primary": True, "n": 2, "basis": "photos", "n_photos": 4, "desc_sim": 0.91}
    assert ls["bienici:b1"]["dup"]["primary"] is False


def merged_gallery_fixture(db, base="https://img.example.org/"):
    """b1 (bienici, primary) and i1 (in'li) are one flat: i1 has a larger copy of b1's first photo, one photo of its own,
    and a copy of b1's second one. Photo fingerprints as the backend's dedup step stores them (`photo_gallery`)."""
    conn = sqlite3.connect(db)
    ids = dict(conn.execute("SELECT source_id, id FROM listings WHERE source_id IN ('b1', 'i1')").fetchall())
    own = {"b1": ["b-sejour.jpg", "b-cuisine.jpg", "b-plan.jpg"], "i1": ["i-sejour.jpg", "i-chambre.jpg", "i-cuisine.jpg"]}
    for sid, names in own.items():
        conn.execute("UPDATE listings SET photos=? WHERE source_id=?", (json.dumps([base + n for n in names]), sid))
    fp = {"b-sejour.jpg": ("00ff00ff00ff00ff", 800, 600), "i-sejour.jpg": ("00ff00ff00ff00fe", 1600, 1200),      # 1 bit apart: one picture
          "b-cuisine.jpg": ("123456789abcdef0", 1600, 1200), "i-cuisine.jpg": ("123456789abcdef0", 800, 600),
          "b-plan.jpg": ("fedcba9876543210", 1000, 1000), "i-chambre.jpg": ("0f0f0f0f33333333", 1600, 1200)}
    conn.execute("INSERT OR IGNORE INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (1, 'same', 2, 'x', 'x')")
    conn.executemany("INSERT OR IGNORE INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, updated_at, flat_id) VALUES (?, 1, ?, 'photos', 2, 0.91, 'x', ?)",
                     [(ids["b1"], ids["i1"], min(ids.values())), (ids["i1"], ids["b1"], min(ids.values()))])
    conn.executemany("INSERT INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at) VALUES (?,?,'ok',?,?,?,?,?,0,'x')",
                     [(ids[sid], base + n, fp[n][0], fp[n][0], fp[n][1], fp[n][2], fp[n][1] * 100) for sid, names in own.items() for n in names])
    conn.commit(); conn.close()
    return base


def test_merged_gallery_of_a_flat_published_twice(env):
    """The card's photos are the union of the publications' photos without the copies (best copy kept); each
    publication keeps its own `photos`; the list carries the first merged photos with the primary publication only."""
    fixture.build(env / "appart.db")
    u = merged_gallery_fixture(env / "appart.db")
    c = TestClient(create_app())
    ls = {l["key"]: l for l in c.get("/api/listings").json()["listings"]}
    b1, i1 = ls["bienici:b1"], ls["inli:i1"]
    assert b1["dup"]["primary"] is True
    # the primary's order; the in'li copy of the living room is larger and replaces it; the bedroom follows the photo it followed
    union = [u + "i-sejour.jpg", u + "i-chambre.jpg", u + "b-cuisine.jpg", u + "b-plan.jpg"]
    # the list: only the size of the merged gallery, with the primary publication (the photos come with the full listing)
    assert b1["photo_count_merged"] == 4 and b1["photo_count"] == 3 and "photos_merged" not in b1 and "photos_sources" not in b1
    fb = c.get("/api/listing", params={"key": "bienici:b1"}).json()
    assert fb["photos_merged"] == union and fb["photos_pubs"] == ["bienici:b1", "inli:i1"] and fb["photos_sources"] == [[0, 1], [1], [0, 1], [0]]
    assert fb["photos_unverified"] == [] and fb["photos_own_at"] == [0, 2, 3] and fb["photo_count_merged"] == 4
    assert fb["photo_count_main"] == 4 and fb["photo_count_hidden"] == 0 and "photo_count_main" not in b1          # nothing unverified: one count
    assert b1["photos"] == [u + n for n in ("b-sejour.jpg", "b-cuisine.jpg", "b-plan.jpg")]           # own gallery untouched
    assert "photos_merged" not in i1 and "photo_count_merged" not in i1                                # in the list: with the primary only
    assert i1["photos"] == [u + n for n in ("i-sejour.jpg", "i-chambre.jpg", "i-cuisine.jpg")]
    full = c.get("/api/listing", params={"key": "inli:i1"}).json()                                     # the detail: every publication has it whole
    assert full["photos_merged"] == union and full["photos_sources"] == fb["photos_sources"] and full["photos"] == i1["photos"]
    assert full["photos_pubs"] == ["bienici:b1", "inli:i1"] and full["photo_count_merged"] == 4 and full["photos_own_at"] == [0, 1, 2]
    alone = ls["bienici:b2"]
    assert "photos_merged" not in alone and c.get("/api/listing", params={"key": "bienici:b2"}).json()["photos_merged"] is None
    # a photo not looked at yet (no fingerprint row): no merged gallery, the card shows the publication's own photos as before
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("DELETE FROM photo_gallery WHERE url LIKE '%i-chambre.jpg'")
    conn.commit(); conn.close()
    again = {l["key"]: l for l in TestClient(create_app()).get("/api/listings").json()["listings"]}["bienici:b1"]
    assert "photos_merged" not in again and "photo_count_merged" not in again and again["photos"] == b1["photos"]
    # a photo the server may never look at (a SeLoger picture, block-listed host): kept, and said "not compared"
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("UPDATE listings SET photos=? WHERE source_id='i1'", (json.dumps([u + "i-sejour.jpg", "https://mms.seloger.com/x/chambre.jpg", u + "i-cuisine.jpg"]),))
    conn.commit(); conn.close()
    loose = TestClient(create_app()).get("/api/listing", params={"key": "bienici:b1"}).json()
    # ... after every compared photo, counted apart; collapsed (shown on request) since 3 compared photos >= 1 of that publication
    assert loose["photos_merged"][3] == "https://mms.seloger.com/x/chambre.jpg" and loose["photos_unverified"] == [3] and loose["photo_count_merged"] == 4
    assert loose["photo_count_main"] == 3 and loose["photo_count_hidden"] == 1
    row = {l["key"]: l for l in TestClient(create_app()).get("/api/listings").json()["listings"]}["bienici:b1"]
    assert (row["photo_count_merged"], row["photo_count_main"], row["photo_count_hidden"]) == (4, 3, 1) and "photos_merged" not in row


def test_floor_plan_first_named_in_the_detail_and_one_boolean_in_the_list(env):
    """Backend "Photo kinds": the dwelling's plan is the first photo (so the card's cover); the detail says what each
    photo is, the list only carries `plan: true` (size budget)."""
    fixture.build(env / "appart.db")
    u = merged_gallery_fixture(env / "appart.db")
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("UPDATE photo_gallery SET kind='plan', kind_by='rule', kind_version=3 WHERE url LIKE '%b-plan.jpg'")
    conn.execute("UPDATE photo_gallery SET kind='photo', kind_by='rule', kind_version=3 WHERE url NOT LIKE '%b-plan.jpg'")
    conn.commit(); conn.close()
    c = TestClient(create_app())
    ls = {l["key"]: l for l in c.get("/api/listings").json()["listings"]}
    b1, i1, b2 = ls["bienici:b1"], ls["inli:i1"], ls["bienici:b2"]
    assert b1["photos"][0] == u + "b-plan.jpg" and b1["plan"] is True                  # the cover is the plan
    assert i1["plan"] is True and i1["photos"][0] == u + "i-sejour.jpg"                # the FLAT's gallery opens on it (the other publication's plan)
    assert "plan" not in b2 and not any("photos_kinds" in l or "photos_merged_kinds" in l for l in ls.values())
    fb = c.get("/api/listing", params={"key": "bienici:b1"}).json()
    assert fb["photos_kinds"] == ["plan", None, None] and fb["photos_merged"][0] == u + "b-plan.jpg"
    assert fb["photos_merged_kinds"] == ["plan", None, None, None] and fb["plan"] is True
    fi = c.get("/api/listing", params={"key": "inli:i1"}).json()
    assert fi["photos_kinds"] is None and fi["photos_merged_kinds"] == fb["photos_merged_kinds"]
    full = c.get("/api/listing", params={"key": "bienici:b2"}).json()
    assert full["photos_kinds"] is None and full["plan"] is False
    # kinds follow the photos the page keeps (an address it refuses is dropped with its kind)
    assert adapter._kinds(["javascript:x", u + "a.jpg", u + "b.jpg"], ["logo", "plan_3d"]) == ["plan_3d", None]
    # the list drops the reason of "whole flat" (only shown with "chambre en colocation")
    whole = adapter.adapt({"source": "x", "source_id": "1", "room_only": False, "room_only_reason": "Appartement entier de 5 pièces"})
    room = adapter.adapt({"source": "x", "source_id": "2", "room_only": True, "room_only_reason": "chambre de 12 m²"})
    assert whole["room_only_reason"] and adapter.slim(whole)["room_only_reason"] is None and adapter.slim(room)["room_only_reason"] == "chambre de 12 m²"


def test_favourite_status_and_short_link_of_a_non_primary_publication_are_kept(filled):
    """User state is keyed by publication (source + source_id): a star, a status or a short link set on the dearer
    copy stays, and the page (store.js: stateOf, byCode) shows it on the flat's single card."""
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    i1 = ls["inli:i1"]
    assert i1["dup"]["primary"] is False and i1["code"] != ls["bienici:b1"]["code"]
    assert filled.put("/api/favourite", json={"profile": "p1", "source": "inli", "source_id": "i1", "on": True}).status_code == 200
    assert filled.put("/api/state", json={"source": "inli", "source_id": "i1", "status": "visite_prevue"}).status_code == 200
    st = filled.get("/api/state").json()["states"]
    assert st["inli:i1"]["favs"] == ["p1"] and st["inli:i1"]["status"] == "visite_prevue" and "bienici:b1" not in st
    r = filled.get(f"/a/{i1['code']}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"../#a:{i1['code']}"


# ---- market statistics
def test_market_series(filled):
    m = filled.get("/api/market").json()           # 48 listings, two of them one flat (dup-1): 47 flats
    assert m["n_listings"] == 47 and m["n_removed"] == sum(d["removed"] for d in m["days"]) > 0
    # every flat is either new or initial stock, never both; the stock found on the first day is not a flow
    assert sum(d["new"] + d["stock"] for d in m["days"]) == 47 == m["n_new"] + m["n_initial"] and m["days"][0]["stock"] > 0 and m["days"][0]["new"] == 0
    assert m["days"][-1]["online"] == 47 - m["n_removed"]


def test_market_statistics_ignore_a_listing_set_aside_as_out_of_scope(env):
    """A listing the backend set aside as outside the collection scope (`status` removed, `removal_evidence`
    out_of_scope) is still online: neither a removal nor an observation of the market, and not in the list."""
    import sqlite3
    fixture.build(env / "appart.db")
    get = lambda path: TestClient(create_app()).get(path).json()
    m0, l0 = get("/api/market"), get("/api/listings")
    one = next(l for l in l0["listings"] if l["status"] == "active" and not l.get("dup_group"))
    source, sid = one["key"].split(":", 1)
    src0 = next(s for s in l0["sources"] if s["source"] == source)["counts"]

    def mark(evidence):
        db = sqlite3.connect(env / "appart.db")
        db.execute("UPDATE listings SET status='removed', removed_at=?, missing_since=?, removal_evidence=? WHERE source=? AND source_id=?",
                   (fixture.iso(fixture.NOW), fixture.iso(fixture.NOW), evidence, source, sid))
        db.commit(); db.close()
    total = lambda m, k: sum(e[k] for e in m["events"])
    mark("out_of_scope")
    m1, l1 = get("/api/market"), get("/api/listings")
    assert one["key"] not in {l["key"] for l in l1["listings"]} and l1["count"] == l0["count"] - 1
    assert m1["n_removed"] == m0["n_removed"] and total(m1, "removed") == total(m0, "removed")
    assert sum(d["removed"] for d in m1["days"]) == sum(d["removed"] for d in m0["days"])
    assert m1["n_listings"] == m0["n_listings"] - 1 and m1["n_active"] == m0["n_active"] - 1      # as if never tracked
    assert total(m1, "new") + total(m1, "initial") == total(m0, "new") + total(m0, "initial") - 1
    assert [o["removed"] for o in m1["survival"].values() if isinstance(o, dict) and "removed" in o] == \
           [o["removed"] for o in m0["survival"].values() if isinstance(o, dict) and "removed" in o]
    src1 = next(s for s in l1["sources"] if s["source"] == source)["counts"]
    assert src1 == {**src0, "active": src0["active"] - 1}                    # not counted as removed per source either
    # the same row closed by a real evidence of absence IS a removal: the test would see an exclusion that is too wide
    mark("absent_2_walks")
    m2 = get("/api/market")
    assert m2["n_removed"] == m0["n_removed"] + 1 and total(m2, "removed") == total(m0, "removed") + 1 and m2["n_listings"] == m0["n_listings"]


def test_market_counts_a_flat_once_and_removes_it_with_its_last_publication():
    from datetime import date
    pub = lambda key, first, status="active", removed=None, group="dup-7": {
        "key": key, "dup_group": group, "first_seen": first, "status": status, "removed_at": removed}
    ls = [pub("a:1", "2026-11-01T08:00:00Z", "removed", "2026-11-02T08:00:00Z"),      # first publication, withdrawn
          pub("b:1", "2026-11-03T08:00:00Z"),                                       # published again, dearer: still online
          pub("c:1", "2026-11-01T08:00:00Z", group=None)]
    m = market.stats(ls, today=date(2026, 11, 4))
    assert m["n_listings"] == 2 and m["n_removed"] == 0 and m["n_active"] == 2
    assert [(d["online"], d["new"] + d["stock"], d["removed"]) for d in m["days"]] == [(2, 2, 0), (2, 0, 0), (2, 0, 0), (2, 0, 0)]
    ls[1].update(status="removed", removed_at="2026-11-04T07:00:00Z")               # the last publication goes: the flat goes
    m = market.stats(ls, today=date(2026, 11, 4))
    assert m["n_removed"] == 1 and [(d["online"], d["removed"]) for d in m["days"]] == [(2, 0), (2, 0), (2, 0), (1, 1)]


def test_market_counts_missing_as_online():
    ls = [{"first_seen": "2026-11-01T08:00:00Z", "status": "missing", "removed_at": None},
          {"first_seen": "2026-11-01T08:00:00Z", "status": "removed", "removed_at": "2026-11-03T08:00:00Z"},
          {"first_seen": "2026-11-02T23:30:00Z", "status": "active", "removed_at": None}]       # 3 Nov in Paris time
    from datetime import date
    m = market.stats(ls, today=date(2026, 11, 4))
    assert [(d["day"], d["online"], d["new"] + d["stock"], d["removed"]) for d in m["days"]] == [
        ("2026-11-01", 2, 2, 0), ("2026-11-02", 2, 0, 0), ("2026-11-03", 2, 1, 1), ("2026-11-04", 2, 0, 0)]
    assert m["n_missing"] == 1 and m["history_days"] == 3


# ---- travel-time zones
def test_geo_layers(client, tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_GEO_DIR", str(tmp_path / "nowhere"))
    assert client.get("/api/geo/drive").json() == {"available": False, "geojson": None, "reason": "FileNotFoundError"}
    (tmp_path / "geo").mkdir()
    fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"rush_min": 10}, "geometry": {"type": "Polygon", "coordinates": [[[2, 48], [2.1, 48], [2.1, 48.1], [2, 48]]]}}]}
    (tmp_path / "geo" / "iso_drive.geojson").write_text(json.dumps(fc))
    monkeypatch.setenv("APPART_GEO_DIR", str(tmp_path / "geo"))
    d = client.get("/api/geo/drive").json()
    assert d["available"] is True and d["geojson"]["features"][0]["properties"]["rush_min"] == 10
    assert client.get("/api/geo/walk").json()["available"] is False
    assert client.get("/api/geo/other").status_code == 404


def test_reference(client, tmp_path, monkeypatch):
    """`workplace` is the household's primary drive destination (§6.3), `destinations` all of them."""
    sys.path.insert(0, str(adapter.ROOT / "scripts"))
    import make_demo_data                                              # the demo reference: fictional workplace, stations

    ref = make_demo_data.build_reference(tmp_path)
    monkeypatch.setattr(adapter, "DATA_DIR", tmp_path / "data")
    r = client.get("/api/reference").json()
    assert r["workplace"] == {"lat": 48.85, "lon": 2.35, "label": "Travail"}           # authkit's seed, not workplace.json
    assert [(d["id"], d["mode"]) for d in r["destinations"]] == [("drive", "drive"), ("paris", "transit")]
    with_lines = [s for s in ref["stations"] if any(x.get("line") for x in s.get("lines", []))]
    assert len(r["stations"]) == len(with_lines) > 50 and all(s["id"] and s["lines"] for s in r["stations"])
    zoned = [s for s in r["stations"] if s["walk_zone"]]
    assert 5 < len(zoned) < len(r["stations"]) and all({"RER A", "Transilien J"} & set(s["lines"]) for s in zoned)


def test_reference_without_household_reads_the_former_workplace(client, tmp_path, monkeypatch, authkit):
    """A former installation not migrated (no [household], no destination): data/workplace.json, §6.5 fallback."""
    sys.path.insert(0, str(adapter.ROOT / "scripts"))
    import make_demo_data

    make_demo_data.build_reference(tmp_path)
    monkeypatch.setattr(adapter, "DATA_DIR", tmp_path / "data")
    authkit.configure(seed="")
    r = client.get("/api/reference").json()
    assert r["workplace"]["lat"] == pytest.approx(make_demo_data.WORKPLACE["lat"])
    assert [d["id"] for d in r["destinations"]] == ["drive"]


# ---- relative URLs: the same app under /appart/ (prefix stripped, as nginx will do)
ABSOLUTE = re.compile(r"""(?:href|src|action)\s*=\s*["']/(?!/)|fetch\(\s*["'`]/|api\(\s*["'`]/|url\(\s*["']?/(?!/)|from\s+["']/|import\(\s*["']/""")


def test_no_absolute_url_in_the_page():
    files = [p for p in (WEB / "static").rglob("*") if p.suffix in (".html", ".js", ".css", ".webmanifest", ".json")]
    assert len(files) >= 10
    for p in files:
        assert not ABSOLUTE.search(p.read_text(encoding="utf-8")), f"absolute URL in {p}"


@pytest.mark.parametrize("prefix", ["", "/appart"])
def test_works_at_root_and_behind_a_prefix(filled, prefix):
    outer = Starlette(routes=[Mount(prefix, app=create_app())]) if prefix else create_app()
    c = TestClient(outer)
    page = c.get(prefix + "/")
    assert page.status_code == 200 and 'src="static/js/app.js"' in page.text
    for rel in re.findall(r'(?:href|src)="((?!https?:)[^"#]+)"', page.text):
        assert not rel.startswith("/")
        assert c.get(f"{prefix}/{rel}").status_code == 200, rel
    assert c.get(prefix + "/static/js/scoring.js").headers["content-type"].startswith(("text/javascript", "application/javascript"))
    assert c.get(prefix + "/api/listings").json()["count"] == 48
    assert c.put(prefix + "/api/state", json={"source": "a", "source_id": "1"}).status_code == 200
    brand = c.get(prefix + "/marque/")
    assert brand.status_code == 200 and "Affût" in brand.text
    assert not re.search(r'(?:href|src)="/(?!/)', brand.text)                      # the showcase is self-contained
    r = c.get(prefix + "/marque", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "marque/"       # relative redirect keeps the prefix
    man = c.get(prefix + "/static/manifest.webmanifest")
    assert man.headers["content-type"].startswith("application/manifest+json") and man.json()["name"] == "Affût"
    for icon in man.json()["icons"]:
        assert not icon["src"].startswith("/") and c.get(f"{prefix}/static/{icon['src']}").status_code == 200
    assert c.get(prefix + "/static/brand/logo.js").status_code == 200 and c.get(prefix + "/static/brand/tokens.css").status_code == 200
    if prefix:
        assert c.get("/api/listings").status_code == 404


# ---- profiles: identity is a selection, not an authentication
def test_profiles_default_rename_and_login_hint(client):
    p = client.get("/api/profiles").json()
    assert p["profiles"] == [{"id": "p1", "name": "Membre 1"}, {"id": "p2", "name": "Membre 2"}] and p["login"] is None and p["suggested"] == "p1"
    assert client.get("/api/profiles", params={"profile": "p2"}).json()["suggested"] == "p2"      # the member of the session
    import base64
    hdr = {"Authorization": "Basic " + base64.b64encode(b"user:secret").decode()}
    assert client.get("/api/profiles", headers=hdr).status_code == 401                            # the basic access is for api/capture only
    assert client.put("/api/profiles/p2", json={"name": " Sam "}).json() == {"id": "p2", "name": "Sam"}
    assert TestClient(create_app()).get("/api/profiles").json()["profiles"][1]["name"] == "Sam"
    assert client.put("/api/profiles/p3", json={"name": "X"}).status_code == 422
    assert client.put("/api/profiles/p1", json={"name": ""}).status_code == 422


def test_favourites_are_per_profile_and_status_is_shared(client):
    k = {"source": "bienici", "source_id": "b1"}
    assert client.put("/api/favourite", json={**k, "profile": "p1", "on": True}).status_code == 200
    client.put("/api/state", json={**k, "status": "visite"})
    s = TestClient(create_app()).get("/api/state").json()["states"]["bienici:b1"]
    assert s["favs"] == ["p1"] and "p1" in s["fav_at"] and s["status"] == "visite"
    client.put("/api/favourite", json={**k, "profile": "p2", "on": True})
    client.put("/api/favourite", json={**k, "profile": "p1", "on": False})
    s = client.get("/api/state").json()["states"]["bienici:b1"]
    assert s["favs"] == ["p2"] and s["status"] == "visite"
    assert client.put("/api/favourite", json={**k, "profile": "nobody", "on": True}).status_code == 422


def test_notes_thread_with_author_and_date(client):
    k = {"source": "inli", "source_id": "i1"}
    n1 = client.post("/api/notes", json={**k, "profile": "p1", "text": "Appelé l'agence"}).json()
    client.post("/api/notes", json={**k, "profile": "p2", "text": "Visite <b>samedi</b>"})
    t = client.get("/api/state").json()["states"]["inli:i1"]["thread"]
    assert [(n["profile"], n["text"]) for n in t] == [("p1", "Appelé l'agence"), ("p2", "Visite <b>samedi</b>")] and t[0]["at"].endswith("Z")
    assert client.delete(f"/api/notes/{n1['id']}").status_code == 200 and client.delete(f"/api/notes/{n1['id']}").status_code == 404
    assert len(client.get("/api/state").json()["states"]["inli:i1"]["thread"]) == 1
    assert client.post("/api/notes", json={**k, "profile": "p1", "text": "   "}).status_code == 422


def test_data_of_the_single_user_version_is_migrated(env):
    conn = sqlite3.connect(env / "dashboard.db")
    conn.executescript("""CREATE TABLE listing_state (source TEXT NOT NULL, source_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'nouveau',
        notes TEXT NOT NULL DEFAULT '', favourite INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY (source, source_id));
        INSERT INTO listing_state VALUES ('bienici', 'b1', 'contacte', 'Belle vue', 1, '2026-11-12T00:00:00Z');
        INSERT INTO listing_state VALUES ('bienici', 'b2', 'ecarte', '', 0, '2026-11-12T00:00:00Z');""")
    conn.commit(); conn.close()
    c = TestClient(create_app())
    s = c.get("/api/state").json()["states"]
    assert s["bienici:b1"]["favs"] == ["p1", "p2"] and s["bienici:b1"]["status"] == "contacte"          # old shared favourite -> both profiles
    assert [(n["profile"], n["text"]) for n in s["bienici:b1"]["thread"]] == [(None, "Belle vue")]
    assert s["bienici:b2"]["favs"] == [] and s["bienici:b2"]["thread"] == [] and s["bienici:b2"]["status"] == "ecarte"
    c.put("/api/favourite", json={"source": "bienici", "source_id": "b1", "profile": "p1", "on": False})
    assert TestClient(create_app()).get("/api/state").json()["states"]["bienici:b1"]["favs"] == ["p2"]   # migration runs once


# ---- short links
def test_short_codes_are_stable_and_resolve(filled, env):
    ls = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    code = ls["bienici:b1"]["code"]
    assert len(code) == 6 and code.isalnum() and len({l["code"] for l in ls.values()}) == len(ls)
    fixture.build(env / "appart.db")                                   # rebuild of the main database: ids change, codes do not
    again = {l["key"]: l for l in TestClient(create_app()).get("/api/listings").json()["listings"]}
    assert again["bienici:b1"]["code"] == code
    r = filled.get(f"/a/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"../#a:{code}"
    removed = next(l for l in ls.values() if l["status"] == "removed")
    assert filled.get(f"/a/{removed['code']}", follow_redirects=False).status_code == 302          # a retired listing still opens
    bad = filled.get("/a/zzzzzz", follow_redirects=False)
    assert bad.status_code == 404 and "aucune annonce" in bad.text and 'href="../"' in bad.text
    assert filled.get("/a/..%2Fx", follow_redirects=False).status_code == 404


def test_short_link_behind_the_prefix(filled):
    c = TestClient(Starlette(routes=[Mount("/appart", app=create_app())]))
    code = c.get("/appart/api/listings").json()["listings"][0]["code"]
    r = c.get(f"/appart/a/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"../#a:{code}"      # resolves to /appart/#a:<code>


# ---- total cost, effective surface, outdoor, layout, room_only
NEW_KEYS = ("energy_cost_month", "total_cost_month", "total_cost_complete", "surface_eff", "outdoor", "layout", "room_only")


def test_new_backend_fields_when_nothing_is_computed(filled):
    """A listing the backend has computed nothing for: the total is the rent alone and says it is incomplete, the
    effective surface is the stated one, outdoor and layout hold only nulls. A backend without these fields at all
    (older read layer) gives None everywhere. Nothing is ever turned into False or 0."""
    slim = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    for key in ("jinka:j1", "bienici:b4", "bienici:h3"):                 # no features at all / plain features
        l, full = slim[key], filled.get("/api/listing", params={"key": key}).json()
        assert l["energy_cost_month"] is None and l["total_cost_month"] == l["rent"] and l["total_cost_complete"] is False and l["surface_eff"] == l["surface"], l
        assert set(l["outdoor"].values()) == {None} and set(l["layout"].values()) == {None} and l["room_only"] is None
        assert full["energy_cost_detail"]["method"] is None and full["energy_cost_detail"]["assumptions"] == [] and full["surface_eff_detail"] == []
        assert "energy_cost_detail" not in l and "surface_eff_detail" not in l            # detail only
    assert "life" not in slim["bienici:b1"]["area"]                       # neighbourhood liveliness is not sent to the list any more
    bare = adapter.adapt({"source": "x", "source_id": "1"})
    assert all(bare[k] is None for k in NEW_KEYS) and bare["energy_cost_detail"] is None and bare["surface_eff_detail"] == []


def test_new_backend_fields_are_read_when_present(filled):
    slim = {l["key"]: l for l in filled.get("/api/listings").json()["listings"]}
    b1 = slim["bienici:b1"]
    assert (b1["energy_cost_month"], b1["total_cost_month"], b1["total_cost_complete"], b1["surface_eff"]) == (118.0, 1568.0, True, 75.5)
    assert b1["outdoor"] == {"kind": "jardin", "m2": 35.0, "ground_floor": True, "private": True, "enclosed": True, "cat_safe": True}
    assert b1["layout"]["living_fits_sofa"] is True and b1["layout"]["wc_separate"] is True and b1["layout"]["wc_count"] == 2 and b1["layout"]["living_reason"].startswith("mur de")
    assert b1["rent"] == 1450                                              # the rent itself is untouched: the cut and the cap still read it
    full = filled.get("/api/listing", params={"key": "bienici:b1"}).json()
    d = full["energy_cost_detail"]
    assert d["method"] == "dpe_classe" and d["annual_used"] == 1416 and d["heating_collective"] is False and len(d["assumptions"]) == 3
    assert [(i["label"], i["m2_delta"], i["assumed"]) for i in full["surface_eff_detail"]][1] == ("Second WC", -1.5, True)
    b2 = slim["bienici:b2"]
    assert b2["total_cost_month"] == 1985 and b2["outdoor"]["kind"] == "loggia" and b2["layout"]["office_room"] is False and b2["layout"]["main_bedroom_ok"] is None
    assert b2["flat_sharing"] == "yes" and b2["room_only"] is None
    assert slim["bienici:b3"]["outdoor"]["kind"] == "balcon" and slim["bienici:b3"]["total_cost_complete"] is False


def test_room_only_is_passed_through():
    """true = only a room of a shared flat is rented, false = the whole dwelling, null = unclear (the page then falls back on flat_sharing)."""
    for v in (True, False, None):
        a = adapter.adapt({"source": "x", "source_id": "1", "room_only": v, "room_only_reason": "chambre de 12 m² dans une colocation" if v else None})
        assert a["room_only"] is v and adapter.slim({**a, "code": "c"})["room_only"] is v
    assert adapter.adapt({"source": "x", "source_id": "1", "room_only": True, "room_only_reason": "chambre de 12 m²"})["room_only_reason"] == "chambre de 12 m²"
    assert adapter.adapt({"source": "x", "source_id": "1", "room_only": "yes"})["room_only"] is None


def test_new_fields_are_found_at_the_top_level_or_in_the_features_and_garbage_is_dropped():
    top = adapter.adapt({"source": "x", "source_id": "1", "rent_cc": 1400, "total_cost_month": 1500, "energy_cost_month": 100, "surface_eff": 70, "room_only": True,
                         "outdoor": {"kind": "terrasse", "m2": 12}, "features": {"total_cost_month": 9999}})
    assert top["total_cost_month"] == 1500 and top["energy_cost_month"] == 100 and top["surface_eff"] == 70 and top["room_only"] is True
    assert top["outdoor"] == {"kind": "terrasse", "m2": 12.0, "ground_floor": None, "private": None, "enclosed": None, "cat_safe": None}
    nested = adapter.adapt({"source": "x", "source_id": "2", "features": {"cost": {"total_cost_month": 1610, "total_cost_complete": False}, "space": {"layout": {"wc_separate": True}}}})
    assert nested["total_cost_month"] == 1610 and nested["total_cost_complete"] is False and nested["layout"]["wc_separate"] is True
    bad = adapter.adapt({"source": "x", "source_id": "3", "total_cost_month": "cher", "surface_eff": True, "outdoor": "balcon", "layout": [1], "room_only": "yes",
                         "energy_cost_detail": {"method": "pifomètre", "assumptions": "x"}, "surface_eff_detail": [{"m2_delta": -2}, "x", {"label": "Entrée", "m2_delta": "a"}]})
    assert bad["total_cost_month"] is None and bad["surface_eff"] is None and bad["outdoor"] is None and bad["layout"] is None and bad["room_only"] is None
    assert bad["energy_cost_detail"]["method"] is None and bad["surface_eff_detail"] == [{"label": "Entrée", "m2_delta": None, "assumed": False}]
    assert adapter.adapt({"source": "x", "source_id": "4", "outdoor": {"kind": "piscine", "cat_safe": "oui"}})["outdoor"] == {"kind": None, "m2": None, "ground_floor": None, "private": None, "enclosed": None, "cat_safe": None}


# ---- answers of the Questions page
def test_answers_are_stored_per_profile_and_the_last_one_wins(client, env):
    assert client.get("/api/answers").json() == {"answers": {"p1": {}, "p2": {}}}
    r = client.put("/api/answers", json={"profile": "p2", "question": "parking", "value": 100}).json()
    assert r["value"] == 100 and r["profile"] == "p2" and r["at"]
    client.put("/api/answers", json={"profile": "p2", "question": "parking", "value": 50})
    client.put("/api/answers", json={"profile": "p2", "question": "safety", "value": "must"})
    client.put("/api/answers", json={"profile": "p1", "question": "parking", "value": "skip"})
    client.put("/api/answers", json={"profile": "p1", "question": "capped", "value": 0})
    got = TestClient(create_app()).get("/api/answers").json()["answers"]            # a new app instance: it is on disk
    assert {q: a["value"] for q, a in got["p2"].items()} == {"parking": 50, "safety": "must"}
    assert {q: a["value"] for q, a in got["p1"].items()} == {"parking": "skip", "capped": 0}
    assert client.put("/api/answers", json={"profile": "p2", "question": "safety", "value": None}).status_code == 200      # forget an answer
    assert "safety" not in client.get("/api/answers").json()["answers"]["p2"]
    conn = sqlite3.connect(env / "dashboard.db")
    assert conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM duels").fetchone()[0] == 0             # the old table is still there, unused
    conn.close()


def test_answers_reject_bad_input(client):
    for body in ({"profile": "zz", "question": "parking", "value": 50}, {"profile": "p1", "question": "Parking !", "value": 50}, {"profile": "p1", "question": "parking", "value": -5},
                 {"profile": "p1", "question": "parking", "value": 99999}, {"profile": "p1", "question": "parking", "value": "beaucoup"}, {"profile": "p1", "question": "parking", "value": True},
                 {"profile": "p1", "question": "x" * 41, "value": 50}):
        assert client.put("/api/answers", json=body).status_code == 422, body
    assert client.get("/api/answers").json()["answers"] == {"p1": {}, "p2": {}}
    assert client.put("/api/answers", json={"question": "parking", "value": 50}).status_code == 200            # no profile: the member of the session
    assert client.put("/api/answers", json={"profile": "p2", "question": "parking", "value": 50}, headers={"Cookie": f"{authkit.cookie_name()}={authkit.session_for('p1')}"}).status_code == 403
    assert client.get("/api/answers").json()["answers"]["p1"]["parking"]["value"] == 50


def test_answers_work_behind_the_prefix(filled):
    app = TestClient(Starlette(routes=[Mount("/appart", app=create_app())]))
    assert app.put("/appart/api/answers", json={"profile": "p1", "question": "parking", "value": 25}).status_code == 200
    assert app.get("/appart/api/answers").json()["answers"]["p1"]["parking"]["value"] == 25
    for f in ("questionsview.js", "questions.js", "store.js"):
        js = (WEB / "static" / "js" / f).read_text(encoding="utf-8")
        assert not re.search(r"""['"`]/(api|static)/""", js), f                      # relative URLs only


def test_a_formula_with_the_new_criteria_is_stored_as_given(client):
    w = {"drive": 8, "paris": 5, "cost": 49, "surface": 4, "layout": 9.5, "parking": 2, "summer": 3, "outdoor": 2.5, "aesthetic": 3.5, "capped": 2, "safety": 4.5, "supermarket": 3.5, "pharmacy": 3.5}
    s = {"version": 4, "weights": w, "cuts": {"parking": {"on": True}}}
    assert client.put("/api/settings", json={"settings": s}).json()["settings"]["weights"]["cost"] == 49
    assert TestClient(create_app()).get("/api/settings").json()["settings"] == s


# ---- duels: no longer in the page, endpoints and tables kept as they were
def test_duels_are_stored_per_profile_with_a_snapshot(client):
    snap = {"a": {"subs": {"drive": 0.5}, "score": 61.2}, "b": {"subs": {"drive": 0.9}, "score": 58.0}}
    d = client.post("/api/duels", json={"profile": "p1", "a_key": "bienici:b1", "b_key": "inli:i9", "choice": "a", "snapshot": snap}).json()
    client.post("/api/duels", json={"profile": "p2", "a_key": "bienici:b1", "b_key": "inli:i9", "choice": "none", "snapshot": snap})
    got = TestClient(create_app()).get("/api/duels").json()["duels"]
    assert [(x["profile"], x["choice"]) for x in got] == [("p1", "a"), ("p2", "none")]
    assert got[0]["snapshot"] == snap and got[0]["a_key"] == "bienici:b1" and got[0]["at"].endswith("Z") and got[0]["id"] == d["id"]
    assert client.post("/api/duels", json={"profile": "p1", "a_key": "x", "b_key": "y", "choice": "maybe"}).status_code == 422
    assert client.post("/api/duels", json={"profile": "zz", "a_key": "x", "b_key": "y", "choice": "a"}).status_code == 422
    assert client.delete(f"/api/duels/{d['id']}", params={"profile": "p2"}).status_code == 404        # only one's own duel
    assert client.delete(f"/api/duels/{d['id']}", params={"profile": "p1"}).status_code == 200
    assert len(client.get("/api/duels").json()["duels"]) == 1


def test_duel_reason_text_chips_and_mapping(client):
    snap = {"a": {"subs": {"rent": 0.8}, "rent": 1200}, "b": {"subs": {"rent": 0.3}, "rent": 1700}}
    d = client.post("/api/duels", json={"profile": "p2", "a_key": "x:1", "b_key": "y:2", "choice": "a", "snapshot": snap}).json()
    assert d["reason_text"] == "" and d["chips"] == [] and d["mapping"] is None
    assert client.put(f"/api/duels/{d['id']}/reason", json={"profile": "p1", "text": "pas moi"}).status_code == 404      # only the author
    r = client.put(f"/api/duels/{d['id']}/reason", json={"profile": "p2", "text": " Le balcon plein sud, et moins cher ", "chips": ["rent"]}).json()
    assert r["reason_text"] == "Le balcon plein sud, et moins cher" and r["chips"] == ["rent"]
    client.post("/api/duels", json={"profile": "p1", "a_key": "x:1", "b_key": "y:2", "choice": "b", "snapshot": snap})          # no reason: not exported
    out = TestClient(create_app()).get("/api/duel-reasons").json()
    # the weight keys of the resolved registry (§7), the household's destinations included; parking is optional, off
    assert out["criteria"][:2] == ["cost", "surface"] and out["criteria"][-2:] == ["drive", "paris"] and len(out["reasons"]) == 1
    assert "parking" not in out["criteria"] and "furnished" not in out["criteria"]
    one = out["reasons"][0]
    assert one["text"].startswith("Le balcon") and one["profile"] == "p2" and one["choice"] == "a" and one["a"]["rent"] == 1200 and one["mapping"] is None
    m = [{"criterion": "rent", "polarity": 1, "confidence": 0.9}, {"theme": "balcon, extérieur", "polarity": 1, "confidence": 0.8}]
    assert client.put(f"/api/duels/{d['id']}/mapping", json={"mapping": m}).json()["mapping"][1]["theme"] == "balcon, extérieur"
    assert client.get("/api/duel-reasons", params={"pending": True}).json()["reasons"] == []
    assert client.get("/api/duels").json()["duels"][0]["mapping"][0] == {"criterion": "rent", "theme": None, "polarity": 1, "confidence": 0.9}
    assert client.put(f"/api/duels/{d['id']}/mapping", json={"mapping": [{"criterion": "balcony"}]}).status_code == 422
    assert client.put(f"/api/duels/{d['id']}/mapping", json={"mapping": [{"criterion": "cost"}, {"criterion": "paris"}]}).status_code == 200
    assert client.put(f"/api/duels/{d['id']}/mapping", json={"mapping": [{"polarity": 1}]}).status_code == 422
    assert client.put("/api/duels/999/mapping", json={"mapping": m}).status_code == 404


# ---- listings known through an alert e-mail only, and the feeds of the freshness card
def test_mail_listing_carries_its_thumbnail_and_nothing_invented(env):
    fixture.build(env / "appart.db", mail=True)
    c = TestClient(create_app())
    d = c.get("/api/listings").json()
    by = {l["key"]: l for l in d["listings"]}
    m1 = by["leboncoin:m1"]
    assert m1["thumbnail_url"] == "https://img.example.org/icon-192.png"
    assert m1["photos"] in ([], [m1["thumbnail_url"]])       # the read layer may hand the thumbnail over as the only photo
    assert m1["lat"] is None and m1["has_features"] is False and m1["dpe"] is None and m1["code"]
    # the ad page of this leboncoin listing was never captured: incomplete; a collected site has no such notion
    assert m1["detail_complete"] is False and by["bienici:b1"]["detail_complete"] is None
    import sqlite3
    conn = sqlite3.connect(env / "appart.db"); conn.execute("UPDATE listings SET detail_fetched_at = '2026-11-12T10:00:00Z' WHERE source_id = 'm1'"); conn.commit(); conn.close()
    assert {l["key"]: l for l in TestClient(create_app()).get("/api/listings").json()["listings"]}["leboncoin:m1"]["detail_complete"] is True
    assert by["bienici:b1"]["thumbnail_url"] is None                       # collected listings have photos, no thumbnail
    assert c.get("/api/listing", params={"key": "leboncoin:m1"}).json()["thumbnail_url"] == m1["thumbnail_url"]
    assert d["mail"] == {"leboncoin": None, "seloger": None}               # an empty mailbox: no alert yet


def test_thumbnail_must_be_a_web_address():
    from dash.adapter import _photos
    assert _photos(["javascript:alert(1)"]) == [] and _photos([None]) == [] and _photos(["https://x.example/a.jpg"]) == ["https://x.example/a.jpg"]
    assert _photos(["api/capture/photo/leboncoin/123/abcd.jpg", "/etc/passwd", "api/other"]) == ["api/capture/photo/leboncoin/123/abcd.jpg"]      # pictures uploaded by the extension


def test_last_alert_mail_per_site(env):
    import sqlite3
    fixture.build(env / "appart.db")
    conn = sqlite3.connect(env / "appart.db")
    rows = [("seloger_alert", "2026-11-12T08:00:00Z", None), ("seloger_alert", "2026-11-12T10:00:00Z", None), ("seloger_alert", "2026-11-12T11:00:00Z", 1), ("other", "2026-11-12T12:00:00Z", None)]
    conn.executemany("INSERT INTO mail_messages(folder, uidvalidity, uid, fetched_at, kind, date, dup_of) VALUES ('INBOX', 1, ?, '2026-11-12T12:30:00Z', ?, ?, ?)",
                     [(i + 1, *r) for i, r in enumerate(rows)])       # the third is a copy of the first (dup_of): not counted
    conn.commit(); conn.close()
    assert TestClient(create_app()).get("/api/listings").json()["mail"] == {"leboncoin": None, "seloger": "2026-11-12T10:00:00Z"}


def test_market_events_are_minute_points_counting_a_flat_once():
    from datetime import date
    ls = [{"key": "a:1", "status": "active", "first_seen": "2026-11-01T08:00:20Z", "removed_at": None, "dup_group": "g"},
          {"key": "b:1", "status": "removed", "first_seen": "2026-11-01T08:00:50Z", "removed_at": "2026-11-02T09:30:10Z", "dup_group": "g"},
          {"key": "c:1", "status": "removed", "first_seen": "2026-11-01T08:00:59Z", "removed_at": "2026-11-02T09:30:40Z", "dup_group": None},
          {"key": "d:1", "status": "active", "first_seen": "2026-11-01T10:15:00+01:00", "removed_at": "2026-11-03T00:00:00Z", "dup_group": None},
          {"key": "e:1", "status": "active", "first_seen": None, "removed_at": None, "dup_group": None}]
    m = market.stats(ls, today=date(2026, 11, 4))
    # the duplicate group counts once and is still online; d was seen at 09:15 UTC and is not removed (its status says so)
    # (no source, no coverage: everything seen in the first 24 h is initial stock)
    assert m["events"] == [{"t": "2026-11-01T08:00:00Z", "new": 0, "initial": 2, "removed": 0}, {"t": "2026-11-01T09:15:00Z", "new": 0, "initial": 1, "removed": 0},
                           {"t": "2026-11-02T09:30:00Z", "new": 0, "initial": 0, "removed": 1}]
    assert sum(e["new"] + e["initial"] for e in m["events"]) == m["n_listings"] and sum(e["removed"] for e in m["events"]) == m["n_removed"]
    assert market.stats([], today=date(2026, 11, 4))["events"] == []


# ---- initial stock or new: the entry of a listing (market.classify)
def _l(key, first, published=None, group=None, status="active", removed=None):
    return {"key": key, "source": key.split(":")[0], "first_seen": first, "published_at": published, "dup_group": group, "status": status, "removed_at": removed}


def test_onboarding_spike_is_initial_stock_and_later_arrivals_are_new():
    from datetime import date
    cov = {"bienici": "2026-11-01T08:05:00Z"}                                      # end of the first complete run
    ls = [_l(f"bienici:s{i}", f"2026-11-01T08:0{i % 5}:10Z") for i in range(40)]   # the stock, read during that run
    ls += [_l("bienici:edge", "2026-11-01T08:06:00Z"),                             # stamped just after its end: same run
           _l("bienici:n1", "2026-11-01T14:20:00Z"), _l("bienici:n2", "2026-11-03T09:00:00Z"), _l("bienici:n3", "2026-11-03T09:40:00Z")]
    market.classify(ls, cov)
    by = {l["key"]: (l["entry"], l["entry_basis"]) for l in ls}
    assert all(by[f"bienici:s{i}"] == ("initial", "onboarding") for i in range(40)) and by["bienici:edge"] == ("initial", "onboarding")
    assert by["bienici:n1"] == by["bienici:n2"] == by["bienici:n3"] == ("new", "watching")
    m = market.stats(ls, today=date(2026, 11, 3))
    assert [(d["new"], d["stock"], d["online"]) for d in m["days"]] == [(1, 41, 42), (0, 0, 42), (2, 0, 44)]     # no spike of 41 "new"
    assert m["n_new"] == 3 and m["n_initial"] == 41 and sum(e["new"] for e in m["events"]) == 3 and sum(e["initial"] for e in m["events"]) == 41
    assert m["onboarding"] == [{"source": "bienici", "initial": 41, "new": 3, "basis": {"onboarding": 41, "watching": 3}, "from": "2026-11-01T08:00:10Z", "to": "2026-11-01T08:06:00Z"}]


def test_publication_date_decides_alone():
    cov = {"jinka": "2026-11-01T08:05:00Z"}
    ls = [_l("jinka:s", "2026-11-01T08:00:00Z"),                                          # the source's first sighting
          _l("jinka:old", "2026-11-05T10:00:00Z", "2026-10-02T09:00:00.000Z"),              # seen long after the onboarding, published a month before
          _l("jinka:36", "2026-11-05T10:00:00Z", "2026-11-03T21:00:00Z"),                   # 37 h before we saw it
          _l("jinka:fresh", "2026-11-05T10:00:00Z", "2026-11-04T23:00:00Z"),                # 11 h before: new
          _l("jinka:early", "2026-11-01T08:02:00Z", "2026-11-01T08:01:00Z"),                # during the first run but published after we started: new
          _l("jinka:1970", "2026-11-05T10:00:00Z", "1970-01-01T00:00:00.000Z"),             # no usable date: the other rules
          _l("jinka:future", "2026-11-05T10:00:00Z", "2026-11-09T00:00:00Z"),               # after our sighting: not a publication date
          _l("jinka:paris", "2026-11-05T10:00:00Z", "2026-10-31 23:30:00")]                 # no time zone: Paris time
    market.classify(ls, cov)
    by = {l["key"].split(":")[1]: (l["entry"], l["entry_basis"]) for l in ls}
    assert by == {"s": ("initial", "onboarding"), "old": ("initial", "published_before"), "36": ("initial", "published_before"), "fresh": ("new", "published_recent"),
                  "early": ("new", "published_recent"), "1970": ("new", "watching"), "future": ("new", "watching"), "paris": ("initial", "published_before")}
    assert market.published(ls[7]).isoformat() == "2026-10-31T23:30:00+01:00" and market.published(ls[5]) is None


def test_a_source_without_complete_coverage_uses_the_24_hour_window_and_a_backfill_hour_is_a_burst():
    ls = [_l(f"leboncoin:a{i}", "2026-11-12T13:45:00Z") for i in range(30)] + [_l("leboncoin:b", "2026-11-13T12:00:00Z"), _l("leboncoin:c", "2026-11-13T14:00:00Z")]
    market.classify(ls, {})                                                              # no complete walk yet
    assert [l["entry_basis"] for l in ls[:30]] == ["window"] * 30 and ls[30]["entry_basis"] == "window" and (ls[31]["entry"], ls[31]["entry_basis"]) == ("new", "watching")
    # inli: complete since the first run; two days later a wider search brings 15 old listings in one hour
    ls = [_l(f"inli:s{i}", "2026-11-01T08:00:00Z") for i in range(20)] + [_l(f"inli:n{i}", f"2026-11-0{2 + i % 2}T1{i}:30:00Z") for i in range(6)]
    ls += [_l(f"inli:w{i}", "2026-11-03T20:10:00Z") for i in range(15)] + [_l("inli:late", "2026-11-04T09:00:00Z")]
    market.classify(ls, {"inli": "2026-11-01T08:02:00Z"})
    by = lambda p: {(l["entry"], l["entry_basis"]) for l in ls if l["key"].startswith("inli:" + p)}
    assert by("s") == {("initial", "onboarding")} and by("n") == {("new", "watching")} and by("w") == {("initial", "burst")} and by("late") == {("new", "watching")}
    # nine arrivals in an hour is under the floor of ten: genuine
    few = [_l("inli:s", "2026-11-01T08:00:00Z")] + [_l(f"inli:x{i}", "2026-11-03T20:10:00Z") for i in range(9)]
    market.classify(few, {"inli": "2026-11-01T08:02:00Z"})
    assert all(l["entry"] == "new" for l in few[1:])


def test_a_flat_found_on_a_second_site_is_not_a_new_flat():
    from datetime import date
    cov = {"bienici": "2026-11-01T08:05:00Z", "jinka": "2026-11-01T08:05:00Z"}
    ls = [_l("bienici:stock", "2026-11-01T08:00:00Z", group="dup-1"), _l("jinka:again", "2026-11-04T10:00:00Z", group="dup-1"),          # stock, republished later
          _l("jinka:first", "2026-11-03T09:00:00Z", group="dup-2"), _l("bienici:second", "2026-11-04T09:00:00Z", group="dup-2"),         # new, then seen on a second site
          _l("bienici:young", "2026-11-04T09:00:00Z", group="dup-3"), _l("jinka:dated", "2026-11-04T11:00:00Z", "2026-09-01T00:00:00Z", group="dup-3"),   # one site dates it from September
          _l("jinka:s", "2026-11-01T08:00:00Z")]
    m = market.stats(ls, today=date(2026, 11, 4))
    assert m["n_listings"] == 4 and m["n_new"] == 1 and m["n_initial"] == 3
    assert [(d["new"], d["stock"]) for d in m["days"]] == [(0, 2), (0, 0), (1, 0), (0, 1)]          # dup-2 once, on the 3rd; nothing new on the 4th
    f = {x["first_seen"]: x for x in market.flats(ls)}
    assert f["2026-11-04T09:00:00Z"]["entry_basis"] == "published_before" and f["2026-11-04T09:00:00Z"]["published"] == "2026-09-01T00:00:00Z"
    assert f["2026-11-03T09:00:00Z"]["entry"] == "new" and f["2026-11-03T09:00:00Z"]["source"] == "jinka"


def test_the_api_gives_the_entry_and_the_coverage(filled):
    d = filled.get("/api/listings").json()
    assert set(d["coverage"]) == {"bienici", "inli", "cdchabitat"} and d["coverage"]["bienici"] < "2026-10-21" and all(l["entry"] in ("initial", "new") and l["entry_basis"] and "published_at" in l for l in d["listings"])
    m = filled.get("/api/market").json()
    assert m["n_new"] + m["n_initial"] == m["n_listings"] and {s["source"] for s in m["onboarding"]} <= {"bienici", "inli", "cdchabitat", "jinka"}
    assert 0 < m["n_initial"] < 6 and m["n_new"] > 40                    # the stock of the first complete runs, then arrivals over 23 days
    assert all(set(e) == {"t", "new", "initial", "removed"} for e in m["events"])


# ---- first load: the list is answered from prepared bytes, and read again only when the database changed
def test_listings_are_reread_only_when_the_database_changes(env, monkeypatch):
    import sqlite3
    from dash import app as appmod
    fixture.build(env / "appart.db")
    c = TestClient(create_app())
    calls = []
    real = adapter.load
    monkeypatch.setattr(adapter, "load", lambda: (calls.append(1), real())[1])
    monkeypatch.setattr(appmod, "CACHE_SECONDS", 0.0)                      # every request is "after the 5 seconds"
    first = c.get("/api/listings")
    assert first.headers["content-encoding"] == "gzip" and first.json()["count"] == 48 and len(calls) == 1
    again = c.get("/api/listings")
    assert again.content == first.content and len(calls) == 1               # nothing was written: not read again
    assert c.get("/api/listings", headers={"Accept-Encoding": "identity"}).json()["count"] == 48
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("UPDATE listings SET title = 'Titre changé' WHERE source_id = 'b1'"); conn.commit(); conn.close()
    changed = c.get("/api/listings").json()
    assert len(calls) == 2 and any(l["title"] == "Titre changé" for l in changed["listings"])      # a write: read again at once
    monkeypatch.setattr(appmod, "REUSE_SECONDS", 0.0)
    c.get("/api/listings"); assert len(calls) == 3                          # and at least once a minute whatever happens
    fixture.build(env / "appart.db", mail=True)                             # the file replaced by another database
    monkeypatch.setattr(appmod, "REUSE_SECONDS", 60.0)
    assert c.get("/api/listings").json()["count"] == 49


# ---- rent stated without charges and no amount of charges: the estimated rent with charges travels, always flagged
def test_estimated_rent_with_charges_is_passed_through_and_flagged(env):
    fixture.build(env / "appart.db", hc_only=True)
    c = TestClient(create_app())
    by = {l["key"]: l for l in c.get("/api/listings").json()["listings"]}
    e1 = by["seloger:e1"]
    assert e1["rent_cc"] is None and e1["rent_hc"] == 1332 and e1["rent_basis"] == "hc" and e1["charges"] is None        # the stated facts are untouched
    est = e1["charges_estimate"]
    assert e1["rent_cc_estimated"] is True and e1["rent_cc_estimate"] == 1332 + est["charges"] and est["charges"] > 0
    assert set(est) == {"charges", "per_m2", "basis", "of", "n"} and est["basis"] in ("commune", "source", "all") and est["n"] >= 1
    assert e1["total_cost_complete"] is False and (e1["total_cost_month"] is None or e1["total_cost_month"] >= e1["rent_cc_estimate"])
    b1 = by["bienici:b1"]
    assert b1["rent_cc_estimated"] is False and b1["rent_cc_estimate"] is None and b1["charges_estimate"] is None       # a stated rent with charges: no estimate
    full = c.get("/api/listing", params={"key": "seloger:e1"}).json()
    assert full["rent_cc_estimate"] == e1["rent_cc_estimate"] and full["charges_estimate"] == est


from prefixed import test_login_under_the_prefix  # noqa: E402,F401  a whole login under /appart/ (tests/prefixed.py)
