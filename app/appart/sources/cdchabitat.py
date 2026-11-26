"""CDC Habitat collector (www.cdc-habitat.fr): plain HTML pages.

  - SEO search page per department /recherche/location/ile-de-france/<slug>: embeds
    `var searchBootstrap = {...}` with ALL lots (id, price, lat/lon, category) and server-rendered
    cards for the first ones (title, rooms, floor, surface, city, postal code, photos, URL);
  - detail page per lot: address, charges, DPE, description, equipment. A removed lot answers 301
    to the search page.

`POST /Recherche/search` is disallowed by robots.txt and is never called.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from ..features.geo import haversine_km
from ..http import FetchError
from ..store import signature
from .base import Check, Item, SearchResult, Source, clean, feature_flags, num, scope_check

BASE = "https://www.cdc-habitat.fr"
BOOT_RE = re.compile(r"var searchBootstrap = (\{.*?\});\s*\n", re.S)
CATEGORIES = {"intermediaire": "intermediaire", "intermédiaire": "intermediaire", "libre": "libre",
              "social": "social"}


def category_of(text: str | None) -> str | None:
    low = (text or "").lower()
    for k, v in CATEGORIES.items():
        if k in low:
            return v
    return None


def parse_title(title: str | None) -> dict:
    """'2 pièces - 4ème étage - 44m²' -> rooms, floor, surface"""
    out = {}
    if not title:
        return out
    m = re.search(r"(\d+)\s*pi[èe]ces?", title)
    if m:
        out["rooms"] = int(m.group(1))
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*m²", title)
    if m:
        out["surface"] = float(m.group(1).replace(",", "."))
    if re.search(r"\bRDC\b|rez[- ]de[- ]chauss", title, re.I):
        out["floor"] = 0
    else:
        m = re.search(r"(\d+)\s*(?:er|ème|e)\s*étage", title)
        if m:
            out["floor"] = int(m.group(1))
    return out


def parse_search(page_html: str) -> tuple[dict, dict]:
    """Returns (bootstrap object, cards by lot id). Raises ValueError when the page is not a result page."""
    m = BOOT_RE.search(page_html)
    if not m:
        raise ValueError("searchBootstrap JSON not found (layout changed?)")
    boot = json.loads(m.group(1))
    soup = BeautifulSoup(page_html, "html.parser")
    cards = {}
    for art in soup.select("article.residenceCard"):
        a = art.select_one('a[href*="/annonces-immobilieres/"]')
        if not a:
            continue                             # programme card or template
        url = a["href"]
        lot_id = url.rstrip("/").rsplit("/", 1)[1]
        h3 = art.select_one("h3")
        title = clean(h3.get_text()) if h3 else None
        loc_el = art.select_one(".location")
        mloc = re.match(r"(.*?)\s*\((\d{5})\)", clean(loc_el.get_text()) or "") if loc_el else None
        label, notes, typ = art.select_one(".label"), art.select_one(".notes"), art.select_one(".type")
        cards[lot_id] = {
            "url": url if url.startswith("http") else BASE + url,
            "title": title,
            "property_type": clean(typ.get_text()) if typ else None,
            **parse_title(title),
            "city": mloc.group(1) if mloc else None,
            "postal_code": mloc.group(2) if mloc else None,
            "features": [x.strip() for x in (clean(notes.get_text()) or "").split(",") if x.strip()] if notes else [],
            "category_label": clean(label.get_text()) if label else None,
            "photos": [i["src"] for i in art.select(".carousel img[src]")],
        }
    return boot, cards


# Blocks of a detail page that show OTHER lots ("Ces logements pourraient vous intéresser": one card per lot,
# each with its own photo carousel). Nothing inside them belongs to the lot of the page.
FOREIGN_CAROUSELS = "article .carousel, section.similarHousings .carousel, .residenceCard .carousel, .cards .carousel"


def own_photos(soup, url: str | None = None) -> list[str]:
    """Photo URLs of the gallery of the lot the page is about, in page order, and of nothing else.

    The page holds one carousel per lot it shows: `div#carousel<lot id>` in the presentation modal for its own lot,
    then one in every `article.residenceCard` of `section.similarHousings` for other lots (other addresses, other
    programmes). Taking every carousel of the page stored up to 30 photos of other dwellings on most listings.
    The carousel named after the lot id of the canonical URL is taken alone when it is there; otherwise every
    carousel that is not inside a card / "similar" block."""
    foreign = {id(c) for c in soup.select(FOREIGN_CAROUSELS)}
    own = [c for c in soup.select(".carousel") if id(c) not in foreign]
    m = re.search(r"/(\d+)/?(?:[?#].*)?$", url or "")
    if m:
        own = [c for c in own if c.get("id") == f"carousel{m.group(1)}"] or own
    photos = []
    for c in own:
        for i in c.select(".images img[src*='referentiel-photos']"):
            if i["src"] not in photos:
                photos.append(i["src"])
    return photos


def parse_detail(page_html: str) -> dict:
    """Detail page -> raw extracted dict (kept in raw_json)."""
    soup = BeautifulSoup(page_html, "html.parser")
    d: dict = {}
    canon = soup.select_one('link[rel="canonical"]')
    d["url"] = canon["href"] if canon and canon.get("href") else None
    h1 = soup.select_one("h1")
    d["title"] = clean(h1.get_text()) if h1 else None
    d.update(parse_title(d["title"]))
    m = re.search(r'data-reference="([^"]+)"', page_html)
    d["reference"] = m.group(1) if m else None

    ld = None
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            ld = json.loads(s.string, strict=False)
            break
        except Exception:
            continue
    addr = (ld or {}).get("Address") or (ld or {}).get("address") or {}
    d["address"] = clean(addr.get("streetAddress"))
    d["city"] = clean(addr.get("addressLocality"))
    d["postal_code"] = addr.get("postalCode")

    m = re.search(r'"latitude":\s*"?([\d.\-]+)"?,\s*"longitude":\s*"?([\d.\-]+)', page_html)
    d["lat"], d["lon"] = (float(m.group(1)), float(m.group(2))) if m else (None, None)

    text = clean(soup.get_text(" ")) or ""
    m = re.search(r"Loyer charges comprises\s*([\d\s ,.]+)€", text)
    d["rent_cc"] = num(m.group(1)) if m else None
    m = re.search(r"Charges générales\s*([\d\s ,.]+)€", text)
    d["charges"] = num(m.group(1)) if m else None
    m = re.search(r"Dépôt de garantie\s*([\d\s ,.]+)€", text)
    d["deposit"] = num(m.group(1)) if m else None
    d["rent_hc"] = (round(d["rent_cc"] - d["charges"], 2)
                    if d["rent_cc"] is not None and d["charges"] is not None else None)
    m = re.search(r"Compris dans les charges\s*(.*?)\s*Non compris\s*(.*?)\s*(?:-->|A propos)", text)
    d["charges_include"] = m.group(1) if m else None
    d["charges_exclude"] = m.group(2) if m else None

    m = re.search(r'alt="DPE ([A-G])"', page_html)
    d["dpe"] = m.group(1) if m else None
    m = re.search(r'alt="GES ([A-G])"', page_html)
    d["ges"] = m.group(1) if m else None
    m = re.search(r"Année de construction\s*:\s*(\d{4})", text)
    d["year_built"] = int(m.group(1)) if m else None

    feats = [clean(li.get_text(" ")) for li in soup.select("section.features li")]
    d["features"] = [f for f in feats if f and "kWh" not in f and "CO" not in f]
    desc = soup.select_one("section#description")
    if desc:
        for h2 in desc.select("h2"):
            h2.decompose()
        d["description"] = clean(desc.get_text(" "))
    else:
        d["description"] = None
    label = soup.select_one(".residencePresentationActions .label") or soup.select_one(".label.tooltiped")
    d["category_label"] = clean(label.get_text()) if label else None
    tip = soup.select_one(".residencePresentationActions .tooltipBubble")
    d["resource_ceiling_note"] = clean(tip.get_text()) if tip else None
    d["photos"] = own_photos(soup, d["url"])
    typ = re.search(r"<title>\s*Location\s+(\w+)", page_html)
    d["property_type"] = typ.group(1).lower() if typ else None
    return d


def hint_for(category: str | None, note: str | None = None) -> str | None:
    if category in ("intermediaire", "social"):
        return f"category_{category}"
    if note and re.search(r"plafonds? de ressources", note, re.I):
        return "resource_ceiling_note"
    return None


def normalize_detail(d: dict) -> dict:
    rec = {k: d[k] for k in ("url", "title", "rooms", "floor", "surface", "reference", "address", "city",
                             "postal_code", "lat", "lon", "rent_cc", "rent_hc", "charges", "dpe", "ges",
                             "year_built", "description") if d.get(k) is not None}
    if d.get("photos"):
        rec["photos"] = d["photos"]
    rec["charges_known"] = d.get("charges") is not None
    if rec.get("lat") is not None:
        rec["geo_precision_m"] = 0.0             # street address and coordinates are published
    rec.update(feature_flags(d.get("features") or []))
    cat = category_of(d.get("category_label"))
    if cat:
        rec["housing_category"] = cat
    hint = hint_for(cat, d.get("resource_ceiling_note"))
    if hint:
        rec["rent_capped_hint"] = hint
    pt = {"appartement": "flat", "maison": "house"}.get(d.get("property_type") or "")
    if pt:
        rec["property_type"] = pt
    rec["agency_name"] = "CDC Habitat"
    return rec


class CdcHabitat(Source):
    name = "cdchabitat"
    has_detail = True

    def search(self, client) -> SearchResult:
        result = SearchResult()
        sc = self.cfg.scope
        far_km = float(self.conf.get("prefilter_km", 6.0))
        seen = {}
        for dept, slug in self.departments().items():
            url = f"{BASE}/recherche/location/ile-de-france/{slug}"
            try:
                r = client.get(url, retries=int(self.cfg.http.get("search_retries", 1)))
                if r.status != 200:
                    raise FetchError(f"HTTP {r.status}" + (f" -> {r.location}" if r.location else ""))
                boot, cards = parse_search(r.text)
                lots = boot["lots"]
            except (FetchError, ValueError, KeyError) as e:
                result.fail(f"search dept {dept}: {e}")
                continue
            result.notes[f"dept_{dept}"] = {"lotCount": boot.get("lotCount"), "lots": len(lots), "cards": len(cards)}
            if boot.get("lotCount") is not None and int(boot["lotCount"]) != len(lots):
                result.fail(f"search dept {dept}: lotCount {boot['lotCount']} but {len(lots)} lots embedded")
            for lot in lots:
                if lot.get("categorie_logement") == "stationnement" or not lot.get("id_lot"):
                    continue
                sid = str(lot["id_lot"])
                card = cards.get(sid, {})
                cat = category_of(lot.get("categorie_logement")) or category_of(card.get("category_label"))
                rec = {
                    # the city slug of the URL is not checked by the site: any slug resolves by id
                    "url": card.get("url") or f"{BASE}/annonces-immobilieres/location/ile-de-france/{slug}/-/{sid}",
                    "rent_cc": num(lot.get("nb_prix")),
                    "lat": float(lot["latitude"]) if lot.get("latitude") else None,
                    "lon": float(lot["longitude"]) if lot.get("longitude") else None,
                    "housing_category": cat or "unknown",
                    "rent_capped_hint": hint_for(cat),
                }
                rec["geo_precision_m"] = 0.0 if rec["lat"] is not None else None
                for k in ("title", "rooms", "floor", "surface", "city", "postal_code", "photos"):
                    if card.get(k) not in (None, [], ""):
                        rec[k] = card[k]
                if card:
                    c = self.cfg.commune_index.find(rec.get("city"), rec.get("postal_code"))
                    rec["insee"] = c["insee"] if c else None
                scope, reason = scope_check(self.cfg, rec)
                if scope is None and rec["lat"] is not None and not card:
                    near = min(haversine_km(rec["lat"], rec["lon"], c["centroid_lat"], c["centroid_lon"])
                               for c in self.cfg.communes)
                    if near > far_km:
                        scope, reason = False, f"more than {far_km} km from any scope commune"
                # the signature ignores the card: a lot keeps its signature whether or not it is in the first cards
                sig = signature({k: lot.get(k) for k in ("id_lot", "nb_prix", "latitude", "longitude",
                                                         "categorie_logement")})
                seen[sid] = Item(source_id=sid, record=rec, raw={"lot": lot, "card": card or None}, sig=sig,
                                 scope=scope, scope_reason=reason)
        result.items = list(seen.values())
        return result

    def _get_detail(self, client, url):
        r = client.get(url)
        if r.status in (301, 302) and r.location and "/annonces-immobilieres/" in r.location:
            loc = r.location if r.location.startswith("http") else BASE + r.location
            r = client.get(loc)                  # canonical URL of the same lot
        return r

    def fetch_detail(self, client, source_id, record):
        r = self._get_detail(client, record["url"])
        if r.status != 200:
            raise FetchError(f"detail HTTP {r.status}" + (f" -> {r.location}" if r.location else ""))
        d = parse_detail(r.text)
        if not d.get("title"):
            raise FetchError("detail page not recognized")
        rec = normalize_detail(d)
        c = self.cfg.commune_index.find(rec.get("city"), rec.get("postal_code"))
        rec["insee"] = c["insee"] if c else None
        return rec, d

    def check_removed(self, client, listing) -> Check:
        r = self._get_detail(client, listing["url"])
        if r.status in (301, 302) and r.location and "/recherche" in r.location.lower():
            return Check("removed", "detail_301_to_search")
        if r.status in (404, 410):
            return Check("removed", f"detail_{r.status}")
        if r.status == 200:
            return Check("alive", "detail_200")
        return Check("inconclusive", f"detail_http_{r.status}" + (f" -> {r.location}" if r.location else ""))
