"""Access to Paris by any line: station+line options around a listing and door-to-hub times.

Model (config [transit]):
  door-to-hub = access (walk, or bike when allowed) + average wait (30 / trains per hour towards the hub,
  capped) + direct ride; when the line does not reach the hub: ride to an intermediate hub, fixed transfer
  penalty, average wait and ride of the hub-to-hub link.
  The hub-to-hub links come from the same timetable data (lines of the hub stations); a pair without a
  direct link in the data uses the documented constants of [transit.hub_to_hub_fallback].
Limits: at most one transfer, and only at a hub; "peak" is the morning peak towards Paris.
"""
from __future__ import annotations

from .geo import haversine_km

PERIODS = {"peak": ("minutes_am_peak", "direct_trains_am_peak_per_hour", "trains_per_hour_to_paris_am_peak"),
           "offpeak": ("minutes_off_peak", "direct_trains_off_peak_per_hour", "trains_per_hour_to_paris_off_peak")}
FALLBACK_TPH = 12.0      # frequency assumed on a constant hub-to-hub link (inner Paris métro / RER)


class Transit:
    def __init__(self, stations: list[dict], conf: dict, feat_params: dict):
        self.conf = conf
        self.walk_kmh, self.walk_detour = float(feat_params.get("walk_kmh", 4.8)), float(feat_params.get("walk_detour", 1.3))
        self.bike_kmh, self.bike_detour = float(feat_params.get("bike_kmh", 15.0)), float(feat_params.get("bike_detour", 1.3))
        self.walk_max, self.bike_max = float(conf.get("walk_max_min", 25)), float(conf.get("bike_max_min", 15))
        self.walk_pref = float(conf.get("walk_preferred_under_min", 10))
        self.penalty = float(conf.get("transfer_penalty_min", 6))
        self.max_wait = float(conf.get("max_wait_min", 20))
        self.hubs = conf.get("hubs", {})
        self.weights = {h: float(c.get("weight", 0)) for h, c in self.hubs.items()}
        self.station_hub = {name: h for h, c in self.hubs.items() for name in c["stations"]}
        self.stations = [dict(s, lines=[l for l in s.get("lines", []) if l.get("served_in_gtfs", True)])
                         for s in stations]
        self.hub_links = self._hub_links()
        self.radius_km = max(self.walk_max * self.walk_kmh / self.walk_detour,
                             self.bike_max * self.bike_kmh / self.bike_detour) / 60.0

    # ---- timetable helpers ---------------------------------------------------
    def _wait(self, tph) -> float | None:
        if not tph or tph <= 0:
            return None
        return round(min(30.0 / tph, self.max_wait), 1)

    def _direct(self, line: dict, hub: str, period: str) -> dict | None:
        """Best direct ride of a line to a hub (any station of the hub group) in a period."""
        m_key, f_key, _ = PERIODS[period]
        best = None
        for key in self.hubs[hub]["keys"]:
            h = (line.get("direct_minutes_to_hubs") or {}).get(key)
            if not h:
                continue
            ride = h.get(m_key) if h.get(m_key) is not None else h.get("minutes_typical")
            wait = self._wait(h.get(f_key))
            if ride is None or wait is None:
                continue
            if best is None or ride + wait < best["ride"] + best["wait"]:
                best = {"ride": float(ride), "wait": wait, "to": key, "tph": h.get(f_key),
                        "arrives": self.hubs[hub].get("key_station", {}).get(key, self.hubs[hub]["stations"][0])}
        return best

    def _hub_links(self) -> dict:
        """{(departure station, to hub, period): {ride, wait, line, lines, source}} from the lines of each hub
        station. Lines of one station with nearly the same ride (within 1 min) add their frequencies
        (two lines on the same section between two hubs): the wait is that of the combined service."""
        links = {}
        for s in self.stations:
            src = self.station_hub.get(s["name"])
            if not src:
                continue
            for dst in self.hubs:
                if dst == src:
                    continue
                for period in PERIODS:
                    ds = [(d, line["line"]) for line in s["lines"] if (d := self._direct(line, dst, period))]
                    if not ds:
                        continue
                    fastest = min(d["ride"] for d, _ in ds)
                    group = [(d, n) for d, n in ds if d["ride"] <= fastest + 1]
                    tph = sum(d["tph"] or 0 for d, _ in group)
                    best = min(group, key=lambda x: x[0]["ride"] + x[0]["wait"])
                    links[(s["name"], dst, period)] = {
                        "ride": fastest, "wait": self._wait(tph), "line": best[1],
                        "lines": sorted({n for _, n in group}), "trains_per_hour": round(tph, 1),
                        "source": "timetable"}
        for pair, minutes in (self.conf.get("hub_to_hub_fallback") or {}).items():
            src, dst = pair.split(">")
            for period in PERIODS:
                if not any(self.station_hub.get(st) == src and to == dst and p == period for st, to, p in links):
                    links[(self.hubs[src]["stations"][0], dst, period)] = {
                        "ride": float(minutes), "wait": self._wait(FALLBACK_TPH), "line": None, "lines": [],
                        "trains_per_hour": FALLBACK_TPH, "source": "constant"}
        return links

    def _walk_between(self, a: str, b: str) -> float:
        if a == b:
            return 0.0
        w = self.conf.get("intra_hub_walk_min") or {}
        return float(w.get(f"{a}|{b}", w.get(f"{b}|{a}", 5)))

    def _transfer(self, via: str, arrives: str, hub: str, period: str) -> dict | None:
        """Cheapest change inside hub complex `via`, arriving at station `arrives`, towards `hub`."""
        best = None
        for board in self.hubs[via]["stations"]:
            link = self.hub_links.get((board, hub, period))
            if not link:
                continue
            walk = self._walk_between(arrives, board)
            total = self.penalty + walk + link["wait"] + link["ride"]
            if best is None or total < best["minutes"]:
                best = {"via": via, "from_station": arrives, "board_station": board, "penalty_min": self.penalty,
                        "walk_min": walk, "wait_min": link["wait"], "ride_min": link["ride"], "line": link["line"],
                        "lines": link["lines"], "source": link["source"], "minutes": round(total, 1)}
        return best

    # ---- access ---------------------------------------------------------------
    def _minutes(self, km, kmh, detour):
        return None if km is None else round(km * detour / kmh * 60.0, 1)

    def _access(self, d_km: float, precision_m) -> dict:
        r = None if precision_m is None else float(precision_m) / 1000.0
        lo, hi = (None, None) if r is None else (max(0.0, d_km - r), d_km + r)
        out = {"distance_km": round(d_km, 3)}
        for mode, kmh, det in (("walk", self.walk_kmh, self.walk_detour), ("bike", self.bike_kmh, self.bike_detour)):
            out[f"{mode}_min"] = self._minutes(d_km, kmh, det)
            out[f"{mode}_min_min"] = self._minutes(lo, kmh, det)
            out[f"{mode}_min_max"] = self._minutes(hi, kmh, det)
        return out

    def _leg(self, acc: dict, access_mode: str) -> tuple[str, float, float | None, float | None] | None:
        """(mode used, minutes, min, max) to reach a station with the allowed access, or None when out of reach."""
        walk_ok = acc["walk_min"] <= self.walk_max
        if access_mode == "walk" or (walk_ok and acc["walk_min"] <= self.walk_pref):
            return ("walk", acc["walk_min"], acc["walk_min_min"], acc["walk_min_max"]) if walk_ok else None
        if acc["bike_min"] <= self.bike_max:
            return "bike", acc["bike_min"], acc["bike_min_min"], acc["bike_min_max"]
        return ("walk", acc["walk_min"], acc["walk_min_min"], acc["walk_min_max"]) if walk_ok else None

    # ---- per listing ------------------------------------------------------------
    def _to_hub(self, station: dict, line: dict, hub: str, period: str) -> dict | None:
        """Wait + ride (+ transfer) from a station by a line to a hub, without the access leg."""
        if self.station_hub.get(station["name"]) == hub:
            return {"wait_min": 0.0, "ride_min": 0.0, "transfer": None, "minutes": 0.0}
        d = self._direct(line, hub, period)
        best = None
        if d:
            best = {"wait_min": d["wait"], "ride_min": d["ride"], "transfer": None, "minutes": d["wait"] + d["ride"]}
        for via in self.hubs:
            if via == hub:
                continue
            if self.station_hub.get(station["name"]) == via:
                first = {"wait": 0.0, "ride": 0.0, "arrives": station["name"]}
            else:
                first = self._direct(line, via, period)
            if not first:
                continue
            tr = self._transfer(via, first["arrives"], hub, period)
            if not tr:
                continue
            total = first["wait"] + first["ride"] + tr["minutes"]
            if best is None or total < best["minutes"]:
                best = {"wait_min": first["wait"], "ride_min": first["ride"], "minutes": total, "transfer": tr}
        return best

    def compute(self, lat: float, lon: float, precision_m) -> dict:
        near = []
        for s in self.stations:
            d = haversine_km(lat, lon, s["lat"], s["lon"])
            if d <= self.radius_km and s["lines"]:
                near.append((s, self._access(d, precision_m)))
        hubs_out: dict = {h: {"walk": {}, "bike": {}} for h in self.hubs}
        used = set()
        for hub in self.hubs:
            for access_mode in ("walk", "bike"):
                for period in PERIODS:
                    best = None
                    for s, acc in near:
                        leg = self._leg(acc, access_mode)
                        if not leg:
                            continue
                        for line in s["lines"]:
                            t = self._to_hub(s, line, hub, period)
                            if not t:
                                continue
                            total = leg[1] + t["minutes"]
                            if best is None or total < best["minutes"]:
                                rest = t["minutes"]
                                best = {"minutes": round(total, 1),
                                        "minutes_min": None if leg[2] is None else round(leg[2] + rest, 1),
                                        "minutes_max": None if leg[3] is None else round(leg[3] + rest, 1),
                                        "station_id": s["id"], "station": s["name"], "line": line["line"],
                                        "mode": line.get("mode"), "access_mode": leg[0], "access_min": leg[1],
                                        "wait_min": t["wait_min"], "ride_min": t["ride_min"],
                                        "transfer": t["transfer"]}
                    hubs_out[hub][access_mode][period] = best
                    if best:
                        used.add((best["station_id"], best["line"]))
        paris = {}
        for access_mode in ("walk", "bike"):
            paris[access_mode] = {}
            for period in PERIODS:
                paris[access_mode][f"paris_minutes_{period}"] = self._weighted(hubs_out, access_mode, period)
        return {"transit_options": self._options(near, used), "transit_hubs": hubs_out, "paris_minutes": paris,
                "transit_weights": self.weights}

    def _weighted(self, hubs_out, access_mode, period) -> dict:
        """Weighted average of the door-to-hub times; null when a weighted hub cannot be reached."""
        tot = {"minutes": 0.0, "minutes_min": 0.0, "minutes_max": 0.0}
        wsum = 0.0
        for hub, w in self.weights.items():
            if w <= 0:
                continue
            b = hubs_out[hub][access_mode][period]
            if b is None:
                return {"value": None, "min": None, "max": None}
            wsum += w
            for k in tot:
                tot[k] = None if tot[k] is None or b[k] is None else tot[k] + w * b[k]
        r = lambda v: None if v is None or wsum == 0 else round(v / wsum, 1)
        return {"value": r(tot["minutes"]), "min": r(tot["minutes_min"]), "max": r(tot["minutes_max"])}

    def _options(self, near, used) -> list[dict]:
        """Station+line options within reach, the ones used by a best route first, then by access time."""
        rows = []
        for s, acc in near:
            walk_ok, bike_ok = acc["walk_min"] <= self.walk_max, acc["bike_min"] <= self.bike_max
            if not (walk_ok or bike_ok):
                continue
            for line in s["lines"]:
                peak, off = line.get(PERIODS["peak"][2]), line.get(PERIODS["offpeak"][2])
                rows.append({
                    "station_id": s["id"], "station": s["name"], "line": line["line"], "mode": line.get("mode"),
                    "in_paris": bool(s.get("in_paris")), **acc, "walk_reachable": walk_ok, "bike_reachable": bike_ok,
                    "peak_trains_per_hour": peak, "offpeak_trains_per_hour": off,
                    "wait_peak_min": self._wait(peak), "wait_offpeak_min": self._wait(off),
                    "direct_hubs": [h for h in self.hubs if self._direct(line, h, "offpeak")
                                    or self.station_hub.get(s["name"]) == h],
                    "used_by_best_route": (s["id"], line["line"]) in used,
                })
        rows.sort(key=lambda o: (not o["used_by_best_route"], not o["direct_hubs"], o["distance_km"]))
        return rows[:int(self.conf.get("max_options", 8))]

    def hub_table(self) -> list[dict]:
        return [{"from_station": a, "from": self.station_hub.get(a), "to": b, "period": p, **v}
                for (a, b, p), v in sorted(self.hub_links.items())]
