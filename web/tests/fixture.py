"""Builds a small fixture database with the backend's own DDL (appart.db.connect) and hand-written features
that follow app/SCHEMA.md. Used by the API tests and, when the real database has no listing, by the browser check.

    uv run python tests/fixture.py /path/to/fixture.db
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
NOW = datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")


def slot(station, line, km, r_km, hubs, tph=12.0):
    def rng(key, f):
        out = {key: round(km * f, 1)}
        out[key + "_min"] = None if r_km is None else round(max(0, km - r_km) * f, 1)
        out[key + "_max"] = None if r_km is None else round((km + r_km) * f, 1)
        return out
    return {"station_id": "X", "station": station, "line": line, "station_lines": [line], "distance_km": km,
            "distance_km_min": None, "distance_km_max": None, **rng("walk_min", 16.25), **rng("bike_min", 5.2),
            "peak_trains_per_hour": tph, "offpeak_trains_per_hour": 6.0,
            "minutes_to": {h: ({"minutes": m, "line": line} if m is not None else None) for h, m in hubs.items()}}


def _hubs(km_a, km_j, r):
    def opt(mode, km, line, station, ride, wait, transfer=None):
        f = 16.25 if mode == "walk" else 5.2
        if mode == "walk" and km * f > 25 or mode == "bike" and km * f > 15:
            return None
        total = km * f + wait + ride + (transfer["minutes"] if transfer else 0)
        spread = 0 if r is None else r * f
        return {"minutes": round(total, 1), "minutes_min": None if r is None else round(total - spread, 1), "minutes_max": None if r is None else round(total + spread, 1),
                "station_id": "X1", "station": station, "line": line, "mode": "rer" if "RER" in line else "transilien", "access_mode": mode,
                "access_min": round(km * f, 1), "wait_min": wait, "ride_min": ride, "transfer": transfer}
    tr = {"via": "Auber/Saint-Lazare", "board_station": "Saint-Lazare", "line": "Métro 14", "minutes": 12.0}
    out = {}
    for hub, ride_a, ride_j in (("Châtelet-les-Halles", 22, 17), ("La Défense", 11, 30)):
        out[hub] = {}
        for mode in ("walk", "bike"):
            best = {}
            for period, wait in (("offpeak", 5.0), ("peak", 2.5)):
                cands = [o for o in (opt(mode, km_a, "RER A", "Valmont-sur-Seine", ride_a, wait), opt(mode, km_j, "Transilien J", "Bois-Clairet - Les Carrières", ride_j, wait + 2, tr)) if o]
                best[period] = min(cands, key=lambda o: o["minutes"]) if cands else None
            out[hub][mode] = best
    return out


# Total cost, effective surface, outdoor, layout: three hand-made listings carry them (written as the backend stores
# them, under features.home, by _home below); the others have nothing computed, so the read layer gives its defaults
# (total = rent, total_cost_complete false, surface_eff = surface, outdoor and layout with every value null).
# room_only comes from the AI enrichment, which this fixture does not have: it is null everywhere here.
NEW_B1 = {"energy_cost_month": 118, "total_cost_month": 1568, "total_cost_complete": True,
          "energy_cost_detail": {"annual_low": 1180, "annual_high": 1650, "annual_used": 1416, "method": "dpe_classe", "heating_collective": False,
                                 "heating_energy": "gaz", "heating_in_charges": False,
                                 "assumptions": ["DPE C : 110 à 180 kWh/m²/an, milieu de classe retenu", "Gaz à 0,12 € le kWh, abonnement compris",
                                                 "Le DPE compte, pas le LLI <b>ni</b> le loyer CC"]},
          "surface_eff": 75.5, "surface_eff_detail": [{"label": "Entrée de 5 m², comptée pour moitié", "m2_delta": -2.5, "assumed": False},
                                                       {"label": "Second WC", "m2_delta": -1.5, "assumed": True}, {"label": "Cave", "m2_delta": -0.5, "assumed": False}],
          "outdoor": {"kind": "jardin", "m2": 35, "ground_floor": True, "private": True, "enclosed": True, "cat_safe": True},
          "layout": {"main_bedroom_m2": 13.2, "main_bedroom_ok": True, "bedroom_cupboard": True, "office_room": True, "living_m2": 29.0,
                     "living_fits_sofa": True, "living_reason": "mur de 4,6 m sans ouverture", "wc_separate": True, "wc_count": 2, "bedroom_count": 2},
          "room_only": False}
NEW_B2 = {"energy_cost_month": 95, "total_cost_month": 1985, "total_cost_complete": True,
          "energy_cost_detail": {"annual_low": None, "annual_high": None, "annual_used": 1140, "method": "periode", "heating_collective": True,
                                 "heating_energy": None, "heating_in_charges": True, "assumptions": ["Chauffage collectif compris dans les charges"]},
          "surface_eff": 72.0, "surface_eff_detail": [], "outdoor": {"kind": "loggia", "m2": 6, "ground_floor": False, "private": True, "enclosed": None, "cat_safe": None},
          "layout": {"main_bedroom_m2": None, "main_bedroom_ok": None, "bedroom_cupboard": None, "office_room": False, "living_m2": 18.0,
                     "living_fits_sofa": False, "living_reason": "séjour de 18 m² avec cuisine ouverte", "wc_separate": False, "wc_count": 1, "bedroom_count": 1},
          "room_only": False}
NEW_B3 = {"outdoor": {"kind": "balcon", "m2": 4, "ground_floor": False, "private": True, "enclosed": False, "cat_safe": False}, "room_only": True}


def _home(new: dict) -> dict:
    n = {k: v for k, v in new.items() if k not in ("room_only", "total_cost_month", "total_cost_complete")}
    energy = dict(n.pop("energy_cost_detail", None) or {})
    if "energy_cost_month" in n:
        energy["month"] = n.pop("energy_cost_month")
    return {"energy": energy, **n}


def features(lat, lon, precision, basis, km_a, km_j, drive, text=None, merged=None, summer=None, dpe=None, year=None, new=None):
    r = None if precision is None else precision / 1000
    hubs_a = {"La Défense": 11, "Châtelet-les-Halles": 22, "Paris Saint-Lazare": None}
    hubs_j = {"La Défense": None, "Châtelet-les-Halles": None, "Paris Saint-Lazare": 17}
    v = lambda x=None, o=None: {"value": x, "origin": o if x is not None else None}
    m = {"parking": v(), "cellar": v(), "rent_capped": v(), "bedrooms": v(), "furnished_contradiction": False,
         "rooms_contradiction": False}
    m.update(merged or {})
    su = {"air_conditioning": v(), "cooling_kind": None, "top_floor": v(), "dpe": dpe, "year_built": year,
          "through": v(), "multi_exposure": None, "exposure": {"value": None, "directions": [], "origin": None},
          "shutters": {"value": None, "kinds": [], "origin": None}}
    su.update(summer or {})
    return {"location": {"lat": lat, "lon": lon, "precision_m": precision, "basis": basis},
            "stations": {"rer_a": slot("Valmont-sur-Seine", "RER A", km_a, r, hubs_a),
                         "transilien_j": slot("Bois-Clairet - Les Carrières", "Transilien J", km_j, r, hubs_j, 8.0),
                         "other_heavy_rail": slot("Valmont-sur-Seine", "Transilien L", km_a, r, hubs_j, 6.0)},
            "workplace": {"distance_km": 2.0, "distance_km_min": None, "distance_km_max": None, "drive_min": drive,
                          "drive_min_min": None if r is None else round(drive * 0.8, 1),
                          "drive_min_max": None if r is None else round(drive * 1.2, 1),
                          "drive_method": "valhalla+road_class"},
            "transit_hubs": _hubs(km_a, km_j, r), "transit_data_complete": True,
            "transit_options": [{"station_id": "X1", "station": "Valmont-sur-Seine", "line": "RER A", "mode": "rer", "walk_min": round(km_a * 16.25, 1), "walk_min_min": None, "walk_min_max": None,
                                 "bike_min": round(km_a * 5.2, 1), "bike_min_min": None, "bike_min_max": None, "wait_offpeak_min": 5.0, "direct_hubs": ["Châtelet-les-Halles"], "used_by_best_route": True}],
            "text": text or {}, "merged": m, "summer": su,
            "price": {"per_m2": None, "basis": "rent_cc", "flagged": False, "charges_known": True}, **({"home": _home(new)} if new else {})}


def build(path: str | Path, n_removed: int = 14, photos_base: str | None = None, mail: bool = False, stack: bool = False, hc_only: bool = False) -> int:
    """photos_base: URL prefix of the dashboard's static directory; when given, listings get local test images.
    mail: add one listing known through an alert e-mail only (source leboncoin: no photo, no position, no features,
    one thumbnail URL; the picture is a local test image when photos_base is given, never the site's own host)."""
    from appart.db import connect
    path = Path(path)
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    conn = connect(path)
    v = lambda x, o="source": {"value": x, "origin": o}
    rows = []

    def add(source, sid, city, cp, insee, rent, surface, rooms, lat, lon, feat, *, status="active", first_days=3.0,
            removed_days=None, hc=None, charges=None, title=None, desc=None, photos=(), **extra):
        first = NOW - timedelta(days=first_days)
        removed = None if removed_days is None else first + timedelta(days=removed_days)
        rows.append((dict(source=source, source_id=sid, url=f"https://example.org/{source}/{sid}",
                          title=title or f"Appartement {rooms} pièces {surface:.0f} m²", rent_cc=rent, rent_hc=hc,
                          charges=charges, charges_known=int(charges is not None), surface=surface, rooms=rooms,
                          city=city, postal_code=cp, insee=insee, lat=lat, lon=lon,
                          description=desc or "Bel appartement lumineux.\n<script>alert('x')</script> <b>gras</b>",
                          photos=json.dumps(list(photos) or ([photos_base + n for n in ("icon-512.png", "icon-maskable-512.png", "icon-192.png", "apple-touch-icon-180.png")] if photos_base and sid not in ("b5", "m1") else [])), status="removed" if removed else status,
                          first_seen_at=iso(first), last_seen_at=iso(removed - timedelta(hours=6) if removed else NOW),
                          removed_at=iso(removed) if removed else None, updated_at=iso(first), **extra), feat, first))

    # hand-made cases
    add("bienici", "b1", "Valmont-sur-Seine", "78901", "78991", 1450, 80, 4, 48.9405, 2.1600,
        features(48.9405, 2.1600, 0, "exact", 0.45, 2.4, 9, merged={"parking": v("yes"), "cellar": v(True), "bedrooms": v(2)}, dpe="C", year=2012, new=NEW_B1),
        dpe="C", year_built=2012, bedrooms=2, parking="yes", cellar=1, furnished=0, first_days=0.2, reference="REF-0001")
    add("inli", "i1", "VALMONT-SUR-SEINE", "78901", "78991", 1490, 80, 4, 48.9405, 2.1600,          # duplicate of b1, 40 EUR dearer
        features(48.9405, 2.1600, 0, "exact", 0.45, 2.4, 9, merged={"rent_capped": v("landlord_intermediate_housing"), "parking": v("yes")}),
        hc=1140, charges=350, rent_capped_hint="landlord_intermediate_housing", reference="REF-0001", first_days=2)
    add("bienici", "b2", "Bois-Clairet", "78902", "78992", 1890, 72, 3, 48.9260, 2.1890,
        features(48.9260, 2.1890, 400, "blurred", 1.1, 0.5, 14, summer={"air_conditioning": v(True, "text"), "cooling_kind": "climatisation"},
                 text={"flat_sharing": {"value": "yes", "evidence": "idéal pour une famille ou une colocation"}}, new=NEW_B2),
        geo_precision_m=400, first_days=5)
    add("cdchabitat", "c1", "ARGENTEUIL", "95100", "95018", 1050, 78, 4, None, None,
        features(48.9478, 2.2469, None, "commune_centroid", 3.5, 1.2, 26, merged={"rent_capped": v("category_intermediaire")}, dpe="B"),
        hc=950, charges=100, housing_category="intermediaire", rent_capped_hint="category_intermediaire", dpe="B", first_days=8)
    add("bienici", "b3", "Poissy", "78300", "78498", 1300, 85, 4, 48.9290, 2.0450,
        features(48.9290, 2.0450, 0, "exact", 0.9, 0.9, 43, dpe="E", summer={"top_floor": v(True, "text")}, new=NEW_B3), dpe="E", first_days=4)
    add("bienici", "b4", "Chatou", "78400", "78146", 2150, 90, 4, 48.8900, 2.1570,
        features(48.8900, 2.1570, 0, "exact", 0.6, 4.0, 18), first_days=6)                       # above the rent cut
    add("bienici", "b5", "Montesson", "78360", "78418", 1500, 82, 4, 48.9090, 2.1490,
        features(48.9090, 2.1490, 0, "exact", 2.6, 3.8, 12, merged={"parking": v("no")}), furnished=1, first_days=7)   # furnished
    add("jinka", "j1", "Maisons-Laffitte", "78600", "78358", 1700, 76, 3, 48.9470, 2.1450, None, first_days=1)        # no features
    if hc_only:      # rent stated without charges and no amount of charges: the read layer estimates the charges
        add("seloger", "e1", "Chatou", "78400", "78146", None, 70, 3, 48.8895, 2.1575, features(48.8895, 2.1575, 0, "exact", 0.7, 3.5, 20, dpe="C"), hc=1332, dpe="C", first_days=2,
            title="Appartement 3 pièces 70 m² Chatou")
    if stack:        # seven flats known by their commune only: all at the centre of Bois-Clairet, one bubble at any zoom
        for i in range(7):
            add("seloger", f"k{i}", "Bois-Clairet", "78902", "78992", 1250 + 60 * i, 66 + 2 * i, 3 + i % 2, 48.9262, 2.1892,
                features(48.9262, 2.1892, None, "commune_centroid", 1.1, 0.9, 14 + i, dpe="C"), dpe="C", first_days=1 + i)
    if mail:
        add("leboncoin", "m1", "Bois-Clairet", "78902", "78992", 1380, 70, 3, None, None, None, first_days=0.1, title="Appartement 3 pièces 70 m² Bois-Clairet",
            desc="Vu dans une alerte e-mail.", thumbnail_url=(photos_base or "https://img.example.org/") + "icon-192.png")
    # history for the market tab: listings spread over 24 days, some removed after 2-15 days
    cities = [("Valmont-sur-Seine", "78901", "78991"), ("Bois-Clairet", "78902", "78992"), ("Argenteuil", "95100", "95018"), ("Bezons", "95870", "95063")]
    for i in range(40):
        city, cp, insee = cities[i % 4]
        first = 24 - (i * 23 / 39)
        removed = (2 + (i * 7) % 14) if i < n_removed * 2 and i % 2 == 0 else None
        if removed is not None and removed >= first:
            removed = max(0.5, first - 0.5)
        lat, lon = 48.93 + (i % 7) * 0.006, 2.15 + (i % 5) * 0.012
        add(["bienici", "inli", "cdchabitat"][i % 3], f"h{i}", city, cp, insee, 1100 + (i * 37) % 800, 66 + (i * 3) % 25, 3 + i % 2, lat, lon,
            features(lat, lon, 0, "exact", 0.3 + (i % 9) * 0.25, 0.4 + (i % 6) * 0.5, 8 + (i * 5) % 30, dpe="ABCDEFG"[i % 7],
                     merged={"parking": v(["yes", "no", None, "optional"][i % 4]), "bedrooms": v([2, 1, None][i % 3])}),
            dpe="ABCDEFG"[i % 7], first_days=first, removed_days=removed)
    for rec, feat, first in rows:
        cols = ", ".join(rec)
        cur = conn.execute(f"INSERT INTO listings({cols}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
        lid = cur.lastrowid
        for field in ("rent_cc", "rent_hc", "charges"):
            if rec.get(field) is not None:
                conn.execute("INSERT INTO listing_history(listing_id, changed_at, field, old_value, new_value) VALUES (?,?,?,?,?)",
                             (lid, iso(first), field, "null", json.dumps(rec[field])))
        if rec["source_id"] == "b3":       # one price drop
            conn.execute("INSERT INTO listing_history(listing_id, changed_at, field, old_value, new_value) VALUES (?,?,?,?,?)",
                         (lid, iso(first + timedelta(days=2)), "rent_cc", "1350", "1300"))
        if feat is not None:
            conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?,?,?,?,?)",
                         (lid, iso(NOW), 1, "dup-1" if rec["source_id"] in ("b1", "i1") else None, json.dumps(feat, ensure_ascii=False)))
    # each collected site was read completely for the first time 23 days ago: what it showed then is its initial stock,
    # everything seen later appeared while it was watched (dash/market.py, classify)
    for source in ("bienici", "inli", "cdchabitat"):
        t = iso(NOW - timedelta(days=23))
        conn.execute("INSERT INTO runs(source, started_at, finished_at, status, search_complete) VALUES (?, ?, ?, 'ok', 1)", (source, t, t))
    conn.execute("INSERT INTO runs(source, started_at, finished_at, status, search_complete) VALUES ('bienici', ?, ?, 'ok', 1)", (iso(NOW), iso(NOW)))
    conn.commit()
    conn.close()
    return len(rows)


if __name__ == "__main__":
    print(build(sys.argv[1]), "listings written to", sys.argv[1])
