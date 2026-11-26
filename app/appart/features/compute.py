"""Feature computation for listings. Output shape documented in SCHEMA.md ("features").

Source fields are never modified here; text-derived values live under "text" and every merged value
carries its origin ("source", "text" or null).
"""
from __future__ import annotations

import json
import logging
from math import cos, hypot, radians

from .. import deal
from ..communes import _in_ring
from ..config import Config
from ..db import WORKPLACE_KEYS, dest_from_door, dest_from_workplace, utcnow
from . import dedup, textrules
from .home import compute_home
from .commute import bike_time, drive_time, drive_times
from .context import QUARTIER_COMPONENTS, get_context
from .geo import haversine_km, km_range
from .stations import StationFinder, emphasis_lines
from .transit import Transit
from .journeys import door_to_door, transit_destinations

log = logging.getLogger("appart.features")


def _b(v):
    return None if v is None else bool(v)


def _merged(source_value, text_value) -> dict:
    """Source field first, text as fallback; both kept visible."""
    if source_value is not None:
        return {"value": source_value, "origin": "source"}
    if text_value is not None:
        return {"value": text_value, "origin": "text"}
    return {"value": None, "origin": None}


def destinations_of(cfg) -> list[dict]:
    """The active destinations whose features are computed (position order). A configuration without household
    (former config.toml, tests): `drive` at the former work place and `paris` of [journeys] target_parents."""
    h = getattr(cfg, "household", None)
    if h is not None:
        return [d for d in h.destinations if d.get("mode") in ("drive", "bike", "transit")]
    out = []
    try:
        w = cfg.workplace
        out.append({"id": "drive", "label": None, "mode": "drive", "lat": w["lat"], "lon": w["lon"], "geo_rev": 1,
                    "role": "score"})
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return out + transit_destinations(cfg)


def primary_id(cfg, mode: str) -> str | None:
    h = getattr(cfg, "household", None)
    if h is not None:
        d = h.primary(mode)
        return d["id"] if d else None
    return next((d["id"] for d in destinations_of(cfg) if d["mode"] == mode), None)


def location_of(cfg, l: dict) -> dict:
    if l.get("lat") is not None and l.get("lon") is not None:
        p = l.get("geo_precision_m")
        basis = "exact" if p == 0 else "blurred" if p is not None else "city_level"
        return {"lat": l["lat"], "lon": l["lon"], "precision_m": p, "basis": basis}
    c = cfg.commune_index.find(l.get("city"), l.get("postal_code"), l.get("insee"))
    if c:
        return {"lat": c["centroid_lat"], "lon": c["centroid_lon"], "precision_m": None,
                "basis": "commune_centroid"}
    return {"lat": None, "lon": None, "precision_m": None, "basis": "none"}


def dest_drive(loc: dict, dest: dict, row: dict | None, params: dict, mode: str = "drive") -> dict:
    """§6.2 drive / bike shape for one location. `row`: a row of commute.drive_times; the straight-line estimate when
    None. The routed answer is scaled to the edges of the blur disk (`minutes_min`, `minutes_max`)."""
    d = haversine_km(loc["lat"], loc["lon"], float(dest["lat"]), float(dest["lon"]))
    rng = km_range(d, loc["precision_m"])
    est = bike_time if mode == "bike" else drive_time
    row = row or est((loc["lat"], loc["lon"]), (float(dest["lat"]), float(dest["lon"])), params)

    def scaled(km):   # same engine answer, scaled to the edge of the blur disk
        if km is None:
            return None
        return round(row["minutes"] * km / d, 1) if d > 0 else row["minutes"]

    bike = mode == "bike"
    return {"minutes": row["minutes"], "minutes_min": scaled(rng["km_min"]), "minutes_max": scaled(rng["km_max"]),
            "method": row["method"], "free_flow_min": None if bike else row.get("free_flow_min"),
            "road_km": row.get("road_km"), "back_minutes": None if bike else row.get("back_minutes"),
            "snap_m": row.get("snap_m"), "distance_km": rng["km"], "distance_km_min": rng["km_min"],
            "distance_km_max": rng["km_max"]}


def workplace_of(dd: dict | None) -> dict | None:
    """features.data.workplace (former keys, §6.2) of the primary driving destination's §6.2 data."""
    if dd is None:
        return None
    return {old: dd.get(new) for old, new in WORKPLACE_KEYS}


class FeatureComputer:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.params = cfg.features
        self.finder = StationFinder(cfg.stations, self.params, emphasis_lines(cfg))
        self.transit = Transit(cfg.stations, cfg.raw.get("transit", {}), self.params)
        self.context = get_context(cfg)
        self.dests = destinations_of(cfg)
        pid = primary_id(cfg, "drive")
        self.work_dest = next((d for d in self.dests if d["id"] == pid), None)
        self.work = {"lat": float(self.work_dest["lat"]), "lon": float(self.work_dest["lon"])} if self.work_dest else None

    def location(self, l: dict) -> dict:
        return location_of(self.cfg, l)

    def workplace(self, loc: dict, drive: dict | None = None) -> dict | None:
        """The primary driving destination, former keys (§6.2). `drive`: a row of commute.drive_times for this
        location; the straight-line estimate when None. None without a driving destination."""
        if self.work is None:
            return None
        return workplace_of(dest_drive(loc, self.work, drive, self.params))

    def compute(self, l: dict, drive: dict | None = None, ai: dict | None = None) -> dict:
        """`ai`: the validated AI sheet of the listing when there is one (only `home` uses it)."""
        text = textrules.extract(l.get("title"), l.get("description"))
        loc = self.location(l)
        has_loc = loc["lat"] is not None
        src_parking = l.get("parking") if l.get("parking") in ("yes", "no") else None
        src_top = None
        if l.get("floor") is not None and l.get("floors_in_building") is not None:
            src_top = l["floor"] >= l["floors_in_building"] > 0
        src_expo = textrules.parse_directions(l.get("exposition"))
        rent, surface = l.get("rent_cc"), l.get("surface")
        if deal.of(l) == "buy":                        # a sale: the stated price (docs/ARCHITECTURE.md §10.1)
            amount = l.get("price")
            price = {"per_m2": round(amount / surface, 2) if amount and surface else None, "basis": "sale",
                     "flagged": False, "charges_known": None}
        else:
            basis = "rent_cc" if rent is not None else ("rent_hc" if l.get("rent_hc") is not None else None)
            amount = rent if rent is not None else l.get("rent_hc")
            price = {"per_m2": round(amount / surface, 2) if amount and surface else None, "basis": basis,
                     "flagged": basis != "rent_cc",        # True: not a rent with charges
                     "charges_known": _b(l.get("charges_known"))}
        cap_source = l.get("rent_capped_hint") or (
            f"category_{l['housing_category']}" if l.get("housing_category") in ("intermediaire", "social") else None)
        furn_text = text["furnished"]["value"]
        merged_bedrooms = _merged(l.get("bedrooms"), text["rooms"]["bedrooms"])
        merged_cellar = _merged(_b(l.get("cellar")), {"yes": True, "no": False}.get(text["cellar"]["value"]))
        return {
            # real monthly cost, layout facts, outdoor space (features/home.py)
            "home": compute_home(l, ai, self.cfg.raw, {"bedrooms": merged_bedrooms, "cellar": merged_cellar}),
            "location": loc,
            "stations": self.finder.nearest(loc["lat"], loc["lon"], loc["precision_m"]) if has_loc else None,
            "workplace": self.workplace(loc, drive) if has_loc else None,
            "text": text,
            "merged": {
                "parking": _merged(src_parking, text["parking"]["value"]),
                "cellar": merged_cellar,
                "rent_capped": _merged(cap_source, ", ".join(text["rent_cap"]["mentions"]) or None),
                "bedrooms": merged_bedrooms,
                "furnished_contradiction": bool(furn_text) and l.get("furnished") in (0, False),
                "rooms_contradiction": (text["rooms"]["rooms"] is not None and l.get("rooms") is not None
                                        and text["rooms"]["rooms"] != l["rooms"]),
            },
            "summer": {
                "air_conditioning": _merged(_b(l.get("air_conditioning")), text["cooling"]["value"]),
                "cooling_kind": text["cooling"]["kind"],
                "top_floor": _merged(src_top, text["top_floor"]["value"]),
                "dpe": l.get("dpe"),
                "year_built": l.get("year_built"),
                "through": _merged(None, text["through"]["value"]),
                "multi_exposure": text["through"]["multi_exposure"],
                "exposure": ({"value": l["exposition"], "directions": src_expo, "origin": "source"} if src_expo else
                             {"value": text["exposure"]["value"], "directions": text["exposure"]["directions"],
                              "origin": "text" if text["exposure"]["value"] else None}),
                "shutters": {"value": text["shutters"]["value"], "kinds": text["shutters"]["kinds"],
                             "origin": "text" if text["shutters"]["value"] is not None else None},
            },
            "price": price,
            # access to Paris by any line (see features/transit.py); null without any location
            **(self.transit.compute(loc["lat"], loc["lon"], loc["precision_m"]) if has_loc else
               {"transit_options": None, "transit_hubs": None, "paris_minutes": None, "transit_weights": None}),
            # False: the listing is so far from the workplace that stations it could use are missing from
            # stations.json (which stops at a fixed radius): its transit values are incomplete, not "no train"
            "transit_data_complete": self._transit_complete(loc) if has_loc else None,
            # safety, QPV context, shops, neighbourhood and town life (features/context.py)
            **self.context.compute(loc["lat"], loc["lon"], loc["precision_m"], l.get("insee")),
        }

    def _coverage_rings(self) -> list:
        """Rings [[lon, lat], ...] of the isochrone that stations.json was built around ([] if unavailable)."""
        if not hasattr(self, "_rings"):
            self._rings = []
            conf = self.cfg.raw.get("transit", {})
            try:
                doc = json.loads((self.cfg.base / conf["coverage_iso_file"]).read_text(encoding="utf-8"))
                geom = next(f["geometry"] for f in doc["features"]
                            if f["properties"].get("rush_min") == conf.get("coverage_iso_minutes", 45))
                polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
                self._rings = [ring for poly in polys for ring in poly]
                self._outer = [poly[0] for poly in polys]
            except (KeyError, OSError, StopIteration, ValueError):
                pass
        return self._rings

    def _km_to_zone(self, lat: float, lon: float) -> float:
        """0 inside the isochrone, else the distance to its outline (local flat approximation)."""
        rings = self._coverage_rings()
        if not rings:
            return float("inf")
        if any(_in_ring(lon, lat, r) for r in self._outer):
            return 0.0
        kx, ky = 111.32 * cos(radians(lat)), 110.57
        best = float("inf")
        for ring in rings:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                ax, ay, bx, by = (x1 - lon) * kx, (y1 - lat) * ky, (x2 - lon) * kx, (y2 - lat) * ky
                dx, dy = bx - ax, by - ay
                t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
                best = min(best, hypot(ax + t * dx, ay + t * dy))
        return best

    def _coverage(self) -> tuple[dict | None, float | None]:
        """(centre, radius km) of the disc that stations.json covers: its meta coverage_center / coverage_radius_km,
        else the former workplace_radius_km around the primary driving destination."""
        if not hasattr(self, "_cov"):
            try:
                meta = json.loads(self.cfg.path("stations").read_text(encoding="utf-8")).get("meta", {})
            except (OSError, ValueError, KeyError):
                meta = {}
            c = meta.get("coverage_center")
            centre = {"lat": float(c["lat"]), "lon": float(c["lon"])} if isinstance(c, dict) else self.work
            radius = meta.get("coverage_radius_km", meta.get("workplace_radius_km"))
            self._cov = (centre, radius)
        return self._cov

    def _transit_complete(self, loc: dict) -> bool:
        """True when every station within the listing's access radius is inside the area covered by
        stations.json: the disc around its centre, or the driving isochrone plus its buffer."""
        reach = self.transit.radius_km
        centre, radius = self._coverage()
        if radius is None or centre is None:
            return True
        d = haversine_km(loc["lat"], loc["lon"], centre["lat"], centre["lon"])
        if d + reach <= float(radius):
            return True
        buffer_km = float(self.cfg.raw.get("transit", {}).get("coverage_buffer_km", 0))
        return self._km_to_zone(loc["lat"], loc["lon"]) + reach <= buffer_km


LISTING_COLS = ("id, source, source_id, title, description, rent_cc, rent_hc, charges, charges_known, surface, rooms, "
                "bedrooms, city, postal_code, insee, lat, lon, geo_precision_m, floor, floors_in_building, parking, "
                "cellar, furnished, dpe, year_built, air_conditioning, exposition, reference, housing_category, "
                "rent_capped_hint, heating, balcony, terrace, property_type, raw_json, deal, price")


def ai_sheets(conn, ids=None) -> dict:
    """{listing id: validated AI sheet} of the valid enrichments ({} when the table does not exist yet)."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='enrichments'").fetchone():
        return {}
    q, params = "SELECT listing_id, data FROM enrichments WHERE status='ok' AND data IS NOT NULL", []
    if ids is not None:
        q += f" AND listing_id IN ({','.join('?' * len(ids))})"
        params = list(ids)
    return {r["listing_id"]: json.loads(r["data"]) for r in conn.execute(q, params)}


def refresh_home(conn, cfg: Config, listing_ids=None) -> int:
    """Recompute only `features.home` (real cost, layout facts, outdoor space) of the listings that
    already have features (all when None): what changes when an AI sheet is written or a coefficient of
    config.toml is tuned. No routing, no reference data; short transactions (live database)."""
    ids = None if listing_ids is None else sorted(set(listing_ids))
    if ids is not None and not ids:
        return 0
    where = "" if ids is None else f" WHERE l.id IN ({','.join('?' * len(ids))})"
    rows = conn.execute(f"SELECT l.*, f.data AS _features FROM listings l JOIN features f ON f.listing_id = l.id{where}",
                        ids or []).fetchall()
    sheets = ai_sheets(conn, ids)
    out = []
    for r in rows:
        l = dict(r)
        data = json.loads(l.pop("_features"))
        data["home"] = compute_home(l, sheets.get(l["id"]), cfg.raw, data.get("merged"))
        out.append((json.dumps(data, ensure_ascii=False), l["id"]))
    for k in range(0, len(out), 50):
        conn.executemany("UPDATE features SET data=? WHERE listing_id=?", out[k:k + 50])
        conn.commit()
    return len(out)


DEST_UPSERT = ("INSERT INTO features_dest(listing_id, destination_id, geo_rev, mode, computed_at, data) "
               "VALUES (?,?,?,?,?,?) ON CONFLICT(listing_id, destination_id) DO UPDATE SET geo_rev=excluded.geo_rev, "
               "mode=excluded.mode, computed_at=excluded.computed_at, data=excluded.data")


def dest_values(conn, cfg, dests: list[dict], locs: list[dict], now: str, force: bool = False) -> dict:
    """{destination id: {index of locs: §6.2 data}} for the located entries of `locs` (one engine call per
    destination; transit through the cache of journeys.py)."""
    located = [i for i, loc in enumerate(locs) if loc["lat"] is not None]
    pts = [(locs[i]["lat"], locs[i]["lon"]) for i in located]
    out: dict = {}
    for d in dests:
        if d["mode"] in ("drive", "bike"):
            if d.get("lat") is None or d.get("lon") is None:
                continue
            rows = drive_times(pts, cfg, d, d["mode"]) if pts else []
            out[d["id"]] = {i: dest_drive(locs[i], d, r, cfg.features, d["mode"]) for i, r in zip(located, rows)}
        elif d["mode"] == "transit":
            doors = door_to_door(conn, cfg, [locs[i] for i in located], force=force, now=now, dest=d) if pts else []
            out[d["id"]] = {i: dest_from_door(v) for i, v in zip(located, doors) if v is not None}
    return out


def _dest_rows(dests: list[dict], ids: list[int], values: dict, now: str) -> tuple[list, list]:
    """(upserts, deletions) of features_dest for listings `ids` (index i of `values` = ids[i])."""
    up, gone = [], []
    for d in dests:
        if d["id"] not in values:
            continue
        got = values[d["id"]]
        for i, lid in enumerate(ids):
            if got.get(i) is None:
                gone.append((lid, d["id"]))
            else:
                up.append((lid, d["id"], int(d.get("geo_rev") or 1), d["mode"], now, json.dumps(got[i], ensure_ascii=False)))
    return up, gone


def _write_dest(conn, up: list, gone: list) -> None:
    for k in range(0, len(up), 200):                       # short transactions: live database
        conn.executemany(DEST_UPSERT, up[k:k + 200])
        conn.commit()
    for k in range(0, len(gone), 200):
        conn.executemany("DELETE FROM features_dest WHERE listing_id=? AND destination_id=?", gone[k:k + 200])
        conn.commit()


def compute_dest(conn, cfg: Config, dest_id: str, listing_ids=None, batch: int = 200, force: bool = False) -> int:
    """features_dest of one destination (job `dest-features`), active listings first, by batches; and the former
    keys of features.data (`workplace`, `door_to_door`) when it is the primary one of its mode. An archived or
    unknown destination: its rows are deleted. Returns the number of listings written."""
    dest = next((d for d in destinations_of(cfg) if d["id"] == dest_id), None)
    if dest is None:
        conn.execute("DELETE FROM features_dest WHERE destination_id=?", (dest_id,))
        conn.commit()
        return 0
    q = (f"SELECT {LISTING_COLS} FROM listings WHERE id IN (SELECT listing_id FROM features)"
         + ("" if listing_ids is None else f" AND id IN ({','.join('?' * len(listing_ids))})")
         + " ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, id")
    rows = [dict(r) for r in conn.execute(q, list(listing_ids or []))]
    legacy_key = None
    if primary_id(cfg, dest["mode"]) == dest_id and dest["mode"] in ("drive", "transit"):
        legacy_key = "workplace" if dest["mode"] == "drive" else "door_to_door"
    n = 0
    for k in range(0, len(rows), batch):
        part = rows[k:k + batch]
        now = utcnow()
        locs = [location_of(cfg, r) for r in part]
        values = dest_values(conn, cfg, [dest], locs, now, force=force)
        ids = [r["id"] for r in part]
        _write_dest(conn, *_dest_rows([dest], ids, values, now))
        if legacy_key:
            got = values.get(dest_id, {})
            conn.execute("BEGIN IMMEDIATE")
            for i, lid in enumerate(ids):
                cur = conn.execute("SELECT data FROM features WHERE listing_id=?", (lid,)).fetchone()
                if not cur:
                    continue
                data = json.loads(cur[0])
                v = got.get(i)
                data[legacy_key] = workplace_of(v) if legacy_key == "workplace" else v
                conn.execute("UPDATE features SET data=? WHERE listing_id=?", (json.dumps(data, ensure_ascii=False), lid))
            conn.commit()
        n += len(part)
    return n


def refresh_journeys(conn, cfg: Config, force: bool = False) -> int:
    """Recompute only the door-to-door journeys (every transit destination: features_dest, and
    `features.door_to_door` for the primary one) of every listing that already has features. `force`: ignore the
    cache (new parameters are noticed without it: the cache is keyed by timetable, parameters and geo_rev).
    Short transactions (live database); nothing else of the features is touched."""
    rows = conn.execute(f"SELECT {LISTING_COLS} FROM listings WHERE id IN (SELECT listing_id FROM features)").fetchall()
    rows = [dict(r) for r in rows]
    locs = [location_of(cfg, r) for r in rows]
    now = utcnow()
    dests = [d for d in destinations_of(cfg) if d["mode"] == "transit"]
    values = dest_values(conn, cfg, dests, locs, now, force=force)
    _write_dest(conn, *_dest_rows(dests, [r["id"] for r in rows], values, now))
    doors = values.get(primary_id(cfg, "transit"), {})
    n = 0
    for k in range(0, len(rows), 50):
        part = [(i, rows[i]["id"]) for i in range(k, min(k + 50, len(rows)))]
        # read and write inside one short transaction: another writer (AI sheets -> `home`) is never overwritten
        conn.execute("BEGIN IMMEDIATE")
        for i, lid in part:
            cur = conn.execute("SELECT data FROM features WHERE listing_id=?", (lid,)).fetchone()
            if not cur:
                continue
            data = json.loads(cur[0])
            data["door_to_door"] = doors.get(i)
            conn.execute("UPDATE features SET data=? WHERE listing_id=?", (json.dumps(data, ensure_ascii=False), lid))
            n += 1
        conn.commit()
    return n


def compute_for(conn, cfg: Config, listing_ids=None) -> int:
    """(Re)compute the features of the given listings (all when None), then refresh duplicate groups."""
    fc = FeatureComputer(cfg)
    stored = conn.execute("SELECT value FROM meta WHERE key='vie_quartier_reference'").fetchone()
    fc.context.quartier_reference = json.loads(stored[0])["values"] if stored else None
    q = f"SELECT {LISTING_COLS} FROM listings"
    params: list = []
    if listing_ids is not None:
        ids = sorted(set(listing_ids))
        if not ids:
            regroup(conn, cfg)
            return 0
        q += f" WHERE id IN ({','.join('?' * len(ids))})"
        params = ids
    now = utcnow()
    n = 0
    rows = [dict(r) for r in conn.execute(q, params).fetchall()]
    # every destination: one call of the routing engine per destination for the whole batch; door-to-door public
    # transport (features/journeys.py) cached per destination and position, only new places are computed
    locs = [fc.location(r) for r in rows]
    values = dest_values(conn, cfg, fc.dests, locs, now)
    work = values.get(fc.work_dest["id"], {}) if fc.work_dest else {}
    doors = values.get(primary_id(cfg, "transit"), {})
    # everything is computed first; the writes then go in short transactions (live database)
    sheets = ai_sheets(conn, None if listing_ids is None else ids)
    datas = [(row["id"], fc.compute(row, None, sheets.get(row["id"]))) for row in rows]
    for i, (_, d) in enumerate(datas):
        # the former keys (§6.2): the primary driving and transit destinations, same values as features_dest
        d["workplace"] = workplace_of(work.get(i)) if d.get("workplace") is not None else None
        d["door_to_door"] = doors.get(i)
    if listing_ids is None and datas:
        # full recompute: the reference of vie_quartier is the stored listings themselves; it is kept in
        # `meta` so that listings touched by later collects are ranked against the same reference
        ref = {k: sorted(d["neighbourhood"]["within_10min"][k] for _, d in datas if d.get("neighbourhood"))
               for k in QUARTIER_COMPONENTS}
        fc.context.quartier_reference = ref
        for _, d in datas:
            if d.get("neighbourhood"):
                fc.context.rank_quartier(d["neighbourhood"])
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('vie_quartier_reference', ?)",
                     (json.dumps({"computed_at": now, "n": len(datas), "values": ref}),))
        conn.commit()
    out = [(i, json.dumps(d, ensure_ascii=False)) for i, d in datas]
    for k in range(0, len(out), 50):
        conn.executemany(
            "INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?,?,?,?) "
            "ON CONFLICT(listing_id) DO UPDATE SET computed_at=excluded.computed_at, "
            "rules_version=excluded.rules_version, data=excluded.data",
            [(i, now, textrules.RULES_VERSION, d) for i, d in out[k:k + 50]])
        conn.commit()
        n += len(out[k:k + 50])
    _write_dest(conn, *_dest_rows(fc.dests, [r["id"] for r in rows], values, now))
    regroup(conn, cfg)
    conn.commit()
    return n


def regroup(conn, cfg: Config) -> None:
    """Duplicate groups are global: recomputed over every listing each time (no network; the photo
    fingerprints are those already stored, see `photohash.hash_pending`)."""
    if not cfg.raw.get("dedup", {}).get("enabled", False):
        return                               # kill switch: the stored groups are left as they are
    dedup.regroup(conn, cfg.raw, utcnow())
