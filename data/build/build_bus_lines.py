#!/usr/bin/env python3
"""Build bus_lines.geojson: the course of every bus line of the area, for the map's "bus près du logement" layer.

Run:  python -I build_bus_lines.py --data-dir DIR --region REGION(.toml|.json)
Inputs (on disk): routes.txt, trips.txt, shapes.txt of each [[gtfs]] source of the region (raw/gtfs/<id>/),
lines.geojson (its bbox is reused). A source without shapes.txt is skipped.
Output: <data-dir>/bus_lines.geojson, one MultiLineString per bus route: the most used shape of each direction, cut
to the bbox, simplified (Douglas-Peucker, 10 m), 5 decimals. Properties: id (GTFS route_id), short, color, text.
The dashboard never sends this file whole: api/bus-lines?ids=... returns the few lines near the selected flat.
Needs pandas and shapely.
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import gid, gtfs_feeds, load_region, write_json  # noqa: E402

SIMPLIFY_M = 10.0
BUS_TYPES = {"3"} | {str(t) for t in range(700, 717)}


def features(gtfs: Path, prefix: str, clip, kx: float, ky: float) -> list:
    import pandas as pd
    from shapely.geometry import LineString
    routes = pd.read_csv(gtfs / "routes.txt", dtype=str).fillna("")
    routes = routes[routes.route_type.isin(BUS_TYPES)].set_index("route_id")
    trips = pd.read_csv(gtfs / "trips.txt", dtype=str, usecols=["route_id", "direction_id", "shape_id"]).dropna(subset=["shape_id"])
    trips = trips[trips.route_id.isin(routes.index)]
    n = trips.groupby(["route_id", "direction_id", "shape_id"], dropna=False).size().reset_index(name="n")
    top = n.sort_values("n", ascending=False).drop_duplicates(["route_id", "direction_id"])
    wanted = set(top.shape_id)
    parts = [c[c.shape_id.isin(wanted)] for c in pd.read_csv(gtfs / "shapes.txt", dtype={"shape_id": str}, chunksize=500_000)]
    shapes = pd.concat(parts).sort_values(["shape_id", "shape_pt_sequence"])
    geom = {sid: LineString(list(zip(g.shape_pt_lon * kx, g.shape_pt_lat * ky))) for sid, g in shapes.groupby("shape_id", sort=False) if len(g) >= 2}
    feats = []
    for rid, rows in top.groupby("route_id"):
        coords = []
        for sid in rows.shape_id:
            l = geom.get(sid)
            if l is None:
                continue
            l = l.intersection(clip)
            for part in ([l] if l.geom_type == "LineString" else [x for x in getattr(l, "geoms", []) if x.geom_type == "LineString"]):
                part = part.simplify(SIMPLIFY_M)
                if part.length > 100:
                    coords.append([[round(x / kx, 5), round(y / ky, 5)] for x, y in part.coords])
        if not coords:
            continue
        r = routes.loc[rid]
        feats.append({"type": "Feature", "properties": {"id": gid(prefix, rid), "short": r.route_short_name or r.route_long_name,
                                                         "color": "#" + (r.route_color or "888888").lower(),
                                                         "text": "#" + (r.route_text_color or "ffffff").lower()},
                      "geometry": {"type": "MultiLineString", "coordinates": coords}})
    return feats


def main(argv=None) -> int:
    from shapely.geometry import box
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--region", required=True)
    a = ap.parse_args(argv)
    data = Path(a.data_dir)
    bbox = json.loads((data / "lines.geojson").read_text(encoding="utf-8"))["meta"]["bbox"]
    lat0 = (bbox[1] + bbox[3]) / 2
    kx, ky = 111320 * math.cos(math.radians(lat0)), 111320.0
    clip = box(bbox[0] * kx, bbox[1] * ky, bbox[2] * kx, bbox[3] * ky)
    feats = []
    for feed in gtfs_feeds(load_region(a.region), data):
        if (Path(feed["dir"]) / "shapes.txt").is_file():
            feats += features(Path(feed["dir"]), feed["id_prefix"], clip, kx, ky)
    out = {"type": "FeatureCollection", "meta": {"source": "GTFS of the region (routes.txt, trips.txt, shapes.txt), see data/README.md", "bbox": bbox,
                                                  "method": f"most used shape per direction, simplified {SIMPLIFY_M:.0f} m", "count": len(feats)}, "features": feats}
    path = data / "bus_lines.geojson"
    write_json(path, out, compact=True)
    print(f"{path}: {len(feats)} bus lines, {path.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
