"""Jinka collector (aggregator of agency sites and LocService), read through the account's own API.

  - GET /alert                         -> the account's alerts (every active one is read)
  - GET /alert/{id}/dashboard?page=N   -> {alert, ads: [...], pagination: {totals, nbPages}}, 24 ads per page
  - GET /alert/{id}/ad/{adId}          -> {ad, alert}: the same ad object; used only to ask "still online?"

GET only: nothing on the account or the alert is ever modified. The bearer token comes from the environment
variable AFFUT_JINKA_TOKEN (the secrets file of the deploy); the former `[sources.jinka] token_file` (a KEY=value file
with a JINKA_TOKEN line) is still read when the variable is absent, with a deprecation warning. The token is sent in
the Authorization header only, and never logged, stored or printed.

The alert covers a much wider zone than ours: ads are filtered locally on the configured communes.
The list only holds recent, non-expired ads, so an ad may leave it without being withdrawn:
`absence_is_evidence = False`, and only `expired_at` (or a 404 on the ad) closes a listing.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from .. import sale_rules
from ..http import FetchError
from ..store import signature
from .base import Check, Item, SearchResult, Source, scope_check

log = logging.getLogger(__name__)

TOKEN_VAR = "AFFUT_JINKA_TOKEN"
TOKEN_RE = re.compile(r"^\s*(?:export\s+)?JINKA_TOKEN\s*=\s*[\"']?([^\"'\s#]+)", re.M)


class TokenError(FetchError):
    pass


def read_token(path) -> str:
    try:
        m = TOKEN_RE.search(open(path, encoding="utf-8").read())
    except OSError as e:
        raise TokenError(f"token file not readable ({type(e).__name__})") from None
    if not m:
        raise TokenError("no JINKA_TOKEN line in the token file")
    return m.group(1)


_warned_token_file: set = set()


def _secret_of(cfg):
    d = getattr(cfg, "deploy", None)
    return d.secret(TOKEN_VAR) if d is not None else (os.environ.get(TOKEN_VAR) or None)


def resolve_token(cfg) -> str:
    """The bearer token: AFFUT_JINKA_TOKEN from the environment; else, deprecated, the JINKA_TOKEN line of
    `[sources.jinka] token_file`. Raises TokenError (never with the value)."""
    value = _secret_of(cfg)
    if value:
        return value.strip()
    path = (cfg.source("jinka") or {}).get("token_file")
    if not path:
        raise TokenError(f"{TOKEN_VAR} not set (secrets file of the deploy)")
    if str(path) not in _warned_token_file:
        _warned_token_file.add(str(path))
        log.warning("[sources.jinka] token_file is deprecated: put %s in the secrets file of the deploy "
                    "(environment) instead", TOKEN_VAR)
    return read_token(cfg.base / path)


def token_expiry(token: str) -> datetime | None:
    """`exp` of the JWT (no other claim is ever looked at)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return datetime.fromtimestamp(int(claims["exp"]), timezone.utc)
    except Exception:
        return None


def token_info(cfg) -> dict:
    """For `status`: {"expires_at", "days_left"} or {"error"}. Nothing else of the token leaves here."""
    try:
        exp = token_expiry(resolve_token(cfg))
    except TokenError as e:
        return {"error": str(e)}
    if exp is None:
        return {"error": "token is not a JWT with an exp claim"}
    return {"expires_at": exp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "days_left": round((exp - datetime.now(timezone.utc)).total_seconds() / 86400, 1)}


def split_images(images) -> list[str]:
    """Jinka gives one comma-joined string of proxied URLs; the original picture URL is its `url` parameter."""
    if not images:
        return []
    parts = images if isinstance(images, list) else re.split(r",(?=https?://)", images)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        inner = parse_qs(urlsplit(p).query).get("url") if "/media/imgsrv" in p else None
        out.append(inner[0] if inner else p)
    return out


def _flag(v):
    return None if v is None else bool(v)


def ad_deal(ad: dict) -> str:
    """"buy" for an ad that `search_type` says is a sale (sale_rules.JINKA: sale values NOT VALIDATED), else "rent"
    (every ad read so far says "for_rent")."""
    t = sale_rules.JINKA["search_type"]
    return t["values"].get(str(ad.get(t["key"]) or "").strip().lower(), "rent")


def sale_record(ad: dict, rec: dict) -> dict:
    """The record of a sale ad: no rent column; `deal`, `price` (sale_rules.JINKA price keys, bounded, else unknown)
    and the sale fields its description states."""
    for k in sale_rules.RENT_RECORD_KEYS:
        rec.pop(k, None)
    price = next((ad.get(k) for k in sale_rules.JINKA["price_keys"] if ad.get(k) is not None), None)
    rec.update(deal="buy", price=sale_rules.bounded("price", price), price_kind="sale")
    for k, v in sale_rules.text_fields("jinka", ad.get("description")).items():
        rec.setdefault(k, v)
    return rec


def normalize(ad: dict, commune_index=None, assumed_precision_m=None) -> dict:
    """Jinka ad object -> normalized listing fields (full record). A sale ad (`ad_deal`): `sale_record`."""
    rec = _normalize(ad, commune_index, assumed_precision_m)
    return sale_record(ad, rec) if ad_deal(ad) == "buy" else rec


def _normalize(ad: dict, commune_index=None, assumed_precision_m=None) -> dict:
    f = ad.get("features") or {}
    if f.get("parking") or f.get("box"):
        parking = "yes"
    elif f.get("parking") == 0 and not f.get("box"):
        parking = "no"
    else:
        parking = "unknown"
    origin = (ad.get("source") or "").strip() or None
    ext = ad.get("external_id")
    c = commune_index.find(ad.get("city"), ad.get("postal_code")) if commune_index else None
    floor = ad.get("floor")
    has_pos = ad.get("lat") is not None and ad.get("lng") is not None
    return {
        # public page of the ad on jinka.fr (no login needed to read it); Jinka does not expose the
        # advertiser's own page, except for an ad taken from Bien'ici whose id gives the URL
        "url": (f"https://www.jinka.fr/ad/{ad['uuid']}" if ad.get("uuid") else
                f"https://www.bienici.com/annonce/{ext}" if origin == "bienici" and ext else None),
        "origin_url": f"https://www.bienici.com/annonce/{ext}" if origin == "bienici" and ext else None,
        "title": " ".join(str(x) for x in (ad.get("type"), f"{ad['room']} pièces" if ad.get("room") else None,
                                           f"{ad['area']:g} m²" if ad.get("area") else None, ad.get("city")) if x),
        "rent_cc": ad.get("rent"),             # ASSUMPTION: Jinka's rent is charges included; no split is given
        "rent_hc": None,
        "charges": None,
        "charges_known": False,
        "surface": ad.get("area"),
        "rooms": ad.get("room"),
        "bedrooms": ad.get("bedroom"),
        "city": ad.get("city"),
        "postal_code": ad.get("postal_code"),
        "insee": c["insee"] if c else None,
        "address": ad.get("quartier_name"),    # a neighbourhood name at best
        "lat": ad.get("lat"),
        "lon": ad.get("lng"),
        "geo_precision_m": assumed_precision_m if has_pos else None,
        "floor": floor if floor is not None and floor >= 0 else None,   # -1 = not given
        "floors_in_building": None,
        "elevator": _flag(f.get("lift")),
        "parking": parking,
        "parking_rent": None,
        "cellar": _flag(f.get("cave")),
        "balcony": _flag(f.get("balcony")),
        "terrace": _flag(f.get("terracy")),
        "furnished": _flag(ad.get("furnished")),
        "dpe": ad.get("energy_dpe") if re.fullmatch(r"[A-G]", str(ad.get("energy_dpe") or "")) else None,
        "ges": ad.get("energy_ges") if re.fullmatch(r"[A-G]", str(ad.get("energy_ges") or "")) else None,
        "year_built": f.get("year") or None,
        "heating": None,
        "air_conditioning": _flag(f.get("air_conditioning")),
        "exposition": None,
        "description": ad.get("description"),  # sometimes cut by Jinka (description_is_truncated in raw)
        "photos": split_images(ad.get("images")),
        "published_at": ad.get("created_at"),
        "available_at": None,
        "agency_name": ad.get("source_label"),
        "reference": (ad.get("reference") or "").strip() or None,
        "housing_category": "unknown",
        "rent_capped_hint": None,
        "property_type": {"appartement": "flat", "maison": "house"}.get((ad.get("type") or "").lower(),
                                                                         ad.get("type")),
        "origin": origin,
        "origin_id": str(ext) if ext is not None else None,
    }


class Jinka(Source):
    name = "jinka"
    has_detail = False            # the ad endpoint returns nothing more than the list
    absence_is_evidence = False

    def __init__(self, cfg):
        super().__init__(cfg)
        self.api = self.conf.get("api", "https://api.jinka.fr/apiv2").rstrip("/")
        self._token = None
        self._expired: dict[str, str] = {}      # ads the list itself shows as expired
        self._alerts: list[str] = []

    def _auth(self) -> dict:
        if self._token is None:
            token = resolve_token(self.cfg)
            exp = token_expiry(token)
            if exp is not None and exp <= datetime.now(timezone.utc):
                raise TokenError(f"token expired on {exp:%Y-%m-%d}: renew {TOKEN_VAR}")
            self._token = token
        return {"Authorization": f"Bearer {self._token}"}

    def _get(self, client, path: str, retries: int = 0):
        r = client.get(self.api + path, accept="application/json", retries=retries, headers=self._auth())
        if r.status == 401:
            raise TokenError(f"token expired or rejected (HTTP 401): renew {TOKEN_VAR}")
        return r

    def search(self, client) -> SearchResult:
        result = SearchResult()
        if getattr(self.cfg, "deal", "rent") == "buy" and sale_rules.warn_once("jinka"):
            result.notes["sale_validated"] = False
        retries = int(self.cfg.http.get("search_retries", 1))
        precision = self.conf.get("assumed_geo_precision_m")
        try:
            r = self._get(client, "/alert", retries)
            if r.status != 200:
                raise FetchError(f"alerts: HTTP {r.status}")
            alerts = [a for a in r.json() if a.get("active") and not a.get("deleted")]
        except (FetchError, ValueError, TypeError, AttributeError) as e:
            result.fail(f"jinka: {e}")
            return result
        self._alerts = [str(a["id"]) for a in alerts]
        if not alerts:
            result.fail("jinka: no active alert on the account")
            return result
        ads: dict[str, dict] = {}
        for alert in alerts:
            aid, page, nb_pages, total = str(alert["id"]), 1, 1, None
            while page <= nb_pages:
                try:
                    r = self._get(client, f"/alert/{aid}/dashboard?page={page}", retries)
                    if r.status != 200:
                        raise FetchError(f"HTTP {r.status}")
                    d = r.json()
                    nb_pages = int(d["pagination"]["nbPages"])
                    total = (d["pagination"].get("totals") or {}).get("all")
                    for ad in d["ads"]:
                        ads[str(ad["id"])] = dict(ad, alert_id=ad.get("alert_id") or aid)
                except (FetchError, ValueError, KeyError, TypeError) as e:
                    result.fail(f"jinka alert page {page}: {e}")
                    if isinstance(e, TokenError):
                        return result
                    break
                page += 1
            result.notes[f"alert_{len(result.notes) + 1}"] = {"pages": nb_pages, "total_reported": total}
        result.notes["ads"] = len(ads)
        for sid, ad in ads.items():
            if ad.get("expired_at"):
                self._expired[sid] = str(ad["expired_at"])
                continue                         # not "seen": the check below closes it if we know it
            rec = normalize(ad, self.cfg.commune_index, precision)
            scope, reason = scope_check(self.cfg, rec)
            result.items.append(Item(source_id=sid, record=rec, raw=ad, sig=signature(rec),
                                     scope=scope if scope is not None else True, scope_reason=reason))
        result.notes["expired_in_list"] = len(self._expired)
        return result

    def skip_check(self, listing, now: str) -> bool:
        """An ad confirmed online less than `recheck_hours` ago is not asked again."""
        if listing["source_id"] in self._expired:
            return False
        if not (listing["last_check_result"] or "").startswith("alive") or not listing["last_check_at"]:
            return False
        try:
            age = (datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ")
                   - datetime.strptime(listing["last_check_at"], "%Y-%m-%dT%H:%M:%SZ")).total_seconds()
        except ValueError:
            return False
        return age < float(self.conf.get("recheck_hours", 12)) * 3600

    def check_removed(self, client, listing) -> Check:
        sid = listing["source_id"]
        if sid in self._expired:
            return Check("removed", f"expired_at={self._expired[sid]}")
        try:
            alert_id = (json.loads(listing["raw_json"] or "{}").get("search") or {}).get("alert_id")
        except ValueError:
            alert_id = None
        alert_id = alert_id or (self._alerts[0] if self._alerts else None)
        if not alert_id:
            return Check("inconclusive", "no alert id")
        r = self._get(client, f"/alert/{alert_id}/ad/{sid}")
        if r.status in (404, 410):
            return Check("removed", f"detail_{r.status}")
        if r.status != 200:
            return Check("inconclusive", f"detail_http_{r.status}")
        try:
            ad = r.json().get("ad") or {}
        except (ValueError, AttributeError):
            return Check("inconclusive", "detail_not_json")
        if str(ad.get("id")) != sid:
            return Check("inconclusive", "detail_without_ad")
        if ad.get("expired_at"):
            return Check("removed", f"expired_at={ad['expired_at']}")
        return Check("alive", "detail_expired_at_null")
