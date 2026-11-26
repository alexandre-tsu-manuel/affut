"""Browser captures (leboncoin, seloger, pap) -> listing drafts. Pure functions: no database, no network, no file.

Input: the stored capture document (`{"id", "received_at", "site", "page_type", "url", "capture": {...}}`, written by
web/dash/capture.py). Output: `Draft`s holding normalised listing fields (the columns of `listings`), the site's own
object with every personal / account field removed, and a few facts for `features.home`.

Rules: structured blobs first, then the page's HTML; a field the page does not state stays absent (never guessed).
The structures are described in SCHEMA.md ("Browser captures"). Two things found in the real captures shape this code:

- both sites are single-page applications: the embedded JSON is the state of the FIRST page loaded in the tab and is
  not refreshed when the owner goes to the next result page. The result cards of the HTML are what the page shows;
  the blob only completes the ads it happens to hold (`Draft.shown` tells whether the page displayed the ad);
- state blobs hold data about the visitor (ids, IP address, saved searches): only the ad objects are read, and
  `_lbc_clean` / `_sl_clean` keep an explicit list of keys.
"""
from __future__ import annotations

import html as _html
import json
import math
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from . import sale_rules

PARSER_VERSION = 3          # raise when a parser improves: every capture is then processed again by the next run
#                             (NOT raised when the pap parser was added, 2026-11-16: no pap capture existed, and a
#                             raise makes the next runs read all the stored leboncoin / seloger captures again)

SITES = ("leboncoin", "seloger", "pap")     # pap: validated on real captures 2026-11-17 (see "PAP" below)


class ParseProblem(Exception):
    """The capture holds nothing usable (unknown page shape, blobs trimmed...). Its text goes to `capture_log`."""


@dataclass
class Draft:
    site: str
    external_id: str
    kind: str                           # "ad" (the ad's own page) | "search" (a result of a search page)
    record: dict                        # normalised listing fields, only what is known
    item: dict                          # the site's object, cleaned (-> raw_json "search" / "detail")
    basis: str                          # "blob" | "html" | "blob+html" | "meta"
    shown: bool = True                  # the page displayed this ad (False: only present in a stale blob)
    facts: dict = field(default_factory=dict)       # for features.home (energy cost range, outdoor, counts...)
    extra: dict = field(default_factory=dict)       # price_basis, advertiser_type, legacy_id, image_keys...


# ---- sale pages (docs/SOURCES.md, "Sale mode of the captures"): the price ceiling of the page being read ---------
# A rental page is read exactly as before (ceiling 100000). `parse` raises the ceiling, and lets the price patterns
# accept a sale price, only while it reads a page that `sale_rules.page_deal` recognises as a sale page; the drafts
# of that page are then turned into sale drafts (`sale_rules.to_sale`): a sale price never lands in a rent column.
_SALE_PAGE: ContextVar[bool] = ContextVar("sale_page", default=False)
RENT_CEILING = 100000


def _hi(rent_ceiling: float = RENT_CEILING) -> float:
    """The upper bound of an amount: `rent_ceiling` on a rental page, sale_rules.SALE_MAX on a sale page."""
    return max(rent_ceiling, sale_rules.SALE_MAX) if _SALE_PAGE.get() else rent_ceiling


# ---- small helpers -------------------------------------------------------------------------------------------
def _num(v, lo=None, hi=None):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        m = re.search(r"\d[\d\s  ]*(?:[.,]\d+)?", str(v))
        if not m:
            return None
        try:
            x = float(re.sub(r"[\s  ]", "", m.group(0)).replace(",", "."))
        except ValueError:
            return None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        return None
    return x


def _int(v, lo=None, hi=None):
    x = _num(v, lo, hi)
    return None if x is None else int(round(x))


def _text(s):
    if not isinstance(s, str):
        return None
    s = re.sub(r"[ \t  ]+", " ", s).strip()
    return s or None


def _letter(v):
    v = (v or "").strip().upper() if isinstance(v, str) else ""
    return v if v in ("A", "B", "C", "D", "E", "F", "G") else None


def _strip_url(url: str | None, host: str) -> str | None:
    """https://<host><path>: no query, no fragment (tracking and search parameters are dropped)."""
    if not isinstance(url, str):
        return None
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return None
    if not u.path.strip("/"):
        return None
    return f"https://{host}{u.path.rstrip('/')}"


def _known(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None and v != [] and v != ""}


def _blobs(cap: dict, kind: str | None = None) -> list[dict]:
    out = []
    for b in cap.get("json") or []:
        if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"] and (kind is None or b.get("kind") == kind):
            out.append(b)
    return out


def _walk(o, depth: int = 0):
    """Every dict below `o` (bounded depth)."""
    if depth > 12:
        return
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v, depth + 1)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v, depth + 1)


def _floor(text: str | None) -> tuple[int | None, int | None]:
    """(floor of the flat, floors of the building): 'Étage 3/4' -> (3, 4); 'RDC/3' -> (0, 3); '3ème étage' ->
    (3, None); 'RDC' -> (0, None); SeLoger ad pages: 'Étage 3ème / 5' -> (3, 5); 'Rez-de-chaussée / 3 étages' ->
    (0, 3); '2 étages' -> (None, 2) (a number of floors, not the floor of the flat)."""
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    m = re.fullmatch(r"(?:[ée]tage\s*(\d{1,2})(?:\s*(?:er|[èe]me|e))?|rdc|rez[- ]de[- ]chauss[ée]e)"
                     r"(?:\s*/\s*(\d{1,2})(?:\s*[ée]tages?)?)?", t)
    if m:
        return (int(m.group(1)) if m.group(1) else 0), (int(m.group(2)) if m.group(2) else None)
    m = re.fullmatch(r"(\d{1,2})\s*(?:er|[èe]me|e)\s+[ée]tage", t)
    if m:
        return int(m.group(1)), None
    m = re.fullmatch(r"(\d{1,2})\s+[ée]tages?", t)
    if m:
        return None, int(m.group(1))
    return None, None


def _ptype(label: str | None) -> str | None:
    t = (label or "").lower()
    if re.search(r"coloc|chambre", t):
        return None                                   # a room in a flat-share is neither
    if re.search(r"\b(?:maison|villa|pavillon)\b|house", t):
        return "house"
    if re.search(r"\b(?:appartement|studio|duplex|triplex|loft)\b|apartment|flat", t):
        return "flat"
    return None


# =============================================================================================================
# Leboncoin
# =============================================================================================================
LBC_HOST = "www.leboncoin.fr"
LBC_AD_PATH = re.compile(r"^/ad/([a-z0-9_]+)/(\d{6,})(?:\.htm)?/?$|^/(vi|[a-z_]+)/(\d{6,})\.htm/?$", re.I)
LBC_IMAGE_HOST = "img.leboncoin.fr"
# attribute keys of an ad that are kept in raw_json (everything about the property; nothing about the advertiser's
# account: no store / user id, no profile picture, no rating)
LBC_ATTR_DROP = {"profile_picture_url", "rating_score", "rating_count", "store_logo", "online_store_id",
                 "pro_rates_link", "has_visibility_option", "visibility_option_products", "is_import",
                 "activity_sector"}
LBC_AD_KEEP = ("list_id", "first_publication_date", "index_date", "expiration_date", "status", "category_id",
               "category_name", "subject", "body", "ad_type", "url", "price", "price_cents", "has_phone")
LBC_LOC_KEEP = ("region_name", "department_id", "department_name", "city_label", "city", "zipcode", "district",
                "lat", "lng", "source", "provider", "type", "origin_type", "is_shape")
LBC_STREET_PRECISION_M = 250.0      # ASSUMPTION: a position geocoded on a street (no number) is within this distance


def lbc_id_from_url(url: str) -> tuple[str | None, str | None]:
    """(ad id, canonical url) for a leboncoin ad URL, else (None, None)."""
    try:
        u = urlsplit(url or "")
    except ValueError:
        return None, None
    m = LBC_AD_PATH.match(u.path)
    if not m:
        return None, None
    if m.group(2):
        return m.group(2), f"https://{LBC_HOST}/ad/{m.group(1).lower()}/{m.group(2)}"
    return m.group(4), f"https://{LBC_HOST}{u.path.rstrip('/')}"


def _lbc_attrs(ad: dict) -> dict:
    out = {}
    for a in ad.get("attributes") or []:
        if isinstance(a, dict) and isinstance(a.get("key"), str):
            out[a["key"]] = a
    return out


def _lbc_values(attr: dict | None) -> list[str]:
    if not attr:
        return []
    vals = attr.get("values")
    if isinstance(vals, list) and vals:
        return [str(v) for v in vals if v not in (None, "")]
    v = attr.get("value")
    return [str(v)] if v not in (None, "") else []


def _lbc_clean(ad: dict) -> dict:
    """The ad object without advertiser account data. A private advertiser's name is never kept."""
    out = {k: ad[k] for k in LBC_AD_KEEP if k in ad}
    loc = ad.get("location") if isinstance(ad.get("location"), dict) else {}
    out["location"] = {k: loc[k] for k in LBC_LOC_KEEP if k in loc}
    owner = ad.get("owner") if isinstance(ad.get("owner"), dict) else {}
    kept = {"type": owner.get("type")}
    if owner.get("type") == "pro" and owner.get("name"):
        kept["name"] = owner["name"]
    out["owner"] = kept
    out["attributes"] = [{k: a[k] for k in ("key", "value", "values", "value_label", "values_label") if k in a}
                         for a in ad.get("attributes") or []
                         if isinstance(a, dict) and a.get("key") not in LBC_ATTR_DROP]
    images = ad.get("images") if isinstance(ad.get("images"), dict) else {}
    out["images"] = {k: images[k] for k in ("nb_images", "thumb_url", "small_url", "urls") if k in images}
    plans = [c.get("url") for c in images.get("classifications") or [] if isinstance(c, dict) and c.get("is_plan")]
    if plans:
        out["images"]["plans"] = plans
    return out


def lbc_ad_draft(ad: dict, kind: str, basis: str = "blob") -> Draft | None:
    """One ad object (a search result, or `ad` of an ad page: same shape) -> Draft."""
    if not isinstance(ad, dict) or ad.get("list_id") in (None, ""):
        return None
    sid = str(ad["list_id"])
    at = _lbc_attrs(ad)

    def val(key):
        a = at.get(key)
        v = a.get("value") if a else None
        return v if v not in (None, "") else None

    def label(key):
        a = at.get(key)
        return _text(a.get("value_label")) if a else None

    _, url = lbc_id_from_url(ad.get("url") or "")
    url = url or f"https://{LBC_HOST}/ad/locations/{sid}"
    price = None
    if isinstance(ad.get("price"), list) and ad["price"]:
        price = _num(ad["price"][0], 1, _hi())
    if price is None and ad.get("price_cents") is not None:
        cents = _num(ad.get("price_cents"), 100, _hi() * 100)
        price = None if cents is None else cents / 100
    charges = _num(val("monthly_charges"), 0, 5000)
    hc = _num(val("rent_excluding_charges"), 1, 100000)
    included = val("charges_included")            # "1" = the price includes the charges, "2" = it does not
    rec: dict = {"url": url, "title": _text(ad.get("subject"))}
    extra: dict = {}
    if included == "1":
        rec["rent_cc"], extra["price_basis"] = price, "cc"
        if hc is None and price is not None and charges is not None and charges < price:
            hc = price - charges
        rec["rent_hc"] = hc
    elif included == "2":
        rec["rent_hc"], extra["price_basis"] = price, "hc"
        if price is not None and charges is not None:
            rec["rent_cc"] = price + charges
    else:
        # ASSUMPTION (flagged): every real ad seen states charges_included; without it the price is taken as
        # the rent with charges, like the other channels do (Jinka, alert e-mails)
        rec["rent_cc"], extra["price_basis"] = price, "assumed_cc"
        rec["rent_hc"] = hc
    if charges is not None:
        rec["charges"], rec["charges_known"] = charges, True
    rec["surface"] = _num(val("square"), 5, 2000)
    rec["rooms"] = _int(val("rooms"), 1, 30)
    rec["bedrooms"] = _int(val("bedrooms"), 0, 30)
    loc = ad.get("location") if isinstance(ad.get("location"), dict) else {}
    rec["city"], rec["postal_code"] = _text(loc.get("city")), _text(loc.get("zipcode"))
    rec["address"] = _text(loc.get("district"))
    lat, lon = _num(loc.get("lat"), 40, 52), _num(loc.get("lng"), -6, 10)
    if lat is not None and lon is not None:
        rec["lat"], rec["lon"] = lat, lon
        if loc.get("is_shape") is False and loc.get("source") == "address":
            # the advertiser gave an address: geocoded on its number (exact) or on its street
            rec["geo_precision_m"] = 0.0 if loc.get("type") == "streetNumber" else LBC_STREET_PRECISION_M
        extra["geo_basis"] = f"{loc.get('source')}/{loc.get('type')}"     # city/... = centre of the city or district
    rec["floor"] = _int(val("floor_number"), 0, 60)
    rec["floors_in_building"] = _int(val("nb_floors_building"), 0, 60)
    if val("elevator") in ("1", "2"):
        rec["elevator"] = val("elevator") == "1"
    spec = set(_lbc_values(at.get("specificities")))
    n_park = _int(val("nb_parkings"), 0, 20)
    if "with_garage_or_parking_spot" in spec or (n_park or 0) > 0:
        rec["parking"] = "yes"
    elif n_park == 0:
        rec["parking"] = "no"
    if "cellar" in spec:
        rec["cellar"] = True
    outside = set(_lbc_values(at.get("outside_access")))
    out_labels = (label("outside_access") or "").lower()
    balcony = "balcony" in outside or "balcon" in out_labels
    terrace = "terrace" in outside or "terrasse" in out_labels
    garden = "garden" in outside or "jardin" in out_labels
    if balcony:
        rec["balcony"] = True
    if terrace:
        rec["terrace"] = True
    if val("furnished") in ("1", "2"):
        rec["furnished"] = val("furnished") == "1"
    rec["dpe"], rec["ges"] = _letter(val("energy_rate")), _letter(val("ges"))
    rec["year_built"] = _int(val("building_year"), 1500, 2100)
    heat = [x for x in (label("heating_type"), label("heating_mode")) if x and x.lower() != "autre"]
    if heat:
        rec["heating"] = "Chauffage " + " ".join(h.lower() for h in heat)
    rec["exposition"] = label("orientation")
    if isinstance(ad.get("body"), str) and ad["body"].strip():      # empty in search results
        rec["description"] = ad["body"].strip()
    images = ad.get("images") if isinstance(ad.get("images"), dict) else {}
    photos = [u for u in images.get("urls") or [] if isinstance(u, str) and u.startswith("https://")]
    if photos:
        rec["photos"] = photos
    thumb = images.get("small_url") or images.get("thumb_url") or (photos[0] if photos else None)
    rec["thumbnail_url"] = thumb if isinstance(thumb, str) and thumb.startswith("https://") else None
    rec["published_at"] = _text(ad.get("first_publication_date"))     # re-dated by a renewal: store.site_dates
    rec["site_updated_at"] = _text(ad.get("index_date"))                # "remontée en tête" (sorting date)
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(val("available_date") or ""))
    if m:
        rec["available_at"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    owner = ad.get("owner") if isinstance(ad.get("owner"), dict) else {}
    if owner.get("type") in ("pro", "private"):
        extra["advertiser_type"] = owner["type"]
    if owner.get("type") == "pro":
        rec["agency_name"] = _text(val("store_name")) or _text(owner.get("name"))
    rec["reference"] = _text(val("custom_ref"))
    rt = val("real_estate_type")
    rec["property_type"] = {"1": "house", "2": "flat"}.get(rt)

    facts = {"energy_cost_low": _num(val("annual_energy_budget_min"), 100, 9000),
             "energy_cost_high": _num(val("annual_energy_budget_max"), 100, 9000),
             "deposit": _num(val("security_deposit"), 0, 50000),
             "cellar": True if "cellar" in spec else None, "garden": True if garden else None,
             "terrace": True if terrace else None, "balcony": True if balcony else None,
             "available": _text(val("available_date")), "updated_at": _text(ad.get("index_date")),
             "land_m2": _num(val("land_plot_surface"), 1, 100000)}
    baths = [_int(val(k), 0, 6) for k in ("nb_bathrooms", "nb_shower_room")]
    facts["bathroom_count"] = sum(b for b in baths if b) or None
    if "second_bathroom" in spec:                 # label "Plusieurs toilettes"
        facts["wc_count_min"] = 2
    included_in = set(_lbc_values(at.get("real_estate_charges_details")))
    if included_in:
        facts["heating_in_charges"] = True if "heating" in included_in else None
        facts["hot_water_in_charges"] = True if "hot_water" in included_in else None
        facts["charges_include"] = sorted(included_in)
    return Draft("leboncoin", sid, kind, _known(rec), _lbc_clean(ad), basis, facts=_known(facts), extra=_known(extra))


def lbc_next_data(cap: dict) -> dict | None:
    for b in _blobs(cap, "next_data"):
        try:
            data = json.loads(b["text"])
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def lbc_search_ads(next_data: dict | None) -> list[dict]:
    """`props.pageProps.searchData.ads[]` plus the ads of `ads_widget[].ads[]` (featured ads of a professional)."""
    try:
        sd = next_data["props"]["pageProps"]["searchData"]
    except (KeyError, TypeError):
        return []
    if not isinstance(sd, dict):
        return []
    ads = [a for a in sd.get("ads") or [] if isinstance(a, dict)]
    for w in sd.get("ads_widget") or []:
        if isinstance(w, dict):
            ads += [a for a in w.get("ads") or [] if isinstance(a, dict)]
    return ads


def lbc_cards(html: str) -> list[dict]:
    """Result cards of a search page: `<article>` holding `[data-qa-id=aditem_container]`. Each card:
    {"id", "url", "price", "summary", "type", "rooms", "surface", "floor", "floors", "dpe", "tags", "city",
     "postal_code", "district", "store", "images", "price_drop"}, only the keys the card shows."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for art in soup.find_all("article"):
        link = next((a for a in art.find_all("a", href=True) if lbc_id_from_url(a["href"])[0]), None)
        if link is None:
            continue
        sid, url = lbc_id_from_url(link["href"])
        if sid in seen:
            continue
        seen.add(sid)
        card: dict = {"id": sid, "url": url}
        texts = [re.sub(r"\s+", " ", p.get_text(" ")).strip() for p in art.find_all("p")]
        tags = []
        for t in texts:
            if t.startswith("Prix:"):
                card["price"] = _num(t, 1, _hi())
                if "baisse de prix" in t.lower():
                    card["price_drop"] = True
            elif "·" in t and "summary" not in card:
                card["summary"] = t
            elif t.startswith("Située à "):
                m = re.match(r"^Située à (.+?) (\d{5})(?: (.+?))?\.?$", t)
                if m:
                    card["city"], card["postal_code"] = m.group(1).strip(), m.group(2)
                    if m.group(3):
                        card["district"] = m.group(3).strip().rstrip(".")
            elif t and len(t) <= 40 and not t.endswith(".") and not re.search(r"\d", t) and t not in tags:
                tags.append(t)
        if "summary" in card:
            parts = [x.strip() for x in card["summary"].split("·")]
            card["type"] = parts[0]
            for p in parts[1:]:
                if re.fullmatch(r"\d{1,2} pièces?", p):
                    card["rooms"] = int(p.split()[0])
                elif re.fullmatch(r"[\d ,.]+ ?m²", p):
                    card["surface"] = _num(p, 5, 2000)
                else:
                    fl, n = _floor(p)
                    if fl is not None:
                        card["floor"] = fl
                        if n is not None:
                            card["floors"] = n
        store = art.find(attrs={"data-qa-id": "pro-store-name"})
        if store is not None:
            card["store"] = re.sub(r"\s+", " ", store.get_text(" ")).strip() or None
            tags = [t for t in tags if t != card["store"]]
        images = []
        for img in art.find_all("img"):
            alt, src = img.get("alt") or "", img.get("src") or ""
            m = re.fullmatch(r"Classe énergie ([A-G])", alt.strip())
            if m:
                card["dpe"] = m.group(1)
            try:
                host = urlsplit(src).hostname
            except ValueError:
                host = None
            if host == LBC_IMAGE_HOST and "rule=ad-" in src and src not in images:
                images.append(src)
        if images:
            card["images"] = images
        if tags:
            card["tags"] = tags
        out.append({k: v for k, v in card.items() if v is not None})
    return out


def lbc_card_draft(card: dict) -> Draft | None:
    """A result card alone (the blob does not hold this ad). None for a card cut by the HTML size limit."""
    if card.get("price") is None and not card.get("city"):
        return None
    tags = {t.lower() for t in card.get("tags") or []}
    rec = {"url": card["url"], "rent_cc": card.get("price"), "surface": card.get("surface"),
           "rooms": card.get("rooms"), "city": card.get("city"), "postal_code": card.get("postal_code"),
           "address": card.get("district"), "floor": card.get("floor"), "floors_in_building": card.get("floors"),
           "dpe": card.get("dpe"), "agency_name": card.get("store"), "property_type": _ptype(card.get("type")),
           "photos": card.get("images"), "thumbnail_url": (card.get("images") or [None])[0]}
    if card.get("type") and card.get("rooms") and card.get("surface"):
        # the card has no title of its own: built from what it shows (the site's own titles have this form)
        rec["title"] = f"{card['type']} {card['rooms']} pièces {card['surface']:g} m²"
    if "parking" in tags:
        rec["parking"] = "yes"
    if "balcon" in tags:
        rec["balcony"] = True
    if "terrasse" in tags:
        rec["terrace"] = True
    facts = {"garden": True if "jardin" in tags else None, "terrace": True if "terrasse" in tags else None,
             "balcony": True if "balcon" in tags else None}
    extra = {"price_basis": "assumed_cc" if card.get("price") is not None else None,
             "advertiser_type": "pro" if card.get("store") else None, "photos_partial": True if card.get("images") else None}
    return Draft("leboncoin", card["id"], "search", _known(rec), dict(card), "html", facts=_known(facts),
                 extra=_known(extra))


def _compact_cards(cap: dict, id_from_url) -> dict[str, dict]:
    """`capture.cards[]` = [{id, href, text, images}]: compact list of the result cards sent by newer versions of
    the extension (absent in the first captures), never cut by a size limit. {ad id: {"url", "lines", "images"}}."""
    out: dict[str, dict] = {}
    for c in cap.get("cards") or []:
        if not isinstance(c, dict):
            continue
        href = c.get("href") or c.get("url")
        sid, url = id_from_url(href) if isinstance(href, str) else (None, None)
        if not sid or sid in out:
            continue
        text = c.get("text")
        if isinstance(text, list):
            text = "\n".join(str(t) for t in text)
        lines = [re.sub(r"\s+", " ", x).strip() for x in str(text or "").replace("\u00a0", " ").split("\n")]
        out[sid] = {"url": url, "lines": [x for x in lines if x],
                    "images": [u for u in c.get("images") or [] if isinstance(u, str) and u.startswith("https://")]}
    return out


def lbc_card_from_lines(sid: str, url: str, lines: list[str], images: list[str]) -> dict:
    """The same card dict as `lbc_cards`, from the text lines of a compact card (same sentences as the page:
    'Prix: 1 500 €.', 'Appartement · 5 pièces · 88m² · Étage 3/3', 'Située à Ville-Exemple 95999.', tags)."""
    card: dict = {"id": sid, "url": url}
    tags = []
    for t in lines:
        if t.startswith("Prix:"):
            card.setdefault("price", _num(t, 1, _hi()))
            if "baisse de prix" in t.lower():
                card["price_drop"] = True
        elif "·" in t and "summary" not in card and re.search(r"\d ?m²", t):
            card["summary"] = t
        elif t.startswith("Située à "):
            m = re.match(r"^Située à (.+?) (\d{5})(?: (.+?))?\.?$", t)
            if m:
                card["city"], card["postal_code"] = m.group(1).strip(), m.group(2)
                if m.group(3):
                    card["district"] = m.group(3).strip().rstrip(".")
        elif t in ("Terrasse", "Balcon", "Jardin", "Parking", "Dernier étage") and t not in tags:
            tags.append(t)
        else:
            m = re.fullmatch(r"Classe énergie ([A-G])", t)
            if m:
                card["dpe"] = m.group(1)
    if "summary" in card:
        parts = [x.strip() for x in card["summary"].split("·")]
        card["type"] = parts[0]
        for p in parts[1:]:
            if re.fullmatch(r"\d{1,2} pièces?", p):
                card["rooms"] = int(p.split()[0])
            elif re.fullmatch(r"[\d ,.]+ ?m²", p):
                card["surface"] = _num(p, 5, 2000)
            else:
                fl, n = _floor(p)
                if fl is not None:
                    card["floor"] = fl
                    if n is not None:
                        card["floors"] = n
    pics = []
    for u in images:
        try:
            host = urlsplit(u).hostname
        except ValueError:
            continue
        if host == LBC_IMAGE_HOST and "rule=ad-" in u and u not in pics:
            pics.append(u)
    if pics:
        card["images"] = pics
    if tags:
        card["tags"] = tags
    return {k: v for k, v in card.items() if v is not None}


def sl_card_from_lines(sid: str, url: str, lines: list[str], images: list[str]) -> dict:
    """The same card dict as `sl_cards`, from the text lines of a compact card. Only the lines whose form is
    unambiguous are read (price, kind, key facts, address); the description and the agency are left out."""
    card: dict = {"id": sid, "url": url}
    for t in lines:
        for f in [x.strip() for x in t.split("·")] if "·" in t else [t]:
            if re.fullmatch(r"[\d ]{3,11} ?€" if _SALE_PAGE.get() else r"[\d ]{3,7} ?€", f):
                card.setdefault("price", _num(f, 1, _hi()))
            elif re.fullmatch(r"[A-ZÉ][\w' -]{2,40} à (?:louer|vendre)" if _SALE_PAGE.get() else r"[A-ZÉ][\w' -]{2,40} à louer", f):
                card.setdefault("kind_label", f)
            elif re.fullmatch(r"\d{1,2} pièces?", f):
                card.setdefault("rooms", int(f.split()[0]))
            elif re.fullmatch(r"\d{1,2} chambres?", f):
                card.setdefault("bedrooms", int(f.split()[0]))
            elif re.fullmatch(r"[\d ,.]+ ?m²", f):
                card.setdefault("surface", _num(f, 5, 2000))
            elif re.fullmatch(r"[\d ,.]+ ?m² de terrain", f):
                card.setdefault("land_m2", _num(f, 1, 100000))
            elif _floor(f)[0] is not None and "floor" not in card:
                card["floor"], n = _floor(f)
                if n is not None:
                    card["floors"] = n
            elif "city" not in card:
                m = re.match(r"^(?:(.+), )?([^,]{2,60}?) \((\d{5})\)$", f)
                if m and len(f) <= 120:
                    card["district"], card["city"], card["postal_code"] = m.group(1), m.group(2).strip(), m.group(3)
    pics = []
    for u in images:
        v = sl_image(u)
        if v and v not in pics:
            pics.append(v)
    if pics:
        card["images"] = pics
    return {k: v for k, v in card.items() if v is not None}


def _all_cards(cap: dict, html_cards: list[dict], id_from_url, from_lines) -> list[dict]:
    """Result cards of the page: the compact list when the extension sent one (complete, page order), each
    completed by the richer card read from the HTML when it is there; else the HTML cards alone."""
    compact = _compact_cards(cap, id_from_url)
    if not compact:
        return html_cards
    by_id = {c["id"]: c for c in html_cards}
    out = []
    for sid, c in compact.items():
        card = from_lines(sid, c["url"], c["lines"], c["images"])
        card.update({k: v for k, v in (by_id.pop(sid, None) or {}).items() if v is not None})
        out.append(card)
    return out + list(by_id.values())


def parse_leboncoin(doc: dict) -> list[Draft]:
    cap = doc.get("capture") or {}
    nd = lbc_next_data(cap)
    if doc.get("page_type") == "ad":
        sid, url = lbc_id_from_url(doc.get("url") or "")
        if sid is None:
            sid, url = lbc_id_from_url(cap.get("canonical") or "")
        cands = []
        if nd is not None:
            for d in _walk((nd.get("props") or {}).get("pageProps") if isinstance(nd.get("props"), dict) else None):
                if "list_id" in d and "subject" in d and isinstance(d.get("attributes"), list):
                    cands.append(d)
        ad = next((d for d in cands if sid is not None and str(d.get("list_id")) == sid), None)
        if ad is None and sid is None and len(cands) == 1:
            ad = cands[0]
        if ad is None:
            raise ParseProblem("leboncoin ad page: no ad object for this URL in __NEXT_DATA__ "
                               f"(next_page={cap.get('next_page')!r}, ad objects found: {len(cands)})")
        d = lbc_ad_draft(ad, "ad")
        if d is None:
            raise ParseProblem("leboncoin ad page: ad object without list_id")
        return [d]

    by_id: dict[str, Draft] = {}
    for ad in lbc_search_ads(nd):
        d = lbc_ad_draft(ad, "search")
        if d is not None and d.external_id not in by_id:
            by_id[d.external_id] = d
    cards = _all_cards(cap, lbc_cards(cap.get("html") or ""), lbc_id_from_url, lbc_card_from_lines)
    shown = {c["id"] for c in cards}
    out = []
    for c in cards:
        d = by_id.pop(c["id"], None)
        if d is not None:
            d.basis, d.shown = "blob+html", True
            if c.get("price_drop"):
                d.extra["price_drop"] = True
            if c.get("price") is not None and d.extra.get("price_basis") == "cc" and d.record.get("rent_cc") is not None \
                    and abs(c["price"] - d.record["rent_cc"]) >= 1:
                # the card is what the page shows NOW; the blob may be older (first page loaded in the tab)
                d.record["rent_cc"] = c["price"]
                d.record.pop("rent_hc", None)
                if d.record.get("charges") is not None and d.record["charges"] < c["price"]:
                    d.record["rent_hc"] = c["price"] - d.record["charges"]
                d.extra["price_from"] = "card"
        else:
            d = lbc_card_draft(c)
        if d is not None:
            out.append(d)
    for d in by_id.values():                      # in the blob only: another page of the search, loaded earlier
        d.shown = d.external_id in shown or (not shown and cap.get("blob_fresh") is not False)
        out.append(d)
    if not out:
        raise ParseProblem("leboncoin search page: no ad in __NEXT_DATA__ "
                           f"(next_page={cap.get('next_page')!r}) and no result card in the HTML")
    return out


# =============================================================================================================
# SeLoger
# =============================================================================================================
SL_HOST = "www.seloger.com"
SL_AD_PATH = re.compile(r"^/annonces?/(?:[^/]+/)*([A-Z0-9]{8,20})(?:\.htm)?/?$")
SL_LEGACY_PATH = re.compile(r"^/annonces?/.+?/(\d{6,})\.htm/?$")
SL_IMAGE_HOST = "cdnihddipa.cloudimg.io"          # pictures of the result pages
SL_IMAGE_HOSTS = (SL_IMAGE_HOST, "mms.seloger.com")  # ... and of the ad pages (same picture keys, other host)
SL_STATE = re.compile(r'^\s*window\[\s*"(__[A-Z0-9_]+__)"\s*\]\s*=\s*JSON\.parse\((".*")\)\s*;?\s*$', re.S)
IMAGE_KEY = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def sl_id_from_url(url: str) -> tuple[str | None, str | None]:
    try:
        u = urlsplit(url or "")
    except ValueError:
        return None, None
    m = SL_AD_PATH.match(u.path) or SL_LEGACY_PATH.match(u.path)
    if not m:
        return None, None
    return m.group(1), f"https://{SL_HOST}{u.path.rstrip('/')}"


def sl_image(url: str | None) -> str | None:
    """Gallery picture URL without the size parameters a card adds (`w`, `h`): the form the result blob uses."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if u.hostname not in SL_IMAGE_HOSTS:
        return None
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k not in ("w", "h")]
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))


def image_keys(urls) -> list[str]:
    out = []
    for u in urls or []:
        m = IMAGE_KEY.search(u) if isinstance(u, str) else None
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def sl_state(cap: dict, name: str = "__UFRN_FETCHER__") -> dict | None:
    """The object of `window["<name>"]=JSON.parse("...")` (blob kind `state`). Only `__UFRN_FETCHER__` is ever
    read: the other state blobs hold visitor data (IP address, ids, feature flags)."""
    for b in _blobs(cap, "state"):
        if b.get("id") != name and f'"{name}"' not in b["text"][:80]:
            continue
        m = SL_STATE.match(b["text"])
        if not m or m.group(1) != name:
            continue
        try:
            data = json.loads(json.loads(m.group(2)))
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _sl_clean(e: dict) -> dict:
    """A classified without the contact person, phone numbers, tracking objects and legal details."""
    out = {k: e[k] for k in ("id", "brand", "status", "url", "type", "energyClass", "tags", "portal") if k in e}
    md = e.get("metadata") if isinstance(e.get("metadata"), dict) else {}
    out["metadata"] = {k: md[k] for k in ("legacyId", "creationDate", "updateDate") if k in md}
    loc = e.get("location") if isinstance(e.get("location"), dict) else {}
    out["location"] = {k: loc[k] for k in ("address", "isAddressPublished", "transport", "coordinates") if k in loc}
    hf = e.get("hardFacts") if isinstance(e.get("hardFacts"), dict) else {}
    price = hf.get("price") if isinstance(hf.get("price"), dict) else {}
    out["hardFacts"] = {"title": hf.get("title"), "facts": hf.get("facts"), "keyfacts": hf.get("keyfacts"),
                        "price": {k: price[k] for k in ("value", "formatted", "additionalInformation", "chargesLabel")
                                  if k in price}}
    gal = e.get("gallery") if isinstance(e.get("gallery"), dict) else {}
    out["gallery"] = {"images": [{k: i[k] for k in ("url", "classification") if k in i}
                                 for i in gal.get("images") or [] if isinstance(i, dict)]}
    if isinstance(e.get("mainDescription"), dict):
        out["mainDescription"] = {k: e["mainDescription"].get(k) for k in ("headline", "description")}
    rd = e.get("rawData") if isinstance(e.get("rawData"), dict) else {}
    out["rawData"] = {k: rd[k] for k in ("distributionType", "propertyType", "propertyTypeLabel", "propertySubType",
                                         "price", "offererMarketingKey", "surface", "nbroom", "nbbedroom") if k in rd}
    prov = e.get("provider") if isinstance(e.get("provider"), dict) else {}
    card = prov.get("intermediaryCard") if isinstance(prov.get("intermediaryCard"), dict) else {}
    private = prov.get("isPrivateOwner")
    out["provider"] = {"isPrivateOwner": private, "publisherType": prov.get("publisherType"),
                       "agency": None if private else card.get("title")}
    return out


def sl_entry_draft(e: dict, kind: str, basis: str = "blob") -> Draft | None:
    """One classified (`classifiedsData[<id>]` of a search page; the same object shape is looked for on an ad
    page) -> Draft."""
    if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"]:
        return None
    sid = e["id"]
    hf = e.get("hardFacts") if isinstance(e.get("hardFacts"), dict) else {}
    rd = e.get("rawData") if isinstance(e.get("rawData"), dict) else {}
    md = e.get("metadata") if isinstance(e.get("metadata"), dict) else {}
    loc = e.get("location") if isinstance(e.get("location"), dict) else {}
    addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
    desc = e.get("mainDescription") if isinstance(e.get("mainDescription"), dict) else {}
    facts_in = {f.get("type"): f for f in hf.get("facts") or [] if isinstance(f, dict)}
    _, url = sl_id_from_url(e.get("url") or "")
    rec: dict = {"url": url, "title": _text(desc.get("headline")) or _text(hf.get("title"))}
    extra: dict = {"legacy_id": _text(str(md["legacyId"])) if md.get("legacyId") else None}
    price_o = hf.get("price") if isinstance(hf.get("price"), dict) else {}
    price = _num(rd.get("price"), 1, _hi())
    if price is None:
        price = _num(price_o.get("value"), 1, _hi())
    lab = f"{price_o.get('chargesLabel') or ''} {price_o.get('additionalInformation') or ''}".lower()
    if re.search(r"\bcc\b|charges comprises", lab):
        rec["rent_cc"], extra["price_basis"] = price, "cc"
    elif re.search(r"\+\s*ch|\bhc\b|plus charges|hors charges", lab):
        rec["rent_hc"], extra["price_basis"] = price, "hc"
    else:
        rec["rent_cc"], extra["price_basis"] = price, "assumed_cc"      # ASSUMPTION, flagged
    surf = rd.get("surface") if isinstance(rd.get("surface"), dict) else {}
    rec["surface"] = _num(surf.get("main"), 5, 2000)
    if rec["surface"] is None and "livingSpace" in facts_in:
        rec["surface"] = _num(facts_in["livingSpace"].get("splitValue"), 5, 2000)
    rec["rooms"] = _int(rd.get("nbroom"), 1, 30)
    if rec["rooms"] is None and "numberOfRooms" in facts_in:
        rec["rooms"] = _int(facts_in["numberOfRooms"].get("splitValue"), 1, 30)
    rec["bedrooms"] = _int(rd.get("nbbedroom"), 0, 30)
    if rec["bedrooms"] is None and "numberOfBedrooms" in facts_in:
        rec["bedrooms"] = _int(facts_in["numberOfBedrooms"].get("splitValue"), 0, 30)
    rec["city"], rec["postal_code"] = _text(addr.get("city")), _text(addr.get("zipCode"))
    rec["address"] = _text(addr.get("street")) or _text(addr.get("district"))
    co = loc.get("coordinates") if isinstance(loc.get("coordinates"), dict) else {}     # ad pages (not seen yet)
    lat, lon = _num(co.get("latitude", co.get("lat")), 40, 52), _num(co.get("longitude", co.get("lon")), -6, 10)
    if lat is not None and lon is not None:
        rec["lat"], rec["lon"] = lat, lon
    if "numberOfFloors" in facts_in:              # despite its name: the floor of the flat ("Étage 3/4", "RDC")
        rec["floor"], rec["floors_in_building"] = _floor(facts_in["numberOfFloors"].get("value"))
    rec["dpe"] = _letter(e.get("energyClass"))
    text = desc.get("description")
    if isinstance(text, str) and text.strip():
        rec["description"] = text.strip()
        if kind == "search" and text.rstrip().endswith("..."):
            extra["description_is_truncated"] = True
    gal = e.get("gallery") if isinstance(e.get("gallery"), dict) else {}
    photos = []
    for i in gal.get("images") or []:
        u = sl_image(i.get("url")) if isinstance(i, dict) else None
        if u and u not in photos:
            photos.append(u)
    if photos:
        rec["photos"], rec["thumbnail_url"] = photos, photos[0]
        extra["image_keys"] = image_keys(photos)
    rec["published_at"] = _text(md.get("creationDate"))
    prov = e.get("provider") if isinstance(e.get("provider"), dict) else {}
    private = prov.get("isPrivateOwner")
    if isinstance(private, bool):
        extra["advertiser_type"] = "private" if private else "pro"
    card = prov.get("intermediaryCard") if isinstance(prov.get("intermediaryCard"), dict) else {}
    if private is False:
        rec["agency_name"] = _text(card.get("title"))
    rec["reference"] = _text(rd.get("offererMarketingKey"))
    rec["property_type"] = _ptype(hf.get("title")) if re.search(r"coloc|chambre", (hf.get("title") or "").lower()) \
        else ({"APARTMENT": "flat", "HOUSE": "house"}.get(rd.get("propertyType")) or _ptype(hf.get("title")))
    facts = {"updated_at": _text(md.get("updateDate")),
             "land_m2": _num(surf.get("plot"), 1, 100000),
             "address_published": loc.get("isAddressPublished") if isinstance(loc.get("isAddressPublished"), bool) else None,
             "kind_label": _text(hf.get("title"))}
    return Draft("seloger", sid, kind, _known(rec), _sl_clean(e), basis, facts=_known(facts), extra=_known(extra))


def sl_search_entries(state: dict | None) -> list[dict]:
    """`data["classified-serp-data"].classifiedsData`, in the order of `.classifieds` (list of ids)."""
    try:
        serp = state["data"]["classified-serp-data"]
        data = serp["classifiedsData"]
    except (KeyError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    order = [i for i in serp.get("classifieds") or [] if isinstance(i, str) and i in data]
    order += [i for i in data if i not in order]
    return [data[i] for i in order if isinstance(data[i], dict)]


def sl_cards(html: str) -> list[dict]:
    """Result cards: `[data-testid=serp-core-classified-card-testid]` (id `classified-card-<ID>`)."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()

    def one(node, testid):
        el = node.find(attrs={"data-testid": testid})
        return re.sub(r"\s+", " ", el.get_text(" ")).strip() if el is not None else None

    for node in soup.find_all(attrs={"data-testid": "serp-core-classified-card-testid"}):
        link = node.find("a", attrs={"data-testid": "card-mfe-covering-link-testid"}, href=True) or node.find("a", href=True)
        sid, url = sl_id_from_url(link["href"]) if link is not None else (None, None)
        if sid is None or sid in seen:
            continue
        seen.add(sid)
        card: dict = {"id": sid, "url": url}
        price = node.find(attrs={"data-testid": "cardmfe-price-testid"})
        if price is not None:
            card["price"] = _num(price.get("aria-label") or price.get_text(" "), 1, _hi())
        kf = node.find(attrs={"data-testid": "cardmfe-keyfacts-testid"})
        if kf is not None:
            facts = [re.sub(r"\s+", " ", d.get_text(" ")).strip() for d in kf.find_all("div", recursive=False)]
            facts = [f for f in facts if f and f != "·"]
            card["keyfacts"] = facts
            prev = kf.find_previous_sibling("div")
            if prev is not None:
                card["kind_label"] = re.sub(r"\s+", " ", prev.get_text(" ")).strip() or None
            for f in facts:
                if re.fullmatch(r"\d{1,2} pièces?", f):
                    card["rooms"] = int(f.split()[0])
                elif re.fullmatch(r"\d{1,2} chambres?", f):
                    card["bedrooms"] = int(f.split()[0])
                elif re.fullmatch(r"[\d ,. ]+ ?m²", f):
                    card["surface"] = _num(f, 5, 2000)
                elif re.fullmatch(r"[\d ,. ]+ ?m² de terrain", f):
                    card["land_m2"] = _num(f, 1, 100000)
                else:
                    fl, n = _floor(f)
                    if fl is not None:
                        card["floor"] = fl
                        if n is not None:
                            card["floors"] = n
        address = one(node, "cardmfe-description-box-address")
        if address:
            card["address"] = address
            m = re.match(r"^(?:(.+), )?([^,]+?) \((\d{5})\)$", address)
            if m:
                card["district"], card["city"], card["postal_code"] = m.group(1), m.group(2).strip(), m.group(3)
        dbox = node.find(attrs={"data-testid": "cardmfe-description-text-test-id"})
        if dbox is not None:
            t = re.sub(r"[ \t]+", " ", dbox.get_text(" ")).strip()
            if t:
                card["description"] = t
        strip = node.find(attrs={"data-testid": "cardmfe-card-bottom-strip-test-id"})
        if strip is not None:
            names = [re.sub(r"\s+", " ", s.get_text(" ")).strip() for s in strip.find_all("span")]
            names = [n for n in names if n]
            if "Exclusivité" in names:
                card["exclusive"] = True
            names = [n for n in names if n != "Exclusivité"]
            if names:
                card["agency"] = names[-1]
        if node.find(attrs={"data-testid": "cardmfe-tag-testid-new"}) is not None:
            card["new"] = True
        images = []
        box = node.find(attrs={"data-testid": "cardmfe-picture-box-test-id"}) or node
        for img in box.find_all("img", src=True):
            u = sl_image(img["src"])
            if u and u not in images:
                images.append(u)
        if images:
            card["images"] = images
        out.append({k: v for k, v in card.items() if v is not None})
    return out


def sl_card_draft(card: dict) -> Draft | None:
    if card.get("price") is None and not card.get("city"):
        return None
    desc = card.get("description")
    rec = {"url": card["url"], "title": card.get("kind_label"), "rent_cc": card.get("price"),
           "surface": card.get("surface"), "rooms": card.get("rooms"), "bedrooms": card.get("bedrooms"),
           "city": card.get("city"), "postal_code": card.get("postal_code"), "address": card.get("district"),
           "floor": card.get("floor"), "floors_in_building": card.get("floors"), "description": desc,
           "agency_name": card.get("agency"), "property_type": _ptype(card.get("kind_label")),
           "photos": card.get("images"), "thumbnail_url": (card.get("images") or [None])[0]}
    extra = {"price_basis": "assumed_cc" if card.get("price") is not None else None,     # the card does not say
             "description_is_truncated": True if desc and desc.rstrip().endswith("...") else None,
             "photos_partial": True if card.get("images") else None,
             "image_keys": image_keys(card.get("images")),
             "advertiser_type": "pro" if card.get("agency") else None}
    facts = {"land_m2": card.get("land_m2"), "kind_label": card.get("kind_label")}
    return Draft("seloger", card["id"], "search", _known(rec), dict(card), "html", facts=_known(facts),
                 extra=_known(extra))


# ---- SeLoger: the ad's own page ---------------------------------------------------------------------------------
# Real structure (215 ad pages of 2026-11-12, all full page loads): `__UFRN_FETCHER__` is EMPTY on an ad page
# (`{"data":{},"errors":{}}`); the ad is in the state blob `__UFRN_LIFECYCLE_SERVERREQUEST__`, at
# `app_cldp.data.classified` = {id, metadata, domains.medias, sections{location, description, hardFacts, energy, key,
# price, features, gallery...}, contactSections, rawData, tags, tracking...}. On a search page the same blob holds
# visitor data (IP address, ids): only `app_cldp.data.classified` is ever read, and `_sl_ad_clean` keeps an explicit
# list of its parts (no contact person, phone number, legal details, tracking or advertising object).
# Fallback when that object is absent or is not this ad (navigation inside the page: stale blob): the page's own
# markup (`data-testid="cdp-…"` sections of `html`) and `text`. Both paths fill the same intermediate dict (`src`).
SL_AD_STATE = "__UFRN_LIFECYCLE_SERVERREQUEST__"
# A point the site calls "localisation_street" (address published, drawn as a pin): position of the street, no
# house number is ever published. ASSUMPTION, same value as leboncoin's street-level positions.
SL_STREET_PRECISION_M = 250.0
SL_AMOUNT = re.compile(r"^(\d[\d   ]*(?:[.,]\d+)?)\s*€")
SL_GONE_HINT = re.compile(r"annonce[^.\n]{0,60}(?:n['’]est plus|n['’]existe plus|plus disponible|expir[ée]e|"
                          r"d[ée]sactiv[ée]e|supprim[ée]e|introuvable|indisponible)|page[^.\n]{0,30}introuvable|"
                          r"\b(?:erreur\s+)?404\b|oups", re.I)
SL_CHALLENGE_HINT = re.compile(r"captcha|datadome|robot|v[ée]rification|access denied|acc[èe]s refus[ée]|"
                               r"unusual traffic|pardon our interruption|just a moment", re.I)


def _dig(o, *path):
    for k in path:
        o = o.get(k) if isinstance(o, dict) else None
    return o


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _sl_amount(value, aria=None) -> float | None:
    """'1 331,92 €/mois' / aria '1331.92 €' -> 1331.92 (the aria label is the unrounded amount)."""
    for s in (aria, value):
        if isinstance(s, str):
            m = SL_AMOUNT.match(s.strip())
            if m:
                x = _num(m.group(1), 0, _hi(1000000))
                if x is not None:
                    return x
    return None


def _sl_date(text) -> str | None:
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text or "")
    if not m or not (1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= 31):
        return None
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"


def sl_geometry(geom) -> dict | None:
    """GeoJSON geometry of `sections.location` -> {"type", "lat", "lon", "radius_m", "points"}. A Point is the
    position itself; a Polygon / MultiPolygon is the outline of the district (or commune) the ad is in: its centre
    (area centroid of the largest ring) and the distance from it to the farthest vertex."""
    if not isinstance(geom, dict):
        return None
    t, co = geom.get("type"), geom.get("coordinates")

    def pt(p):
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            lon, lat = _num(p[0], -6, 10), _num(p[1], 40, 52)
            if lon is not None and lat is not None and not isinstance(p[0], str):
                return lon, lat
        return None

    if t == "Point":
        p = pt(co)
        return {"type": "Point", "lat": p[1], "lon": p[0], "radius_m": None, "points": 1} if p else None
    if t == "Polygon":
        polys = [co]
    elif t == "MultiPolygon":
        polys = co if isinstance(co, list) else []
    else:
        return None
    rings = []
    for poly in polys:
        if isinstance(poly, list) and poly and isinstance(poly[0], list):
            ring = [q for q in (pt(p) for p in poly[0]) if q]            # outer ring only
            if len(ring) >= 3:
                rings.append(ring)
    if not rings:
        return None
    lat0 = sum(p[1] for r in rings for p in r) / sum(len(r) for r in rings)
    kx, ky = 111320.0 * math.cos(math.radians(lat0)), 110540.0           # metres per degree, locally flat

    def area_centroid(ring):
        a = cx = cy = 0.0
        pts = [(p[0] * kx, p[1] * ky) for p in ring]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
            w = x1 * y2 - x2 * y1
            a, cx, cy = a + w, cx + (x1 + x2) * w, cy + (y1 + y2) * w
        if abs(a) < 1e-6:
            return 0.0, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        return abs(a) / 2, cx / (3 * a), cy / (3 * a)

    parts = [area_centroid(r) for r in rings]
    total = sum(p[0] for p in parts)
    if total > 0:
        cx, cy = sum(p[0] * p[1] for p in parts) / total, sum(p[0] * p[2] for p in parts) / total
    else:
        cx, cy = sum(p[1] for p in parts) / len(parts), sum(p[2] for p in parts) / len(parts)
    radius = max(math.hypot(p[0] * kx - cx, p[1] * ky - cy) for r in rings for p in r)
    return {"type": t, "lat": round(cy / ky, 6), "lon": round(cx / kx, 6), "radius_m": round(radius),
            "points": sum(len(r) for r in rings), "parts": len(rings)}


def sl_feature_facts(values: list[str], positives: bool = True) -> tuple[dict, dict]:
    """The site's "Caractéristiques" strings ('Étage 3ème / 5', 'Pas de cave', '2 Terrasses (Total 30 m²)', '1 Salle
    de bain; 1 Salle de douche', 'Exposition: sud, ouest'...) -> (record fields, facts). `positives` False: the
    strings come from the page preview, where the features the site detected itself in the text ("détectées par IA")
    are not marked: only what such a detection never produces is read (a "Pas de …" statement, floors, counts)."""
    rec: dict = {}
    facts: dict = {}

    def area(v):
        m = re.search(r"\(total\s+([\d.,\s]+?)\s*m²\)", v, re.I)
        return _num(m.group(1), 0.5, 5000) if m else None

    def count(v, word):
        m = re.search(r"(?<!\d)(\d{1,2})\s+" + word, v, re.I)
        return int(m.group(1)) if m else None

    for raw in values:
        v = _text(raw)
        if not v:
            continue
        low = v.lower()
        neg = bool(re.match(r"(?:pas d['e]|sans |aucun)", low))
        if re.fullmatch(r"(?:non[- ])?meubl[ée]e?", low):
            rec["furnished"] = not low.startswith("non")
        elif re.search(r"[ée]tage|rez[- ]de[- ]chauss[ée]e", low):
            for part in [p.strip() for p in low.split(",")]:
                if part == "dernier étage":
                    facts["top_floor"] = True
                    continue
                fl, n = _floor(part)
                if fl is not None:
                    rec["floor"] = fl
                if n is not None:
                    rec["floors_in_building"] = n
        elif "ascenseur" in low:
            if neg:
                rec["elevator"] = False
            elif positives:
                rec["elevator"] = True
        elif re.search(r"\bcaves?\b", low):
            if neg:
                rec["cellar"] = False
            elif positives:
                rec["cellar"], facts["cellar"] = True, True
                facts["cellar_m2"] = area(v)
        elif re.search(r"parking|stationnement|garage|\bbox", low):
            if neg:
                rec["parking"] = "no"
            elif positives:
                rec["parking"] = "yes"
                facts["parking_kinds"] = [p.strip() for p in v.split(",")]
                n = [count(p, r"(?:parkings?|box|boxs|garages?|places?)") for p in v.split(",")]
                if any(n):
                    facts["parking_count"] = sum(x or 1 for x in n)
                if re.search(r"\bbox|garage", low):
                    facts["parking_closed"] = True          # a box or a garage, not an open space
        elif "balcon" in low:
            if neg:
                rec["balcony"] = False
            elif positives:
                rec["balcony"], facts["balcony"] = True, True
                facts["balcony_m2"], facts["balcony_count"] = area(v), count(v, "balcons?")
        elif "terrasse" in low:
            if neg:
                rec["terrace"] = False
            elif positives:
                rec["terrace"], facts["terrace"] = True, True
                facts["terrace_m2"], facts["terrace_count"] = area(v), count(v, "terrasses?")
        elif "jardin" in low:
            if not neg and positives:
                facts["garden"] = True
                facts["garden_m2"] = area(v)
        elif re.search(r"\bwcs?\b", low):
            facts["wc_count"] = count(v, r"wcs?")
            if "séparé" in low:
                facts["wc_separate"] = True
            elif "dans la salle" in low:
                facts["wc_separate"] = False
        elif re.search(r"salles? de (?:bains?|douches?)", low):
            n = [count(p, r"salles? de (?:bains?|douches?)") for p in re.split(r"[;,]", v)]
            if any(n):
                facts["bathroom_count"] = sum(x for x in n if x)
        elif low.startswith("exposition"):
            rec["exposition"] = _text(v.split(":", 1)[1]) if ":" in v else None
        elif low.startswith("disponible"):
            facts["available"] = v
            if _sl_date(v):
                rec["available_at"] = _sl_date(v)
        elif re.search(r"m² de terrain", low):
            facts["land_m2"] = _num(v, 1, 100000)
        elif low.startswith("salon"):
            facts["living_room_m2"] = area(v)
        elif re.search(r"cuisine|kitchenette", low) and positives:
            facts["kitchen"] = v
    return _known(rec), _known(facts)


def sl_price_facts(items: list[dict], label: str | None, headline: float | None) -> tuple[dict, dict, dict]:
    """The lines of "Détails des coûts" -> (record, facts, extra). `items` = [{"label", "amount", "monthly", "text",
    "main": bool}] in page order; `label` = what the headline price says ('cc' | 'hc' | None); `headline` = that price.

    The page states: the rent with its label ("Loyer charges comprises" / "Loyer hors charges"), then under "dont":
    the rent without charges, the charges ("Charges forfaitaires" = fixed, "Provisions pour charges avec
    régularisation annuelle" = advance), the parking price, a rent supplement; then the fees and the deposit.
    Nothing is assumed: an amount the page does not give stays unknown (`rent_hc` is computed as rent − charges only
    when no other priced line sits under the rent)."""
    rec: dict = {}
    facts: dict = {}
    extra: dict = {}
    main = hc = charges = cc_line = None
    main_label = None
    other_lines = False
    for it in items:
        lab = (it.get("label") or "").lower()
        amount, monthly = it.get("amount"), it.get("monthly")
        if it.get("main") and re.search(r"^loyer", lab) and main is None:
            main, main_label = amount, ("hc" if re.search(r"hors charges|plus charges|de base", lab) else
                                        "cc" if "charges comprises" in lab else None)
        elif re.fullmatch(r"loyer hors charges", lab):
            hc = amount
        elif re.search(r"^charges forfaitaires|^provisions? (?:pour|sur) charges", lab):
            if amount is not None and charges is None:
                charges = amount
                facts["charges_kind"] = "forfait" if lab.startswith("charges forfaitaires") else "provision"
        elif lab == "loyer charges comprises":
            cc_line = amount                          # under a rent without charges: the same rent with them
        elif lab.startswith("coûts supplémentaires"):          # layout price.base: the charges, unnamed
            if amount is not None and charges is None and monthly:
                charges = amount
        elif re.search(r"charges sont à rembourser", lab):
            # "Les charges sont à rembourser tous les ans par le locataire sur justificatif": an amount with no
            # period (not "/mois") — kept apart, never added to the rent
            if amount is not None:
                facts["charges_on_proof"] = amount
                facts["charges_kind"] = "sur justificatif"
                if monthly:
                    charges = amount
        elif "parking" in lab:
            if amount is not None:
                rec["parking_rent"] = amount
                other_lines = True
            elif re.search(r"inclus", it.get("text") or "", re.I):
                facts["parking_in_rent"] = True
            rec["parking"] = "yes"
        elif re.search(r"compl[ée]ment de loyer", lab):
            facts["rent_supplement"] = amount
            other_lines = other_lines or amount is not None
        elif lab.startswith("honoraires"):
            facts["fees"] = amount
        elif re.search(r"[ée]tat des lieux", lab):
            facts["fees_inventory"] = amount
        elif re.search(r"d[ée]p[ôo]t de garantie", lab):
            facts["deposit"] = amount
        elif re.search(r"facture [ée]nerg[ée]tique", lab):
            m = re.search(r"entre\s+([\d\s]+?)\s*(?:€\s*)?et\s+([\d\s]+?)\s*€", it.get("text") or "")
            if m:
                facts["energy_cost_low"], facts["energy_cost_high"] = _num(m.group(1), 1, 100000), _num(m.group(2), 1, 100000)
    if main is None:
        main = headline
    basis = label or main_label
    if label and main_label and label != main_label:
        # the headline says "hors charges" and the cost table "Loyer charges comprises" (or the reverse) for the
        # same amount: the headline is what the result lists show; nothing is computed from the other one
        extra["price_label_conflict"] = f"headline {label}, cost table {main_label}"
    if charges is not None:
        rec["charges"], rec["charges_known"] = charges, True
    if basis == "hc":
        rec["rent_hc"], extra["price_basis"] = main, "hc"
        if cc_line is not None and main is not None and cc_line >= main:
            rec["rent_cc"] = cc_line
        elif main is not None and charges is not None and "price_label_conflict" not in extra and not other_lines:
            rec["rent_cc"] = round(main + charges, 2)
    else:
        rec["rent_cc"] = main
        extra["price_basis"] = "cc" if basis == "cc" else "assumed_cc"       # ASSUMPTION when no label at all, flagged
        if hc is not None:
            rec["rent_hc"] = hc
        elif main is not None and charges is not None and charges < main and not other_lines \
                and "price_label_conflict" not in extra and basis == "cc":
            rec["rent_hc"] = round(main - charges, 2)
            extra["rent_hc_basis"] = "rent - charges"
    dep, proof = facts.get("deposit"), facts.get("charges_on_proof")
    if basis == "hc" and main and dep and proof and abs(dep + proof - main) < 1:
        extra["price_note"] = "labelled without charges, but deposit + charges = this price"
    return _known(rec), _known(facts), _known(extra)


def sl_ad_classified(cap: dict) -> tuple[dict | None, str | None]:
    """(`app_cldp.data.classified` of the ad-page state blob, the blob's own error text). (None, None) when the
    blob is absent, cut, or has another shape."""
    state = sl_state(cap, SL_AD_STATE)
    data = _dig(state, "app_cldp", "data")
    if not isinstance(data, dict):
        return None, None
    err = data.get("error")
    cl = data.get("classified")
    if isinstance(cl, dict) and isinstance(cl.get("id"), str) and isinstance(cl.get("sections"), dict):
        return cl, None
    return None, (json.dumps(err, ensure_ascii=False)[:200] if err else None)


def _sl_src_from_blob(cl: dict) -> dict:
    """The classified object -> the intermediate dict both paths share."""
    sec = cl["sections"]
    loc = sec.get("location") if isinstance(sec.get("location"), dict) else {}
    hf = sec.get("hardFacts") if isinstance(sec.get("hardFacts"), dict) else {}
    hp = hf.get("price") if isinstance(hf.get("price"), dict) else {}
    desc = sec.get("description") if isinstance(sec.get("description"), dict) else {}
    if not desc.get("description") and isinstance(sec.get("mainDescription"), dict):
        desc = sec["mainDescription"]
    lab = f"{hp.get('chargesLabel') or ''} {hp.get('additionalInformation') or ''}".lower()
    src: dict = {
        "id": cl["id"], "kind_label": _text(hf.get("title")), "headline": _text(desc.get("headline")),
        "description": desc.get("description") if isinstance(desc.get("description"), str) else None,
        "price_label": "cc" if re.search(r"\bcc\b|charges comprises", lab) else
                       "hc" if re.search(r"\+\s*ch|\bhc\b|plus charges|hors charges", lab) else None,
        "headline_price": _sl_amount(hp.get("value"), hp.get("ariaLabel")),
        "address": loc.get("address") if isinstance(loc.get("address"), dict) else {},
        "address_published": loc.get("isAddressPublished") if isinstance(loc.get("isAddressPublished"), bool) else None,
        "geometry": sl_geometry(loc.get("geometry")),
        "created": _text(_dig(cl, "metadata", "creationDate")), "updated": _text(_dig(cl, "metadata", "updateDate")),
        "legacy_id": _text(str(_dig(cl, "metadata", "legacyId"))) if _dig(cl, "metadata", "legacyId") else None,
        "property_type": _dig(cl, "rawData", "propertyType"),
    }
    # the only field read in the tracking objects: how the site itself qualifies the position
    prod = _dicts(_dig(cl, "legacyTracking", "products"))
    src["geo_level"] = _text(prod[0].get("product_geolocation")) if prod else None
    src["facts"] = {f.get("type"): f for f in _dicts(hf.get("facts")) if isinstance(f.get("type"), str)}
    prev = _dig(hp, "history", "previousPrice")
    src["previous_price"] = _sl_amount(prev) if isinstance(prev, str) else None
    # prices
    items: list[dict] = []

    def add(price, main, group_label=None):
        if not isinstance(price, dict):
            return
        val = _dig(price, "value", "main") or {}
        text = val.get("value") if isinstance(val.get("value"), str) else ""
        items.append({"label": _text(_dig(price, "label", "main")) or "", "main": main,
                      "amount": _sl_amount(text, val.get("ariaLabel")), "monthly": "/mois" in text, "text": text})

    sp = sec.get("price") if isinstance(sec.get("price"), dict) else {}
    deposit_line = False
    for comp in _dicts(sp.get("components")):
        for unit in _dicts(comp.get("units")):
            add(_dig(unit, "main", "price"), comp.get("type") == "PRIMARY" and not any(i["main"] for i in items))
            for det in _dicts(unit.get("details")):
                for p in _dicts(det.get("prices")):
                    add(p, False)
            if re.search(r"d[ée]p[ôo]t de garantie", str(unit.get("label") or ""), re.I):
                deposit_line = True                  # free text: "non communiqué", "1239,81€"
                txt = _dig(unit, "text", "value")
                if isinstance(txt, str) and (_sl_amount(txt) or 0) > 0:
                    items.append({"label": "Dépôt de garantie", "main": False, "monthly": False, "text": txt,
                                  "amount": _sl_amount(txt)})
            rd = unit.get("richDivider")
            if isinstance(rd, dict) and _text(rd.get("label")):
                src["rent_control"] = {"label": _text(rd.get("label")), "text": _text(rd.get("value"))}
    if not items:                                    # older layout of the same data
        add(_dig(sp, "base", "main"), True)
        for d in _dicts(_dig(sp, "base", "details")):
            add(d, False)
    if not deposit_line and not any((i["label"] or "").lower().startswith("dépôt") for i in items):
        for a in _dicts(sp.get("additional")):
            if re.search(r"d[ée]p[ôo]t de garantie", str(a.get("label") or ""), re.I) and isinstance(a.get("text"), str):
                items.append({"label": "Dépôt de garantie", "main": False, "monthly": False, "text": a["text"],
                              "amount": _num(a["text"], 0, _hi(1000000))})
    src["price_items"] = items
    # features: the full list when the page has it, else the preview; the ones the site detected itself in the text
    # ("enrichment": "ai", shown as "Caractéristiques détectées par IA — Bêta") are kept apart, never as facts
    feats, ai = [], []
    ft = sec.get("features") if isinstance(sec.get("features"), dict) else {}
    elements = [e for c in _dicts(_dig(ft, "details", "categories")) for e in _dicts(c.get("elements"))] \
        or _dicts(ft.get("preview"))
    for e in elements:
        if isinstance(e.get("value"), str) and e["value"].strip():
            (ai if e.get("enrichment") else feats).append(e["value"].strip())
    src["features"], src["features_ai"], src["features_complete"] = feats, ai, True
    # energy
    en = sec.get("energy") if isinstance(sec.get("energy"), dict) else {}
    src["energy_features"] = {f.get("type"): _text(f.get("value")) for f in _dicts(en.get("features"))
                              if isinstance(f.get("type"), str)}
    e: dict = {}
    for cert in _dicts(en.get("certificates")):
        for f in _dicts(cert.get("features")):
            t, v = f.get("type"), f.get("value") if isinstance(f.get("value"), str) else ""
            if t == "nameOfCertificate":
                e["dpe_regime"] = "after_2021-07" if v.lower().startswith("après") else \
                    "before_2021-07" if v.lower().startswith("avant") else None
            elif t in ("minMaxEstimation", "estimationDescription"):
                m = re.search(r"entre\s+([\d\s]+?)\s*(?:€\s*)?et\s+([\d\s]+?)\s*€", v)
                if m and "cost_low" not in e:
                    e["cost_low"], e["cost_high"] = _num(m.group(1), 1, 100000), _num(m.group(2), 1, 100000)
                m = re.search(r"index[ée]s?\s+au\s+(\d{1,2}/\d{1,2}/(\d{4}))", v)
                if m:
                    e["cost_ref_date"], e["cost_ref_year"] = _sl_date(m.group(1)), int(m.group(2))
            elif t == "excessiveConsumption":
                e["excessive"] = _text(v)
        for sc in _dicts(cert.get("scales")):
            kind = "ges" if re.search(r"GHG|CO2", str(sc.get("type") or ""), re.I) or "serre" in str(sc.get("name") or "").lower() \
                else "dpe"
            letter = _letter(_dig(sc, "efficiencyClass", "rating"))
            if letter:
                e[kind] = letter
            elif kind == "dpe" and _text(sc.get("alternateText")):
                e["dpe_note"] = _text(sc.get("alternateText"))       # "DPE vierge…", "… pas nécessaire pour ce bien"
            for val in _dicts(sc.get("values")):
                lab_v, x = str(val.get("label") or "").lower(), _num(val.get("value"), 0, 100000)
                if kind == "dpe" and "primaire" in lab_v:
                    e["dpe_value"] = x
                elif kind == "dpe" and "finale" in lab_v:
                    e["final_energy"] = x
                elif "missions" in lab_v and (kind == "ges" or "ges_value" not in e):
                    e["ges_value"] = x
    src["energy"] = e
    keys = {str(k.get("label") or "").lower(): _text(k.get("value")) for k in _dicts(_dig(sec, "key", "keys"))}
    src["reference"] = next((v for k, v in keys.items() if k.startswith("référence")), None)
    photos = [i.get("url") for i in _dicts(_dig(sec, "gallery", "images"))] \
        or [i.get("url") for i in _dicts(_dig(cl, "domains", "medias", "images"))]
    src["photos"], src["photos_complete"] = photos, True
    src["floorplans"] = [i.get("url") for i in _dicts(_dig(cl, "domains", "medias", "floorplans"))]
    src["virtual_tour"] = True if _dicts(_dig(cl, "domains", "medias", "virtualTours")) else None
    prov = _dig(cl, "contactSections", "provider")
    prov = prov if isinstance(prov, dict) else {}
    src["private"] = prov.get("isPrivateOwner") if isinstance(prov.get("isPrivateOwner"), bool) else None
    src["publisher_type"] = _text(prov.get("publisherType"))
    src["agency"] = None if src["private"] is not False else _text(_dig(prov, "intermediaryCard", "title"))
    tags = cl.get("tags") if isinstance(cl.get("tags"), dict) else {}
    src["tags"] = {k: v for k, v in tags.items() if isinstance(v, bool)}
    return src


def _sl_mapbox_geometry(cap: dict) -> dict | None:
    """The geometry the page drew: the static map image is `…/static/geojson(<url-encoded GeoJSON feature>)/…`."""
    for u in cap.get("images") or []:
        if not isinstance(u, str) or "/static/geojson(" not in u:
            continue
        body = u.split("/static/geojson(", 1)[1]
        end = body.find(")/")
        try:
            feat = json.loads(unquote(body[:end] if end > 0 else body))
        except ValueError:
            continue                                 # a long outline is cut with the address
        return sl_geometry(feat.get("geometry") if isinstance(feat, dict) else None)
    return None


def _sl_src_from_page(cap: dict, sid: str | None) -> dict | None:
    """The same intermediate dict from the page itself (`html` sections `data-testid="cdp-…"`, `text`). None when
    the page has no ad markup. Less complete than the blob: only the preview of the features (first 8), the
    pictures the browser had loaded, no update date, no advertiser type beyond what the card shows."""
    html = cap.get("html") or ""
    if 'data-testid="cdp-' not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")

    def node(testid):
        return soup.find(attrs={"data-testid": testid})

    def lines(el) -> list[str]:
        if el is None:
            return []
        out = [re.sub(r"[ \t  ]+", " ", x).strip() for x in el.get_text("\n").split("\n")]
        return [x for x in out if x]

    def one(testid):
        ls = lines(node(testid))
        return " ".join(ls) if ls else None

    title_el, kf_el = node("cdp-hardfacts-title"), node("cdp-hardfacts-keyfacts")
    if title_el is None and kf_el is None:
        return None
    src: dict = {"id": sid, "kind_label": one("cdp-hardfacts-title"), "headline": one("cdp-main-description-title")}
    d_el = node("cdp-main-description-expandable-text")
    src["description"] = d_el.get_text("\n").strip() if d_el is not None else None
    head = lines(node("cdp-seo-wrapper"))
    src["headline_price"] = next((_sl_amount(x) for x in head if _sl_amount(x) is not None), None)
    lab = " ".join(head).lower()
    src["price_label"] = "cc" if "charges comprises" in lab else \
        "hc" if re.search(r"plus charges|hors charges", lab) else None
    facts: dict = {}
    for f in [x.strip() for x in " ".join(lines(kf_el)).split("•")]:
        if re.fullmatch(r"\d{1,2} pièces?", f):
            facts["numberOfRooms"] = {"splitValue": f.split()[0]}
        elif re.fullmatch(r"\d{1,2} chambres?", f):
            facts["numberOfBedrooms"] = {"splitValue": f.split()[0]}
        elif re.fullmatch(r"[\d ,.]+ ?m²", f):
            facts["livingSpace"] = {"splitValue": f}
        elif re.fullmatch(r"[\d ,.]+ ?m² de terrain", f):
            facts["plotSpace"] = {"splitValue": f}
        elif f.lower().startswith("dès"):
            facts["availability"] = {"value": f}
        elif f and _floor(f) != (None, None):
            facts["numberOfFloors"] = {"value": f}
    src["facts"] = facts
    addr = one("cdp-location-address") or ""
    m = re.match(r"^(?:(.+?),\s*)?([^,(]{2,60}?)\s*\((\d{5})\)", addr)
    src["address"] = {"district": m.group(1), "city": m.group(2).strip(), "zipCode": m.group(3)} if m else {}
    loc_text = " ".join(lines(node("cdp-location")))
    src["address_published"] = False if "adresse exacte n'est pas communiquée" in loc_text.replace("’", "'") else None
    src["geometry"], src["geo_level"] = _sl_mapbox_geometry(cap), None
    # "Détails des coûts": label line(s) then the amount line ('1265 €' + '1 265 €/mois': hidden exact value first)
    items, label = [], None
    ls = lines(node("cdp-price"))
    i = 0
    while i < len(ls):
        x = ls[i]
        amount = _sl_amount(x)
        if amount is not None or re.search(r"inclus dans le loyer|^entre \d", x, re.I):
            nxt = ls[i + 1] if amount is not None and i + 1 < len(ls) and _sl_amount(ls[i + 1]) is not None else ""
            if label and not re.search(r"€/m²$", x):
                items.append({"label": label, "amount": amount, "monthly": "/mois" in x + nxt, "text": x + " " + nxt,
                              "main": not items and label.lower().startswith("loyer")})
                label = None
            if nxt:
                i += 1
        elif x.lower() not in ("dont", "détails des coûts", "coût additionnel"):
            label = x
        i += 1
    src["price_items"] = items
    src["features"] = [x for x in lines(soup.find(class_="FeaturesPreview") or node("cdp-features"))
                       if not re.match(r"^(?:Caractéristiques|Voir les \d+)", x)]
    src["features_ai"], src["features_complete"] = [], False
    ef, e = {}, {}
    el = node("cdp-energy-features")
    for li in el.find_all("li") if el is not None else []:
        parts = lines(li)
        if len(parts) >= 2:
            k = {"année de construction": "yearOfConstruction", "état": "state", "type de chauffage": "heatingSystem",
                 "sources d'énergie": "energySource"}.get(parts[0].lower().replace("’", "'"))
            if k:
                ef[k] = " ".join(parts[1:])
    src["energy_features"] = ef
    prev = node("cdp-energy-certificate-preview")
    for box in prev.find_all(attrs={"data-testid": "cdp-preview-scale"}) if prev is not None else []:
        h = box.find_previous(re.compile(r"^h[2-4]$"))
        hi = box.find(attrs={"data-testid": "cdp-preview-scale-highlighted"})
        letter = _letter(hi.get_text(" ")) if hi is not None else None
        if letter and h is not None:
            e["ges" if "serre" in h.get_text(" ").lower() else "dpe"] = letter
    src["energy"] = e
    keys = " ".join(lines(node("cdp-classified-keys")))
    m = re.search(r"Identifiant\s*:\s*([A-Z0-9]{8,20})", keys)
    if m:
        src["page_id"] = m.group(1)
    m = re.search(r"Référence annonce\s*:\s*(.+?)(?:\s+Signaler cette annonce|$)", keys)
    src["reference"] = _text(m.group(1)) if m else None
    photos = []
    slider = node("media-preview-slider")
    for img in slider.find_all("img", src=True) if slider is not None else []:
        if sl_image(img["src"]) and sl_image(img["src"]) not in photos:
            photos.append(sl_image(img["src"]))
    src["photos"], src["photos_complete"] = photos, False
    card = node("aviv.CDP.Contacting.ProviderSection.IntermediaryCard.Title.Link")
    src["agency"] = _text(card.get_text(" ")) if card is not None else None
    src["private"] = False if src["agency"] else (True if "Propriétaire particulier" in " ".join(
        lines(node("aviv.CDP.Contacting.ProviderSection"))) else None)
    for b in _blobs(cap, "ld_json"):                 # publication date: the RealEstateListing block
        try:
            ld = json.loads(b["text"])
        except ValueError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "RealEstateListing":
            src["created"] = _text(ld.get("datePosted"))
            src["property_type"] = _dig(ld, "itemOffered", "@type")
    return src


def _sl_ad_clean(cl: dict) -> dict:
    """The classified of an ad page for `raw_json.detail`: an explicit list of its parts. Never kept: the contact
    person, phone numbers, the agency's address, legal details and web links, a private owner's name, tracking /
    advertising / SEO objects, the visitor's search (`defaultBackToSearch`), the outline of the district (only its
    centre and radius), internal keys."""
    def prune(o):
        if isinstance(o, dict):
            return {k: prune(v) for k, v in o.items() if k not in ("key", "segments", "financialLink", "legalText", "version")}
        if isinstance(o, list):
            return [prune(v) for v in o]
        return o

    sec = cl.get("sections") if isinstance(cl.get("sections"), dict) else {}
    out = {k: cl[k] for k in ("id", "brand", "tags", "aiEnrichments") if k in cl}
    md = cl.get("metadata") if isinstance(cl.get("metadata"), dict) else {}
    out["metadata"] = {k: md[k] for k in ("legacyId", "creationDate", "updateDate", "isNewBuildProject") if k in md}
    rd = cl.get("rawData") if isinstance(cl.get("rawData"), dict) else {}
    out["rawData"] = {k: rd[k] for k in ("distributionType", "distributionSubType", "propertyType", "propertySubType",
                                         "propertyTypeLabel") if k in rd}
    loc = sec.get("location") if isinstance(sec.get("location"), dict) else {}
    geo = sl_geometry(loc.get("geometry"))
    prod = _dicts(_dig(cl, "legacyTracking", "products"))
    out["location"] = {"address": loc.get("address"), "isAddressPublished": loc.get("isAddressPublished"),
                       "geometry": geo, "geolocation": prod[0].get("product_geolocation") if prod else None,
                       "transport": prune(loc.get("transport"))}
    desc = sec.get("description") if isinstance(sec.get("description"), dict) else {}
    out["description"] = {k: desc.get(k) for k in ("headline", "description")}
    hf = sec.get("hardFacts") if isinstance(sec.get("hardFacts"), dict) else {}
    price = hf.get("price") if isinstance(hf.get("price"), dict) else {}
    out["hardFacts"] = {"title": hf.get("title"), "keyfacts": hf.get("keyfacts"), "facts": hf.get("facts"),
                        "price": {k: price[k] for k in ("value", "formatted", "additionalInformation", "chargesLabel",
                                                        "ariaLabel", "history") if k in price}}
    for k in ("energy", "price", "features"):
        if isinstance(sec.get(k), dict):
            out[k] = prune(sec[k])
    out["keys"] = [{k: x.get(k) for k in ("label", "value")} for x in _dicts(_dig(sec, "key", "keys"))]
    out["gallery"] = [{"url": i.get("url"), "classification": _dig(i, "classification", "name")}
                      for i in _dicts(_dig(sec, "gallery", "images"))]
    medias = _dig(cl, "domains", "medias")
    medias = medias if isinstance(medias, dict) else {}
    out["floorplans"] = [i.get("url") for i in _dicts(medias.get("floorplans"))]
    out["virtualTours"] = [i.get("url") for i in _dicts(medias.get("virtualTours"))]
    prov = _dig(cl, "contactSections", "provider")
    prov = prov if isinstance(prov, dict) else {}
    private = prov.get("isPrivateOwner")
    out["provider"] = {"isPrivateOwner": private, "publisherType": prov.get("publisherType"),
                       "agency": None if private is not False else _dig(prov, "intermediaryCard", "title")}
    return out


def sl_ad_draft(src: dict, url: str | None, basis: str, item: dict) -> Draft | None:
    """The intermediate dict of an ad page -> Draft (same columns and `facts` / `extra` keys as the leboncoin ad)."""
    sid = src.get("id")
    if not isinstance(sid, str) or not sid:
        return None
    rec: dict = {"url": url, "title": src.get("headline") or src.get("kind_label")}
    extra: dict = {"legacy_id": src.get("legacy_id")}
    facts: dict = {}
    p_rec, p_facts, p_extra = sl_price_facts(src.get("price_items") or [], src.get("price_label"), src.get("headline_price"))
    rec.update(p_rec), facts.update(p_facts), extra.update(p_extra)
    if _SALE_PAGE.get():
        # a sale page: the cost lines as written ("Taxe foncière", "Honoraires à la charge de…"), for sale_rules
        lines = [" ".join(x for x in (it.get("label"), it.get("text")) if isinstance(x, str) and x.strip())
                 for it in src.get("price_items") or [] if isinstance(it, dict)]
        if any(lines):
            extra["sale_lines"] = [x[:300] for x in lines if x][:40]
    f_rec, f_facts = sl_feature_facts(src.get("features") or [], positives=bool(src.get("features_complete")))
    hard = src.get("facts") or {}

    def split(key):
        return (hard.get(key) or {}).get("splitValue")

    rec["surface"] = _num(split("livingSpace"), 5, 2000)
    rec["rooms"] = _int(split("numberOfRooms"), 1, 30)
    rec["bedrooms"] = _int(split("numberOfBedrooms"), 0, 30)
    if "numberOfFloors" in hard:                      # despite its name: the floor of the flat
        fl, n = _floor((hard["numberOfFloors"] or {}).get("value"))
        rec["floor"], rec["floors_in_building"] = fl, n
    rec.update({k: v for k, v in f_rec.items() if rec.get(k) is None})     # 'Étage 3ème / 5' completes '3ème étage'
    facts.update({k: v for k, v in f_facts.items() if k not in facts})
    if "plotSpace" in hard:
        facts["land_m2"] = _num(split("plotSpace"), 1, 100000)
    avail = (hard.get("availability") or {}).get("value")
    if isinstance(avail, str) and avail.strip():
        facts.setdefault("available", _text(avail))
        if "available_at" not in rec and _sl_date(avail):
            rec["available_at"] = _sl_date(avail)
    addr = src.get("address") or {}
    rec["city"], rec["postal_code"] = _text(addr.get("city")), _text(addr.get("zipCode"))
    rec["address"] = _text(addr.get("street")) or _text(addr.get("district"))
    facts["address_published"] = src.get("address_published")
    geo = src.get("geometry")
    if geo:
        rec["lat"], rec["lon"] = geo["lat"], geo["lon"]
        level = src.get("geo_level")
        if geo["type"] == "Point":
            # a pin. "localisation_street": the street of the address (no number is published) -> within
            # SL_STREET_PRECISION_M (ASSUMPTION); "localisation_district" / unknown: the centre of a district
            # (several ads share the very same point) -> city-level, no precision
            if level == "localisation_street" and src.get("address_published") is True:
                rec["geo_precision_m"] = SL_STREET_PRECISION_M
            extra["geo_basis"] = f"point/{level or 'unknown'}"
        else:
            # the outline of the district (or of the commune when the ad names no district): its centre, city-level
            extra["geo_basis"] = f"area/{'district' if addr.get('district') else 'commune'}"
            extra["geo_radius_m"] = geo.get("radius_m")
    ef = src.get("energy_features") or {}
    rec["year_built"] = _int(ef.get("yearOfConstruction"), 1500, 2100)
    heat = [x for x in (ef.get("heatingSystem"), ef.get("energySource")) if x]
    if heat:
        rec["heating"] = ", ".join(heat)              # "Chauffage individuel: Radiateur, Gaz" ("central" is not "collectif")
    facts["condition"] = ef.get("state")
    e = src.get("energy") or {}
    rec["dpe"], rec["ges"] = e.get("dpe"), e.get("ges")
    for k_src, k in (("dpe_value", "dpe_value"), ("ges_value", "ges_value"), ("final_energy", "final_energy_kwh_m2"),
                     ("dpe_regime", "dpe_regime"), ("dpe_note", "dpe_note"), ("excessive", "energy_excessive"),
                     ("cost_ref_year", "energy_cost_ref_year"), ("cost_ref_date", "energy_cost_ref_date")):
        facts[k] = e.get(k_src)
    if e.get("cost_low") is not None and e.get("cost_high") is not None:
        facts["energy_cost_low"], facts["energy_cost_high"] = e["cost_low"], e["cost_high"]
    text = src.get("description")
    if isinstance(text, str) and text.strip():
        rec["description"] = text.strip()
    photos = []
    for u in src.get("photos") or []:
        u = sl_image(u)
        if u and u not in photos:
            photos.append(u)
    if photos:
        rec["photos"], rec["thumbnail_url"] = photos, photos[0]
        extra["image_keys"] = image_keys(photos)
        if not src.get("photos_complete"):
            extra["photos_partial"] = True
    plans = [u for u in (sl_image(x) for x in src.get("floorplans") or []) if u]
    if plans:
        extra["floorplans"] = plans
    extra["virtual_tour"] = src.get("virtual_tour")
    rec["published_at"] = src.get("created")
    facts["updated_at"] = src.get("updated")
    if isinstance(src.get("private"), bool):
        extra["advertiser_type"] = "private" if src["private"] else "pro"
    extra["publisher_type"] = src.get("publisher_type")
    if src.get("private") is False:
        rec["agency_name"] = src.get("agency")
    rec["reference"] = src.get("reference")
    kind = src.get("kind_label") or ""
    rec["property_type"] = _ptype(kind) if re.search(r"coloc|chambre", kind.lower()) \
        else ({"APARTMENT": "flat", "HOUSE": "house"}.get(src.get("property_type")) or _ptype(kind))
    facts["kind_label"] = src.get("kind_label")
    if src.get("features_ai"):
        extra["site_ai_features"] = src["features_ai"]          # detected by the site in the text: not facts
    if not src.get("features_complete") and src.get("features"):
        extra["features_preview_only"] = True
    if src.get("features"):
        facts["amenities"] = src["features"]
    extra["previous_price"] = src.get("previous_price")
    facts["rent_control"] = src.get("rent_control")
    tags = src.get("tags") or {}
    for k_src, k in (("isExclusive", "exclusive"), ("isNew", "new")):
        if tags.get(k_src):
            extra[k] = True
    return Draft("seloger", sid, "ad", _known(rec), item, basis, facts=_known(facts), extra=_known(extra))


def _sl_not_an_ad(cap: dict, sid: str | None, blob_error: str | None) -> str:
    """Why an ad URL gave no ad: one line for `capture_log` (expired ad, challenge page, error page, cut capture)."""
    title = _text(cap.get("title")) or ""
    text = (cap.get("text") or "")[:1500]
    blobs = [b.get("id") or b.get("kind") for b in cap.get("json") or [] if isinstance(b, dict)]
    cut = [b.get("id") or b.get("kind") for b in cap.get("json") or [] if isinstance(b, dict) and b.get("truncated")]
    if SL_CHALLENGE_HINT.search(title) or (len(cap.get("text") or "") < 600 and SL_CHALLENGE_HINT.search(text)):
        kind = "challenge or block page"
    elif SL_GONE_HINT.search(title) or SL_GONE_HINT.search(text[:600]):
        kind = "the ad seems gone (expired / removed page)"
    elif cut:
        kind = f"embedded data cut by the size limit ({', '.join(map(str, cut))})"
    else:
        kind = "not an ad page (no classified data, no ad markup)"
    start = re.sub(r"\s+", " ", text)[:160]
    return (f"seloger ad page {sid or '?'}: {kind}; title={title[:120]!r}; text starts {start!r}; "
            f"blobs={blobs}" + (f"; site error={blob_error}" if blob_error else ""))


def sl_ad_page(doc: dict) -> Draft:
    """The draft of a SeLoger ad page. Raises ParseProblem (expired page, challenge, error page, unknown shape)."""
    cap = doc.get("capture") or {}
    sid, url = sl_id_from_url(doc.get("url") or "")
    if sid is None:
        sid, url = sl_id_from_url(cap.get("canonical") or "")
    cl, blob_error = sl_ad_classified(cap)
    if cl is not None and sid is not None and cl["id"] != sid:
        cl = None                                     # navigation inside the page: the blob is another ad's
    if cl is not None and cap.get("blob_fresh") is False and sid is None:
        cl = None
    if cl is not None:
        src = _sl_src_from_blob(cl)
        d = sl_ad_draft(src, url, "blob", _sl_ad_clean(cl))
        if d is not None:
            return d
    # older guess, kept: a classified with `hardFacts` anywhere in `__UFRN_FETCHER__` (shape of a search result)
    state = sl_state(cap)
    cands = [x for x in _walk(state) if isinstance(x.get("id"), str) and isinstance(x.get("hardFacts"), dict)] \
        if state is not None else []
    e = next((x for x in cands if sid is not None and x["id"] == sid), None)
    if e is None and sid is None and len(cands) == 1:
        e = cands[0]
    if e is not None:
        d = sl_entry_draft(e, "ad")
        if d is not None:
            if "url" not in d.record and url:
                d.record["url"] = url
            return d
    src = _sl_src_from_page(cap, sid)
    if src is not None:
        if src.get("page_id") and sid and src["page_id"] != sid:
            raise ParseProblem(f"seloger ad page {sid}: the page shows another ad ({src['page_id']})")
        src["id"] = src.get("id") or src.get("page_id")
        item = {"from": "page", "kind_label": src.get("kind_label"), "price_items": src.get("price_items"),
                "features": src.get("features"), "energy_features": src.get("energy_features")}
        d = sl_ad_draft(src, url, "html", item)
        if d is not None and (d.record.get("rent_cc") is not None or d.record.get("rent_hc") is not None
                              or d.record.get("description")):
            return d
    raise ParseProblem(_sl_not_an_ad(cap, sid, blob_error))


def parse_seloger(doc: dict) -> list[Draft]:
    cap = doc.get("capture") or {}
    state = sl_state(cap)
    if doc.get("page_type") == "ad":
        return [sl_ad_page(doc)]

    by_id: dict[str, Draft] = {}
    for e in sl_search_entries(state):
        d = sl_entry_draft(e, "search")
        if d is not None and d.external_id not in by_id:
            by_id[d.external_id] = d
    cards = _all_cards(cap, sl_cards(cap.get("html") or ""), sl_id_from_url, sl_card_from_lines)
    shown = {c["id"] for c in cards}
    out = []
    for c in cards:
        d = by_id.pop(c["id"], None)
        if d is not None:
            d.basis, d.shown = "blob+html", True
            for k_card, k_rec in (("floor", "floor"), ("floors", "floors_in_building")):
                if c.get(k_card) is not None and d.record.get(k_rec) is None:
                    d.record[k_rec] = c[k_card]
            if c.get("price") is not None and d.extra.get("price_basis") == "cc" and d.record.get("rent_cc") is not None \
                    and abs(c["price"] - d.record["rent_cc"]) >= 1:
                d.record["rent_cc"], d.extra["price_from"] = c["price"], "card"   # what the page shows now
        else:
            d = sl_card_draft(c)
        if d is not None:
            out.append(d)
    for d in by_id.values():
        d.shown = d.external_id in shown or (not shown and cap.get("blob_fresh") is not False)
        out.append(d)
    if not out:
        raise ParseProblem("seloger search page: no classified in __UFRN_FETCHER__ and no result card in the HTML")
    return out


# =============================================================================================================
# PAP (pap.fr) — search cards and ad page VALIDATED on real captures (2026-11-17); the generic first parser below
# remains the base of the ad-page reading and the only reading of a page of another shape
# =============================================================================================================
# Written on 2026-11-16 WITHOUT any real capture of a pap.fr page (the extension did not capture the site yet).
# Everything below is a hypothesis, except three things read in real data: the ad id (Jinka relays PAP ads with
# `external_id` = 9 digits, e.g. 996100441, and `reference` = "G61/0441"), the picture host
# (`cdn.pap.fr/photos/pap/<aa>/<bb>/<32 hex>/<x>-p1.jpg`) and the search address quoted by PAP's own e-mails
# (`/annonce/location-appartement-maison-…-g101g102g103-a-partir-du-2-pieces-jusqu-a-1500-euros`).
# So this parser reads only generic material — JSON-LD blocks, `og:*` / `description` meta tags, then unambiguous
# lines of the page text — leaves unknown what it does not find, and REFUSES (ParseProblem -> `capture_log.error` ->
# PROBLEM line of `status`) a page that does not give the minimum, instead of guessing. To revisit with the first
# real captures (then raise PARSER_VERSION).
# Validation state (2026-11-17). SEARCH cards: validated on the first real capture (12 cards read, every field checked
# against the page). AD page: validated the same day on 21 real ad captures (extension 0.5.1; 16 flats / 1 house of
# the owner's search and 5 flat-share ads): a page of the REAL shape — a JSON-LD `Product` block plus `h1.item-title`
# — is read by `_pap_page` on top of the generic reading and its drafts carry `extra.parser = "pap-ad"`; any other
# page still goes through the first, generic parser alone and says `extra.parser = "pap-unvalidated"`.
# NOT validated on real data: the map point (seen in ONE capture), a price stated without charges (the 21 pages all
# say "Loyer charges comprises"), the page of a removed ad. `PAP_VALIDATED` = search and ad page validated.
PAP_SEARCH_VALIDATED = True
PAP_AD_VALIDATED = True
PAP_VALIDATED = PAP_SEARCH_VALIDATED and PAP_AD_VALIDATED
PAP_HOST = "www.pap.fr"
PAP_AD_PATH = re.compile(r"^/annonces?/(?:[a-z0-9-]*-)?(r\d{6,})/?$", re.I)      # HYPOTHESIS: /annonces/<slug>-r<digits>
PAP_IMAGE = re.compile(r"^https://cdn\.pap\.fr/photos/[^\s?#]+\.(?:jpe?g|png|webp)(?:\?[^\s]*)?$", re.I)
PAP_LD_TYPES = {"apartment", "house", "residence", "singlefamilyresidence", "accommodation", "product", "offer",
                "realestatelisting", "place", "rentaction"}
PAP_SKU = re.compile(r"^[a-z]+-(\d{6,})$", re.I)                    # Product.sku: "location-995900145" = the ad's number
PAP_MONTHS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "août": 8,
              "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12}
PAP_PUBLISHED = re.compile(r"Publi[ée]e?\s+le\s+(\d{1,2})(?:er)?\s+([a-zéûô]+)\s+(\d{4})", re.I)
PAP_GALLERY = 'a[data-fancybox="galerie"]'                        # the ad's OWN pictures (carousel or `.no-carousel`)
PAP_PRICE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ .  ]?\d{3})?)(?:,\d{1,2})?\s?(?:€|euros?\b|EUR\b)", re.I)
# a sale page only (`_SALE_PAGE`): up to two groups of thousands ("1 250 000 €")
PAP_PRICE_SALE = re.compile(PAP_PRICE.pattern.replace(r"\d{3})?)", r"\d{3}){0,2})", 1), re.I)


def _pap_price() -> re.Pattern:
    return PAP_PRICE_SALE if _SALE_PAGE.get() else PAP_PRICE
PAP_CC = re.compile(r"charges\s+comprises|\bC\.?C\b\.?|\bTCC\b", re.I)
PAP_HC = re.compile(r"hors\s+charges|\bH\.?C\b\.?|(?:\+|plus)\s*(?:les\s+)?charges|charges\s+en\s+(?:sus|plus)", re.I)
PAP_CHARGES = re.compile(r"(?:dont|\+|plus|provisions?\s+(?:pour|sur)|et)\s+(?:les\s+)?charges[^\d\n€]{0,40}?(\d{1,4})\s?(?:€|euros?\b)"
                         r"|(?<![\d.,])(\d{1,4})\s?(?:€|euros?)\s+(?:de\s+|pour\s+les\s+)?(?:provisions?\s+(?:pour|sur)\s+)?charges\b", re.I)
PAP_REF = re.compile(r"\bR[ée]f(?:[ée]rence)?\.?\s*:?\s*([A-Z0-9]{2,5}/[A-Z0-9]{3,6})\b")       # "Réf. : G61/0441" (shape relayed by Jinka)
_PAP_WORD = r"[A-ZÀ-Ü][\w'’]*"
PAP_CITY = re.compile(rf"((?:L['’]|Le |La |Les )?{_PAP_WORD}(?:[- ](?:(?:en|sur|sous|le|la|les|lès|l[èe]s|de|du|des|aux?)[- ]|d['’]|l['’])*{_PAP_WORD})*)"
                      r"\s*\((\d{5})\)")
PAP_GONE_HINT = re.compile(r"annonce[^.\n]{0,60}(?:n['’]est plus|n['’]existe plus|plus disponible|expir[ée]e|"
                           r"supprim[ée]e|retir[ée]e|d[ée]sactiv[ée]e)|page (?:introuvable|non trouv[ée]e)|erreur 404", re.I)
PAP_CHALLENGE_HINT = re.compile(r"captcha|datadome|cloudflare|robot|v[ée]rification|access denied|acc[èe]s refus[ée]|"
                                r"just a moment|un instant", re.I)


def pap_id_from_url(url: str) -> tuple[str | None, str | None]:
    """(ad id, canonical ad URL) of a pap.fr ad address, else (None, None). The id keeps its leading "r"
    ("r996100441"), like the ids of the alert e-mail links (mail.SITES)."""
    try:
        u = urlsplit((url or "").strip())
        host = (u.hostname or "").lower()
    except ValueError:
        return None, None
    if u.scheme and not (host == "pap.fr" or host.endswith(".pap.fr")):
        return None, None
    m = PAP_AD_PATH.match(u.path)
    if not m:
        return None, None
    return m.group(1).lower(), f"https://{PAP_HOST}{u.path.rstrip('/')}"


def _pap_lines(text) -> list[str]:
    out = [re.sub(r"[ \t  ]+", " ", x).strip() for x in str(text or "").split("\n")]
    return [x for x in out if x]


def _pap_amount(text) -> float | None:
    """The first amount in euros of a text: '1.018 €' / '1 018 €' / '1018 euros' -> 1018.0."""
    m = _pap_price().search(str(text or "").replace("&euro;", "€"))
    return _num(re.sub(r"[ .  ]", "", m.group(1)), 1, _hi()) if m else None


def _pap_basis(text) -> str | None:
    """'cc' / 'hc' when the text SAYS whether its price includes the charges; None when it does not, or says both."""
    t = str(text or "")
    cc, hc = bool(PAP_CC.search(t)), bool(PAP_HC.search(t))
    return "cc" if cc and not hc else "hc" if hc and not cc else None


def _pap_facts_from_text(text: str) -> dict:
    """What a short text (title, tags, card) states without ambiguity: rooms, bedrooms, surface, kind, city + postal
    code. Nothing else is read."""
    t = re.sub(r"[  ]", " ", str(text or ""))
    out: dict = {}
    m = re.search(r"(?<!\d)(\d{1,2})\s*pi[èe]ces?\b", t, re.I)
    if m:
        out["rooms"] = _int(m.group(1), 1, 30)
    elif re.search(r"\bstudio\b", t, re.I):
        out["rooms"] = 1
    m = re.search(r"(?<!\d)(\d{1,2})\s*chambres?\b", t, re.I)
    if m:
        out["bedrooms"] = _int(m.group(1), 0, 30)
    m = re.search(r"(?<![\d.,])(\d{1,4}(?:[.,]\d{1,2})?)\s*m(?:²|2\b)", t)
    if m:
        out["surface"] = _num(m.group(1), 5, 2000)
    m = re.search(r"\b(appartement|maison|studio|duplex|triplex|loft|villa|pavillon|chambre|colocation)\b", t, re.I)
    if m:
        out["kind_label"] = m.group(1).capitalize()
    m = PAP_CITY.search(t)                             # "Ville-Exemple (78999)", "Bourg-sur-Exemple (95999)"
    if m:
        city = re.sub(r"^(?:(?:Location|Locations|Appartement|Maison|Studio|Duplex|Triplex|Loft|Villa|Pavillon|Meubl[ée]e?|Vide|"
                      r"Pi[èe]ces?|Chambres?)\s+)+", "", m.group(1))        # capitalised words of a title, not the place
        out["city"], out["postal_code"] = _text(city), m.group(2)
    return out


def _pap_ld(cap: dict) -> tuple[dict, list[str]]:
    """Fields stated by the JSON-LD blocks of the page (schema.org vocabulary; which types PAP emits is unknown):
    ({name, description, price, surface, rooms, bedrooms, city, postal_code, street, lat, lon, images, posted,
    type}, [@type values seen]). The first value found for each field is kept."""
    out: dict = {}
    types: list[str] = []

    def put(k, v):
        if v is not None and v != "" and v != [] and k not in out:
            out[k] = v

    for b in _blobs(cap, "ld_json"):
        try:
            doc = json.loads(b["text"])
        except ValueError:
            continue
        for d in _walk(doc):
            t = d.get("@type")
            ts = [str(x) for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]
            types += [x for x in ts if x not in types]
            if not any(x.lower() in PAP_LD_TYPES for x in ts):
                continue                              # BreadcrumbList, Organization, WebSite...: nothing about the ad
            low = {x.lower() for x in ts}
            if isinstance(d.get("offers"), dict) and isinstance(d["offers"].get("url"), str):
                put("offer_url", d["offers"]["url"])
            if low & {"apartment", "house", "singlefamilyresidence"}:
                put("type", "house" if low & {"house", "singlefamilyresidence"} else "flat")
            put("name", _text(_html.unescape(d["name"])) if isinstance(d.get("name"), str) else None)
            # REAL page (2026-11-17): one `Product` — sku "location-<ad number>", offers.url = the ad's address,
            # additionalProperty = [{name: Surface | Nombre de pièces | Type de bien | Meublé | Balcon / Terrasse |
            # Ascenseur | Dernier étage, value}], address.streetAddress = the street WITHOUT its number
            if "product" in low:
                out["product"] = True
                m = PAP_SKU.match(d["sku"].strip()) if isinstance(d.get("sku"), str) else None
                put("sku_id", "r" + m.group(1) if m else None)
                props = {}
                for pv in d.get("additionalProperty") if isinstance(d.get("additionalProperty"), list) else []:
                    if isinstance(pv, dict) and isinstance(pv.get("name"), str) and pv.get("value") is not None:
                        props.setdefault(_text(pv["name"]), pv["value"])
                put("props", props)
                put("surface", _num(props.get("Surface"), 5, 2000))
                put("rooms", _int(props.get("Nombre de pièces"), 1, 30))
                put("bedrooms", _int(props.get("Nombre de chambres"), 0, 30))
            if isinstance(d.get("description"), str) and d["description"].strip():
                put("description", d["description"].strip())
            offers = d.get("offers") if isinstance(d.get("offers"), (dict, list)) else None
            for o in ([offers] if isinstance(offers, dict) else offers or []) + ([d] if "offer" in low else []):
                if isinstance(o, dict):
                    spec = o.get("priceSpecification") if isinstance(o.get("priceSpecification"), dict) else {}
                    put("price", _num(o.get("price") if o.get("price") is not None else spec.get("price"), 1, _hi()))
            fs = d.get("floorSize")
            put("surface", _num(fs.get("value") if isinstance(fs, dict) else fs, 5, 2000))
            nr = d.get("numberOfRooms")
            put("rooms", _int(nr.get("value") if isinstance(nr, dict) else nr, 1, 30))
            put("bedrooms", _int(d.get("numberOfBedrooms"), 0, 30))
            addr = d.get("address") if isinstance(d.get("address"), dict) else {}
            put("city", _text(addr.get("addressLocality")))
            pc = _text(str(addr["postalCode"])) if addr.get("postalCode") is not None else None
            put("postal_code", pc if pc and re.fullmatch(r"\d{5}", pc) else None)
            put("street", _text(addr.get("streetAddress")))
            geo = d.get("geo") if isinstance(d.get("geo"), dict) else {}
            lat, lon = _num(geo.get("latitude"), 40, 52), _num(geo.get("longitude"), -6, 10)
            if lat is not None and lon is not None:
                put("lat", lat), put("lon", lon)
            img = d.get("image")
            imgs = [x.get("url") if isinstance(x, dict) else x for x in (img if isinstance(img, list) else [img])]
            put("images", [x for x in imgs if isinstance(x, str) and PAP_IMAGE.match(x)])
            put("posted", _text(d.get("datePosted")))
    return out, types


def _pap_not_an_ad(cap: dict, sid: str | None, missing: list[str], ld_types: list[str]) -> str:
    """Why a pap.fr ad address gave no listing: one line for `capture_log` (so that the first real captures tell
    what the page holds)."""
    title = _text(cap.get("title")) or ""
    text = cap.get("text") or ""
    if PAP_CHALLENGE_HINT.search(title) or (len(text) < 600 and PAP_CHALLENGE_HINT.search(text)):
        kind = "challenge or block page"
    elif PAP_GONE_HINT.search(title) or PAP_GONE_HINT.search(text[:600]):
        kind = "the ad seems gone (expired / removed page)"
    else:
        kind = "minimum not found (" + ", ".join(missing) + ")"
    meta = sorted(k for k in (cap.get("meta") or {}) if isinstance(k, str))[:12]
    start = re.sub(r"\s+", " ", text[:1500])[:160]
    return (f"pap ad page {sid or '?'}: {kind}; title={title[:120]!r}; ld types={ld_types}; "
            f"meta={meta}; text starts {start!r}")


def _pap_yes(v) -> bool | None:
    t = str(v).strip().lower() if v is not None else ""
    return True if t in ("oui", "true", "1") else False if t in ("non", "false", "0") else None


def _pap_page(soup) -> dict:
    """What the REAL ad page states in its markup (21 captures of 2026-11-17; every key absent when not found):
      h1.item-title (+ span.item-price)      title, price, "City (postal code of the AD)" — the code may be absent
      p.item-date                             "Réf. : G59/0145 / Publié le 17 novembre 2026" (no date on an "Annonce exclusive")
      a[data-fancybox="galerie"]              the ad's own pictures, in order (inside `.owl-carousel`, or `.no-carousel`
                                              for a single picture) = JSON-LD `image`
      .item-description h2                    "Ville-Exemple (78999)": the commune and the COMMUNE's main postal code
      .item-description ul.item-tags li       "4 pièces", "3 chambres", "90 m²", "Terrain 120 m²", "Chambre en colocation"
      a.dialog-box-handler-carte              "Voir l'adresse du bien sur une carte" | "Voir la commune sur une carte"
      #carte_mappy[data-thunderforest]        {"center": ["lat", "lon"], "zoom": 15} — only in a page captured before
                                              its scripts moved the dialogs away (1 capture of 21)
      ul.item-transports .label               nearest stations
      "Conditions financières" row            <b>Loyer charges comprises</b> 1.850 € / mois, <b>Dont charges</b> 250 € /
                                              mois, <b>Dépôt de garantie</b> 1.600 €
      .energy-indice / .ges-indice li.active  DPE / GES letter (blocks absent when the ad gives none)
      .tel-wrapper                            "Appeler le propriétaire : <number>" in clear (11 of 21); never stored
      .annonce-exclusive-text                 "Annonce exclusive" badge
    """
    out: dict = {}
    h1 = soup.select_one("h1.item-title")
    if h1 is None:
        return out
    out["real"] = True
    price = h1.select_one(".item-price")
    out["price"] = _pap_amount(price.get_text(" ")) if price is not None else None
    out["title"] = _text(" ".join(t for t in h1.find_all(string=True) if price is None or price not in t.parents))
    date = soup.select_one(".item-date")
    if date is not None:
        t = date.get_text(" ")
        m = PAP_REF.search(t)
        out["reference"] = m.group(1) if m else None
        m = PAP_PUBLISHED.search(t)
        if m and m.group(2).lower() in PAP_MONTHS and 1 <= int(m.group(1)) <= 31:
            out["published"] = f"{int(m.group(3)):04d}-{PAP_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    out["gallery"] = _pap_dedup(a.get("href") for a in soup.select(PAP_GALLERY))
    box = soup.select_one(".item-description")
    if box is not None:
        h2 = box.find("h2")
        m = re.fullmatch(r"\s*(.+?)\s*(?:\((\d{5})\))?\s*", h2.get_text(" ")) if h2 is not None else None
        if m:
            out["commune"], out["commune_code"] = _text(m.group(1)), m.group(2)
        out["tags"] = [x for x in (_text(li.get_text(" ")) for li in box.select("ul.item-tags li")) if x]
        p = next((x for x in box.select("div > p") if len(x.get_text(strip=True)) >= 20), None)
        if p is not None:
            for br in p.find_all("br"):
                br.replace_with("\n")
            out["description"] = re.sub(r"[ \t]*\n[ \t]*", "\n", re.sub(r"\n{3,}", "\n\n", re.sub(r"\n\s*\n", "\n\n", p.get_text()))).strip()
    out["transports"] = [x for x in (_text(e.get_text(" ")) for e in soup.select(".item-transports .label")) if x][:8]
    a = soup.select_one("a.dialog-box-handler-carte")
    if a is not None:
        t = a.get_text(" ").lower()
        out["map_level"] = "address" if "adresse" in t else "commune" if "commune" in t else None
    el = soup.select_one("[data-thunderforest]")
    if el is not None:
        try:
            c = json.loads(el["data-thunderforest"]).get("center")
            lat, lon = _num(c[0], 40, 52), _num(c[1], -6, 10)
            if lat is not None and lon is not None:
                out["lat"], out["lon"] = lat, lon
        except (ValueError, TypeError, IndexError, AttributeError, KeyError):
            pass
    fin: dict = {}
    for b in soup.find_all("b"):
        label = (_text(b.get_text(" ")) or "").lower()
        key = ("cc" if re.fullmatch(r"loyer charges comprises", label) else "hc" if re.fullmatch(r"loyer hors charges", label)
               else "charges" if re.fullmatch(r"dont charges|charges|provisions? (?:pour|sur) charges", label)
               else "deposit" if re.fullmatch(r"d[ée]p[ôo]t de garantie", label) else None)
        if key and b.parent is not None and key not in fin:
            value = b.parent.get_text(" ").replace(b.get_text(" "), " ", 1)
            fin[key] = _pap_amount(value)
            if key == "charges" and fin[key] is None and re.search(r"(?<![\d.,])0\s*€", value):
                fin["charges_zero"] = True               # "Dont charges 0 € / mois"
    out["finance"] = fin
    for key, sel in (("dpe", ".energy-indice li.active"), ("ges", ".ges-indice li.active")):
        hit = soup.select(sel)
        out[key] = _letter(hit[0].get_text(strip=True)) if len(hit) == 1 else None
    out["phone_shown"] = soup.select_one(".tel-wrapper") is not None
    out["exclusive"] = soup.select_one(".annonce-exclusive-text") is not None
    out["virtual_tour"] = soup.select_one(".icon-tour-3d, a[href*='matterport.com']") is not None
    return out


def _pap_street(street, city) -> str | None:
    """`address.streetAddress` of the real page: the street NAME as the owner typed it, its number removed by the site
    ("Rue Danton", "bis Rue de Liege 95999 Ville-Exemple", "Rue Passe-Partout, 95998 Bourg-Exemple", "Val-Exemple",
    ""). Returns the street without the trailing "postal code + commune" and the orphan "bis" / "b"; None when
    nothing but the commune is left."""
    t = _text(street)
    if not t:
        return None
    t = re.sub(r"[\s,;-]*\b\d{5}\b.*$", "", t).strip(" ,;-")
    t = re.sub(r"^(?:bis|ter|quater|[bt])\s+(?=\S)", "", t, flags=re.I).strip()
    if not t or (city and t.casefold() == str(city).casefold()):
        return None
    return t


def pap_ad_page(doc: dict) -> Draft:
    """The draft of a pap.fr ad page, or ParseProblem. MINIMUM: the ad id (`r<digits>`, from the address), a rent,
    and a surface or a title — an ad page of a rental always shows these; without them the page is not what this
    parser believes it is, and nothing is stored."""
    cap = doc.get("capture") or {}
    meta = cap.get("meta") if isinstance(cap.get("meta"), dict) else {}
    sid, url = pap_id_from_url(doc.get("url") or "")
    for other in (cap.get("canonical"), meta.get("og:url")):
        oid, ourl = pap_id_from_url(other) if isinstance(other, str) else (None, None)
        if sid is None:
            sid, url = oid, ourl
        elif oid is not None and oid != sid:
            raise ParseProblem(f"pap ad page {sid}: the page describes another ad ({oid})")
    ld, ld_types = _pap_ld(cap)
    for oid in (ld.get("sku_id"), pap_id_from_url(ld.get("offer_url") or "")[0]):      # the page's DATA names its ad
        if sid is None and oid is not None:
            sid, url = oid, pap_id_from_url(ld.get("offer_url") or "")[1] or f"https://{PAP_HOST}/annonces/{oid}"
        elif oid is not None and oid != sid:
            raise ParseProblem(f"pap ad page {sid}: the page describes another ad ({oid})")
    if sid is None:
        raise ParseProblem(_pap_not_an_ad(cap, None, ["ad id r<digits> in the address"], ld_types))
    text = cap.get("text") or ""
    lines = _pap_lines(text)
    html = cap.get("html") or ""
    soup = BeautifulSoup(html, "html.parser") if html else None
    h1 = _text(soup.h1.get_text(" ")) if soup is not None and soup.h1 is not None else None
    page = _pap_page(soup) if soup is not None else {}
    real = bool(page.get("real") and ld.get("product"))              # the shape validated on real captures
    parser = "pap-ad" if real else "pap-unvalidated"
    og_title, page_title = _text(meta.get("og:title")), _text(cap.get("title"))
    meta_desc = _text(meta.get("og:description")) or _text(meta.get("description"))
    basis_parts = []

    # ---- rent: JSON-LD, else the heading, else the first amount of the page's own title lines -----------------
    head = " ".join(x for x in (h1, og_title, page_title) if x)
    price, price_from = ld.get("price"), "ld_json"
    if price is None and page.get("price") is not None:
        price, price_from = page["price"], "h1"
    if price is None:
        price, price_from = _pap_amount(h1), "h1"
    if price is None:
        price, price_from = _pap_amount(og_title) or _pap_amount(page_title), "title"
    if price is None:
        # text fallback: a line that is nothing but an amount ("1.018 €", "1 018 € CC", "1018 € / mois")
        for x in lines[:80]:
            if re.fullmatch(r"(?:loyer\s*:?\s*)?\d[\d .]*\s?(?:€|euros?)(?:\s*(?:/|par)\s*mois)?(?:\s*(?:CC|HC|charges comprises|hors charges))?\.?", x, re.I):
                price, price_from = _pap_amount(x), "text"
                break
    # ---- facts: JSON-LD, then the heading / title, then the text lines made of facts only ---------------------
    stated = _pap_facts_from_text(head)
    tag_lines = [x for x in lines[:200] if len(x) <= 40 and re.fullmatch(
        r"\d{1,2}\s*pi[èe]ces?|\d{1,2}\s*chambres?|\d{1,4}(?:[.,]\d{1,2})?\s*m(?:²|2)(?:\s+habitables?)?", x, re.I)]
    from_tags = _pap_facts_from_text(" · ".join(page.get("tags") or tag_lines))
    where = _pap_facts_from_text(" \n ".join([head] + [x for x in lines[:60] if len(x) <= 80 and re.search(r"\(\d{5}\)", x)]))

    def pick(key, ld_key=None):
        for src, name in ((ld, "ld_json"), (stated, "title"), (from_tags, "text")):
            v = src.get(ld_key or key) if src is ld else src.get(key)
            if v is not None:
                if name not in basis_parts:
                    basis_parts.append(name)
                return v
        return None

    surface, rooms, bedrooms = pick("surface"), pick("rooms"), pick("bedrooms")
    title = page.get("title") or h1 or ld.get("name") or og_title or page_title
    if title:
        title = re.sub(r"\s*[-|]\s*(?:PAP(?:\.fr)?|De Particulier [àa] Particulier).*$", "", title, flags=re.I).strip() or None
        if title and re.fullmatch(r"(?:PAP(?:\.fr)?|De Particulier [àa] Particulier)\W*", title, re.I):
            title = None                               # the site's name is not the title of an ad
    missing = [w for w, ok in (("rent", price is not None), ("surface or title", surface is not None or bool(title))) if not ok]
    if missing or PAP_CHALLENGE_HINT.search(page_title or "") or (price is None and PAP_GONE_HINT.search(text[:600])):
        raise ParseProblem(_pap_not_an_ad(cap, sid, missing or ["an ad"], ld_types))

    rec: dict = {"url": url, "title": title, "surface": surface, "rooms": rooms, "bedrooms": bedrooms}
    extra: dict = {"parser": parser, "price_from": None if price_from == "ld_json" else price_from}
    facts: dict = {}
    fin = page.get("finance") or {}
    # ---- price basis: only what the page SAYS next to its price; otherwise ASSUMED with charges (flagged) ------
    near = [x for x in lines[:200] if _pap_price().search(x) and len(x) <= 160]
    said = _pap_basis(" ".join(x for x in (h1, og_title) if x)) or _pap_basis(" \n ".join(near))
    charges = None
    for x in near + ([ld.get("description")] if ld.get("description") else []):
        m = PAP_CHARGES.search(x)
        if m:
            charges = _num(m.group(1) or m.group(2), 0, 5000)
            break
    if ("cc" in fin) != ("hc" in fin) and fin.get("cc", fin.get("hc")) is not None:
        # the page's own "Conditions financières": the label SAYS what the amount is, and "Dont charges" the share
        said = "cc" if "cc" in fin else "hc"
        if abs(fin[said] - price) >= 1:
            extra["price_heading"] = price               # heading and conditions disagree: the labelled amount wins
            price = fin[said]
        charges = fin.get("charges")
        extra["price_basis_from"] = "conditions"
        if fin.get("charges_zero"):
            # "Dont charges 0 €": none declared; not turned into "no charges" (the split stays unknown)
            extra["charges_stated_zero"] = True
    if said == "hc":
        rec["rent_hc"], extra["price_basis"] = price, "hc"
        if charges is not None:
            rec["rent_cc"] = price + charges
    else:
        rec["rent_cc"] = price
        extra["price_basis"] = "cc" if said == "cc" else "assumed_cc"   # ASSUMPTION (flagged), like the result cards
        if said == "cc" and charges is not None and charges < price:
            rec["rent_hc"] = price - charges
    if charges is not None and said in ("cc", "hc"):
        rec["charges"], rec["charges_known"] = charges, True
    # ---- place: commune and postal code as written; a position only when the page's data gives one ------------
    rec["city"] = ld.get("city") or where.get("city")
    rec["postal_code"] = ld.get("postal_code") or where.get("postal_code")
    rec["address"] = ld.get("street")
    if real:
        # the heading carries the AD's postal code ("Ville-Exemple (95998)"); the h2 and the JSON-LD carry the
        # commune's main one ("95999"): the ad's wins, the commune's fills. The street comes without its number (PAP
        # removes it).
        rec["city"] = page.get("commune") or rec["city"]
        own = _pap_facts_from_text(page.get("title") or "").get("postal_code")
        rec["postal_code"] = own or page.get("commune_code") or rec["postal_code"]
        if own and page.get("commune_code") and own != page["commune_code"]:
            facts["commune_postal_code"] = page["commune_code"]
        rec["address"] = _pap_street(ld.get("street"), rec["city"]) if page.get("map_level") != "commune" else None
        extra["address_level"] = "street" if rec["address"] else "commune"       # never a street number
        facts["map_level"] = page.get("map_level")
    if real and page.get("lat") is not None:
        # the point of the page's own map ("Plan de situation du bien"). Its precision is NOT stated: the centre of
        # the street at best, the commune's when the owner hides the address. No `geo_precision_m` is claimed.
        rec["lat"], rec["lon"] = page["lat"], page["lon"]
        extra["geo_basis"] = "map/" + ("street" if page.get("map_level") == "address" else "commune") + "/unknown-precision"
    elif ld.get("lat") is not None:
        # PAP does not publish the address of an ad: a point in its data is at best the district or the commune.
        # No `geo_precision_m` is EVER claimed here (unknown precision = city-level everywhere in the backend).
        rec["lat"], rec["lon"] = ld["lat"], ld["lon"]
        extra["geo_basis"] = "ld_json/unknown-precision"
    # ---- text ---------------------------------------------------------------------------------------------------
    desc = ld.get("description")
    if not desc and soup is not None:
        el = soup.find(class_=re.compile(r"(?:^|[-_ ])description(?:$|[-_ ])", re.I))     # HYPOTHESIS on the markup
        t = el.get_text("\n").strip() if el is not None else ""
        desc = t if len(t) >= 80 else None
    if not desc and page.get("description"):
        desc = page["description"]
    if desc:
        rec["description"] = desc
        basis_parts.append("ld_json" if ld.get("description") else "html")
    elif meta_desc:
        rec["description"] = meta_desc
        extra["description_is_truncated"] = True       # a meta description is a summary, usually cut
    m = PAP_REF.search(text) or PAP_REF.search(desc or "")
    rec["reference"] = page.get("reference") or (m.group(1) if m else None)
    kind = stated.get("kind_label") or _pap_facts_from_text(title or "").get("kind_label")
    props = ld.get("props") or {}
    shared = False
    if real:
        # "Type de bien": Appartement | Maison | Colocation (a ROOM in a shared flat: the surface and the rooms shown
        # are the whole flat's, the rent is the room's)
        stated_kind = _text(str(props["Type de bien"])) if props.get("Type de bien") is not None else None
        shared = bool(re.search(r"coloc", stated_kind or "", re.I)) or any(re.search(r"coloc", t, re.I) for t in page.get("tags") or [])
        kind = "Colocation" if shared else stated_kind or kind
    rec["property_type"] = _ptype(kind) or (ld.get("type") if not re.search(r"coloc|chambre", (kind or "").lower()) else None)
    facts["kind_label"] = kind
    if shared:
        facts["shared"] = True
    if re.search(r"\bmeubl[ée]e?s?\b", head, re.I):
        rec["furnished"] = not re.search(r"\b(?:non[- ]meubl|vide\b)", head, re.I)
    if real:
        if _pap_yes(props.get("Meublé")) is not None:
            rec["furnished"] = _pap_yes(props.get("Meublé"))                     # stated: "Oui" / "Non"
        if _pap_yes(props.get("Ascenseur")):
            rec["elevator"] = True                                               # only ever "Oui"
        if _pap_yes(props.get("Balcon / Terrasse")):
            facts["balcony_or_terrace"] = True                                   # which of the two is not said
        if _pap_yes(props.get("Dernier étage")):
            facts["top_floor"] = True                                            # the floor number is never given
        facts["deposit"] = fin.get("deposit")
        facts["transports"] = page.get("transports")
        for t in page.get("tags") or []:
            m = re.fullmatch(r"Terrain\s+(\d{1,6})\s*m(?:²|2)", t, re.I)
            if m:
                facts["land_surface"] = float(m.group(1))
        facts["virtual_tour"] = page.get("virtual_tour") or None
        extra["exclusive"] = page.get("exclusive") or None
        extra["phone_shown"] = page.get("phone_shown") or None                   # the number itself is never stored
        rec["dpe"], rec["ges"] = page.get("dpe"), page.get("ges")
        rec = {k: v for k, v in rec.items() if v is not None}
    for x in lines[:300]:
        m = re.fullmatch(r"(?:DPE|Classe [ée]nergie|Diagnostic de performance [ée]nerg[ée]tique)\s*:?\s*([A-G])", x, re.I)
        if m and "dpe" not in rec:
            rec["dpe"] = m.group(1).upper()
        m = re.fullmatch(r"(?:GES|Classe climat|[ÉE]missions? de gaz [àa] effet de serre)\s*:?\s*([A-G])", x, re.I)
        if m and "ges" not in rec:
            rec["ges"] = m.group(1).upper()
    rec["published_at"] = ld.get("posted") or page.get("published")
    # ---- pictures: the ones the page's DATA names for this ad (JSON-LD, og:image). The images merely displayed
    # by the page are not read: they may belong to other ads shown under this one --------------------------------
    photos = list(ld.get("images") or [])
    for u in page.get("gallery") or []:               # the page's own carousel: same list, same order (20 of 20)
        if u not in photos:
            photos.append(u)
    og = meta.get("og:image")
    if isinstance(og, str) and PAP_IMAGE.match(og) and og not in photos:
        photos.append(og)
    if photos:
        rec["photos"], rec["thumbnail_url"] = photos, photos[0]
        if not real:
            extra["photos_partial"] = True             # nothing says the list is the whole gallery
        else:
            extra["image_keys"] = [m.group(1) for m in (re.search(r"/([0-9a-f]{32})/", u) for u in photos) if m]
    extra["advertiser_type"] = "private"               # the site only publishes ads of private owners
    basis_parts.append({"h1": "title"}.get(price_from, price_from))
    basis = "+".join(x for x in ("ld_json", "title", "html", "text") if x in basis_parts)     # where the fields came from
    item = {"from": "page", "parser": parser, "ld_types": ld_types, "ld": {k: v for k, v in ld.items() if k != "description"},
            "og_title": og_title, "h1": h1, "fact_lines": (page.get("tags") or tag_lines)[:12], "price_lines": near[:6],
            "conditions": fin or None}
    return Draft("pap", sid, "ad", _known(rec), _known(item), basis, facts=_known(facts), extra=_known(extra))


# ---- search page: VALIDATED on the first real capture (2026-11-17, 12 cards; tests/capture_fixtures.py `pap_real_*`) ----
# A result card (`div.search-list-item-alt`), text as the extension sends it in `capture.cards[]`:
#     ‹›                          carousel arrows (noise)
#     À la une | Visite virtuelle  optional badges (`.item-thumb-tag`)
#     1.850 €                      `.item-price`, a DOT for the thousands, no word about the charges
#     Ville-Exemple (78999)        `span.h1`: the commune, with or WITHOUT its postal code ("La Ville-Exemple")
#     4 pièces / 3 chambres / 90 m²   `.item-tags li`
#     Superbe duplex… livré en 2020,...   `.item-description`: the START of the text, cut by the site ("...")
# The HTML adds the DPE letter (`item-thumb-dpe item-thumb-dpe-<letter>`, absent when the ad has none), the gallery in
# its real order (`.owl-item` not `.cloned`: the carousel's clones come first in the DOM) and the batch the card
# belongs to (`div.page-item[data-infinite-scroll='{"piano":{…},"page":N}']`). The same list also holds cards that
# are no ad of the site (a workshop, a partner's ad on another host): no `/annonces/…-r<digits>` link, never read.
PAP_BADGES = {"à la une": "featured", "a la une": "featured", "visite virtuelle": "virtual_tour",
              "annonce exclusive": "exclusive", "exclusivité": "exclusive", "exclusivite": "exclusive"}
PAP_TAGS = re.compile(r"(?:(?:\d{1,2}\s*pi[èe]ces?|\d{1,2}\s*chambres?|\d{1,4}(?:[.,]\d{1,2})?\s*m(?:²|2)|studio)\s*[·|,/-]?\s*)+", re.I)
PAP_PLACE = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’. -]{1,58}?(?:\s*\((\d{5}|\d{2}|2[AB])\))?")
PAP_SLUG = re.compile(r"/annonces?/(appartement|maison|studio|duplex|triplex|loft|villa|pavillon)-(?:[a-z0-9-]*?-)?(?:(\d{5})-)?r\d{6,}$", re.I)
PAP_SEARCH_PATH = re.compile(r"^/(annonce|proximite)/([a-z0-9-]+?)(?:-(\d{1,3}))?$")       # = captures.PAP_SEARCH (kept in step)
PAP_PROXIMITY_HINT = re.compile(r"proximit", re.I)


def _pap_dedup(urls) -> list[str]:
    out: list[str] = []
    for u in urls:
        if isinstance(u, str) and PAP_IMAGE.match(u) and u not in out:
            out.append(u)
    return out


def pap_card_from_lines(sid: str, url: str, lines: list[str], images: list[str]) -> dict:
    """A result card from its text lines (`capture.cards[]`), read by POSITION: badges, the price, the commune, the
    tag lines, then the excerpt of the description. A fact is never taken from the excerpt (it speaks of "2 grandes
    chambres", "20 mn de La Défense", the price of the parking place…)."""
    card: dict = {"id": sid, "url": url}
    lines = [t for t in lines if re.search(r"[0-9A-Za-zÀ-ÿ]", t)]            # without "‹›", the arrows of the carousel
    # the price line, among the first lines; what stands before it is a badge ("À la une", "Visite virtuelle", or a
    # label this parser does not know yet: kept as written, never read as the commune)
    at = next((i for i, t in enumerate(lines[:5]) if _pap_price().search(t) and len(t) <= 60 and not re.search(r"/\s?m(?:²|2)", t)
               and all(len(x) <= 30 and not re.search(r"\d", x) for x in lines[:i])), None)
    rest, badges = [], []
    for i, t in enumerate(lines):
        low = t.lower().strip(" .")
        if at is not None and i < at:
            badges.append(PAP_BADGES.get(low, t))
        elif i == at:
            card["price"] = _pap_amount(t)
            card["price_basis"] = _pap_basis(t)
        elif at is None and not rest and low in PAP_BADGES:
            badges.append(PAP_BADGES[low])
        else:
            rest.append(t)
    i = 0
    if rest and not PAP_TAGS.fullmatch(rest[0]) and len(rest[0]) <= 60:
        m = PAP_CITY.search(rest[0])
        if m:                                          # "Ville-Exemple (78999)", also inside a longer heading
            card.update({k: v for k, v in _pap_facts_from_text(rest[0]).items() if k in ("city", "postal_code", "kind_label")})
            i = 1
        elif PAP_PLACE.fullmatch(rest[0]) and "price" in card:
            card["city"] = _text(re.sub(r"\s*\([^)]*\)$", "", rest[0]))     # "La Ville-Exemple", "Bourg-Exemple (95)"
            i = 1
    while i < len(rest) and PAP_TAGS.fullmatch(rest[i]):
        for k, v in _pap_facts_from_text(rest[i]).items():
            if k in ("rooms", "bedrooms", "surface"):
                card.setdefault(k, v)
        i += 1
    text = "\n".join(rest[i:]).strip()
    if text:
        card["description"] = text
    m = PAP_SLUG.search(url or "")
    if m:                                              # /annonces/appartement-ville-exemple-78999-r995900145
        card.setdefault("kind_label", m.group(1).capitalize())
        if m.group(2):
            card.setdefault("postal_code", m.group(2))
    if badges:
        card["badges"] = badges
    pics = _pap_dedup(images)
    if pics:
        card["images"] = pics                          # the card's carousel: pictures of this ad only (order: the DOM's)
    return {k: v for k, v in card.items() if v is not None}


def _pap_batch(raw) -> dict | None:
    """What the `data-infinite-scroll` value of a batch of results says: {"raw" (at most 600 characters), "page",
    "hint"}. `hint` True when the value names a proximity batch. UNVERIFIED (no capture of a `/proximite/` page
    existed on 2026-11-17): the only batch seen is `{"piano":{"page":"annonces/location/liste/…",…,"annonces_total":64,
    "annonces_page":10},"page":1}`; the guess is that a batch of nearby results says "proximit…" somewhere."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    out: dict = {"raw": raw[:600], "page": None, "hint": bool(PAP_PROXIMITY_HINT.search(raw))}
    try:
        doc = json.loads(raw)
        out["page"] = _int(doc.get("page"), 1, 999) if isinstance(doc, dict) else None
    except ValueError:
        m = re.search(r'"page"\s*:\s*"?(\d{1,3})"?\s*\}?\s*$', raw)
        out["page"] = int(m.group(1)) if m else None
    return out


def pap_cards(html: str) -> list[dict]:
    """Result cards read from the HTML. Real markup first (`.search-list-item-alt` around an `a.item-title`); without
    it, one card per ad link = the largest element around the link that holds no link to ANOTHER ad."""
    if "/annonce" not in html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    seen: dict[str, dict] = {}
    for box in soup.select(".search-list-item-alt"):
        a = box.select_one("a.item-title[href]") or box.select_one("a.item-thumb-link[href]")
        sid, url = pap_id_from_url(a["href"]) if a is not None else (None, None)
        if sid is None:
            continue                                   # a workshop, a partner's ad on another site...
        badges = [PAP_BADGES.get(t.get_text(" ", strip=True).lower(), t.get_text(" ", strip=True)[:40]) for t in box.select(".item-thumb-tag")]
        if sid in seen:
            # the same ad twice in the list (once in its place, once "À la une"): it is "featured" only when
            # every card of it is
            if "featured" not in badges and "featured" in (seen[sid].get("badges") or []):
                seen[sid]["badges"] = [b for b in seen[sid]["badges"] if b != "featured"] or None
                seen[sid] = {k: v for k, v in seen[sid].items() if v is not None}
            continue
        price = box.select_one(".item-price")
        place = a.select_one(".h1") or box.select_one(".h1")
        desc = box.select_one(".item-description")
        lines = ([_text(price.get_text(" "))] if price is not None else []) \
            + ([_text(place.get_text(" "))] if place is not None else []) \
            + [_text(li.get_text(" ")) for li in box.select(".item-tags li")]
        own = [i.get("src") or i.get("data-src") for i in box.select(".owl-item:not(.cloned) img")] \
            or [i.get("src") or i.get("data-src") for i in box.find_all("img")]
        card = pap_card_from_lines(sid, url, [x for x in lines if x], own)
        if desc is not None:
            text = "\n".join(_pap_lines(desc.get_text("\n")))
            if text:
                card["description"] = text
        dpe = box.select_one(".item-thumb-dpe")
        for c in (dpe.get("class") or []) if dpe is not None else []:
            m = re.fullmatch(r"item-thumb-dpe-([a-g])", c, re.I)
            if m:
                card["dpe"] = m.group(1).upper()
        if badges:
            card["badges"] = badges
        batch = box.find_parent(attrs={"data-infinite-scroll": True})
        if batch is not None:
            card["batch"] = str(batch["data-infinite-scroll"])[:600]
        card["markup"] = "search-list-item-alt"
        seen[sid] = card
    if seen:
        return list(seen.values())
    for a in soup.find_all("a", href=True):
        sid, url = pap_id_from_url(a["href"])
        if sid is None or sid in seen:
            continue
        box = a
        for parent in a.parents:
            if parent.name in ("body", "html", "main", "[document]"):
                break
            ids = {pap_id_from_url(x["href"])[0] for x in parent.find_all("a", href=True)} - {None}
            if ids != {sid}:
                break
            box = parent
        imgs = [i.get("src") or i.get("data-src") for i in box.find_all("img")]
        seen[sid] = pap_card_from_lines(sid, url, _pap_lines(box.get_text("\n")), [u for u in imgs if isinstance(u, str)])
    return list(seen.values())


def pap_search_path(url) -> tuple[str | None, str | None, int | None]:
    """(kind, slug, page) of a pap.fr search address or pathname: kind `annonce` (the exact results of the search)
    or `proximite` (pap.fr rewrites the address to `/proximite/<slug>-<N>` once the exact results are exhausted and
    it lists nearby places instead); (None, None, None) for anything else."""
    try:
        path = urlsplit(str(url or "").strip()).path.lower().rstrip("/")
    except ValueError:
        return None, None, None
    m = PAP_SEARCH_PATH.match(path)
    if not m or re.search(r"-r\d{6,}$", path):
        return None, None, None
    return m.group(1), m.group(2), int(m.group(3)) if m.group(3) else None


def pap_proximity(card: dict, hinted: bool, page_urls: list) -> tuple[bool | None, str | None, dict]:
    """Is this card a result of the search itself (False), one of the nearby results pap.fr adds under `/proximite/…`
    (True), or unknown (None)? Returns (value, basis, details). In this order:
      batch    the `data-infinite-scroll` value of the card's batch (`cards[].batch`, extension 0.5.1; else the
               HTML): True when it names a proximity batch; False when it does not while ANOTHER batch of the same
               capture does (the marker is then known to exist). UNVERIFIED guess of the marker, see `_pap_batch`
      seen_at  `cards[].seen_at` (0.5.1): the pathname shown when the card appeared — `/proximite/…` True,
               `/annonce/…` False (it may lag by one batch: the last `/annonce/` batch is "probably exact")
      url      no card-level information: a capture whose address (`shown_url`, else `url`) is `/proximite/…` holds
               exact and nearby cards mixed -> None (unknown); an `/annonce/…` address -> False."""
    info: dict = {}
    b = _pap_batch(card.get("batch"))
    if b is not None:
        info["batch_page"] = b["page"]
        if b["hint"]:
            return True, "batch", info
        if hinted:
            return False, "batch", info
    seen_at = card.get("seen_at")
    kind = pap_search_path(seen_at)[0] if isinstance(seen_at, str) else None
    if kind is not None:
        info["seen_at"] = seen_at[:300]
        return kind == "proximite", "seen_at", info
    kinds = [pap_search_path(u)[0] for u in page_urls if isinstance(u, str)]
    if "proximite" in kinds:
        return None, "url", info
    if "annonce" in kinds:
        return False, "url", info
    return None, None, info


def pap_card_draft(card: dict) -> Draft | None:
    if card.get("price") is None and card.get("surface") is None and not card.get("city"):
        return None                                    # a bare link: nothing to store
    said = card.get("price_basis")
    pics = card.get("images") or []
    rec = {"url": card["url"], "surface": card.get("surface"), "rooms": card.get("rooms"), "bedrooms": card.get("bedrooms"),
           "city": card.get("city"), "postal_code": card.get("postal_code"), "property_type": _ptype(card.get("kind_label")),
           "photos": pics or None, "thumbnail_url": pics[0] if pics else None,
           "description": card.get("description"), "dpe": card.get("dpe")}
    if card.get("price") is not None:
        rec["rent_hc" if said == "hc" else "rent_cc"] = card["price"]
    if card.get("kind_label") and card.get("rooms") and card.get("surface"):
        rec["title"] = f"{card['kind_label']} {card['rooms']} pièces {card['surface']:g} m²"
    badges = card.get("badges") or []
    extra = {"parser": "pap-search", "advertiser_type": "private",
             "price_basis": (said or "assumed_cc") if card.get("price") is not None else None,
             "photos_partial": True if pics else None,
             # a result card only shows the start of the text
             "description_is_truncated": True if card.get("description") else None,
             "featured": True if "featured" in badges else None,
             "virtual_tour": True if "virtual_tour" in badges else None}
    extra = _known(extra)
    if "proximity_basis" in card:
        # True / False / None (unknown): the key is kept even when unknown (captures._part never lets a later
        # sighting take away what an earlier one established)
        extra["proximity"], extra["proximity_basis"] = card.get("proximity"), card["proximity_basis"]
        extra.update({k: card[k] for k in ("batch_page", "seen_at") if card.get(k) is not None})
    item = {k: v for k, v in card.items() if k not in ("proximity", "proximity_basis")}
    return Draft("pap", card["id"], "search", _known(rec), item, "html",
                 facts=_known({"kind_label": card.get("kind_label")}), extra=extra)


def parse_pap(doc: dict) -> list[Draft]:
    cap = doc.get("capture") or {}
    if doc.get("page_type") == "ad":
        return [pap_ad_page(doc)]
    html_cards = pap_cards(cap.get("html") or "")
    plain = {c["id"] for c in html_cards if c.get("markup") and "featured" not in (c.get("badges") or [])}
    cards = _all_cards(cap, html_cards, pap_id_from_url, pap_card_from_lines)
    for card in cards:
        if card["id"] in plain and "featured" in (card.get("badges") or []):
            # the compact list kept the "À la une" copy of an ad the HTML also shows in its own place
            card["badges"] = [b for b in card["badges"] if b != "featured"]
    # what the extension says per card (0.5.1): `seen_at`, `batch`
    sent = {}
    for c in cap.get("cards") or []:
        href = c.get("href") or c.get("url") if isinstance(c, dict) else None
        sid = pap_id_from_url(href)[0] if isinstance(href, str) else None
        if sid and sid not in sent:
            sent[sid] = c
    for card in cards:
        c = sent.get(card["id"]) or {}
        for k in ("seen_at", "batch"):
            if isinstance(c.get(k), str) and c[k].strip():
                card[k] = c[k].strip()[:600]
    batches = [b for b in (_pap_batch(c.get("batch")) for c in cards) if b]
    hinted = any(b["hint"] for b in batches)
    page_urls = [cap.get("shown_url"), doc.get("url"), cap.get("url")]
    for card in cards:
        value, basis, info = pap_proximity(card, hinted, page_urls)
        if basis is not None:
            card.update(info)
            card["proximity"], card["proximity_basis"] = value, basis
    out = [d for d in (pap_card_draft(c) for c in cards) if d is not None]
    if not out:
        n_links = len(cards)
        raise ParseProblem(f"pap search page: no result card read ({n_links} ad link(s) "
                           f"r<digits> found, cards sent by the extension: {len(cap.get('cards') or [])}); "
                           f"title={(_text(cap.get('title')) or '')[:120]!r}")
    return out


PARSERS = {"leboncoin": parse_leboncoin, "seloger": parse_seloger, "pap": parse_pap}


def parse(doc: dict) -> list[Draft]:
    """Drafts of one stored capture. Raises ParseProblem when nothing can be read.
    Rent or sale (sale_rules): a page recognised as a sale page is read with the sale ceiling; every draft is then
    sorted by its own kind (`sale_rules.draft_deal`): a sale draft holds `deal`/`price`, never a rent column; a
    rental draft read on a sale page loses any amount above the rent ceiling. A rental page reads as before."""
    site = doc.get("site")
    if site not in PARSERS:
        raise ParseProblem(f"unknown site {site!r}")
    if doc.get("page_type") not in ("ad", "search"):
        raise ParseProblem(f"unknown page type {doc.get('page_type')!r}")
    if not isinstance(doc.get("capture"), dict):
        raise ParseProblem("capture payload missing")
    page = sale_rules.page_deal(site, doc)
    token = _SALE_PAGE.set(page == "buy")
    try:
        drafts = PARSERS[site](doc)
    finally:
        _SALE_PAGE.reset(token)
    for d in drafts:
        if sale_rules.draft_deal(site, d, page) == "buy":
            sale_rules.to_sale(site, d)
        elif page == "buy":
            for k in ("rent_cc", "rent_hc", "charges"):
                if isinstance(d.record.get(k), (int, float)) and d.record[k] > RENT_CEILING:
                    d.record.pop(k)
    return drafts
