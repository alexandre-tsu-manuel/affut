"""in'li collector (www.inli.fr): plain HTML pages.

  - search page per department /locations/offres/<slug>_d:<dept>/?area_min=..&room_min=..[&page=N]
    (24 results per page) embeds `window.ALENTOOR_LISTING = { markers: [...] }` with every result
    (lat/lng, street address, city, postal code, rooms, area, price);
  - detail page /location-appartement-<city>-<cp>/PRV-<id>: rent split, charges, bedrooms, floor,
    DPE, description, photos, equipment list. A 404 on it means the listing is gone.
Listing ids are the last URL segment: 'PRV-<n>' or '441-<n>-<n>'.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from ..http import FetchError
from ..store import signature
from .base import Check, Item, SearchResult, Source, feature_flags, num, scope_check

BASE = "https://www.inli.fr"
MAX_PAGES = 10
MARKERS_RE = re.compile(r"window\.ALENTOOR_LISTING\s*=\s*\{\s*markers:\s*(\[.*?\])\s*\};", re.S)


def _id(link: str) -> str:
    """'/location-appartement-ville-75000/PRV-334525' -> 'PRV-334525' (ids are 'PRV-n' or '441-n-n')."""
    return link.rstrip("/").rsplit("/", 1)[1]


def parse_cards(page_html: str) -> dict[str, dict]:
    """Result cards of a search page, by link, in the shape of the embedded marker items."""
    soup = BeautifulSoup(page_html, "html.parser")
    cards = {}
    for a in soup.select('.featured-item a[href^="/location-"]'):
        link = a["href"]
        price = a.select_one(".featured-price span")
        details = a.select_one(".featured-details span")
        text = details.get_text(" ", strip=True) if details else ""
        rooms = re.search(r"(\d+)\s*pi[èe]ces?", text)
        area = re.search(r"(\d+(?:[.,]\d+)?)\s*m²", text)
        cp = re.search(r"-(\d{5})/", link)
        city = details.get_text("\n", strip=True).split("\n")[-1].strip() if details else None
        img = a.select_one("img.featured-image[src]")
        cards[link] = {
            "link": link, "price": price.get_text(" ", strip=True) if price else None,
            "room": int(rooms.group(1)) if rooms else None,
            "area": float(area.group(1).replace(",", ".")) if area else None,
            "city": city or None, "postalCode": cp.group(1) if cp else None,
            "type": "Maison" if link.startswith("/location-maison") else "Appartement",
            "image": img["src"] if img else None, "lat": None, "lng": None, "from_card": True,
        }
    return cards


def parse_search(page_html: str) -> tuple[list[dict], dict]:
    """Returns (result objects of the page, checks) or raises ValueError when the page is not a result page.

    The embedded marker list holds the results that have coordinates; the few without a marker are
    taken from their result card.
    """
    m = MARKERS_RE.search(page_html)
    if not m:
        raise ValueError("embedded ALENTOOR_LISTING markers not found (layout changed?)")
    items = []
    for marker in json.loads(m.group(1)):
        items.extend(marker.get("items") or [marker])
    items = [i for i in items if i.get("link") and i["link"].startswith("/location-")]
    known = {i["link"] for i in items}
    cards = parse_cards(page_html)
    extra = [c for link, c in cards.items() if link not in known]
    total = re.search(r"(\d+)\s+logements?", page_html)
    return items + extra, {"markers": len(items), "cards": len(cards), "cards_without_marker": len(extra),
                           "site_count": int(total.group(1)) if total else None}


def normalize_search(item: dict) -> dict:
    return {
        "url": BASE + item["link"],
        "rent_cc": num(item.get("price")),      # charges and parking rent included
        "surface": num(item.get("area")),
        "rooms": num(item.get("room")),
        "address": item.get("address"),
        "city": item.get("city"),
        "postal_code": item.get("postalCode"),
        "lat": item.get("lat"),
        "lon": item.get("lng"),
        "geo_precision_m": 0.0 if item.get("lat") is not None else None,   # street address published
        "property_type": {"appartement": "flat", "maison": "house"}.get((item.get("type") or "").lower(),
                                                                         item.get("type")),
        "photos": [item["image"]] if item.get("image") else [],
    }


def parse_detail(page_html: str) -> dict:
    """Detail page -> raw extracted dict (the source-level object kept in raw_json)."""
    soup = BeautifulSoup(page_html, "html.parser")
    out: dict = {}
    h1 = soup.select_one(".advert-page-title h1")
    out["title"] = h1.get_text(strip=True) if h1 else None

    price = soup.select_one(".advert-price-block")
    if price:
        h5 = price.select_one(".header-advert-infos h5")
        out["rent_cc"] = num(h5.get_text(" ", strip=True)) if h5 else None
        out["tags"] = [s.get_text(strip=True) for s in price.select(".advert-perk-inline")]
        for li in price.select("ul li"):
            label = li.get_text(" ", strip=True).lower()
            val = num(li.select_one("span").get_text()) if li.select_one("span") else None
            if "stationnement" in label and "garantie" not in label:
                out["parking_rent"] = val
            elif "hors charges" in label:
                out["rent_hc"] = val
            elif "provisions" in label:
                out["charges"] = val
            elif "garantie" in label:
                out["deposit"] = val

    desc = soup.select_one(".advert-description-content")
    if desc:
        for br in desc.find_all("br"):
            br.replace_with("\n")
        out["description"] = re.sub(r"\n\s*\n+", "\n", desc.get_text()).strip()

    energy = soup.select_one(".advert-diagnostics-energy")
    if energy:
        dpe = energy.select_one('span.active[class*="consumption-"]')
        ges = energy.select_one('span.active[class*="gaz-effect-"]')
        if dpe:
            out["dpe"] = dpe.get("data-step")
            out["dpe_value"] = num(dpe.get("data-value"))
        if ges:
            out["ges"] = ges.get("data-step")
            out["ges_value"] = num(ges.get("data-value"))

    features = []
    for section in soup.select(".advert-summary-section"):
        for item in section.select(".advert-summary-item span"):
            t = item.get_text(" ", strip=True)
            low = t.lower()
            if re.search(r"\bpièces?\b", low):
                out["rooms"] = num(t)
            elif "chambre" in low:
                out["bedrooms"] = num(t)
            elif "m²" in low:
                out["surface"] = num(t)
            elif "étage" in low or "rez-de" in low or low == "rdc":
                out["floor_text"] = t
                out["floor"] = 0 if ("rez" in low or low == "rdc") else num(t)
            elif t:
                features.append(t)
    out["features"] = features

    widget = soup.select_one(".alentoor-widget[data-config]")
    if widget:
        try:
            cfg = json.loads(widget["data-config"])
            out["lat"], out["lon"] = cfg.get("latitude"), cfg.get("longitude")
        except ValueError:
            pass
    # the carousel also holds site assets that are not pictures of the dwelling (the "360°" badge of a virtual
    # visit link, the placeholder of an ad without photo): relative URLs, shared by every ad that has them
    out["photos"] = [img["src"] for img in soup.select(".advert-carousel img[src]")
                     if img["src"].startswith(("http://", "https://")) and not img.find_parent("a", class_="advert-carousel-3d")]
    return out


def normalize_detail(d: dict) -> dict:
    """Raw detail dict -> normalized fields (only what the page states)."""
    rec = {k: d[k] for k in ("title", "rent_cc", "rent_hc", "charges", "parking_rent", "description", "dpe", "ges",
                             "rooms", "bedrooms", "surface", "floor", "lat", "lon") if d.get(k) is not None}
    if d.get("photos"):
        rec["photos"] = d["photos"]
    rec["charges_known"] = d.get("charges") is not None
    rec.update(feature_flags(d.get("features") or []))
    if d.get("parking_rent"):
        rec["parking"] = "yes"                  # a parking rent line is part of the rent
    for k in ("dpe", "ges"):
        if rec.get(k) and not re.fullmatch(r"[A-G]", str(rec[k]).strip().upper()):
            rec.pop(k)
        elif rec.get(k):
            rec[k] = str(rec[k]).strip().upper()
    # in'li is a landlord of intermediate housing; the per-listing regime is not published.
    rec["housing_category"] = "unknown"
    rec["rent_capped_hint"] = "landlord_intermediate_housing"
    rec["agency_name"] = "in'li"
    return rec


class Inli(Source):
    name = "inli"
    has_detail = True

    def search(self, client) -> SearchResult:
        result = SearchResult()
        sc = self.cfg.scope
        seen = {}
        retries = int(self.cfg.http.get("search_retries", 1))
        for dept, slug in self.departments().items():
            base = f"{BASE}/locations/offres/{slug}_d:{dept}"
            params = {k: sc[key] for k, key in (("area_min", "surface_min"), ("room_min", "rooms_min"))
                      if sc.get(key) is not None}
            items, site_count, page = {}, None, 1
            try:
                while True:
                    # page 1 is the plain search URL; the site's own page links add &page=N
                    r = client.get(base + "/" if page == 1 else base, dict(params, page=page) if page > 1 else params,
                                   retries=retries)
                    if r.status != 200:
                        raise FetchError(f"page {page}: HTTP {r.status}" + (f" -> {r.location}" if r.location else ""))
                    found, checks = parse_search(r.text)
                    site_count = checks["site_count"] if checks["site_count"] is not None else site_count
                    new = {i["link"]: i for i in found if i["link"] not in items}
                    items.update(new)
                    if site_count is None or len(items) >= site_count or not new or page >= MAX_PAGES:
                        break
                    page += 1
            except (FetchError, ValueError) as e:
                result.fail(f"search dept {dept}: {e}")
                continue
            result.notes[f"dept_{dept}"] = {"site_count": site_count, "parsed": len(items), "pages": page}
            if site_count is not None and len(items) < site_count:
                # fewer results read than the site announces: never trust absence in such a run
                result.fail(f"search dept {dept}: {len(items)} of {site_count} results read")
            for it in items.values():
                sid = _id(it["link"])
                rec = normalize_search(it)
                c = self.cfg.commune_index.find(rec["city"], rec["postal_code"])
                rec["insee"] = c["insee"] if c else None
                scope, reason = scope_check(self.cfg, rec)
                seen[sid] = Item(source_id=sid, record=rec, raw=it, sig=signature(rec), scope=scope,
                                 scope_reason=reason)
        result.items = list(seen.values())
        return result

    def fetch_detail(self, client, source_id, record):
        r = client.get(record["url"])
        if r.status != 200:
            raise FetchError(f"detail HTTP {r.status}")
        d = parse_detail(r.text)
        if not d.get("title") and not d.get("description"):
            raise FetchError("detail page not recognized")
        return normalize_detail(d), d

    def check_removed(self, client, listing) -> Check:
        r = client.get(listing["url"])
        if r.status in (404, 410):
            return Check("removed", f"detail_{r.status}")
        if r.status == 200:
            return Check("alive", "detail_200")
        return Check("inconclusive", f"detail_http_{r.status}" + (f" -> {r.location}" if r.location else ""))
