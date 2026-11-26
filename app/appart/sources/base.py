"""Common types of the collectors."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import deal
from ..config import Config
from ..store import Check  # noqa: F401  (re-exported for the sources)


@dataclass
class Item:
    """One listing as found in a search answer."""
    source_id: str
    record: dict                 # normalized fields known from the search answer (partial)
    raw: dict                    # the source's own object
    sig: str                     # changes when the search-level data changes -> detail page re-read
    scope: bool | None = None    # True in scope, False out of scope, None = only the detail page can tell
    scope_reason: str | None = None


@dataclass
class SearchResult:
    items: list[Item] = field(default_factory=list)
    complete: bool = True        # False as soon as one search page could not be read in full
    errors: list[str] = field(default_factory=list)
    notes: dict = field(default_factory=dict)

    def fail(self, msg: str) -> None:
        self.complete = False
        self.errors.append(msg)


class Source:
    name = ""
    has_detail = False           # True when a detail page adds fields the search answer lacks
    # False when a listing can leave the search answer without being withdrawn (a list that only holds
    # recent ads): absence alone then never marks anything, only the source's own signal does.
    absence_is_evidence = True

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.conf = cfg.source(self.name)

    def departments(self) -> dict:
        """Configured department -> slug, limited to the departments that hold a scope commune."""
        wanted = {c["department"] for c in self.cfg.communes}
        return {d: slug for d, slug in self.conf.get("departments", {}).items() if d in wanted}

    def search(self, client) -> SearchResult:
        raise NotImplementedError

    def fetch_detail(self, client, source_id: str, record: dict) -> tuple[dict, dict]:
        """Returns (normalized fields, raw detail object). Raises FetchError when the page is not readable."""
        raise NotImplementedError

    def check_removed(self, client, listing) -> Check:
        raise NotImplementedError

    def skip_check(self, listing, now: str) -> bool:
        """True to leave an absent listing untouched in this run (e.g. confirmed online a short time ago)."""
        return False


def num(text):
    """'1 413 €' -> 1413.0 ; '71,00 m²' -> 71.0 ; '1 084,44' -> 1084.44"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(r"\d[\d\s  ]*(?:[.,]\d+)?", str(text))
    if not m:
        return None
    return float(re.sub(r"[\s  ]", "", m.group(0)).replace(",", "."))


def clean(s):
    return re.sub(r"\s+", " ", s).strip() if s else None


def scope_check(cfg: Config, record: dict) -> tuple[bool | None, str | None]:
    """Collection scope on normalized fields. (True, None) in scope; (False, reason) out;
    (None, reason) when commune, rooms or surface are still unknown.
    By kind (docs/ARCHITECTURE-H.md §11.2): a purchase cuts on `price > price_max` and has no furnished rule; a
    record of the other kind than the search is out (`deal:<kind>`)."""
    sc = cfg.scope
    rooms_min, surface_min = sc.get("rooms_min"), sc.get("surface_min")
    if cfg.deal == "buy":
        if deal.of(record) != "buy":
            return False, f"deal:{deal.of(record)}"
        price, price_max = record.get("price"), sc.get("price_max")
        if price is not None and price_max is not None and price > price_max:
            return False, f"price>{price_max}"
    else:
        if deal.of(record) == "buy":             # a sale never enters a rental search (no record says so before lot H)
            return False, "deal:buy"
        if record.get("furnished") in (True, 1) and not sc.get("furnished", False):
            return False, "furnished"
        rent = record.get("rent_cc")
        # a budget key left empty by the household is absent from the scope: no cut on it
        rent_max = sc.get("rent_max")
        if rent is not None and rent_max is not None and rent > rent_max:
            return False, f"rent>{rent_max}"
    rooms, surface = record.get("rooms"), record.get("surface")
    if rooms is not None and rooms_min is not None and rooms < rooms_min:
        return False, f"rooms<{rooms_min}"
    if surface is not None and surface_min is not None and surface < surface_min:
        return False, f"surface<{surface_min}"
    city, cp, insee = record.get("city"), record.get("postal_code"), record.get("insee")
    if not (city or cp or insee):
        return None, "commune unknown"
    if cfg.commune_index.find(city, cp, insee) is None:
        return False, "commune outside scope"
    if rooms is None or surface is None:
        return None, "rooms or surface unknown"
    return True, None


def feature_flags(features: list[str]) -> dict:
    """Structured equipment list of a detail page ('Parking intérieur', 'Ascenseur', ...) -> normalized fields.
    Only what the list states: these sites never publish 'no parking', so absence means unknown."""
    out = {}
    blob = [f.lower() for f in features if f]
    def has(rx):
        return any(re.search(rx, f) for f in blob)
    out["parking"] = "yes" if has(r"parking|stationnement|\bbox\b|garage") else "unknown"
    if has(r"\bcave\b"):
        out["cellar"] = True
    if has(r"ascenseur"):
        out["elevator"] = True
    if has(r"balcon"):
        out["balcony"] = True
    if has(r"terrasse"):
        out["terrace"] = True
    if has(r"climatis"):
        out["air_conditioning"] = True
    if has(r"meubl[ée]"):
        out["furnished"] = True
    heat = [f for f in features if f and re.search(r"chauffage|chaudi[èe]re|pompe [àa] chaleur|radiateur", f, re.I)]
    if heat:
        out["heating"] = ", ".join(heat)
    return out


# ---- invariant: a gallery holds the pictures of ITS ad only ------------------------------------------------------------
PHOTO_CHECK_SOURCES = ("bienici", "inli", "cdchabitat", "jinka")    # the collected sources (their parsers are ours)
PHOTO_CHECK_FAR_M = 1000.0      # lots of one programme share its pictures and stand within a few hundred metres


def foreign_photo_suspects(conn, sources=PHOTO_CHECK_SOURCES, far_m: float = PHOTO_CHECK_FAR_M) -> dict[str, dict]:
    """{source: {"listings": n, "pairs": n, "examples": [(id a, id b, shared photos, metres | None), ...]}} for the
    sources where the SAME photo URL is stored on two listings (not removed) that cannot be one building: more than
    `far_m` apart once the precision of both positions is taken off, or in two communes when a position is unknown.

    One ad's gallery never shows another address: such a pair means a parser took pictures of other ads of the page
    (the "similar housings" cards of a CDC Habitat detail page, November 2026: 195 such pairs) or a picture of the
    site itself (badge, placeholder). Lots of one programme legitimately share its pictures: they are neighbours
    (at most 340 m in the data of that day) and never reported. Read-only, a few milliseconds; `status` prints it."""
    import json
    from ..features.geo import haversine_km
    out: dict[str, dict] = {}
    for source in sources:
        rows, by_url = {}, {}
        for r in conn.execute("SELECT id, photos, lat, lon, geo_precision_m, insee, postal_code FROM listings "
                              "WHERE source=? AND status != 'removed' AND photos IS NOT NULL", (source,)):
            try:
                photos = json.loads(r["photos"] or "[]")
            except ValueError:
                continue
            rows[r["id"]] = r
            for u in {p for p in photos if isinstance(p, str)}:
                by_url.setdefault(u, []).append(r["id"])
        pairs: dict[tuple[int, int], int] = {}
        for ids in by_url.values():
            for x, a in enumerate(ids):
                for b in ids[x + 1:]:
                    pairs[(a, b) if a < b else (b, a)] = pairs.get((a, b) if a < b else (b, a), 0) + 1
        bad = []
        for (a, b), n in pairs.items():
            ra, rb = rows[a], rows[b]
            if None not in (ra["lat"], ra["lon"], rb["lat"], rb["lon"]):
                d = haversine_km(ra["lat"], ra["lon"], rb["lat"], rb["lon"]) * 1000
                if d - (ra["geo_precision_m"] or 0) - (rb["geo_precision_m"] or 0) > far_m:
                    bad.append((a, b, n, round(d)))
            else:
                pa, pb = ra["insee"] or ra["postal_code"], rb["insee"] or rb["postal_code"]
                if pa and pb and pa != pb:
                    bad.append((a, b, n, None))
        if bad:
            bad.sort(key=lambda x: (-x[2], x[0], x[1]))
            out[source] = {"listings": len({i for a, b, _, _ in bad for i in (a, b)}), "pairs": len(bad), "examples": bad[:3]}
    return out
