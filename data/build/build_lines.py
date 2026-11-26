#!/usr/bin/env python3
"""Build lines.geojson: the rail-like lines of the region (train, métro, tram) for the map.

Run (normally through `python -m appart region build --step lines`):
    python -I build_lines.py --data-dir DIR --region REGION(.toml|.json) [--download]

Course of the lines, per [[gtfs]] source:
  - line_labels = "idfm" with raw/traces/traces-du-reseau-ferre-idf.geojson on disk (IDFM "Tracés du réseau de
    transport ferré d'Ile-de-France", one segment between two stations per line; Licence Ouverte v2.0; --download
    fetches it again, a public file without parameter): segments merged per line (needs shapely). The GTFS
    shapes.txt of that feed was tried first and dropped: several métro shapes are wrong (line 6 drawn 36 km long for
    13.6 km).
  - otherwise: the GTFS itself, standard library only: the most used shapes.txt shape of each direction of a route,
    or, without shapes, the stops of its most used stop pattern joined by straight segments.
Colours: routes.txt of the GTFS. Area: the extent of stations.json plus a margin.
Output: <data-dir>/lines.geojson, one MultiLineString per line with id (GTFS route_id), short, name (the spelling of
stations.json), mode (rer | transilien | rail | metro | tram), color and text ("#rrggbb"), km, slot (side offset, in
line widths, so that lines sharing tracks are drawn next to each other instead of on top of each other).
Lines are simplified (Douglas-Peucker, 8 m) and rounded to 5 decimals.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import gid, gtfs_feeds, line_of, load_region, read_csv, write_json  # noqa: E402

TRACES = Path("traces") / "traces-du-reseau-ferre-idf.geojson"
TRACES_URL = ("https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets/traces-du-reseau-ferre-idf/"
              "exports/geojson")
MARGIN_KM = 4.0          # around the extent of stations.json
SIMPLIFY_M = 8.0
SHARE_M, SHARE_KM = 30.0, 1.0
SLOT_ORDER = (0, 1, -1, 2, -2, 3, -3, 4, -4)
ORDER = {"rer": 0, "transilien": 1, "rail": 1, "tram": 2, "metro": 3}
SHOWN = {"rer", "transilien", "rail", "metro", "tram"}


def orient(coords):
    """Same direction for parallel tracks (west to east, or south to north when the stretch runs mostly north-south):
    the map shifts each line sideways by its slot, and the side depends on the drawing direction."""
    (x0, y0), (x1, y1) = coords[0], coords[-1]
    forward = x1 >= x0 if abs(x1 - x0) >= abs(y1 - y0) else y1 >= y0
    return coords if forward else coords[::-1]


def simplify(pts, tol):
    """Douglas-Peucker on metric points."""
    if len(pts) < 3:
        return list(pts)
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy)
        best, idx = -1.0, None
        for i in range(a + 1, b):
            x, y = pts[i]
            d = math.hypot(x - x1, y - y1) if L == 0 else abs(dy * x - dx * y + x2 * y1 - y2 * x1) / L
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def clip_runs(pts, box):
    """Runs of consecutive points inside the box (points just outside are kept at the run's ends)."""
    x0, y0, x1, y1 = box
    inside = [x0 <= x <= x1 and y0 <= y <= y1 for x, y in pts]
    runs, cur = [], []
    for i, p in enumerate(pts):
        near = inside[i] or (i > 0 and inside[i - 1]) or (i + 1 < len(pts) and inside[i + 1])
        if near:
            cur.append(p)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return [r for r in runs if len(r) >= 2]


def length(line) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(line, line[1:]))


# ------------------------------------------------------------------------------------------------ courses
def gtfs_courses(fd_dir: Path, prefix: str, kept: dict, proj) -> dict:
    """{route id: [metric polylines]}: the most used shape (or stop pattern) of each direction of each route."""
    kx, ky = proj
    trips = defaultdict(Counter)                 # (route, direction) -> Counter(shape id or trip id pattern key)
    trip_of = {}
    has_shapes = (fd_dir / "shapes.txt").is_file()
    for r in read_csv(fd_dir / "trips.txt"):
        rid = gid(prefix, r["route_id"])
        if rid not in kept:
            continue
        key = (rid, r.get("direction_id") or "0")
        if has_shapes and r.get("shape_id"):
            trips[key][("shape", r["shape_id"])] += 1
        else:
            trip_of[r["trip_id"]] = key
    patterns = defaultdict(list)
    if trip_of:
        for r in read_csv(fd_dir / "stop_times.txt"):
            if r["trip_id"] in trip_of:
                patterns[r["trip_id"]].append((int(r["stop_sequence"]), r["stop_id"]))
        for tid, seq in patterns.items():
            trips[trip_of[tid]][("stops", tuple(s for _, s in sorted(seq)))] += 1
    chosen = {key: c.most_common(1)[0][0] for key, c in trips.items() if c}
    shape_ids = {v[1] for v in chosen.values() if v[0] == "shape"}
    shapes = defaultdict(list)
    if shape_ids:
        for r in read_csv(fd_dir / "shapes.txt"):
            if r["shape_id"] in shape_ids:
                shapes[r["shape_id"]].append((float(r["shape_pt_sequence"]), float(r["shape_pt_lon"]),
                                              float(r["shape_pt_lat"])))
    stops = {}
    if any(v[0] == "stops" for v in chosen.values()):
        for r in read_csv(fd_dir / "stops.txt"):
            try:
                stops[r["stop_id"]] = (float(r["stop_lon"]), float(r["stop_lat"]))
            except (KeyError, TypeError, ValueError):
                pass
    out = defaultdict(list)
    for (rid, _), (kind, v) in sorted(chosen.items()):
        if kind == "shape":
            pts = [(lo, la) for _, lo, la in sorted(shapes.get(v, []))]
        else:
            pts = [stops[s] for s in v if s in stops]
        if len(pts) >= 2:
            out[rid].append([(lo * kx, la * ky) for lo, la in pts])
    return out


def traces_courses(path: Path, prefix: str, kept: dict, proj, clip_box) -> dict:
    """{route id: [metric polylines]} from the IDFM traces file: segments clipped, merged per line, simplified."""
    from shapely.geometry import LineString, box
    from shapely.ops import linemerge, unary_union
    kx, ky = proj
    clip = box(*clip_box)
    by_route = defaultdict(list)
    for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
        rid = gid(prefix, f["properties"].get("idrefligc") or "")
        g = f.get("geometry")
        if rid not in kept or not g:
            continue
        for part in ([g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]):
            if len(part) >= 2:
                by_route[rid].append(LineString([(x * kx, y * ky) for x, y, *_ in part]))
    out = {}
    for rid, parts in by_route.items():
        pieces = [l for l in (p.intersection(clip) for p in parts) if not l.is_empty]
        if not pieces:
            continue
        merged = unary_union(pieces)
        if merged.geom_type != "LineString":
            merged = linemerge(merged)
        merged = merged.simplify(SIMPLIFY_M)
        ls = [merged] if merged.geom_type == "LineString" else [x for x in merged.geoms if x.geom_type == "LineString"]
        out[rid] = [list(l.coords) for l in ls if l.length > 0]
    return out


# ------------------------------------------------------------------------------------------------ slots
def _shared_m_shapely(a, b) -> float:
    from shapely.geometry import MultiLineString
    return MultiLineString(a).intersection(MultiLineString(b).buffer(SHARE_M)).length


def _shared_m_plain(a, b) -> float:
    """Length of `a` lying within SHARE_M of `b` (segment midpoints tested against a grid of b's segments)."""
    cell = 200.0
    grid = defaultdict(list)
    for line in b:
        for p, q in zip(line, line[1:]):
            for gx in range(int(min(p[0], q[0]) // cell) - 1, int(max(p[0], q[0]) // cell) + 2):
                for gy in range(int(min(p[1], q[1]) // cell) - 1, int(max(p[1], q[1]) // cell) + 2):
                    grid[(gx, gy)].append((p, q))
    total = 0.0
    for line in a:
        for p, q in zip(line, line[1:]):
            seg = math.hypot(q[0] - p[0], q[1] - p[1])
            n = max(1, int(seg // 50))
            for k in range(n):
                t = (k + 0.5) / n
                x, y = p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])
                for (u, v) in grid.get((int(x // cell), int(y // cell)), ()):
                    dx, dy = v[0] - u[0], v[1] - u[1]
                    L = dx * dx + dy * dy
                    s = 0.0 if L == 0 else max(0.0, min(1.0, ((x - u[0]) * dx + (y - u[1]) * dy) / L))
                    if math.hypot(x - u[0] - s * dx, y - u[1] - s * dy) <= SHARE_M:
                        total += seg / n
                        break
    return total


def assign_slots(feats, metric) -> None:
    try:
        import shapely  # noqa: F401
        shared = _shared_m_shapely
    except ImportError:
        shared = _shared_m_plain
    slots = {}
    for f in feats:
        rid = f["properties"]["id"]
        taken = {slots[o] for o in slots if shared(metric[rid], metric[o]) >= SHARE_KM * 1000}
        slots[rid] = next(v for v in SLOT_ORDER if v not in taken)
        f["properties"]["slot"] = slots[rid]


# ------------------------------------------------------------------------------------------------ main
def build(region: dict, data_dir: Path, download: bool = False) -> dict:
    data_dir = Path(data_dir)
    traces = data_dir / "raw" / TRACES
    feeds = gtfs_feeds(region, data_dir)
    if download and any(f["line_labels"] == "idfm" for f in feeds):
        traces.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(TRACES_URL, headers={"User-Agent": "open-data-client"})
        with urllib.request.urlopen(req, timeout=180) as r:
            traces.write_bytes(r.read())
    stations = json.loads((data_dir / "stations.json").read_text(encoding="utf-8"))["stations"]
    lats, lons = [s["lat"] for s in stations], [s["lon"] for s in stations]
    lat0 = (min(lats) + max(lats)) / 2
    kx, ky = 111320 * math.cos(math.radians(lat0)), 111320.0                    # degrees -> metres (local, < 0.5 %)
    dlat, dlon = MARGIN_KM * 1000 / ky, MARGIN_KM * 1000 / kx
    bb = (min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat)
    clip_box = (bb[0] * kx, bb[1] * ky, bb[2] * kx, bb[3] * ky)

    feats, metric, sources = [], {}, []
    for feed in feeds:
        prefix, labels, d = feed["id_prefix"], feed["line_labels"], Path(feed["dir"])
        kept = {}
        for r in read_csv(d / "routes.txt"):
            ml = line_of(r, labels)
            if not ml or ml[0] not in SHOWN or ml[1] == "TER":
                continue
            short = (r.get("route_short_name") or "").strip()
            if labels == "idfm" and ml[0] == "tram" and not (short.upper().startswith("T") and short[1:2].isdigit()):
                continue                         # IDFM: tram-type routes that are not T<n> (shuttles)
            kept[gid(prefix, r["route_id"])] = (ml[0], ml[1], (r.get("route_short_name") or "").strip() or ml[1],
                                                "#" + (r.get("route_color") or "888888").lower(),
                                                "#" + (r.get("route_text_color") or "ffffff").lower())
        if labels == "idfm" and traces.is_file():
            courses = traces_courses(traces, prefix, kept, (kx, ky), clip_box)
            sources.append(f"{feed['id']}: IDFM traces ({TRACES_URL}), file of "
                           f"{datetime.date.fromtimestamp(traces.stat().st_mtime).isoformat()}")
        else:
            courses = {rid: [s for line in lines for s in clip_runs(line, clip_box)]
                       for rid, lines in gtfs_courses(d, prefix, kept, (kx, ky)).items()}
            courses = {rid: [simplify(line, SIMPLIFY_M) for line in lines] for rid, lines in courses.items()}
            sources.append(f"{feed['id']}: GTFS shapes.txt (else stop sequences)")
        for rid, (mode, name, short, color, text) in kept.items():
            ls = [orient(l) for l in courses.get(rid, []) if len(l) >= 2 and length(l) > 0]
            if not ls:
                continue
            metric[rid] = ls
            coords = [[[round(x / kx, 5), round(y / ky, 5)] for x, y in l] for l in ls]
            feats.append({"type": "Feature",
                          "properties": {"id": rid, "short": short, "name": name, "mode": mode, "color": color,
                                         "text": text, "km": round(sum(length(l) for l in ls) / 1000, 1), "slot": 0},
                          "geometry": {"type": "MultiLineString", "coordinates": coords}})

    def key(f):
        p = f["properties"]
        digits = "".join(ch for ch in p["short"] if ch.isdigit())
        return (ORDER.get(p["mode"], 9), int(digits) if digits else 0, p["short"])
    feats.sort(key=key)
    # lines sharing a corridor would hide each other: each gets a side slot, drawn as a lateral offset, different
    # from the slots of the lines it runs along for more than SHARE_KM
    assign_slots(feats, metric)
    return {"type": "FeatureCollection",
            "meta": {"source": "; ".join(sources) + "; colours: GTFS routes.txt",
                     "licence": "see data/README.md (each source under its own open licence)",
                     "generated": datetime.date.today().isoformat(), "bbox": [round(v, 4) for v in bb],
                     "method": f"one course per line and direction, simplified {SIMPLIFY_M:.0f} m, clipped to bbox",
                     "count": len(feats)},
            "features": feats}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--region", required=True)
    ap.add_argument("--download", action="store_true")
    a = ap.parse_args(argv)
    out = build(load_region(a.region), Path(a.data_dir), a.download)
    path = Path(a.data_dir) / "lines.geojson"
    write_json(path, out, compact=True)
    feats = out["features"]
    pts = sum(len(l) for f in feats for l in f["geometry"]["coordinates"])
    print(f"{path}: {len(feats)} lines, {pts} points, {path.stat().st_size / 1000:.0f} kB")
    for f in feats:
        p = f["properties"]
        print(f"  {p['name']:<16} {p['mode']:<10} {p['color']} slot {p['slot']:>2} {p['km']:>7} km  "
              f"{len(f['geometry']['coordinates'])} parts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
