#!/usr/bin/env python3
"""Build stations.json: the rail-like stations (train, métro, tram) around the search area, their lines, frequencies
and direct times to the hubs of the region. Standard library only.

Run (normally through `python -m appart region build --step stations`):
    python -I build.py --data-dir DIR --region REGION(.toml|.json) --center LAT,LON
                       [--routing-dir DIR] [--service-date YYYYMMDD] [--zone-minutes 45] [--radius-km 15]

Inputs (bulk open data, already on disk under <data-dir>/raw):
  raw/gtfs/<id>/*.txt                    each [[gtfs]] source of the region, unpacked (step `gtfs`)
  raw/communes/communes-<dep>.geojson    commune contours of the region's departments (optional: without them the
                                         stations have no commune)
  raw/ref/emplacement-des-gares-idf.csv  station reference of a feed with line_labels = "idfm" (optional: without it
                                         the stations are read from the GTFS, as for any other feed)
  <routing-dir>/iso_drive.geojson        zone of the search (optional): the stations near it are kept too
--center is the anchor destination of the household (the point the search zone is drawn around); nothing else of
the household is read.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (LocalKm, active_services, auto_service_date, bbox, contains, gid, gtfs_feeds,  # noqa: E402
                    haversine_km, hms, line_of, load_communes, load_region, parse_point, polygons, read_csv,
                    write_json)

STATION_RADIUS_KM = 15.0
ZONE_BUFFER_KM = 3.0
PEAK = (7 * 3600, 9 * 3600)        # departures 07:00-09:00
OFFPEAK = (10 * 3600, 16 * 3600)   # departures 10:00-16:00
REF_FILE = Path("ref") / "emplacement-des-gares-idf.csv"
REF_MODES = {"RER": "rer", "TRAIN": "transilien", "TRAMWAY": "tram", "METRO": "metro"}
HEAVY_MODES = {"rail", "rer", "transilien"}
CORE_CODE_PREFIX = "751"           # communes of the core (municipal arrondissements 751xx): `in_paris`


def log(*a):
    print(*a, file=sys.stderr)


# ------------------------------------------------------------------------------------------------ station sources
def ref_label(mode: str, indice: str) -> str:
    return {"RER": "RER ", "TRAIN": "Transilien ", "TRAMWAY": "T", "METRO": "Métro "}[mode] + indice


def stations_from_ref(path: Path, prefix: str) -> dict:
    """Stations of the IDFM reference file (one row per station x line), grouped by zone de correspondance."""
    groups = defaultdict(list)
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r["mode"] in REF_MODES:
                la, lo = (float(x) for x in r["geo_point_2d"].split(","))
                groups[r["id_ref_zdc"]].append(dict(r, lat=la, lon=lo))
    out = {}
    for zdc in sorted(groups):
        g = groups[zdc]
        heavy = [r for r in g if r["mode"] in ("RER", "TRAIN")]
        base = heavy or g
        names = list(dict.fromkeys(r["nom_zdc"] for r in base))
        lines = {}
        for r in g:
            label = (r["res_com"].title().replace("Ter ", "TER ") if r["indice_lig"].startswith("TER")
                     else ref_label(r["mode"], r["indice_lig"]))
            rid = gid(prefix, r["idrefligc"])
            lines[rid] = {"line": label, "mode": REF_MODES[r["mode"]], "route_id": rid, "operator": r["exploitant"]}
        out[gid(prefix, zdc)] = {"name": sorted(names, key=len)[0],
                                 "lat": sum(r["lat"] for r in base) / len(base),
                                 "lon": sum(r["lon"] for r in base) / len(base),
                                 "heavy_rail": bool(heavy), "lines": lines}
    return out


class Feed:
    """One GTFS source: its stops (station of each stop), its rail-like routes, and the stop times of their trips."""

    def __init__(self, feed: dict):
        self.id, self.dir = feed["id"], Path(feed["dir"])
        self.prefix, self.labels = feed["id_prefix"], feed["line_labels"]
        if not (self.dir / "stops.txt").is_file():
            raise SystemExit(f"GTFS {self.id}: no stops.txt in {self.dir} (step gtfs)")
        P = self.P
        agencies = {r.get("agency_id", ""): r.get("agency_name") for r in read_csv(self.dir / "agency.txt")}
        one_agency = next(iter(agencies.values())) if len(agencies) == 1 else None
        self.routes = {}                              # route id -> line dict (rail-like routes only)
        for r in read_csv(self.dir / "routes.txt"):
            ml = line_of(r, self.labels)
            if ml:
                self.routes[P(r["route_id"])] = {"line": ml[1], "mode": ml[0], "route_id": P(r["route_id"]),
                                                 "operator": agencies.get(r.get("agency_id", ""), one_agency)}
        self.station, self.name, self.coord = {}, {}, {}
        children = defaultdict(list)
        for r in read_csv(self.dir / "stops.txt"):
            sid, par = P(r["stop_id"]), P(r.get("parent_station") or "")
            lt = r.get("location_type") or "0"
            self.name[sid] = r.get("stop_name", "")
            try:
                pt = (float(r["stop_lat"]), float(r["stop_lon"]))
            except (KeyError, TypeError, ValueError):
                pt = None
            if lt == "1":
                if pt:
                    self.coord[sid] = pt
            elif lt == "0":
                self.station[sid] = par or sid      # a stop without parent station is its own station
                if par and pt:
                    children[par].append(pt)
                elif pt:
                    self.coord.setdefault(sid, pt)
        for par, pts in children.items():          # a parent station without coordinates: its platforms' mean
            if par not in self.coord:
                self.coord[par] = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        self.active: set = set()

    def P(self, raw: str) -> str:
        return gid(self.prefix, raw)

    def read_trips(self, route_ids: set, date: str) -> tuple[dict, dict]:
        """({trip id: route id}, {trip id: rows in stop_sequence order}) for every trip of `route_ids`; rows are
        (station id, arrival, departure, pickup_type, drop_off_type). `self.active`: the trips running on `date`."""
        active_sv = active_services(self.dir, date)
        trip_route = {}
        for r in read_csv(self.dir / "trips.txt"):
            rid = self.P(r["route_id"])
            if rid in route_ids:
                tid = self.P(r["trip_id"])
                trip_route[tid] = rid
                if r["service_id"] in active_sv:
                    self.active.add(tid)
        rows = defaultdict(list)
        for r in read_csv(self.dir / "stop_times.txt"):
            tid = self.P(r["trip_id"])
            if tid in trip_route:
                rows[tid].append((int(r["stop_sequence"]), self.station.get(self.P(r["stop_id"]), ""),
                                  r["arrival_time"], r["departure_time"], r.get("pickup_type") or "0",
                                  r.get("drop_off_type") or "0"))
        for seq in rows.values():
            seq.sort(key=lambda x: x[0])
        return trip_route, rows

    def universe(self, trip_route: dict, rows: dict) -> dict:
        """Stations of the GTFS: every station where a rail-like trip calls, with the routes calling there."""
        out = {}
        for tid, seq in rows.items():
            rid = trip_route[tid]
            for _, sid, *_ in seq:
                if not sid or sid not in self.coord:
                    continue
                la, lo = self.coord[sid]
                s = out.setdefault(sid, {"name": self.name.get(sid) or sid, "lat": la, "lon": lo,
                                         "heavy_rail": False, "lines": {}})
                s["lines"][rid] = dict(self.routes[rid])
                s["heavy_rail"] = s["heavy_rail"] or self.routes[rid]["mode"] in HEAVY_MODES
        return out


# ------------------------------------------------------------------------------------------------ hubs
def hub_index(region: dict, names: dict) -> tuple[dict, dict]:
    """Hubs of the region resolved to station ids: ({key: [station ids]}, {station id: key}). A key is a name used in
    `direct_minutes_to_hubs`; a ride to it arrives at its `key_station`, at the station of the same name, or (hub with
    one key) at any station of the hub."""
    by_name = defaultdict(list)
    for sid, n in names.items():
        by_name[n].append(sid)
    keys, hub_of = {}, {}
    for hub, h in (region.get("hubs") or {}).items():
        stations = list(h.get("stations", []))
        ks = list(h.get("keys") or [hub])
        key_station = h.get("key_station") or {}
        claimed = {key_station.get(k, k) for k in ks}
        for k in ks:
            if k in key_station:
                wanted = [key_station[k]]
            elif k in stations:
                wanted = [k]
            elif len(ks) == 1:
                wanted = stations
            else:
                wanted = [s for s in stations if s not in claimed]
            ids = sorted({sid for n in wanted for sid in by_name.get(n, [])})
            if not ids:
                log(f"hub {hub!r}: no station named {wanted}")
                continue
            keys[k] = ids
            for sid in ids:
                hub_of.setdefault(sid, k)
    return keys, hub_of


# ------------------------------------------------------------------------------------------------ build
def zone_polys(routing_dir: Path | None, minutes: int):
    if routing_dir is None:
        return None, None
    f = Path(routing_dir) / "iso_drive.geojson"
    if not f.is_file():
        log(f"no {f}: stations kept within the radius only")
        return None, None
    feats = [x for x in json.loads(f.read_text(encoding="utf-8"))["features"]
             if x["properties"].get("rush_min") == minutes]
    if len(feats) != 1:
        log(f"{f}: no single feature rush_min={minutes}: stations kept within the radius only")
        return None, None
    return polygons(feats[0]["geometry"]), f


def build(region: dict, data_dir: Path, center: tuple[float, float], routing_dir: Path | None = None,
          service_date: str | None = None, zone_minutes: int = 45, radius_km: float = STATION_RADIUS_KM) -> dict:
    raw = Path(data_dir) / "raw"
    clat, clon = center
    proj = LocalKm(clat, clon)
    feeds = gtfs_feeds(region, data_dir)
    if not feeds:
        raise SystemExit("the region declares no [[gtfs]] source")
    sd = service_date or str(region.get("journeys", {}).get("service_date", "auto"))
    if sd == "auto":
        sd = auto_service_date(feeds[0]["dir"])
    communes = []
    for f in load_communes(region.get("departments", []), raw, warn=log):
        polys = polygons(f["geometry"])
        if polys:
            communes.append({"p": f["properties"], "polys": polys, "bbox": bbox(polys)})

    def commune_of(lat, lon):
        for c in communes:
            b = c["bbox"]
            if b[0] <= lon <= b[2] and b[1] <= lat <= b[3] and contains(c["polys"], lon, lat):
                return c
        return None

    zone, zone_file = zone_polys(routing_dir, zone_minutes)
    stations, names, readers = {}, {}, []
    for feed in feeds:
        fd = Feed(feed)
        trips = None
        if feed["line_labels"] == "idfm" and (raw / REF_FILE).is_file():
            universe = stations_from_ref(raw / REF_FILE, fd.prefix)
            source = f"station reference raw/{REF_FILE.as_posix()} (one row per station x line), GTFS {fd.id}"
        else:
            trips = fd.read_trips(set(fd.routes), sd)
            universe = fd.universe(*trips)
            source = f"GTFS {fd.id}: stations where its rail, métro and tram routes call"
        readers.append((fd, trips, source))
        for sid, s in universe.items():
            names.setdefault(sid, s["name"])
            d = haversine_km(clat, clon, s["lat"], s["lon"])
            if d > radius_km and not (zone and proj.distance_to(zone, s["lon"], s["lat"]) <= ZONE_BUFFER_KM):
                continue
            c = commune_of(s["lat"], s["lon"])
            stations[sid] = {"id": sid, "name": s["name"], "lat": round(s["lat"], 6), "lon": round(s["lon"], 6),
                             "distance_to_workplace_km": round(d, 2),
                             "commune": c["p"]["nom"] if c else None, "insee": c["p"]["code"] if c else None,
                             "heavy_rail": s["heavy_rail"], "_lines": s["lines"], "_feed": fd.id}
    log(f"stations kept: {len(stations)}")

    hubs, hub_of = hub_index(region, names)
    core = [c for c in communes if str(c["p"].get("code", "")).startswith(CORE_CODE_PREFIX)]

    def in_core(fd, sid):
        pt = fd.coord.get(sid)
        return bool(pt) and any(contains(c["polys"], pt[1], pt[0]) for c in core)

    dep_paris, dep_all, hub_times = defaultdict(list), defaultdict(int), defaultdict(list)
    core_set, missing = set(), 0
    for fd, trips, source in readers:
        wanted = {rid for s in stations.values() if s["_feed"] == fd.id for rid in s["_lines"]}
        trip_route, rows = trips if trips is not None else fd.read_trips(wanted, sd)
        active = [t for t in rows if t in fd.active and trip_route[t] in wanted]
        log(f"{fd.id}: routes {len(wanted)}, trips on {sd}: {len(active)}")
        called = {x[1] for t in active for x in rows[t]}
        missing += sum(1 for t in active for x in rows[t] if not x[1])
        feed_core = {sid for sid in called if sid and in_core(fd, sid)}
        core_set |= feed_core
        toward_set = feed_core | set(hub_of)
        for tid in active:
            route = trip_route[tid]
            seq = rows[tid]
            z = [x[1] for x in seq]
            arr = [hms(x[2]) for x in seq]
            dep = [hms(x[3]) for x in seq]
            pu = [x[4] for x in seq]
            do = [x[5] for x in seq]
            n = len(z)
            for i in range(n - 1):
                if z[i] not in stations or pu[i] == "1":
                    continue
                key = (z[i], route)
                dep_all[key] += 1
                toward = False
                seen = set()
                for j in range(i + 1, n):
                    if do[j] == "1" or z[j] == z[i]:
                        continue
                    if z[j] in toward_set:
                        toward = True
                    h = hub_of.get(z[j])
                    if h and h not in seen:
                        seen.add(h)
                        hub_times[key + (h,)].append((dep[i], (arr[j] - dep[i]) / 60.0))
                if toward:
                    dep_paris[key].append(dep[i])

    def window(vals, w):
        return [v for v in vals if w[0] <= v < w[1]]

    def med(xs):
        return round(statistics.median(xs)) if xs else None

    for sid, s in stations.items():
        s.pop("_feed")
        is_core = sid in core_set
        out_lines = []
        for rid, L in sorted(s.pop("_lines").items(), key=lambda kv: kv[1]["line"]):
            key = (sid, rid)
            deps = dep_paris.get(key, [])
            hubs_out = {}
            for h in hubs:
                if hub_of.get(sid) == h:
                    continue
                tt = hub_times.get(key + (h,), [])
                if not tt:
                    continue
                pk = [m for d, m in tt if PEAK[0] <= d < PEAK[1]]
                op = [m for d, m in tt if OFFPEAK[0] <= d < OFFPEAK[1]]
                hubs_out[h] = {"minutes_typical": med(pk) if pk else (med(op) if op else med([m for _, m in tt])),
                               "minutes_am_peak": med(pk), "minutes_off_peak": med(op),
                               "minutes_fastest": round(min(m for _, m in tt)),
                               "direct_trains_am_peak_per_hour": round(len(pk) / 2, 1),
                               "direct_trains_off_peak_per_hour": round(len(op) / 6, 1),
                               "direct_trains_day": len(tt)}
            L = dict(L)
            L.update({
                "departures_day_all_directions": dep_all.get(key, 0),
                "served_in_gtfs": dep_all.get(key, 0) > 0,
                "trains_per_hour_to_paris_am_peak": None if is_core else round(len(window(deps, PEAK)) / 2, 1),
                "trains_per_hour_to_paris_off_peak": None if is_core else round(len(window(deps, OFFPEAK)) / 6, 1),
                "direct_minutes_to_hubs": hubs_out,
            })
            out_lines.append(L)
        s["in_paris"] = is_core
        s["lines"] = out_lines

    station_list = sorted(stations.values(), key=lambda s: s["distance_to_workplace_km"])
    log(f"stop calls without station: {missing} | stations without commune: "
        f"{sum(1 for s in station_list if not s['commune'])}")
    coverage = (f"stations within {ZONE_BUFFER_KM} km of the {zone_minutes}-min driving isochrone ({zone_file.name}, "
                f"feature rush_min={zone_minutes}), plus everything within coverage_radius_km of coverage_center"
                if zone else "stations within coverage_radius_km of coverage_center")
    return {
        "meta": {
            "generated": datetime.date.today().isoformat(),
            "region": region.get("id"),
            "coverage_center": {"lat": round(clat, 6), "lon": round(clon, 6)},
            "coverage_radius_km": radius_km,
            "workplace_radius_km": radius_km,          # former name of coverage_radius_km, kept for older readers
            "coverage": coverage,
            "max_distance_to_workplace_km": max((s["distance_to_workplace_km"] for s in station_list), default=None),
            "sources": {fd.id: source for fd, _, source in readers},
            "method": {
                "values": "COMPUTED from GTFS stop_times, not estimated",
                "service_date": sd,
                "am_peak_window": "departures 07:00-09:00", "off_peak_window": "departures 10:00-16:00",
                "travel_time": "median over direct trains of the line in the window: arrival at hub minus departure "
                               "from station (no transfer, no walking/waiting time)",
                "to_paris": "a train counts for the keys *_to_paris_* if it later calls at a hub of the region or at "
                            f"a station inside the core communes (INSEE codes {CORE_CODE_PREFIX}xx)",
                "trains_per_hour": "count of such departures in the window divided by window length; null for "
                                   "stations inside the core",
                "hubs": hubs,
                "caveats": ["one representative weekday; planned engineering works on that date are included in "
                            "the timetable",
                            "hubs reached only with a transfer are absent from direct_minutes_to_hubs",
                            "served_in_gtfs=false means the station source lists the line at this station but no "
                            "train of that line calls there on the service date"],
            },
            "modes_included": sorted({l["mode"] for s in station_list for l in s["lines"]}),
            "count": len(station_list),
        },
        "stations": station_list,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--region", required=True, help="region.toml, or the JSON written by appart.region")
    ap.add_argument("--center", required=True, help="LAT,LON of the anchor destination")
    ap.add_argument("--routing-dir")
    ap.add_argument("--service-date", help="YYYYMMDD (default: the region's [journeys] service_date)")
    ap.add_argument("--zone-minutes", type=int, default=45)
    ap.add_argument("--radius-km", type=float, default=STATION_RADIUS_KM)
    ap.add_argument("--out-suffix", default="")
    a = ap.parse_args(argv)
    data_dir = Path(a.data_dir)
    doc = build(load_region(a.region), data_dir, parse_point(a.center),
                Path(a.routing_dir) if a.routing_dir else None, a.service_date, a.zone_minutes, a.radius_km)
    path = data_dir / f"stations{a.out_suffix}.json"
    write_json(path, doc)
    log("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
