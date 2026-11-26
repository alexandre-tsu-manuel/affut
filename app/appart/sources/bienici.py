"""Bien'ici collector: public JSON endpoints of the site.

  - https://res.bienici.com/suggest.json?q=<commune>          -> zone ids of a commune (cached on disk)
  - https://www.bienici.com/realEstateAds.json?filters=<json>  -> search, paged with from/size
  - https://www.bienici.com/realEstateAd.json?id=<id>          -> one ad: removal checks, and the ads a Jinka row
                                                                  names that the search did not show (`fetch_by_id`,
                                                                  appart/originfill.py)

The search answer already holds every field, so no detail request is made for new or changed ads.

Furnished filter (2026-11-22): the site has a tri-state flag, `isFurnished` true / false / null (not stated by the
advertiser: about a quarter of the ads of our zones). `isFurnished: false` keeps only the ads stated unfurnished and
silently drops the unknown ones; `isNotFurnished: true` keeps false AND null and drops only the ads stated furnished
(measured on our 9 zone batches: 452 false + 206 null, 0 true, against 211 true without any filter). An unknown flag
is stored as `furnished` NULL and goes through like any other listing (the dashboard's doubt badge, the AI sheet).

Sales (lot H, docs/ARCHITECTURE-H.md §11.2): a household that buys searches with `filterType: "buy"` and its price
ceiling. SALE: NOT VALIDATED. The names of the fields of a sale ad below (`SALE_FIELDS`) are HYPOTHESES: no real
answer of the site to a sale search has been read yet (the fixture tests/fixtures/bienici_search_buy.json is written
by hand). Every field is read with `.get`, so a wrong name gives an unknown value (NULL), never an error nor a wrong
figure. The procedure that validates them is in docs/SOURCES.md ("Bien'ici en vente").
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from ..config import norm_name
from ..http import FetchError
from ..photosrc import blocked
from ..store import signature
from .base import Check, Item, SearchResult, Source, scope_check

log = logging.getLogger("appart.bienici")

SUGGEST_URL = "https://res.bienici.com/suggest.json"
SEARCH_URL = "https://www.bienici.com/realEstateAds.json"
DETAIL_URL = "https://www.bienici.com/realEstateAd.json"
AD_URL = "https://www.bienici.com/annonce/{id}"
RETRY_UNRESOLVED_DAYS = 7

# Sale ads: False until a real answer of the site has confirmed SALE_FIELDS (docs/SOURCES.md, "Bien'ici en vente").
SALE_VALIDATED = False
# Our column -> the key of a Bien'ici sale ad that holds it. HYPOTHESES (see the module docstring): the only table to
# correct once a real answer has been read. "price" is the stated price, agency fees included.
SALE_FIELDS = {
    "price": "price",
    "price_excl_fees": "priceWithoutFees",
    "fees_pct": "agencyFeePercentage",
    "fees_payer": "feesChargedTo",
    "condo_fees_year": "annualCondominiumFees",
    "property_tax_year": "propertyTax",
    "condo_lots": "condominiumPartsQuantity",
    "condo_procedure": "isCondominiumInProcedure",
    "new_build": "newProperty",
}
# Values of `feesChargedTo` (hypothesis as well) -> fees_payer; any other value gives NULL.
FEES_PAYER = {"buyer": "buyer", "acquereur": "buyer", "acquéreur": "buyer", "seller": "seller", "vendeur": "seller"}
SALE_WARNING = ("Bien'ici en vente : non validée (noms de champs supposés, docs/SOURCES.md « Bien'ici en vente ») ; "
                "un champ mal nommé reste inconnu")


def _flag(ad: dict, bool_key: str, qty_key: str | None = None):
    if bool_key in ad and ad[bool_key] is not None:
        return bool(ad[bool_key])
    if qty_key and qty_key in ad and ad[qty_key] is not None:
        return ad[qty_key] > 0
    return None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _bool(v):
    return v if isinstance(v, bool) else None


def sale_fields(ad: dict) -> dict:
    """The columns of a sale read from a Bien'ici ad through `SALE_FIELDS` (each with `.get`: unknown = None)."""
    get = {k: ad.get(key) for k, key in SALE_FIELDS.items()}
    lots = get["condo_lots"]
    payer = get["fees_payer"]
    return {
        "deal": "buy",
        "price": _num(get["price"]),
        "price_kind": "sale" if _num(get["price"]) is not None else None,
        "price_excl_fees": _num(get["price_excl_fees"]),
        "fees_pct": _num(get["fees_pct"]),
        "fees_payer": FEES_PAYER.get(str(payer).strip().lower()) if isinstance(payer, str) else None,
        "condo_fees_year": _num(get["condo_fees_year"]),
        "property_tax_year": _num(get["property_tax_year"]),
        "condo_lots": lots if isinstance(lots, int) and not isinstance(lots, bool) else None,
        "condo_procedure": _bool(get["condo_procedure"]),
        "new_build": _bool(get["new_build"]),
    }


def normalize(ad: dict, commune_index=None, deal: str = "rent") -> dict:
    """Bien'ici ad object -> normalized listing fields (full record: every field is set). `deal` = "buy": a sale ad
    (no rent, the columns of `sale_fields`); "rent" (the default) gives exactly the record of before lot H."""
    blur = ad.get("blurInfo") or {}
    pos = blur.get("position") or blur.get("centroid") or {}
    btype = blur.get("type")
    if btype == "exact":
        precision = 0.0
    elif btype == "disk" and blur.get("radius") is not None:
        precision = float(blur["radius"])
    else:
        precision = None                       # city / district level, or unknown
    price, charges = ad.get("price"), ad.get("charges")
    rent_hc = ad.get("rentWithoutCharges")
    if rent_hc is None and price is not None and charges is not None:
        rent_hc = price - charges
    places = ad.get("parkingPlacesQuantity")
    boxes = ad.get("enclosedParkingQuantity")
    if (places or 0) > 0 or (boxes or 0) > 0:
        parking = "yes"
    elif places == 0 or boxes == 0:
        parking = "no"
    else:
        parking = "unknown"
    district = ad.get("district") or {}
    insee = district.get("insee_code") or district.get("code_insee")
    if commune_index is not None:
        c = commune_index.find(ad.get("city"), ad.get("postalCode"), insee)
        insee = c["insee"] if c else insee
    desc = ad.get("description") or ""
    desc = re.sub(r"<br\s*/?>|</p>", "\n", desc, flags=re.I)
    desc = re.sub(r"<[^>]+>", " ", desc)
    desc = re.sub(r"[ \t]+", " ", desc).strip()
    if deal == "buy":                          # a sale: Bien'ici's "price" is the sale price, never a rent
        price = charges = rent_hc = None
    out = {
        "url": AD_URL.format(id=ad["id"]),
        "title": ad.get("title"),
        "rent_cc": price,                      # Bien'ici "price" of a rental = rent with charges
        "rent_hc": rent_hc,
        "charges": charges,
        "charges_known": charges is not None,
        "surface": ad.get("surfaceArea"),
        "rooms": ad.get("roomsQuantity"),
        "bedrooms": ad.get("bedroomsQuantity"),
        "city": ad.get("city"),
        "postal_code": ad.get("postalCode"),
        "insee": insee,
        "address": ad.get("street") or ad.get("address"),
        "lat": pos.get("lat"),
        "lon": pos.get("lon"),
        "geo_precision_m": precision,
        "floor": ad.get("floor"),
        "floors_in_building": ad.get("floorQuantity"),
        "elevator": _flag(ad, "hasElevator"),
        "parking": parking,
        "parking_rent": None,
        "cellar": _flag(ad, "hasCellar", "cellarsOrUndergroundsQuantity"),
        "balcony": _flag(ad, "hasBalcony", "balconyQuantity"),
        "terrace": _flag(ad, "hasTerrace", "terracesQuantity"),
        "furnished": _flag(ad, "isFurnished"),
        "dpe": ad.get("energyClassification"),
        "ges": ad.get("greenhouseGazClassification"),
        "year_built": ad.get("yearOfConstruction"),
        "heating": ad.get("heating"),
        "air_conditioning": _flag(ad, "hasAirConditioning"),
        "exposition": ad.get("exposition"),
        "description": desc,
        "photos": [p.get("url") or p.get("url_photo") for p in ad.get("photos") or []],
        "published_at": ad.get("publicationDate"),
        "available_at": (ad.get("availableDate") or "")[:10] or None,
        "agency_name": ad.get("accountDisplayName"),
        "reference": ad.get("reference"),
        "housing_category": "unknown",         # not published by Bien'ici
        "rent_capped_hint": None,              # text mentions (Pinel, LLI...) live in the features table
        "property_type": ad.get("propertyType"),
    }
    if deal == "buy":
        out["charges_known"] = None
        out.update(sale_fields(ad))
    return out


class Bienici(Source):
    name = "bienici"
    has_detail = False

    # ---- zone ids -------------------------------------------------------
    def _zones_path(self) -> Path:
        return self.cfg.path("cache_dir") / "bienici_zones.json"

    def resolve_zones(self, client, result: SearchResult) -> dict:
        """Zone ids per commune (INSEE code); stable, so cached on disk and only missing ones are asked."""
        path = self._zones_path()
        zones = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        now = time.time()
        dirty = False
        try:
            for c in self.cfg.communes:
                z = zones.get(c["insee"])
                if z and (z.get("zoneIds") or now - z.get("tried_at", 0) < RETRY_UNRESOLVED_DAYS * 86400):
                    continue
                hit = None
                # the commune name first; then its postal code and its short name ("Herblay-sur-Seine" is
                # only known as "Herblay"): asked only while nothing matched
                for q in dict.fromkeys([c["name"], c["postal_codes"][0], c["name"].split("-")[0]]):
                    r = client.get(SUGGEST_URL, {"q": q}, accept="application/json", retries=1)
                    if r.status != 200:
                        continue
                    sugg = [s for s in r.json() if s.get("type") == "city"]
                    hit = next((s for s in sugg if s.get("insee_code") == c["insee"]), None) or next(
                        (s for s in sugg if set(s.get("postalCodes") or []) & set(c["postal_codes"])
                         and norm_name(s.get("name")).split(" ")[0] == norm_name(c["name"]).split(" ")[0]), None)
                    if hit:
                        break
                zones[c["insee"]] = {"name": c["name"], "zoneIds": hit["zoneIds"] if hit else None, "tried_at": now}
                dirty = True
        finally:
            if dirty:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(zones, ensure_ascii=False, indent=1), encoding="utf-8")
        unresolved = [c["name"] for c in self.cfg.communes if not (zones.get(c["insee"]) or {}).get("zoneIds")]
        if unresolved:
            # these communes are simply not collected on Bien'ici; nothing of them is in the database either
            result.notes["zones_unresolved"] = unresolved
            log.warning("no Bien'ici zone for: %s", ", ".join(unresolved))
        return zones

    # ---- search ---------------------------------------------------------
    def base_filters(self) -> dict:
        sc = self.cfg.scope
        if self.cfg.deal == "buy":             # a purchase: the sale ads under the price ceiling, no furnished filter
            return {
                "filterType": "buy",
                "propertyType": self.conf.get("property_types", ["flat", "house"]),
                **{k: sc[key] for k, key in (("minRooms", "rooms_min"), ("minArea", "surface_min"),
                                             ("maxPrice", "price_max")) if sc.get(key) is not None},
                "sortBy": "publicationDate",
                "sortOrder": "desc",
                "onTheMarket": [True],
            }
        return {
            "filterType": "rent",
            "propertyType": self.conf.get("property_types", ["flat", "house"]),
            # an empty budget key is absent from the scope: the filter is left out
            **{k: sc[key] for k, key in (("minRooms", "rooms_min"), ("minArea", "surface_min"),
                                         ("maxPrice", "rent_max")) if sc.get(key) is not None},
            **self.furnished_filter(),
            "sortBy": "publicationDate",
            "sortOrder": "desc",
            "onTheMarket": [True],
        }

    def furnished_filter(self) -> dict:
        """Unfurnished scope: every ad NOT stated furnished (`isNotFurnished`), the unknown flag included.
        `[sources.bienici] unknown_furnished = false` goes back to the ads stated unfurnished only (`isFurnished:
        false`, before 2026-11-22). A scope that accepts furnished flats sends no furnished filter at all."""
        if self.cfg.scope.get("furnished", False):
            return {}
        if self.conf.get("unknown_furnished", True):
            return {"isNotFurnished": True}
        return {"isFurnished": False}

    def search(self, client) -> SearchResult:
        result = SearchResult()
        if self.cfg.deal == "buy" and not SALE_VALIDATED:
            log.warning(SALE_WARNING)
            result.notes["sale_validated"] = False
        try:
            zones = self.resolve_zones(client, result)
        except FetchError as e:
            result.fail(f"zone resolution: {e}")
            return result
        zone_ids = [z for c in self.cfg.communes for z in (zones.get(c["insee"], {}).get("zoneIds") or [])]
        batch_n = int(self.conf.get("zones_per_search", 30))
        size = int(self.conf.get("page_size", 100))
        ads: dict[str, dict] = {}
        reported = 0
        for i in range(0, len(zone_ids), batch_n):
            batch = zone_ids[i:i + batch_n]
            start, total = 0, None
            while total is None or start < total:
                f = dict(self.base_filters(), size=size, page=start // size + 1,
                         zoneIdsByTypes={"zoneIds": batch})
                f["from"] = start
                try:
                    r = client.get(SEARCH_URL, {"filters": json.dumps(f, separators=(",", ":"))},
                                   accept="application/json", retries=int(self.cfg.http.get("search_retries", 1)))
                    if r.status != 200:
                        raise FetchError(f"HTTP {r.status}")
                    d = r.json()
                    total, page = int(d["total"]), d["realEstateAds"]
                except (FetchError, ValueError, KeyError, TypeError) as e:
                    result.fail(f"search batch {i // batch_n + 1} from={start}: {e}")
                    break
                for ad in page:
                    ads[ad["id"]] = ad
                start += len(page)
                if not page:
                    if total - start > max(3, total * 0.02):
                        result.fail(f"search batch {i // batch_n + 1}: got {start} of {total}")
                    break
            reported += total or 0
        result.notes.update(total_reported=reported, unique=len(ads), zones=len(zone_ids))
        for ad in ads.values():
            if not (ad.get("status") or {}).get("onTheMarket", True):
                continue
            rec = normalize(ad, self.cfg.commune_index, self.cfg.deal)
            scope, reason = scope_check(self.cfg, rec)
            result.items.append(Item(source_id=ad["id"], record=rec, raw=ad, sig=signature(rec),
                                     scope=scope if scope is not None else True, scope_reason=reason))
        return result

    # ---- one ad by its id (ads named by a Jinka row: appart/originfill.py) ---------------------------------------
    origin_names = ("bienici",)          # Jinka's `source` of the ads it copied from this site

    def fetch_by_id(self, client, source_id: str) -> Check:
        """The ad `source_id` read on its own (the removal-check request). `alive` carries the normalized record
        and the ad object; `removed` (404 / 410 / onTheMarket false) and `inconclusive` as for a removal check."""
        if blocked(DETAIL_URL):                  # never: a guard for a copy of this code pointed elsewhere
            return Check("inconclusive", "blocked host")
        return self.check_removed(client, {"source_id": source_id})

    # ---- removal --------------------------------------------------------
    def check_removed(self, client, listing) -> Check:
        r = client.get(DETAIL_URL, {"id": listing["source_id"]}, accept="application/json")
        if r.status in (404, 410):
            return Check("removed", f"detail_{r.status}")
        if r.status != 200:
            return Check("inconclusive", f"detail_http_{r.status}")
        try:
            ad = r.json()
        except ValueError:
            return Check("inconclusive", "detail_not_json")
        on_market = (ad.get("status") or {}).get("onTheMarket") if isinstance(ad, dict) else None
        if on_market is False:
            return Check("removed", "onTheMarket=false", raw={"detail": ad})
        if on_market is True and ad.get("id") == listing["source_id"]:
            return Check("alive", "onTheMarket=true", record=normalize(ad, self.cfg.commune_index, self.cfg.deal),
                         raw={"search": ad})
        return Check("inconclusive", "detail_without_status")
