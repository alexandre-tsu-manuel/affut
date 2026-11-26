"""Public-transport routing to ONE destination from a GTFS timetable, offline (no service is ever called).

Three steps:
  build_timetable(gtfs_dir, ...)   GTFS text files of one service day -> Timetable (numpy arrays: connections sorted
                                   by departure, footpaths of transfers.txt, per stop x line frequencies)
  scan(tt, targets, allow_bus)     profile Connection Scan (Dibbelt, Pajor, Strasser, Wagner: "Connection Scan
                                   Algorithm", 2018, the all-to-one profile variant): for EVERY stop, the list of
                                   (be at the stop at, arrive at the destination at) pairs that no other pair beats,
                                   over the whole day window. One scan answers every departure time of every listing.
  Router(tt, profile)              earliest arrival from a set of (stop, access seconds) at a door departure time,
                                   and the legs of that journey.

Time conventions (seconds since midnight of the service day):
  - a pair (dep, arr) of a stop: being at the stop at `dep` is enough to arrive at `arr`;
  - a change costs `transfer_buffer` on top of the walk given by transfers.txt (0 for the same stop);
  - the first boarding has no buffer here: the caller adds its own margin to the access time.
Only earliest arrival is optimised (a tie keeps the rider seated: no useless change).
"""
from __future__ import annotations

import csv
import datetime
import json
from pathlib import Path

import numpy as np

INF = 10 ** 9
BUS = 3
RER = set("ABCDE")


def hms(s: str) -> int:
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


GENERIC_MODES = {0: "tram", 1: "metro", 2: "train", 3: "bus", 4: "ferry", 5: "tram", 6: "cable", 7: "funicular",
                 11: "bus", 12: "train"}
EXTENDED_MODES = {1: "train", 2: "bus", 3: "train", 4: "metro", 5: "metro", 6: "metro", 7: "bus", 8: "bus", 9: "tram",
                  10: "ferry", 12: "ferry", 13: "cable", 14: "funicular"}     # Google's extended route types, by hundred


def line_label(route_type: int, short: str, labels: str = "idfm") -> tuple[str, str]:
    """(mode, label) with the spelling of data/lines.geojson and stations.json for the rail lines. `labels`: the
    [[gtfs]] line_labels of the region: `idfm` (RER / Transilien / Métro names), `generic` (label = route_short_name;
    a bus keeps the "bus " prefix of the pages)."""
    if labels == "generic":
        mode = GENERIC_MODES.get(route_type) if route_type < 100 else EXTENDED_MODES.get(route_type // 100)
        mode = mode or "other"
        return mode, (f"bus {short}" if mode == "bus" else short)
    if route_type == 2:
        if short in RER:
            return "rer", f"RER {short}"
        return ("ter", "TER") if short == "TER" else ("transilien", f"Transilien {short}")
    if route_type == 1:
        return "metro", f"Métro {short.replace('B', 'bis') if short in ('3B', '7B') else short}"
    if route_type == 0:
        return "tram", short
    if route_type == BUS:
        return "bus", f"bus {short}"
    return "other", short


class Timetable:
    FIELDS = ("stop_id", "stop_name", "stop_lat", "stop_lon", "stop_parent", "route_id", "route_short", "route_type",
              "route_color", "route_text", "trip_route", "c_dep_stop", "c_arr_stop", "c_dep", "c_arr", "c_trip",
              "c_flags", "f_from", "f_to", "f_sec", "sr_stop", "sr_route", "sr_peak", "sr_off", "sr_first", "sr_last")

    def __init__(self, **kw):
        self.meta = kw.pop("meta", {})
        for k in self.FIELDS:
            setattr(self, k, kw[k])
        self.n_stops, self.n_conn = len(self.stop_id), len(self.c_dep)
        self.stop_index = {s: i for i, s in enumerate(self.stop_id.tolist())}
        self._served = None
        self._trip_pos = None

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, meta=np.array(json.dumps(self.meta)), **{k: getattr(self, k) for k in self.FIELDS})

    @classmethod
    def load(cls, path: Path) -> "Timetable":
        z = np.load(path, allow_pickle=False)
        return cls(meta=json.loads(str(z["meta"])), **{k: z[k] for k in cls.FIELDS})

    def is_bus(self) -> np.ndarray:
        """Per connection: carried by a bus line."""
        return self.route_type[self.trip_route[self.c_trip]] == BUS

    def served(self) -> dict:
        """{stop index: [row of the per stop x line statistics, ...]}."""
        if self._served is None:
            self._served = {}
            for row, s in enumerate(self.sr_stop.tolist()):
                self._served.setdefault(s, []).append(row)
        return self._served

    def headways(self, stop: int, route: int) -> dict:
        """Minutes between two departures of a line at a stop (peak, off-peak) and its first / last departure."""
        for row in self.served().get(stop, []):
            if int(self.sr_route[row]) == route:
                pk, of = self.meta["peak"], self.meta["offpeak"]
                hw = lambda n, w: None if n <= 0 else round((w[1] - w[0]) / 60.0 / n, 1)
                return {"headway_peak_min": hw(int(self.sr_peak[row]), pk), "headway_offpeak_min": hw(int(self.sr_off[row]), of),
                        "first_departure": fmt_time(int(self.sr_first[row])), "last_departure": fmt_time(int(self.sr_last[row]))}
        return {"headway_peak_min": None, "headway_offpeak_min": None, "first_departure": None, "last_departure": None}

    def trip_stops(self, enter: int, exit_: int) -> list[int]:
        """Stops of a trip from the departure of connection `enter` to the arrival of connection `exit_`."""
        if self._trip_pos is None:
            order = np.lexsort((self.c_dep, self.c_trip))
            self._trip_order = order
            pos = np.empty(self.n_conn, dtype=np.int64)
            pos[order] = np.arange(self.n_conn)
            self._trip_pos = pos
        a, b = int(self._trip_pos[enter]), int(self._trip_pos[exit_])
        idx = self._trip_order[a:b + 1]
        return [int(self.c_dep_stop[idx[0]])] + self.c_arr_stop[idx].tolist()


def fmt_time(sec: int | None) -> str | None:
    if sec is None or sec < 0 or sec >= INF:
        return None
    return f"{(sec // 3600) % 24:02d}:{sec % 3600 // 60:02d}"


def active_services(gtfs: Path, date: str) -> set:
    d = datetime.date(int(date[:4]), int(date[4:6]), int(date[6:]))
    day = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[d.weekday()]
    on = set()
    with open(gtfs / "calendar.txt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r[day] == "1" and r["start_date"] <= date <= r["end_date"]:
                on.add(r["service_id"])
    p = gtfs / "calendar_dates.txt"
    if p.exists():
        with open(p, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["date"] == date:
                    (on.add if r["exception_type"] == "1" else on.discard)(r["service_id"])
    return on


def build_timetable(gtfs_dir, date: str, bbox=None, window=(6 * 3600, 19 * 3600), peak=(7 * 3600, 9 * 3600),
                    offpeak=(10 * 3600, 16 * 3600)) -> Timetable:
    """Timetable of one service day. `bbox` (lon0, lat0, lon1, lat1) keeps the connections whose two stops are
    inside; `window` keeps the connections that leave in it (the per stop x line statistics cover the whole day)."""
    gtfs = Path(gtfs_dir)
    services = active_services(gtfs, date)
    stop_ids, names, lats, lons, parents, sidx = [], [], [], [], [], {}
    with open(gtfs / "stops.txt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("location_type") or "0") != "0" or not r["stop_lat"]:
                continue
            la, lo = float(r["stop_lat"]), float(r["stop_lon"])
            if bbox and not (bbox[0] <= lo <= bbox[2] and bbox[1] <= la <= bbox[3]):
                continue
            sidx[r["stop_id"]] = len(stop_ids)
            stop_ids.append(r["stop_id"]); names.append(r["stop_name"]); lats.append(la); lons.append(lo)
            parents.append(r.get("parent_station") or "")
    route_ids, shorts, types, colors, texts, ridx = [], [], [], [], [], {}
    with open(gtfs / "routes.txt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            ridx[r["route_id"]] = len(route_ids)
            route_ids.append(r["route_id"]); shorts.append(r["route_short_name"] or r["route_long_name"] or "?")
            types.append(int(r["route_type"])); colors.append("#" + (r.get("route_color") or "888888").lower())
            texts.append("#" + (r.get("route_text_color") or "ffffff").lower())
    trip_of, trip_route = {}, []
    with open(gtfs / "trips.txt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["service_id"] in services and r["route_id"] in ridx:
                trip_of[r["trip_id"]] = len(trip_route)
                trip_route.append(ridx[r["route_id"]])
    cds, cas, cd, ca, ct, cf = [], [], [], [], [], []
    stats: dict = {}
    with open(gtfs / "stop_times.txt", encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        head = next(rd)
        iT, iA, iD, iS, iQ = (head.index(k) for k in ("trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"))
        iP = head.index("pickup_type") if "pickup_type" in head else None
        iO = head.index("drop_off_type") if "drop_off_type" in head else None
        cur, rows = None, []

        def flush():
            if cur is None or len(rows) < 2:
                return
            t = trip_of.get(cur)
            if t is None:
                return
            rows.sort()
            route = trip_route[t]
            for (_, s1, _, d1, p1, _), (_, s2, a2, _, _, o2) in zip(rows, rows[1:]):
                if s1 < 0 or d1 is None:
                    continue
                if p1:
                    st = stats.get((s1, route))
                    if st is None:
                        st = stats[(s1, route)] = [0, 0, d1, d1]
                    if peak[0] <= d1 < peak[1]:
                        st[0] += 1
                    elif offpeak[0] <= d1 < offpeak[1]:
                        st[1] += 1
                    if d1 < st[2]:
                        st[2] = d1
                    if d1 > st[3]:
                        st[3] = d1
                if s2 < 0 or a2 is None or a2 < d1 or not (window[0] <= d1 < window[1]):
                    continue
                cds.append(s1); cas.append(s2); cd.append(d1); ca.append(a2); ct.append(t); cf.append((1 if p1 else 0) | (2 if o2 else 0))

        for r in rd:
            tid = r[iT]
            if tid != cur:
                flush()
                cur, rows = tid, []
            if tid not in trip_of:
                continue
            a, d = r[iA], r[iD]
            rows.append((int(r[iQ]), sidx.get(r[iS], -1), hms(a) if a else None, hms(d) if d else None,
                         iP is None or r[iP] != "1", iO is None or r[iO] != "1"))
        flush()
    order = np.argsort(np.array(cd, dtype=np.int32), kind="stable")
    arr = lambda v, t=np.int32: np.array(v, dtype=t)[order]
    ff, ft, fs = [], [], []
    p = gtfs / "transfers.txt"
    if p.exists():
        with open(p, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                a, b = sidx.get(r["from_stop_id"]), sidx.get(r["to_stop_id"])
                if a is None or b is None or a == b or r.get("transfer_type") == "3":
                    continue
                ff.append(a); ft.append(b); fs.append(int(float(r.get("min_transfer_time") or 0)))
    keys = sorted(stats)
    meta = {"service_date": date, "window": list(window), "peak": list(peak), "offpeak": list(offpeak),
            "bbox": list(bbox) if bbox else None, "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "gtfs_dir": str(gtfs), "connections": len(cd), "trips": len(trip_route)}
    return Timetable(
        meta=meta, stop_id=np.array(stop_ids), stop_name=np.array(names), stop_lat=np.array(lats), stop_lon=np.array(lons),
        stop_parent=np.array(parents), route_id=np.array(route_ids), route_short=np.array(shorts),
        route_type=np.array(types, dtype=np.int16), route_color=np.array(colors), route_text=np.array(texts),
        trip_route=np.array(trip_route, dtype=np.int32), c_dep_stop=arr(cds), c_arr_stop=arr(cas), c_dep=arr(cd), c_arr=arr(ca),
        c_trip=arr(ct), c_flags=arr(cf, np.int8), f_from=np.array(ff, dtype=np.int32), f_to=np.array(ft, dtype=np.int32),
        f_sec=np.array(fs, dtype=np.int32), sr_stop=np.array([k[0] for k in keys], dtype=np.int32),
        sr_route=np.array([k[1] for k in keys], dtype=np.int32), sr_peak=np.array([stats[k][0] for k in keys], dtype=np.int32),
        sr_off=np.array([stats[k][1] for k in keys], dtype=np.int32), sr_first=np.array([stats[k][2] for k in keys], dtype=np.int32),
        sr_last=np.array([stats[k][3] for k in keys], dtype=np.int32))


class Profile:
    """Per stop, the pairs (dep, arr) sorted by DECREASING dep (and arr), with the connection boarded (`enter`)
    and the connection left (`exit`) of the first ride. Stored flat: pairs of stop s are off[s]:off[s+1]."""

    def __init__(self, off, dep, arr, enter, exit_, target_sec, buffer):
        self.off, self.dep, self.arr, self.enter, self.exit = off, dep, arr, enter, exit_
        self.target_sec, self.buffer = target_sec, int(buffer)
        self._lists = {}

    def arrays(self) -> dict:
        return {"off": self.off, "dep": self.dep, "arr": self.arr, "enter": self.enter, "exit": self.exit,
                "target_sec": self.target_sec, "buffer": np.array(self.buffer)}

    @classmethod
    def from_arrays(cls, z, prefix="") -> "Profile":
        g = lambda k: z[prefix + k]
        return cls(g("off"), g("dep"), g("arr"), g("enter"), g("exit"), g("target_sec"), int(g("buffer")))

    def pairs(self, stop: int):
        """(deps ascending, arrs, enters, exits) of a stop as numpy views (reversed storage order)."""
        hit = self._lists.get(stop)
        if hit is None:
            a, b = int(self.off[stop]), int(self.off[stop + 1])
            hit = self._lists[stop] = (self.dep[a:b][::-1], self.arr[a:b][::-1], self.enter[a:b][::-1], self.exit[a:b][::-1])
        return hit

    def lookup(self, stop: int, t: int):
        """First pair of the stop usable at time t: (dep, arr, enter, exit) or None."""
        deps, arrs, ins, outs = self.pairs(stop)
        i = int(np.searchsorted(deps, t, side="left"))
        if i >= len(deps):
            return None
        return int(deps[i]), int(arrs[i]), int(ins[i]), int(outs[i])


def scan(tt: Timetable, targets: dict, allow_bus: bool = True, transfer_buffer: int = 120) -> Profile:
    """All-to-one profile scan. `targets`: {stop index: seconds from that stop to the destination}."""
    n = tt.n_stops
    keep = np.ones(tt.n_conn, dtype=bool) if allow_bus else ~tt.is_bus()
    ids = np.nonzero(keep)[0]
    dep_stop, arr_stop = tt.c_dep_stop[ids].tolist(), tt.c_arr_stop[ids].tolist()
    dep, arr, trip, flags = tt.c_dep[ids].tolist(), tt.c_arr[ids].tolist(), tt.c_trip[ids].tolist(), tt.c_flags[ids].tolist()
    cid = ids.tolist()
    foot_in: list = [None] * n                    # footpaths INTO a stop: [(from stop, seconds), ...]
    for a, b, s in zip(tt.f_from.tolist(), tt.f_to.tolist(), tt.f_sec.tolist()):
        if foot_in[b] is None:
            foot_in[b] = []
        foot_in[b].append((a, s))
    D = [INF] * n
    for s, sec in targets.items():
        D[s] = int(sec)
    T, TX = [INF] * len(tt.trip_route), [-1] * len(tt.trip_route)
    P_dep: list = [None] * n
    P_arr: list = [None] * n
    P_in: list = [None] * n
    P_out: list = [None] * n
    buf = int(transfer_buffer)

    def insert(p, d, a, ci, ce):
        deps = P_dep[p]
        if deps is None:
            P_dep[p], P_arr[p], P_in[p], P_out[p] = [d], [a], [ci], [ce]
            return
        arrs = P_arr[p]
        i = len(deps) - 1
        if deps[i] > d:                              # the usual case: earlier than everything known
            if arrs[i] <= a:
                return
            deps.append(d); arrs.append(a); P_in[p].append(ci); P_out[p].append(ce)
            return
        while i >= 0 and deps[i] < d:
            i -= 1
        if i >= 0 and arrs[i] <= a:                  # a later (or same) departure arrives no later
            return
        ins, outs = P_in[p], P_out[p]
        if i >= 0 and deps[i] == d:
            del deps[i], arrs[i], ins[i], outs[i]
            i -= 1
        j = i + 1
        while j < len(deps) and arrs[j] >= a:        # earlier departures that arrive no earlier: beaten
            del deps[j], arrs[j], ins[j], outs[j]
        deps.insert(j, d); arrs.insert(j, a); ins.insert(j, ci); outs.insert(j, ce)

    for k in range(len(dep) - 1, -1, -1):
        t = trip[k]
        best, ex = T[t], TX[t]
        fl = flags[k]
        if fl & 2:
            s2, ta = arr_stop[k], arr[k]
            d = D[s2]
            if d < INF and ta + d < best:
                best, ex = ta + d, cid[k]
            deps = P_dep[s2]
            if deps is not None:
                q = ta + buf
                i = len(deps) - 1
                if deps[0] >= q:
                    while deps[i] < q:
                        i -= 1
                    a3 = P_arr[s2][i]
                    if a3 < best:
                        best, ex = a3, cid[k]
        if best >= INF:
            continue
        T[t], TX[t] = best, ex
        if fl & 1:
            s1, td, c = dep_stop[k], dep[k], cid[k]
            insert(s1, td, best, c, ex)
            fi = foot_in[s1]
            if fi:
                for p, sec in fi:
                    insert(p, td - sec, best, c, ex)
    off = np.zeros(n + 1, dtype=np.int64)
    for s in range(n):
        off[s + 1] = off[s] + (len(P_dep[s]) if P_dep[s] else 0)
    flat = lambda P: np.fromiter((v for lst in P if lst for v in lst), dtype=np.int32, count=int(off[-1]))
    tsec = np.full(n, INF, dtype=np.int32)
    for s, sec in targets.items():
        tsec[s] = int(sec)
    return Profile(off, flat(P_dep), flat(P_arr), flat(P_in), flat(P_out), tsec, buf)


class Router:
    def __init__(self, tt: Timetable, profile: Profile):
        self.tt, self.p = tt, profile

    def best(self, access: list[tuple[int, int]], t: int):
        """Earliest arrival leaving the door at t. access: [(stop, seconds to be ready there), ...].
        Returns (arrival, latest door departure with the same journey, stop, access seconds, enter, exit) or None."""
        out = None
        for stop, sec in access:
            hit = self.p.lookup(stop, t + sec)
            if hit and (out is None or hit[1] < out[0] or (hit[1] == out[0] and hit[0] - sec > out[1])):
                out = (hit[1], hit[0] - sec, stop, sec, hit[2], hit[3])
        return out

    def legs(self, stop: int, enter: int, exit_: int, arrival: int) -> list[dict]:
        """Rides and changes of the journey that starts at `stop` with the pair (enter, exit) and arrives at `arrival`.
        ride:   {"kind": "ride", route, trip, from_stop, to_stop, dep, arr, stops: [stop, ...]}
        change: {"kind": "walk", from_stop, to_stop, sec} (a walk between two stops, transfers.txt)"""
        tt, out, here = self.tt, [], stop
        for _ in range(12):
            board = int(tt.c_dep_stop[enter])
            if board != here:
                out.append({"kind": "walk", "from_stop": here, "to_stop": board, "sec": self._foot(here, board)})
            x, ta = int(tt.c_arr_stop[exit_]), int(tt.c_arr[exit_])
            out.append({"kind": "ride", "route": int(tt.trip_route[tt.c_trip[enter]]), "trip": int(tt.c_trip[enter]), "from_stop": board,
                        "to_stop": x, "dep": int(tt.c_dep[enter]), "arr": ta, "stops": tt.trip_stops(enter, exit_)})
            d = int(self.p.target_sec[x])
            if d < INF and ta + d <= arrival:
                if d:
                    out.append({"kind": "walk", "from_stop": x, "to_stop": None, "sec": d})
                return out
            nxt = self.p.lookup(x, ta + self.p.buffer)
            if not nxt or nxt[1] > arrival:
                raise RuntimeError("journey cannot be rebuilt from the profile")
            here, enter, exit_ = x, nxt[2], nxt[3]
        raise RuntimeError("journey with more than 12 rides")

    def _foot(self, a: int, b: int) -> int:
        m = (self.tt.f_from == a) & (self.tt.f_to == b)
        return int(self.tt.f_sec[m].min()) if m.any() else 0
