#!/usr/bin/env python3
"""Build communes_scope.json (the search zone) and communes_all.json (every commune of the region).

communes_scope.json: every commune of the region's departments (minus the household's exclude_departments) whose
territory intersects the zone of the household's anchor destination: the `minutes` isochrone of
<routing_dir>/iso_drive.geojson (built around that destination by routing/isochrones.py).
communes_all.json: every commune of the departments (official name, postal codes, contour simplified to about
10 m), used to resolve a listing to its commune.

Run from app:   uv run python scripts/build_scope.py [--minutes 45]
(normally through `python -m appart region build --step scope`, which builds the isochrone first).
Defaults come from the configuration: data_dir / routing_dir of the deploy, departments of the region, zone
minutes and exclude_departments of the household.

Commune contours: <data_dir>/raw/communes/communes-<dep>.geojson (geo.api.gouv.fr properties: nom, code,
codesPostaux, codeDepartement, population). For French departments the missing files are downloaded once
(geo.api.gouv.fr bulk files, else the Opendatasoft mirror); nothing personal is sent. Elsewhere they must be
provided. Geometry: shapely when installed (`uv run --group build`), else a standard-library fallback (exact
intersection test; the share of the commune inside the zone is then estimated on a 40 x 40 grid).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parent / "data" / "build"))
import common  # noqa: E402  (data/build/common.py)

SIMPLIFY_DEG = 0.0001        # about 10 m
GRID = 40


# ------------------------------------------------------------------------------------------------ geometry
class _Shapely:
    name = "shapely"

    def __init__(self):
        from shapely.geometry import shape
        from shapely.validation import make_valid
        self._shape, self._valid = shape, make_valid

    def geom(self, g):
        return self._valid(self._shape(g))

    def centroid(self, g):
        c = g.centroid
        return c.x, c.y

    def bounds(self, g):
        return g.bounds

    def intersects(self, a, b):
        return a.intersects(b)

    def share_inside(self, g, zone):
        return g.intersection(zone).area / g.area if g.area else 0.0

    def simplified_polygons(self, g):
        s = g.simplify(SIMPLIFY_DEG, preserve_topology=True)
        polys = [s] if s.geom_type == "Polygon" else [p for p in getattr(s, "geoms", []) if p.geom_type == "Polygon"]
        return [[list(r.coords) for r in [p.exterior, *p.interiors]] for p in polys]


def _dp(ring, tol):
    """Douglas-Peucker on a closed ring (degrees); keeps at least the ring's 4 extreme points."""
    if len(ring) <= 4:
        return list(ring)
    keep = [False] * len(ring)
    keep[0] = keep[-1] = True
    far = max(range(len(ring)), key=lambda i: (ring[i][0] - ring[0][0]) ** 2 + (ring[i][1] - ring[0][1]) ** 2)
    keep[far] = True
    stack = [(0, far), (far, len(ring) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = ring[a][:2], ring[b][:2]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy)
        best, idx = -1.0, None
        for i in range(a + 1, b):
            x, y = ring[i][:2]
            d = math.hypot(x - x1, y - y1) if L == 0 else abs(dy * x - dx * y + x2 * y1 - y2 * x1) / L
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    out = [p for p, k in zip(ring, keep) if k]
    return out if len(out) >= 4 else list(ring)


def _cross(p1, p2, q1, q2) -> bool:
    def o(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = o(q1, q2, p1), o(q1, q2, p2), o(p1, p2, q1), o(p1, p2, q2)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


class _Plain:
    """Standard-library geometry on common.polygons() structures."""
    name = "standard library"

    def geom(self, g):
        return common.polygons(g)

    def centroid(self, polys):
        return common.centroid(polys)

    def bounds(self, polys):
        return common.bbox(polys)

    def intersects(self, a, b):
        ax0, ay0, ax1, ay1 = self.bounds(a)
        bx0, by0, bx1, by1 = self.bounds(b)
        if ax1 < bx0 or bx1 < ax0 or ay1 < by0 or by1 < ay0:
            return False
        if any(common.contains(b, p[0], p[1]) for rings in a for p in rings[0]):
            return True
        if any(common.contains(a, p[0], p[1]) for rings in b for p in rings[0]):
            return True
        segs_b = [(r[i], r[i + 1]) for rings in b for r in rings for i in range(len(r) - 1)
                  if not (max(r[i][0], r[i + 1][0]) < ax0 or min(r[i][0], r[i + 1][0]) > ax1
                          or max(r[i][1], r[i + 1][1]) < ay0 or min(r[i][1], r[i + 1][1]) > ay1)]
        for rings in a:
            for r in rings:
                for i in range(len(r) - 1):
                    if any(_cross(r[i], r[i + 1], q1, q2) for q1, q2 in segs_b):
                        return True
        return False

    def share_inside(self, polys, zone):
        x0, y0, x1, y1 = self.bounds(polys)
        n_in = n_zone = 0
        for i in range(GRID):
            for j in range(GRID):
                x, y = x0 + (i + 0.5) * (x1 - x0) / GRID, y0 + (j + 0.5) * (y1 - y0) / GRID
                if common.contains(polys, x, y):
                    n_in += 1
                    n_zone += common.contains(zone, x, y)
        return n_zone / n_in if n_in else 0.0

    def simplified_polygons(self, polys):
        return [[_dp(r, SIMPLIFY_DEG) for r in rings] for rings in polys]


def engine():
    try:
        return _Shapely()
    except ImportError:
        return _Plain()


# ------------------------------------------------------------------------------------------------ build
def build(data_dir: Path, routing_dir: Path, minutes, departments, exclude=(), anchor: dict | None = None,
          country: str = "FR", iso_file: Path | None = None, raw_dir: Path | None = None,
          download: bool = True) -> dict:
    """Write communes_scope.json and communes_all.json into data_dir; returns {"scope": n, "all": n, ...}."""
    data_dir, routing_dir = Path(data_dir), Path(routing_dir)
    raw_dir = Path(raw_dir) if raw_dir else data_dir / "raw"
    iso_file = Path(iso_file) if iso_file else routing_dir / "iso_drive.geojson"
    departments = [str(d) for d in departments]
    exclude = {str(d) for d in exclude}
    geo = engine()
    if download:
        common.fetch_contours(departments, raw_dir, country)
    iso = json.loads(iso_file.read_text(encoding="utf-8"))
    feat = next((f for f in iso["features"] if f["properties"].get("rush_min") == minutes), None)
    if feat is None:
        raise SystemExit(f"{iso_file}: no {minutes}-minute zone (available: "
                         f"{sorted(f['properties'].get('rush_min') for f in iso['features'])})")
    zone = geo.geom(feat["geometry"])
    st_file = data_dir / "stations.json"
    stations = json.loads(st_file.read_text(encoding="utf-8"))["stations"] if st_file.is_file() else []
    by_insee: dict[str, list] = {}
    for s in stations:
        by_insee.setdefault(s.get("insee"), []).append(
            {"id": s["id"], "name": s["name"], "lines": [l["line"] for l in s["lines"]]})
    out, every = [], []
    for f in common.load_communes(departments, raw_dir):
        p = f["properties"]
        dep = str(p.get("codeDepartement"))
        g = geo.geom(f["geometry"])
        cx, cy = geo.centroid(g)
        # reference list of ALL communes (official name, postal codes, simplified contour) used to resolve a
        # listing to its commune by INSEE code, by point-in-polygon or by name
        every.append({
            "name": p["nom"], "insee": p["code"], "postal_codes": p.get("codesPostaux") or [], "department": dep,
            "centroid_lat": round(cy, 6), "centroid_lon": round(cx, 6),
            "bbox": [round(v, 5) for v in geo.bounds(g)],
            "polygons": [[[[round(x, 5), round(y, 5)] for x, y, *_ in ring] for ring in rings]
                         for rings in geo.simplified_polygons(g)],
        })
        if dep in exclude or not geo.intersects(g, zone):
            continue
        out.append({
            "name": p["nom"], "insee": p["code"], "postal_codes": p.get("codesPostaux") or [],
            "department": dep, "population": p.get("population"),
            "centroid_lat": round(cy, 6), "centroid_lon": round(cx, 6),
            "share_inside_zone": round(geo.share_inside(g, zone), 3),
            "stations": by_insee.get(p["code"], []),
        })
    out.sort(key=lambda c: (c["department"], c["name"]))
    zone_meta = {"file": str(iso_file), **feat["properties"]}
    if anchor:
        zone_meta["destination"] = anchor.get("id")
    doc = {"meta": {"generated": date.today().isoformat(),
                    "rule": f"commune of departments {', '.join(departments)}"
                            + (f" (excluded: {', '.join(sorted(exclude))})" if exclude else "")
                            + f" whose contour intersects the {minutes}-minute zone of the anchor destination",
                    "zone": zone_meta,
                    "geometry": geo.name,
                    "source": "commune contours of <data_dir>/raw/communes (geo.api.gouv.fr bulk per department, or "
                              "the Opendatasoft mirror georef-france-commune + laposte_hexasmal, or files provided)",
                    "count": len(out)},
           "communes": out}
    common.write_json(data_dir / "communes_scope.json", doc)
    common.write_json(data_dir / "communes_all.json", {
        "meta": {"generated": date.today().isoformat(), "count": len(every),
                 "what": f"every commune of departments {', '.join(departments)}: official name, postal codes, "
                         "contour simplified to about 10 m as [polygon][ring][lon, lat]"},
        "communes": every}, compact=True)
    by_dep: dict[str, int] = {}
    for c in out:
        by_dep[c["department"]] = by_dep.get(c["department"], 0) + 1
    return {"scope": len(out), "all": len(every), "by_department": by_dep, "geometry": geo.name}


def zone_settings(cfg) -> tuple[dict | None, int]:
    """(anchor destination, zone minutes) of the household; cfg.workplace and 45 minutes as fallback."""
    h = getattr(cfg, "household", None)
    anchor = h.zone_anchor() if h is not None else None
    zone = (h.settings["search"].get("zone") or {}) if h is not None else {}
    minutes = zone.get("minutes") or 45
    if anchor is None:
        anchor = dict(cfg.workplace, id=None)
    return anchor, int(minutes) if float(minutes).is_integer() else minutes


def main(argv=None) -> int:
    from appart import config as config_mod
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="affut.toml (default: the usual lookup)")
    ap.add_argument("--minutes", type=float, help="zone minutes (default: the household's zone)")
    ap.add_argument("--data-dir")
    ap.add_argument("--routing-dir")
    ap.add_argument("--departments", help="comma-separated (default: the region's)")
    ap.add_argument("--no-download", action="store_true")
    a = ap.parse_args(argv)
    cfg = config_mod.load_config(a.config)
    from appart import deploy as deploy_mod
    d = cfg.deploy or deploy_mod.get()
    region = d.region()
    anchor, minutes = zone_settings(cfg)
    if a.minutes is not None:
        minutes = int(a.minutes) if a.minutes.is_integer() else a.minutes
    h = cfg.household
    exclude = h.settings["search"].get("exclude_departments", []) if h is not None else []
    deps = a.departments.split(",") if a.departments else region.get("departments", [])
    res = build(Path(a.data_dir) if a.data_dir else d.path("data_dir"),
                Path(a.routing_dir) if a.routing_dir else d.path("routing_dir"),
                minutes, deps, exclude, anchor, region.get("country", "FR"), download=not a.no_download)
    print(f"{res['scope']} communes in the zone ({res['all']} in the region), by department: {res['by_department']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
