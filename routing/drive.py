#!/usr/bin/env python3
"""Offline driving (or cycling) times from rental listings to one destination (Valhalla, in-process).

Nothing here talks to the network: the routing graph is read from <routing-dir>/valhalla/tiles (built by
build_graph.py from an OpenStreetMap extract); the destination is given by the caller (`--dest lat,lon`).

Usage as a module (run with routing/.venv/bin/python, or see README for a subprocess call from another venv):

    from drive import drive_to_work
    rows = drive_to_work([(lat1, lon1), (lat2, lon2)], dest={"lat": ..., "lon": ...})

CLI:
    python drive.py --dest LAT,LON --lat LAT --lon LON
    python drive.py --dest LAT,LON --json-in points.json --json-out times.json
    python drive.py --dest LAT,LON --costing bicycle --json-in points.json --json-out times.json
    python drive.py --dest LAT,LON --sanity        # table for the communes of the zone nearest the destination
    python drive.py --dest LAT,LON --rush FILE --calibrate   # refit FILE from its measured trips
    python drive.py --dest LAT,LON --bench 500     # timing on N random points
Options: --rush FILE (rush-hour model; default: rush.toml next to this script, generic per-road-class factors),
         --routing-dir DIR (default: $AFFUT_ROUTING_DIR, else data/ next to this script).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUSH_TOML = HERE / "rush.toml"                       # published: generic per-road-class factors (see the file)
COSTINGS = ("auto", "bicycle")


def default_routing_dir() -> Path:
    return Path(os.environ.get("AFFUT_ROUTING_DIR") or (HERE / "data"))


ROUTING_DIR = default_routing_dir()
TILE_DIR = ROUTING_DIR / "valhalla" / "tiles"

# Valhalla's many-to-one matrix gets slower per point as the request grows (measured:
# 13 ms/point at 10 points, 36 ms/point at 96), so requests are cut in small chunks
# and the chunks are spread over short-lived worker processes.
MATRIX_CHUNK = 10  # points per matrix call
PARALLEL_FROM = 40  # use worker processes above this many points
MAX_WORKERS = 16
# straight-line fallback when a point cannot be routed (far from any road, outside the extract)
FALLBACK_DETOUR = 1.4
FALLBACK_KMH = {"auto": 30.0, "bicycle": 15.0}
SANITY_COUNT = 15

_actor = None


def set_routing_dir(path) -> None:
    """Use the graph under `path` (<path>/valhalla/tiles)."""
    global ROUTING_DIR, TILE_DIR, _actor
    ROUTING_DIR = Path(path)
    TILE_DIR = ROUTING_DIR / "valhalla" / "tiles"
    _actor = None


# --------------------------------------------------------------------------- engine

def valhalla_config() -> dict:
    import valhalla

    cfg = valhalla.get_config(tile_extract="", tile_dir=str(TILE_DIR), verbose=False)
    lim = cfg["service_limits"]
    for k in ("auto", "bicycle", "trace"):
        if k in lim:
            lim[k].update({kk: vv for kk, vv in {
                "max_matrix_location_pairs": 10_000_000,
                "max_locations": 100_000,
                "max_matrix_distance": 400_000.0,
            }.items() if kk in lim[k] or k == "auto"})
    lim.setdefault("isochrone", {}).update({"max_contours": 12, "max_time_contour": 180, "max_locations": 10})
    return cfg


def actor():
    global _actor
    if _actor is None:
        if not TILE_DIR.is_dir():
            raise SystemExit(f"Routing graph missing: {TILE_DIR}. Run: python build_graph.py")
        import valhalla

        _actor = valhalla.Actor(valhalla_config())
    return _actor


def parse_dest(text: str) -> dict:
    """"lat,lon" -> {"lat", "lon"}."""
    try:
        la, lo = (float(x) for x in str(text).split(","))
    except ValueError:
        raise SystemExit(f"--dest expects LAT,LON, got {text!r}") from None
    if not (-90 <= la <= 90 and -180 <= lo <= 180):
        raise SystemExit(f"--dest out of range: {text!r}")
    return {"lat": la, "lon": lo}


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def _matrix(points, to_dest: bool, dest: dict, costing: str):
    """Many-to-one (or one-to-many) time/distance matrix. Returns list of (sec, km, snap_m) or None."""
    return _matrix_chunked(points, to_dest, MATRIX_CHUNK, dest, costing)


def _matrix_chunked(points, to_dest: bool, size: int, dest: dict, costing: str):
    w = {"lat": dest["lat"], "lon": dest["lon"]}
    out = []
    for i in range(0, len(points), size):
        chunk = points[i:i + size]
        locs = [{"lat": la, "lon": lo} for la, lo in chunk]
        req = {"costing": costing, "units": "kilometers", "verbose": True}
        req["sources"], req["targets"] = (locs, [w]) if to_dest else ([w], locs)
        try:
            res = actor().matrix(req)
        except Exception:
            # one bad point (outside the extract, too far) fails the whole request: retry one by one
            if len(chunk) == 1:
                out.append(None)
            else:
                for p in chunk:
                    out.extend(_matrix_chunked([p], to_dest, 1, dest, costing))
            continue
        cells = [r[0] for r in res["sources_to_targets"]] if to_dest else res["sources_to_targets"][0]
        snapped = res["sources"] if to_dest else res["targets"]
        for (la, lo), cell, s in zip(chunk, cells, snapped):
            if cell is None or cell.get("time") is None:
                out.append(None)
                continue
            snap_m = haversine_km(la, lo, s["lat"], s["lon"]) * 1000 if s else None
            out.append((cell["time"], cell["distance"], snap_m))
    return out


def _class_seconds(pt, dest: dict, costing: str):
    """Route pt -> destination and split its time by road class. Returns {class: seconds} or None."""
    try:
        a = actor()
        route = a.route({"locations": [{"lat": pt[0], "lon": pt[1]}, {"lat": dest["lat"], "lon": dest["lon"]}],
                         "costing": costing, "units": "kilometers", "directions_type": "none"})
        shape = route["trip"]["legs"][0]["shape"]
        req = {"encoded_polyline": shape, "costing": costing, "shape_match": "edge_walk",
               "filters": {"action": "include",
                           "attributes": ["edge.road_class", "node.elapsed_time"]}}
        try:
            tr = a.trace_attributes(req)
        except Exception:
            req["shape_match"] = "map_snap"
            tr = a.trace_attributes(req)
        out, prev = {}, 0.0
        for e in tr["edges"]:
            t = e.get("end_node", {}).get("elapsed_time")
            if t is None:
                continue
            c = e.get("road_class", "other")
            out[c] = out.get(c, 0.0) + max(0.0, t - prev)
            prev = t
        return out if prev > 0 else None
    except Exception:
        return None


def _work_chunk(args):
    """One chunk of points: matrix to the destination, matrix back, road-class split. Runs in a worker process too:
    everything it needs travels in `args`."""
    pts, return_trip, with_classes, dest, costing, tiles = args
    if Path(tiles) != TILE_DIR:
        set_routing_dir(Path(tiles).parent.parent)
    fwd = _matrix(pts, True, dest, costing)
    back = _matrix(pts, False, dest, costing) if return_trip else [None] * len(pts)
    cls = [(_class_seconds(p, dest, costing) if (with_classes and f) else None) for p, f in zip(pts, fwd)]
    return fwd, back, cls


def _compute(points, return_trip: bool, with_classes: bool, dest: dict, costing: str):
    jobs = [(points[i:i + MATRIX_CHUNK], return_trip, with_classes, dest, costing, str(TILE_DIR))
            for i in range(0, len(points), MATRIX_CHUNK)]
    if len(points) < PARALLEL_FROM:
        parts = [_work_chunk(j) for j in jobs]
    else:
        workers = min(MAX_WORKERS, os.cpu_count() or 1, len(jobs))
        # short-lived worker processes, all gone when the pool closes
        with ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(_work_chunk, jobs))
    fwd, back, cls = [], [], []
    for f, b, c in parts:
        fwd += f
        back += b
        cls += c
    return fwd, back, cls


# --------------------------------------------------------------------------- rush-hour model

def load_rush(path: Path | None = None) -> dict:
    """The rush-hour model of `path` (default: the published rush.toml). A missing file or key: a uniform (flat)
    multiplier of 1.7."""
    path = Path(path) if path else RUSH_TOML
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    m = cfg.get("model", {})
    return {
        "mode": m.get("mode", "flat"),
        "default_multiplier": float(m.get("default_multiplier", 1.7)),
        "calibration_scale": float(m.get("calibration_scale", 1.0)),
        "fixed_overhead_min": float(m.get("fixed_overhead_min", 0.0)),
        "factors": {k: float(v) for k, v in cfg.get("road_class_factor", {}).items()},
        "trips": cfg.get("calibration", {}).get("trips", []),
        "path": str(path),
    }


def rush_flat(free_flow_min: float, rush: dict) -> float:
    """Flat model: overhead + default_multiplier * free-flow minutes."""
    return rush["fixed_overhead_min"] + rush["default_multiplier"] * free_flow_min


def class_weighted_factor(class_sec: dict, rush: dict) -> float:
    """Time-weighted mean of the per-road-class factors over a route (before calibration_scale)."""
    f = rush["factors"]
    other = f.get("other", rush["default_multiplier"])
    total = sum(class_sec.values())
    return sum(s * f.get(c, other) for c, s in class_sec.items()) / total


def rush_by_class(free_flow_min: float, class_sec: dict, rush: dict) -> float:
    """Road-class model: overhead + calibration_scale * free-flow * weighted class factor."""
    return rush["fixed_overhead_min"] + rush["calibration_scale"] * free_flow_min * class_weighted_factor(class_sec, rush)


# --------------------------------------------------------------------------- public API

def drive_to_work(points, rush: dict | None = None, return_trip: bool = True, dest: dict | None = None,
                  costing: str = "auto") -> list[dict]:
    """Travel time from each (lat, lon) to the destination `dest` ({"lat", "lon"}).

    Returns one dict per point, same order:
      free_flow_min, distance_km  home -> destination without traffic (Valhalla `costing`)
      rush_hour_min               car: morning rush estimate (see rush.toml; an estimate, not a measurement);
                                  bicycle: the free-flow time (no rush model)
      rush_multiplier             rush_hour_min / free_flow_min actually applied
      method                      "valhalla+road_class" | "valhalla+flat" | "valhalla+bicycle" | "haversine_fallback"
      class_min                   free-flow minutes per road class (car, road_class mode only)
      snap_m                      distance from the point to the road it was snapped to
      straight_km                 straight-line distance to the destination
      back_free_flow_min, back_distance_km, back_rush_hour_min   destination -> home (car, flat model; null by bicycle)
    """
    if dest is None:
        raise ValueError("drive_to_work: no destination (dest={'lat': ..., 'lon': ...})")
    if costing not in COSTINGS:
        raise ValueError(f"costing must be one of {COSTINGS}: {costing!r}")
    bike = costing == "bicycle"
    rush = rush or load_rush()
    points = [(float(la), float(lo)) for la, lo in points]
    if not points:
        return []
    w = {"lat": float(dest["lat"]), "lon": float(dest["lon"])}
    with_classes = rush["mode"] == "road_class" and not bike
    fwd, back, classes = _compute(points, return_trip and not bike, with_classes, w, costing)

    rows = []
    for pt, f, b, cs in zip(points, fwd, back, classes):
        straight = haversine_km(pt[0], pt[1], w["lat"], w["lon"])
        row = {"lat": pt[0], "lon": pt[1], "straight_km": round(straight, 2)}
        if f:
            free = f[0] / 60.0
            row.update(free_flow_min=round(free, 1), distance_km=round(f[1], 2),
                       snap_m=None if f[2] is None else round(f[2]))
            if bike:
                r = free
                row["method"] = "valhalla+bicycle"
            elif cs:
                r = rush_by_class(free, cs, rush)
                tot = sum(cs.values())
                row["class_min"] = {c: round(free * s / tot, 1) for c, s in sorted(cs.items(), key=lambda x: -x[1])}
                row["method"] = "valhalla+road_class"
            else:
                r = rush_flat(free, rush)
                row["method"] = "valhalla+flat"
        else:
            km = straight * FALLBACK_DETOUR
            free = km / FALLBACK_KMH[costing] * 60
            r = free if bike else rush_flat(free, rush)
            row.update(free_flow_min=round(free, 1), distance_km=round(km, 2), snap_m=None,
                       method="haversine_fallback")
        row["rush_hour_min"] = round(r, 1)
        row["rush_multiplier"] = round(r / free, 2) if free > 0 else None
        if return_trip:
            if b and not bike:
                bf = b[0] / 60.0
                row.update(back_free_flow_min=round(bf, 1), back_distance_km=round(b[1], 2),
                           back_rush_hour_min=round(rush_flat(bf, rush), 1))
            else:
                row.update(back_free_flow_min=None, back_distance_km=None, back_rush_hour_min=None)
        rows.append(row)
    return rows


route_to = drive_to_work


# --------------------------------------------------------------------------- calibration

def calibrate(dest: dict, rush_path: Path, dry_run: bool = False) -> dict:
    """Refit default_multiplier and calibration_scale from [[calibration.trips]] of the rush file `rush_path`.

    Both are fitted as the geometric mean of measured/predicted ratios (least
    squares on log time, so a 20 % error weighs the same on short and long trips,
    which matches a score in 1/time^2). Per-class factors are left untouched.
    """
    rush = load_rush(rush_path)
    trips = [t for t in rush["trips"] if {"lat", "lon", "minutes"} <= set(t)]
    if not trips:
        print(f"No trips in {rush_path} ([[calibration.trips]] with lat, lon, minutes). Nothing to fit.")
        return {}
    base = dict(rush, calibration_scale=1.0, mode="road_class")
    rows = drive_to_work([(t["lat"], t["lon"]) for t in trips], rush=base, dest=dest)
    oh = rush["fixed_overhead_min"]
    flat_logs, scale_logs = [], []
    print(f"{'measured':>8} {'free':>6} {'old est':>8} {'ratio/free':>10}  direction  note")
    for t, r in zip(trips, rows):
        if r["method"] == "haversine_fallback":
            print(f"  skipped (not routable): {t}")
            continue
        back = t.get("direction", "to_work") == "from_work"
        free = r["back_free_flow_min"] if back else r["free_flow_min"]
        meas = float(t["minutes"]) - oh
        if not free or meas <= 0:
            continue
        flat_logs.append(math.log(meas / free))
        old = rush_flat(free, rush) if back else None
        if not back and r["method"] == "valhalla+road_class":
            model1 = r["rush_hour_min"] - oh  # with scale 1
            scale_logs.append(math.log(meas / model1))
            old = oh + rush["calibration_scale"] * model1
        print(f"{t['minutes']:>8} {free:>6.1f} {old if old is not None else float('nan'):>8.1f} {meas / free:>10.2f}  "
              f"{'from_work' if back else 'to_work':9}  {t.get('note', '')}")
    if not flat_logs:
        print("No usable trip.")
        return {}
    new = {"default_multiplier": round(math.exp(sum(flat_logs) / len(flat_logs)), 3)}
    if scale_logs:
        new["calibration_scale"] = round(math.exp(sum(scale_logs) / len(scale_logs)), 3)
    print(f"\n{len(flat_logs)} trip(s) used" + (" - fewer than 5: treat the fit as indicative" if len(flat_logs) < 5 else ""))
    for k, v in new.items():
        print(f"  {k}: {rush[k]} -> {v}")
    if dry_run:
        print(f"dry run: {rush_path} not modified")
        return new
    text = Path(rush_path).read_text()
    for k, v in new.items():
        text, n = re.subn(rf"(?m)^{k}\s*=\s*[-+0-9.eE_]+", f"{k} = {v}", text, count=1)
        if n != 1:
            raise SystemExit(f"could not find '{k} = ...' line in {rush_path}")
    tomllib.loads(text)  # must still parse
    Path(rush_path).write_text(text)
    print(f"written to {rush_path}")
    return new


# --------------------------------------------------------------------------- CLI helpers

def _read_points(path: str):
    """Accepts [[lat, lon], ...], [{"lat":..,"lon":..,...}, ...] or {"points": [...]}; keeps extra keys."""
    data = json.loads(Path(path).read_text())
    if isinstance(data, dict):
        data = data.get("points", data.get("listings", []))
    pts, extras = [], []
    for d in data:
        if isinstance(d, dict):
            lat = d.get("lat", d.get("latitude"))
            lon = d.get("lon", d.get("lng", d.get("longitude")))
            pts.append((lat, lon))
            extras.append({k: v for k, v in d.items() if k in ("id", "name", "url")})
        else:
            pts.append((d[0], d[1]))
            extras.append({})
    return pts, extras


def sanity_rows(dest: dict, data_dir: Path, rush: dict, costing: str):
    """The SANITY_COUNT communes of the search zone (communes_scope.json, else communes_all.json) whose centroid is
    nearest the destination: a quick look at the model on real places."""
    for name in ("communes_scope.json", "communes_all.json"):
        f = Path(data_dir) / name
        if f.is_file():
            communes = json.loads(f.read_text(encoding="utf-8"))["communes"]
            break
    else:
        raise SystemExit(f"no communes_scope.json nor communes_all.json in {data_dir}")
    communes.sort(key=lambda c: haversine_km(dest["lat"], dest["lon"], c["centroid_lat"], c["centroid_lon"]))
    picked = communes[:SANITY_COUNT]
    rows = drive_to_work([(c["centroid_lat"], c["centroid_lon"]) for c in picked], rush=rush, dest=dest,
                         costing=costing)
    return [c["name"] for c in picked], rows


def print_sanity(dest: dict, data_dir: Path, rush: dict, costing: str):
    names, rows = sanity_rows(dest, data_dir, rush, costing)
    print(f"{'commune (centroid)':26} {'line km':>7} {'road km':>7} {'ratio':>5} {'free':>5} {'rush':>5} {'x':>5} "
          f"{'mwy+trunk':>9} {'back free':>9} {'snap m':>6}")
    for n, r in zip(names, rows):
        cm = r.get("class_min", {})
        fast = cm.get("motorway", 0) + cm.get("trunk", 0)
        ratio = r["distance_km"] / r["straight_km"] if r["straight_km"] else float("nan")
        print(f"{n[:26]:26} {r['straight_km']:7.1f} {r['distance_km']:7.1f} {ratio:5.2f} {r['free_flow_min']:5.1f} "
              f"{r['rush_hour_min']:5.1f} {r['rush_multiplier'] or float('nan'):5.2f} {fast:9.1f} "
              f"{r.get('back_free_flow_min') or float('nan'):9.1f} {r['snap_m'] if r['snap_m'] is not None else -1:6}")


def bench(n: int, dest: dict, costing: str):
    import random

    rnd = random.Random(1)
    pts = [(dest["lat"] + rnd.uniform(-0.09, 0.09), dest["lon"] + rnd.uniform(-0.14, 0.14)) for _ in range(n)]
    t0 = time.perf_counter()
    rows = drive_to_work(pts, dest=dest, costing=costing)
    t1 = time.perf_counter()
    flat = drive_to_work(pts, rush=dict(load_rush(), mode="flat"), dest=dest, costing=costing)
    t2 = time.perf_counter()
    one = drive_to_work(pts, rush=dict(load_rush(), mode="flat"), return_trip=False, dest=dest, costing=costing)
    t3 = time.perf_counter()
    meth = {}
    for r in rows:
        meth[r["method"]] = meth.get(r["method"], 0) + 1
    print(f"{n} points: default model + return trip {t1 - t0:.2f}s | flat + return trip {t2 - t1:.2f}s | "
          f"flat, one way {t3 - t2:.2f}s | methods {meth}")
    assert len(flat) == len(one) == n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", help="LAT,LON of the destination (required to route)")
    ap.add_argument("--costing", choices=COSTINGS, default="auto")
    ap.add_argument("--rush", help="rush-hour model file (default: rush.toml next to this script)")
    ap.add_argument("--routing-dir", help="directory holding valhalla/tiles (default: $AFFUT_ROUTING_DIR or data/)")
    ap.add_argument("--data-dir", default=str(HERE.parent / "data"), help="communes files for --sanity")
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    ap.add_argument("--json-in")
    ap.add_argument("--json-out")
    ap.add_argument("--flat", action="store_true", help="force the flat multiplier (skip road-class breakdown)")
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sanity", action="store_true")
    ap.add_argument("--bench", type=int, metavar="N")
    a = ap.parse_args(argv)
    if a.routing_dir:
        set_routing_dir(a.routing_dir)
    routed = a.calibrate or a.sanity or a.bench or a.json_in or (a.lat is not None and a.lon is not None)
    if not routed:
        ap.print_help()
        return 2
    if not a.dest:
        ap.error("--dest LAT,LON is required")
    dest = parse_dest(a.dest)
    rush = load_rush(a.rush)
    if a.flat:
        rush["mode"] = "flat"
    if a.calibrate:
        if not a.rush:
            ap.error("--calibrate rewrites the rush file: give it with --rush (a local copy, not the published one)")
        calibrate(dest, Path(a.rush), a.dry_run)
    elif a.sanity:
        print_sanity(dest, Path(a.data_dir), rush, a.costing)
    elif a.bench:
        bench(a.bench, dest, a.costing)
    elif a.json_in:
        pts, extras = _read_points(a.json_in)
        rows = [dict(e, **r) for e, r in zip(extras, drive_to_work(pts, rush=rush, dest=dest, costing=a.costing))]
        out = json.dumps(rows, ensure_ascii=False, indent=1)
        if a.json_out:
            Path(a.json_out).write_text(out)
            print(f"{len(rows)} rows -> {a.json_out}", file=sys.stderr)
        else:
            print(out)
    else:
        print(json.dumps(drive_to_work([(a.lat, a.lon)], rush=rush, dest=dest, costing=a.costing)[0],
                         ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
