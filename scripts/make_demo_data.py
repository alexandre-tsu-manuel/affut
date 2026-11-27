"""Deterministic demo data for Affût: reference geography, a configuration and a small database of FICTIONAL listings.

Used by the test suites (reference files only, see app/tests/conftest.py) and as a "demo mode" for a first look at
the dashboard without collecting anything. Nothing here comes from a real listing: titles, descriptions, rents,
surfaces and positions are drawn from a seeded random generator. The geography is generic: commune names, codes and
rounded centroids of Île-de-France (scripts/demo/reference.json), synthetic commune contours (Voronoi cells of the
centroids), a FICTIONAL rail network (invented stations, lines, frequencies and ride times; only the hub stations keep
the names that regions/idf/region.toml refers to), and a demo "workplace" at La Défense (a public business district,
not anybody's address).

    cd app && uv run python ../scripts/make_demo_data.py --out ../demo            # reference files + config + databases
    cd app && uv run python ../scripts/make_demo_data.py --out /tmp/x --reference-only
    cd app && uv run python ../scripts/make_demo_data.py --out ../demo/build-buy --kind buy   # a household that buys
    scripts/run_demo.sh                                                          # build in a temp dir and serve it

Dates: the dataset is anchored to "now" (the last collection ran minutes ago, listings appear over the last three
weeks, some of them in the last 7 days, some withdrawn). `--now 2026-11-20T09:00:00Z` fixes the anchor: same --seed,
same --now, same content (the tests use it).

Output (under --out):
    config.toml                 backend configuration pointing at the files below (routing, journeys, mail off)
    data/workplace.json, data/stations.json, data/communes_all.json, data/communes_scope.json,
    data/iso_drive.geojson
    var/appart.db               a few hundred fictional listings with their computed features (unless --reference-only):
                                per-destination features (features_dest) of the demo household's two destinations,
                                `drive` (car, demo workplace) and `paris` (public transport, door to door), and the
                                journey cache (journey_cache2); descriptions written from the structured fields (heating,
                                cellar, parking, outdoor, floor and lift, building age, house or flat never contradict
                                them); the evaluations of the household criteria (criteria_evals, analyzer_answers)
    household.toml              the demo household as an affut.toml [household] seed (same ids as web/tests/authkit.py)
    affut.toml                  a complete installation file for the demo web app: localhost on --port, demo mode
                                allowed (AFFUT_AUTH_MODE=none), paths under this directory, the household seed with a
                                budget and non-zero default weights for both destinations
    criteria/<slug>/            the household's own criteria (unless --reference-only): two examples of
                                examples/criteria/ (DEMO_CRITERIA: confort_ete and boulangerie_a_pied, both in the
                                score), switched on, synced and evaluated by the real code (critlocal.sync,
                                critrun.run) with no model call, so the page shows their values
    var/dashboard.db            the demo household (unless --reference-only): three members (owner Alice, member
                                Bruno, viewer Chloé), Bruno's own scoring formula (Alice keeps the defaults),
                                favourites and shared statuses with their authors on listings inside the household's
                                cuts and well ranked (ranked_listings), a shared rating, the criteria (local_criteria)
    var/captures/photos/        placeholder pictures of every listing (scripts/demo/photos.py: flat-colour interiors
                                drawn in code, one floor plan for some listings), in the layout of uploaded pictures
                                (app/appart/photosrc.py), served at api/capture/photo/<site>/<id>/<file>. A listing
                                with a plan opens on it (features/gallery.py arrange puts plans first, by design); the
                                others open on their living room
    data/gtfs/                  GTFS of the FICTIONAL network: the rail lines of reference.json (branches drawn from
                                their stations), an extra regional train ("Train V") and two bus routes per commune
                                where listings are drawn; invented colours, timetables derived from distances
    data/transit/               timetable and profile of `paris`, built by the real code (features/journeys.py)
    data/lines.geojson, data/bus_lines.geojson   map courses of the rail and bus lines (shapes of data/build/)

--kind buy: the same drawn dwellings as FICTIONAL sales (deal "buy": price with agency fees, fees payer, co-ownership
charges per year and lots of a flat, property tax unknown for some, DPE; a few viager or sold with a tenant, read by
features/buyrules.py into sale_kinds) for a household that buys (search.kind "buy", budget price_max, finance with a
rate); favourites and statuses on plain sales inside the price cut. Without --kind, the rental demo, unchanged.

The journeys go through the real pipeline: journeys.build on the generated GTFS, then compute.refresh_journeys
(walking times: straight-line estimates, no routing engine). Same --seed, same database content.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP_DIR = REPO / "app"
REFERENCE = Path(__file__).resolve().parent / "demo" / "reference.json"
GENERATED = "2026-11-01"           # date stamped in the reference files (they do not depend on --now)
DAYS = 21                           # simulated days of collection, the last one ending a few minutes before --now
LAST_RUN_MIN = 12                   # the last collection starts this many minutes before --now

# Demo workplace: the esplanade of La Défense (a public place, chosen for the demo only).
WORKPLACE = {"address": "Esplanade de La Défense (lieu de démonstration)", "lat": 48.8920, "lon": 2.2370,
             "commune": "Puteaux", "insee": "92062", "postal_code": "92800",
             "geocoding": "demo", "source": {"dataset": "demo", "note": "fictional workplace of the demo data"}}
WORKPLACE_RADIUS_KM = 15.0
COVERAGE_RADIUS_KM = 26.0     # mean radius of the synthetic "45-minute driving zone" around the demo workplace
ISO_SEED = "demo-isochrones"  # the zones do not depend on --seed (like the network): one outline for every demo


# ----------------------------------------------------------------------------------------------- geometry helpers
def _kx(lat: float) -> float:
    return 111.32 * math.cos(math.radians(lat))


KY = 110.57


def km_between(lat1, lon1, lat2, lon2) -> float:
    return math.hypot((lat2 - lat1) * KY, (lon2 - lon1) * _kx((lat1 + lat2) / 2))


# ------------------------------------------------------------------------------------- synthetic driving isochrones
def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def iso_radii(seed: str = ISO_SEED, n: int = 240) -> tuple[list[float], list[float]]:
    """Radii in km, at n equally spaced bearings (counter-clockwise from east), of the 30 and 45 minute driving zones
    around the workplace. Star-shaped around it, so a ring never crosses itself. What shapes them, all drawn from
    `seed`: a handful of fast axes (reach further, in narrow lobes like motorways), a river-like barrier (a band of
    bearings where the reach is pulled in, but for one bridge), slow sectors between the axes, a few low harmonics
    and a small-scale ripple. The 30 minute radius stays under 0.9 of the 45 minute one; the mean radius of the 45
    minute zone is COVERAGE_RADIUS_KM, that of the 30 minute one 0.6 of it (what the former discs were)."""
    rng = random.Random(seed)
    n_axes = 5
    base = rng.uniform(0, 2 * math.pi)
    axes = [(base + 2 * math.pi * k / n_axes + rng.uniform(-0.28, 0.28), rng.uniform(0.08, 0.14),
             rng.uniform(0.2, 0.36)) for k in range(n_axes)]                  # (bearing, half-width rad, gain)
    barrier = rng.uniform(0, 2 * math.pi)
    b_width, b_depth = rng.uniform(0.35, 0.5), rng.uniform(0.09, 0.14)
    bridge = (barrier + rng.uniform(-0.12, 0.12), 0.05, 0.1)
    harm = [(h, rng.uniform(0.0, 0.04) / h ** 0.5, rng.uniform(0, 2 * math.pi)) for h in range(2, 6)]
    ripple = [(h, rng.uniform(0.004, 0.012), rng.uniform(0, 2 * math.pi)) for h in range(7, 19)]
    ripple30 = [(h, a, rng.uniform(0, 2 * math.pi)) for h, a, _ in ripple]
    harm30 = [(h, a * 1.2, rng.uniform(0, 2 * math.pi)) for h, a, _ in harm]
    thetas = [2 * math.pi * i / n for i in range(n)]

    def shape(t: float, lobes: float, harmonics, rip) -> float:
        v = 0.72
        v += sum(g * lobes * math.exp(-0.5 * (_wrap(t - a) / w) ** 2) for a, w, g in axes)
        v -= b_depth * math.exp(-0.5 * (_wrap(t - barrier) / b_width) ** 2)
        v -= b_depth * math.exp(-0.5 * (_wrap(t - barrier - math.pi) / b_width) ** 2) * 0.6    # the river runs both ways
        v += bridge[2] * math.exp(-0.5 * (_wrap(t - bridge[0]) / bridge[1]) ** 2) * lobes
        v += sum(a * math.cos(h * t + ph) for h, a, ph in harmonics)
        v += sum(a * math.cos(h * t + ph) for h, a, ph in rip)
        return max(v, 0.35)

    def scaled(vals: list[float], mean_km: float) -> list[float]:
        k = mean_km / (sum(vals) / len(vals))
        return [v * k for v in vals]

    r45 = scaled([shape(t, 1.0, harm, ripple) for t in thetas], COVERAGE_RADIUS_KM)
    r30 = scaled([shape(t, 0.8, harm30, ripple30) for t in thetas], COVERAGE_RADIUS_KM * 0.6)
    r30 = [min(a, 0.9 * b) for a, b in zip(r30, r45)]
    r30 = [(r30[i - 1] + 2 * r30[i] + r30[(i + 1) % n]) / 4 for i in range(n)]       # soften the places where the cap bit
    return r30, r45


def iso_rings(seed: str = ISO_SEED, n: int = 240) -> dict[int, list[list[float]]]:
    """{30: ring, 45: ring} of [lon, lat] (closed, counter-clockwise, 5 decimals) around the workplace."""
    kx = _kx(WORKPLACE["lat"])
    out = {}
    for minutes, radii in zip((30, 45), iso_radii(seed, n)):
        ring = [[round(WORKPLACE["lon"] + r * math.cos(2 * math.pi * i / len(radii)) / kx, 5),
                 round(WORKPLACE["lat"] + r * math.sin(2 * math.pi * i / len(radii)) / KY, 5)]
                for i, r in enumerate(radii)]
        out[minutes] = ring + ring[:1]
    return out


_ISO_CACHE: dict = {}


def _iso_km() -> tuple[list[float], list[float]]:
    if "r" not in _ISO_CACHE:
        _ISO_CACHE["r"] = iso_radii()
    return _ISO_CACHE["r"]


def in_zone(lat: float, lon: float, minutes: int = 45) -> bool:
    """Is the point inside the synthetic driving zone (30 or 45 minutes)?"""
    return drive_minutes(lat, lon) <= minutes


def drive_minutes(lat: float, lon: float) -> float:
    """Rush-hour drive time to the workplace implied by the two outlines: piecewise linear in the distance along
    each bearing (3 min next to the workplace, 30 on the inner outline, 45 on the outer one, then the same slope), so
    a listing is inside the 30 minute zone exactly when it is shown at most 30 minutes by car."""
    x, y = (lon - WORKPLACE["lon"]) * _kx(WORKPLACE["lat"]), (lat - WORKPLACE["lat"]) * KY
    r30s, r45s = _iso_km()
    n = len(r30s)
    f = (math.atan2(y, x) % (2 * math.pi)) / (2 * math.pi) * n
    i, w = int(f) % n, f - int(f)
    a30, a45 = r30s[i] * (1 - w) + r30s[(i + 1) % n] * w, r45s[i] * (1 - w) + r45s[(i + 1) % n] * w
    r = math.hypot(x, y)
    if r <= a30:
        return round(3 + 27 * r / a30, 1)
    return round(30 + 15 * (r - a30) / (a45 - a30), 1)


def _clip(poly: list, a: tuple, b: tuple) -> list:
    """Keep the half-plane of points closer to site a than to site b (local km coordinates)."""
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    nx, ny = b[0] - a[0], b[1] - a[1]
    side = lambda p: (p[0] - mx) * nx + (p[1] - my) * ny       # <= 0: a's side
    out = []
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        sp, sq = side(p), side(q)
        if sp <= 0:
            out.append(p)
        if (sp <= 0) != (sq <= 0):
            t = sp / (sp - sq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out


def voronoi_cells(sites: list[tuple[float, float]], radius_km: float = 7.0) -> list[list[tuple[float, float]]]:
    """One convex cell (lat, lon ring, closed) per site: its Voronoi cell, cut to a disc of radius_km."""
    lat0 = sum(s[0] for s in sites) / len(sites)
    kx = _kx(lat0)
    pts = [((lon * kx), (lat * KY)) for lat, lon in sites]
    cells = []
    for i, a in enumerate(pts):
        poly = [(a[0] + radius_km * math.cos(2 * math.pi * k / 24), a[1] + radius_km * math.sin(2 * math.pi * k / 24))
                for k in range(24)]
        for j, b in enumerate(pts):
            if i != j and math.hypot(b[0] - a[0], b[1] - a[1]) < 2 * radius_km:
                poly = _clip(poly, a, b)
                if not poly:
                    break
        ring = [(round(y / KY, 5), round(x / kx, 5)) for x, y in poly]
        cells.append(ring + ring[:1])
    return cells


# ----------------------------------------------------------------------------------------------- reference files
def _share_inside(ring: list[tuple[float, float]], n: int = 14) -> float:
    """Share of a commune's cell (convex ring of (lat, lon)) that lies inside the 45 minute zone, by a regular grid."""
    lats, lons = [p[0] for p in ring], [p[1] for p in ring]
    pts = [(la, lo) for la in (min(lats) + (max(lats) - min(lats)) * (i + 0.5) / n for i in range(n))
           for lo in (min(lons) + (max(lons) - min(lons)) * (j + 0.5) / n for j in range(n))]
    kx = _kx(WORKPLACE["lat"])
    xy = [((lo - lons[0]) * kx, (la - lats[0]) * KY) for la, lo in pts]
    cell = [((p[1] - lons[0]) * kx, (p[0] - lats[0]) * KY) for p in ring]
    cell = cell[:-1] if cell[0] == cell[-1] else cell
    ccw = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(cell, cell[1:] + cell[:1])) > 0
    inside = [(la, lo) for (la, lo), (x, y) in zip(pts, xy)
              if all((((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])) >= 0) == ccw
                     for a, b in zip(cell, cell[1:] + cell[:1]))]
    if not inside:
        return 1.0 if in_zone(sum(lats) / len(lats), sum(lons) / len(lons)) else 0.0
    return round(sum(in_zone(la, lo) for la, lo in inside) / len(inside), 3)


def build_reference(out: Path) -> dict:
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))
    data = out / "data"
    data.mkdir(parents=True, exist_ok=True)
    communes = ref["communes"]
    cells = voronoi_cells([(c["lat"], c["lon"]) for c in communes])
    all_rows, scope_rows = [], []
    for c, ring in zip(communes, cells):
        lons, lats = [p[1] for p in ring], [p[0] for p in ring]
        row = {"name": c["name"], "insee": c["insee"], "postal_codes": c["postal_codes"], "department": c["department"],
               "centroid_lat": c["lat"], "centroid_lon": c["lon"],
               "bbox": [min(lons), min(lats), max(lons), max(lats)],
               "polygons": [[[[lon, lat] for lat, lon in ring]]]}
        all_rows.append(row)
        share = _share_inside(ring)
        if c["scope"]:      # the list stays the one of reference.json (other tests pin it); share_inside_zone is real
            scope_rows.append({"name": c["name"], "insee": c["insee"], "postal_codes": c["postal_codes"],
                               "department": c["department"], "population": None,
                               "centroid_lat": c["lat"], "centroid_lon": c["lon"], "share_inside_zone": share,
                               "stations": []})
    meta = {"generated": GENERATED, "demo": True,
            "source": "scripts/make_demo_data.py: names and codes from scripts/demo/reference.json, synthetic contours"}
    _dump(data / "communes_all.json", {"meta": dict(meta, count=len(all_rows)), "communes": all_rows})
    _dump(data / "communes_scope.json", {"meta": dict(meta, rule="demo search area"), "communes": scope_rows})

    stations = []
    for s in ref["stations"]:
        s = dict(s)
        s["distance_to_workplace_km"] = round(km_between(s["lat"], s["lon"], WORKPLACE["lat"], WORKPLACE["lon"]), 2)
        stations.append(s)
    _dump(data / "stations.json", {"meta": {"generated": GENERATED, "demo": True, "workplace_radius_km": WORKPLACE_RADIUS_KM,
                                            "coverage_center": {"lat": WORKPLACE["lat"], "lon": WORKPLACE["lon"]},
                                            "coverage_radius_km": WORKPLACE_RADIUS_KM,
                                            "coverage": "fictional demo network (scripts/demo/reference.json)"},
                                   "stations": stations})
    _dump(data / "workplace.json", WORKPLACE)

    # synthetic driving zones: irregular outlines around the demo workplace (30 and 45 "minutes", iso_radii)
    feats = [{"type": "Feature", "properties": {"rush_min": minutes, "demo": True},
              "geometry": {"type": "Polygon", "coordinates": [ring]}} for minutes, ring in iso_rings().items()]
    _dump(data / "iso_drive.geojson", {"type": "FeatureCollection", "features": feats})

    build_context(data, communes)
    return ref


SAFETY_RATES = ("violences_sexuelles", "violences_physiques_hors_famille", "vols_violents_sans_arme", "vols_avec_armes")
PRESENCE = ("a_marche", "a_cinema", "a_piscine", "a_bibliotheque", "a_theatre", "bord_eau")
POI_KINDS = [  # (cat, sub, how many around a commune centre, name)
    ("supermarche", "supermarche", 1, "Supermarché"), ("supermarche", "proximite", 1, "Supérette"),
    ("bio", None, 1, "Épicerie bio"), ("pharmacie", None, 2, "Pharmacie"), ("boulangerie", None, 3, "Boulangerie"),
    ("restaurant", None, 3, "Restaurant"), ("cafe", None, 2, "Café"), ("bar", None, 1, "Bar"),
    ("restauration_rapide", None, 1, "Snack"), ("marche", None, 1, "Marché"), ("bibliotheque", None, 1, "Médiathèque"),
    ("sport", None, 1, "Gymnase"), ("piscine", None, 1, "Piscine"), ("terrain_sport", None, 1, "Stade")]


def build_context(data: Path, communes: list[dict]) -> None:
    """FICTIONAL neighbourhood data in the shape of data/build/build_context.py's output: crime indicators and town
    indicators per commune, and points of interest scattered around each commune centre. Values are random: they
    say nothing about the real communes whose names they carry."""
    safety, towns, pois, shops = {}, {}, [], []
    for c in communes:
        rng = random.Random(f"context-{c['insee']}")
        pop = rng.choice([800, 1500, 4000, 9000, 15000, 25000, 40000, 60000, 90000])
        reliable = pop >= 4000
        comp = {}
        for name in ("violence_personnes", "atteintes_biens"):
            comp[name] = {"indice": round(rng.uniform(0.3, 1.9), 4), "fiable": reliable,
                          "poids_estime": 0.0 if reliable else round(rng.uniform(0.25, 0.8), 2),
                          "percentile_parmi_fiables": round(rng.uniform(0, 100), 1) if reliable else None}
        ind = {}
        for name in SAFETY_RATES:
            published = reliable and not (name == "vols_avec_armes" and pop < 60000)
            rate = round(rng.uniform(0.2, 3.0), 4)
            ind[name] = {"taux_moy3": rate if published else None, "taux_moy3_estime": None if published else rate,
                         "ratio_idf_moy3": round(rate / 1.76, 4) if published else None,
                         "ratio_idf_moy3_estime": None if published else round(rate / 1.76, 4),
                         "percentile": round(rng.uniform(0, 100), 1) if published else None}
        safety[c["insee"]] = {"nom": c["name"], "departement": c["department"], "population": pop,
                              "composites": comp, "indicateurs": ind}
        towns[c["insee"]] = {"nom": c["name"], "departement": c["department"], "population": pop,
                             "densite_hab_km2": rng.randint(300, 9000),
                             "restaurants_cafes_bars_pour_1000": round(rng.uniform(0.5, 4.0), 2),
                             "boulangeries_pour_1000": round(rng.uniform(0.2, 1.2), 2),
                             "lieux_culturels_pour_1000": round(rng.uniform(0.0, 0.5), 2),
                             "part_vert_ou_eau": round(rng.uniform(0.05, 0.6), 3),
                             "commerces_total": rng.randint(10, 600),
                             "centre": {"commerces_300m": rng.randint(5, 120)},
                             **{k: rng.random() < 0.6 for k in PRESENCE}}
        if not c["scope"]:
            continue
        for cat, sub, n, label in POI_KINDS:
            for k in range(n):
                ang, dist = rng.uniform(0, 2 * math.pi), rng.uniform(0.05, 0.6)
                lat = round(c["lat"] + dist * math.sin(ang) / KY, 6)
                lon = round(c["lon"] + dist * math.cos(ang) / _kx(c["lat"]), 6)
                pois.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                             "properties": {"cat": cat, "sub": sub, "name": f"{label} de démonstration {k + 1}"}})
        for k in range(rng.randint(20, 60)):
            ang, dist = rng.uniform(0, 2 * math.pi), rng.uniform(0.0, 0.5)
            shops.append({"type": "Feature", "properties": {"cat": "commerce_autre"}, "geometry": {
                "type": "Point", "coordinates": [round(c["lon"] + dist * math.cos(ang) / _kx(c["lat"]), 6),
                                                 round(c["lat"] + dist * math.sin(ang) / KY, 6)]}})
    meta = {"generated": GENERATED, "demo": True, "note": "FICTIONAL demo values (scripts/make_demo_data.py)"}
    _dump(data / "securite_communes.json", {"meta": meta, "communes": safety})
    _dump(data / "villes_cadre_de_vie.json", {"meta": meta, "communes": towns})
    _dump(data / "poi.geojson", {"type": "FeatureCollection", "features": pois})
    _dump(data / "poi_commerces.geojson", {"type": "FeatureCollection", "features": shops})
    for name in ("poi_bpe.geojson", "qpv.geojson", "espaces_verts.geojson", "rues_pietonnes.geojson", "berges.geojson"):
        _dump(data / name, {"type": "FeatureCollection", "features": []})     # optional layers: empty in the demo


def write_config(out: Path, kind: str = "rent") -> Path:
    """The demo's former config.toml (demo/legacy_config.toml) with every path pointing into `out`, and the parts that need the network off.
    In buy, the collection scope of a purchase (scope.kind, scope.price_max: docs/ARCHITECTURE.md §10.1)."""
    text = (REFERENCE.parent / "legacy_config.toml").read_text(encoding="utf-8")
    if kind == "buy":
        text = _set_key(_set_key(text, "scope", "price_max", COLLECT_PRICE_MAX), "scope", "kind", "buy")
    sets = {
        "paths": {"db": "var/appart.db", "log_dir": "var/log", "lock_file": "var/collect.lock", "cache_dir": "var/cache",
                  "workplace": "data/workplace.json", "stations": "data/stations.json",
                  "communes_all": "data/communes_all.json", "communes": "data/communes_scope.json"},
        "routing": {"enabled": False},
        "journeys": {"enabled": False, "data_dir": "data/transit", "gtfs_dir": "data/gtfs"},
        "transit": {"coverage_iso_file": "data/iso_drive.geojson"},
        "context": {"dir": "data"},
        "mail": {"dir": "var/mail", "env_file": "var/imap.env.absent"},
        "captures": {"dir": "var/captures", "dashboard_db": "var/dashboard.db"},
        "enrich": {"photo_dir": "var/photos"},
        "sources.jinka": {"token_file": "var/jinka.env.absent"},
        "dedup": {"fetch_photos": False, "kind_ai": False},
        "collect": {"sources": []},
    }
    for section, kv in sets.items():
        for key, value in kv.items():
            if isinstance(value, str) and ("/" in value):           # absolute paths: the file may be copied elsewhere
                value = str(out / value)
            text = _set_key(text, section, key, value)
    text = "# DEMO configuration written by scripts/make_demo_data.py: fictional data, no network.\n" + text
    p = out / "config.toml"
    p.write_text(text, encoding="utf-8")
    return p


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False)


def _set_key(text: str, section: str, key: str, value) -> str:
    """Replace `key = ...` inside [section] (added at the section's top when absent)."""
    lines = text.split("\n")
    head = re.compile(r"^\[(.+?)\]\s*(#.*)?$")
    start = next((i for i, l in enumerate(lines) if (m := head.match(l)) and m.group(1).strip() == section), None)
    if start is None:
        return text + f"\n[{section}]\n{key} = {_toml(value)}\n"
    end = next((i for i in range(start + 1, len(lines)) if head.match(lines[i])), len(lines))
    pat = re.compile(rf"^{re.escape(key)}\s*=")
    for i in range(start + 1, end):
        if pat.match(lines[i]):
            lines[i] = f"{key} = {_toml(value)}"
            return "\n".join(lines)
    lines.insert(start + 1, f"{key} = {_toml(value)}")
    return "\n".join(lines)


def _dump(path: Path, doc) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ----------------------------------------------------------------------------------------------- household and transit
# The demo household: the two destinations of the web tests' seed (web/tests/authkit.py SEED: ids, modes, roles and
# the point of `paris`); `drive` stays at the demo workplace, centre of the synthetic driving zones.
DEMO_DESTINATIONS = [
    {"id": "drive", "label": "Bureau", "lat": WORKPLACE["lat"], "lon": WORKPLACE["lon"], "mode": "drive",
     "role": "score", "max_minutes": 45},
    {"id": "paris", "label": "Centre", "lat": 48.86, "lon": 2.347, "mode": "transit", "role": "score",
     "max_minutes": None},
]
SERVICE_DATE = "20261117"           # a Tuesday of the demo calendar ([journeys] service_date)
NETWORK_SEED = "demo-network"       # the network does not depend on --seed: only the listings do
# Invented colours (not those of any real network), per route of reference.json, and one extra regional train line
# running along existing demo stations. GTFS route_short_name = the label of stations.json; [journeys] line_labels =
# "generic" keeps it as it is (mode: train for route_type 2, metro, tram, bus).
RAIL_STYLE = {   # route id: (route_type, map mode, short, colour)
    "DEMO:R01": (2, "rer", "A", "#c8553d"), "DEMO:R08": (2, "rer", "B", "#3f7cac"), "DEMO:R12": (2, "rer", "C", "#c9a227"),
    "DEMO:R09": (2, "rer", "D", "#3c8d5a"), "DEMO:R10": (2, "rer", "E", "#9b5fa8"),
    "DEMO:R11": (2, "transilien", "H", "#7a5c43"), "DEMO:R02": (2, "transilien", "J", "#8f9a2c"),
    "DEMO:R03": (2, "transilien", "L", "#7768b3"), "DEMO:R16": (2, "transilien", "N", "#2a8f8c"),
    "DEMO:R04": (0, "tram", "T2", "#b5446e"),
    "DEMO:R05": (1, "metro", "1", "#d9a441"), "DEMO:R13": (1, "metro", "2", "#4a6fb5"), "DEMO:R14": (1, "metro", "3", "#8c8a3a"),
    "DEMO:R07": (1, "metro", "4", "#a8508f"), "DEMO:R15": (1, "metro", "7", "#d98aa6"), "DEMO:R06": (1, "metro", "14", "#5d3c8c"),
}
TRAIN_V = {"route_id": "DEMO:R90", "name": "Train V", "short": "V", "color": "#4b6b8a",
           "stations": ["Gare Saint-Lazare", "Fontaine-Rondelle", "Pont-Levaine", "Val Bruneval", "Coteau-Blancard",
                        "Boisdoré", "Montval-les-Hauts", "Bois-Galantin"]}
SPEED_KMH = {"rer": 46, "transilien": 50, "train": 68, "metro": 30, "tram": 19, "bus": 15}
HEADWAY_MIN = {"rer": (10, 15), "transilien": (15, 30), "train": (30, 60), "metro": (4, 6), "tram": (6, 10)}
BUS_HEADWAYS = [(8, 15), (10, 20), (12, 20), (15, 30)]
BUS_COLORS = ["#5b7c99", "#8a6d3b", "#4f8a6e", "#9c5b6a", "#6a6aa8", "#7f8c3a", "#a0603a", "#3f8a92"]
BUS_STOP_NAMES = ["Les Tilleuls", "Mairie", "Le Moulin", "Église", "Stade", "Collège", "Les Peupliers", "Parc",
                  "Marché", "Lavoir", "Les Acacias", "La Fontaine", "Poste", "Les Vignes", "Cimetière", "Piscine",
                  "Lycée", "Les Jardins", "Pont", "Résidence du Lac"]
HUB_WALKS = [("Châtelet", "Châtelet les Halles", 240), ("Auber", "Haussmann Saint-Lazare", 240),
             ("Haussmann Saint-Lazare", "Gare Saint-Lazare", 240), ("Auber", "Gare Saint-Lazare", 420)]
PARIS_CENTRE = (48.8616, 2.3468)


def _text_on(color: str) -> str:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#ffffff"


def _toward(lat, lon, bearing, km):
    return (lat + km * math.cos(bearing) / KY, lon + km * math.sin(bearing) / _kx(lat))


def _tree_paths(points: list[tuple[float, float]], root: int) -> list[list[int]]:
    """Branches of a line: minimum spanning tree of its stations (crow distances), one path per leaf to the root
    station (the one nearest the centre of Paris), leaf first."""
    n = len(points)
    parent, inside = {root: None}, {root}
    best = {i: (km_between(*points[i], *points[root]), root) for i in range(n) if i != root}
    while best:
        i = min(best, key=lambda k: (best[k][0], k))
        parent[i] = best.pop(i)[1]
        inside.add(i)
        for k in best:
            d = km_between(*points[k], *points[i])
            if d < best[k][0]:
                best[k] = (d, i)
    kids = {p for p in parent.values() if p is not None}
    paths = []
    for leaf in sorted(i for i in parent if i not in kids and i != root):
        path = [leaf]
        while parent[path[-1]] is not None:
            path.append(parent[path[-1]])
        paths.append(path)
    return paths


def listing_communes(ref: dict) -> list[dict]:
    """Communes of the search area that have a station within 3 km: where the demo listings are drawn."""
    return [c for c in ref["communes"] if c["scope"] and c["department"] != "75" and in_zone(c["lat"], c["lon"])
            and any(km_between(c["lat"], c["lon"], s["lat"], s["lon"]) < 3.0 for s in ref["stations"])]


def build_network(ref: dict) -> dict:
    """The FICTIONAL network of the demo, in memory: rail routes of reference.json (branches drawn from their
    stations), the extra regional train, and two bus routes per commune where listings are drawn (station -> centre
    -> beyond, and a cross street through the centre), each with its stop sequences ("patterns")."""
    rng = random.Random(NETWORK_SEED)
    st = {s["name"]: s for s in ref["stations"]}
    stops = {}                                  # stop id -> {name, lat, lon, parent}
    routes, patterns = [], []                   # patterns: {route, stops: [ids], kind}
    for s in ref["stations"]:
        stops[s["id"]] = {"name": s["name"], "lat": s["lat"], "lon": s["lon"], "parent": "", "type": 1}
        stops[s["id"] + ":Q"] = {"name": s["name"], "lat": s["lat"], "lon": s["lon"], "parent": s["id"], "type": 0}
    lines: dict = {}
    for s in ref["stations"]:
        for l in s["lines"]:
            lines.setdefault(l["route_id"], {"name": l["line"], "stations": []})["stations"].append(s)
    for rid in sorted(lines):
        name, members = lines[rid]["name"], lines[rid]["stations"]
        rtype, mode, short, color = RAIL_STYLE[rid]
        if len(members) < 2:
            continue                            # a line with one demo station cannot run
        routes.append({"id": rid, "short_name": name, "type": rtype, "mode": mode, "short": short, "color": color})
        pts = [(s["lat"], s["lon"]) for s in members]
        root = min(range(len(pts)), key=lambda i: (km_between(*pts[i], *PARIS_CENTRE), i))
        for path in _tree_paths(pts, root):
            patterns.append({"route": rid, "mode": mode, "stops": [members[i]["id"] + ":Q" for i in path]})
    routes.append({"id": TRAIN_V["route_id"], "short_name": TRAIN_V["name"], "type": 2, "mode": "train",
                   "short": TRAIN_V["short"], "color": TRAIN_V["color"]})
    patterns.append({"route": TRAIN_V["route_id"], "mode": "train",
                     "stops": [st[n]["id"] + ":Q" for n in reversed(TRAIN_V["stations"])]})
    served = {s for p in patterns for s in p["stops"]}
    rail = [s for s in ref["stations"] if s["id"] + ":Q" in served]
    transfers = []
    for a, b, sec in HUB_WALKS:
        transfers += [(st[a]["id"] + ":Q", st[b]["id"] + ":Q", sec), (st[b]["id"] + ":Q", st[a]["id"] + ":Q", sec)]
    n_bus = 0
    for c in sorted(listing_communes(ref), key=lambda c: c["insee"]):
        s = min(rail, key=lambda s: (km_between(c["lat"], c["lon"], s["lat"], s["lon"]), s["id"]))
        d = km_between(s["lat"], s["lon"], c["lat"], c["lon"])
        theta = (math.atan2((c["lon"] - s["lon"]) * _kx(c["lat"]), (c["lat"] - s["lat"]) * KY) if d > 0.15
                 else rng.uniform(0, 2 * math.pi))
        gare = f"DEMO:BS{c['insee']}G"
        if gare not in stops:
            glat, glon = _toward(s["lat"], s["lon"], theta, 0.06)
            stops[gare] = {"name": f"Gare de {s['name']}", "lat": round(glat, 6), "lon": round(glon, 6),
                           "parent": s["id"], "type": 0}
            transfers += [(gare, s["id"] + ":Q", 120), (s["id"] + ":Q", gare, 120)]
        far = _toward(c["lat"], c["lon"], theta, 1.3)
        side1 = _toward(c["lat"], c["lon"], theta + math.pi / 2, 1.1)
        side2 = _toward(c["lat"], c["lon"], theta - math.pi / 2, 1.1)
        for k, course in enumerate(([(s["lat"], s["lon"]), (c["lat"], c["lon"]), far],
                                    [(s["lat"], s["lon"]), (c["lat"], c["lon"]), side1, side2]
                                    if d < 0.8 else [(s["lat"], s["lon"]), side1, (c["lat"], c["lon"]), side2])):
            n_bus += 1
            rid = f"DEMO:B{100 + n_bus}"
            color = BUS_COLORS[n_bus % len(BUS_COLORS)]
            routes.append({"id": rid, "short_name": str(100 + n_bus), "type": 3, "mode": "bus", "short": str(100 + n_bus),
                           "color": color, "headway": rng.choice(BUS_HEADWAYS)})
            seq, names = [gare], rng.sample(BUS_STOP_NAMES, len(BUS_STOP_NAMES))
            for (la0, lo0), (la1, lo1) in zip(course, course[1:]):
                seg = km_between(la0, lo0, la1, lo1)
                for j in range(1, max(1, round(seg / 0.42)) + 1):
                    t = j / max(1, round(seg / 0.42))
                    sid = f"DEMO:BS{c['insee']}{k}{len(seq):02d}"
                    near_centre = abs(la1 - c["lat"]) < 1e-9 and j == max(1, round(seg / 0.42))
                    stops[sid] = {"name": f"{c['name']} Centre" if near_centre else f"{names[len(seq) % len(names)]} ({c['name']})",
                                  "lat": round(la0 + t * (la1 - la0), 6), "lon": round(lo0 + t * (lo1 - lo0), 6),
                                  "parent": "", "type": 0}
                    # the stop of the other direction, across the street (a stop serves one direction)
                    stops[sid + "R"] = dict(stops[sid], lat=round(stops[sid]["lat"] + 0.00012, 6))
                    seq.append(sid)
            patterns.append({"route": rid, "mode": "bus", "stops": seq,
                             "back": [x + "R" for x in seq[:0:-1]] + [gare]})
    return {"stops": stops, "routes": routes, "patterns": patterns, "transfers": transfers}


def _hhmmss(sec: int) -> str:
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _headway(t: int, peak: int, off: int) -> int:
    h = t / 3600
    if 7 <= h < 9.5 or 16.5 <= h < 19.5:
        return peak * 60
    return int(off * (1.5 if h < 6.5 or h >= 20.5 else 1) * 60)


def write_gtfs(gtfs: Path, net: dict) -> int:
    """GTFS text files of the network (one weekday service): what features/gtfsroute.py reads. Ride times from the
    distances and the speed of each mode, whole minutes; headways by time of day. Returns the number of stop times."""
    gtfs.mkdir(parents=True, exist_ok=True)
    rows = lambda name, head, data: (gtfs / name).write_text(
        "\n".join([",".join(head)] + [",".join(str(v) for v in r) for r in data]) + "\n", encoding="utf-8")
    q = lambda s: '"' + s.replace('"', "'") + '"'
    rows("agency.txt", ["agency_id", "agency_name", "agency_url", "agency_timezone"],
         [["DEMO", "Demo Transit (fictif)", "https://example.invalid/", "Europe/Paris"]])
    rows("calendar.txt", ["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                          "start_date", "end_date"], [["WK", 1, 1, 1, 1, 1, 0, 0, "20261101", "20271231"]])
    rows("stops.txt", ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
         [[sid, q(s["name"]), s["lat"], s["lon"], s["type"], s["parent"]] for sid, s in net["stops"].items()])
    rows("routes.txt", ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_color",
                        "route_text_color"],
         [[r["id"], "DEMO", q(r["short_name"]), "", r["type"], r["color"][1:], _text_on(r["color"])[1:]]
          for r in net["routes"]])
    rows("transfers.txt", ["from_stop_id", "to_stop_id", "transfer_type", "min_transfer_time"],
         [[a, b, 2, sec] for a, b, sec in net["transfers"]])
    route = {r["id"]: r for r in net["routes"]}
    stops = net["stops"]
    trips, times, shapes = [], [], []
    by_route: dict = {}
    for p in net["patterns"]:
        by_route.setdefault(p["route"], []).append(p)
    for rid, pats in by_route.items():
        r = route[rid]
        peak, off = r.get("headway") or HEADWAY_MIN[r["mode"]]
        start, end = (6 * 3600, 21 * 3600) if r["mode"] == "bus" else (5 * 3600 + 1800, 21 * 3600 + 1800)
        for k, p in enumerate(pats):
            for direction, seq in ((0, p["stops"]), (1, p.get("back") or p["stops"][::-1])):
                shape = f"{rid}:{k}:{direction}"
                shapes += [[shape, stops[s]["lat"], stops[s]["lon"], i + 1] for i, s in enumerate(seq)]
                offs, cum = [0], 0.0
                for a, b in zip(seq, seq[1:]):
                    km = km_between(stops[a]["lat"], stops[a]["lon"], stops[b]["lat"], stops[b]["lon"]) * 1.2
                    cum += max(1.0, km / SPEED_KMH[r["mode"]] * 60 + 0.3)      # + dwell
                    offs.append(round(cum))
                t = start + (k * peak * 60) // max(1, len(pats)) + direction * 60
                n = 0
                while t < end:
                    trip = f"{shape}:{n}"
                    trips.append([rid, "WK", trip, direction, shape])
                    times += [[trip, _hhmmss(t + o * 60), _hhmmss(t + o * 60), s, i + 1] for i, (s, o) in enumerate(zip(seq, offs))]
                    t += _headway(t, peak, off)
                    n += 1
    rows("trips.txt", ["route_id", "service_id", "trip_id", "direction_id", "shape_id"], trips)
    rows("stop_times.txt", ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"], times)
    rows("shapes.txt", ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"], shapes)
    return len(times)


def write_map_lines(data: Path, net: dict) -> None:
    """data/lines.geojson (rail-like lines, shape of data/build/build_lines.py: id, short, name, mode, color, text,
    km, slot) and data/bus_lines.geojson (shape of data/build/build_bus_lines.py: id, short, color, text). Courses
    from the network itself: each branch once (a trunk shared by branches is not repeated); side slots of lines
    sharing a corridor by build_lines.assign_slots."""
    sys.path.insert(0, str(REPO / "data" / "build"))
    import build_lines
    stops, route = net["stops"], {r["id"]: r for r in net["routes"]}
    kx, ky = 111320 * math.cos(math.radians(48.9)), 111320.0
    courses: dict = {}
    for p in net["patterns"]:
        drawn = courses.setdefault(p["route"], {"parts": [], "seen": set()})
        part = []
        for a, b in zip(p["stops"], p["stops"][1:]):
            if (a, b) in drawn["seen"] or (b, a) in drawn["seen"]:
                if len(part) >= 2:
                    drawn["parts"].append(part)
                part = []
                continue
            drawn["seen"].add((a, b))
            if not part:
                part = [a]
            part.append(b)
        if len(part) >= 2:
            drawn["parts"].append(part)
    rail, bus, metric = [], [], {}
    for rid, c in courses.items():
        r = route[rid]
        coords = [[[round(stops[s]["lon"], 5), round(stops[s]["lat"], 5)] for s in part] for part in c["parts"]]
        geom = {"type": "MultiLineString", "coordinates": coords}
        if r["mode"] == "bus":
            bus.append({"type": "Feature", "properties": {"id": rid, "short": r["short"], "color": r["color"],
                                                          "text": _text_on(r["color"])}, "geometry": geom})
            continue
        metric[rid] = [[(lo * kx, la * ky) for lo, la in part] for part in coords]
        km = sum(build_lines.length(l) for l in metric[rid]) / 1000
        rail.append({"type": "Feature", "properties": {"id": rid, "short": r["short"], "name": r["short_name"],
                                                       "mode": r["mode"], "color": r["color"], "text": _text_on(r["color"]),
                                                       "km": round(km, 1), "slot": 0}, "geometry": geom})
    order = {"rer": 0, "transilien": 1, "train": 1, "tram": 2, "metro": 3}
    rail.sort(key=lambda f: (order[f["properties"]["mode"]], int("".join(ch for ch in f["properties"]["short"] if ch.isdigit()) or 0),
                             f["properties"]["short"]))
    build_lines.assign_slots(rail, metric)
    lons = [s["lon"] for s in stops.values()]
    lats = [s["lat"] for s in stops.values()]
    bbox = [round(min(lons) - 0.06, 4), round(min(lats) - 0.04, 4), round(max(lons) + 0.06, 4), round(max(lats) + 0.04, 4)]
    meta = {"source": "FICTIONAL demo network (scripts/make_demo_data.py)", "licence": "MIT, like the repository",
            "generated": GENERATED, "bbox": bbox, "demo": True}
    _dump(data / "lines.geojson", {"type": "FeatureCollection", "meta": dict(meta, count=len(rail)), "features": rail})
    _dump(data / "bus_lines.geojson", {"type": "FeatureCollection", "meta": dict(meta, count=len(bus)), "features": bus})


def household_seed_toml() -> str:
    """The demo household as an affut.toml [household] seed (for an installation started on the demo data)."""
    out = ["# [household] seed of the demo (scripts/make_demo_data.py): the destinations its journeys were computed for"]
    for d in DEMO_DESTINATIONS:
        out.append("[[household.destinations]]")
        out += [f"{k} = {_toml(v)}" for k, v in d.items() if v is not None]
    return "\n".join(out) + "\n"


def build_journeys(out: Path, cfg, conn, ref: dict, stamp: str) -> dict:
    """Door-to-door journeys of every listing to the demo transit destination, by the real code: the GTFS of the
    fictional network -> journeys.build (timetable and profile) -> compute.refresh_journeys (features_dest,
    journey_cache2, features.door_to_door). Walking times are straight-line estimates (no routing engine)."""
    import copy
    import time

    from appart import household as household_mod
    from appart.config import Config
    from appart.features import compute, gtfsroute, journeys

    t0 = time.time()
    data = out / "data"
    net = build_network(ref)
    n_times = write_gtfs(data / "gtfs", net)
    write_map_lines(data, net)
    (out / "household.toml").write_text(household_seed_toml(), encoding="utf-8")
    raw = copy.deepcopy(cfg.raw)
    raw["journeys"] = {**(raw.get("journeys") or {}), "enabled": True, "service_date": SERVICE_DATE,
                       "line_labels": "generic", "gtfs_dir": str(data / "gtfs"), "data_dir": str(data / "transit")}
    dests = [{"address": None, "members": [], "transit_stops": None, "geo_rev": 1, "archived_at": None,
              "position": i, **d} for i, d in enumerate(DEMO_DESTINATIONS)]
    h = household_mod.Household(household_mod.default_settings(), dests, source="seed")
    cfg_h = Config(raw=raw, base=cfg.base, deploy=cfg.deploy, household=h)
    built = journeys.build(cfg_h)
    f_tt = Path(built["files"][0])
    tt = gtfsroute.Timetable.load(f_tt)
    tt.meta["built_at"] = f"{GENERATED}T00:00:00"          # the version string of the journeys: no clock in it
    tt.meta["gtfs_dir"] = "data/gtfs"
    tt.save(f_tt)
    journeys._loaded.clear()
    saved = compute.utcnow
    compute.utcnow = lambda: stamp
    try:
        n = compute.refresh_journeys(conn, cfg_h)
    finally:
        compute.utcnow = saved
    return {"stop_times": n_times, "connections": built["connections"], "listings": n,
            "routes": len(net["routes"]), "seconds": round(time.time() - t0, 1)}


# ----------------------------------------------------------------------------------------------- fictional listings
STREETS =["rue des Lilas", "avenue des Tilleuls", "rue du Moulin", "allée des Peupliers", "rue de la Gare",
           "boulevard du Parc", "rue des Écoles", "place de la Mairie", "rue Victor Hugo", "rue des Jardins",
           "chemin des Vignes", "rue de la Fontaine", "avenue de la République", "rue Pasteur", "rue des Acacias"]
OPENERS = ["Dans une résidence calme et arborée", "Au cœur du centre-ville", "À deux pas des commerces",
           "Proche des écoles et des transports", "Dans un petit immeuble récent", "Au calme, sur cour",
           "Dans une maison de ville divisée", "Au dernier étage d'un immeuble ancien rénové"]
ROOMS_TXT = {2: "un séjour et une chambre", 3: "un séjour et deux chambres", 4: "un séjour double et trois chambres",
             5: "un grand séjour et quatre chambres"}
EXTRAS = ["une cuisine équipée", "une cuisine séparée", "une salle d'eau avec WC séparés", "un dressing",
          "un balcon exposé sud", "une cave", "une place de parking en sous-sol", "un double vitrage récent",
          "un parquet en chêne", "une terrasse de 10 m²", "un cellier", "de grands placards"]
CLOSERS = ["Disponible rapidement.", "Libre au 1er du mois prochain.", "Visites sur rendez-vous.",
           "Dossier complet demandé.", "Chauffage individuel au gaz.", "Chauffage collectif compris dans les charges."]
HEATING_TXT = {"gaz individuel": "Chauffage individuel au gaz.", "électrique": "Chauffage électrique.",
               "collectif": "Chauffage collectif compris dans les charges."}
# Openers that state a fact, with the facts they need (the others fit any dwelling, `None`: any flat or house).
TOP_OLD, SMALL_RECENT, TOWNHOUSE = OPENERS[7], OPENERS[4], OPENERS[6]
FLAT_ONLY = (OPENERS[0], OPENERS[5], SMALL_RECENT, TOWNHOUSE, TOP_OLD)
ANY_OPENER = (OPENERS[1], OPENERS[2], OPENERS[3])
THROUGH_TXT = ("Appartement traversant.", "Séjour en double exposition.")   # keywords of examples/criteria/confort_ete
COOLING_TXT = "Climatisation réversible dans le séjour."
TOP_FLOOR_SHARE, THROUGH_SHARE, COOLING_SHARE = 0.22, 0.3, 0.12


def _opener_fits(opener: str, r: dict) -> bool:
    """Whether an opener says nothing the structured fields contradict."""
    house, floor, year = r["property_type"] == "house", r["floor"], r["year_built"]
    if opener in ANY_OPENER:
        return True
    if house:
        return False
    if opener == SMALL_RECENT:
        return year is not None and year >= 2000 and floor <= 3
    if opener == TOWNHOUSE:
        return (year is None or year < 1950) and floor <= 2 and not r["elevator"]
    if opener == TOP_OLD:
        return (year is None or year < 1950) and floor >= 1
    return True


def _ordinal(k: int) -> str:
    return "1er" if k == 1 else f"{k}e"


def _describe(r: dict, drawn_opener: str, drawn_closer: str, extras: list[str], commune: dict,
              aux: random.Random) -> None:
    """The description of a drawn listing, written from its structured fields so that the two never disagree
    (heating, cellar, parking, balcony and terrace, floor and lift, building age, house or flat), and the facts the
    text alone carries (through flat, air conditioning: structured as `air_conditioning`). The opener and the closer
    drawn by the main generator are kept when they fit, otherwise replaced; `aux` draws everything added, so the
    main generator's sequence (hence every other field) stays the same."""
    house = r["property_type"] == "house"
    if house and r["heating"] == "collectif":
        r["heating"] = "gaz individuel"                    # no collective heating in a house
    fits = [o for o in OPENERS if _opener_fits(o, r)]
    opener = drawn_opener if drawn_opener in fits else aux.choice(fits)
    floors = None
    if not house:
        floor = r["floor"]
        if opener == TOP_OLD or (floor >= 1 and aux.random() < TOP_FLOOR_SHARE):
            floors = floor
        else:
            floors = max(floor + 1, floor + aux.randint(1, 4))
            if opener in (SMALL_RECENT, TOWNHOUSE):
                floors = min(floors, 4 if opener == SMALL_RECENT else 3)
    r["floors_in_building"] = floors
    words = [("un garage" if house and e == "une place de parking en sous-sol" else e) for e in extras]
    sentences = []
    if not house:
        lift = "avec ascenseur" if r["elevator"] else "sans ascenseur"
        if r["floor"] == 0:
            sentences.append(f"En rez-de-chaussée d'un immeuble de {floors} étage{'s' if floors > 1 else ''}.")
        elif floors == r["floor"]:
            sentences.append(f"Au {_ordinal(r['floor'])} et dernier étage, {lift}.")
        else:
            sentences.append(f"Au {_ordinal(r['floor'])} étage sur {floors}, {lift}.")
    if r["year_built"] is not None:
        sentences.append(f"{'Maison construite' if house else 'Immeuble construit'} en {r['year_built']}.")
    if aux.random() < THROUGH_SHARE:
        sentences.append("Pièces de vie en double exposition." if house else aux.choice(THROUGH_TXT))
    r["air_conditioning"] = True if aux.random() < COOLING_SHARE else None
    if r["air_conditioning"]:
        sentences.append(COOLING_TXT)
    if drawn_closer in HEATING_TXT.values():
        closer = HEATING_TXT.get(r["heating"]) or aux.choice([c for c in CLOSERS if c not in HEATING_TXT.values()])
    else:
        closer = drawn_closer
    kind = "maison" if house else "appartement"
    r["description"] = (f"{opener} de {commune['name']}, {kind} de {int(r['surface'])} m² comprenant "
                        f"{ROOMS_TXT[r['rooms']]}, {', '.join(words)}. {' '.join(sentences + [closer])} "
                        "Annonce fictive de démonstration.")


def _listing(rng: random.Random, n: int, commune: dict, aux: random.Random | None = None) -> dict:
    """One fictional listing. `rng` draws the fields (its sequence is that of the first version of the demo: the
    same seed gives the same listings), `aux` the wording of the description (_describe)."""
    aux = aux or random.Random(f"listing-text-{n}")
    rooms = rng.choices([2, 3, 4, 5], weights=[2, 5, 4, 1])[0]
    surface = round(rng.uniform(18, 26) * rooms + rng.uniform(-6, 8), 1 if rng.random() < 0.3 else 0)
    house = rng.random() < 0.12
    per_m2 = rng.uniform(14.5, 23.0) * (0.92 if house else 1.0)
    charges = float(round(rng.uniform(1.2, 3.2) * surface / 10) * 10) if not house else float(rng.choice([0, 20, 40]))
    rent_cc = float(round(per_m2 * surface + charges, -1))
    precision = rng.choice([0.0, 0.0, 0.0, 150.0, 300.0, 500.0])
    ang, dist = rng.uniform(0, 2 * math.pi), rng.uniform(0.1, 1.1)
    lat = round(commune["lat"] + dist * math.sin(ang) / KY, 6)
    lon = round(commune["lon"] + dist * math.cos(ang) / _kx(commune["lat"]), 6)
    floor = None if house else rng.choice([0, 1, 1, 2, 2, 3, 4, 5, 6])
    extras = rng.sample(EXTRAS, k=rng.randint(2, 4))
    kind = "Maison" if house else "Appartement"
    opener, closer = rng.choice(OPENERS), rng.choice(CLOSERS)      # kept when the fields allow (_describe)
    rec = {
        "url": f"https://example.invalid/demo/annonce/{n}",
        "title": f"{kind} {rooms} pièces {int(surface)} m²",
        "rent_cc": rent_cc, "charges": charges, "charges_known": True,
        "surface": float(surface), "rooms": rooms, "bedrooms": rooms - 1,
        "city": commune["name"], "postal_code": commune["postal_codes"][0], "insee": commune["insee"],
        "address": f"{rng.randint(1, 120)} {rng.choice(STREETS)}" if precision == 0 else None,
        "lat": lat, "lon": lon, "geo_precision_m": precision,
        "floor": floor, "elevator": None if house else rng.random() < 0.5,
        "balcony": "un balcon exposé sud" in extras, "terrace": "une terrasse de 10 m²" in extras,
        "parking": "yes" if "une place de parking en sous-sol" in extras else rng.choice(["no", None]),
        "cellar": "une cave" in extras, "furnished": False,
        "dpe": rng.choice("BCCDDDEEF"), "ges": rng.choice("ABCDEF"),
        "heating": rng.choice(["gaz individuel", "électrique", "collectif", None]),
        "year_built": rng.choice([None, 1932, 1958, 1968, 1975, 1989, 1998, 2008, 2016, 2021]),
        # the pictures drawn by write_photos (their original names are on a reserved domain, RFC 2606: never loaded)
        "description": None, "photos": [photo_rel(n, k) for k in range(rng.randint(3, 6))],
        "property_type": "house" if house else "flat",
        "agency_name": rng.choice(["Agence Démo", "Cabinet Exemple", "Particulier", "Immobilière Fictive"]),
        "reference": f"DEMO-{n:05d}",
    }
    _describe(rec, opener, closer, extras, commune, aux)
    return rec


# ----------------------------------------------------------------------------------------------- fictional sales
# --kind buy: the same drawn dwellings, sold instead of let (docs/ARCHITECTURE.md §10.1). The price per m² follows
# the rent per m² at a gross yield of 3.6 to 4.6 % (about 4 200 to 6 900 €/m² in the demo area); most sales are plain,
# a few are a viager or sold with a tenant (features/buyrules.py reads it in the description, the page's sale_kind cut).
DEMO_BUDGET_BUY = {"price_max": 560000, "surface_min": 65, "rooms_min": 3}
DEMO_FINANCE = {"down_payment": 80000, "rate_pct": 3.4, "years": 25, "insurance_pct": 0.3, "notary_pct": 7.5,
                "notary_pct_new": 2.5}
COLLECT_PRICE_MAX = 620000          # collection scope of the purchase: a margin above the budget (like rent_max 2200)
VIAGER_SHARE, OCCUPIED_SHARE = 0.02, 0.025
TAX_KNOWN_SHARE, CONDO_FEES_KNOWN_SHARE, CONDO_LOTS_KNOWN_SHARE = 0.7, 0.85, 0.7
PRICE_DROP = 250                    # a rent change of the rental draw, in euros, becomes this many times a price drop
# rental wording of the closers, and their sale wording (sold with a tenant or in viager: never "free")
SALE_CLOSERS = {"Dossier complet demandé.": "Visites sur rendez-vous.",
                "Libre au 1er du mois prochain.": "Libre à la signature de l'acte."}
OCCUPIED_CLOSERS = ("Disponible rapidement.", "Libre à la signature de l'acte.")


def _euros(x: float) -> str:
    return f"{int(round(x)):,}".replace(",", " ") + " €"


def _as_sale(r: dict, srng: random.Random) -> None:
    """Turn a drawn rental into a sale, in place: price (agency fees included), fees, co-ownership charges and lots of a
    flat, property tax (unknown for some), new build, kind of sale, and the sentences of the description that state
    them. The rent keys are emptied (a rent is never stored on a sale). `srng` draws everything."""
    house = r["property_type"] == "house"
    value = (r["rent_cc"] - r["charges"]) * 12 / srng.uniform(0.036, 0.046)
    u = srng.random()
    kind = "viager" if u < VIAGER_SHARE else "occupied" if u < VIAGER_SHARE + OCCUPIED_SHARE else "standard"
    price = value * (srng.uniform(0.25, 0.35) if kind == "viager" else 0.85 if kind == "occupied" else 1.0)
    price = float(round(price, -3))
    payer, pct = (None, None) if r["agency_name"] == "Particulier" else \
        ("seller", None) if srng.random() < 0.55 else ("buyer", srng.choice([4.0, 4.5, 5.0]))
    condo_fees = lots = None
    if not house:
        if srng.random() < CONDO_FEES_KNOWN_SHARE:
            condo_fees = float(round(r["charges"] * 12 * srng.uniform(0.8, 1.1), -1))
        if srng.random() < CONDO_LOTS_KNOWN_SHARE:
            lots = srng.choice([8, 12, 18, 24, 36, 48, 60, 85, 120])
    tax = float(round(r["surface"] * srng.uniform(13, 22), -1)) if srng.random() < TAX_KNOWN_SHARE else None
    words = []
    if kind == "viager":
        words.append(f"Vente en viager occupé, rente de {_euros(value * srng.uniform(0.0015, 0.0025))} par mois.")
    elif kind == "occupied":
        words.append(f"Bien vendu loué, locataire en place (loyer de {_euros(r['rent_cc'])} par mois).")
    words.append(f"Honoraires de {pct:g} % TTC à la charge de l'acquéreur." if payer == "buyer" else
                 "Honoraires à la charge du vendeur." if payer == "seller" else "Vente de particulier à particulier.")
    if lots and condo_fees:
        words.append(f"Copropriété de {lots} lots, charges annuelles de {_euros(condo_fees)}.")
    elif lots:
        words.append(f"Copropriété de {lots} lots.")
    elif condo_fees:
        words.append(f"Charges de copropriété : {_euros(condo_fees)} par an.")
    if tax:
        words.append(f"Taxe foncière : {_euros(tax)} par an.")
    d = r["description"]
    for old, new in SALE_CLOSERS.items():
        d = d.replace(old, new)
    if kind != "standard":
        for old in OCCUPIED_CLOSERS:
            d = d.replace(old, "Visites sur rendez-vous.")
    tail = " Annonce fictive de démonstration."
    r["description"] = d[:-len(tail)] + " " + " ".join(words) + tail
    r.update({"rent_cc": None, "charges": None, "charges_known": None, "deal": "buy", "price": price,
              "price_kind": "sale", "fees_payer": payer, "fees_pct": pct,
              "price_excl_fees": float(round(price / (1 + pct / 100))) if pct else None,
              "condo_fees_year": condo_fees, "property_tax_year": tax, "condo_lots": lots,
              "new_build": False if r["year_built"] is not None else None})


# ----------------------------------------------------------------------------------------------- placeholder photos
# The dashboard serves pictures from <captures dir>/photos/<site>/<external_id>/<file> at the relative address
# api/capture/photo/<site>/<external_id>/<file> (web/dash/capture.py get_photo: <site> must be a site of the capture
# configuration, <file> 16 hex digits + ".jpg", served as JPEG). The demo listings (source "demo") keep these relative
# addresses in `listings.photos`, which the adapter passes through (web/dash/adapter.py _photos). The folder name is
# a known capture site only because the route accepts nothing else; the listings stay those of the "demo" source.
PHOTO_SITE = "pap"
PHOTO_PREFIX = "api/capture/photo"
PLAN_SHARE = 0.2                     # listings whose last picture is a floor plan


def _sid(n: int) -> str:
    return f"demo{n:05d}"


def _photo_original(n: int, k: int) -> str:
    return f"https://img.example.invalid/demo/{n}/{k}.jpg"


def photo_file(url: str) -> str:
    """The stored file name of a picture: the rule of web/dash/capture.py photo_file (sha1 of its original URL)."""
    import hashlib
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".jpg"


def photo_rel(n: int, k: int) -> str:
    return f"{PHOTO_PREFIX}/{PHOTO_SITE}/{_sid(n)}/{photo_file(_photo_original(n, k))}"


def _photos_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("demo_photos", Path(__file__).resolve().parent / "demo" / "photos.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_photos(out: Path, conn, seed: int, stamp: str) -> dict:
    """Draw the pictures of every listing of the database into var/captures/photos/<site>/<id>/ (with the index.json
    of the uploaded pictures' layout), and name the floor plans in photo_gallery (kind "plan": the page puts them
    first and labels them, as it does for a plan found by the real pipeline)."""
    import json as _json
    from appart.features import photohash, photokind
    from PIL import Image

    pics = _photos_module()
    base = out / "var" / "captures" / "photos" / PHOTO_SITE
    n_files = n_bytes = n_plans = 0
    rows = conn.execute("SELECT id, source_id, photos, rooms FROM listings WHERE source = 'demo' ORDER BY id").fetchall()
    for lid, sid, photos, rooms in rows:
        n = int(sid[4:])
        urls = _json.loads(photos or "[]")
        rng = random.Random(f"photos-{seed}-{n}")
        plan = len(urls) >= 4 and rng.random() < PLAN_SHARE
        folder = base / sid
        folder.mkdir(parents=True, exist_ok=True)
        index = []
        for k, (rel, (kind, data)) in enumerate(zip(urls, pics.listing_pictures(rng, len(urls), rooms or 3, plan))):
            name = rel.rsplit("/", 1)[1]
            (folder / name).write_bytes(data)
            n_files, n_bytes = n_files + 1, n_bytes + len(data)
            index.append({"url": _photo_original(n, k), "file": name, "order": k, "kind": "gallery",
                          "width": pics.W, "height": pics.H, "bytes": len(data), "received_at": stamp})
            if kind == "plan":
                n_plans += 1
                with Image.open(folder / name) as im:
                    h, v = photohash.dhash(folder / name), photohash.dhash(_transposed(im))
                conn.execute("INSERT OR REPLACE INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, "
                             "bytes, generic, checked_at, kind, kind_by, kind_version) "
                             "VALUES (?, ?, 'ok', ?, ?, ?, ?, ?, 0, ?, 'plan', 'rule', ?)",
                             (lid, rel, photohash.to_hex(h), photohash.to_hex(v), pics.W, pics.H, len(data), stamp,
                              photokind.VERSION))
        (folder / "index.json").write_text(_json.dumps(index, separators=(",", ":")), encoding="utf-8")
    conn.commit()
    return {"files": n_files, "plans": n_plans, "kb": round(n_bytes / 1024)}


def _transposed(im):
    import io
    from PIL import Image
    buf = io.BytesIO()
    im.transpose(Image.Transpose.TRANSPOSE).save(buf, "PNG")
    buf.seek(0)
    return buf


# ----------------------------------------------------------------------------------------------- demo household
# Three members with fixed ids (shape of web/dash/auth.py MEMBER_ID). In demo mode (AFFUT_AUTH_MODE=none) every
# visitor without a session acts as the oldest active owner: Alice. A session cookie of another member (written by
# scripts/demo/sessions.py, see scripts/run_demo.sh) takes precedence over the demo actor.
DEMO_MEMBERS = [("m_demaaaaaaa", "Alice", "owner", 0, 30), ("m_dembbbbbbb", "Bruno", "member", 1, 29),
                ("m_demccccccc", "Chloé", "viewer", 2, 28)]          # (id, name, role, colour, days before --now)
DEMO_BUDGET = {"rent_max": 2000, "surface_min": 65, "rooms_min": 3}
DEMO_WEIGHTS = {"drive": 17, "paris": 18}
DEFAULT_PORT = 8800
SCORING_VERSION = 6                 # web/static/js/scoring.js DEFAULTS.version
# Bruno's formula: the car and the cost first, transit and the neighbourhood far behind, more weight on the household's
# summer-comfort criterion, a cellar liked and a ground floor disliked. Alice has no stored formula (the defaults).
BRUNO_FORMULA = {
    "version": SCORING_VERSION,
    "weights": {"drive": 32, "paris": 4, "cost": 28, "surface": 12, "parking": 14, "outdoor": 3, "capped": 2,
                "safety": 3, "supermarket": 2, "pharmacy": 1, "x_confort_ete": 14, "x_boulangerie_a_pied": 2},
    "cost": {"full": 900, "zero": 2100},
    "likes": {"cellar": 4, "ground_floor": -6},
}
# Household criteria of the demo: examples of examples/criteria/ installed in <out>/criteria/, switched on, and
# evaluated by the real code (critrun, no model). Changes to the installation's own copy of criterion.toml. The other
# examples need a model or the AI sheet (home.*, enrichments): without one, surface_ponderee would count every
# terrace as "+ 0 m² d'extérieur", so it is not installed.
DEMO_CRITERIA = {"confort_ete": {"weight": 8}, "boulangerie_a_pied": {"weight": 6}}
FAVOURITE_POOL = 14                 # favourites and statuses are drawn among the best ranked listings


def write_affut_toml(out: Path, port: int = DEFAULT_PORT, kind: str = "rent") -> Path:
    """affut.toml of the demo installation: localhost only (the demo mode needs it), paths relative to this file.
    In buy, a household that buys: search.kind, the price budget and its loan (finance)."""
    lines = ["# DEMO installation written by scripts/make_demo_data.py: fictional data, localhost only.",
             "schema = 1", "[server]", f'public_url = "http://localhost:{port}/"', 'host = "127.0.0.1"', f"port = {port}",
             "[paths]", 'var_dir = "var"', 'data_dir = "data"', 'routing_dir = "data"',
             'criteria_dir = "criteria"',
             "[household.setup]", "done = true", "[household.budget]"]
    lines += [f"{k} = {_toml(v)}" for k, v in (DEMO_BUDGET_BUY if kind == "buy" else DEMO_BUDGET).items()]
    if kind == "buy":
        lines += ["[household.finance]"] + [f"{k} = {_toml(v)}" for k, v in DEMO_FINANCE.items()]
        lines += ["[household.search]", 'kind = "buy"']
    lines += ["[household.default_weights]"] + [f"{k} = {_toml(v)}" for k, v in DEMO_WEIGHTS.items()]
    # the search area: the 45 minute driving zone of `drive` (data/iso_drive.geojson, iso_rings), as in a real install
    lines += ["[household.search.zone]", 'kind = "isochrone"', 'destination = "drive"', "minutes = 45"]
    text = "\n".join(lines) + "\n" + household_seed_toml()
    p = out / "affut.toml"
    p.write_text(text, encoding="utf-8")
    return p


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_web_module(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"demo_dash_{name}", REPO / "web" / "dash" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _falling(x, full, zero) -> float:
    return 1.0 if x <= full else 0.0 if x >= zero else (zero - x) / (zero - full)


def ranked_listings(conn, kind: str = "rent") -> list[str]:
    """Active demo listings, best first by a proxy of the page's default score (static/js/scoring.js): those inside
    the household's cuts first (DEMO_BUDGET rent, surface and rooms; not furnished; at most the drive cut's 45
    minutes; rent per m² of a whole flat; in buy DEMO_BUDGET_BUY price, surface and rooms, a plain sale), each part
    ordered by the notes of the cost (rent or price), the surface and the two journeys with the demo weights. Ties
    broken by source id."""
    from appart.customcrit import _minutes_of
    mins: dict = {}
    for lid, did, data in conn.execute("SELECT listing_id, destination_id, data FROM features_dest"):
        mins.setdefault(lid, {})[did] = _minutes_of(json.loads(data or "null"))
    buy = kind == "buy"
    b, top = (DEMO_BUDGET_BUY, "price_max") if buy else (DEMO_BUDGET, "rent_max")
    plain = {lid for (lid,) in conn.execute("SELECT listing_id FROM sale_kinds WHERE kind = 'standard'")} if buy else set()
    out = []
    for lid, sid, rent, surface, rooms, furnished in conn.execute(
            f"SELECT id, source_id, {'price' if buy else 'rent_cc'}, surface, rooms, furnished FROM listings "
            "WHERE source = 'demo' AND status = 'active' ORDER BY source_id"):
        drive, paris = mins.get(lid, {}).get("drive"), mins.get(lid, {}).get("paris")
        inside = (rent is not None and rent <= b[top] and surface is not None and surface >= b["surface_min"]
                  and rooms is not None and rooms >= b["rooms_min"] and not furnished
                  and drive is not None and drive <= 45 and (lid in plain if buy else rent / surface >= 9))
        notes = (20 * _falling(rent or 9e9, b[top] * 0.5, b[top] * 1.1)
                 + 20 * (1 - _falling(surface or 0, b["surface_min"], b["surface_min"] * 1.25))
                 + DEMO_WEIGHTS["drive"] * (_falling(drive, 10, 45) if drive is not None else 0)
                 + DEMO_WEIGHTS["paris"] * (_falling(paris, 25, 60) if paris is not None else 0.3))
        out.append((not inside, -round(notes, 6), sid))
    return [sid for *_, sid in sorted(out)]


def _demo_cfg(affut_toml: Path):
    """The configuration of the demo installation as the commands load it (appart.config.load_config), without the
    caller's environment, the model off."""
    from appart import deploy as deploy_mod, household as household_mod
    from appart.config import APP_DIR as APP, Config, layered_raw
    d = deploy_mod.load(affut_toml, env={})
    h = household_mod.load(d)
    raw = layered_raw(d, h)
    raw["enrich"] = {**(raw.get("enrich") or {}), "enabled": False}
    return Config(raw=raw, base=APP, deploy=d, household=h)


def install_criteria(out: Path, affut_toml: Path, stamp: str) -> dict:
    """The household's own criteria of the demo: the examples of DEMO_CRITERIA copied from examples/criteria/ into
    <out>/criteria/<slug>/ (folders 750, files 640, as examples/criteria/README.md asks), switched on, then synced to
    dashboard.db (local_criteria) and evaluated by the real run (critrun.run: field, keyword and poi analyzers and
    the modules, no model), which writes analyzer_answers and criteria_evals in appart.db. Times are `stamp`."""
    import shutil

    from appart import analyzers, critlocal, critrun, customcrit
    cdir = out / "criteria"
    shutil.rmtree(cdir, ignore_errors=True)
    cdir.mkdir(parents=True)
    for slug, changes in DEMO_CRITERIA.items():
        folder = cdir / slug
        shutil.copytree(REPO / "examples" / "criteria" / slug, folder, ignore=shutil.ignore_patterns("__pycache__"))
        toml = folder / "criterion.toml"
        text = toml.read_text(encoding="utf-8")
        for key, value in {"state": "active", **changes}.items():
            text, n = re.subn(rf"^{key} = .*$", f"{key} = {_toml(value)}", text, count=1, flags=re.M)
            assert n == 1, f"{slug}: no {key} in criterion.toml"
        toml.write_text(text, encoding="utf-8")
        for p in [folder, *folder.rglob("*")]:
            p.chmod(0o750 if p.is_dir() else 0o640)
    cdir.chmod(0o750)
    cfg = _demo_cfg(affut_toml)
    clocks = [(m, m._now) for m in (critlocal, critrun, customcrit, analyzers)]
    for m, _ in clocks:
        m._now = lambda: stamp
    try:
        res = critrun.run(cfg)
    finally:
        for m, f in clocks:
            m._now = f
    errors = {**res["errors"], **((res.get("synced") or {}).get("errors") or {})}
    if errors or res["calls"]:
        raise RuntimeError(f"demo criteria: {errors or res}")
    return {"criteria": sorted(res["by_criterion"]), "evaluated": res["evaluated"]}


def build_household(out: Path, affut_toml: Path, conn, seed: int, now: datetime, kind: str = "rent") -> dict:
    """var/dashboard.db of the demo: the household settings and destinations of the seed (by the dashboard's own
    migration, web/dash/schema.py), the three members, Bruno's formula (BRUNO_FORMULA), favourites and shared
    statuses with their history (who, when) on well-ranked listings inside the cuts (ranked_listings), and one shared
    contact rating. Every time is relative to `now`; the listings are drawn with `seed`."""
    import sqlite3

    from appart import deploy as deploy_mod

    userdb, schema = _load_web_module("userdb"), _load_web_module("schema")
    path = out / "var" / "dashboard.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    ago = lambda **kw: _iso(now - timedelta(**kw))
    d = deploy_mod.load(affut_toml, env={})
    db = sqlite3.connect(str(path))
    try:
        db.executescript(userdb.DDL)
        with db:          # the one-time steps of userdb.connect: nothing to migrate in a new database
            for flag in ("profiles_v1", "status_history_v1"):
                db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (flag, ago(days=30)))
        schema.migrate(db, path, deploy=d, backup_dir=out / "var" / "backup", now=ago(days=30))
        with db:
            for mid, name, role, color, days in DEMO_MEMBERS:
                t = ago(days=days)
                db.execute("INSERT INTO members(id, display_name, role, color, email, created_at, updated_at, disabled_at) "
                           "VALUES (?, ?, ?, ?, NULL, ?, ?, NULL)", (mid, name, role, color, t, t))
            # favourites and statuses on listings a household would keep: inside its cuts, among the best ranked
            ranked = ranked_listings(conn, kind)
            rng = random.Random(f"household-{seed}")
            pick = rng.sample(ranked[:max(FAVOURITE_POOL, 10)], min(10, len(ranked)))
            alice, bruno, _ = (m[0] for m in DEMO_MEMBERS)
            # Bruno's own formula (Alice keeps the page's defaults): stored partial, merged over the defaults by the
            # page (static/js/scoring.js mergeSettings)
            db.execute("INSERT INTO formulas(profile, settings, base, state, updated_at) VALUES (?, ?, NULL, 'settled', ?)",
                       (bruno, json.dumps(BRUNO_FORMULA, ensure_ascii=False, sort_keys=True), ago(days=5, hours=5)))
            favs = {alice: pick[0:4], bruno: pick[2:6]}           # two in common
            for member, sids in favs.items():
                for i, sid in enumerate(sids):
                    db.execute("INSERT INTO favourites(profile, source, source_id, at) VALUES (?, 'demo', ?, ?)",
                               (member, sid, ago(days=6 - i, hours=3 if member == bruno else 0)))
            # shared statuses, each change with its author: (listing, [(status, member, days ago)])
            story = [(pick[0], [("a_contacter", alice, 6), ("contacte", bruno, 4), ("visite_prevue", bruno, 2)]),
                     (pick[2], [("a_contacter", bruno, 5), ("contacte", alice, 3)]),
                     (pick[4], [("visite", alice, 3)]),
                     (pick[6], [("ecarte", bruno, 2)]),
                     (pick[7], [("a_contacter", alice, 1)])]
            for sid, steps in story:
                for status, member, days in steps:
                    db.execute("INSERT INTO status_history(source, source_id, status, profile, at, origin) "
                               "VALUES ('demo', ?, ?, ?, ?, 'live')", (sid, status, member, ago(days=days, hours=2)))
                db.execute("INSERT INTO listing_state(source, source_id, status, updated_at) VALUES ('demo', ?, ?, ?)",
                           (sid, steps[-1][0], ago(days=steps[-1][2], hours=2)))
            db.execute("INSERT INTO contact_ratings(source, source_id, rating, profile, at) VALUES ('demo', ?, 4, ?, ?)",
                       (pick[0], bruno, ago(days=4, hours=1)))
    finally:
        db.close()
    return {"members": len(DEMO_MEMBERS), "favourites": sum(len(v) for v in favs.values()), "statuses": len(story)}


def build_database(out: Path, cfg_path: Path, n_listings: int, seed: int, ref: dict, journeys: bool = True,
                   now: datetime | None = None, affut_toml: Path | None = None, kind: str = "rent") -> dict:
    sys.path.insert(0, str(APP_DIR))
    from appart.collect import run_source
    from appart.config import load_config
    from appart.db import connect
    from appart.sources.base import Check, Item, SearchResult, Source, scope_check
    from appart.store import signature
    from appart.features import commute, compute

    # the straight-line fallback of the features step, replaced by the time the two outlines imply (drive_minutes):
    # a listing shows at most 30 minutes by car exactly when it lies inside the 30 minute outline, as with a router
    def zone_drive_time(origin, dest, params):
        return {"minutes": drive_minutes(origin[0], origin[1]), "method": "estimate"}

    commute.drive_time = compute.drive_time = zone_drive_time

    cfg = load_config(cfg_path)
    db = cfg.db_path
    db.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)

    now = now or _default_now()
    rng = random.Random(seed)
    scope = listing_communes(ref)
    days = DAYS
    run_at = lambda d: now - timedelta(days=days - 1 - d, minutes=LAST_RUN_MIN)     # start of the collection of day d
    plan = []
    for n in range(1, n_listings + 1):
        rec = _listing(rng, n, rng.choice(scope), random.Random(f"listing-text-{seed}-{n}"))
        if kind == "buy":
            _as_sale(rec, random.Random(f"sale-{seed}-{n}"))
        appear = rng.randint(0, days - 1)
        gone = appear + rng.randint(3, 12) if rng.random() < 0.25 else None
        rent_change = (appear + rng.randint(1, 6), -rng.choice([20.0, 30.0, 50.0, 100.0])) if rng.random() < 0.12 else None
        plan.append((f"demo{n:05d}", rec, appear, gone, rent_change))

    class DemoSource(Source):
        name = "demo"
        day = 0

        def search(self, client):
            res = SearchResult(complete=True)
            for sid, rec, appear, gone, change in plan:
                if appear <= self.day and (gone is None or self.day < gone):
                    r = dict(rec)
                    if change and self.day >= change[0] and r.get("deal") == "buy":     # a price drop
                        r["price"] = r["price"] + change[1] * PRICE_DROP
                        if r["fees_pct"]:
                            r["price_excl_fees"] = float(round(r["price"] / (1 + r["fees_pct"] / 100)))
                    elif change and self.day >= change[0]:
                        r["rent_cc"] = r["rent_cc"] + change[1]
                    r["published_at"] = _iso(run_at(appear))
                    sc, reason = scope_check(self.cfg, r)
                    res.items.append(Item(sid, r, {"id": sid, "demo": True}, signature(r), sc, reason))
            return res

        def check_removed(self, client, listing):
            return Check("inconclusive", "demo")

    class Client:
        requests_made = 0

    src = DemoSource(cfg)
    conn = connect(db)
    for d in range(days):
        src.day = d
        start = run_at(d)
        clock = iter(_iso(start + timedelta(seconds=k // 4)) for k in range(10**6))   # 4 clock reads per second
        run_source(conn, cfg, src, Client(), now_fn=lambda: next(clock))
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM listings GROUP BY status").fetchall())
    stamp = _iso(now - timedelta(minutes=LAST_RUN_MIN - 10))
    if journeys:
        counts["journeys"] = build_journeys(out, cfg, conn, ref, stamp)
    counts["photos"] = write_photos(out, conn, seed, stamp)
    if affut_toml is not None:
        counts["household"] = build_household(out, affut_toml, conn, seed, now, kind)
        conn.commit()
        counts["criteria"] = install_criteria(out, affut_toml, stamp)
    conn.close()
    return counts


def _default_now() -> datetime:
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def parse_now(text: str) -> datetime:
    """--now: an ISO date-time (UTC when no offset is given), e.g. 2026-11-20T09:00:00Z."""
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(REPO / "demo"), help="output directory (default: ./demo, ignored by git)")
    ap.add_argument("--listings", type=int, default=400, help="listings drawn (those outside the search criteria are set aside, as a real collect would)")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--reference-only", action="store_true", help="reference files and configuration only, no database")
    ap.add_argument("--no-journeys", action="store_true", help="no transit network nor door-to-door journeys (faster)")
    ap.add_argument("--now", type=parse_now, default=None,
                    help="anchor of the dataset's dates, ISO UTC (default: the current time); fixed for reproducible output")
    ap.add_argument("--kind", choices=("rent", "buy"), default="rent",
                    help="rent: a household that rents, rental listings (default); buy: a household that buys, sales")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"port written in affut.toml (public_url http://localhost:PORT/, default {DEFAULT_PORT})")
    args = ap.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ref = build_reference(out)
    cfg_path = write_config(out, args.kind)
    affut_toml = write_affut_toml(out, args.port, args.kind)
    print(f"reference files and configuration: {out}")
    if not args.reference_only:
        now = args.now or _default_now()
        counts = build_database(out, cfg_path, args.listings, args.seed, ref, not args.no_journeys, now, affut_toml,
                                args.kind)
        print(f"database: {out / 'var' / 'appart.db'} {counts} (dates anchored to {_iso(now)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
