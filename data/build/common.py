"""Shared helpers of the region data pipeline (standard library only, so that any interpreter can run the steps).

Used by build.py, build_lines.py, build_context.py (data/build) and app/scripts/build_scope.py. Nothing here reads a
listing or a household destination; the only network access is the bulk download of commune contours
(`fetch_contours`), one public file per department, without any parameter of the installation.
"""
from __future__ import annotations

import csv
import datetime
import json
import math
import time
import tomllib
import urllib.request
from pathlib import Path

GEO_API = ("https://geo.api.gouv.fr/departements/{dep}/communes?format=geojson&geometry=contour"
           "&fields=nom,code,codesPostaux,codeDepartement,population")
ODS = "https://public.opendatasoft.com/api/explore/v2.1/catalog/datasets"
# Municipal arrondissements: a department whose communes are read from this file when it is on disk (the
# arrondissements stand for the commune, as in the INSEE codes 751xx).
ARRONDISSEMENT_FILES = {"75": "arr-paris.geojson"}


# ------------------------------------------------------------------------------------------------ region
def load_region(path: str | Path) -> dict:
    """A region description: a region.toml, or the JSON written by appart.region.build."""
    p = Path(path)
    if p.suffix == ".toml":
        return tomllib.loads(p.read_text(encoding="utf-8"))
    return json.loads(p.read_text(encoding="utf-8"))


def gtfs_feeds(region: dict, data_dir: Path) -> list[dict]:
    """The [[gtfs]] sources with the directory of their unpacked files (`dir`, default raw/gtfs/<id>)."""
    out = []
    for g in region.get("gtfs", []):
        g = dict(g)
        g["dir"] = Path(g.get("dir") or (Path(data_dir) / "raw" / "gtfs" / g["id"]))
        g.setdefault("id_prefix", "")
        g.setdefault("line_labels", "generic")
        out.append(g)
    return out


def gid(prefix: str, raw: str) -> str:
    """A GTFS identifier in the namespace of its feed (`id_prefix` added once)."""
    if not raw or not prefix or raw.startswith(prefix):
        return raw
    return prefix + raw


def parse_point(text: str) -> tuple[float, float]:
    """"lat,lon" -> (lat, lon)."""
    la, lo = (float(x) for x in str(text).split(","))
    return la, lo


# ------------------------------------------------------------------------------------------------ GTFS
def read_csv(path: Path):
    """Rows of a GTFS text file as dicts (missing file: no row)."""
    if not Path(path).is_file():
        return
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def hms(s: str) -> int:
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


def active_services(gtfs_dir: Path, date: str) -> set[str]:
    """service_id running on `date` (YYYYMMDD): calendar.txt, then calendar_dates.txt exceptions."""
    dt = datetime.datetime.strptime(date, "%Y%m%d")
    dow = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][dt.weekday()]
    active = {r["service_id"] for r in read_csv(gtfs_dir / "calendar.txt")
              if r.get(dow) == "1" and r["start_date"] <= date and r["end_date"] >= date}
    for r in read_csv(gtfs_dir / "calendar_dates.txt"):
        if r["date"] != date:
            continue
        if r["exception_type"] == "1":
            active.add(r["service_id"])
        elif r["exception_type"] == "2":
            active.discard(r["service_id"])
    return active


def auto_service_date(gtfs_dir: Path, today: datetime.date | None = None) -> str:
    """The next Tuesday (from `today`) inside the calendar of the GTFS that is not a holiday. A holiday is told by the
    timetable itself: a Tuesday running fewer than 90 % of the services of the busiest Tuesday of the calendar."""
    today = today or datetime.date.today()
    starts, ends, dates = [], [], set()
    for r in read_csv(gtfs_dir / "calendar.txt"):
        starts.append(r["start_date"])
        ends.append(r["end_date"])
    for r in read_csv(gtfs_dir / "calendar_dates.txt"):
        dates.add(r["date"])
    lo = min(starts + sorted(dates)[:1]) if (starts or dates) else None
    hi = max(ends + sorted(dates)[-1:]) if (ends or dates) else None
    if lo is None:
        raise ValueError(f"no calendar in {gtfs_dir}")
    first = max(today, datetime.datetime.strptime(lo, "%Y%m%d").date())
    last = datetime.datetime.strptime(hi, "%Y%m%d").date()
    tuesdays = []
    d = first + datetime.timedelta(days=(1 - first.weekday()) % 7)
    while d <= last and len(tuesdays) < 10:
        tuesdays.append(d.strftime("%Y%m%d"))
        d += datetime.timedelta(days=7)
    if not tuesdays:
        raise ValueError(f"no Tuesday inside the calendar of {gtfs_dir} after {today}")
    counts = {t: len(active_services(gtfs_dir, t)) for t in tuesdays}
    best = max(counts.values())
    return next(t for t in tuesdays if counts[t] >= 0.9 * best)


# GTFS route_type -> mode of stations.json / lines.geojson (basic and extended types). Buses, ferries and cable cars
# are left out.
def route_mode(route_type: str) -> str | None:
    try:
        t = int(route_type)
    except (TypeError, ValueError):
        return None
    if t == 0 or 900 <= t <= 906:
        return "tram"
    if t in (1, 12) or 400 <= t <= 405:
        return "metro"
    if t == 2 or 100 <= t <= 117:
        return "rail"
    return None


IDFM_RER = set("ABCDE")


def idfm_label(route_type: str, short: str) -> tuple[str, str] | None:
    """(mode, label) with the IDFM spelling (RER A, Transilien J, Métro 14, T2); None for what is not rail-like."""
    if route_type == "2":
        if short in IDFM_RER:
            return "rer", f"RER {short}"
        if short == "TER":
            return "transilien", "TER"
        return "transilien", f"Transilien {short}"
    if route_type == "1":
        return "metro", f"Métro {short.replace('B', 'bis') if short in ('3B', '7B') else short}"
    if route_type == "0":
        return "tram", short
    return None


def line_of(route: dict, labels: str) -> tuple[str, str] | None:
    """(mode, label) of a GTFS route for stations.json: `idfm` spelling, or `generic` (label = route_short_name)."""
    short = (route.get("route_short_name") or "").strip()
    if labels == "idfm":
        return idfm_label(route.get("route_type", ""), short)
    mode = route_mode(route.get("route_type", ""))
    if mode is None:
        return None
    return mode, short or (route.get("route_long_name") or "").strip() or route.get("route_id", "")


# ------------------------------------------------------------------------------------------------ geometry
def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def polygons(geom: dict) -> list:
    """GeoJSON Polygon / MultiPolygon -> [[ring, ...], ...] (rings of [lon, lat])."""
    if not geom:
        return []
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return list(geom["coordinates"])
    return []


def _in_ring(x: float, y: float, ring) -> bool:
    c = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def contains(polys, lon: float, lat: float) -> bool:
    """Point in a (multi)polygon given by `polygons()` (holes excluded)."""
    for rings in polys:
        if rings and _in_ring(lon, lat, rings[0]) and not any(_in_ring(lon, lat, h) for h in rings[1:]):
            return True
    return False


def bbox(polys) -> tuple[float, float, float, float]:
    xs = [p[0] for rings in polys for p in rings[0]]
    ys = [p[1] for rings in polys for p in rings[0]]
    return min(xs), min(ys), max(xs), max(ys)


class LocalKm:
    """Local metric projection centred on (lat0, lon0): error far under 1 % within a few tens of km."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx, self.ky = 111.320 * math.cos(math.radians(lat0)), 110.574

    def xy(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky

    def distance_to(self, polys, lon: float, lat: float) -> float:
        """Distance in km from a point to a (multi)polygon: 0 inside."""
        if contains(polys, lon, lat):
            return 0.0
        px, py = self.xy(lon, lat)
        best = math.inf
        for rings in polys:
            for ring in rings:
                pts = [self.xy(p[0], p[1]) for p in ring]
                for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                    dx, dy = x2 - x1, y2 - y1
                    L = dx * dx + dy * dy
                    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L))
                    best = min(best, math.hypot(px - x1 - t * dx, py - y1 - t * dy))
        return best


def centroid(polys) -> tuple[float, float]:
    """Area-weighted centroid (lon, lat) of a (multi)polygon, holes subtracted (planar, in degrees)."""
    a_tot = cx = cy = 0.0
    for rings in polys:
        for k, ring in enumerate(rings):
            cxr, cyr, ar = _ring_centroid(ring)
            w = abs(ar) * (1 if k == 0 else -1)
            a_tot += w
            cx += cxr * w
            cy += cyr * w
    if not a_tot:
        pts = [p for rings in polys for p in rings[0]]
        return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return cx / a_tot, cy / a_tot


def _ring_centroid(ring) -> tuple[float, float, float]:
    a = sx = sy = 0.0
    pts = [(p[0], p[1]) for p in ring]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        cr = x1 * y2 - x2 * y1
        a += cr
        sx += (x1 + x2) * cr
        sy += (y1 + y2) * cr
    a /= 2
    if not a:
        return pts[0][0], pts[0][1], 0.0
    return sx / (6 * a), sy / (6 * a), a


# ------------------------------------------------------------------------------------------------ commune contours
def contour_file(raw_dir: Path, dep: str) -> Path | None:
    """The contour file of a department under <raw_dir>/communes, or None."""
    d = Path(raw_dir) / "communes"
    for name in ([ARRONDISSEMENT_FILES[dep]] if dep in ARRONDISSEMENT_FILES else []) + [f"communes-{dep}.geojson"]:
        if (d / name).is_file():
            return d / name
    return None


def load_communes(departments, raw_dir: Path, warn=print) -> list[dict]:
    """Commune features of the departments on disk, department order; a missing file is reported and skipped."""
    out = []
    for dep in departments:
        p = contour_file(raw_dir, dep)
        if p is None:
            warn(f"no commune contours for department {dep} under {Path(raw_dir) / 'communes'}")
            continue
        for f in json.loads(p.read_text(encoding="utf-8"))["features"]:
            f["properties"].setdefault("codeDepartement", dep)
            out.append(f)
    return out


def _download(url: str, dest: Path) -> None:
    time.sleep(1.5)
    req = urllib.request.Request(url, headers={"User-Agent": "open-data-client"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(req, timeout=120) as r:
        tmp.write_bytes(r.read())
    tmp.replace(dest)


def _opendatasoft(dep: str, raw_dir: Path) -> dict:
    """Same content from the Opendatasoft public mirror (IGN contours + La Poste postal codes), reshaped to the
    geo.api.gouv.fr properties. Used when geo.api.gouv.fr does not answer."""
    geo, cp = raw_dir / "communes" / f"georef-{dep}.geojson", raw_dir / "communes" / f"hexasmal-{dep}.json"
    if not geo.exists():
        _download(f"{ODS}/georef-france-commune/exports/geojson?where=dep_code%3D%22{dep}%22"
                  "&select=com_code,com_name,dep_code,geo_shape", geo)
    if not cp.exists():
        _download(f"{ODS}/laposte_hexasmal/exports/json?where=startswith(code_commune_insee%2C%22{dep}%22)"
                  "&select=code_commune_insee,code_postal", cp)
    codes: dict[str, set] = {}
    for row in json.loads(cp.read_text(encoding="utf-8")):
        codes.setdefault(row["code_commune_insee"], set()).add(row["code_postal"])
    one = lambda v: v[0] if isinstance(v, list) else v  # noqa: E731
    feats = []
    for f in json.loads(geo.read_text(encoding="utf-8"))["features"]:
        p = f["properties"]
        code = one(p["com_code"])
        feats.append({"type": "Feature", "geometry": f["geometry"],
                      "properties": {"nom": one(p["com_name"]), "code": code, "codeDepartement": dep,
                                     "codesPostaux": sorted(codes.get(code, [])), "population": None}})
    return {"type": "FeatureCollection", "features": feats}


def fetch_contours(departments, raw_dir: Path, country: str = "FR", warn=print) -> None:
    """Download the missing contour files of French departments (geo.api.gouv.fr, else the Opendatasoft mirror) into
    <raw_dir>/communes. Outside France the files must be provided (same properties: nom, code, codesPostaux,
    codeDepartement, population)."""
    raw_dir = Path(raw_dir)
    for dep in departments:
        if contour_file(raw_dir, dep) is not None:
            continue
        if country != "FR":
            warn(f"no contour file for {dep}: provide {raw_dir / 'communes' / f'communes-{dep}.geojson'}")
            continue
        dest = raw_dir / "communes" / f"communes-{dep}.geojson"
        try:
            _download(GEO_API.format(dep=dep), dest)
        except OSError as e:
            warn(f"geo.api.gouv.fr unavailable for {dep} ({type(e).__name__}), Opendatasoft mirror used")
            doc = _opendatasoft(dep, raw_dir)
            dest.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def write_json(path: Path, doc, compact: bool = False) -> None:
    """Atomic write (a live system reads these files)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    text = (json.dumps(doc, ensure_ascii=False, separators=(",", ":")) if compact
            else json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
