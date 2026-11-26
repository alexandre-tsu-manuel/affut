"""The ONLY module that knows the backend's field names.

It calls the backend read layer (app/appart/readlayer.py, database opened read-only) and
turns each backend listing into the dashboard's own stable shape (see `adapt`). A change of the backend
schema is fixed here and nowhere else: the server, the page and the tests only know the output shape.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

from .plafonds import Plafonds

ROOT = Path(__file__).resolve().parents[2]            # repository root
BACKEND_DIR = ROOT / "app"
DATA_DIR: Path | None = None             # tests only: replaces paths.data_dir (reference files of the region)
DEFAULT_DB = ROOT / "var" / "appart.db"
DEFAULT_DASH_DB = ROOT / "var" / "dashboard.db"
MAP_LINES: tuple[str, ...] | None = None    # lines with walking zones on the map; None: read from the household (map_lines)
MAIN_HUB: str | None = None                 # hub whose full option the list keeps; None: read from the region (main_hub)
GEO_FILES = {"drive": "iso_drive.geojson", "walk": "iso_walk.geojson"}    # travel-time zones (read-only)
DATA_GEO_FILES = {"lines": "lines.geojson"}                                # rail lines of the map, in data/ (data/build/build_lines.py)


def data_dir() -> Path:
    """paths.data_dir of affut.toml (AFFUT_DATA_DIR, formerly APPART_DATA_DIR): stations, lines, bus lines."""
    if DATA_DIR is not None:
        return Path(DATA_DIR)
    from appart import deploy
    return deploy.get().path("data_dir")


def geo_dir() -> Path:
    """paths.routing_dir of affut.toml (AFFUT_ROUTING_DIR, formerly APPART_GEO_DIR)."""
    from appart import deploy
    return deploy.get().path("routing_dir")

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main_db_path() -> Path:
    """paths.db of affut.toml (AFFUT_DB, formerly APPART_DB)."""
    from appart import deploy
    return deploy.get().path("db")


def dash_db_path() -> Path:
    """paths.dashboard_db of affut.toml (AFFUT_DASHBOARD_DB, formerly APPART_DASHBOARD_DB)."""
    from appart import deploy
    return deploy.get().path("dashboard_db")


_plafonds: tuple | None = None


def plafonds() -> Plafonds:
    """Rent caps of the pack "fr" (none when the pack is off) plus the local zones of paths.data_dir."""
    global _plafonds
    from appart import deploy
    from . import plafonds as pl
    key = (str(data_dir()), deploy.get().pack_enabled("fr"))
    if _plafonds is None or _plafonds[0] != key:
        local = (data_dir() / pl.LOCAL_FILE, data_dir() / pl.LEGACY_FILE)
        _plafonds = (key, Plafonds(pl.PACK_FILE, local) if key[1] else Plafonds(None))
    return _plafonds[1]


# ---------------------------------------------------------------- one listing
def _val(d):
    return d.get("value") if isinstance(d, dict) else None


def _rng(e: dict, key: str) -> dict | None:
    if e.get(key) is None:
        return None
    return {"mid": e.get(key), "lo": e.get(key + "_min"), "hi": e.get(key + "_max")}


def _slot(e: dict | None) -> dict | None:
    if not e:
        return None
    return {
        "station": e.get("station"), "line": e.get("line"), "lines": e.get("station_lines") or [],
        "km": e.get("distance_km"),
        "walk": _rng(e, "walk_min"), "bike": _rng(e, "bike_min"),
        "peak_tph": e.get("peak_trains_per_hour"), "offpeak_tph": e.get("offpeak_trains_per_hour"),
        "hubs": {h: (m or {}).get("minutes") for h, m in (e.get("minutes_to") or {}).items()},
    }


def _yn(v):
    """yes/no/unknown in any spelling -> 'yes' | 'no' | None."""
    if isinstance(v, dict):
        v = v.get("value")
    if v is True or v == 1 or (isinstance(v, str) and v.lower() in ("yes", "oui", "true")):
        return "yes"
    if v is False or v == 0 or (isinstance(v, str) and v.lower() in ("no", "non", "false")):
        return "no"
    return None


def _optional(name: str, l: dict, f: dict):
    """A field of the future enrichment step: looked up wherever the backend may put it, None when absent."""
    for holder in (l, l.get("ai") or {}, f, f.get("ai") or {}, f.get("enrichment") or {}, f.get("aesthetics") or {}, f.get("text") or {}):
        if isinstance(holder, dict) and holder.get(name) is not None:
            return holder[name]
    return None


def _tri(v):
    """True / False / None from booleans or yes/no strings ('optional' and anything else stay unknown)."""
    return {"yes": True, "no": False, True: True, False: False}.get(v) if isinstance(v, (str, bool)) else None


def _hub_option(o: dict | None) -> dict | None:
    """Best door-to-hub option of a mode and period -> dashboard shape (minutes as a mid/lo/hi range)."""
    if not o or o.get("minutes") is None:
        return None
    tr = o.get("transfer")
    return {"min": {"mid": o.get("minutes"), "lo": o.get("minutes_min"), "hi": o.get("minutes_max")},
            "station_id": o.get("station_id"), "station": o.get("station"), "line": o.get("line"), "mode": o.get("mode"),
            "access_mode": o.get("access_mode"), "access": o.get("access_min"), "wait": o.get("wait_min"), "ride": o.get("ride_min"),
            "transfer": {"via": tr.get("via"), "board": tr.get("board_station"), "line": tr.get("line"), "minutes": tr.get("minutes")} if tr else None}


def _via(j: dict) -> str:
    """"6 min à pied, bus 272, RER A Gare-Nord": the access, then each line (the boarding station of the first rail line)."""
    parts, first_rail = [], True
    for leg in j.get("legs") or []:
        if leg.get("kind") in ("walk", "bike") and not leg.get("transfer"):
            parts.append(f"{max(1, round(leg.get('min') or 0))} min {'à vélo' if leg['kind'] == 'bike' else 'à pied'}")
        elif leg.get("kind") == "ride":
            if leg.get("mode") == "bus":
                parts.append(str(leg.get("line")))
            else:
                parts.append(f"{leg.get('line')} {leg.get('from')}" if first_rail and leg.get("from") else str(leg.get("line")))
                first_rail = False
    return ", ".join(parts)


def _door(d) -> dict | None:
    """Door-to-door journey to a transit destination, the few numbers the list needs (features_dest, §6.2):
    {"approx"?: True, "offpeak": P | None, "peak": P | None}, P = {"min", "plan"?, "scored"?, "bus"?, "bike"?, "via"?}.
    min / bike: AVERAGE WAIT INCLUDED (rider who does not look at a timetable); plan: with the timetable in hand
    (absent: same minute). Whole minutes. The page picks min or plan with the per-profile setting paris.wait; the
    planned bike time is in the detail only (paris.journeys.bike).
    min: minutes of the best journey on foot (buses allowed); scored: the same with the bus penalty (absent: none);
    bus: bus rides (absent: 0); bike: minutes by bike to a rail station (absent: none); via: one line of text, left
    out of `peak` when it is the off-peak one. Short on purpose: 2 000 of them travel in the list (size budget)."""
    if not isinstance(d, dict) or not isinstance(d.get("headline"), dict):
        return None
    out = {}
    for per in ("offpeak", "peak"):
        hd = d["headline"].get(per)
        j = ((d.get(hd["mode"]) or {}).get(per) if hd else None)
        if not hd or not j:
            out[per] = None
            continue
        k = (d.get("bike") or {}).get(per)
        # `min`: average wait included (the time displayed and scored by default); `plan`: with the timetable in hand.
        # Whole minutes: 2 000 of these travel in the list, and the page shows whole minutes anyway.
        avg, pen = round(j.get("minutes_average", hd["minutes"])), float(j.get("penalty_min") or 0)
        out[per] = P = {"min": avg, "via": _via(j)}
        if j.get("minutes_planned") is not None and round(j["minutes_planned"]) != avg:
            P["plan"] = round(j["minutes_planned"])
        if pen:
            P["scored"] = round(avg + pen)
        if j.get("bus_legs"):
            P["bus"] = j["bus_legs"]
        if k:
            P["bike"] = round(k.get("minutes_average", k["minutes"]))
    if not out["offpeak"] and not out["peak"]:
        return None
    if out["offpeak"] and out["peak"] and out["peak"]["via"] == out["offpeak"]["via"]:
        del out["peak"]["via"]
    if d.get("approx"):
        out["approx"] = True
    return out


def _paris(f: dict, door=None, journeys=None, transit: bool = False) -> dict | None:
    """Transit times on any line (station model, `transit_hubs`), and the alias `door` / `journeys` of the primary
    transit destination (§6.3). None when the backend has computed neither."""
    hubs = f.get("transit_hubs")
    if not isinstance(hubs, dict):
        if not (transit and journeys):
            return None
        hubs = {}
    return {
        "complete": bool(f.get("transit_data_complete")),      # False: outside the station dataset -> "accès inconnu"
        "door": door,                                          # computed journey to the primary transit destination (list and detail)
        "journeys": journeys,                                  # ... and everything (legs, paths, bus lines nearby): detail only
        "hubs": {hub: {mode: {period: _hub_option((modes.get(mode) or {}).get(period)) for period in ("offpeak", "peak")}
                       for mode in ("walk", "bike")} for hub, modes in hubs.items() if isinstance(modes, dict)},
        "stations": [{"station_id": o.get("station_id"), "station": o.get("station"), "line": o.get("line"), "mode": o.get("mode"),
                      "walk": _rng(o, "walk_min"), "bike": _rng(o, "bike_min"), "wait_offpeak": o.get("wait_offpeak_min"),
                      "direct": o.get("direct_hubs") or [], "used": bool(o.get("used_by_best_route"))}
                     for o in f.get("transit_options") or [] if isinstance(o, dict)],
    }


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _first(holders, *names):
    for h in holders:
        if isinstance(h, dict):
            for n in names:
                if h.get(n) is not None:
                    return h[n]
    return None


def _composite(v) -> dict | None:
    """Commune-level crime composite: index = ratio to the Île-de-France average (1.0 = average), band 1..5 in words."""
    if isinstance(v, dict) and (v.get("index") is not None or v.get("band") is not None):
        return {"ratio": _num(v.get("index")), "band": v.get("band"), "label": v.get("band_label"), "reliable": v.get("reliable"),
                "percentile": _num(v.get("percentile_among_reliable"))}
    return {"ratio": _num(v), "band": None, "label": None, "reliable": None, "percentile": None} if _num(v) is not None else None


def _rate(v) -> dict | None:
    if not isinstance(v, dict) or v.get("rate_3y") is None:
        return None
    return {"rate": _num(v.get("rate_3y")), "ratio": _num(v.get("ratio_idf")), "percentile": _num(v.get("percentile_scope")), "estimated": bool(v.get("estimated"))}


def _place(v) -> dict | None:
    """Nearest shop: walking minutes (range when the position is blurred), name, and whether it is only known from
    the noisier second source (to be shown as "à vérifier")."""
    if not isinstance(v, dict) or v.get("walk_min") is None:
        return None
    return {"walk_min": _num(v.get("walk_min")), "walk_max": _num(v.get("walk_min_max")), "name": v.get("name"), "kind": v.get("class"),
            "unverified": v.get("source") == "bpe"}


NEARBY = (("bakeries", "boulangeries"), ("restaurants_cafes_bars", "restaurants, cafés, bars"), ("shops", "commerces"), ("market", "marché"),
          ("cultural_venues", "lieux culturels"), ("parks_gardens", "parcs et jardins"), ("sports_facilities", "équipements sportifs"), ("riverside_path", "berges aménagées"))


def _area(f: dict) -> dict:
    """Neighbourhood inputs of the criteria Sécurité, Supermarché, Pharmacie, plus plain facts for the detail (features.safety,
    qpv_context, shops, neighbourhood, town of SCHEMA.md). Anything missing stays None: "non évalué"."""
    safety = f.get("safety") if isinstance(f.get("safety"), dict) else {}
    comp, rates = safety.get("composites") or {}, safety.get("rates") or {}
    shops = f.get("shops") if isinstance(f.get("shops"), dict) else {}
    hood = f.get("neighbourhood") if isinstance(f.get("neighbourhood"), dict) else {}
    town = f.get("town") if isinstance(f.get("town"), dict) else {}
    qpv = f.get("qpv_context") if isinstance(f.get("qpv_context"), dict) else {}
    park = hood.get("nearest_park") if isinstance(hood.get("nearest_park"), dict) else None
    w10, w5 = hood.get("within_10min") or {}, hood.get("within_5min") or {}
    return {
        "safety": {"violence": _composite(comp.get("violence_personnes")), "property": _composite(comp.get("atteintes_biens")),
                   "sexual": _rate(rates.get("violences_sexuelles")), "note": safety.get("note"), "commune": safety.get("commune"),
                   "qpv": {"value": qpv.get("value"), "name": (qpv.get("nearest") or {}).get("name"), "distance_m": qpv.get("distance_m")}
                   if qpv.get("value") in ("inside", "near", "possibly") else None},
        "life": {"quartier": _num(hood.get("vie_quartier")), "commune": _num(town.get("vie_commune")),
                 "park": {"name": park.get("name"), "walk_min": _num(park.get("walk_min"))} if park and park.get("walk_min") is not None else None,
                 "items": [{"label": label, "n10": w10.get(k), "n5": w5.get(k)} for k, label in NEARBY if w10.get(k)]},
        "supermarket": _place(shops.get("supermarket")), "superette": _place(shops.get("superette")), "organic": _place(shops.get("organic")),
        "pharmacy": _place(shops.get("pharmacy")),
    }


def _new(name: str, l: dict, f: dict):
    """A field added by the backend after this adapter was written (total cost, effective surface, outdoor, layout,
    room_only): read at the top level of the listing, else in its features, else one level down in a features
    sub-object. None when the backend does not give it (yet)."""
    for holder in (l, f, *(v for v in f.values() if isinstance(v, dict))):
        if isinstance(holder, dict) and holder.get(name) is not None:
            return holder[name]
    return None


def _bool(v):
    return v if isinstance(v, bool) else None


OUTDOOR_KINDS = ("jardin", "terrasse", "balcon", "loggia")
ENERGY_METHODS = ("annonce", "dpe_valeur", "dpe_classe", "periode")


def _outdoor(v) -> dict | None:
    """Outdoor space; kind None inside an object = the backend looked and found none. None = not looked at."""
    if not isinstance(v, dict):
        return None
    return {"kind": v.get("kind") if v.get("kind") in OUTDOOR_KINDS else None, "m2": _num(v.get("m2")),
            "ground_floor": _bool(v.get("ground_floor")), "private": _bool(v.get("private")),
            "enclosed": _bool(v.get("enclosed")), "cat_safe": _bool(v.get("cat_safe"))}


def _layout(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    return {"main_bedroom_m2": _num(v.get("main_bedroom_m2")), "main_bedroom_ok": _bool(v.get("main_bedroom_ok")),
            "bedroom_cupboard": _bool(v.get("bedroom_cupboard")), "office_room": _bool(v.get("office_room")),
            "living_m2": _num(v.get("living_m2")), "living_fits_sofa": _bool(v.get("living_fits_sofa")),
            "living_reason": str(v["living_reason"])[:300] if v.get("living_reason") else None,
            "wc_separate": _bool(v.get("wc_separate")), "wc_count": _num(v.get("wc_count")), "bedroom_count": _num(v.get("bedroom_count"))}


def _energy_detail(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    return {"annual_low": _num(v.get("annual_low")), "annual_high": _num(v.get("annual_high")), "annual_used": _num(v.get("annual_used")),
            "method": v.get("method") if v.get("method") in ENERGY_METHODS else None,
            "heating_collective": _bool(v.get("heating_collective")), "heating_energy": str(v["heating_energy"])[:80] if v.get("heating_energy") else None,
            "heating_in_charges": _bool(v.get("heating_in_charges")),
            "assumptions": [str(a)[:400] for a in v.get("assumptions") or [] if a][:12]}


def _surface_detail(v) -> list[dict]:
    return [{"label": str(i.get("label") or "")[:120], "m2_delta": _num(i.get("m2_delta")), "assumed": bool(i.get("assumed"))}
            for i in v or [] if isinstance(i, dict) and i.get("label")][:20] if isinstance(v, list) else []


def _photos(v) -> list[str]:
    out = []
    for p in v or []:
        if isinstance(p, dict):
            p = p.get("url") or p.get("src")
        # (api/capture/photo/...: a picture the owner's browser uploaded, served by this dashboard under a relative address)
        if isinstance(p, str) and p.startswith(("http://", "https://", "api/capture/photo/")):
            out.append(p)
    return out


CARD_SOURCES = ("leboncoin", "seloger", "pap")       # sites known first by a card (alert e-mail, search page), completed by a capture of the ad page
PHOTO_KINDS = ("plan", "plan_own", "plan_unknown", "plan_other", "plan_3d", "situation", "dpe", "logo")   # backend "Photo kinds"; an ordinary photo is None here


def _kinds(photos, kinds) -> list:
    """Kind of each photo `_photos` keeps (parallel to its result): the backend's `photos_kinds`, None for an
    ordinary or unnamed photo."""
    kinds = kinds if isinstance(kinds, list) else []
    return [k if k in PHOTO_KINDS else None
            for p, k in zip(photos or [], list(kinds) + [None] * len(photos or [])) if _photos([p])]


def _plan_first(kinds) -> bool:
    """The gallery opens on this dwelling's floor plan (the backend puts it first when there is one)."""
    return bool(kinds) and kinds[0] in ("plan", "plan_own")


DUP_BASIS = ("origin", "reference", "photos", "photos+description", "description", "picture", "decision")


def _dup(d) -> dict | None:
    """Duplicate group of the backend (`dup` of the read layer): which publication is the primary one (the cheapest
    still online), the kind of group and why the publications were put together. None: the only publication of its flat."""
    if not isinstance(d, dict):
        return None
    return {"kind": d.get("kind") if d.get("kind") in ("same", "lots") else "same", "primary": bool(d.get("primary")),
            "n": d.get("n"), "basis": d.get("basis") if d.get("basis") in DUP_BASIS else None,
            **({"flat": d.get("flat_id"), "n_flats": d.get("n_flats")} if d.get("flat_id") is not None else {}),   # duplicates review: which flat of a "lots" group this publication is
            "n_photos": d.get("n_photos") if isinstance(d.get("n_photos"), int) else None, "desc_sim": _num(d.get("desc_sim"))}


def _merged(l: dict) -> dict:
    """Merged gallery of the listing's FLAT (backend `photos_merged`: the union of the photos of every publication of
    the flat, one entry per distinct picture, the best copy kept). `photos_merged`: the addresses; `photos_pubs`: the
    keys (`source:source_id`) of the publications of the flat that show at least one of them; `photos_sources`: for
    each photo, which of them show it (positions in `photos_pubs`); `photos_unverified`: positions of the photos the
    server could not compare with the others (a SeLoger / Leboncoin picture the browser never uploaded, a failed
    download: kept, possibly a copy of another one); `photos_own_at`: for each of the listing's OWN photos, its
    position in the merged gallery (where the card's carousel goes on when it swaps its photos for the merged ones);
    `photo_count_merged`. The backend puts the photos it could not compare LAST (they may repeat the others):
    `photo_count_main` = how many come before them (the card's counter; = `photo_count_merged` when there is none, or
    nothing else), `photo_count_hidden` = how many of them, the last ones, are shown on request only (backend
    `collapsed`). All None for a flat published once, or whose photos are not all compared yet: the card then shows
    the publication's own photos. `photos_merged_kinds`: the kind of each merged photo (`_kinds`), None when none
    is named."""
    out = {"photos_merged": None, "photos_pubs": None, "photos_sources": None, "photos_unverified": None, "photos_own_at": None,
           "photos_merged_kinds": None, "photo_count_merged": None, "photo_count_main": None, "photo_count_hidden": None}
    merged = l.get("photos_merged")
    if not isinstance(merged, list):
        return out
    pubs = (l.get("dup") or {}).get("publications") or []
    keys = {p.get("id"): f"{p.get('source')}:{p.get('source_id')}" for p in pubs if isinstance(p, dict)}
    urls, sources, unverified, used, own_at, hidden, kinds = [], [], [], {}, {}, 0, []
    for e in merged:
        u = _photos([e.get("url")]) if isinstance(e, dict) else []
        if u:
            if e.get("verified") is False:
                unverified.append(len(urls))
                hidden += bool(e.get("collapsed"))
            carriers = [s for s in e.get("sources") or [] if isinstance(s, dict) and s.get("id") in keys]
            for s in carriers:
                if s["id"] == l.get("id") and isinstance(s.get("idx"), int):
                    own_at.setdefault(s["idx"], len(urls))
            urls.append(u[0])
            kinds.append(e.get("kind") if e.get("kind") in PHOTO_KINDS else None)
            sources.append([used.setdefault(keys[s["id"]], len(used)) for s in carriers])
    if urls:
        out.update(photos_merged=urls, photos_merged_kinds=kinds if any(kinds) else None, photos_pubs=list(used), photos_sources=sources, photos_unverified=unverified,
                   photos_own_at=[own_at.get(i) for i in range(len(_photos(l.get("photos"))))], photo_count_merged=len(urls))
        tail = 0                                  # the unverified photos at the end of the gallery
        while tail < len(unverified) and unverified[-1 - tail] == len(urls) - 1 - tail:
            tail += 1
        tail = tail if tail < len(urls) else 0    # nothing but unverified photos: an ordinary gallery
        out.update(photo_count_main=len(urls) - tail, photo_count_hidden=min(hidden, tail))
    return out


def _ref_beyond(v, *known) -> str | None:
    """A reference, unless it is empty or already found inside one of `known` (letters and digits compared, any case)."""
    if v is None or not str(v).strip():
        return None
    v = str(v).strip()[:60]
    squash = lambda x: re.sub(r"[^0-9a-z]", "", str(x or "").lower())
    return None if squash(v) and any(squash(v) in squash(k) for k in known if k) else v


# ---------------------------------------------------------------- destinations (§6.3)
_read_cache: dict[str, tuple[float, object]] = {}
READ_TTL_S = {"household": 5.0, "region": 60.0}      # a list (or a loop over its listings) reads them once


def _cached(name: str, read):
    import time
    now = time.monotonic()
    hit = _read_cache.get(name)
    if hit is None or now - hit[0] > READ_TTL_S[name]:
        hit = _read_cache[name] = (now, read())
    return hit[1]


def _household():
    """The household (app/appart/household.py), None when it cannot be read (the page then shows the former keys)."""
    def read():
        try:
            from appart import household
            return household.load()
        except Exception:  # noqa: BLE001  the backend is a separate program: no household = the former installation
            return None
    return _cached("household", read)


def _region() -> dict:
    def read():
        try:
            from appart import deploy
            return deploy.get().region()
        except Exception:  # noqa: BLE001
            return {}
    return _cached("region", read)


def map_lines(h=None) -> tuple[str, ...]:
    """Lines whose stations get a walking zone on the map: the household's `map.emphasis_lines`, else the region's;
    a former installation (no household at all) keeps the lines it always had (deploy.LEGACY_MAP)."""
    if MAP_LINES is not None:
        return tuple(MAP_LINES)
    h = h if h is not None else _household()
    lines = ((h.settings.get("map") or {}).get("emphasis_lines") if h else None)
    if lines is None and (h is None or h.source == "default"):
        try:
            from appart.deploy import LEGACY_MAP
            lines = LEGACY_MAP["emphasis_lines"]
        except Exception:  # noqa: BLE001
            lines = None
    if lines is None:
        lines = (_region().get("map") or {}).get("emphasis_lines")
    return tuple(lines or ())


def main_hub(region: dict | None = None) -> str | None:
    """The hub of the region preset with the highest weight (`[hubs.<name>] weight`), None without one."""
    if MAIN_HUB is not None:
        return MAIN_HUB
    hubs = (region if region is not None else _region()).get("hubs") or {}
    best = max(((float((v or {}).get("weight") or 0), k) for k, v in hubs.items()), default=(0.0, None))
    return best[1] if best[0] > 0 else None


def _primary(dests: list[dict], mode: str) -> dict | None:
    """household.Household.primary: first destination of `mode`, role score or cut first."""
    rows = [x for x in dests if x.get("mode") == mode]
    return next((x for x in rows if x.get("role") != "info"), rows[0] if rows else None)


def context(h=None) -> dict:
    """What `adapt` needs to know of the household, read once per list: {"dests", "drive", "transit", "hub"}.
    A former installation (no household configured, no destination) has the two former destinations `drive` and
    `paris` at geo_rev 1 (§6.5)."""
    h = h if h is not None else _household()
    region = _region()
    hub = main_hub(region)
    dests = [dict(x) for x in (h.destinations if h else [])]
    if not dests and (h is None or h.source == "default"):
        dests = [{"id": "drive", "label": None, "mode": "drive", "role": "score", "geo_rev": 1},
                 {"id": "paris", "label": hub, "mode": "transit", "role": "score", "geo_rev": 1}]
    ctx = {"dests": dests, "drive": _primary(dests, "drive"), "transit": _primary(dests, "transit"), "hub": hub}
    custom = _custom_served(h)
    if custom is not None:
        ctx["custom"] = custom
    return ctx


def _custom_served(h) -> dict | None:
    """{listing_id: {criterion id: value}} of the active custom criteria (docs/ARCHITECTURE-H.md §11.1.5), or None
    when the household has none (then no listing carries `custom`: the payload and the scores stay as before)."""
    if h is None or not any(c.get("state") == "active" for c in getattr(h, "custom", None) or []):
        return None
    from appart import customcrit
    from appart.db import connect_readonly
    path = main_db_path()
    if not path.exists():
        return {}
    conn = connect_readonly(path)
    try:
        return customcrit.served(conn, h) or {}
    finally:
        conn.close()


def custom_detail(source: str, source_id: str, h=None) -> dict:
    """`custom_detail` of one listing for api/listing (docs/ARCHITECTURE-H.md §11.1.5): {criterion id: {value, score,
    confidence, evidence, method, version, at}}. Empty when the household has no active custom criterion."""
    h = h if h is not None else _household()
    if h is None or not any(c.get("state") == "active" for c in getattr(h, "custom", None) or []):
        return {}
    from appart import customcrit
    from appart.db import connect_readonly
    path = main_db_path()
    if not path.exists():
        return {}
    conn = connect_readonly(path)
    try:
        row = conn.execute("SELECT id FROM listings WHERE source = ? AND source_id = ?", (source, str(source_id))).fetchone()
        return customcrit.detail(conn, h, row[0]) if row else {}
    finally:
        conn.close()


def _labelled(journeys: dict | None, label: str | None) -> dict | None:
    """The journeys of `l.paris.journeys` in their former shape (§6.3 alias): the last walk names the destination
    again and each summary ends with " → <label>" (static/js/journeyview.js reads `leg.to`)."""
    if not isinstance(journeys, dict) or not label:
        return journeys

    def fix(j):
        if not isinstance(j, dict):
            return j
        out = dict(j)
        if isinstance(j.get("legs"), list):
            out["legs"] = [{**{k: v for k, v in leg.items() if k != "to_dest"}, "to": label}
                          if isinstance(leg, dict) and leg.get("to_dest") else leg for leg in j["legs"]]
        if isinstance(j.get("summary"), str) and not j["summary"].endswith(f" → {label}"):
            out["summary"] = f"{j['summary']} → {label}"
        return out
    out = dict(journeys)
    for k, v in journeys.items():
        if isinstance(v, dict) and k not in ("headline",):
            out[k] = {per: fix(j) for per, j in v.items()} if all(isinstance(j, (dict, type(None))) for j in v.values()) else v
    return out


def _dest_rows(l: dict, f: dict) -> dict:
    """features_dest rows of the listing (readlayer `dest`); a listing read without them falls back on the former keys."""
    rows = l.get("dest")
    if isinstance(rows, dict):
        return rows
    from appart.db import dest_from_door, dest_from_workplace
    out = {}
    if isinstance(f.get("workplace"), dict):
        out["drive"] = {"mode": "drive", "geo_rev": 1, "data": dest_from_workplace(f["workplace"])}
    if isinstance(f.get("door_to_door"), dict):
        out["paris"] = {"mode": "transit", "geo_rev": 1, "data": dest_from_door(f["door_to_door"])}
    return out


def _dest_value(dst: dict, row: dict | None, f: dict, detail: bool = True) -> dict | None:
    """One entry of `dest` (§6.3): drive / bike {mode, mid, lo, hi, estimate}, transit {mode, door, complete} (+ the
    full `journeys` in the detail); None when not computed; "stale": True when the row predates the destination."""
    data = (row or {}).get("data")
    if not isinstance(data, dict):
        return None
    mode = dst.get("mode")
    if mode in ("drive", "bike"):
        if data.get("minutes") is None:
            return None
        # Every travel time is an estimate: even the routing engine applies an assumed rush-hour multiplier
        out = {"mode": mode, "mid": data["minutes"], "lo": data.get("minutes_min"), "hi": data.get("minutes_max"),
               "estimate": True}
        if detail:
            out["method"] = data.get("method")
    else:
        out = {"mode": mode, "door": _door(data), "complete": bool(f.get("transit_data_complete"))}
        if detail:
            out["journeys"] = data
    if (row.get("geo_rev") or 1) < (dst.get("geo_rev") or 1) or (row.get("mode") and row["mode"] != mode):
        out["stale"] = True
    return out


def adapt(l: dict, ctx: dict | None = None) -> dict:
    """Backend listing (readlayer dict) -> dashboard listing. Unknown stays None, never False. `ctx`: `context()`,
    read once by the caller of a whole list."""
    ctx = ctx if ctx is not None else context()
    f = l.get("features") or {}
    merged, summer, text = f.get("merged") or {}, f.get("summer") or {}, f.get("text") or {}
    loc, st, wp = f.get("location") or {}, f.get("stations") or {}, f.get("workplace") or {}

    rent_cc, rent_hc, charges = l.get("rent_cc"), l.get("rent_hc"), l.get("charges")
    if rent_cc is not None:
        rent, rent_basis = rent_cc, "cc"
    elif rent_hc is not None:
        rent, rent_basis = rent_hc + (charges or 0), ("cc" if charges else "hc")
    else:
        rent, rent_basis = None, None
    if rent_hc is None and rent_cc is not None and charges is not None:
        rent_hc = rent_cc - charges

    furnished = l.get("furnished")
    text_furn = _val(text.get("furnished"))
    if furnished is None:
        furnished = text_furn

    cap_val, cap_origin = _val(merged.get("rent_capped")), (merged.get("rent_capped") or {}).get("origin")
    category = l.get("housing_category")
    if category == "social" or (cap_val and "social" in str(cap_val)):
        cap_kind = "social"
    elif cap_val and cap_origin == "source":
        cap_kind = "intermediate"
    elif cap_val:
        cap_kind = "mention"
    else:
        cap_kind = None

    rows = _dest_rows(l, f)
    dest = {x["id"]: _dest_value(x, rows.get(x["id"]), f) for x in ctx["dests"]}
    drive = None                                  # alias of the primary drive destination (§6.3), former shape
    pd, pt = ctx["drive"], ctx["transit"]
    if pd and dest.get(pd["id"]):
        e = dest[pd["id"]]
        drive = {"mid": e["mid"], "lo": e["lo"], "hi": e["hi"], "method": e.get("method"), "loc_basis": loc.get("basis"),
                 # Every driving time is an estimate: even the routing engine applies an assumed rush-hour
                 # multiplier (owner decision). Set False here the day a measured time exists.
                 "estimate": True}
        if e.get("stale"):
            drive["stale"] = True
    te = dest.get(pt["id"]) if pt else None

    surface = l.get("surface")
    look = _optional("aesthetic", l, f)
    if isinstance(look, dict):
        look = look.get("score", look.get("value"))
    # the aesthetic estimate every listing carries (backend features.look) when there is no note of interior photos:
    # `basis` says what it rests on (absent = interior photos); `floor`: floor of the living areas, when known
    est = l.get("aesthetic_estimate") if isinstance(l.get("aesthetic_estimate"), dict) else {}
    look_basis = {"photos_partielles": "partiel", "texte": "texte", "regle": "regle", "programme": "programme"}.get(est.get("basis"))
    # lots of one new-build programme (backend features.programme): the note of the residence replaces the lot's own
    prog = l.get("programme") if isinstance(l.get("programme"), dict) else None
    if (look is None or prog) and isinstance(est.get("score"), (int, float)):
        look = est["score"]
    wood = l.get("wood_floor") if isinstance(l.get("wood_floor"), bool) else _optional("parquet", l, f)
    look_more = {k: v for k, v in (("basis", look_basis if look is not None else None), ("floor", l.get("floor_type")),
                                   ("lots", prog.get("lots") if prog and look_basis == "programme" else None)) if v}
    own_look = (prog.get("own") or {}).get("score") if prog else None
    prog_note = " ".join(str(x) for x in (est.get("note"), f"Cette annonce seule : {round(own_look * 100)} %." if isinstance(own_look, (int, float)) else None) if x) if prog else None
    ai = l.get("ai") if isinstance(l.get("ai"), dict) else None

    def ai_value(key):
        v = (ai or {}).get(key)
        v = v.get("value") if isinstance(v, dict) else None
        return None if v in (None, "", "unknown") else v
    look = min(1.0, max(0.0, float(look))) if isinstance(look, (int, float)) and not isinstance(look, bool) else None
    bedrooms = merged.get("bedrooms") or {}
    evidence = {k: (text.get(k) or {}).get("evidence") for k in
                ("parking", "cellar", "cooling", "top_floor", "through", "shutters", "rent_cap", "furnished")}
    out = {
        "key": f"{l['source']}:{l['source_id']}",
        "source": l["source"], "source_id": l["source_id"], "origin": l.get("origin"), "url": l.get("url"), "title": l.get("title"),
        "rent": rent, "rent_basis": rent_basis, "rent_cc": l.get("rent_cc"), "rent_hc": rent_hc,
        # rent stated without charges and no amount of charges: the read layer's ESTIMATED rent with charges (always
        # flagged, never mixed with the stated figures) and what it rests on {charges, per_m2, basis, of, n}
        "rent_cc_estimated": bool(l.get("rent_cc_estimated")), "rent_cc_estimate": _num(l.get("rent_cc_estimate")),
        "charges_estimate": l.get("charges_estimate") if isinstance(l.get("charges_estimate"), dict) else None,
        "charges": charges,
        # the number that counts: rent + charges + estimated energy, per month (None until the backend computes it)
        "energy_cost_month": _num(_new("energy_cost_month", l, f)), "total_cost_month": _num(_new("total_cost_month", l, f)),
        "total_cost_complete": _bool(_new("total_cost_complete", l, f)),
        "energy_cost_detail": _energy_detail(_new("energy_cost_detail", l, f)),
        "surface": surface, "rooms": l.get("rooms"),
        "surface_eff": _num(_new("surface_eff", l, f)), "surface_eff_detail": _surface_detail(_new("surface_eff_detail", l, f)),
        "outdoor": _outdoor(_new("outdoor", l, f)), "layout": _layout(_new("layout", l, f)),
        # "unknown-suspect": the ad may be a "demande de location" (backend features/adkind.py); None for an offer.
        # The wanted ads themselves never arrive here: the read layer leaves them out.
        "ad_kind": l.get("ad_kind") if l.get("ad_kind") not in (None, "offer") else None,
        "ad_kind_reason": str(l["ad_kind_reason"])[:200] if l.get("ad_kind_reason") and l.get("ad_kind") not in (None, "offer") else None,
        # reserved through an employer-funded scheme (backend features/employer.py): "reserved" (Action Logement, the
        # tenant must work for a contributing private company) | "probable" (Foncière Logement's barème) | None;
        # the reason quotes the sentence of the ad. The hard cuts "employer" / "employer_probable" read them.
        "employer_scheme": l.get("employer_scheme") if l.get("employer_scheme") in ("reserved", "probable") else None,
        "employer_scheme_reason": str(l["employer_scheme_reason"])[:200] if l.get("employer_scheme_reason") and l.get("employer_scheme") in ("reserved", "probable") else None,
        "room_only": _bool(_new("room_only", l, f)),          # True: only a room of a shared flat is rented; False: the whole dwelling
        "room_only_reason": str(l["room_only_reason"])[:300] if l.get("room_only_reason") else None,
        "bedrooms": bedrooms.get("value") if bedrooms else l.get("bedrooms"),
        "bedrooms_origin": bedrooms.get("origin"),
        "office": (text.get("rooms") or {}).get("office"),
        "flat_sharing": _val(text.get("flat_sharing")),          # 'yes' (mentioned or allowed) | 'no' | None
        "city": l.get("city"), "postal_code": l.get("postal_code"), "address": l.get("address"),
        "lat": loc.get("lat", l.get("lat")), "lon": loc.get("lon", l.get("lon")),
        "loc_precision_m": loc.get("precision_m", l.get("geo_precision_m")),
        "loc_basis": loc.get("basis"),            # exact | blurred | city_level | commune_centroid | none
        "floor": l.get("floor"), "floors": l.get("floors_in_building"), "elevator": l.get("elevator"),
        "parking": _val(merged.get("parking")) if merged else (l.get("parking") if l.get("parking") in ("yes", "no") else None),
        "parking_rent": l.get("parking_rent"),
        "cellar": _tri(_val(merged.get("cellar"))) if merged else _tri(l.get("cellar")),
        "balcony": l.get("balcony"), "terrace": l.get("terrace"),
        "furnished": furnished, "furnished_doubt": bool(merged.get("furnished_contradiction")),
        "dpe": (l.get("dpe") or "").strip().upper()[:1] or None, "ges": l.get("ges"),
        "floor_note": l.get("floor_note") or None,          # detail only: the other rooms' floor, or the residence's verdict
        "year_built": l.get("year_built"), "heating": l.get("heating"), "exposure": _val(summer.get("exposure")),
        "description": l.get("description"), "photos": _photos(l.get("photos")), "photo_count": len(_photos(l.get("photos"))),
        # mail sources only: the one picture quoted by the alert e-mail (never fetched here; the page shows it when there is no photo)
        "thumbnail_url": (_photos([l.get("thumbnail_url")]) or [None])[0],
        # what each photo is, when it is not an ordinary photo (backend "Photo kinds": the floor plan comes first):
        # detail only. `plan`: the card's gallery (the flat's merged one when there is one) opens on the dwelling's plan
        "photos_kinds": (lambda k: k if any(k) else None)(_kinds(l.get("photos"), l.get("photos_kinds"))),
        "plan": _plan_first([e.get("kind") for e in l["photos_merged"] if isinstance(e, dict)] if isinstance(l.get("photos_merged"), list) and l["photos_merged"]
                            else _kinds(l.get("photos"), l.get("photos_kinds"))),
        # leboncoin / seloger: has the ad page itself been captured and merged (True), or is the listing still known by a
        # search card or an alert e-mail only (False: "fiche incomplète")? None for the collected sites.
        "detail_complete": bool(l.get("detail_fetched_at")) if l.get("source") in CARD_SOURCES else None,
        "published_at": l.get("published_at"), "available_at": l.get("available_at"),
        "agency": l.get("agency_name"), "property_type": l.get("property_type"),
        # what the search box finds an ad by (static/js/search.js): the advertiser's own reference and, Jinka only, the id
        # on the site the ad was taken from; None when the site's own id (source_id, always sent) already holds it (size budget)
        "ref": _ref_beyond(l.get("reference"), l["source_id"]),
        "origin_id": _ref_beyond(l.get("origin_id"), l["source_id"], l.get("reference")),
        "status": l.get("status"), "first_seen": l.get("first_seen_at"), "last_seen": l.get("last_seen_at"),
        "missing_since": l.get("missing_since"), "removed_at": l.get("removed_at"),
        "dup_group": l.get("dup_group"), "dup": _dup(l.get("dup")),
        **_merged(l),                             # merged gallery of the flat (several publications): the card's photos
        "dest": dest,
        "paris": _paris(f, (te or {}).get("door"), _labelled((te or {}).get("journeys"), (pt or {}).get("label") or ctx.get("hub")),
                        transit=bool(te)),
        "area": _area(f),
        "drive": drive,
        "summer": {
            "ac": _val(summer.get("air_conditioning")) if summer else l.get("air_conditioning"),
            "ac_kind": summer.get("cooling_kind"),
            "top_floor": _val(summer.get("top_floor")),
            "through": True if (_val(summer.get("through")) or summer.get("multi_exposure")) else _val(summer.get("through")),
            "shutters": _val(summer.get("shutters")),
        },
        "aesthetic": {"score": look, "parquet": _yn(wood),          # `parquet`: a wood-look floor (parquet or laminate)
                      "renovated_or_recent": _yn(_optional("renovated_or_recent", l, f)), **look_more},
        # AI sheet (an opinion written by a language model): only what the page shows; None when not enriched
        "ai": {"summary": ai.get("summary_fr") or None, "flooring": ai_value("flooring"), "living_room": ai_value("living_room"),
               "kitchen": ai_value("kitchen_layout"), "office": ai_value("second_room_office"),
               "aesthetic_note": " ".join(x for x in (prog_note, (ai.get("aesthetic") or {}).get("justification") if isinstance(ai.get("aesthetic"), dict) else None) if x) or None,
               "questions": [str(q) for q in ai.get("questions_for_visit") or [] if q][:12],
               "red_flags": [{"flag": str(r.get("flag") or ""), "evidence": str(r.get("evidence") or "")}
                             for r in ai.get("red_flags") or [] if isinstance(r, dict) and r.get("flag")][:12]} if ai else None,
        "capped": {"kind": cap_kind, "label": cap_val, "category": category},
        "cap": plafonds().cap(surface, l.get("insee"), l.get("city")),
        "price_history": [{"at": p.get("at"), "rent_cc": p.get("rent_cc"), "rent_hc": p.get("rent_hc"),
                           "charges": p.get("charges")} for p in l.get("price_history") or []],
        "evidence": {k: v for k, v in evidence.items() if v},
        "has_features": bool(f),
        # custom criteria (lot H §11.1.5): only when the household has active ones; absent key = not evaluated
        **({"custom": dict(ctx["custom"].get(l.get("id")) or {})} if "custom" in ctx else {}),
    }
    if l.get("deal") == "buy":
        out.update(_sale(l))
    return out


SALE_KINDS = ("standard", "viager", "occupied", "bare_ownership", "auction", "share")
# Keys of a sale that are its rent's on a rental: always null on a sale (docs/ARCHITECTURE-H.md §11.2.3).
RENT_KEYS = ("rent", "rent_basis", "rent_cc", "rent_hc", "charges", "total_cost_month", "capped", "cap")


def _sale(l: dict) -> dict:
    """What a SALE carries on top of the shape of a rental (docs/ARCHITECTURE-H.md §11.2.3), its rent keys at null.
    A rental never gets any of these keys: its served shape, and the lean list, stay exactly as before lot H."""
    price, surface = _num(l.get("price")), _num(l.get("surface"))
    sk = l.get("sale_kind") if l.get("sale_kind") in SALE_KINDS else None
    return {
        **{k: None for k in RENT_KEYS},
        "deal": "buy", "price": price, "price_kind": "sale" if price is not None else None,
        "price_m2": round(price / surface) if price and surface else None,
        "fees": {"payer": l.get("fees_payer") if l.get("fees_payer") in ("buyer", "seller") else None,
                 "pct": _num(l.get("fees_pct")), "price_excl": _num(l.get("price_excl_fees"))},
        "condo_fees_year": _num(l.get("condo_fees_year")), "property_tax_year": _num(l.get("property_tax_year")),
        "condo": {"lots": l.get("condo_lots") if isinstance(l.get("condo_lots"), int) else None,
                  "procedure": _bool(l.get("condo_procedure"))},
        "new_build": _bool(l.get("new_build")),
        "sale_kind": sk, "sale_kind_reason": str(l["sale_kind_reason"])[:200] if sk and sk != "standard" and l.get("sale_kind_reason") else None,
        "price_history": [{"at": p.get("at"), "price": p.get("price")} for p in l.get("price_history") or []],
    }


# Keys a SALE adds to the slim list (the card, the cost and the cuts of the page read them on every listing).
SALE_SLIM_KEYS = ("deal", "price", "price_kind", "price_m2", "fees", "condo_fees_year", "property_tax_year", "condo",
                  "new_build", "sale_kind")


# ---------------------------------------------------------------- slim shape for the list
SLIM_KEYS = ("key", "source", "source_id", "origin", "url", "title", "rent", "rent_basis", "rent_cc", "rent_hc", "charges", "surface", "rooms",
             "energy_cost_month", "total_cost_month", "total_cost_complete", "surface_eff", "outdoor", "layout", "room_only", "room_only_reason", "balcony", "terrace",
             "bedrooms", "city", "postal_code", "address", "lat", "lon", "loc_precision_m", "loc_basis", "parking", "cellar", "furnished",
             "furnished_doubt", "flat_sharing", "dpe", "year_built", "agency", "ref", "origin_id", "photo_count", "status", "first_seen", "last_seen", "removed_at",
             "dup_group", "dup", "floor", "drive", "summer", "aesthetic", "capped", "cap", "has_features", "code", "thumbnail_url",
             "published_at", "entry", "entry_basis", "detail_complete",
             "rent_cc_estimated", "rent_cc_estimate", "charges_estimate")
SLIM_PHOTOS = 8


def merged_slim(d: dict) -> dict:
    """What the LIST says of the merged gallery: its size, with the primary publication only (the one the card shows).
    The photos themselves stay out of the list (it must stay light): the page fetches the full listing at the first
    use of the card's carousel, as it does for the detail."""
    first = d.get("photos_merged") and (d.get("dup") or {}).get("primary")
    loose = first and d.get("photo_count_main") != d.get("photo_count_merged")       # photos not compared, counted apart
    return {"photo_count_merged": d.get("photo_count_merged") if first else None,
            "photo_count_main": d.get("photo_count_main") if loose else None,
            "photo_count_hidden": (d.get("photo_count_hidden") or None) if loose else None}


def slim_dest(dest: dict | None) -> dict:
    """`dest` as the list carries it: no full journeys, no method (§6.3)."""
    return {k: ({x: y for x, y in v.items() if x not in ("journeys", "method")} if isinstance(v, dict) else v)
            for k, v in (dest or {}).items()}


def slim(d: dict, hub: str | None = ...) -> dict:
    """What the list, the map, the scoring and the duels need, and nothing else: the phone must not download the
    descriptions, every photo URL, the histories and the full transit breakdowns of several hundred listings.
    The detail view fetches the full object (GET api/listing?key=...)."""
    out = {k: d.get(k) for k in SLIM_KEYS}
    out["photos"] = (d.get("photos") or [])[:SLIM_PHOTOS]
    # merged gallery of the flat: its first photos travel with the PRIMARY publication only (the one the card shows)
    out.update({k: v for k, v in merged_slim(d).items() if v is not None})      # absent = none (the list stays light)
    out["ai"] = {"summary": d["ai"].get("summary")} if d.get("ai") else None
    out["dest"] = slim_dest(d.get("dest"))
    if "custom" in d:                             # custom criteria (lot H): only when the household has active ones
        out["custom"] = d["custom"]
    if d.get("deal") == "buy":                    # a sale (lot H §11.2.3); a rental gets none of these keys
        out.update({k: d.get(k) for k in SALE_SLIM_KEYS})
        if d.get("sale_kind_reason"):             # only when not a plain sale (size budget): the cut and its reason
            out["sale_kind_reason"] = d["sale_kind_reason"]
    out["slim"] = True
    if d.get("ad_kind"):                          # only when not a plain offer (size budget): the card's badge "demande de location ?"
        out["ad_kind"] = d["ad_kind"]
    if d.get("employer_scheme"):                  # only when flagged (size budget): the hard cut, its reason and the badge
        out["employer_scheme"] = d["employer_scheme"]
        if d.get("employer_scheme_reason"):
            out["employer_scheme_reason"] = d["employer_scheme_reason"]
    if d.get("plan"):                             # one tiny boolean for the "Avec plan" filter and the label of the first photo; absent = no
        out["plan"] = True
    if out.get("room_only") is not True:          # the reason is only shown with "chambre en colocation" (size budget)
        out["room_only_reason"] = None
    ae = out.get("aesthetic") or {}
    if ae.get("parquet") == "yes" and "floor" in ae:      # the list only needs a floor that is not wood-look (size budget)
        out["aesthetic"] = {k: v for k, v in ae.items() if k != "floor"}
    p = d.get("paris")
    if p:
        main = main_hub() if hub is ... else hub
        hubs = {}
        for hub, modes in p["hubs"].items():      # full option for the default destination, minutes only for the others
            hubs[hub] = {mode: {per: (o if hub == main else {"min": o["min"]}) if o else None for per, o in periods.items()} for mode, periods in modes.items()}
        out["paris"] = {"complete": p["complete"], "hubs": hubs, "stations": []}
        if p.get("door"):
            # the journey numbers replace the station option of the main destination: its minutes stay (size budget)
            out["paris"]["door"] = p["door"]
            out["paris"]["hubs"] = {hub: {mode: {per: ({"min": o["min"]} if o else None) for per, o in periods.items()} for mode, periods in modes.items()}
                                    for hub, modes in p["hubs"].items()}
    else:
        out["paris"] = None
    a = d.get("area") or {}
    sf = a.get("safety") or {}
    keep = lambda c: {"ratio": c["ratio"], "band": c["band"], "label": c["label"], "reliable": c["reliable"]} if c else None
    shop = lambda s_: {"walk_min": s_["walk_min"], "unverified": s_["unverified"], "kind": s_.get("kind")} if s_ else None
    # "life" (neighbourhood liveliness) is no longer scored nor shown on the cards: it stays in the detail only
    out["area"] = {"safety": {"violence": keep(sf.get("violence")), "property": keep(sf.get("property"))},
                   "supermarket": shop(a.get("supermarket")), "superette": shop(a.get("superette")), "pharmacy": shop(a.get("pharmacy"))}
    return out


# ---------------------------------------------------------------- lean list: the FIRST payload (api/listings?v=3)
# WHAT BELONGS IN THE LIST. A phone on mobile data downloads it before anything is drawn, so a field travels in it
# only when the list, the map, the filters, the sorts or the scoring read it on EVERY listing before a card is opened:
# the figures the formula scores, what a card prints (price, facts, city, AI summary, badges, first photos), the
# position, the dates. Everything else stays in the detail (GET api/listing?key=): descriptions, every further photo,
# histories, evidence, station tables, the reasons behind a figure. A new field goes to `adapt` (detail) first; it is
# added to SLIM_KEYS only if a card or the formula needs it, as a number or a short code, never as free text.
# tests/test_api.py holds the budget, PER LISTING as well as in total: a growing base does not break it, a fat field does.
#
# The lean list is the slim list, lossless for what the page reads, made smaller in five ways:
#   1. a key whose value is null is left out, in the listing and in its sub-objects; the answer carries `shape`
#      ({"": [top-level keys], "outdoor": [...], "area.safety": [...]}) and the page puts the nulls back (store.js);
#   2. at most LEAN_PHOTOS photo addresses (`photo_count` says how many there are): the card's carousel, the viewer
#      and the comparison fetch the others with the full listing at their first use, as merged galleries already do;
#   3. the minutes to every hub of the older station model (60 numbers per listing) leave the listings that have a
#      computed door-to-door journey: only a formula that weighs another hub than the main one reads them, and the page then
#      asks for them once (`?v=3&part=hubs`); a listing without a journey keeps them;
#   4. text and duplicates nobody reads in the list: `key` (= source:source_id), `slim`, the thumbnail of a listing
#      that has photos, the reason of a sofa that fits or is unknown, how the driving time was computed, the AI summary
#      of a publication that is not the one its card shows;
#   5. the flats no profile sees by default travel in a second answer (`?v=3&part=rest`) the page asks for right after
#      its first paint: see `deferred_keys`.
LEAN_VERSION = 3    # §6.3: v=3 carries `dest` (static/js/store.js asks for ?v=3); a page that asks for an
                    # older version gets the slim list, every listing in full
LEAN_PHOTOS = 3
LEAN_OPAQUE = ("paris", "dest", "custom")    # sub-objects sent as they are: no null left out, not in `shape`
                                              # (dest: null = not computed yet, the key must stay; custom: null =
                                              # evaluated, unknown, while an absent key = not evaluated)


def _lean_paris(p: dict | None) -> dict | None:
    if not p:
        return None
    out = {k: v for k, v in p.items() if k != "stations"}       # always [] in the list: the page puts it back
    if p.get("door"):
        out.pop("hubs", None)                                    # asked for when a formula needs them (part=hubs)
    return out


def _sofa_no(l: dict) -> bool:
    return isinstance(l.get("layout"), dict) and l["layout"].get("living_fits_sofa") is False


def lean(s: dict, summary: bool = True, reason: bool = False) -> dict:
    """Slim listing -> lean listing, nulls still in (see `lean_strip`). summary=False: a publication that is not the
    one its card shows, when that one has its own summary. reason=True: another publication of the same flat says
    the sofa does not fit (the card of the flat then shows a reason, which may be this publication's)."""
    out = {k: v for k, v in s.items() if k not in ("key", "slim")}
    photos = s.get("photos") or []
    out["photos"] = photos[:LEAN_PHOTOS]
    if photos and s.get("thumbnail_url") not in out["photos"]:
        out["thumbnail_url"] = None              # only read when there is no photo, or to tell it from the real photos
    lay = out.get("layout")
    if isinstance(lay, dict) and lay.get("living_reason") and not reason and not _sofa_no(s):
        out["layout"] = {**lay, "living_reason": None}           # the list shows it with "canapé : trop juste" only
    if isinstance(out.get("drive"), dict):
        out["drive"] = {k: v for k, v in out["drive"].items() if k not in ("method", "loc_basis")}
    if not summary:
        out["ai"] = None
    out["paris"] = _lean_paris(s.get("paris"))
    return out


def lean_shape(listings: list[dict]) -> dict:
    """Every key of the lean listings and of their sub-objects, by dotted path ("" = the listing itself)."""
    shape: dict[str, dict] = {}

    def walk(o: dict, path: str):
        keys = shape.setdefault(path, {})
        for k, v in o.items():
            keys[k] = True
            if isinstance(v, dict) and not (path == "" and k in LEAN_OPAQUE):
                walk(v, f"{path}.{k}" if path else k)
    for l in listings:
        walk(l, "")
    return {path: list(keys) for path, keys in shape.items()}


def lean_strip(o: dict, top: bool = True) -> dict:
    """The same object without its null values (sub-objects included, lists and LEAN_OPAQUE left as they are)."""
    return {k: (lean_strip(v, False) if isinstance(v, dict) and not (top and k in LEAN_OPAQUE) else v)
            for k, v in o.items() if v is not None}


def _isnum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _threshold(cuts: dict, name: str, bound: str):
    """The bound of a hard cut that is switched on, else None (a cut the server cannot read never defers anything)."""
    c = cuts.get(name) if isinstance(cuts, dict) else None
    if not isinstance(c, dict) or c.get("on") is not True:
        return None
    return c[bound] if _isnum(c.get(bound)) else None


def surely_cut(members: list[dict], cuts: dict) -> bool:
    """True when one of the PLAIN hard cuts of the page's formula (static/js/scoring.js, hardCuts: furnished, rent,
    surface, rooms, drive, employer schemes) excludes this flat whatever its publications say and whichever of them the card shows.
    The page merges the publications (the one shown, its unknown fields filled from the others), so a cut counts
    only when EVERY publication that knows the value is on the wrong side of the bound, and one at least knows it.
    The other cuts (price per m², layout, Paris...) are never read here: such a flat simply travels in the first part."""
    def known(key):
        return [m[key] for m in members if _isnum(m.get(key))]
    if any(m.get("deal") == "buy" for m in members):
        # a sale (lot H §11.2.3): the rental cuts of a formula (furnished, rent, employer schemes) do not apply; its
        # price cut counts only when the stored formula holds it switched on (the page's default comes from the
        # household's thresholds, which this guess does not read)
        top = _threshold(cuts, "price", "max")
        prices = known("price")
        if top is not None and prices and min(prices) > top:
            return True
        return _surely_cut_common(members, cuts, known)
    c = cuts.get("furnished") if isinstance(cuts, dict) else None
    if isinstance(c, dict) and c.get("on") is True:
        said = [m.get("furnished") for m in members if m.get("furnished") is not None]
        if said and all(v is True for v in said):
            return True
    # housing reserved through Action Logement: the page fills the flag of the publication shown from the others, so
    # the flat is cut when one publication at least is flagged and every flag found is one the formula cuts
    on = {k: isinstance(cuts, dict) and isinstance(cuts.get(n), dict) and cuts[n].get("on") is True
          for k, n in (("reserved", "employer"), ("probable", "employer_probable"))}
    flags = [m.get("employer_scheme") for m in members if m.get("employer_scheme") in on]
    if flags and all(on[v] for v in flags):
        return True
    top = _threshold(cuts, "rent", "max")
    if top is not None:                           # every figure the page may take for the rent is over the bound
        rents = [v for m in members for v in (m.get("rent"), m.get("rent_cc"), m.get("rent_cc_estimate")) if _isnum(v)]
        if rents and min(rents) > top:
            return True
    return _surely_cut_common(members, cuts, known)


def _surely_cut_common(members: list[dict], cuts: dict, known) -> bool:
    """The plain cuts of `surely_cut` that hold for either kind: surface, rooms, drive."""
    for key in ("surface", "rooms"):
        low = _threshold(cuts, key, "min")
        if low is not None and known(key) and max(known(key)) < low:
            return True
    top, margin = _threshold(cuts, "drive", "max"), _threshold(cuts, "drive", "margin")
    if top is not None and margin is not None:    # beyond the "trajet incertain" margin, for every publication placed
        margin = max(0, margin)
        drives = [m["drive"] for m in members if m.get("drive") is not None]
        if drives and all(isinstance(d, dict) and _isnum(d.get("mid")) and d["mid"] > top + margin for d in drives):
            return True
    return False


def deferred_keys(listings: list[dict], formulas: list[dict] | None, pinned=()) -> set[str]:
    """Keys of the listings of the SECOND part of the lean list: whole flats (every publication of a duplicate group)
    that no profile sees by default.
      - withdrawn flats (every publication removed): hidden unless "Retirées affichées";
      - flats that a plain hard cut excludes for EVERY stored formula (`formulas`: the settings of each profile and
        the shared ones; None when the server cannot read them all: nothing is deferred on cuts then).
    Never a flat somebody starred, annotated or gave a status (`pinned`: their keys): the favourites, the comparison
    and the follow-up read those at once.
    The hard cuts live in the page and are per profile, so this split is only a conservative guess at what the
    first paint shows; it is never trusted for more: the page ALWAYS asks for the second part right after its first
    paint and counts, filters, maps and compares on every listing once it is in. A wrong guess costs a card that
    appears a second later, never a missing one."""
    pinned = set(pinned)
    groups: dict[str, list[dict]] = {}
    for l in listings:
        groups.setdefault(l.get("dup_group") or l["key"], []).append(l)
    out: set[str] = set()
    for members in groups.values():
        if any(m["key"] in pinned for m in members):
            continue
        gone = all(m.get("status") == "removed" for m in members)
        if gone or (formulas and all(surely_cut(members, (f or {}).get("cuts") or {}) for f in formulas)):
            out.update(m["key"] for m in members)
    return out


def lean_parts(slim_listings: list[dict], later=()) -> dict:
    """{"shape", "first": [...], "rest": [...], "hubs": {key: hubs}} from the slim listings; `later`: the keys of the
    second part (`deferred_keys`)."""
    groups: dict[str, list[dict]] = {}
    for l in slim_listings:
        groups.setdefault(l.get("dup_group") or l["key"], []).append(l)
    quiet: set[str] = set()                      # publications whose summary the card never shows
    tight: set[str] = set()                      # publications of a flat whose sofa does not fit, for one of them at least
    for members in groups.values():
        if any(_sofa_no(m) for m in members):
            tight.update(m["key"] for m in members)
        shown = [m for m in members if (m.get("dup") or {}).get("primary")]
        if len(members) > 1 and len(shown) == 1 and (shown[0].get("ai") or {}).get("summary"):
            quiet.update(m["key"] for m in members if m is not shown[0])
    later = set(later)
    full = [(l["key"], lean(l, summary=l["key"] not in quiet, reason=l["key"] in tight)) for l in slim_listings]
    return {"shape": lean_shape([l for _, l in full]),
            "first": [lean_strip(l) for k, l in full if k not in later],
            "rest": [lean_strip(l) for k, l in full if k in later],
            "hubs": {l["key"]: l["paris"]["hubs"] for l in slim_listings if l.get("paris") and l["paris"].get("door") and l["paris"].get("hubs")}}


def fold(s: str) -> str:
    """Text as the search compares it (same as foldText in static/js/search.js): lower case, no accents, hyphens,
    apostrophes and other punctuation turned into spaces, spaces collapsed."""
    s = "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if not unicodedata.combining(c))
    s = s.replace("œ", "oe").replace("æ", "ae")
    return " ".join(re.sub(r"[^0-9a-z]+", " ", s).split())


_SAINT = {"st": "(?:st|saint)", "ste": "(?:ste|sainte)"}
_THOUSANDS = re.compile(r"(?<![0-9])[0-9]{1,3}(?: [0-9]{3})+(?![0-9])")


def num_text(folded: str) -> str:
    """Folded text with its thousands separators taken out ("1 450" -> "1450"), for whole-number matching."""
    return _THOUSANDS.sub(lambda m: m.group(0).replace(" ", ""), folded)


def _phrase(word: str):
    """One word of the query ("saint-germain" = two words in a row) -> (regular expression on folded text, is a number);
    "st" / "ste" also stand for "saint" / "sainte". A number ("90") is a whole number in the text: "90 m2", "90m2",
    not "1900" nor "190", and it is compared to the text without thousands separators."""
    parts = fold(word).split()
    if not parts:
        return None
    if len(parts) == 1 and parts[0].isdigit():
        return re.compile(rf"(?:^| ){parts[0]}(?![0-9])"), True
    return re.compile(r"\s".join(_SAINT.get(p, re.escape(p)) for p in parts)), False


def search_words(listings: list[dict], q: str) -> dict[str, list[str]]:
    """{word of q: keys of the listings whose title, description, city, agency or address contain it} (case,
    accents, hyphens and apostrophes ignored; a number as a whole number). The page combines them with what it
    matches itself (an exact rent, a reference): static/js/search.js."""
    words = {w: r for w in dict.fromkeys(str(q).split()) if (r := _phrase(w))}
    out: dict[str, list[str]] = {w: [] for w in words}
    if not words:
        return out
    numbers = any(n for _, n in words.values())
    for l in listings:
        text = fold(" ".join(str(l.get(k) or "") for k in ("title", "description", "city", "postal_code", "agency", "address", "source")))
        nums = num_text(text) if numbers else text
        for w, (r, n) in words.items():
            if r.search(nums if n else text):
                out[w].append(l["key"])
    return out


def search(listings: list[dict], q: str) -> list[str]:
    """Keys of the listings that contain every word of q (see `search_words`)."""
    per = search_words(listings, q)
    if not per:
        return []
    common = set.intersection(*(set(v) for v in per.values()))
    return [l["key"] for l in listings if l["key"] in common]


# ---------------------------------------------------------------- loading
MAIL_KINDS = {"lbc_alert": "leboncoin", "seloger_alert": "seloger"}      # mail_messages.kind -> listings.source


def _mail_alerts(conn) -> dict:
    """Date of the last alert e-mail per mail-fed site: {"leboncoin": iso | None, "seloger": iso | None}.
    The freshness card of the page shows it; a database without the mailbox table gives None everywhere."""
    out = {site: None for site in MAIL_KINDS.values()}
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='mail_messages'").fetchone():
            for kind, last in conn.execute("SELECT kind, MAX(date) FROM mail_messages WHERE dup_of IS NULL GROUP BY kind"):
                if kind in MAIL_KINDS:
                    out[MAIL_KINDS[kind]] = last
    except sqlite3.Error:
        pass
    return out


def _coverage(conn) -> dict:
    """First COMPLETE coverage of each source, as an ISO date: the end of its first successful collection run that read
    every search page, or of the first complete walk of a search by the browser extension (leboncoin, seloger).
    A source without one is absent. Evidence only: every table is optional and read as it is."""
    out: dict[str, str] = {}

    def note(source, at):
        if source and at and (source not in out or at < out[source]):
            out[source] = at
    try:
        for source, at in conn.execute("SELECT source, MIN(finished_at) FROM runs WHERE status='ok' AND search_complete=1 GROUP BY source"):
            note(source, at)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='walk_log'").fetchone():
            # the END of the walk (reception of its summary), not its first page: what it reads on the way is the stock
            for source, at in conn.execute("SELECT site, MIN(COALESCE(received_at, walk_at)) FROM walk_log WHERE outcome='applied' GROUP BY site"):
                note(source, at)
    except sqlite3.Error:
        pass
    try:
        path = dash_db_path()
        if path.exists():
            dconn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                if dconn.execute("SELECT 1 FROM sqlite_master WHERE name='capture_walks'").fetchone():
                    for source, at in dconn.execute("SELECT site, MIN(COALESCE(ended_at, received_at)) FROM capture_walks WHERE complete=1 GROUP BY site"):
                        note(source, at)
            finally:
                dconn.close()
    except sqlite3.Error:
        pass
    return out


def load() -> dict:
    """{"db": {"present", "error"}, "listings": [...], "sources": [...]}; never raises on a missing/empty db."""
    path = main_db_path()
    out = {"db": {"present": path.exists(), "error": None}, "listings": [], "sources": []}
    if not path.exists():
        return out
    try:
        from appart import readlayer                      # backend read layer (read-only connection)
        from appart.db import connect_readonly
        ctx = context()                                   # the household, read once for the whole list
        h = _household()                                  # its kind of search: only those listings (lot H §11.2)
        out["listings"] = [adapt(l, ctx) for l in readlayer.load_listings(path, kind=h.kind if h else "rent")]
        conn = connect_readonly(path)
        try:
            for s in readlayer.source_status(conn):
                last = s.get("last_run") or {}
                out["sources"].append({"source": s["source"], "last_ok_at": s.get("last_ok_at"),
                                       "last_run_at": last.get("finished_at") or last.get("started_at"),
                                       "last_run_status": last.get("status"), "counts": s.get("counts"),
                                       "last_error": s.get("last_error")})
            out["mail"] = _mail_alerts(conn)
            out["coverage"] = _coverage(conn)
        finally:
            conn.close()
        from . import market
        market.classify(out["listings"], out.get("coverage"))      # entry: initial stock or new since we watch (market.py)
    except Exception as e:  # noqa: BLE001  the backend is a separate program: any failure becomes an explicit error state
        out["db"]["error"] = f"{type(e).__name__}: {e}"
    return out


LEGACY_WORKPLACE_FILE = "workplace.json"         # §6.5 fallback: a former installation without household destination


def reference() -> dict:
    """Stations of the map and the destinations. Every station is returned with `walk_zone` true for the lines of
    the household's `map.emphasis_lines` (those have walking zones); the page shows these plus the stations its
    listings really use. `workplace`: the primary drive destination in its former shape (pages in cache, §6.3)."""
    out = {"stations": [], "destinations": [], "workplace": None}
    h = _household()
    emphasis = map_lines(h)
    dests = [x for x in (h.destinations if h else []) if x.get("lat") is not None and x.get("lon") is not None]
    out["destinations"] = [{"id": x["id"], "label": x.get("label"), "lat": float(x["lat"]), "lon": float(x["lon"]),
                            "mode": x.get("mode")} for x in dests]
    pd = _primary(dests, "drive")
    if pd:
        out["workplace"] = {"lat": float(pd["lat"]), "lon": float(pd["lon"]), "label": pd.get("label") or "Travail"}
    try:
        for s in json.loads((data_dir() / "stations.json").read_text(encoding="utf-8"))["stations"]:
            lines = [x["line"] for x in s.get("lines", []) if x.get("line")]
            if lines:
                out["stations"].append({"id": s.get("id"), "name": s["name"], "lat": s["lat"], "lon": s["lon"], "lines": lines,
                                        "walk_zone": any(x in emphasis for x in lines)})
        if out["workplace"] is None and not dests:
            w = json.loads((data_dir() / LEGACY_WORKPLACE_FILE).read_text(encoding="utf-8"))
            out["workplace"] = {"lat": float(w["lat"]), "lon": float(w["lon"]), "label": w.get("commune") or "Travail"}
            out["destinations"] = [{"id": "drive", "label": out["workplace"]["label"], "lat": out["workplace"]["lat"],
                                    "lon": out["workplace"]["lon"], "mode": "drive"}]
    except (OSError, KeyError, ValueError) as e:
        out["error"] = str(e)
    return out


_geo_cache: dict[str, tuple[float, dict]] = {}


_bus_cache: dict = {}


def bus_lines(ids: list[str]) -> dict:
    """The bus lines of the given GTFS route ids (data/bus_lines.geojson, built by data/build/build_bus_lines.py):
    {"available": bool, "geojson": FeatureCollection}. At most 40 lines per call; unknown ids are ignored."""
    path = data_dir() / "bus_lines.geojson"
    try:
        mtime = path.stat().st_mtime
        if _bus_cache.get("mtime") != mtime:
            feats = json.loads(path.read_text(encoding="utf-8"))["features"]
            _bus_cache.update(mtime=mtime, by_id={f["properties"]["id"]: f for f in feats})
        by_id = _bus_cache["by_id"]
        return {"available": True, "geojson": {"type": "FeatureCollection", "features": [by_id[i] for i in dict.fromkeys(ids[:40]) if i in by_id]}}
    except (OSError, ValueError, KeyError) as e:
        return {"available": False, "geojson": {"type": "FeatureCollection", "features": []}, "reason": type(e).__name__}


def geo(kind: str) -> dict:
    """Travel-time zones generated by the routing agent: {"available": bool, "geojson": FeatureCollection | None}.
    A missing or unreadable file gives available=False (the map hides the layer and says so)."""
    path = data_dir() / DATA_GEO_FILES[kind] if kind in DATA_GEO_FILES else geo_dir() / GEO_FILES[kind]
    try:
        mtime = path.stat().st_mtime
        hit = _geo_cache.get(str(path))
        if not hit or hit[0] != mtime:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("type") != "FeatureCollection" or not data.get("features"):
                raise ValueError("empty or not a FeatureCollection")
            _geo_cache[str(path)] = (mtime, data)
        return {"available": True, "geojson": _geo_cache[str(path)][1]}
    except (OSError, ValueError) as e:
        return {"available": False, "geojson": None, "reason": type(e).__name__}
