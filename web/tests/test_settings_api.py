"""Writes of the household settings and destinations (docs/ARCHITECTURE.md §4.3, §6.3)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import ORIGIN, bare, sql  # noqa: E402
from dash.app import create_app  # noqa: E402
from dash import settings_api  # noqa: E402,I001

O = {"Origin": ORIGIN}


@pytest.fixture
def app():
    return create_app()


def as_member(app, member_id: str):
    c = bare(app)
    c.cookies.set("affut_session", authkit.session_for(member_id))
    return c


@pytest.fixture
def house(app):
    """p1 owner, p2 member, v1 viewer: a client each."""
    authkit.ensure_owners()
    sql("UPDATE members SET role = 'member' WHERE id = 'p2'")
    sql("INSERT INTO members(id, display_name, role, color, email, created_at, updated_at) "
        "VALUES ('v1', 'Lecteur', 'viewer', 5, 'lecteur@exemple.test', '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')")
    return {m: as_member(app, m) for m in ("p1", "p2", "v1")}


def current(c):
    r = c.get("/api/household/settings")
    assert r.status_code == 200 and r.headers["etag"] == f'"{r.json()["revision"]}"'
    return r.json()


def put(c, settings, revision, **kw):
    return c.put("/api/household/settings", json=settings, headers={**O, "If-Match": f'"{revision}"'}, **kw)


def jobs(state="pending"):
    return [tuple(r) for r in sql(f"SELECT kind, payload FROM jobs WHERE state = '{state}' ORDER BY id")]


def dest_body(c, dest_id):
    return next(d for d in c.get("/api/household").json()["destinations"] if d["id"] == dest_id)


# ------------------------------------------------------------------------------------------- If-Match and revision
def test_if_match_required_and_stale(house):
    p1 = house["p1"]
    cur = current(p1)
    r = p1.put("/api/household/settings", json=cur["settings"], headers=O)
    assert r.status_code == 428 and r.json() == {"detail": "if_match_required"}
    r = put(p1, cur["settings"], cur["revision"] + 5)
    assert r.status_code == 409 and r.json() == {"detail": "stale", "revision": cur["revision"]}
    assert put(p1, cur["settings"], "abc").status_code == 409
    ok = put(p1, cur["settings"], cur["revision"])
    assert ok.status_code == 200 and ok.json()["revision"] == cur["revision"] + 1
    assert ok.headers["etag"] == f'"{cur["revision"] + 1}"'
    # the revision is the household's: a destination write with the old one is stale too
    body = dest_body(p1, "drive")
    r = p1.put("/api/household/destinations/drive", json=body, headers={**O, "If-Match": f'"{cur["revision"]}"'})
    assert r.status_code == 409
    r = p1.put("/api/household/destinations/drive", json=body, headers=O)
    assert r.status_code == 428
    assert p1.post("/api/household/destinations", json=body, headers=O).status_code == 428
    assert p1.delete("/api/household/destinations/drive", headers=O).status_code == 428
    # weak and bare forms of the header
    assert put(p1, cur["settings"], f'W/"{cur["revision"] + 1}"').status_code == 409
    r = p1.put("/api/household/settings", json=cur["settings"], headers={**O, "If-Match": f'W/"{cur["revision"] + 1}"'})
    assert r.status_code == 200


def test_invalid_has_paths(house):
    p1 = house["p1"]
    cur = current(p1)
    s = cur["settings"]
    s["budget"]["rent_max"] = -3
    r = put(p1, s, cur["revision"])
    assert r.status_code == 422 and r.json()["detail"] == "invalid"
    assert [e["path"] for e in r.json()["errors"]] == ["budget.rent_max"] and r.json()["errors"][0]["message"]
    s["budget"]["rent_max"] = 1800
    s["criteria"]["enabled"] = ["energy_cost", "jacuzzi"]
    r = put(p1, s, cur["revision"])
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "criteria.enabled.1"
    s["criteria"]["enabled"] = []
    s["search"]["zone"] = {"kind": "isochrone", "destination": "d_aaaaaaaa", "minutes": 40}
    r = put(p1, s, cur["revision"])
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "search.zone.destination"
    del s["setup"]
    assert put(p1, s, cur["revision"]).status_code == 422
    r = p1.put("/api/household/settings", content=b"{not json", headers={**O, "If-Match": f'"{cur["revision"]}"',
                                                                         "Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == ""
    assert current(p1)["revision"] == cur["revision"]                 # nothing written
    body = dest_body(p1, "drive")
    r = p1.put("/api/household/destinations/drive", json={**body, "lat": 123, "mode": "plane"},
               headers={**O, "If-Match": f'"{cur["revision"]}"'})
    assert r.status_code == 422 and {e["path"] for e in r.json()["errors"]} == {"lat", "mode"}
    r = p1.put("/api/household/destinations/drive", json={**body, "members": ["m_aaaaaaaaaa"]},
               headers={**O, "If-Match": f'"{cur["revision"]}"'})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "members.0"


def test_owner_only(house):
    rev = current(house["p1"])["revision"]
    for m in ("p2", "v1"):
        c = house[m]
        h = {**O, "If-Match": f'"{rev}"'}
        assert c.get("/api/household/settings").status_code == 403
        assert c.put("/api/household/settings", json={}, headers=h).status_code == 403
        assert c.post("/api/household/destinations", json={}, headers=h).status_code == 403
        assert c.put("/api/household/destinations/drive", json={}, headers=h).status_code == 403
        assert c.delete("/api/household/destinations/drive", headers=h).status_code == 403
        for path in ("jobs", "status", "places?q=paris"):
            assert c.get(f"/api/household/{path}").status_code == 403
    assert current(house["p1"])["revision"] == rev


def test_point_change_makes_jobs_label_change_none(house):
    p1 = house["p1"]
    rev = current(p1)["revision"]
    body = dest_body(p1, "paris")
    assert body["geo_rev"] == 1 and body["state"] == "ready"
    # label: no job, geo_rev unchanged, the revision still moves
    r = p1.put("/api/household/destinations/paris", json={**body, "label": "Centre-ville", "max_minutes": 50},
               headers={**O, "If-Match": f'"{rev}"'})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["jobs"] == [] and j["destination"]["geo_rev"] == 1 and j["revision"] == rev + 1
    assert j["destination"]["label"] == "Centre-ville" and j["destination"]["state"] == "ready"
    assert jobs() == []
    # point: geo_rev + 1, the transit profile then the features of the destination
    r = p1.put("/api/household/destinations/paris", json={**j["destination"], "lat": 48.87},
               headers={**O, "If-Match": f'"{rev + 1}"'})
    j = r.json()
    assert r.status_code == 200 and j["destination"]["geo_rev"] == 2 and j["revision"] == rev + 2
    assert [x["kind"] for x in j["jobs"]] == ["transit-profile", "dest-features"] and all(x["id"] for x in j["jobs"])
    assert j["destination"]["state"] == "pending"
    assert jobs() == [("transit-profile", '{"destination_id": "paris"}'), ("dest-features", '{"destination_id": "paris"}')]
    h = p1.get("/api/household").json()
    seen = next(d for d in h["destinations"] if d["id"] == "paris")
    assert seen["geo_rev"] == 2 and seen["state"] == "pending" and seen["label"] == "Centre-ville"
    # the same change again while pending: the pending jobs are reported, none added
    r = p1.put("/api/household/destinations/paris", json={**j["destination"], "lat": 48.88},
               headers={**O, "If-Match": f'"{rev + 2}"'})
    assert r.json()["destination"]["geo_rev"] == 3 and [x["id"] for x in r.json()["jobs"]] == [x["id"] for x in j["jobs"]]
    assert len(jobs()) == 2


def test_create_move_archive(house):
    p1 = house["p1"]
    rev = current(p1)["revision"]
    new = {"label": "École", "lat": 48.80, "lon": 2.30, "mode": "bike", "role": "info", "members": ["p2"],
           "max_minutes": None, "address": " Gentilly ", "position": 0}
    r = p1.post("/api/household/destinations", json=new, headers={**O, "If-Match": f'"{rev}"'})
    assert r.status_code == 201, r.text
    d = r.json()["destination"]
    assert d["id"].startswith("d_") and d["geo_rev"] == 1 and d["address"] == "Gentilly" and d["position"] == 0
    assert [x["kind"] for x in r.json()["jobs"]] == ["dest-features"]
    h = p1.get("/api/household").json()
    assert [x["id"] for x in h["destinations"]] == [d["id"], "drive", "paris"]
    # the anchor of the zone cannot be archived; a scope-build follows a zone change
    s = current(p1)
    s["settings"]["search"]["zone"] = {"kind": "isochrone", "destination": d["id"], "minutes": 40}
    r = put(p1, s["settings"], s["revision"])
    assert r.status_code == 200 and [x["kind"] for x in r.json()["jobs"]] == ["scope-build"]
    rev = r.json()["revision"]
    r = p1.delete(f"/api/household/destinations/{d['id']}", headers={**O, "If-Match": f'"{rev}"'})
    assert r.status_code == 409 and r.json()["detail"] == "zone_anchor"
    s = current(p1)
    s["settings"]["search"]["zone"] = {"kind": "departments", "codes": ["92"]}
    rev = put(p1, s["settings"], s["revision"]).json()["revision"]
    sql("UPDATE jobs SET state = 'done'")
    r = p1.delete(f"/api/household/destinations/{d['id']}", headers={**O, "If-Match": f'"{rev}"'})
    assert r.status_code == 200 and r.json()["destination"]["archived_at"]
    assert jobs() == [("dest-features", f'{{"destination_id": "{d["id"]}"}}')]
    h = p1.get("/api/household").json()
    assert [(x["id"], x["position"]) for x in h["destinations"]] == [("drive", 0), ("paris", 1)]
    rev = r.json()["revision"]
    assert p1.put(f"/api/household/destinations/{d['id']}", json=new,
                  headers={**O, "If-Match": f'"{rev}"'}).status_code == 404
    assert p1.delete("/api/household/destinations/d_zzzzzzzz", headers={**O, "If-Match": f'"{rev}"'}).status_code == 404


def test_at_most_six(house):
    p1 = house["p1"]
    rev = current(p1)["revision"]
    new = {"label": "Lieu", "lat": 48.8, "lon": 2.3, "mode": "drive", "role": "info"}
    for _ in range(4):
        r = p1.post("/api/household/destinations", json=new, headers={**O, "If-Match": f'"{rev}"'})
        assert r.status_code == 201
        rev = r.json()["revision"]
    r = p1.post("/api/household/destinations", json=new, headers={**O, "If-Match": f'"{rev}"'})
    assert r.status_code == 422 and "6" in r.json()["errors"][0]["message"]


def test_threshold_and_setup_visible(house):
    p1 = house["p1"]
    s = current(p1)
    s["settings"]["budget"]["rent_max"] = 1500
    s["settings"]["margins"]["collect"]["rent_max"] = 100
    s["settings"]["setup"] = {"done": True}
    r = put(p1, s["settings"], s["revision"])
    assert r.status_code == 200 and r.json()["jobs"] == []
    assert r.json()["settings"]["setup"]["done_at"]
    h = house["p2"].get("/api/household").json()                      # seen at once by every member (no cache)
    assert h["thresholds"]["rent_max"] == 1500 and h["setup"]["done"] is True
    assert current(p1)["updated_by"] == "p1"


def test_jobs_status_places(house):
    p1 = house["p1"]
    s = current(p1)
    s["settings"]["search"]["exclude_departments"] = ["93"]
    assert [x["kind"] for x in put(p1, s["settings"], s["revision"]).json()["jobs"]] == ["scope-build"]
    j = p1.get("/api/household/jobs").json()["jobs"]
    assert j[0]["kind"] == "scope-build" and j[0]["state"] == "pending" and j[0]["payload"] == {}
    assert j[0]["requested_by"] == "p1"
    st = p1.get("/api/household/status").json()
    assert st["jobs"]["pending"] == 1 and st["sources"]["key"] == "sources.enabled"
    assert "bienici" in st["sources"]["known"] and set(st["services"]) == {"enrich", "routing", "journeys"}
    assert st["region"]["id"] == "idf" and "timetable" in st["region"]
    assert {"days_left", "advice"} <= set(st["region"]["timetable"])
    assert st["legacy_basic"]["enabled"] is True


def test_places_offline(house, tmp_path, monkeypatch):
    (tmp_path / "communes_all.json").write_text(
        '{"communes": [{"name": "Saint-Ouen-sur-Seine", "insee": "93070", "postal_codes": ["93400"], '
        '"department": "93", "centroid_lat": 48.91, "centroid_lon": 2.33}, {"name": "Ouenville", "insee": "28999", '
        '"postal_codes": ["28000"], "centroid_lat": 48.0, "centroid_lon": 1.0}]}', encoding="utf-8")
    (tmp_path / "stations.json").write_text(
        '{"stations": [{"name": "Saint-Ouen", "lat": 48.9, "lon": 2.32, "commune": "Saint-Ouen-sur-Seine", '
        '"lines": [{"line": "RER C"}]}]}', encoding="utf-8")
    monkeypatch.setattr(settings_api, "_data_dirs", lambda: [tmp_path / "absent", tmp_path])
    settings_api._places_cache.clear()
    p1 = house["p1"]
    got = p1.get("/api/household/places", params={"q": "saint ouen"}).json()
    assert got["source"] == "offline"
    # exact name first, then the names that start with it; communes before stations at equal rank
    assert [(x["kind"], x["label"]) for x in got["places"]] == [("station", "Saint-Ouen"), ("commune", "Saint-Ouen-sur-Seine")]
    assert got["places"][1]["lat"] == 48.91 and "_keys" not in got["places"][1]
    assert [x["label"] for x in p1.get("/api/household/places", params={"q": "ouen"}).json()["places"]] == \
        ["Ouenville", "Saint-Ouen-sur-Seine", "Saint-Ouen"]
    assert p1.get("/api/household/places", params={"q": "93400"}).json()["places"][0]["insee"] == "93070"
    assert p1.get("/api/household/places", params={"q": "s"}).json()["places"] == []


def test_new_installation_without_row(house, authkit):
    """A base whose settings row is missing: the defaults at revision 0, the first write creates the row."""
    authkit.configure(seed="")
    sql("DELETE FROM household_settings")
    sql("DELETE FROM destinations")
    p1 = house["p1"]
    s = current(p1)
    assert s["revision"] == 0 and s["settings"]["setup"]["done"] is False
    s["settings"]["setup"]["done"] = True
    r = put(p1, s["settings"], 0)
    assert r.status_code == 200 and r.json()["revision"] == 1
    assert p1.get("/api/household").json()["setup"]["done"] is True


def test_timetable_advice_when_the_calendar_ends():
    from datetime import date

    from dash.settings_api import timetable_advice
    today = date(2026, 11, 26)
    assert timetable_advice(None, today) == {"days_left": None, "advice": None}
    assert timetable_advice({"from": "2026-11-01", "to": "2027-01-31"}, today) == {"days_left": 66, "advice": None}
    soon = timetable_advice({"from": "2026-11-01", "to": "2026-12-01"}, today)
    assert soon["days_left"] == 5 and "jusqu'au 2026-12-01" in soon["advice"] and "region build" in soon["advice"]
    over = timetable_advice({"from": "2026-11-01", "to": "2026-11-20"}, today)
    assert over["days_left"] == -6 and "expiré le 2026-11-20" in over["advice"]
