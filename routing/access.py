#!/usr/bin/env python3
"""Walking and cycling times from points to nearby stops (local Valhalla graph, offline).

    .venv/bin/python access.py --json-in in.json --json-out out.json

in.json : {"walk_kmh": 4.8, "bike_kmh": 15, "items": [{"o": [lat, lon], "walk": [[lat, lon], ...], "bike": [[lat, lon], ...]}, ...]}
out.json: [{"walk": [seconds or null, ...], "bike": [seconds or null, ...]}, ...]   same order
walk: the engine's pedestrian time at walk_kmh. bike: length of the engine's cycling path at a flat bike_kmh.
A null is a target the engine could not reach (outside the graph, no path): the caller falls back to
distance x factor for that target. Used by app/appart/features/journeys.py; nothing leaves this machine.
"""
import argparse, json, os, sys
from multiprocessing import Pool

from drive import actor

CHUNK = 60          # targets per matrix request


def _times(origin, targets, costing, options, kmh=None):
    """Seconds per target. With `kmh`: the length of the engine's path at that flat speed (its own cycling times
    add heavy turn and surface penalties: 8 min for 1 km in town)."""
    out = []
    src = [{"lat": origin[0], "lon": origin[1]}]
    for i in range(0, len(targets), CHUNK):
        part = targets[i:i + CHUNK]
        req = {"costing": costing, "units": "kilometers", "sources": src, "targets": [{"lat": la, "lon": lo} for la, lo in part],
               "costing_options": {costing: options}}
        try:
            cells = actor().matrix(req)["sources_to_targets"][0]
            out.extend(None if c is None or c.get("time") is None else
                       float(c["time"]) if kmh is None else round(float(c["distance"]) / kmh * 3600.0, 1) for c in cells)
        except Exception:
            out.extend([None] * len(part))
    return out


def _one(args):
    item, walk_kmh, bike_kmh = args
    return {"walk": _times(item["o"], item.get("walk") or [], "pedestrian", {"walking_speed": walk_kmh}),
            "bike": _times(item["o"], item.get("bike") or [], "bicycle", {"bicycle_type": "Hybrid", "cycling_speed": bike_kmh, "use_roads": 0.4}, kmh=bike_kmh)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-in", required=True)
    ap.add_argument("--json-out", required=True)
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    a = ap.parse_args()
    doc = json.load(open(a.json_in))
    jobs = [(it, float(doc.get("walk_kmh", 4.8)), float(doc.get("bike_kmh", 15))) for it in doc["items"]]
    if len(jobs) < 8 or a.workers < 2:
        rows = [_one(j) for j in jobs]
    else:
        with Pool(a.workers) as pool:
            rows = pool.map(_one, jobs, chunksize=8)
    json.dump(rows, open(a.json_out, "w"))


if __name__ == "__main__":
    sys.exit(main())
