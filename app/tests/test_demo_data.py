"""The demo data (scripts/make_demo_data.py): door-to-door journeys and map lines of the FICTIONAL network, placeholder
photos, dates anchored to --now, the demo household (Bruno's formula, favourites inside the cuts, household criteria
installed and evaluated) and descriptions that agree with the structured fields.

The generator runs three times in a subprocess (same seed; twice with the same --now, once three days later): the
database holds per-destination features for the two demo destinations, the transit one with journeys in the shape
web/dash/adapter.py reads, the map files are in the shape of data/build/, every listing has local pictures where the
dashboard serves them from, the dates follow --now, dashboard.db holds three members and their traces, and the two
runs with the same --now give the same content. One more run with --kind buy: fictional sales (price, co-ownership
charges, property tax unknown for some, kinds of sale) for a household that buys, served by the adapter.
"""
import hashlib
import json
import math
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "make_demo_data.py"
HEX = re.compile(r"^#[0-9a-f]{6}$")
SEED, LISTINGS = 11, 70
NOW = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=3)
PHOTO_URL = re.compile(r"^api/capture/photo/([a-z][a-z0-9]{1,19})/(demo\d{5})/([0-9a-f]{16}\.jpg)$")   # web/dash/capture.py


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(out: Path, now: datetime = NOW) -> float:
    t0 = time.time()
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(out), "--listings", str(LISTINGS), "--seed", str(SEED),
                    "--now", _iso(now)], check=True, cwd=REPO / "app", capture_output=True, timeout=300)
    return time.time() - t0


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    a, b, c = (tmp_path_factory.mktemp(f"demo-{k}") for k in "abc")
    return {"a": a, "b": b, "c": c, "seconds": _run(a), "seconds_b": _run(b), "seconds_c": _run(c, LATER)}


def _rows(db: Path, sql: str) -> list:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def _paris(out: Path) -> list[dict]:
    return [json.loads(d) for (d,) in _rows(out / "var" / "appart.db",
                                            "SELECT data FROM features_dest WHERE destination_id='paris' ORDER BY listing_id")]


def test_generation_is_quick(runs):
    # interpreter start and the whole pipeline (collect, GTFS, timetable, two scans, journeys) included
    assert runs["seconds"] < 30 and runs["seconds_b"] < 30, (runs["seconds"], runs["seconds_b"])


def test_both_destinations_for_every_listing(runs):
    db = runs["a"] / "var" / "appart.db"
    n = _rows(db, "SELECT COUNT(*) FROM features")[0][0]
    per = dict(_rows(db, "SELECT destination_id || '/' || mode, COUNT(*) FROM features_dest GROUP BY 1"))
    assert n > 20 and per == {"drive/drive": n, "paris/transit": n}
    drive = [json.loads(d) for (d,) in _rows(db, "SELECT data FROM features_dest WHERE destination_id='drive'")]
    assert all(isinstance(d["minutes"], (int, float)) and d["minutes"] > 0 for d in drive)
    assert _rows(db, "SELECT COUNT(*) FROM journey_cache2 WHERE destination_id='paris'")[0][0] >= 0.9 * n
    seed = (runs["a"] / "household.toml").read_text(encoding="utf-8")
    assert 'id = "drive"' in seed and 'id = "paris"' in seed and 'mode = "transit"' in seed


def test_journeys_have_the_shape_the_adapter_reads(runs):
    rows = _paris(runs["a"])
    shown = [d[d["headline"]["offpeak"]["mode"]]["offpeak"] for d in rows if d["headline"]["offpeak"]]
    assert len(shown) >= 0.9 * len(rows)
    assert {"version", "service_date", "access_method", "walk_only", "walk_no_bus", "bike", "headline", "bus_near"} <= set(rows[0])
    assert all(d["version"].startswith("20261117/") for d in rows)
    with_bus = 0
    for j in shown:
        legs = j["legs"]
        assert legs[0]["kind"] == "walk" and isinstance(legs[0]["to"], str) and legs[0]["min"] >= 0
        assert legs[-1]["kind"] == "walk" and legs[-1]["to"] is None and legs[-1]["to_dest"] is True
        rides = [l for l in legs if l["kind"] == "ride"]
        assert rides and all(r["mode"] in ("train", "metro", "tram", "bus") and HEX.match(r["color"]) and r["path"]
                             and r["from"] and r["to"] and r["min"] > 0 and r["dep"] and r["arr"] for r in rides)
        assert any(r["mode"] != "bus" for r in rides)                     # a rail line on every journey
        assert 10 <= j["minutes"] <= 150
        assert abs(j["minutes_average"] - (j["walk_min"] + j["wait_min"] + j["ride_min"])) <= 0.5
        with_bus += j["bus_legs"] > 0
    assert with_bus >= 3, "some journeys take a bus to the station"
    assert any(d["bus_near"] for d in rows)


def test_adapter_reads_the_demo_rows(runs, monkeypatch):
    sys.path.insert(0, str(REPO / "web"))
    from appart import readlayer
    from dash import adapter
    dests = [{"id": "drive", "label": "Bureau", "mode": "drive", "role": "score", "geo_rev": 1},
             {"id": "paris", "label": "Centre", "mode": "transit", "role": "score", "geo_rev": 1}]
    ctx = {"dests": dests, "drive": dests[0], "transit": dests[1], "hub": None}
    out = [adapter.adapt(l, ctx) for l in readlayer.load_listings(runs["a"] / "var" / "appart.db")]
    doors = [l["dest"]["paris"] for l in out if l["dest"].get("paris") and l["dest"]["paris"]["door"]]
    assert out and len(doors) >= 0.9 * len(out)
    p = doors[0]["door"]["offpeak"]
    assert isinstance(p["min"], int) and re.match(r"^\d+ min à pied, ", p["via"])
    assert all(isinstance(l["dest"]["drive"]["mid"], (int, float)) for l in out)
    j = next(l["paris"]["journeys"] for l in out if (l.get("paris") or {}).get("journeys"))
    legs = j[j["headline"]["offpeak"]["mode"]]["offpeak"]["legs"]
    assert legs[-1]["to"] == "Centre" and "to_dest" not in legs[-1]          # the alias (ARCHITECTURE.md §6.2) names it


def test_map_lines(runs):
    data = runs["a"] / "data"
    lines = json.loads((data / "lines.geojson").read_text(encoding="utf-8"))
    props = [f["properties"] for f in lines["features"]]
    assert {p["mode"] for p in props} == {"rer", "transilien", "train", "tram", "metro"}
    assert all(p["id"] and p["name"] and HEX.match(p["color"]) and HEX.match(p["text"]) and isinstance(p["slot"], int)
               for p in props)
    assert all(f["geometry"]["type"] == "MultiLineString" and all(len(part) >= 2 for part in f["geometry"]["coordinates"])
               for f in lines["features"])
    bus = json.loads((data / "bus_lines.geojson").read_text(encoding="utf-8"))
    bus_ids = {f["properties"]["id"] for f in bus["features"]}
    assert len(bus_ids) >= 5 and all(HEX.match(f["properties"]["color"]) for f in bus["features"])
    # every line of a journey is drawn on the map: rail lines by name (raillines.lineIds), buses by route id
    names = {p["name"] for p in props}
    for d in _paris(runs["a"]):
        for mode in ("walk_only", "walk_no_bus", "bike"):
            for j in (d.get(mode) or {}).values():
                for leg in (j or {}).get("legs", []):
                    if leg["kind"] == "ride":
                        assert (leg["route_id"] in bus_ids) if leg["mode"] == "bus" else (leg["line"] in names), leg["line"]
        assert all(b["route_id"] in bus_ids for b in d["bus_near"])
    # the station labels of stations.json are those of the map
    stations = json.loads((data / "stations.json").read_text(encoding="utf-8"))["stations"]
    assert names - {"Train V"} <= {l["line"] for s in stations for l in s["lines"]}


def _digest(out: Path) -> str:
    db = out / "var" / "appart.db"
    h = hashlib.sha256()
    for sql in ("SELECT source, source_id, status, rent_cc, surface, lat, lon, first_seen_at FROM listings ORDER BY source, source_id",
                "SELECT listing_id, destination_id, geo_rev, mode, data FROM features_dest ORDER BY listing_id, destination_id",
                "SELECT destination_id, loc_key, version, computed_at, data FROM journey_cache2 ORDER BY destination_id, loc_key"):
        h.update(json.dumps(_rows(db, sql)).encode())
    for name in ("lines.geojson", "bus_lines.geojson", "gtfs/stop_times.txt", "gtfs/stops.txt", "gtfs/routes.txt"):
        h.update((out / "data" / name).read_bytes())
    for sql in ("SELECT * FROM members ORDER BY id", "SELECT * FROM favourites ORDER BY profile, source_id",
                "SELECT * FROM status_history ORDER BY id", "SELECT * FROM listing_state ORDER BY source_id",
                "SELECT * FROM contact_ratings", "SELECT * FROM household_settings", "SELECT * FROM destinations ORDER BY id",
                "SELECT * FROM formulas ORDER BY profile", "SELECT * FROM local_criteria ORDER BY id"):
        h.update(json.dumps(_rows(out / "var" / "dashboard.db", sql)).encode())
    for sql in ("SELECT * FROM criteria_evals ORDER BY listing_id, version",
                "SELECT * FROM analyzer_answers ORDER BY listing_id, ask_fp",
                "SELECT id, description, floors_in_building, air_conditioning, heating FROM listings ORDER BY id"):
        h.update(json.dumps(_rows(out / "var" / "appart.db", sql)).encode())
    photos = out / "var" / "captures" / "photos"
    for p in sorted(photos.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(photos).as_posix().encode() + p.read_bytes())
    h.update((out / "affut.toml").read_bytes())
    return h.hexdigest()


def test_same_seed_same_now_same_content(runs):
    assert _digest(runs["a"]) == _digest(runs["b"])


# ---------------------------------------------------------------------------------------------- photos
def _photo_rows(out: Path) -> list[tuple[str, list[str]]]:
    return [(sid, json.loads(p)) for sid, p in _rows(out / "var" / "appart.db",
                                                      "SELECT source_id, photos FROM listings ORDER BY source_id")]


def test_every_listing_has_local_photos_where_the_dashboard_serves_them(runs):
    out = runs["a"]
    sites = json.loads((REPO / "web" / "dash" / "capture_config.json").read_text(encoding="utf-8"))["sites"]
    sites = set(sites) if isinstance(sites, dict) else {s["id"] for s in sites}
    rows = _photo_rows(out)
    total = 0
    assert rows
    for sid, urls in rows:
        assert 3 <= len(urls) <= 6, (sid, urls)
        for url in urls:
            m = PHOTO_URL.match(url)
            assert m and m.group(1) in sites and m.group(2) == sid, url
            # the path the route get_photo reads: <captures dir>/photos/<site>/<external_id>/<file>
            f = out / "var" / "captures" / "photos" / m.group(1) / sid / m.group(3)
            data = f.read_bytes()
            assert data[:3] == b"\xff\xd8\xff" and 1_000 < len(data) < 64_000, (f, len(data))
            total += len(data)
        index = json.loads((f.parent / "index.json").read_text(encoding="utf-8"))
        assert [e["file"] for e in sorted(index, key=lambda e: e["order"])] == [u.rsplit("/", 1)[1] for u in urls]
        # file name = sha1 of the original address (web/dash/capture.py photo_file); originals on a reserved domain
        assert all(e["file"] == hashlib.sha1(e["url"].encode()).hexdigest()[:16] + ".jpg"
                   and e["url"].startswith("https://img.example.invalid/") and e["kind"] == "gallery" for e in index)
    assert total / sum(len(u) for _, u in rows) < 40_000                     # about 30 KB each


def test_some_listings_have_a_floor_plan(runs):
    db = runs["a"] / "var" / "appart.db"
    plans = _rows(db, "SELECT g.url, l.photos FROM photo_gallery g JOIN listings l ON l.id = g.listing_id WHERE g.kind = 'plan'")
    n = _rows(db, "SELECT COUNT(*) FROM listings")[0][0]
    assert 1 <= len(plans) < n / 2
    assert all(url == json.loads(photos)[-1] for url, photos in plans)        # the plan is the listing's last picture


def test_the_adapter_keeps_the_local_photos(runs):
    sys.path.insert(0, str(REPO / "web"))
    from appart import readlayer
    from dash import adapter
    dests = [{"id": "drive", "label": "Bureau", "mode": "drive", "role": "score", "geo_rev": 1},
             {"id": "paris", "label": "Centre", "mode": "transit", "role": "score", "geo_rev": 1}]
    ctx = {"dests": dests, "drive": dests[0], "transit": dests[1], "hub": None}
    out = [adapter.adapt(l, ctx) for l in readlayer.load_listings(runs["a"] / "var" / "appart.db")]
    assert out and all(l["photos"] and all(PHOTO_URL.match(p) for p in l["photos"]) for l in out)
    assert any(l["plan"] for l in out)


# ---------------------------------------------------------------------------------------------- dates
def test_dates_follow_now(runs):
    db = runs["a"] / "var" / "appart.db"
    last_run = _rows(db, "SELECT MAX(finished_at) FROM runs")[0][0]
    assert _iso(NOW - timedelta(minutes=30)) < last_run < _iso(NOW)           # collected minutes before --now
    first = [r[0] for r in _rows(db, "SELECT first_seen_at FROM listings")]
    assert min(first) >= _iso(NOW - timedelta(days=22)) and max(first) < _iso(NOW)
    week = sum(t >= _iso(NOW - timedelta(days=7)) for t in first)
    assert 0 < week < len(first)                                              # new listings in the last 7 days
    statuses = dict(_rows(db, "SELECT status, COUNT(*) FROM listings GROUP BY status"))
    assert statuses.get("active") and statuses.get("removed")                 # some withdrawn
    dash = runs["a"] / "var" / "dashboard.db"
    times = [r[0] for r in _rows(dash, "SELECT at FROM status_history UNION ALL SELECT at FROM favourites "
                                       "UNION ALL SELECT created_at FROM members")]
    assert all(_iso(NOW - timedelta(days=31)) <= t < _iso(NOW) for t in times)


def test_another_now_shifts_every_date(runs):
    shift = lambda t: _iso(datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ") + (LATER - NOW))
    sql = "SELECT source_id, status, first_seen_at, last_seen_at FROM listings ORDER BY source_id"
    a, c = _rows(runs["a"] / "var" / "appart.db", sql), _rows(runs["c"] / "var" / "appart.db", sql)
    assert [(s, st, shift(f), shift(l)) for s, st, f, l in a] == c
    hist = "SELECT source_id, status, profile, at FROM status_history ORDER BY id"
    a, c = _rows(runs["a"] / "var" / "dashboard.db", hist), _rows(runs["c"] / "var" / "dashboard.db", hist)
    assert [(s, st, p, shift(t)) for s, st, p, t in a] == c


# ---------------------------------------------------------------------------------------------- household
def test_household_of_three_members(runs):
    dash = runs["a"] / "var" / "dashboard.db"
    members = _rows(dash, "SELECT id, display_name, role FROM members ORDER BY created_at")
    assert [(n, r) for _, n, r in members] == [("Alice", "owner"), ("Bruno", "member"), ("Chloé", "viewer")]
    ids = {m[0] for m in members}
    alice, bruno, chloe = (m[0] for m in members)
    dests = _rows(dash, "SELECT id, label, mode FROM destinations ORDER BY position")
    assert dests == [("drive", "Bureau", "drive"), ("paris", "Centre", "transit")]
    settings = json.loads(_rows(dash, "SELECT data FROM household_settings")[0][0])
    assert settings["default_weights"]["drive"] > 0 and settings["default_weights"]["paris"] > 0
    assert settings["budget"]["rent_max"] and settings["setup"]["done"] and settings["search"]["zone"]
    favs = _rows(dash, "SELECT profile, source_id FROM favourites")
    assert {p for p, _ in favs} == {alice, bruno} and len(favs) >= 4
    history = _rows(dash, "SELECT profile, status FROM status_history")
    assert {p for p, _ in history} == {alice, bruno} and {p for p, _ in history} <= ids
    assert len({s for _, s in history}) >= 3
    ratings = _rows(dash, "SELECT rating, profile FROM contact_ratings")
    assert len(ratings) == 1 and ratings[0][1] in ids
    # every trace names a listing of the database
    listed = {r[0] for r in _rows(runs["a"] / "var" / "appart.db", "SELECT source_id FROM listings WHERE source='demo'")}
    traced = {r[0] for r in _rows(dash, "SELECT source_id FROM favourites UNION SELECT source_id FROM listing_state "
                                        "UNION SELECT source_id FROM contact_ratings")}
    assert traced <= listed
    # the oldest active owner is the one the demo mode acts as (web/dash/auth.py _demo_actor)
    first_owner = _rows(dash, "SELECT id FROM members WHERE role = 'owner' AND disabled_at IS NULL "
                              "ORDER BY created_at, id LIMIT 1")[0][0]
    assert first_owner == alice


def test_affut_toml_allows_the_demo_mode(runs):
    from appart import deploy
    d = deploy.load(runs["a"] / "affut.toml", env={})
    assert deploy._is_local(d.public_url) and d.raw["server"]["host"] in deploy.LOCAL_HOSTS
    assert d.raw["server"]["port"] != 8767
    assert d.path("dashboard_db") == (runs["a"] / "var" / "dashboard.db").resolve()
    assert d.path("captures_dir") == (runs["a"] / "var" / "captures").resolve()


# ---------------------------------------------------------------------------------------------- household criteria
CRITERIA = {"x_confort_ete": "weight", "x_boulangerie_a_pied": "weight"}


def test_household_criteria_are_installed_active_and_valid(runs):
    from appart import critlocal
    cdir = runs["a"] / "criteria"
    found = critlocal.discover(cdir)                       # the checks of the real sync: schema, module, permissions
    assert {f["id"]: (f["state"], f["def"]["mode"]) for f in found} == {k: ("active", m) for k, m in CRITERIA.items()}
    assert all(f["version"] and not f["errors"] for f in found), [f["errors"] for f in found]
    rows = _rows(runs["a"] / "var" / "dashboard.db", "SELECT id, version, state, error, removed_at FROM local_criteria")
    assert {r[0]: (r[1], r[2], r[3], r[4]) for r in rows} == {f["id"]: (f["version"], "active", None, None) for f in found}


def test_household_criteria_have_values_on_every_active_listing(runs):
    db = runs["a"] / "var" / "appart.db"
    versions = dict(_rows(runs["a"] / "var" / "dashboard.db", "SELECT id, version FROM local_criteria"))
    active = {r[0] for r in _rows(db, "SELECT id FROM listings WHERE status = 'active'")}
    for cid, mode in CRITERIA.items():
        rows = _rows(db, f"SELECT listing_id, status, value, score, num FROM criteria_evals WHERE version = '{versions[cid]}'")
        assert {r[0] for r in rows} == active and all(r[1] == "ok" for r in rows), cid
        known = [r for r in rows if r[2] != "unknown"]
        assert len(known) >= 0.6 * len(rows), cid
        if mode == "weight":                               # a spread of notes, not one value for everybody
            assert len({r[3] for r in known}) >= 2 and len({r[2] for r in known}) == 2, cid
        else:
            assert len({r[4] for r in known}) >= 5 and all(r[4] > 0 for r in known), cid
    assert not _rows(db, "SELECT COUNT(*) FROM analyzer_calls WHERE n > 0")[0][0]      # no model call


# ---------------------------------------------------------------------------------------------- formulas, favourites
def test_bruno_has_his_own_formula_alice_the_defaults(runs):
    dash = runs["a"] / "var" / "dashboard.db"
    rows = {p: json.loads(s) for p, s, state in _rows(dash, "SELECT profile, settings, state FROM formulas") if state == "settled"}
    names = dict(_rows(dash, "SELECT display_name, id FROM members"))
    assert set(rows) == {names["Bruno"]}                    # Alice: no stored formula, the page's defaults
    bruno = rows[names["Bruno"]]
    js = (REPO / "web" / "static" / "js" / "scoring.js").read_text(encoding="utf-8")
    assert bruno["version"] == int(re.search(r"DEFAULTS = Object\.freeze\(\{\s*version: (\d+)", js).group(1))
    w = bruno["weights"]
    household = json.loads(_rows(dash, "SELECT data FROM household_settings")[0][0])["default_weights"]
    assert w["drive"] >= 1.5 * household["drive"] and w["paris"] <= household["paris"] / 3    # visibly another formula
    assert set(CRITERIA) - {k for k, m in CRITERIA.items() if m == "info"} <= set(w)
    assert any(v for v in bruno["likes"].values())


def test_favourites_and_statuses_are_inside_the_household_cuts(runs):
    dash, db = runs["a"] / "var" / "dashboard.db", runs["a"] / "var" / "appart.db"
    budget = json.loads(_rows(dash, "SELECT data FROM household_settings")[0][0])["budget"]
    traced = {r[0] for r in _rows(dash, "SELECT source_id FROM favourites UNION SELECT source_id FROM listing_state")}
    rows = _rows(db, "SELECT l.source_id, l.status, l.rent_cc, l.surface, l.rooms, l.furnished, f.data FROM listings l "
                     "JOIN features_dest f ON f.listing_id = l.id AND f.destination_id = 'drive'")
    for sid, status, rent, surface, rooms, furnished, drive in rows:
        if sid in traced:
            assert status == "active" and rent <= budget["rent_max"] and surface >= budget["surface_min"], sid
            assert rooms >= budget["rooms_min"] and not furnished and json.loads(drive)["minutes"] <= 45, sid
    assert len(traced) >= 6


# ---------------------------------------------------------------------------------------------- descriptions
HEATING = {"gaz individuel": "Chauffage individuel au gaz.", "électrique": "Chauffage électrique.",
           "collectif": "Chauffage collectif compris dans les charges."}


def test_descriptions_agree_with_the_fields(runs):
    rows = _rows(runs["a"] / "var" / "appart.db",
                 "SELECT source_id, description, property_type, floor, floors_in_building, elevator, year_built, heating, "
                 "cellar, parking, balcony, terrace, air_conditioning FROM listings")
    seen = set()
    for sid, d, ptype, floor, floors, lift, year, heating, cellar, parking, balcony, terrace, ac in rows:
        house = ptype == "house"
        assert (", maison de " in d) == house and (", appartement de " in d) == (not house), sid
        for h, text in HEATING.items():
            assert text not in d or heating == h, (sid, heating)
        assert not (house and heating == "collectif"), sid
        assert ("une cave" in d) == bool(cellar), sid
        assert ("parking" in d or "garage" in d) <= (parking == "yes"), sid
        assert ("balcon" in d) == bool(balcony) and ("terrasse" in d) == bool(terrace), sid
        assert ("Climatisation" in d) == bool(ac), sid
        if year is not None:
            assert f"construit{'e' if house else ''} en {year}." in d, sid
        if "petit immeuble récent" in d:
            assert not house and year is not None and year >= 2000, sid
        if "immeuble ancien" in d or "maison de ville divisée" in d:
            assert not house and (year is None or year < 1950), sid
        if "Au dernier étage" in d:
            assert floor is not None and floor >= 1 and floors == floor, sid
        if house:
            assert floor is None and floors is None and "étage" not in d, sid
        else:
            assert floors is not None and floors >= max(floor, 1), sid
            assert ("rez-de-chaussée" in d) == (floor == 0), sid
            if floor:
                assert (f"et dernier étage" in d) == (floor == floors), sid
                assert ("avec ascenseur" in d) == bool(lift) and ("sans ascenseur" in d) == (not lift), sid
        seen |= {k for k, on in (("through", "traversant" in d or "double exposition" in d), ("ac", ac),
                                 ("top", not house and floor and floor == floors), ("house", house)) if on}
    assert seen == {"through", "ac", "top", "house"}         # each case of the criteria occurs in the demo


# ---------------------------------------------------------------------------------------------- photo order
def test_only_the_plans_look_like_plans_and_other_listings_open_on_a_room(runs):
    from appart import readlayer
    from appart.features import photokind
    out = runs["a"]
    plans = {r[0] for r in _rows(out / "var" / "appart.db", "SELECT url FROM photo_gallery WHERE kind = 'plan'")}
    for _, urls in _photo_rows(out):
        for u in urls:
            if u not in plans:
                m = photokind.measures(out / "var" / "captures" / "photos" / u.split("api/capture/photo/", 1)[1])
                assert photokind.by_rule(m) != "plan", u   # the backend's rule never takes a room for a plan
    # the backend shows a dwelling's plan first by design (features/gallery.py arrange); the others keep their order,
    # the living room first (scripts/demo/photos.py listing_pictures)
    for l in readlayer.load_listings(out / "var" / "appart.db"):
        first = l["photos_kinds"][0]
        assert first == ("plan" if set(l["photos"]) & plans else None), l["source_id"]


# ---------------------------------------------------------------------------------------------- --kind buy
@pytest.fixture(scope="module")
def buy(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo-buy")
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(out), "--listings", str(LISTINGS), "--seed", str(SEED),
                    "--now", _iso(NOW), "--kind", "buy"], check=True, cwd=REPO / "app", capture_output=True, timeout=300)
    return out


def test_buy_listings_are_sales_with_a_price(buy):
    rows = _rows(buy / "var" / "appart.db",
                 "SELECT l.source_id, l.deal, l.price, l.price_kind, l.rent_cc, l.charges, l.surface, l.property_type, "
                 "l.condo_fees_year, l.condo_lots, l.property_tax_year, l.fees_payer, l.fees_pct, l.price_excl_fees, "
                 "l.dpe, l.description, s.kind FROM listings l JOIN sale_kinds s ON s.listing_id = l.id")
    assert len(rows) == _rows(buy / "var" / "appart.db", "SELECT COUNT(*) FROM listings")[0][0] > 20
    for (sid, deal, price, pkind, rent, charges, surface, ptype, condo, lots, tax, payer, pct, excl, dpe, d,
         kind) in rows:
        assert deal == "buy" and pkind == "sale" and price > 0 and rent is None and charges is None and dpe, sid
        if kind == "standard":
            assert 3500 <= price / surface <= 8000, (sid, price / surface)          # the demo area's price per m²
        assert ptype == "flat" or (condo is None and lots is None), sid             # no co-ownership in a house
        # the description states what the fields say
        assert ("Taxe foncière" in d) == (tax is not None) and ("charges annuelles" in d or "Charges de copropriété"
                                                                  in d) == (condo is not None), sid
        assert (payer == "buyer") == (pct is not None) == (excl is not None) == ("à la charge de l'acquéreur" in d), sid
        assert "Dossier complet" not in d and "Libre au 1er" not in d, sid
    assert any(r[8] is not None for r in rows) and any(r[10] is None for r in rows)    # some charges, some tax unknown
    assert {r[16] for r in rows} == {"standard", "viager", "occupied"}                  # the sale_kind cut has work
    assert sum(r[16] == "standard" for r in rows) >= 0.9 * len(rows)


def test_buy_household_buys_and_keeps_plain_sales_inside_its_budget(buy):
    dash, db = buy / "var" / "dashboard.db", buy / "var" / "appart.db"
    settings = json.loads(_rows(dash, "SELECT data FROM household_settings")[0][0])
    assert settings["search"]["kind"] == "buy" and settings["finance"]["rate_pct"] > 0
    b = settings["budget"]
    assert b["price_max"] and b["rent_max"] is None
    traced = {r[0] for r in _rows(dash, "SELECT source_id FROM favourites UNION SELECT source_id FROM listing_state")}
    rows = _rows(db, "SELECT l.source_id, l.status, l.price, l.surface, l.rooms, s.kind, f.data FROM listings l "
                     "JOIN sale_kinds s ON s.listing_id = l.id "
                     "JOIN features_dest f ON f.listing_id = l.id AND f.destination_id = 'drive'")
    for sid, status, price, surface, rooms, kind, drive in rows:
        if sid in traced:
            assert status == "active" and price <= b["price_max"] and kind == "standard", sid
            assert surface >= b["surface_min"] and rooms >= b["rooms_min"] and json.loads(drive)["minutes"] <= 45, sid
    assert len(traced) >= 6


def test_the_adapter_serves_the_sales(buy):
    sys.path.insert(0, str(REPO / "web"))
    from appart import readlayer
    from dash import adapter
    dests = [{"id": "drive", "label": "Bureau", "mode": "drive", "role": "score", "geo_rev": 1},
             {"id": "paris", "label": "Centre", "mode": "transit", "role": "score", "geo_rev": 1}]
    ctx = {"dests": dests, "drive": dests[0], "transit": dests[1], "hub": None}
    out = [adapter.adapt(l, ctx) for l in readlayer.load_listings(buy / "var" / "appart.db", kind="buy")]
    assert out and all(l["deal"] == "buy" and l["price"] > 0 and l["price_kind"] == "sale" and l["price_m2"]
                       and l["rent"] is None and l["sale_kind"] in adapter.SALE_KINDS for l in out)
    assert any(l["sale_kind_reason"] for l in out if l["sale_kind"] != "standard")
    assert any(l["condo_fees_year"] for l in out) and any(l["property_tax_year"] is None for l in out)


# ------------------------------------------------------------------------------------ synthetic driving isochrones
def _script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_demo_data_iso", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _km_ring(mod, ring):
    kx = mod._kx(mod.WORKPLACE["lat"])
    return [((lo - mod.WORKPLACE["lon"]) * kx, (la - mod.WORKPLACE["lat"]) * mod.KY) for lo, la in ring]


def _crosses(p1, p2, p3, p4) -> bool:
    d = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return d(p1, p2, p3) * d(p1, p2, p4) < 0 and d(p3, p4, p1) * d(p3, p4, p2) < 0


def _simple(pts) -> bool:
    n = len(pts) - 1
    segs = [(pts[i], pts[i + 1]) for i in range(n)]
    return not any(_crosses(*segs[i], *segs[j]) for i in range(n) for j in range(i + 2, n) if not (i == 0 and j == n - 1))


def test_isochrones_are_two_nested_simple_irregular_polygons(runs):
    mod = _script()
    doc = json.loads((runs["a"] / "data" / "iso_drive.geojson").read_text(encoding="utf-8"))
    feats = {f["properties"]["rush_min"]: f for f in doc["features"]}
    assert sorted(feats) == [30, 45] and all(f["geometry"]["type"] == "Polygon" for f in feats.values())
    rings = {m: feats[m]["geometry"]["coordinates"][0] for m in feats}
    assert all(r[0] == r[-1] and len(r) > 100 for r in rings.values())
    km = {m: _km_ring(mod, r) for m, r in rings.items()}
    assert all(_simple(p) for p in km.values())
    # nesting: every vertex of the 30 minute outline is inside the 45 minute one (both are star-shaped around the workplace)
    inside = lambda pt, poly: sum((a[1] > pt[1]) != (b[1] > pt[1]) and pt[0] < a[0] + (pt[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
                                  for a, b in zip(poly, poly[1:])) % 2 == 1
    assert all(inside(p, km[45]) for p in km[30])
    for minutes, expect in ((30, mod.COVERAGE_RADIUS_KM * 0.6), (45, mod.COVERAGE_RADIUS_KM)):
        radii = [math.hypot(*p) for p in km[minutes][:-1]]
        mean = sum(radii) / len(radii)
        assert abs(mean - expect) < 0.05 * expect                       # same reach as the former discs
        sd = (sum((r - mean) ** 2 for r in radii) / len(radii)) ** 0.5
        assert sd / mean > 0.06, "the outline is a circle"
        assert max(radii) > 1.2 * min(radii)


def test_isochrones_are_deterministic_for_a_seed():
    mod = _script()
    assert mod.iso_rings() == mod.iso_rings() and mod.iso_radii("a") == mod.iso_radii("a")
    assert mod.iso_radii("a") != mod.iso_radii("b")
    r30, r45 = mod.iso_radii("b")
    assert all(a < 0.91 * b for a, b in zip(r30, r45))


def test_listing_drive_times_agree_with_the_outlines(runs):
    mod = _script()
    rows = _rows(runs["a"] / "var" / "appart.db", "SELECT lat, lon, data FROM listings l JOIN features_dest f "
                 "ON f.listing_id = l.id AND f.destination_id = 'drive' WHERE lat IS NOT NULL")
    assert rows
    for lat, lon, data in rows:
        minutes = json.loads(data)["minutes"]
        assert (minutes <= 30) == mod.in_zone(lat, lon, 30) and (minutes <= 45) == mod.in_zone(lat, lon, 45)
    scope = json.loads((runs["a"] / "data" / "communes_scope.json").read_text(encoding="utf-8"))["communes"]
    shares = [c["share_inside_zone"] for c in scope]
    assert scope and all(0.0 <= x <= 1.0 for x in shares) and max(shares) == 1.0 and min(shares) < 0.5   # real shares
