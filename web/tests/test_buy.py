"""Rent or buy, sub-lot H2 (docs/ARCHITECTURE-H.md §11.2.3): the served shape of a sale, and a rental's shape left
exactly as it was. No database, no network."""
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402,F401  (puts app/ on the path)
from dash import adapter  # noqa: E402

RENTAL = {"source": "bienici", "source_id": "l1", "rent_cc": 1450.0, "surface": 64.0, "rooms": 3}
SALE = {"source": "bienici", "source_id": "v1", "deal": "buy", "price": 320000.0, "price_excl_fees": 305000.0,
        "fees_pct": 4.9, "fees_payer": "buyer", "condo_fees_year": 1800.0, "property_tax_year": 1100.0,
        "condo_lots": 42, "condo_procedure": False, "new_build": False, "surface": 64.0, "rooms": 3,
        "sale_kind": "viager", "sale_kind_reason": "« vendu en viager occupé »",
        "price_history": [{"at": "2026-11-10T08:00:00Z", "price": 330000.0}, {"at": "2026-11-11T08:00:00Z", "price": 320000.0}]}


def test_a_sale_is_served_with_its_price_and_its_rent_keys_at_null():
    d = adapter.adapt(dict(SALE))
    assert d["deal"] == "buy" and d["price"] == 320000.0 and d["price_kind"] == "sale" and d["price_m2"] == 5000
    assert d["fees"] == {"payer": "buyer", "pct": 4.9, "price_excl": 305000.0}
    assert d["condo"] == {"lots": 42, "procedure": False} and d["new_build"] is False
    assert d["sale_kind"] == "viager" and "viager" in d["sale_kind_reason"]
    assert d["price_history"] == [{"at": "2026-11-10T08:00:00Z", "price": 330000.0},
                                  {"at": "2026-11-11T08:00:00Z", "price": 320000.0}]
    assert all(d[k] is None for k in adapter.RENT_KEYS)
    s = adapter.slim(d)
    assert s["deal"] == "buy" and s["price"] == 320000.0 and s["rent"] is None and s["sale_kind_reason"]


def test_a_rental_gets_none_of_the_keys_of_a_sale():
    d = adapter.adapt(dict(RENTAL))
    s = adapter.slim(d)
    sale_only = {"deal", "price", "price_kind", "price_m2", "fees", "condo", "condo_fees_year", "property_tax_year",
                 "new_build", "sale_kind", "sale_kind_reason"}
    assert not sale_only & set(d) and not sale_only & set(s)
    assert d["rent"] == 1450.0


def test_the_rental_cuts_never_defer_a_sale_and_its_price_cut_does():
    sale = adapter.slim(adapter.adapt(dict(SALE)))
    rental_cuts = {"rent": {"on": True, "max": 1000}, "furnished": {"on": True}}
    assert adapter.surely_cut([sale], rental_cuts) is False
    assert adapter.surely_cut([sale], {"price": {"on": True, "max": 300000}}) is True
    assert adapter.surely_cut([sale], {"price": {"on": True, "max": 350000}}) is False
    assert adapter.surely_cut([sale], {"surface": {"on": True, "min": 80}}) is True
    rental = adapter.slim(adapter.adapt(dict(RENTAL)))
    assert adapter.surely_cut([rental], rental_cuts) is True


def test_the_to_complete_list_is_empty_for_a_household_that_buys(monkeypatch):
    from types import SimpleNamespace
    from appart import household
    from dash import capture
    monkeypatch.setattr(household, "load", lambda *a, **k: SimpleNamespace(kind="buy"))
    monkeypatch.setattr(capture, "_backend_state", lambda: (_ for _ in ()).throw(AssertionError("not read in buy")))
    assert capture.todo_state() == ([], [])
