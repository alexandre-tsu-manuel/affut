"""Custom criteria routes (dash/criteria_api.py, docs/ARCHITECTURE-H.md §11.1.6, §11.5 row H1). No network: the model
is a fake `llm.call`, run by the job the route wrote, as `python -m appart jobs` would."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import ORIGIN, bare, sql  # noqa: E402
from dash.app import create_app  # noqa: E402

O = {"Origin": ORIGIN}
URL = "/api/household/criteria/custom"
DESC = "Trois pièces au calme sur cour, cuisine fermée, parquet ancien, au deuxième étage avec ascenseur."


@pytest.fixture
def app():
    return create_app()


def as_member(app, member_id):
    c = bare(app)
    c.cookies.set("affut_session", authkit.session_for(member_id))
    return c


@pytest.fixture
def house(app):
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    sql("INSERT INTO members(id, display_name, role, color, email, created_at, updated_at) "
        "VALUES ('v1', 'Lecteur', 'viewer', 5, 'lecteur@exemple.test', '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')")
    return {m: as_member(app, m) for m in ("p1", "p2", "v1")}


def listings(n=3, enriched=True):
    """n active listings in appart.db (floors 0, 1, 2…), enriched or not."""
    from appart.db import connect
    from appart.store import upsert_listing
    from dash import adapter
    conn = connect(adapter.main_db_path())
    keys = []
    for i in range(n):
        lid, _ = upsert_listing(conn, None, f"2026-11-2{i}T10:00:00Z", "fake", f"a{i}", {
            "url": "https://example.invalid/x", "title": f"Appartement {i + 2} pièces", "rent_cc": 1500.0,
            "surface": 60.0 + i, "rooms": 3, "city": "Exempleville", "postal_code": "99001", "lat": 48.9, "lon": 2.2,
            "geo_precision_m": 0.0, "description": DESC, "floor": i})
        if enriched:
            conn.execute("INSERT OR REPLACE INTO enrichments(listing_id, status, data, model, prompt_version, "
                         "input_hash, created_at) VALUES (?, 'ok', ?, 'm', 1, 'h1', '2026-11-26T10:00:00Z')",
                         (lid, json.dumps({"summary_fr": "Trois pièces au calme."})))
        keys.append(f"fake:a{i}")
    conn.commit()
    conn.close()
    return keys


def crit(**kw):
    base = {"label": "Calme", "phrase": "Le logement est au calme", "answer": "tri", "polarity": "good",
            "method": "model", "spec": {}, "cut": False, "weight": 4, "group": "Logement", "uses_photos": False}
    base.update(kw)
    return base


def rev(c):
    r = c.get(URL)
    assert r.status_code == 200
    return r.json()["revision"]


def post(c, body, revision):
    return c.post(URL, json=body, headers={**O, "If-Match": f'"{revision}"'})


def enable_model(kit, extra=""):
    kit.configure(extra="[enrich]\nenabled = true\n" + extra)


# ------------------------------------------------------------------------------------------------ writes
def test_owner_creates_member_refused_and_errors(house):
    p1, p2, v1 = house["p1"], house["p2"], house["v1"]
    r0 = v1.get(URL)
    assert r0.status_code == 200 and r0.json()["criteria"] == [] and r0.json()["limit"] == 8
    assert r0.json()["enrich"] is False
    n = rev(p1)
    assert p2.post(URL, json=crit(), headers={**O, "If-Match": f'"{n}"'}).status_code == 403
    assert v1.post(URL, json=crit(), headers={**O, "If-Match": f'"{n}"'}).status_code == 403
    r = p1.post(URL, json=crit(), headers=O)
    assert r.status_code == 428 and r.json() == {"detail": "if_match_required"}
    r = post(p1, crit(), n + 3)
    assert r.status_code == 409 and r.json() == {"detail": "stale", "revision": n}
    r = post(p1, crit(uses_photos=True), n)
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "uses_photos"
    assert "non disponible dans cette version" in r.json()["errors"][0]["message"]
    r = post(p1, crit(method="poi", spec={"category": "school", "max_walk_min": 10}), n)
    assert r.status_code == 422 and "école" in r.json()["errors"][0]["message"]
    r = post(p1, crit(), n)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["criterion"]["id"] == "x_calme" and doc["revision"] == n + 1 and doc["jobs"][0]["kind"] == "criteria-eval"
    assert r.headers["etag"] == f'"{n + 1}"'
    assert sql("SELECT kind, payload FROM jobs WHERE kind = 'criteria-eval'")[0][1] == '{"criterion_id": "x_calme"}'
    # read by every member, with the entry of §11.1.4; the model off: unavailable, with its reason
    e = v1.get(URL).json()["criteria"][0]
    assert e["id"] == "x_calme" and e["kind"] == "custom" and e["available"] is False
    assert e["custom"]["unavailable_reason"] == "enrich_disabled" and e["custom"]["method_text"] == "lu par le modèle"
    hh = p1.get("/api/household").json()
    assert any(c["id"] == "x_calme" for c in hh["criteria"])


def test_ninth_active_criterion_is_refused(house):
    p1 = house["p1"]
    for i in range(8):
        assert post(p1, crit(label=f"Critère {i}", phrase=f"Énoncé {i}"), rev(p1)).status_code == 201
    r = post(p1, crit(label="Neuvième"), rev(p1))
    assert r.status_code == 409 and r.json() == {"detail": "limit", "max": 8}
    assert post(p1, crit(label="Neuvième", state="off"), rev(p1)).status_code == 201


def test_put_and_delete(house):
    p1 = house["p1"]
    cid = post(p1, crit(method="keyword", spec={"any": ["au calme"]}), rev(p1)).json()["criterion"]["id"]
    sql("UPDATE jobs SET state = 'done'")
    n = rev(p1)
    r = p1.put(f"{URL}/{cid}", json={"label": "Au calme", "weight": 7}, headers={**O, "If-Match": f'"{n}"'})
    assert r.status_code == 200 and r.json()["jobs"] == [] and r.json()["criterion"]["label"] == "Au calme"
    r = p1.put(f"{URL}/{cid}", json={"phrase": "Rue calme"}, headers={**O, "If-Match": f'"{n + 1}"'})
    assert r.status_code == 200 and r.json()["jobs"] == []             # keyword: the phrase is not read
    n += 1
    r = p1.put(f"{URL}/{cid}", json={"spec": {"any": ["rue calme"]}}, headers={**O, "If-Match": f'"{n + 1}"'})
    assert r.status_code == 200 and r.json()["jobs"][0]["kind"] == "criteria-eval"
    assert p1.put(f"{URL}/x_autre", json={"label": "x"}, headers={**O, "If-Match": f'"{n + 2}"'}).status_code == 404
    assert p1.delete(f"{URL}/{cid}", headers=O).status_code == 428
    r = p1.delete(f"{URL}/{cid}", headers={**O, "If-Match": f'"{n + 2}"'})
    assert r.status_code == 200 and r.json() == {"archived": cid, "revision": n + 3}
    assert p1.get(URL).json()["criteria"] == []


# ------------------------------------------------------------------------------------------------ trials
def test_trial_without_model_answers_at_once(house):
    p1 = house["p1"]
    keys = listings(3, enriched=False)
    body = crit(label="En étage", phrase="Le logement est en étage", method="field",
                spec={"path": "floor", "op": ">=", "value": 1})
    r = p1.post(f"{URL}/test", json=body, headers=O)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["state"] == "done" and doc["job"] is None and len(doc["results"]) == 3
    by = {x["key"]: x for x in doc["results"]}
    assert by["fake:a0"]["value"] == "no" and by["fake:a0"]["note"] == 0 and by["fake:a2"]["value"] == "yes"
    r = p1.post(f"{URL}/test", json={**body, "keys": keys[:1]}, headers=O)
    assert [x["key"] for x in r.json()["results"]] == ["fake:a0"]
    assert p1.post(f"{URL}/test", json={**body, "keys": ["fake:a0"] * 6}, headers=O).status_code == 422
    assert house["p2"].post(f"{URL}/test", json=body, headers=O).status_code == 403
    assert sql("SELECT COUNT(*) FROM jobs WHERE kind = 'criteria-test'")[0][0] == 0
    # the model off: a `model` trial is answered at once, unavailable, no job
    r = p1.post(f"{URL}/test", json=crit(), headers=O)
    assert r.json()["state"] == "unavailable" and r.json()["unavailable_reason"] == "enrich_disabled"
    assert sql("SELECT COUNT(*) FROM jobs WHERE kind = 'criteria-test'")[0][0] == 0


def test_model_trial_pending_then_served_after_the_job(house, authkit, monkeypatch):
    from appart import customcrit, jobs, llm
    from appart.config import load_config
    enable_model(authkit, "[advanced.criteria]\ntests_per_day = 2\n")
    p1 = house["p1"]
    listings(3)
    calls = []

    def fake_call(cfg, *, system, prompt, schema, section="enrich", read_tool=False, **kw):
        assert section == "criteria" and read_tool is False
        import re
        nonce = re.search(r"BEGIN_LISTINGS (\w+)", prompt).group(1)
        docs = json.loads(prompt.split(f"BEGIN_LISTINGS {nonce}\n")[1].split(f"\nEND_LISTINGS {nonce}")[0])
        calls.append(len(docs))
        return llm.Result(structured={"results": [{"ref": d["ref"], "answers": [
            {"id": "x_essai", "value": "yes", "score": None, "confidence": 0.9, "evidence": "au calme sur cour"}]}
            for d in docs]}, model_resolved="fake-model")

    monkeypatch.setattr(llm, "call", fake_call)
    r = p1.post(f"{URL}/test", json=crit(), headers=O)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["state"] == "pending" and doc["job"]["kind"] == "criteria-test" and calls == []      # no call by the web
    assert {x["state"] for x in doc["results"]} == {"pending"}
    again = p1.post(f"{URL}/test", json=crit(), headers=O).json()
    assert again["job"]["id"] == doc["job"]["id"]                                  # the same trial: the same job
    pending = p1.get(f"{URL}/test", params={"version": doc["version"]}).json()
    assert pending["state"] == "pending"
    # the jobs runner (python -m appart jobs) runs it
    cfg = load_config(authkit.config)
    out = jobs.run(cfg)
    assert out["done"] == 1 and calls == [3]
    done = p1.get(f"{URL}/test", params={"version": doc["version"]}).json()
    assert done["state"] == "done" and {x["value"] for x in done["results"]} == {"yes"}
    assert done["results"][0]["evidence"] == "au calme sur cour" and done["results"][0]["note"] == 1
    # saving the criterion as it is: the same version, its answers already there
    n = rev(p1)
    created = post(p1, crit(), n).json()["criterion"]
    assert created["version"] == doc["version"]
    assert p1.post(f"{URL}/test", json=crit(), headers=O).json()["state"] == "done"
    assert p1.get(f"{URL}/test", params={"version": "inconnue"}).status_code == 404
    # trials of the model are capped per day
    assert p1.post(f"{URL}/test", json=crit(phrase="Rue calme"), headers=O).json()["state"] == "pending"
    r = p1.post(f"{URL}/test", json=crit(phrase="Rue très calme"), headers=O)
    assert r.status_code == 429 and r.json() == {"detail": "tests_per_day"}
    assert customcrit.conf()["tests_per_day"] == 2


def test_custom_detail_of_one_listing(house, authkit):
    """api/listing carries `custom_detail` (§11.1.5): the answer and what was read, for the active criteria."""
    from appart import customcrit, household
    from appart.config import load_config
    from dash import adapter
    p1 = house["p1"]
    listings(3, enriched=False)
    assert adapter.custom_detail("fake", "a2") == {}                    # no custom criterion: nothing
    body = crit(label="En étage", phrase="Le logement est en étage", method="field",
                spec={"path": "floor", "op": ">=", "value": 1})
    assert post(p1, body, rev(p1)).status_code == 201
    customcrit.run(load_config(authkit.config))
    d = adapter.custom_detail("fake", "a2", household.load())
    assert list(d) == ["x_en_etage"] and d["x_en_etage"]["value"] == "yes" and d["x_en_etage"]["method"] == "field"
    assert adapter.custom_detail("fake", "absent", household.load()) == {}


# ------------------------------------------------------------------------------------------------ criteria on the disk
DISK_DEF = {"schema": 1, "label": "Une pièce bureau", "description": "Une pièce fermée où travailler.",
            "group": "Logement", "answer": "tri", "polarity": "good", "mode": "weight", "weight": 6, "cut": False,
            "state": "active", "ask": [{"id": "bureau_cite", "analyzer": "text", "answer": "tri",
                                        "question": "L'annonce décrit une pièce bureau."}],
            "value": {"module": "evaluate.py"}}


def disk_criterion(slug="piece_bureau", removed=False, **over):
    """A row of local_criteria, as critlocal.sync writes it (docs/ARCHITECTURE-K.md §12.2.8)."""
    from appart import household
    authkit.ensure_owners()
    sql("INSERT INTO local_criteria(id, slug, version, state, position, def, source_hash, error, synced_at, removed_at) "
        "VALUES (?, ?, 'v-disk-1', 'active', 0, ?, 'h', NULL, '2026-11-26T10:00:00Z', ?)",
        (f"x_{slug}", slug, json.dumps({**DISK_DEF, **over}), "2026-11-26T11:00:00Z" if removed else None))
    return f"x_{slug}"


@pytest.fixture
def criteria_dir(tmp_path, monkeypatch):
    d = tmp_path / "criteria"
    d.mkdir()
    monkeypatch.setenv("AFFUT_CRITERIA_DIR", str(d))
    return d


def test_get_lists_both_origins_the_disk_one_with_its_folder(house, criteria_dir):
    p1, v1 = house["p1"], house["v1"]
    assert post(p1, crit(method="keyword", spec={"any": ["au calme"]}), rev(p1)).status_code == 201
    cid = disk_criterion()
    got = {e["id"]: e for e in v1.get(URL).json()["criteria"]}
    assert set(got) == {"x_calme", cid}
    # a page criterion has no folder (KP serves the field on every entry, None for the page)
    assert got["x_calme"]["custom"]["origin"] == "page" and got["x_calme"]["custom"].get("path") is None
    disk = got[cid]["custom"]
    assert disk["origin"] == "disk" and disk["path"] == str(criteria_dir / "piece_bureau")
    assert disk["mode"] == "weight" and disk["error"] is None and disk["answer"] == "tri"
    assert disk["asks"] == [{"id": "bureau_cite", "analyzer": "text", "question": "L'annonce décrit une pièce bureau."}]
    assert got[cid]["label"] == "Une pièce bureau" and got[cid]["kind"] == "custom"
    hh = p1.get("/api/household").json()
    assert {"x_calme", cid} <= {c["id"] for c in hh["criteria"]}


def test_put_delete_and_trial_of_a_disk_criterion_are_refused(house, criteria_dir):
    p1, p2 = house["p1"], house["p2"]
    cid = disk_criterion()
    gone = disk_criterion("ancien_sol", removed=True)
    want = {"detail": "disk_criterion", "path": str(criteria_dir / "piece_bureau")}
    n = rev(p1)
    r = p1.put(f"{URL}/{cid}", json={"label": "Bureau", "state": "off"}, headers={**O, "If-Match": f'"{n}"'})
    assert r.status_code == 409 and r.json() == want
    assert p1.put(f"{URL}/{cid}", json={"label": "Bureau"}, headers=O).json() == want     # even without If-Match
    r = p1.delete(f"{URL}/{cid}", headers={**O, "If-Match": f'"{n}"'})
    assert r.status_code == 409 and r.json() == want
    r = p1.post(f"{URL}/test", json={**crit(), "id": cid}, headers=O)
    assert r.status_code == 409 and r.json() == want
    # a folder that left the disk: still not the page's to change
    r = p1.delete(f"{URL}/{gone}", headers={**O, "If-Match": f'"{n}"'})
    assert r.status_code == 409 and r.json()["path"] == str(criteria_dir / "ancien_sol")
    # a member who is not an owner: refused before anything else
    assert p2.put(f"{URL}/{cid}", json={"label": "x"}, headers={**O, "If-Match": f'"{n}"'}).status_code == 403
    # nothing written: the row, the revision, no job
    assert [tuple(r) for r in sql("SELECT state, removed_at FROM local_criteria WHERE id = ?", (cid,))] == [("active", None)]
    assert rev(p1) == n and sql("SELECT COUNT(*) FROM jobs")[0][0] == 0
    # a page criterion of the same household is still written as before
    pid = post(p1, crit(method="keyword", spec={"any": ["au calme"]}), n).json()["criterion"]["id"]
    assert p1.put(f"{URL}/{pid}", json={"label": "Au calme"}, headers={**O, "If-Match": f'"{n + 1}"'}).status_code == 200
