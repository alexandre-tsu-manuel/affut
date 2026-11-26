"""The region (appart/region.py): validation of the presets and of a custom region, and the data pipeline on a tiny
synthetic network outside Île-de-France (GTFS written here, no network, no routing engine)."""
import io
import json
import zipfile

import pytest

from appart import config, deploy, household, region

# A fictional network: three rail stations on line R1, one tram line T1 meeting it at "Gare Centrale", one bus route
# (ignored by the rail-like layers). Coordinates in an empty area, made up.
STATIONS = {"SA": ("Alpha", 45.000, 5.000), "SB": ("Beta", 45.010, 5.020), "SC": ("Gare Centrale", 45.020, 5.040),
            "SD": ("Delta", 45.030, 5.010)}


def _csv(rows):
    return "\n".join(",".join(str(v) for v in r) for r in rows) + "\n"


def _hm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def gtfs_zip() -> bytes:
    stops = [("stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station")]
    for sid, (name, lat, lon) in STATIONS.items():
        stops.append((sid, name, lat, lon, 1, ""))
        stops.append((f"P{sid}", name, lat, lon, 0, sid))
    stops.append(("BUS1", "Arrêt-Exemple", 45.005, 5.005, 0, ""))
    routes = [("route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_color",
               "route_text_color"),
              ("R1", "AG", "R1", "Ligne R1", 2, "0055AA", "FFFFFF"),
              ("T1", "AG", "T1", "Tram T1", 0, "AA5500", "FFFFFF"),
              ("B1", "AG", "12", "Bus 12", 3, "888888", "000000")]
    trips = [("route_id", "service_id", "trip_id", "direction_id")]
    times = [("trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "pickup_type",
              "drop_off_type")]
    patterns = {("R1", "0"): ["PSA", "PSB", "PSC"], ("R1", "1"): ["PSC", "PSB", "PSA"],
                ("T1", "0"): ["PSD", "PSC"], ("B1", "0"): ["BUS1", "PSA"]}
    n = 0
    for (route, direction), seq in patterns.items():
        step = 15 if route == "R1" else 20
        for start in range(6 * 60, 20 * 60, step):
            n += 1
            tid = f"{route}-{direction}-{n}"
            trips.append((route, "WK", tid, direction))
            for i, stop in enumerate(seq):
                t = _hm(start + 6 * i)
                times.append((tid, t, t, stop, i + 1, 0, 0))
    calendar = [("service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                 "start_date", "end_date"), ("WK", 1, 1, 1, 1, 1, 0, 0, "20200101", "20391231")]
    agency = [("agency_id", "agency_name", "agency_url", "agency_timezone"),
              ("AG", "Réseau-Exemple", "https://example.invalid", "Europe/Paris")]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, rows in (("agency.txt", agency), ("stops.txt", stops), ("routes.txt", routes),
                           ("trips.txt", trips), ("stop_times.txt", times), ("calendar.txt", calendar)):
            z.writestr(name, _csv(rows))
    return buf.getvalue()


def communes_geojson() -> dict:
    def square(x0, y0, x1, y1):
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}
    feats = [{"type": "Feature", "geometry": square(4.99, 44.99, 5.03, 45.015),
              "properties": {"nom": "Commune-Une", "code": "99001", "codesPostaux": ["99100"],
                             "codeDepartement": "99", "population": 1000}},
             {"type": "Feature", "geometry": square(5.0, 45.015, 5.05, 45.04),
              "properties": {"nom": "Commune-Deux", "code": "99002", "codesPostaux": ["99200"],
                             "codeDepartement": "99", "population": 2000}}]
    return {"type": "FeatureCollection", "features": feats}


CUSTOM = {
    "id": "demo", "label": "Région-Exemple", "country": "ZZ", "timezone": "Europe/Paris", "departments": ["99"],
    "osm": {"extract_url": "osm/extract.osm.pbf"},
    "gtfs": [{"id": "demo", "url": "gtfs.zip", "id_prefix": "", "line_labels": "generic"}],
    "journeys": {"service_date": "auto"},
    "map": {"center": [5.02, 45.01], "zoom": 12, "emphasis_lines": []},
    "hubs": {"Centrale": {"stations": ["Gare Centrale"], "keys": ["Centrale"], "weight": 1.0}},
}

SEED = {"schema": 1, "name": "Foyer-Exemple",
        "search": {"zone": {"kind": "isochrone", "destination": "drive", "minutes": 30}, "exclude_departments": [],
                   "furnished": False, "shared": False},
        "destinations": [{"id": "drive", "label": "Lieu-Exemple", "lat": 45.012, "lon": 5.018, "mode": "drive",
                          "members": [], "max_minutes": 30, "role": "score"}]}


def make_cfg(tmp_path, preset="custom", custom=CUSTOM, packs=()):
    doc = {"schema": 1,
           "paths": {"var_dir": str(tmp_path / "var"), "data_dir": "data", "routing_dir": "routing"},
           "region": {"preset": preset, "packs": list(packs)}, "household": SEED}
    if preset == "custom":
        doc["region"]["custom"] = custom
    p = tmp_path / "affut.toml"
    p.write_text(deploy.dump_toml(doc), encoding="utf-8")
    d = deploy.load(p, env={})
    h = household.load(d)
    return config.Config(raw=config.layered_raw(d, h), base=config.APP_DIR, deploy=d, household=h)


def test_idf_preset_is_valid(tmp_path):
    d = make_cfg(tmp_path, preset="idf", packs=("fr",)).deploy
    reg = region.load(d)
    assert reg["id"] == "idf"
    assert region.validate(reg) == []


def test_custom_region_is_valid_and_paths_resolve(tmp_path):
    cfg = make_cfg(tmp_path)
    reg = region.load(cfg.deploy)
    assert region.validate(reg) == []
    assert reg["gtfs"][0]["url"] == str((tmp_path / "gtfs.zip").resolve())
    assert region.anchor(cfg)["id"] == "drive"
    assert region.zone_minutes(cfg) == 30
    assert region.rush_file(cfg, reg) is None                     # absent: the published uniform multiplier


def test_validate_reports_errors():
    bad = dict(CUSTOM, gtfs=[{"id": "a", "url": "x.zip", "line_labels": "other"}, {"id": "a", "url": "y.zip"}],
               journeys={"service_date": "next week"}, map={"center": [500, 45]},
               hubs_fallback={"Centrale>Nowhere": 3})
    del bad["departments"]
    paths = {e["path"] for e in region.validate(bad)}
    assert {"departments", "gtfs.0.line_labels", "gtfs.1.id", "journeys.service_date", "map.center"} <= paths
    assert any(p.startswith("hubs_fallback") for p in paths)
    assert region.validate("not a table")


def test_an_invalid_custom_region_is_refused_at_load(tmp_path):
    """ARCHITECTURE.md §5.1: an invalid [region.custom] is a ConfigError of deploy.load, with the path under
    region.custom."""
    bad = dict(CUSTOM, journeys={"service_date": "next week"})
    del bad["departments"]
    with pytest.raises(deploy.ConfigError) as e:
        make_cfg(tmp_path, custom=bad)
    paths = {x["path"] for x in e.value.errors}
    assert {"region.custom.departments", "region.custom.journeys.service_date"} <= paths


def test_unknown_step_is_refused(tmp_path):
    with pytest.raises(ValueError):
        region.build(make_cfg(tmp_path), ["stations", "teleport"])


def test_pipeline_on_a_synthetic_network(tmp_path):
    (tmp_path / "gtfs.zip").write_bytes(gtfs_zip())               # [[gtfs]] url: a local path, nothing downloaded
    cdir = tmp_path / "data" / "raw" / "communes"
    cdir.mkdir(parents=True)
    (cdir / "communes-99.geojson").write_text(json.dumps(communes_geojson()), encoding="utf-8")
    cfg = make_cfg(tmp_path)

    rep = region.build(cfg, ["lines", "stations", "gtfs"])          # run in the canonical order whatever is asked
    assert list(rep["steps"]) == ["gtfs", "stations", "lines"]
    assert all(s["ok"] for s in rep["steps"].values()), rep
    assert (tmp_path / "data" / "raw" / "gtfs" / "demo" / "stop_times.txt").is_file()

    doc = json.loads((tmp_path / "data" / "stations.json").read_text(encoding="utf-8"))
    meta, stations = doc["meta"], {s["name"]: s for s in doc["stations"]}
    assert meta["coverage_center"] == {"lat": 45.012, "lon": 5.018}
    assert meta["coverage_radius_km"] == meta["workplace_radius_km"] > 0
    assert meta["region"] == "demo" and meta["count"] == 4
    assert set(stations) == {"Alpha", "Beta", "Gare Centrale", "Delta"}
    assert not (tmp_path / "data" / "workplace.json").exists()
    alpha = stations["Alpha"]
    assert alpha["commune"] == "Commune-Une" and alpha["insee"] == "99001"
    assert stations["Delta"]["insee"] == "99002"
    r1 = next(l for l in alpha["lines"] if l["line"] == "R1")
    assert r1["mode"] == "rail"
    # 56 departures a day each way (06:00-20:00 every 15 min): 8 in the 07:00-09:00 window, 24 in 10:00-16:00
    assert r1["trains_per_hour_to_paris_am_peak"] == 4.0
    assert r1["trains_per_hour_to_paris_off_peak"] == 4.0
    assert r1["direct_minutes_to_hubs"]["Centrale"]["minutes_typical"] == 12
    assert {l["line"] for l in stations["Gare Centrale"]["lines"]} == {"R1", "T1"}
    assert "Centrale" not in next(l for l in stations["Gare Centrale"]["lines"] if l["line"] == "R1")[
        "direct_minutes_to_hubs"]
    assert set(meta["modes_included"]) == {"rail", "tram"}

    lines = json.loads((tmp_path / "data" / "lines.geojson").read_text(encoding="utf-8"))
    by = {f["properties"]["short"]: f["properties"] for f in lines["features"]}
    assert set(by) == {"R1", "T1"}                                  # the bus route is not a rail-like line
    assert by["R1"]["mode"] == "rail" and by["R1"]["color"] == "#0055aa" and by["R1"]["km"] > 0
    assert by["T1"]["mode"] == "tram"

    # files on disk: the gtfs step does not fetch again
    assert region.build(cfg, ["gtfs"])["steps"]["gtfs"]["detail"] == "demo: on disk"


def test_context_step_skips_without_the_french_pack(tmp_path):
    rep = region.build(make_cfg(tmp_path), ["context"])
    assert rep["steps"]["context"]["detail"].startswith("skipped")


def test_scope_from_a_given_isochrone(tmp_path):
    """The second half of the scope step (the isochrone itself needs the routing engine): communes cut by the zone."""
    import sys
    sys.path.insert(0, str(config.APP_DIR / "scripts"))
    try:
        import build_scope
    finally:
        sys.path.pop(0)
    cdir = tmp_path / "data" / "raw" / "communes"
    cdir.mkdir(parents=True)
    (cdir / "communes-99.geojson").write_text(json.dumps(communes_geojson()), encoding="utf-8")
    zone = {"type": "Polygon", "coordinates": [[[4.98, 44.98], [5.02, 44.98], [5.02, 45.01], [4.98, 45.01],
                                                [4.98, 44.98]]]}
    (tmp_path / "routing").mkdir()
    (tmp_path / "routing" / "iso_drive.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": zone,
                                                    "properties": {"rush_min": 30}}]}), encoding="utf-8")
    res = build_scope.build(tmp_path / "data", tmp_path / "routing", 30, ["99"], (), {"id": "drive"}, "ZZ",
                            download=False)
    assert (res["scope"], res["all"]) == (1, 2)
    scope = json.loads((tmp_path / "data" / "communes_scope.json").read_text(encoding="utf-8"))
    c = scope["communes"][0]
    assert c["insee"] == "99001" and scope["meta"]["zone"]["destination"] == "drive"
    assert 0.55 < c["share_inside_zone"] < 0.65                      # 0.03 x 0.02 of 0.04 x 0.025 = 0.6
    every = json.loads((tmp_path / "data" / "communes_all.json").read_text(encoding="utf-8"))["communes"]
    assert {x["insee"] for x in every} == {"99001", "99002"} and every[0]["polygons"]
    with pytest.raises(SystemExit):
        build_scope.build(tmp_path / "data", tmp_path / "routing", 45, ["99"], download=False)
