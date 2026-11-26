"""Nearest stations per slot: RER A, Transilien J, best other heavy rail."""
from __future__ import annotations

from .geo import haversine_km, km_range

SLOTS = {"rer_a": "RER A", "transilien_j": "Transilien J"}
LIGHT_MODES = {"metro", "tram"}


def _served(station: dict) -> list[dict]:
    return [l for l in station.get("lines", []) if l.get("served_in_gtfs", True)]


def _minutes(station: dict, hub: str):
    """Best direct time of the station to a hub over all its lines, at the morning peak."""
    if station["name"] == hub:
        return {"minutes": 0, "line": None}
    best = None
    for l in _served(station):
        h = (l.get("direct_minutes_to_hubs") or {}).get(hub)
        if not h:
            continue
        m = h.get("minutes_am_peak") or h.get("minutes_typical")
        if m is not None and (best is None or m < best["minutes"]):
            best = {"minutes": m, "line": l["line"]}
    return best


def _candidates(stations: list[dict], slot: str) -> list[tuple[dict, dict]]:
    """(station, line entry) pairs eligible for a slot."""
    out = []
    for s in stations:
        lines = _served(s)
        if slot in SLOTS:
            line = next((l for l in lines if l["line"] == SLOTS[slot]), None)
        else:  # other heavy rail: the station's most frequent RER/Transilien/TER line that is neither A nor J
            others = [l for l in lines if l.get("mode") not in LIGHT_MODES and l["line"] not in SLOTS.values()]
            line = max(others, key=lambda l: l.get("trains_per_hour_to_paris_am_peak") or 0, default=None)
            if not s.get("heavy_rail"):
                line = None
        if line:
            out.append((s, line))
    return out


class StationFinder:
    def __init__(self, stations: list[dict], params: dict):
        self.params = params
        self.cands = {slot: _candidates(stations, slot) for slot in ("rer_a", "transilien_j", "other_heavy_rail")}

    def _minutes_of(self, km, detour_key, speed_key, d_detour, d_speed):
        if km is None:
            return None
        return round(km * float(self.params.get(detour_key, d_detour)) / float(self.params.get(speed_key, d_speed))
                     * 60.0, 1)

    def nearest(self, lat: float, lon: float, precision_m) -> dict:
        out = {}
        hubs = self.params.get("hubs") or []          # the region's [features] hubs (regions/<id>/region.toml)
        for slot, cands in self.cands.items():
            if not cands:
                out[slot] = None
                continue
            d, s, line = min(((haversine_km(lat, lon, s["lat"], s["lon"]), s, l) for s, l in cands),
                             key=lambda t: t[0])
            rng = km_range(d, precision_m)
            entry = {
                "station_id": s["id"], "station": s["name"], "line": line["line"],
                "station_lines": [l["line"] for l in _served(s)],
                "distance_km": rng["km"], "distance_km_min": rng["km_min"], "distance_km_max": rng["km_max"],
                "peak_trains_per_hour": line.get("trains_per_hour_to_paris_am_peak"),
                "offpeak_trains_per_hour": line.get("trains_per_hour_to_paris_off_peak"),
                "minutes_to": {h: _minutes(s, h) for h in hubs},
            }
            for mode, (dk, sk, dd, ds) in {"walk": ("walk_detour", "walk_kmh", 1.3, 4.8),
                                           "bike": ("bike_detour", "bike_kmh", 1.3, 15.0)}.items():
                entry[f"{mode}_min"] = self._minutes_of(rng["km"], dk, sk, dd, ds)
                entry[f"{mode}_min_min"] = self._minutes_of(rng["km_min"], dk, sk, dd, ds)
                entry[f"{mode}_min_max"] = self._minutes_of(rng["km_max"], dk, sk, dd, ds)
            out[slot] = entry
        return out
