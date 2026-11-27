"""Safety, shop proximity and neighbourhood / town life of a listing: inputs for the dashboard's sub-scores.

Reference files (read-only, data; fields and limits in safety_sources.md and
poi_sources.md): securite_communes.json, qpv.geojson, poi.geojson, poi_commerces.geojson,
espaces_verts.geojson, rues_pietonnes.geojson, berges.geojson, villes_cadre_de_vie.json.

Everything is straight-line: walking minutes = distance x 1.3 at 4.8 km/h ("method": "estimate").
Counts are taken at the stated position; distances carry a min/max range for blurred positions.
"""
from __future__ import annotations

import bisect
import json
import logging
from math import cos, radians
from pathlib import Path

from .geo import haversine_km, km_range, km_to_line, km_to_polygon

log = logging.getLogger("appart.context")

BAND_LABELS = {1: "parmi les plus calmes de la zone", 2: "plutôt calme pour la zone", 3: "dans la moyenne de la zone",
               4: "plutôt exposée pour la zone", 5: "parmi les plus exposées de la zone"}
# the same words in English, for the page (stored data keeps the French; web/dash/adapter.py translates by band)
BAND_LABELS_EN = {1: "among the calmest in the area", 2: "rather calm for the area", 3: "about average for the area",
                  4: "rather exposed for the area", 5: "among the most exposed in the area"}
SAFETY_NOTE = "faits enregistrés par la police et la gendarmerie dans la commune, moyenne 2023-2025; aucune donnée sous la commune"
SAFETY_NOTE_EN = "facts recorded by the police and gendarmerie in the commune, 2023-2025 average; no data below commune level"
SAFETY_RATES = ("violences_sexuelles", "violences_physiques_hors_famille", "vols_violents_sans_arme", "vols_avec_armes")
CULTURE = ("cinema", "theatre", "bibliotheque", "centre_culturel", "musee")
# components of vie_quartier: counts (or metres, or 0/1) within 10 walking minutes
QUARTIER_COMPONENTS = ("bakeries", "restaurants_cafes_bars", "shops", "cultural_venues", "parks_gardens",
                       "sports_facilities", "pedestrian_streets_m", "market", "riverside_path")
# components of vie_commune: commune indicators of villes_cadre_de_vie.json
COMMUNE_COMPONENTS = ("restaurants_cafes_bars_pour_1000", "boulangeries_pour_1000", "lieux_culturels_pour_1000",
                      "part_vert_ou_eau", "centre_commerces_300m", "equipements_presents")
PRESENCE = ("a_marche", "a_cinema", "a_piscine", "a_bibliotheque", "a_theatre", "bord_eau")
CELL = 0.01          # grid cell in degrees (about 1.1 km x 0.7 km)


def pct_rank(sorted_values: list, v) -> float | None:
    """Percentile rank 0..1 of v in a sorted reference: (values below + half of the ties) / n."""
    if v is None or not sorted_values:
        return None
    lo, hi = bisect.bisect_left(sorted_values, v), bisect.bisect_right(sorted_values, v)
    return round((lo + (hi - lo) / 2) / len(sorted_values), 3)


class Grid:
    """Points indexed on a lat/lon grid for radius queries."""

    def __init__(self):
        self.cells: dict[tuple[int, int], list] = {}

    def add(self, lat: float, lon: float, item) -> None:
        self.cells.setdefault((int(lat / CELL), int(lon / CELL)), []).append((lat, lon, item))

    def within(self, lat: float, lon: float, km: float) -> list[tuple[float, object]]:
        dy = int(km / 111.0 / CELL) + 1
        dx = int(km / (111.0 * cos(radians(lat))) / CELL) + 1
        cy, cx = int(lat / CELL), int(lon / CELL)
        out = []
        for y in range(cy - dy, cy + dy + 1):
            for x in range(cx - dx, cx + dx + 1):
                for plat, plon, item in self.cells.get((y, x), ()):
                    d = haversine_km(lat, lon, plat, plon)
                    if d <= km:
                        out.append((d, item))
        return out

    def nearest(self, lat: float, lon: float, max_km: float = 8.0):
        km = 0.8
        while km <= max_km:
            found = self.within(lat, lon, km)
            if found:
                return min(found, key=lambda t: t[0])
            km *= 2
        return None


def _bbox(coords) -> list:
    xs = [p[0] for p in coords]
    ys = [p[1] for p in coords]
    return [min(xs), min(ys), max(xs), max(ys)]


class Context:
    def __init__(self, cfg, directory: Path | None = None):
        conf = cfg.raw.get("context", {})
        self.dir = Path(directory) if directory else (cfg.base / conf.get("dir", "../data")).resolve()
        f = cfg.features
        self.detour, self.kmh = float(f.get("walk_detour", 1.3)), float(f.get("walk_kmh", 4.8))
        self.qpv_near_km = float(conf.get("qpv_near_m", 300)) / 1000.0
        self.dedup_km = float(conf.get("pharmacy_dedup_m", 250)) / 1000.0
        self.bpe_super_km = float(conf.get("supermarket_bpe_dedup_m", 200)) / 1000.0
        self.near_min, self.close_min = float(conf.get("near_walk_min", 10)), float(conf.get("close_walk_min", 5))
        self.near_km = self.near_min / 60.0 * self.kmh / self.detour
        self.close_km = self.close_min / 60.0 * self.kmh / self.detour
        self.scope = {c["insee"] for c in cfg.communes}
        self.quartier_reference: dict[str, list] | None = None      # set by compute_for (see there)
        self._load_safety()
        self._load_points()
        self._load_shapes()
        self._load_towns()

    def _json(self, name: str):
        p = self.dir / name
        if not p.exists():
            log.warning("reference file missing: %s", p)
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    # ---- loading ----------------------------------------------------------------
    def _load_safety(self) -> None:
        doc = self._json("securite_communes.json") or {}
        self.safety = doc.get("communes", {})
        self.cuts = {}
        for name in ("violence_personnes", "atteintes_biens"):
            # quintile limits of the index among the RELIABLE communes of the scope
            vals = sorted(c["composites"][name]["indice"] for i, c in self.safety.items()
                          if i in self.scope and c.get("composites", {}).get(name, {}).get("fiable")
                          and c["composites"][name].get("indice") is not None)
            self.cuts[name] = [vals[int(len(vals) * q / 5)] for q in (1, 2, 3, 4)] if len(vals) >= 5 else []

    def band(self, name: str, index) -> int | None:
        cuts = self.cuts.get(name)
        if index is None or not cuts:
            return None
        return 1 + sum(index >= c for c in cuts)

    def _load_points(self) -> None:
        self.grids = {k: Grid() for k in ("supermarket", "superette", "organic", "pharmacy", "bakery",
                                          "restaurants_cafes_bars", "fast_food", "market", "culture", "sport",
                                          "pool", "pitch", "shop")}
        doc = self._json("poi.geojson") or {"features": []}
        osm_pharm, bpe_pharm = [], []
        for ft in doc["features"]:
            p = ft["properties"]
            lon, lat = ft["geometry"]["coordinates"][:2]
            cat, sub = p.get("cat"), p.get("sub")
            item = {"name": p.get("name") or p.get("brand"), "class": sub or cat, "cat": cat}
            if cat == "supermarche":
                if sub in ("hypermarche", "supermarche"):
                    self.grids["supermarket"].add(lat, lon, dict(item, source="osm"))
                elif sub == "proximite":
                    self.grids["superette"].add(lat, lon, dict(item, **{"class": "supermarché de proximité"}))
            elif cat == "superette_epicerie":
                self.grids["superette"].add(lat, lon, dict(item, **{"class": "supérette / épicerie"}))
            elif cat == "bio":
                self.grids["organic"].add(lat, lon, item)
            elif cat == "pharmacie":
                (bpe_pharm if p.get("src") == "bpe" else osm_pharm).append((lat, lon, dict(item, source=p.get("src", "osm"))))
            elif cat == "boulangerie":
                self.grids["bakery"].add(lat, lon, item)
            elif cat in ("restaurant", "cafe", "bar"):
                self.grids["restaurants_cafes_bars"].add(lat, lon, item)
            elif cat == "restauration_rapide":
                self.grids["fast_food"].add(lat, lon, item)
            elif cat == "marche":
                self.grids["market"].add(lat, lon, item)
            elif cat in CULTURE:
                self.grids["culture"].add(lat, lon, item)
            elif cat == "sport":
                self.grids["sport"].add(lat, lon, item)
            elif cat == "piscine":
                self.grids["pool"].add(lat, lon, item)
            elif cat == "terrain_sport":
                self.grids["pitch"].add(lat, lon, item)
        for lat, lon, item in osm_pharm:
            self.grids["pharmacy"].add(lat, lon, item)
        self.pharmacies_dropped = 0
        for lat, lon, item in bpe_pharm:      # BPE-only pharmacy near an OSM one: the same shop geocoded twice
            if self.grids["pharmacy"].within(lat, lon, self.dedup_km):
                self.pharmacies_dropped += 1
                continue
            self.grids["pharmacy"].add(lat, lon, item)
        # Second source for supermarkets (OSM misses some): BPE hyper/supermarkets with no OSM food shop
        # (supermarket of any class, convenience store, organic shop) within the dedup radius. BPE names are
        # company names and a few entries are unrelated companies: lower confidence, flagged for checking.
        self.supermarkets_bpe_added = 0
        food = Grid()
        for ft in doc["features"]:
            if ft["properties"].get("cat") in ("supermarche", "superette_epicerie", "bio"):
                lon, lat = ft["geometry"]["coordinates"][:2]
                food.add(lat, lon, None)
        self.grids["supermarket_bpe"] = Grid()
        for ft in (self._json("poi_bpe.geojson") or {"features": []})["features"]:
            p = ft["properties"]
            if p.get("cat") != "supermarche" or p.get("sub") not in ("supermarche", "hypermarche"):
                continue
            lon, lat = ft["geometry"]["coordinates"][:2]
            if food.within(lat, lon, self.bpe_super_km) or self.grids["supermarket_bpe"].within(lat, lon, 0.05):
                continue
            self.grids["supermarket_bpe"].add(lat, lon, {"name": p.get("name"), "class": p.get("sub"),
                                                         "cat": "supermarche", "source": "bpe"})
            self.supermarkets_bpe_added += 1
        for ft in (self._json("poi_commerces.geojson") or {"features": []})["features"]:
            lon, lat = ft["geometry"]["coordinates"][:2]
            self.grids["shop"].add(lat, lon, None)

    def _load_shapes(self) -> None:
        self.qpv = []
        for ft in (self._json("qpv.geojson") or {"features": []})["features"]:
            g = ft["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            for rings in polys:
                self.qpv.append((_bbox(rings[0]), rings, ft["properties"]))
        self.parks = []
        for ft in (self._json("espaces_verts.geojson") or {"features": []})["features"]:
            if ft["properties"].get("cat") not in ("parc", "jardin"):
                continue
            g = ft["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            for rings in polys:
                self.parks.append((_bbox(rings[0]), rings, ft["properties"]))
        self.lines = {}
        for key, name in (("pedestrian", "rues_pietonnes.geojson"), ("riverside", "berges.geojson")):
            grid = Grid()
            for ft in (self._json(name) or {"features": []})["features"]:
                g = ft["geometry"]
                for line in ([g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]):
                    mid = line[len(line) // 2]
                    grid.add(mid[1], mid[0], (line, ft["properties"].get("length_m") or 0))
            self.lines[key] = grid

    def _load_towns(self) -> None:
        self.towns = (self._json("villes_cadre_de_vie.json") or {}).get("communes", {})
        self.town_values, ref = {}, {k: [] for k in COMMUNE_COMPONENTS}
        for insee, t in self.towns.items():
            v = {k: t.get(k) for k in COMMUNE_COMPONENTS[:4]}
            v["centre_commerces_300m"] = (t.get("centre") or {}).get("commerces_300m", 0)
            v["equipements_presents"] = sum(1 for k in PRESENCE if t.get(k))
            self.town_values[insee] = v
            if insee in self.scope:
                for k, x in v.items():
                    if x is not None:
                        ref[k].append(x)
        self.town_ref = {k: sorted(x) for k, x in ref.items()}

    # ---- helpers -----------------------------------------------------------------
    def _walk(self, km):
        return None if km is None else round(km * self.detour / self.kmh * 60.0, 1)

    def _dist(self, d_km: float, precision_m) -> dict:
        r = km_range(d_km, precision_m)
        return {"distance_km": r["km"], "distance_km_min": r["km_min"], "distance_km_max": r["km_max"],
                "walk_min": self._walk(r["km"]), "walk_min_min": self._walk(r["km_min"]),
                "walk_min_max": self._walk(r["km_max"]), "method": "estimate"}

    def _nearest(self, grid: str, lat, lon, precision_m) -> dict | None:
        hit = self.grids[grid].nearest(lat, lon)
        if not hit:
            return None
        d, item = hit
        return {"name": item.get("name"), "class": item.get("class"),
                **({"source": item["source"]} if "source" in item else {}), **self._dist(d, precision_m)}

    def _near_shapes(self, shapes, lat, lon, km):
        pad_y, pad_x = km / 110.57, km / (111.32 * cos(radians(lat)))
        for bbox, rings, props in shapes:
            if bbox[0] - pad_x <= lon <= bbox[2] + pad_x and bbox[1] - pad_y <= lat <= bbox[3] + pad_y:
                d = km_to_polygon(lat, lon, rings)
                if d <= km:
                    yield d, props

    # ---- the four blocks -----------------------------------------------------------
    def safety_of(self, insee: str | None) -> dict | None:
        c = self.safety.get(insee or "")
        if not c:
            return None
        out = {"insee": insee, "commune": c.get("nom"), "composites": {}, "rates": {},
               "note": SAFETY_NOTE}
        for name in ("violence_personnes", "atteintes_biens"):
            k = c.get("composites", {}).get(name) or {}
            band = self.band(name, k.get("indice"))
            out["composites"][name] = {
                "index": k.get("indice"),                   # ratio to the Île-de-France average, 1.0 = average
                "reliable": bool(k.get("fiable")), "estimated_weight": k.get("poids_estime"),
                "band": band, "band_label": BAND_LABELS.get(band),
                "percentile_among_reliable": k.get("percentile_parmi_fiables")}
        for name in SAFETY_RATES:
            i = c.get("indicateurs", {}).get(name) or {}
            published = i.get("taux_moy3")
            out["rates"][name] = {
                "rate_3y": published if published is not None else i.get("taux_moy3_estime"),
                "estimated": published is None,            # True: departmental average of unpublished communes
                "ratio_idf": i.get("ratio_idf_moy3") if published is not None else i.get("ratio_idf_moy3_estime"),
                "percentile_scope": i.get("percentile") if published is not None else None}
        return out

    def qpv_of(self, lat, lon, precision_m) -> dict:
        """Neutral context: position relative to the QPV perimeters (a socio-economic zoning, not a crime measure)."""
        if precision_m is None:
            return {"value": "unknown", "nearest": None, "distance_m": None, "distance_m_min": None,
                    "distance_m_max": None}
        r = float(precision_m) / 1000.0
        best = min(self._near_shapes(self.qpv, lat, lon, self.qpv_near_km + r + 1.0), key=lambda t: t[0], default=None)
        if best is None:
            return {"value": "no", "nearest": None, "distance_m": None, "distance_m_min": None, "distance_m_max": None}
        d, props = best
        lo, hi = max(0.0, d - r), d + r
        if d == 0:
            # inside: the blur disk leaves the perimeter only if it is larger than the depth of the point
            rings = next(rg for _, rg, p in self.qpv if p is props)
            depth = min(km_to_line(lat, lon, ring) for ring in rings)
            hi = max(0.0, r - depth)

        def cls(x):
            return "inside" if x == 0 else "near" if x <= self.qpv_near_km else "no"

        value = cls(d) if cls(lo) == cls(hi) else "possibly"
        return {"value": value, "nearest": {"code": props.get("code_qp"), "name": props.get("nom")},
                "distance_m": round(d * 1000), "distance_m_min": round(lo * 1000), "distance_m_max": round(hi * 1000)}

    def shops_of(self, lat, lon, precision_m) -> dict:
        osm = self._nearest("supermarket", lat, lon, precision_m)
        bpe = self._nearest("supermarket_bpe", lat, lon, precision_m)
        best = osm
        if bpe and (osm is None or bpe["distance_km"] < osm["distance_km"]):
            best = bpe
        if best:
            # to_verify: known from the BPE register only (company name, sometimes not a shop at all)
            best = dict(best, to_verify=best.get("source") == "bpe",
                        confidence="low" if best.get("source") == "bpe" else "normal")
        return {"supermarket": best,
                "supermarket_osm": osm,                       # nearest one confirmed by OpenStreetMap
                "superette": self._nearest("superette", lat, lon, precision_m),
                "organic": self._nearest("organic", lat, lon, precision_m),
                "pharmacy": self._nearest("pharmacy", lat, lon, precision_m),
                "supermarkets_within_10min": len(self.grids["supermarket"].within(lat, lon, self.near_km)),
                "supermarkets_bpe_only_within_10min": len(self.grids["supermarket_bpe"].within(lat, lon, self.near_km))}

    def _counts(self, lat, lon, km) -> dict:
        n = lambda g: len(self.grids[g].within(lat, lon, km))
        ped = sum(length for d, (line, length) in self.lines["pedestrian"].within(lat, lon, km))
        river = any(km_to_line(lat, lon, line) <= km
                    for d, (line, _) in self.lines["riverside"].within(lat, lon, km + 0.5))
        return {"bakeries": n("bakery"), "restaurants_cafes_bars": n("restaurants_cafes_bars"),
                "fast_food": n("fast_food"), "shops": n("shop"), "market": 1 if n("market") else 0,
                "cultural_venues": n("culture"),
                "parks_gardens": sum(1 for _ in self._near_shapes(self.parks, lat, lon, km)),
                "sports_facilities": n("sport") + n("pool"), "sports_pitches": n("pitch"),
                "pedestrian_streets_m": round(ped), "riverside_path": 1 if river else 0}

    def neighbourhood_of(self, lat, lon, precision_m) -> dict:
        near, close = self._counts(lat, lon, self.near_km), self._counts(lat, lon, self.close_km)
        park = min(self._near_shapes(self.parks, lat, lon, 3.0), key=lambda t: t[0], default=None)
        return self.rank_quartier({"within_10min": near, "within_5min": close,
                                   "nearest_park": None if park is None else {
                                       "name": park[1].get("name"), "kind": park[1].get("cat"),
                                       "area_m2": park[1].get("area_m2"), **self._dist(park[0], precision_m)}})

    def rank_quartier(self, nb: dict) -> dict:
        """Add vie_quartier = mean of the percentile ranks of the 10-minute counts within the reference
        (the stored listings at the last full recompute)."""
        ranks = None
        if self.quartier_reference:
            ranks = {k: pct_rank(self.quartier_reference.get(k, []), nb["within_10min"][k])
                     for k in QUARTIER_COMPONENTS}
        vals = [v for v in (ranks or {}).values() if v is not None]
        nb["vie_quartier"] = round(sum(vals) / len(vals), 3) if vals else None
        nb["vie_quartier_ranks"] = ranks
        return nb

    def town_of(self, insee: str | None) -> dict | None:
        t = self.towns.get(insee or "")
        if not t:
            return None
        v = self.town_values[insee]
        ranks = {k: pct_rank(self.town_ref[k], v[k]) for k in COMMUNE_COMPONENTS}
        vals = [x for x in ranks.values() if x is not None]
        keep = ("population", "densite_hab_km2", "restaurants_cafes_bars_pour_1000", "boulangeries_pour_1000",
                "lieux_culturels_pour_1000", "part_vert_ou_eau", "part_parcs_jardins", "part_forets_bois",
                "parcs_jardins_m2_par_hab", "rues_pietonnes_m", "berges_cheminements_m", "commerces_total",
                *PRESENCE)
        return {"insee": insee, "commune": t.get("nom"), **{k: t.get(k) for k in keep},
                "centre": t.get("centre"), "equipements_presents": v["equipements_presents"],
                "vie_commune": round(sum(vals) / len(vals), 3) if vals else None, "vie_commune_ranks": ranks}

    def compute(self, lat, lon, precision_m, insee) -> dict:
        has = lat is not None and lon is not None
        return {"safety": self.safety_of(insee),
                "qpv_context": self.qpv_of(lat, lon, precision_m) if has else None,
                "shops": self.shops_of(lat, lon, precision_m) if has and precision_m is not None else
                (self.shops_of(lat, lon, None) if has else None),
                "neighbourhood": self.neighbourhood_of(lat, lon, precision_m) if has else None,
                "town": self.town_of(insee)}


_CACHE: dict = {}


def get_context(cfg) -> Context:
    """One loaded Context per reference directory and settings (loading the files takes about a second)."""
    conf = cfg.raw.get("context", {})
    directory = (cfg.base / conf.get("dir", "../data")).resolve()
    key = (str(directory), json.dumps(conf, sort_keys=True), json.dumps(cfg.features, sort_keys=True, default=str),
           tuple(sorted(c["insee"] for c in cfg.communes)),
           tuple(sorted((f.name, f.stat().st_mtime_ns) for f in directory.glob("*.*json"))))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = Context(cfg)
    return _CACHE[key]
