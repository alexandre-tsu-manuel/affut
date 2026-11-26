"""Rent or sale of what Leboncoin, SeLoger, PAP and Jinka show: ONE table per site, the only place to correct.

SALE: NOT VALIDATED on any of these four sites (`SALE_VALIDATED`). Every entry of the tables below that speaks of a
SALE (URL segments, field names and values, labels of the page) is a HYPOTHESIS: no real sale page, alert e-mail or
answer of these sites has been read yet (the fixtures of tests/test_sale_captures.py are written by hand). The
RENTAL entries restate what the parsers already read on real pages.

What a wrong sale entry can do, by construction:
- a sale page not recognised as one is read as a rental page: its price is above the rent ceiling (100000), so no
  rent is stored, and the ad (deal rent) is set aside by the scope of a household that buys (`deal:rent`);
- a sale field with a wrong name or label stays unknown (NULL): the ad is kept, never an error, never a guessed value;
- a sale page that no parser understands stays pending (capture_log keeps the error and the fingerprint of these
  tables, `fingerprint`): it is read again by the first run after a table changes.
A sale price is never written into a rent column, nor a rent into `price` (`to_sale`, store.upsert_listing).

Validation (docs/SOURCES.md, "Validating the sale mode of a site"): capture three sale pages of the site, run
`python -m appart captures --diagnose --site <site>`, correct the site's table here, then set SALE_VALIDATED[site].
Pure: no database, no network.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from urllib.parse import urlsplit

log = logging.getLogger("appart.sale_rules")

# False until three real sale pages of the site have confirmed its table (docs/SOURCES.md).
SALE_VALIDATED = {"leboncoin": False, "seloger": False, "pap": False, "jinka": False}
SALE_MIN, SALE_MAX = 5_000, 50_000_000          # a sale price outside these bounds is unknown, never stored
SITE_LABELS = {"leboncoin": "Leboncoin", "seloger": "SeLoger", "pap": "PAP", "jinka": "Jinka"}

# Labels of a sale ad, in its text (description, cost lines of the page, alert e-mail). The legal mentions of a sale
# in a co-ownership (lots, annual charges, procedure) and of the agency fees are written with these words in France;
# their exact wording on each site is a HYPOTHESIS. Amount group: `amount`; optional period group: `per`.
_EUR = r"(?P<amount>\d{1,3}(?:[\s  .]?\d{3}){0,3})(?:,\d{1,2})?\s?(?:€|euros?\b|EUR\b)"
_PER = r"(?:\s*(?:/|par)\s*(?P<per>an|année|mois))?"
COMMON_LABELS = {
    "condo_lots": [r"copropri[ée]t[ée]\s+(?:de\s+)?(?P<n>\d{1,5})\s+lots", r"\b(?P<n>\d{1,5})\s+lots\s+(?:principaux|au\s+total)"],
    "condo_fees_year": [r"quote[-\s]part\s+(?:annuelle\s+)?de\s+charges[^\d\n]{0,60}?" + _EUR + _PER,
                        r"charges\s+(?:annuelles\s+)?(?:de\s+)?copropri[ée]t[ée][^\d\n]{0,30}?" + _EUR + _PER,
                        r"charges\s+annuelles[^\d\n]{0,30}?" + _EUR + _PER],
    "property_tax_year": [r"taxe\s+fonci[èe]re[^\d\n]{0,30}?" + _EUR + _PER],
    "price_excl_fees": [r"(?:prix\s+)?hors\s+honoraires[^\d\n]{0,30}?" + _EUR, _EUR + r"\s+hors\s+honoraires"],
    "fees_pct": [r"honoraires[^%\n]{0,80}?(?P<pct>\d{1,2}(?:[.,]\d{1,2})?)\s?%"],
    "fees_payer": {"buyer": r"honoraires[^.\n]{0,60}?(?:à|a)\s+la\s+charge\s+de\s+l['’]acqu[ée]reur",
                   "seller": r"honoraires[^.\n]{0,60}?(?:à|a)\s+la\s+charge\s+du\s+vendeur"},
    "condo_procedure": {False: r"(?:aucune|pas\s+de|sans)\s+proc[ée]dure", True: r"proc[ée]dure\s+(?:en\s+cours|engag[ée]e)"},
    "new_build": {True: r"\bVEFA\b|\bprogramme\s+neuf\b|\b[ée]tat\s+futur\s+d['’]ach[èe]vement"},
}

# ---- one table per site ----------------------------------------------------------------------------------------
# url.ad / url.search: regular expressions on the path (+ "?" + query) of the page's address, per kind.
# title: on the page's title / og:title / h1, used only when the address and the blobs say nothing.
# blob: on the text of the page's JSON blobs (ad pages only: one ad per page), first match gives the kind.
LEBONCOIN = {
    "url": {"ad": {"buy": r"^/ad/ventes_immobilieres/", "rent": r"^/ad/locations/"},           # rent: real
            "search": {"buy": r"[?&]category=9(?:&|$)|^/c/ventes_immobilieres\b",              # HYPOTHESIS
                       "rent": r"[?&]category=10(?:&|$)|^/c/locations\b"}},
    "blob": {"pattern": r'"category_id"\s*:\s*"(\d+)"', "values": {"9": "buy", "10": "rent"}},     # 10: real, 9: HYPOTHESIS
    "title": {"buy": r"\bventes?\s+immobili[eè]res?\b", "rent": r"\blocations?\b"},
    # in the ad object (`item` of a draft): its category, then the attribute `lease_type`
    "category_id": {"9": "buy", "10": "rent"},
    "lease_type": {"attr": "lease_type", "values": {"sell": "buy", "rent": "rent"}},               # HYPOTHESIS
    # sale fields read from the ad's attributes (`attributes[].key` -> its `value`), all HYPOTHESES
    "attrs": {"condo_fees_year": "annual_charges", "property_tax_year": "property_tax", "condo_lots": "nb_lots",
              "fees_pct": "agency_fees_percentage"},
    "sell_type": {"attr": "immo_sell_type", "new_build": {"new": True, "old": False},
                  "nature": {"viager": "viager"}},                                                 # HYPOTHESIS
    "price_path": ("price", 0),                                                                    # real (rentals)
    # alert e-mails (mail.py): the ad's address first (url.ad), then the words of its block, all sale ones HYPOTHESES
    "mail": {"buy": r"\bventes?\s+immobili[eè]res?\b|\bà\s+vendre\b",
             "rent": r"\blocations?\b|\bà\s+louer\b|/\s*mois\b|\bloyer\b"},
    "labels": dict(COMMON_LABELS),
}
SELOGER = {
    "url": {"ad": {"buy": r"^/annonces?/(?:achat|vente)\b", "rent": r"^/annonces?/locations?\b"},   # rent: real
            "search": {"buy": r"[?&]distributionTypes=(?:Buy|Sale)\b|^/immobilier/achat/",       # HYPOTHESIS
                       "rent": r"[?&]distributionTypes=Rent\b|^/immobilier/locations?/"}},
    "blob": {"pattern": r'distributionType\\*"\s*:\s*\\*"([A-Z_]+)', "values": {"BUY": "buy", "SALE": "buy", "RENT": "rent"}},
    "title": {"buy": r"\bà\s+vendre\b", "rent": r"\bà\s+louer\b"},
    # in the classified (`item`): rawData.distributionType (RENT: real; BUY / SALE: HYPOTHESES), the kind label
    "distribution_type": {"path": ("rawData", "distributionType"), "values": {"BUY": "buy", "SALE": "buy", "RENT": "rent"}},
    "kind_label": {"buy": r"\bà\s+vendre\b", "rent": r"\bà\s+louer\b"},                            # "Appartement à louer": real
    "new_build_path": ("metadata", "isNewBuildProject"),                                           # seen False on rentals
    "nature_path": ("rawData", "distributionSubType"),
    "nature": {"LIFE_ANNUITY": "viager", "VIAGER": "viager", "AUCTION": "auction"},                # HYPOTHESIS
    "price_path": ("rawData", "price"),                                                            # real (rentals)
    "mail": {"buy": r"\bà\s+vendre\b|\bachat\b", "rent": r"\bà\s+louer\b|\blocation\b|charges\s+comprises|/\s*mois\b"},
    "labels": dict(COMMON_LABELS),
}
PAP = {
    "url": {"ad": {},                                   # the ad's address does not say its kind (/annonces/<slug>-r<n>)
            "search": {"buy": r"^/(?:annonce|proximite)/ventes?-", "rent": r"^/(?:annonce|proximite)/locations?-"}},
    "blob": {"pattern": r'"sku"\s*:\s*"([a-z]+)-\d', "values": {"vente": "buy", "location": "rent"}},   # location: real
    "title": {"buy": r"^\s*Vente\b", "rent": r"^\s*(?:Location|Chambre)\b"},                       # "Location appartement": real
    "sku_values": {"vente": "buy", "location": "rent"},
    "price_path": None,
    # alert e-mails: "Location appartement · <commune> (<postal code>)" is real; "Vente appartement" a HYPOTHESIS
    "mail": {"buy": r"\bVente\s+(?:appartement|maison|studio|duplex|loft)\b",
             "rent": r"\bLocation\s+(?:appartement|maison|studio|duplex|loft)\b|/\s*mois\b"},
    "labels": dict(COMMON_LABELS),
}
JINKA = {
    # ad objects of the API (sources/jinka.py): `search_type` "for_rent" is real; the sale value and the sale price
    # key are HYPOTHESES (the API answer of a sale alert has never been read)
    "search_type": {"key": "search_type", "values": {"for_sale": "buy", "for_buy": "buy", "sale": "buy", "buy": "buy",
                                                     "for_rent": "rent", "rent": "rent"}},
    "price_keys": ("price", "rent"),
    "labels": dict(COMMON_LABELS),
}
TABLES = {"leboncoin": LEBONCOIN, "seloger": SELOGER, "pap": PAP, "jinka": JINKA}
# the sale columns a sale draft may fill (store, db.LISTING_FIELDS); `missing` of extra["sale"] names the unknown ones
SALE_FIELDS = ("price", "price_excl_fees", "fees_pct", "fees_payer", "condo_fees_year", "property_tax_year",
               "condo_lots", "condo_procedure", "new_build")
# what a rental draft holds and a sale draft must not
RENT_RECORD_KEYS = ("rent_cc", "rent_hc", "charges", "charges_known", "parking_rent")
RENT_EXTRA_KEYS = ("price_basis", "price_basis_was", "rent_hc_basis", "price_label_conflict", "price_note")
RENT_FACT_KEYS = ("deposit", "charges_kind", "charges_on_proof", "rent_supplement", "fees", "fees_inventory",
                  "heating_in_charges", "hot_water_in_charges", "charges_include", "parking_in_rent")
_BOUNDS = {"price_excl_fees": (SALE_MIN, SALE_MAX), "condo_fees_year": (0, 200_000), "property_tax_year": (0, 100_000),
           "fees_pct": (0, 25), "condo_lots": (1, 20_000)}


def warning(site: str) -> str:
    return (f"{SITE_LABELS.get(site, site)} sale pages: NOT VALIDATED (assumed URL segments, field names and labels, "
            f"app/appart/sale_rules.py; docs/SOURCES.md 'Validating the sale mode of a site'); a field not understood "
            f"stays unknown")


def unvalidated(sites=None) -> list[str]:
    return [s for s in (sites or SALE_VALIDATED) if SALE_VALIDATED.get(s) is False]


def fingerprint(site: str) -> str:
    """A short hash of the site's table and flag: capture_log keeps it, a change reads the sale pages again."""
    blob = json.dumps([TABLES.get(site), SALE_VALIDATED.get(site), SALE_MIN, SALE_MAX], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


# ---- kind of a page, of a draft ------------------------------------------------------------------------------------
def _path(url) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    return p.path + ("?" + p.query if p.query else "")


def _by_patterns(text, patterns: dict) -> str | None:
    """The only kind whose pattern matches `text`; None when none or both do."""
    if not isinstance(text, str) or not text:
        return None
    hits = {k for k, rx in patterns.items() if rx and re.search(rx, text, re.I)}
    return hits.pop() if len(hits) == 1 else None


def page_deal_why(site: str, doc: dict) -> tuple[str | None, str | None]:
    """(kind, rule) of a captured page: "buy" | "rent" | None (nothing says), with the rule that decided."""
    t = TABLES.get(site)
    if not t or not isinstance(doc, dict):
        return None, None
    cap = doc.get("capture") if isinstance(doc.get("capture"), dict) else {}
    ptype = doc.get("page_type") or cap.get("page_type")
    pats = t["url"].get("search" if ptype == "search" else "ad") or {}
    for u in (cap.get("shown_url"), doc.get("url"), cap.get("url"), cap.get("canonical")):
        k = _by_patterns(_path(u), pats)
        if k:
            return k, "url"
    if ptype == "ad" or site == "seloger":
        rx, values = t["blob"]["pattern"], t["blob"]["values"]
        for b in cap.get("json") or []:
            m = re.search(rx, b.get("text") or "") if isinstance(b, dict) and isinstance(b.get("text"), str) else None
            if m and m.group(1) in values:
                return values[m.group(1)], "blob"
    meta = cap.get("meta") if isinstance(cap.get("meta"), dict) else {}
    h1 = re.search(r"<h1[^>]*>\s*([^<]{1,200})", cap.get("html") or "") if isinstance(cap.get("html"), str) else None
    for x in (meta.get("og:title"), cap.get("title"), h1.group(1) if h1 else None):
        k = _by_patterns(x, t["title"])
        if k:
            return k, "title"
    return None, None


def page_deal(site: str, doc: dict) -> str | None:
    return page_deal_why(site, doc)[0]


def _dig(o, path):
    for p in path or ():
        if isinstance(o, dict):
            o = o.get(p)
        elif isinstance(o, list) and isinstance(p, int) and -len(o) <= p < len(o):
            o = o[p]
        else:
            return None
    return o


def _lbc_attr(item: dict, key: str):
    for a in item.get("attributes") or [] if isinstance(item, dict) else []:
        if isinstance(a, dict) and a.get("key") == key:
            v = a.get("value")
            return v if v not in (None, "") else None
    return None


def draft_deal_why(site: str, d, page: str | None) -> tuple[str, str]:
    """(kind, rule) of one draft: what its own object says first, then its address, its kind label, then the page.
    "rent" when nothing says anything (every capture read before this module)."""
    t = TABLES.get(site) or {}
    item = d.item if isinstance(d.item, dict) else {}
    if site == "leboncoin":
        k = t["category_id"].get(str(item.get("category_id") or ""))
        if k:
            return k, "category_id"
        k = t["lease_type"]["values"].get(str(_lbc_attr(item, t["lease_type"]["attr"]) or ""))
        if k:
            return k, "lease_type"
    elif site == "seloger":
        k = t["distribution_type"]["values"].get(str(_dig(item, t["distribution_type"]["path"]) or ""))
        if k:
            return k, "distributionType"
        for x in (item.get("kind_label"), _dig(item, ("hardFacts", "title")), (d.facts or {}).get("kind_label")):
            k = _by_patterns(x, t["kind_label"])
            if k:
                return k, "kind_label"
    elif site == "pap":
        ld = item.get("ld") if isinstance(item.get("ld"), dict) else {}
        m = re.match(r"([a-z]+)-\d", str(ld.get("sku") or item.get("sku") or ""))
        if m and m.group(1) in t["sku_values"]:
            return t["sku_values"][m.group(1)], "sku"
        for x in (item.get("og_title"), item.get("h1")):
            k = _by_patterns(x if isinstance(x, str) else None, t["title"])
            if k:
                return k, "title"
    urls = t.get("url", {}).get("ad") or {}
    for u in (d.record.get("url"), item.get("url")):
        k = _by_patterns(_path(u), urls)
        if k:
            return k, "url"
    if page:
        return page, "page"
    return "rent", "default"


def draft_deal(site: str, d, page: str | None) -> str:
    return draft_deal_why(site, d, page)[0]


def mail_deal(site: str, url: str | None, text: str | None) -> str | None:
    """"buy" | "rent" of an ad named by an alert e-mail: its address (url.ad of the site's table), else the words of
    its block (`mail`); None when nothing says (the e-mail is then read as a rental, as before)."""
    t = TABLES.get(site) or {}
    k = _by_patterns(_path(url), t.get("url", {}).get("ad") or {})
    return k or _by_patterns(text, t.get("mail") or {})


# ---- sale fields ---------------------------------------------------------------------------------------------------
def _amount(s) -> float | None:
    if s is None:
        return None
    try:
        return float(re.sub(r"[\s  .]", "", str(s)).replace(",", "."))
    except ValueError:
        return None


def bounded(field: str, v):
    """`v` when it is a plausible value of `field`, else None (unknown)."""
    if v is None or isinstance(v, bool):
        return v if field in ("condo_procedure", "new_build") else None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    lo, hi = (SALE_MIN, SALE_MAX) if field == "price" else _BOUNDS.get(field, (None, None))
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        return None
    return int(round(x)) if field == "condo_lots" else x


def text_fields(site: str, text: str | None) -> dict:
    """The sale fields the text states, through the labels of the site's table. Only what is found."""
    out: dict = {}
    if not isinstance(text, str) or not text.strip():
        return out
    labels = (TABLES.get(site) or {}).get("labels") or COMMON_LABELS
    for fieldname, rules in labels.items():
        if isinstance(rules, dict):                      # value -> pattern; the first value that matches
            for value, rx in rules.items():
                if re.search(rx, text, re.I):
                    out[fieldname] = value
                    break
            continue
        for rx in rules:
            m = re.search(rx, text, re.I)
            if not m:
                continue
            g = m.groupdict()
            if "n" in g:
                v = bounded(fieldname, _amount(g["n"]))
            elif "pct" in g:
                v = bounded(fieldname, _amount(g["pct"]))
            else:
                x = _amount(g.get("amount"))
                if x is not None and (g.get("per") or "").lower() == "mois":
                    x *= 12
                v = bounded(fieldname, x)
            if v is not None:
                out[fieldname] = v
                break
    return out


def _strings(o, depth=0, out=None) -> list[str]:
    out = [] if out is None else out
    if depth > 6 or len(out) > 400:
        return out
    if isinstance(o, str):
        if o.strip():
            out.append(o[:2000])
    elif isinstance(o, dict):
        for v in o.values():
            _strings(v, depth + 1, out)
    elif isinstance(o, list):
        for v in o:
            _strings(v, depth + 1, out)
    return out


def structured_fields(site: str, item: dict) -> tuple[dict, list[str]]:
    """(sale fields, nature hints) read from the site's own object through its table."""
    t = TABLES.get(site) or {}
    out: dict = {}
    nature: list[str] = []
    if not isinstance(item, dict):
        return out, nature
    if t.get("price_path"):
        out["price"] = bounded("price", _amount(_dig(item, t["price_path"])))
    if site == "leboncoin":
        for fieldname, key in t["attrs"].items():
            out[fieldname] = bounded(fieldname, _amount(_lbc_attr(item, key)))
        st = str(_lbc_attr(item, t["sell_type"]["attr"]) or "")
        if st in t["sell_type"]["new_build"]:
            out["new_build"] = t["sell_type"]["new_build"][st]
        if st in t["sell_type"]["nature"]:
            nature.append(t["sell_type"]["nature"][st])
    elif site == "seloger":
        nb = _dig(item, t["new_build_path"])
        if isinstance(nb, bool):
            out["new_build"] = nb
        sub = str(_dig(item, t["nature_path"]) or "")
        if sub in t["nature"]:
            nature.append(t["nature"][sub])
    return {k: v for k, v in out.items() if v is not None}, nature


def to_sale(site: str, d) -> None:
    """Turn a draft read on a sale page into a sale draft, in place: `deal` "buy", `price` (the structured price of
    the site's object, else the headline amount the parser read; bounded, else unknown), the sale fields found in
    the object and in the text; no rent column, no rental fact. extra["sale"] says what is unknown."""
    rec, extra, facts = d.record, d.extra, d.facts
    basis = extra.get("price_basis")
    headline = rec.get("rent_hc") if basis == "hc" else rec.get("rent_cc")
    if headline is None:
        headline = rec.get("rent_cc") if rec.get("rent_cc") is not None else rec.get("rent_hc")
    found, nature = structured_fields(site, d.item)
    if found.get("price") is None:
        found["price"] = bounded("price", headline)
    texts = [rec.get("title"), rec.get("description")] + list(extra.get("sale_lines") or []) \
        + (_strings({k: d.item.get(k) for k in ("price_lines", "conditions", "attributes")}) if isinstance(d.item, dict) else [])
    for k, v in text_fields(site, "\n".join(x for x in texts if isinstance(x, str))).items():
        found.setdefault(k, v)
    for k in RENT_RECORD_KEYS:
        rec.pop(k, None)
    for k in RENT_EXTRA_KEYS:
        extra.pop(k, None)
    for k in RENT_FACT_KEYS:
        facts.pop(k, None)
    rec["deal"], rec["price_kind"] = "buy", "sale"
    for k in SALE_FIELDS:
        if found.get(k) is not None:
            rec[k] = found[k]
    extra["sale"] = {"validated": SALE_VALIDATED.get(site, False), "rules": fingerprint(site),
                     "missing": [k for k in SALE_FIELDS if rec.get(k) is None]}
    if nature:
        extra["sale"]["nature_hint"] = nature


# ---- once per run ----------------------------------------------------------------------------------------------------
_warned: set = set()


def warn_once(site: str, logger: logging.Logger | None = None) -> bool:
    """Log the site's NOT VALIDATED warning (once per process and site). True when the site is not validated."""
    if SALE_VALIDATED.get(site, False):
        return False
    if site not in _warned:
        _warned.add(site)
        (logger or log).warning(warning(site))
    return True
