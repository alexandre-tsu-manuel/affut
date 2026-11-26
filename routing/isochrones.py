#!/usr/bin/env python3
"""Travel-time zones (isochrones) as GeoJSON for the dashboard map and the search zone. Fully local (Valhalla
in-process).

    .venv/bin/python isochrones.py --dest LAT,LON                      # driving zones + sanity check
    .venv/bin/python isochrones.py --dest LAT,LON --costing bicycle    # cycling zones
    .venv/bin/python isochrones.py --walk --stations stations.json --walk-lines "Line A,Line B"

<routing-dir>/iso_drive.geojson  zones from which the destination is reached within N rush-hour minutes (reverse
                        isochrone = direction origin -> destination). By car the graph has no traffic, so each
                        rush-hour target is converted into a free-flow budget with the FLAT model of the rush file:
                            free_flow_min = (rush_min - fixed_overhead_min) / default_multiplier
                        By bicycle the budget is the free-flow time (no rush model). The property keeps the name
                        rush_min in both cases (the search zone reads it).
                        Re-run after changing the rush file (or after `drive.py --calibrate`).
<routing-dir>/iso_walk.geojson   5 / 10 / 15 min walking zones around the stations (stations.json) served by the
                        lines of --walk-lines, outside the core of the network. Built only when lines are given.

Polygons: outer ring only, simplified by Valhalla (Douglas-Peucker, tolerance below),
coordinates rounded to 5 decimals (about 1 m), WGS84 lon/lat.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # run with -I too
import drive  # noqa: E402

RUSH_MINUTES = [10, 15, 20, 30, 45]
WALK_MINUTES = [5, 10, 15]
DRIVE_TOLERANCE_M = 50  # Douglas-Peucker tolerance for the driving zones
WALK_TOLERANCE_M = 15  # same for the walking zones
DIRECTION = "origin_to_destination"


def _iso(loc: dict, costing: str, minutes: list[float], tolerance_m: float, reverse: bool) -> dict:
    """{minutes: outer ring [[lon, lat], ...]} for one location; largest polygon of each contour."""
    res = drive.actor().isochrone({
        "locations": [loc], "costing": costing, "polygons": True, "reverse": reverse,
        "contours": [{"time": m} for m in minutes],
        "generalize": tolerance_m, "denoise": 1.0,
    })
    out = {}
    for f in res["features"]:
        g = f["geometry"]
        rings = [g["coordinates"][0]] if g["type"] == "Polygon" else [p[0] for p in g["coordinates"]]
        ring = max(rings, key=lambda r: abs(_area_km2(r)))
        ring = [[round(x, 5), round(y, 5)] for x, y in ring]
        dedup = [ring[0]]
        for p in ring[1:]:
            if p != dedup[-1]:
                dedup.append(p)
        if dedup[0] != dedup[-1]:
            dedup.append(dedup[0])
        if len(dedup) >= 4:
            asked = min(minutes, key=lambda m: abs(m - f["properties"]["contour"]))
            out[asked] = dedup
    return out


def _area_km2(ring) -> float:
    lat0 = math.radians(sum(p[1] for p in ring) / len(ring))
    kx, ky = 111.32 * math.cos(lat0), 110.57
    s = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        s += (x1 * kx) * (y2 * ky) - (x2 * kx) * (y1 * ky)
    return s / 2


def _inside(lon: float, lat: float, ring) -> bool:
    c = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _write(path: Path, features: list, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fc = {"type": "FeatureCollection", "meta": meta, "features": features}
    path.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")))


def _feature(ring, props: dict) -> dict:
    if _area_km2(ring) < 0:  # RFC 7946: exterior ring counter-clockwise
        ring = ring[::-1]
    return {"type": "Feature", "properties": props, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def build_drive(dest: dict, out: Path, minutes=RUSH_MINUTES, costing: str = "auto", rush: dict | None = None) -> list:
    rush = rush or drive.load_rush()
    bike = costing == "bicycle"
    mult, overhead = (1.0, 0.0) if bike else (rush["default_multiplier"], rush["fixed_overhead_min"])
    minutes = sorted(set(minutes))
    budgets = {m: round((m - overhead) / mult, 3) for m in minutes}
    rings = _iso(dest, costing, [b for b in budgets.values() if b > 0], DRIVE_TOLERANCE_M, reverse=True)
    feats = []
    for m in sorted(minutes, reverse=True):  # largest first so smaller zones draw on top
        ring = rings.get(budgets[m])
        if ring is None:
            print(f"{costing}: no contour for {m} min", file=sys.stderr)
            continue
        feats.append(_feature(ring, {"rush_min": m, "free_flow_min": round(budgets[m], 1), "multiplier": mult,
                                     "direction": DIRECTION, "costing": costing,
                                     "area_km2": round(abs(_area_km2(ring)), 1)}))
    model = ("free_flow_min = rush_min (bicycle: no rush model)" if bike else
             "free_flow_min = (rush_min - fixed_overhead_min) / default_multiplier, flat multiplier of the rush file "
             "(an assumption until calibrated)")
    _write(out, feats, {
        "what": f"{costing}, reverse isochrones to the destination (origin -> destination)",
        "destination": {"lat": round(dest["lat"], 5), "lon": round(dest["lon"], 5)},
        "model": model, "rush_file": None if bike else rush.get("path"),
        "multiplier": mult, "fixed_overhead_min": overhead, "simplify_tolerance_m": DRIVE_TOLERANCE_M,
        "engine": f"Valhalla {costing} costing, OpenStreetMap, no traffic"})
    return feats


def walk_stations(stations_json: Path, walk_lines) -> list:
    out = []
    for s in json.loads(Path(stations_json).read_text())["stations"]:
        if s.get("in_paris"):
            continue
        lines = [l["line"] if isinstance(l, dict) else l for l in s.get("lines", [])]
        if any(l in walk_lines for l in lines):
            out.append((s, lines))
    return out


def build_walk(stations_json: Path, walk_lines, out: Path) -> list:
    feats, failed = [], []
    for s, lines in walk_stations(stations_json, walk_lines):
        try:
            # reverse: walking TO the station
            rings = _iso({"lat": s["lat"], "lon": s["lon"]}, "pedestrian", WALK_MINUTES, WALK_TOLERANCE_M, reverse=True)
        except Exception as e:
            failed.append((s["name"], str(e)))
            continue
        for m in sorted(WALK_MINUTES, reverse=True):
            if m in rings:
                feats.append(_feature(rings[m], {"station_id": s["id"], "station": s["name"],
                                                 "lines": lines, "walk_min": m}))
            else:
                failed.append((s["name"], f"no {m} min contour"))
    _write(out, feats, {
        "what": "walking zones to stations outside the core of the network served by " + " or ".join(walk_lines),
        "simplify_tolerance_m": WALK_TOLERANCE_M,
        "engine": "Valhalla pedestrian costing (default 5.1 km/h), OpenStreetMap"})
    for f in failed:
        print("walk: FAILED", f, file=sys.stderr)
    return feats


def check_drive(feats: list, dest: dict, out: Path, communes_json: Path | None) -> None:
    by = {f["properties"]["rush_min"]: f["geometry"]["coordinates"][0] for f in feats}
    print(f"\nZones ({out.name}, {out.stat().st_size / 1024:.0f} KB), direction {DIRECTION} (reverse isochrone)")
    print(f"{'rush':>5} {'free':>6} {'x':>5} {'km2':>8} {'points':>6}  destination inside  nested in next")
    order = sorted(by)
    for i, m in enumerate(order):
        p = next(f["properties"] for f in feats if f["properties"]["rush_min"] == m)
        nested = ""
        if i + 1 < len(order):
            big = by[order[i + 1]]
            share = sum(_inside(x, y, big) for x, y in by[m]) / len(by[m])
            nested = f"{share:.1%} of vertices inside the {order[i + 1]} min zone"
        print(f"{m:>5} {p['free_flow_min']:>6} {p['multiplier']:>5} {abs(_area_km2(by[m])):>8.1f} {len(by[m]):>6}  "
              f"{str(_inside(dest['lon'], dest['lat'], by[m])):18}  {nested}")
    if not communes_json or not Path(communes_json).is_file():
        return
    communes = json.loads(Path(communes_json).read_text())["communes"]
    for m in (30,):
        if m not in by:
            continue
        ins = sorted(c["name"] for c in communes if _inside(c["centroid_lon"], c["centroid_lat"], by[m]))
        print(f"\nCommune centroids inside the {m} min zone: {len(ins)} of {len(communes)}")


def check_walk(feats: list, out: Path) -> None:
    st = {f["properties"]["station_id"] for f in feats}
    print(f"\nWalking zones ({out.name}, {out.stat().st_size / 1024:.0f} KB): {len(feats)} features, {len(st)} stations")
    bad = 0
    for sid in st:
        by = {f["properties"]["walk_min"]: f["geometry"]["coordinates"][0] for f in feats if f["properties"]["station_id"] == sid}
        ms = sorted(by)
        for a, b in zip(ms, ms[1:]):
            if sum(_inside(x, y, by[b]) for x, y in by[a]) / len(by[a]) < 0.9:
                bad += 1
    areas = {m: sorted(abs(_area_km2(f["geometry"]["coordinates"][0])) for f in feats if f["properties"]["walk_min"] == m)
             for m in WALK_MINUTES}
    for m, a in areas.items():
        if a:
            print(f"  {m:>2} min: area min {a[0]:.2f} / median {a[len(a) // 2]:.2f} / max {a[-1]:.2f} km2")
    print(f"  nesting problems (under 90 % of vertices inside the next zone): {bad}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", help="LAT,LON of the anchor destination (driving / cycling zones)")
    ap.add_argument("--costing", choices=drive.COSTINGS, default="auto")
    ap.add_argument("--rush", help="rush-hour model file (default: rush.toml next to drive.py)")
    ap.add_argument("--routing-dir", help="graph and output directory (default: $AFFUT_ROUTING_DIR or data/)")
    ap.add_argument("--minutes", default="", help="comma-separated zone minutes, added to 10,15,20,30,45")
    ap.add_argument("--out", help="driving zones file (default: <routing-dir>/iso_drive.geojson)")
    ap.add_argument("--communes", help="communes_scope.json or communes_all.json, for the sanity check")
    ap.add_argument("--walk", action="store_true", help="only the walking zones")
    ap.add_argument("--drive", action="store_true", help="only the driving / cycling zones")
    ap.add_argument("--stations", help="stations.json for the walking zones")
    ap.add_argument("--walk-lines", default="", help="comma-separated line names for the walking zones")
    a = ap.parse_args(argv)
    if a.routing_dir:
        drive.set_routing_dir(a.routing_dir)
    out_drive = Path(a.out) if a.out else drive.ROUTING_DIR / "iso_drive.geojson"
    out_walk = drive.ROUTING_DIR / "iso_walk.geojson"
    walk_lines = tuple(x.strip() for x in a.walk_lines.split(",") if x.strip())
    do_drive = a.drive or not a.walk
    do_walk = (a.walk or not a.drive) and walk_lines and a.stations
    if do_drive:
        if not a.dest:
            ap.error("--dest LAT,LON is required for the driving / cycling zones")
        dest = drive.parse_dest(a.dest)
        extra = [float(x) for x in a.minutes.split(",") if x.strip()]
        minutes = sorted(set(RUSH_MINUTES) | {int(m) if m == int(m) else m for m in extra})
        feats = build_drive(dest, out_drive, minutes, a.costing, drive.load_rush(a.rush))
        check_drive(feats, dest, out_drive, a.communes)
    if do_walk:
        check_walk(build_walk(Path(a.stations), walk_lines, out_walk), out_walk)
    elif a.walk:
        ap.error("--walk needs --stations FILE and --walk-lines \"A,B\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
