"""appart.deal: the nature of a search and of a listing (docs/ARCHITECTURE-H.md §11.2.3)."""
from __future__ import annotations

import sqlite3

import pytest

from appart import deal, household


def test_kinds_and_sources():
    assert deal.KINDS == ("rent", "buy")
    assert deal.SOURCES["buy"] == ("bienici", "jinka", "mail", "captures")     # in'li and CDC Habitat only let
    assert set(deal.SOURCES["rent"]) == {"bienici", "inli", "cdchabitat", "jinka", "mail", "captures"}
    assert deal.source_supported("bienici", "buy") and deal.source_supported("inli", "rent")
    assert not deal.source_supported("inli", "buy") and not deal.source_supported("cdchabitat", "buy")
    assert deal.source_supported("jinka", "buy")
    assert deal.source_supported("jinka", "lease") and not deal.source_supported("nowhere", "rent")


def test_kind_of_a_household():
    s = household.default_settings(True)
    assert deal.kind(s) == "rent" and deal.kind(household.Household(s, [], source="seed")) == "rent"
    s["search"]["kind"] = "buy"
    assert deal.kind(s) == "buy" and household.Household(s, [], source="seed").kind == "buy"
    s["search"]["kind"] = "lease"
    assert deal.kind(s) == "rent"
    assert deal.kind({}) == "rent" and deal.kind({"search": None}) == "rent"


def test_kind_of_a_listing_and_its_amount():
    assert deal.of({}) == "rent" and deal.of({"deal": None}) == "rent" and deal.of({"deal": "buy"}) == "buy"
    assert deal.amount({"rent_cc": 1500, "rent_hc": 1300, "charges": 200}) == 1500
    assert deal.amount({"rent_hc": 1300, "charges": 150}) == 1450
    assert deal.amount({"rent_hc": 1300}) == 1300
    assert deal.amount({}) is None and deal.amount({"rent_cc": True}) is None
    assert deal.amount({"deal": "buy", "price": 349000, "rent_cc": 1500}) == 349000
    assert deal.amount({"deal": "buy"}) is None
    assert deal.price_kind({"rent_cc": 1500}) == "rent_cc"
    assert deal.price_kind({"rent_hc": 1300, "charges": 150}) == "rent_cc"
    assert deal.price_kind({"rent_hc": 1300}) == "rent_hc"
    assert deal.price_kind({}) is None
    assert deal.price_kind({"deal": "buy", "price": 349000}) == "sale" and deal.price_kind({"deal": "buy"}) is None


def test_amount_reads_a_database_row():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT NULL AS deal, NULL AS price, 1200 AS rent_cc, NULL AS rent_hc, NULL AS charges").fetchone()
    assert deal.of(row) == "rent" and deal.amount(row) == 1200 and deal.price_kind(row) == "rent_cc"


def test_usage_keys():
    rent = deal.usage_keys("rent")
    assert rent["collect"]["budget"] == ("rent_max", "surface_min", "rooms_min")
    assert rent["collect"]["flags"] == ("furnished", "shared") and rent["display"]["estimate"] is True
    buy = deal.usage_keys("buy")
    assert {u: v["budget"] for u, v in buy.items()} == {u: ("price_max", "surface_min", "rooms_min") for u in buy}
    assert all(v["flags"] == () for v in buy.values())
    assert deal.usage_keys("lease") == rent
    rent["collect"]["flags"] = ()
    assert deal.usage_keys("rent")["collect"]["flags"] == ("furnished", "shared")          # a copy


def test_monthly_payment():
    assert deal.monthly_payment(315175, 3.6, 25) == 1594.79              # vector of §11.2.3
    assert deal.monthly_payment(120000, 0, 20) == 500.0
    assert deal.monthly_payment(0, 3.6, 25) == 0.0 and deal.monthly_payment(-5, 3.6, 25) == 0.0
    with pytest.raises(ValueError):
        deal.monthly_payment(100000, 3.6, 0)
