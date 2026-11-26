"""Door-to-door public transport to a destination of the household: on foot with buses, on foot without bus, by bike
to a rail station.

Feature of a listing for each destination in mode `transit` (docs/ARCHITECTURE.md §6.2; `features_dest`, and
`features.data.door_to_door` for the primary one). Everything is computed on this machine from the GTFS
timetable (features/gtfsroute.py) and the local walking / cycling graph (routing/access.py): no coordinate ever
leaves it. Config: [journeys]. Results are cached per destination and position in the table `journey_cache2`, so
that the features step only computes new or moved listings; `python -m appart journeys --force` recomputes everything.
The timetable is shared; each destination has its own profile (transit/profiles/<id>.npz): its target stops are its
`transit_stops` (parent stations of the GTFS), else the rail stops within `target_radius_m` of its point.

Method, per listing and per access mode:
  - access stops: every stop within reach on foot (rail stations up to `walk_max_min`, bus stops up to
    `bus_walk_max_min`), or rail stations within `bike_max_min` by bike; times from the local Valhalla graph,
    distance x detour factor when it has no answer;
  - for each door departure of the window (one per `step`, 30 seconds), the earliest arrival at the destination;
  - `minutes_average` = MEAN over these departures of (arrival - door departure): the time of a rider who leaves
    without looking at a timetable, the average wait of every line included (half the headway of a regular line,
    more when the gaps are irregular). The displayed and scored time (`wait_mode = "average"`);
  - `minutes_planned` = MEDIAN of the journey from the latest moment one may leave, the wait before it counted up to
    `first_wait_cap_min`: the rider who times the first leg with the timetable in hand. Secondary information.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import json
import logging
import subprocess
import tempfile
from math import cos, radians
from pathlib import Path

import numpy as np

from . import gtfsroute as g

log = logging.getLogger("appart.journeys")

MODES = ("walk_only", "walk_no_bus", "bike")


def encode_path(points: list) -> str:
    """Encoded polyline (precision 5, the usual algorithm) of [[lon, lat], ...]: 4 to 5 times shorter than the JSON list.
    Decoded by the dashboard (static/js/journey.js)."""
    out, prev = [], (0, 0)
    for lon, lat in points:
        cur = (int(round(lat * 1e5)), int(round(lon * 1e5)))
        for d in (cur[0] - prev[0], cur[1] - prev[1]):
            v = ~(d << 1) if d < 0 else d << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev = cur
    return "".join(out)
PERIODS = ("peak", "offpeak")
DEFAULTS = {
    "enabled": True, "gtfs_dir": "../data/raw/gtfs/x", "data_dir": "../data/transit", "service_date": "20261117",
    "target_parents": [], "target_label": None, "target_radius_m": 400, "line_labels": "idfm", "bbox_margin_deg": 0.05,
    "peak": ["07:00", "09:00"], "peak_step_min": 0.5, "offpeak": ["10:00", "16:00"], "offpeak_step_min": 0.5,
    "transfer_buffer_min": 2, "boarding_margin_min": 1, "first_wait_cap_min": 5, "wait_mode": "average", "average_wait_cap_min": 0,
    "walk_max_min": 25, "bus_walk_max_min": 12, "bike_max_min": 15, "bike_lock_min": 2,
    "bus_leg_penalty_min": 3, "bus_headway_threshold_min": 15, "bus_headway_penalty_min": 0,
    "near_bus_m": 600, "min_share_served": 0.5,
}
# Keys of the signature of the former version string (one destination, journey_cache): a cached row of that version
# is still served for `paris` while the timetable and the parameters are the same (no recomputation at the switch).
LEGACY_SIG_KEYS = ("average_wait_cap_min", "bbox_margin_deg", "bike_lock_min", "bike_max_min", "boarding_margin_min",
                   "bus_headway_penalty_min", "bus_headway_threshold_min", "bus_leg_penalty_min", "bus_walk_max_min",
                   "first_wait_cap_min", "min_share_served", "near_bus_m", "offpeak", "offpeak_step_min", "peak",
                   "peak_step_min", "service_date", "target_label", "target_parents", "transfer_buffer_min",
                   "wait_mode", "walk_max_min")
# What identifies the destination, kept out of the parameters of the version (its geo_rev stands for it)
TARGET_KEYS = ("target_parents", "target_label", "target_point", "target_radius_m")
# journey_cache2 is created by db.connect (DEST_DDL); repeated here for a connection opened otherwise
CACHE_DDL = """
CREATE TABLE IF NOT EXISTS journey_cache2 (
    destination_id TEXT NOT NULL,
    loc_key        TEXT NOT NULL,      -- "lat,lon" rounded to 5 decimals, "~" appended for an approximate position
    version        TEXT NOT NULL,      -- timetable | parameters | geo_rev of the destination
    computed_at    TEXT NOT NULL,
    data           TEXT NOT NULL,      -- JSON: the feature without its `approx` flag
    PRIMARY KEY (destination_id, loc_key)
)
"""


def conf_of(cfg) -> dict:
    c = {**DEFAULTS, **(cfg.raw.get("journeys") or {})}
    gtfs = ((cfg.raw.get("region") or {}).get("gtfs") or [{}])
    if "line_labels" not in (cfg.raw.get("journeys") or {}) and isinstance(gtfs, list) and gtfs and gtfs[0].get("line_labels"):
        c["line_labels"] = gtfs[0]["line_labels"]
    return c


def transit_destinations(cfg) -> list[dict]:
    """The household's destinations in mode transit (position order). A configuration without household (former
    config.toml, tests) has one, `paris`, made of [journeys] target_parents / target_label when they are set."""
    h = getattr(cfg, "household", None)
    if h is not None:
        return [d for d in h.destinations if d.get("mode") == "transit"]
    c = conf_of(cfg)
    if not c.get("target_parents"):
        return []
    return [{"id": "paris", "label": c.get("target_label"), "mode": "transit", "lat": None, "lon": None,
             "transit_stops": list(c["target_parents"]), "geo_rev": 1}]


def primary_transit(cfg) -> dict | None:
    h = getattr(cfg, "household", None)
    if h is not None:
        return h.primary("transit")
    dests = transit_destinations(cfg)
    return dests[0] if dests else None


def dest_conf(c: dict, dest: dict) -> dict:
    """[journeys] for one destination: its target stops (or its point) instead of the shared target keys."""
    out = dict(c)
    stops = dest.get("transit_stops") or []
    out["target_parents"] = list(stops)
    out["target_label"] = dest.get("label")
    out["target_point"] = None if stops or dest.get("lat") is None else [float(dest["lat"]), float(dest["lon"])]
    return out


def _sec(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 3600 + int(m) * 60


def _data_dir(cfg) -> Path:
    d = Path(conf_of(cfg)["data_dir"])
    return d if d.is_absolute() else (cfg.base / d).resolve()


def data_paths(cfg, dest_id: str | None = None) -> tuple[Path, Path]:
    """(timetable, profile of the destination). The profile of `paris` is the former profiles.npz while
    profiles/paris.npz does not exist (§6.2); `dest_id` None: the primary transit destination."""
    d = _data_dir(cfg)
    if dest_id is None:
        p = primary_transit(cfg)
        dest_id = p["id"] if p else "paris"
    prof = d / "profiles" / f"{dest_id}.npz"
    if dest_id == "paris" and not prof.exists() and (d / "profiles.npz").exists():
        prof = d / "profiles.npz"
    return d / "timetable.npz", prof


def _gtfs_dir(cfg, c: dict) -> Path:
    gtfs = Path(c["gtfs_dir"])
    return gtfs if gtfs.is_absolute() else (cfg.base / gtfs).resolve()


def _calendar(gtfs: Path) -> tuple[list[dict], dict]:
    rows, exc = [], {}
    if (gtfs / "calendar.txt").exists():
        with open(gtfs / "calendar.txt", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    if (gtfs / "calendar_dates.txt").exists():
        with open(gtfs / "calendar_dates.txt", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                exc.setdefault(r["date"], []).append((r["service_id"], r["exception_type"]))
    return rows, exc


def _active(rows: list[dict], exc: dict, day: datetime.date) -> int:
    ds = day.strftime("%Y%m%d")
    on = {r["service_id"] for r in rows if r.get("tuesday") == "1" and r["start_date"] <= ds <= r["end_date"]}
    for sid, kind in exc.get(ds, []):
        (on.add if kind == "1" else on.discard)(sid)
    return len(on)


def resolve_service_date(gtfs: Path, value, today: datetime.date | None = None) -> str:
    """[journeys] service_date: a date YYYYMMDD as it is, or `auto` = the next Tuesday (today included) of the GTFS
    calendar that is not a public holiday. A holiday is read in the data itself: a Tuesday that runs fewer than 90 %
    of the services of the median Tuesday of the calendar."""
    v = str(value or "auto")
    if v != "auto":
        return v
    rows, exc = _calendar(gtfs)
    bounds = [r["start_date"] for r in rows] + [r["end_date"] for r in rows] + list(exc)
    if not bounds:
        raise ValueError(f"service_date auto: no calendar in {gtfs}")
    first, last = (datetime.datetime.strptime(x, "%Y%m%d").date() for x in (min(bounds), max(bounds)))
    day = max(today or datetime.date.today(), first)
    day += datetime.timedelta(days=(1 - day.weekday()) % 7)                     # Tuesday on or after
    tuesdays = []
    while day <= last:
        tuesdays.append(day)
        day += datetime.timedelta(days=7)
    if not tuesdays:                                     # the calendar is over: its last Tuesday
        day = last - datetime.timedelta(days=(last.weekday() - 1) % 7)
        tuesdays = [day] if day >= first else []
    if not tuesdays:
        raise ValueError(f"service_date auto: no Tuesday in the calendar of {gtfs}")
    counts = [(d, _active(rows, exc, d)) for d in tuesdays]
    usual = sorted(n for _, n in counts)[len(counts) // 2]
    return next(d for d, n in counts if n >= 0.9 * usual).strftime("%Y%m%d")


def _bbox(cfg, c: dict, dests: list[dict]) -> tuple:
    pts = [(s["lon"], s["lat"]) for s in cfg.stations] + [(float(d["lon"]), float(d["lat"])) for d in dests
                                                          if d.get("lat") is not None and d.get("lon") is not None]
    m = float(c["bbox_margin_deg"])
    return (min(x for x, _ in pts) - m, min(y for _, y in pts) - m, max(x for x, _ in pts) + m, max(y for _, y in pts) + m)


def build(cfg, date: str | None = None, destination: str | None = None) -> dict:
    """GTFS -> timetable.npz and the profile (two scans) of every transit destination; with `destination`, the
    profile of that one only (the timetable is rebuilt only when missing or of another service day). About 30 s
    per scan; run after a new GTFS download or a change of a destination's point or stops."""
    import time
    c = conf_of(cfg)
    gtfs = _gtfs_dir(cfg, c)
    dests = transit_destinations(cfg)
    if destination is not None:
        dests = [d for d in dests if d["id"] == destination]
        if not dests:
            raise SystemExit(f"no active transit destination {destination!r}")
    if not dests:
        raise SystemExit("no transit destination (household destinations, or [journeys] target_parents)")
    day = resolve_service_date(gtfs, date or c["service_date"])
    pk, of = [_sec(x) for x in c["peak"]], [_sec(x) for x in c["offpeak"]]
    f_tt = _data_dir(cfg) / "timetable.npz"
    t0 = time.time()
    tt = None
    if destination is not None and f_tt.exists():
        tt = g.Timetable.load(f_tt)
        if str(tt.meta.get("service_date")) != day:
            tt = None
    built = tt is None
    if built:
        tt = g.build_timetable(gtfs, day, _bbox(cfg, c, transit_destinations(cfg)),
                               window=(pk[0] - 1800, of[1] + 3 * 3600), peak=tuple(pk), offpeak=tuple(of))
        buf = int(float(c["transfer_buffer_min"]) * 60)
        tt.meta.update({"transfer_buffer_sec": buf})
        f_tt.parent.mkdir(parents=True, exist_ok=True)
        tt.save(f_tt)
    t1 = time.time()
    buf = int(float(c["transfer_buffer_min"]) * 60)
    out = {"service_date": tt.meta["service_date"], "connections": tt.n_conn, "stops": tt.n_stops,
           "timetable_built": built, "timetable_seconds": round(t1 - t0, 1), "files": [str(f_tt)], "destinations": {}}
    for dest in dests:
        dc = dest_conf(c, dest)
        targets = find_targets(tt, dc)
        if not targets:
            msg = f"no stop of destination {dest['id']!r} found in the timetable (check its transit_stops or its point)"
            if len(dests) == 1:
                raise SystemExit(msg)
            out["destinations"][dest["id"]] = {"error": msg}
            continue
        t2 = time.time()
        p_all, p_rail = g.scan(tt, targets, True, buf), g.scan(tt, targets, False, buf)
        f_pr = _data_dir(cfg) / "profiles" / f"{dest['id']}.npz"
        f_pr.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(f_pr, **{f"all_{k}": v for k, v in p_all.arrays().items()},
                            **{f"rail_{k}": v for k, v in p_rail.arrays().items()},
                            targets=np.array([str(tt.stop_id[s]) for s in targets]))
        out["files"].append(str(f_pr))
        out["destinations"][dest["id"]] = {"targets": len(targets), "pairs_all": int(len(p_all.dep)),
                                           "pairs_rail": int(len(p_rail.dep)), "scan_seconds": round(time.time() - t2, 1)}
    first = out["destinations"].get(dests[0]["id"]) or {}
    out["targets"] = first.get("targets", 0)                   # the former single-destination keys
    return out


def build_all(cfg) -> dict:
    """The `transit` step of the region pipeline: timetable and every destination's profile."""
    return build(cfg)


def find_targets(tt: g.Timetable, c: dict) -> dict:
    """Destination stops {stop: seconds}: the platforms of the destination's stations served by a rail-type line (not
    its bus stops), 0 s; without stations (`target_parents` empty), the rail platforms within `target_radius_m` of
    its point (`target_point`), with the walk from the platform to the point."""
    rail = np.zeros(tt.n_stops, dtype=bool)
    rail[tt.c_arr_stop[~tt.is_bus()]] = True
    parents = set(c.get("target_parents") or [])
    if parents:
        return {s: 0 for s, p in enumerate(tt.stop_parent.tolist()) if p in parents and rail[s]}
    point = c.get("target_point")
    if not point:
        return {}
    lat, lon = float(point[0]), float(point[1])
    d = np.hypot((tt.stop_lon - lon) * 111320.0 * cos(radians(lat)), (tt.stop_lat - lat) * 110570.0)
    walk_ms = float(c.get("walk_kmh", 4.8)) / 3.6 / float(c.get("walk_detour", 1.3))
    return {int(s): int(round(float(d[s]) / walk_ms)) for s in np.nonzero(rail & (d <= float(c.get("target_radius_m", 400))))[0]}


class Journeys:
    def __init__(self, tt: g.Timetable, p_all: g.Profile, p_rail: g.Profile, conf: dict, feat: dict,
                 geo_rev: int = 1, dest_id: str | None = None):
        self.tt, self.c = tt, {**DEFAULTS, **conf}
        self.dest_id, self.geo_rev = dest_id, int(geo_rev or 1)
        self.r_all, self.r_rail = g.Router(tt, p_all), g.Router(tt, p_rail)
        self.walk_kmh, self.walk_detour = float(feat.get("walk_kmh", 4.8)), float(feat.get("walk_detour", 1.3))
        self.bike_kmh, self.bike_detour = float(feat.get("bike_kmh", 15.0)), float(feat.get("bike_detour", 1.3))
        rt = tt.route_type[tt.sr_route]
        self.is_rail = np.zeros(tt.n_stops, dtype=bool)
        self.is_rail[tt.sr_stop[rt != g.BUS]] = True
        self.has_bus = np.zeros(tt.n_stops, dtype=bool)
        self.has_bus[tt.sr_stop[rt == g.BUS]] = True
        self.served = self.is_rail | self.has_bus
        c = self.c
        self.walk_max, self.bus_walk_max, self.bike_max = (float(c[k]) * 60 for k in ("walk_max_min", "bus_walk_max_min", "bike_max_min"))
        # door departures: the middle of each step of the window (with whole-minute timetables, the waits of a
        # line every 10 min are then 0.5 ... 9.5 min: their mean is exactly half the headway)
        step = {p: max(1, int(float(c[f"{p}_step_min"]) * 60)) for p in PERIODS}
        self.half = {p: step[p] // 2 for p in PERIODS}
        self.samples = {p: np.arange(_sec(c[p][0]) + self.half[p], _sec(c[p][1]), step[p]) for p in PERIODS}
        self._waits: dict = {}
        self._by_dep = self._by_arr = None
        self.version = version_of(tt, c, feat, self.geo_rev)
        # rows of the former cache (journey_cache, copied by db.migrate_destinations) are still good for `paris` at
        # its first geo_rev, while the timetable and the parameters are the same
        self.legacy_version = legacy_version_of(tt, conf, feat) if dest_id in (None, "paris") and self.geo_rev == 1 else None

    # ---- access ---------------------------------------------------------------
    def _crow(self, lat, lon) -> np.ndarray:
        kx = 111320.0 * cos(radians(lat))
        return np.hypot((self.tt.stop_lon - lon) * kx, (self.tt.stop_lat - lat) * 110570.0)

    def candidates(self, lat: float, lon: float) -> dict:
        """Stops worth a walking / cycling time, grouped by (station, rail or not): one routed target per group.
        {"dist": metres per stop, "walk": [stop...], "bike": [stop...], "groups": {stop: representative}}"""
        d = self._crow(lat, lon)
        walk_r = self.walk_max / 3600.0 * self.walk_kmh * 1000.0            # nothing farther in a straight line can be in reach
        bus_r = self.bus_walk_max / 3600.0 * self.walk_kmh * 1000.0
        bike_r = self.bike_max / 3600.0 * self.bike_kmh * 1000.0
        walk = np.nonzero(self.served & ((self.is_rail & (d <= walk_r)) | (d <= bus_r)))[0]
        bike = np.nonzero(self.is_rail & (d <= bike_r))[0]
        rep: dict = {}
        best: dict = {}
        for s in sorted(set(walk.tolist()) | set(bike.tolist()), key=lambda s: d[s]):
            key = (str(self.tt.stop_parent[s]) or f"_{s}", bool(self.is_rail[s]))
            rep[s] = best.setdefault(key, s)
        # A station's own point lies on the tracks, where the walking graph may snap to the wrong side (Colombes:
        # 2 km of path for 900 m). The street stops of the same station ("Gare de ...") are routed too, and the
        # station is as near as the nearest of them.
        parents = {str(self.tt.stop_parent[s]) for s in rep if self.is_rail[s]} - {""}
        door: dict = {}
        if parents:
            near = np.nonzero(~self.is_rail & self.served & (d <= max(walk_r, bike_r)))[0]
            for s in sorted(near.tolist(), key=lambda s: d[s]):
                p = str(self.tt.stop_parent[s])
                if p in parents:
                    door.setdefault(p, best.setdefault((p, False), s))
        return {"dist": d, "walk": walk.tolist(), "bike": bike.tolist(), "rep": rep, "door": door}

    def routing_item(self, lat, lon, cand) -> dict:
        ll = lambda s: [float(self.tt.stop_lat[s]), float(self.tt.stop_lon[s])]
        doors = set(cand.get("door", {}).values())
        wr = sorted({cand["rep"][s] for s in cand["walk"]} | doors)
        br = sorted({cand["rep"][s] for s in cand["bike"]} | doors)
        return {"o": [lat, lon], "walk": [ll(s) for s in wr], "bike": [ll(s) for s in br], "_walk": wr, "_bike": br}

    def _access_seconds(self, cand, item, routed) -> tuple[dict, dict, str]:
        """{stop: walking seconds}, {stop: cycling seconds}, method ("valhalla" | "estimate" | "mixed")."""
        d = cand["dist"]
        est_w = lambda s: float(d[s]) * self.walk_detour / (self.walk_kmh / 3.6)
        est_b = lambda s: float(d[s]) * self.bike_detour / (self.bike_kmh / 3.6)
        rw = dict(zip(item["_walk"], (routed or {}).get("walk") or []))
        rb = dict(zip(item["_bike"], (routed or {}).get("bike") or []))
        n_routed = n_est = 0
        walk, bike = {}, {}

        def routed_to(table, s):
            v = table.get(cand["rep"][s])
            if self.is_rail[s]:
                alt = table.get(cand.get("door", {}).get(str(self.tt.stop_parent[s])))
                if alt is not None and (v is None or alt < v):
                    v = alt
            return v
        for s in cand["walk"]:
            v = routed_to(rw, s)
            # a routed time far under the straight line is a wrong snap (stop inside a station, other bank...): keep the estimate
            if v is None or v < float(d[s]) / (self.walk_kmh / 3.6) * 0.8:
                v = est_w(s); n_est += 1
            else:
                n_routed += 1
            walk[s] = v
        for s in cand["bike"]:
            v = routed_to(rb, s)
            bike[s] = est_b(s) if v is None or v < float(d[s]) / (self.bike_kmh / 3.6) * 0.8 else v
        return walk, bike, "valhalla" if n_routed and not n_est else "estimate" if not n_routed else "mixed"

    # ---- journeys -------------------------------------------------------------
    def _best(self, router: g.Router, access: list, period: str):
        """Per departure sample: arrival, latest door departure, index in `access`, pair position; vectorised."""
        ts = self.samples[period]
        A = np.full(len(ts), g.INF, dtype=np.int64)
        L = np.full(len(ts), -g.INF, dtype=np.int64)
        who = np.full(len(ts), -1, dtype=np.int64)
        pos = np.zeros(len(ts), dtype=np.int64)
        for k, (stop, sec) in enumerate(access):
            deps, arrs, _, _ = router.p.pairs(stop)
            if not len(deps):
                continue
            i = np.searchsorted(deps, ts + sec, side="left")
            ok = i < len(deps)
            j = np.minimum(i, len(deps) - 1)
            a = np.where(ok, arrs[j], g.INF)
            lat = np.where(ok, deps[j] - sec, -g.INF)
            better = (a < A) | ((a == A) & (lat > L))
            A[better], L[better], who[better], pos[better] = a[better], lat[better], k, j[better]
        return ts, A, L, who, pos

    def line_wait(self, from_stop: int, to_stop: int, route: int, period: str) -> dict:
        """What a rider who does not look at the timetable meets at `from_stop` for a line towards `to_stop`, in the
        period: {"headway_min": mean gap between two useful departures, "wait_avg_min": mean wait of a random arrival
        = sum(gap^2) / (2 x sum(gap)), so that irregular gaps count for what they cost, "departures": n}.
        Useful departure: a trip of the line that leaves `from_stop` in the window and later calls at `to_stop`."""
        key = (from_stop, to_stop, route, period)
        hit = self._waits.get(key)
        if hit is not None:
            return hit
        tt = self.tt
        if self._by_dep is None:
            od, oa = np.argsort(tt.c_dep_stop, kind="stable"), np.argsort(tt.c_arr_stop, kind="stable")
            self._by_dep, self._by_arr = (od, tt.c_dep_stop[od]), (oa, tt.c_arr_stop[oa])
        w0, w1 = int(self.samples[period][0]) - self.half[period], int(self.samples[period][-1]) + self.half[period]
        od, sd = self._by_dep
        cd = od[np.searchsorted(sd, from_stop, "left"):np.searchsorted(sd, from_stop, "right")]
        cd = cd[(tt.trip_route[tt.c_trip[cd]] == route) & (tt.c_dep[cd] >= w0) & (tt.c_dep[cd] < w1) & ((tt.c_flags[cd] & 1) > 0)]
        oa, sa = self._by_arr
        ca = oa[np.searchsorted(sa, to_stop, "left"):np.searchsorted(sa, to_stop, "right")]
        reach = dict(zip(tt.c_trip[ca].tolist(), tt.c_arr[ca].tolist()))
        deps = sorted({int(d) for d, t in zip(tt.c_dep[cd].tolist(), tt.c_trip[cd].tolist()) if reach.get(t, -1) > d})
        out = {"headway_min": None, "wait_avg_min": None, "departures": len(deps)}
        if len(deps) >= 2:
            gaps = np.diff(np.array(deps, dtype=np.float64))
            out.update(headway_min=round(float(gaps.mean()) / 60.0, 1), wait_avg_min=round(float((gaps ** 2).sum() / (2.0 * gaps.sum())) / 60.0, 1))
        self._waits[key] = out
        return out

    def journey(self, router: g.Router, access: list, period: str, origin, access_mode: str, pure: dict) -> dict | None:
        """`access`: [(stop, seconds from the door until ready to board), ...]; `pure`: {stop: seconds of walking or
        cycling alone}. None when fewer than `min_share_served` of the departures have a journey.

        Two times come out of the same departures (one per `step`, spread over the window):
          minutes_average  MEAN of (arrival - door departure): the rider leaves without looking at a timetable, the
                           whole wait before the first departure counts, like the waits of the changes;
          minutes_planned  MEDIAN of the journey from the latest moment one may leave, the wait before it counted up
                           to `first_wait_cap_min`: the rider times the first leg with the timetable in hand.
        `minutes` is the one of `wait_mode`. Walk and ride are means over the departures too, so that
        walk + wait + ride = minutes_average exactly."""
        if not access:
            return None
        c = self.c
        ts, A, L, who, pos = self._best(router, access, period)
        ok = A < g.INF
        if ok.sum() < max(1, float(c["min_share_served"]) * len(ts)):
            return None
        idx = np.nonzero(ok)[0]
        cap = int(float(c["first_wait_cap_min"]) * 60)
        wait0 = L - ts                                                        # wait before leaving for the first departure
        cap_avg = int(float(c["average_wait_cap_min"]) * 60)                  # 0: no cap (the default)
        wait_avg = np.minimum(wait0, cap_avg) if cap_avg > 0 else wait0
        avg_dur = np.where(ok, A - L + wait_avg, g.INF)
        plan_dur = np.where(ok, A - L + np.minimum(wait0, cap), g.INF)
        tt = self.tt
        # the distinct journeys of the window (few): their legs, rebuilt once each
        seen: dict = {}
        ride_sum = walk_sum = acc_sum = 0.0
        for i in idx.tolist():
            k = (int(who[i]), int(pos[i]))
            info = seen.get(k)
            if info is None:
                stop, _ = access[k[0]]
                _, _, ins, outs = router.p.pairs(stop)
                raw = router.legs(stop, int(ins[k[1]]), int(outs[k[1]]), int(A[i]))
                rides = [l for l in raw if l["kind"] == "ride"]
                info = seen[k] = {"raw": raw, "stop": stop, "n": 0, "ride": float(sum(l["arr"] - l["dep"] for l in rides)),
                                  "foot": float(sum(l["sec"] for l in raw if l["kind"] == "walk")), "acc": float(pure[stop]),
                                  "pattern": tuple((l["route"], l["from_stop"]) for l in rides), "samples": []}
            info["n"] += 1
            info["samples"].append(i)
            ride_sum += info["ride"]; walk_sum += info["foot"]; acc_sum += info["acc"]
        n = float(len(idx))
        mean_total, mean_ride, mean_foot, mean_acc = float(avg_dur[idx].mean()), ride_sum / n, walk_sum / n, acc_sum / n
        mean_walk = mean_foot + (mean_acc if access_mode == "walk" else 0.0)
        margin = float(c["boarding_margin_min"]) * 60 + (float(c["bike_lock_min"]) * 60 if access_mode == "bike" else 0.0)
        wait_total = max(0.0, mean_total - mean_walk - mean_ride - (mean_acc if access_mode == "bike" else 0.0))
        wait_first = float(wait_avg[idx].mean()) + margin
        order = idx[np.argsort(plan_dur[idx], kind="stable")]
        planned = float(plan_dur[order[(len(order) - 1) // 2]])
        # the journey shown: the most frequent pattern of lines, at its median departure
        by_pattern: dict = {}
        for info in seen.values():
            by_pattern.setdefault(info["pattern"], []).extend(info["samples"])
        samples = max(by_pattern.values(), key=len)
        samples.sort(key=lambda i: (int(avg_dur[i]), i))
        rep = samples[(len(samples) - 1) // 2]
        info = seen[(int(who[rep]), int(pos[rep]))]
        raw, stop = list(info["raw"]), info["stop"]
        ll = lambda s: [float(tt.stop_lon[s]), float(tt.stop_lat[s])]
        name = lambda s: str(tt.stop_name[s])
        acc = float(pure[stop])
        first = stop
        if raw and raw[0]["kind"] == "walk" and access_mode == "walk":
            # reached through a neighbouring stop: one walk from the door to the boarding stop
            acc += raw[0]["sec"]
            first = raw[0]["to_stop"]
            raw = raw[1:]
        legs = [{"kind": access_mode, "min": round(acc / 60.0, 1), "to": name(first), "path": encode_path([[origin[1], origin[0]], ll(first)])}]
        n_bus, penalty, rides = 0, 0.0, 0
        parts = [f"{max(1, round(acc / 60.0))} min {'à pied' if access_mode == 'walk' else 'à vélo'}"]
        for leg in raw:
            if leg["kind"] == "walk":
                if leg["sec"] > 0:
                    # the last walk, to the destination itself: no label in computed data (the page names it)
                    end = {"to": name(leg["to_stop"])} if leg["to_stop"] is not None else {"to": None, "to_dest": True}
                    legs.append({"kind": "walk", "min": round(leg["sec"] / 60.0, 1), "transfer": True, **end,
                                 "path": encode_path([ll(leg["from_stop"])] + ([ll(leg["to_stop"])] if leg["to_stop"] is not None else []))})
                continue
            r = leg["route"]
            mode, label = g.line_label(int(tt.route_type[r]), str(tt.route_short[r]), c.get("line_labels", "idfm"))
            ride = leg["arr"] - leg["dep"]
            rides += 1
            lw = self.line_wait(leg["from_stop"], leg["to_stop"], r, period)
            item = {"kind": "ride", "mode": mode, "line": label, "short": str(tt.route_short[r]), "route_id": str(tt.route_id[r]),
                    "color": str(tt.route_color[r]), "text": str(tt.route_text[r]), "from": name(leg["from_stop"]), "to": name(leg["to_stop"]),
                    "dep": g.fmt_time(leg["dep"]), "arr": g.fmt_time(leg["arr"]), "min": round(ride / 60.0, 1), "stops": len(leg["stops"]) - 1,
                    "headway_min": lw["headway_min"], "wait_avg_min": lw["wait_avg_min"], "first": rides == 1,
                    "path": encode_path([ll(s) for s in leg["stops"]])}
            if mode == "bus":
                hw = tt.headways(leg["from_stop"], r)
                item.update(hw)
                n_bus += 1
                penalty += float(c["bus_leg_penalty_min"])
                h = hw["headway_peak_min" if period == "peak" else "headway_offpeak_min"]
                if float(c["bus_headway_penalty_min"]) > 0 and (h is None or h > float(c["bus_headway_threshold_min"])):
                    penalty += float(c["bus_headway_penalty_min"])
                parts.append(f"{label} ({max(1, round(ride / 60.0))} min)")
            else:
                parts.append(f"{label} {name(leg['from_stop'])}")
            legs.append(item)
        average = c.get("wait_mode") != "planned"
        m_avg, m_plan = round(mean_total / 60.0, 1), round(planned / 60.0, 1)
        minutes = m_avg if average else m_plan
        dist = np.sort((avg_dur if average else plan_dur)[idx])
        q = lambda f: round(float(dist[min(len(dist) - 1, int(f * len(dist)))]) / 60.0, 1)
        return {"minutes": minutes, "minutes_average": m_avg, "minutes_planned": m_plan, "minutes_lo": q(0.1), "minutes_hi": q(0.9),
                "penalty_min": round(penalty, 1), "minutes_scored": round(minutes + penalty, 1), "access_mode": access_mode,
                "access_min": round(acc / 60.0, 1), "walk_min": round(mean_walk / 60.0, 1), "ride_min": round(mean_ride / 60.0, 1),
                "wait_min": round(wait_total / 60.0, 1), "wait_first_min": round(min(wait_first, wait_total) / 60.0, 1),
                "wait_transfer_min": round(max(0.0, wait_total - wait_first) / 60.0, 1), "margin_min": round(margin / 60.0, 1),
                "wait_planned_min": round(max(0.0, planned - mean_walk - mean_ride - (mean_acc if access_mode == "bike" else 0.0)) / 60.0, 1),
                "transfers": max(0, rides - 1), "bus_legs": n_bus, "depart": g.fmt_time(int(L[rep])),
                "arrive": g.fmt_time(int(A[rep])), "served_share": round(float(ok.mean()), 2), "summary": " → ".join(parts), "legs": legs}

    def bus_near(self, cand) -> list[dict]:
        """Bus lines with a stop within `near_bus_m` (straight line), nearest stop of each line, most frequent first."""
        tt, d, out = self.tt, cand["dist"], {}
        for s in np.nonzero(self.has_bus & (d <= float(self.c["near_bus_m"])))[0].tolist():
            for row in tt.served().get(s, []):
                r = int(tt.sr_route[row])
                if int(tt.route_type[r]) != g.BUS:
                    continue
                if r not in out or d[s] < out[r][0]:
                    out[r] = (float(d[s]), s)
        rows = []
        for r, (dist, s) in out.items():
            hw = tt.headways(s, r)
            if hw["headway_peak_min"] is None and hw["headway_offpeak_min"] is None:
                continue                                    # night and evening-only lines: not a way to work by day
            rows.append({"route_id": str(tt.route_id[r]), "line": str(tt.route_short[r]), "color": str(tt.route_color[r]), "text": str(tt.route_text[r]),
                         "stop": str(tt.stop_name[s]), "dist_m": int(round(dist)), **hw})
        rows.sort(key=lambda x: (x["headway_peak_min"] is None, x["headway_peak_min"] or 0, x["dist_m"]))
        return rows

    def compute(self, lat: float, lon: float, routed: dict | None = None, cand=None, item=None) -> dict:
        """The `door_to_door` feature of one position. `routed`: the row of routing/access.py for `routing_item`
        (None: every access time is the straight-line estimate)."""
        cand = cand or self.candidates(lat, lon)
        item = item or self.routing_item(lat, lon, cand)
        walk, bike, method = self._access_seconds(cand, item, routed)
        margin, lock = float(self.c["boarding_margin_min"]) * 60, float(self.c["bike_lock_min"]) * 60
        acc_all = [(s, int(v + margin)) for s, v in walk.items() if v <= (self.walk_max if self.is_rail[s] else self.bus_walk_max)]
        acc_rail = [(s, int(v + margin)) for s, v in walk.items() if self.is_rail[s] and v <= self.walk_max]
        acc_bike = [(s, int(v + lock + margin)) for s, v in bike.items() if v <= self.bike_max]
        out = {"version": self.version, "service_date": self.tt.meta["service_date"], "access_method": method}
        o = (lat, lon)
        for mode, router, access, am, pure in (("walk_only", self.r_all, acc_all, "walk", walk), ("walk_no_bus", self.r_rail, acc_rail, "walk", walk),
                                               ("bike", self.r_rail, acc_bike, "bike", bike)):
            out[mode] = {p: self.journey(router, access, p, o, am, pure) for p in PERIODS}
        out["headline"] = {p: headline(out, p) for p in PERIODS}
        out["bus_near"] = self.bus_near(cand)
        return out


def headline(d: dict, period: str) -> dict | None:
    """The walk-based journey to show and to score: with buses, unless the journey without bus is as good once
    the bus penalty is counted. {"mode", "minutes", "minutes_scored", "minutes_average", "minutes_planned",
    "bike_minutes" (when the bike is faster)}. `minutes` follows [journeys] wait_mode (average by default)."""
    a, b = (d.get("walk_only") or {}).get(period), (d.get("walk_no_bus") or {}).get(period)
    best = min(((m, j) for m, j in (("walk_no_bus", b), ("walk_only", a)) if j), key=lambda x: x[1]["minutes_scored"], default=None)
    if not best:
        return None
    k = (d.get("bike") or {}).get(period)
    return {"mode": best[0], "minutes": best[1]["minutes"], "minutes_scored": best[1]["minutes_scored"],
            "minutes_average": best[1]["minutes_average"], "minutes_planned": best[1]["minutes_planned"],
            "bike_minutes": k["minutes"] if k and k["minutes"] < best[1]["minutes"] else None}


FEAT_SIG = ("walk_kmh", "walk_detour", "bike_kmh", "bike_detour")


def version_of(tt, c: dict, feat: dict, geo_rev: int = 1) -> str:
    """`<timetable>|<parameters>|<geo_rev>` (§6.2): the destination itself is its geo_rev, not its label or stops."""
    keys = sorted(k for k in DEFAULTS if k not in ("enabled", "gtfs_dir", "data_dir") and k not in TARGET_KEYS)
    sig = json.dumps([[k, c.get(k)] for k in keys] + [[k, feat.get(k)] for k in FEAT_SIG], sort_keys=True)
    return f"{tt.meta['service_date']}/{tt.meta.get('built_at', '')}|{hashlib.sha1(sig.encode()).hexdigest()[:8]}|{int(geo_rev)}"


def legacy_version_of(tt, conf: dict, feat: dict) -> str:
    """The version string the former code wrote for the same timetable and parameters (one destination)."""
    c = {**DEFAULTS, **conf}
    sig = json.dumps([[k, c.get(k)] for k in LEGACY_SIG_KEYS] + [[k, feat.get(k)] for k in FEAT_SIG], sort_keys=True)
    return f"{tt.meta['service_date']}/{tt.meta.get('built_at', '')}/{hashlib.sha1(sig.encode()).hexdigest()[:8]}"


_loaded: dict = {}


def _dest_of(cfg, dest) -> dict | None:
    if isinstance(dest, dict):
        return dest
    if dest is None:
        return primary_transit(cfg)
    return next((d for d in transit_destinations(cfg) if d["id"] == dest), None)


def load(cfg, dest=None) -> Journeys | None:
    """The router of one transit destination (dict or id; the primary one when None), or None (disabled, no such
    destination, files missing: `python -m appart transit-build`)."""
    c = conf_of(cfg)
    if not c.get("enabled"):
        return None
    d = _dest_of(cfg, dest)
    if d is None:
        return None
    f_tt, f_pr = data_paths(cfg, d["id"])
    if not f_tt.exists() or not f_pr.exists():
        log.warning("door-to-door journeys of %s skipped: %s missing (run `python -m appart transit-build`)",
                    d["id"], f_pr if f_tt.exists() else f_tt)
        return None
    # the former single-destination configuration: [journeys] as it is (its version string is that of the cache)
    legacy = getattr(cfg, "household", None) is None
    dc = {**(cfg.raw.get("journeys") or {})} if legacy else dest_conf(c, d)
    key = (str(f_tt), f_tt.stat().st_mtime, str(f_pr), f_pr.stat().st_mtime, d["id"], int(d.get("geo_rev") or 1),
           json.dumps(dc, sort_keys=True, default=str), json.dumps(c.get("line_labels")))
    hit = _loaded.get(d["id"])
    if hit is None or hit[0] != key:
        tt = _loaded.get("_tt")
        if tt is None or tt[0] != (str(f_tt), f_tt.stat().st_mtime):
            tt = ((str(f_tt), f_tt.stat().st_mtime), g.Timetable.load(f_tt))
            _loaded["_tt"] = tt
        z = np.load(f_pr, allow_pickle=False)
        j = Journeys(tt[1], g.Profile.from_arrays(z, "all_"), g.Profile.from_arrays(z, "rail_"),
                     {**dc, "line_labels": c.get("line_labels", "idfm")}, cfg.features, d.get("geo_rev") or 1, d["id"])
        _loaded[d["id"]] = hit = (key, j)
    return hit[1]


def _route(items: list[dict], cfg, feat: dict) -> list | None:
    """Rows of routing/access.py for the items, or None when the local engine is unusable (estimates are used)."""
    conf = cfg.raw.get("routing") or {}
    if not conf.get("enabled") or not items:
        return None
    python = cfg.base / conf["python"]
    script = (cfg.base / conf.get("access_script", "../routing/access.py")).resolve()
    if not python.exists() or not script.exists():
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="appart-access-") as tmp:
            fin, fout = Path(tmp) / "in.json", Path(tmp) / "out.json"
            fin.write_text(json.dumps({"walk_kmh": float(feat.get("walk_kmh", 4.8)), "bike_kmh": float(feat.get("bike_kmh", 15.0)),
                                       "items": [{k: it[k] for k in ("o", "walk", "bike")} for it in items]}))
            subprocess.run([str(python), str(script), "--json-in", str(fin), "--json-out", str(fout)], check=True, capture_output=True,
                           timeout=float(conf.get("access_timeout_seconds", 1800)), cwd=str(script.parent))
            rows = json.loads(fout.read_text())
        if not isinstance(rows, list) or len(rows) != len(items):
            raise ValueError("unexpected answer of the routing engine")
        return rows
    except Exception as e:  # never break a collect
        log.warning("walking times: routing engine failed (%s: %s), straight-line estimates used", type(e).__name__, str(e)[:200])
        return None


APPROX = ("commune_centroid", "city_level")


def loc_key(lat: float, lon: float, basis: str | None = None) -> str:
    """Cache key of a position. An approximate position (centre of a commune) is keyed apart: its access times are
    straight-line estimates, the walking graph from an arbitrary centre (a park, a private estate) being noise."""
    return f"{lat:.5f},{lon:.5f}" + ("~" if basis in APPROX else "")


def door_to_door(conn, cfg, locs: list[dict], force: bool = False, now: str = "", dest=None) -> list[dict | None]:
    """The feature of one transit destination (dict or id; the primary one when None) for each location of the
    features step (same order; None without position or without data). Reads `journey_cache2`, computes what is
    missing or was computed with another timetable / other parameters / another geo_rev of the destination."""
    out: list = [None] * len(locs)
    try:
        j = load(cfg, dest)
        if j is None:
            return out
        did = j.dest_id or "paris"
        conn.execute(CACHE_DDL)                    # a plain statement: never commits what the caller has pending
        versions = [v for v in (j.version, j.legacy_version) if v]
        keys = {i: loc_key(l["lat"], l["lon"], l.get("basis")) for i, l in enumerate(locs) if l.get("lat") is not None and l.get("lon") is not None}
        cached = {}
        if not force:
            want = sorted(set(keys.values()))
            for k in range(0, len(want), 400):
                part = want[k:k + 400]
                for key, data in conn.execute(f"SELECT loc_key, data FROM journey_cache2 WHERE destination_id=? AND version IN "
                                              f"({','.join('?' * len(versions))}) AND loc_key IN ({','.join('?' * len(part))})",
                                              [did, *versions, *part]):
                    cached[key] = json.loads(data)
        todo: dict = {}
        for i, key in keys.items():
            if key not in cached and key not in todo:
                todo[key] = (locs[i]["lat"], locs[i]["lon"])
        if todo:
            prep = {key: (lambda c: (c, j.routing_item(la, lo, c)))(j.candidates(la, lo)) for key, (la, lo) in todo.items()}
            order = list(todo)
            exact = [k for k in order if not k.endswith("~")]
            rows = _route([prep[k][1] for k in exact], cfg, cfg.features)
            routed = dict(zip(exact, rows)) if rows else {}
            fresh = []
            for key in order:
                la, lo = todo[key]
                cached[key] = j.compute(la, lo, routed.get(key), *prep[key])
                fresh.append((did, key, j.version, now, json.dumps(cached[key], ensure_ascii=False)))
            for k in range(0, len(fresh), 50):                                   # short transactions: live database
                conn.executemany("INSERT INTO journey_cache2(destination_id, loc_key, version, computed_at, data) VALUES (?,?,?,?,?) "
                                 "ON CONFLICT(destination_id, loc_key) DO UPDATE SET version=excluded.version, "
                                 "computed_at=excluded.computed_at, data=excluded.data", fresh[k:k + 50])
                conn.commit()
        for i, key in keys.items():
            d = cached.get(key)
            if d is not None:
                # a position that is the centre of a commune or a blurred point: computed anyway, and said
                out[i] = {**d, "approx": locs[i].get("basis") in APPROX, "loc_basis": locs[i].get("basis")}
    except Exception as e:  # noqa: BLE001  the features step must never fail because of this optional part
        log.warning("door-to-door journeys failed (%s: %s): feature left empty", type(e).__name__, str(e)[:300])
    return out


def purge_cache(conn, cfg, dest_id: str) -> int:
    """Rows of journey_cache2 of a destination that its current router would not serve (another timetable, other
    parameters, older geo_rev); every row of a destination that is no longer active."""
    j = load(cfg, dest_id)
    if j is None:
        if _dest_of(cfg, dest_id) is not None:
            return 0                                   # files missing: the version cannot be told, nothing is purged
        n = conn.execute("DELETE FROM journey_cache2 WHERE destination_id=?", (dest_id,)).rowcount
    else:
        keep = [v for v in (j.version, j.legacy_version) if v]
        n = conn.execute(f"DELETE FROM journey_cache2 WHERE destination_id=? AND version NOT IN ({','.join('?' * len(keep))})",
                         [dest_id, *keep]).rowcount
    conn.commit()
    return n
