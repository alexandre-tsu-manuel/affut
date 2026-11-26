"""Rent or buy (docs/ARCHITECTURE.md §10): the one place that knows the nature of a search and of a listing.

A household searches one kind (`search.kind`, "rent" when absent); a listing row has `deal` ("rent" when NULL, every
row written before sales were supported). Neutral code (dedup, main publication, search) reads the amount of a
listing through `amount` and `price_kind`, never `rent_cc` or `price` directly. Pure: no database, no network.
"""
from __future__ import annotations

KINDS = ("rent", "buy")
# The sources that can collect each kind. The others are skipped in buy (and reported as "rent_only"): in'li and CDC
# Habitat are landlords, they only let. In buy, every source except Bien'ici reads sales through tables whose sale
# entries are not validated yet (sources/bienici.SALE_VALIDATED, sale_rules.SALE_VALIDATED; docs/SOURCES.md).
SOURCES = {"rent": ("bienici", "inli", "cdchabitat", "jinka", "mail", "captures"),
           "buy": ("bienici", "jinka", "mail", "captures")}

# What household.thresholds returns per usage (§5.3 in rent, §10.1 in buy). `budget`: keys read from
# settings.budget (plus margins.<usage> for collect); `flags`: keys of settings.search returned as they are;
# `max_minutes`: the cut minutes of the destinations; `estimate`: estimate_margin_min.
_RENT = {
    "collect": {"budget": ("rent_max", "surface_min", "rooms_min"), "flags": ("furnished", "shared"),
                "max_minutes": True, "estimate": False},
    "enrich": {"budget": ("rent_max", "surface_min", "rooms_min"), "flags": ("furnished",),
               "max_minutes": False, "estimate": False},
    "display": {"budget": ("rent_max", "surface_min", "rooms_min", "ppm_min"), "flags": ("furnished",),
                "max_minutes": True, "estimate": True},
}
_BUY = {
    "collect": {"budget": ("price_max", "surface_min", "rooms_min"), "flags": (), "max_minutes": True, "estimate": False},
    "enrich": {"budget": ("price_max", "surface_min", "rooms_min"), "flags": (), "max_minutes": False, "estimate": False},
    "display": {"budget": ("price_max", "surface_min", "rooms_min"), "flags": (), "max_minutes": True, "estimate": True},
}


def kind(household=None) -> str:
    """settings.search.kind of a household (household.Household, or its settings dict); "rent" by default.
    Without an argument: the household of this installation (household.load())."""
    if household is None:
        from . import household as household_mod      # lazy: household imports deal
        household = household_mod.load()
    settings = getattr(household, "settings", household)
    search = settings.get("search") if isinstance(settings, dict) else None
    k = search.get("kind") if isinstance(search, dict) else None
    return k if k in KINDS else "rent"


def of(listing) -> str:
    """The nature of a listing row: listings.deal, NULL (every row written before sales were supported) = "rent"."""
    k = _get(listing, "deal")
    return k if k in KINDS else "rent"


def amount(listing) -> float | None:
    """Sale: the stated price. Rent: rent charges included, else rent excluding charges plus charges, else the bare
    rent excluding charges. None when nothing is known."""
    if of(listing) == "buy":
        return _num(_get(listing, "price"))
    cc, hc, charges = _num(_get(listing, "rent_cc")), _num(_get(listing, "rent_hc")), _num(_get(listing, "charges"))
    if cc is not None:
        return cc
    if hc is not None and charges is not None:
        return hc + charges
    return hc


def price_kind(listing) -> str | None:
    """What `amount` returns: "sale", "rent_cc" (stated, or rent_hc + charges) or "rent_hc"; None without an amount."""
    if of(listing) == "buy":
        return "sale" if _num(_get(listing, "price")) is not None else None
    if _num(_get(listing, "rent_cc")) is not None:
        return "rent_cc"
    hc = _num(_get(listing, "rent_hc"))
    if hc is None:
        return None
    return "rent_cc" if _num(_get(listing, "charges")) is not None else "rent_hc"


def usage_keys(kind: str) -> dict:
    """The keys household.thresholds returns per usage for a kind (a copy: callers may not change the table)."""
    table = _BUY if kind == "buy" else _RENT
    return {u: dict(v) for u, v in table.items()}


def source_supported(name: str, kind: str) -> bool:
    """Whether a source can collect this kind. An unknown kind counts as "rent"."""
    return name in SOURCES.get(kind if kind in KINDS else "rent", ())


def monthly_payment(capital: float, rate_pct: float, years: int) -> float:
    """Monthly payment of a fixed-rate loan, rounded to the cent: capital × r / (1 − (1 + r)^−n), r = rate_pct / 1200,
    n = years × 12; capital / n at a zero rate. 0 for a capital of 0 or less."""
    n = int(round(years * 12))
    if n <= 0:
        raise ValueError("years must be positive")
    if capital <= 0:
        return 0.0
    r = rate_pct / 1200
    if r == 0:
        return round(capital / n, 2)
    return round(capital * r / (1 - (1 + r) ** -n), 2)


def _get(listing, key):
    if listing is None:
        return None
    if isinstance(listing, dict):
        return listing.get(key)
    try:
        return listing[key]
    except (KeyError, IndexError, TypeError):
        return getattr(listing, key, None)


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None
