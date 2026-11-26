"""Criteria registry (appart/criteria.py, app/appart/data/criteria.json). docs/ARCHITECTURE.md §7."""
from __future__ import annotations

import copy

import pytest

from appart import criteria, deploy, household


def hh(enabled=("parking", "rent_cap", "employer_reserved", "energy_cost"), dests=None,
       weights=None) -> household.Household:
    s = household.default_settings(True)
    s["criteria"]["enabled"] = list(enabled)
    s["default_weights"] = dict(weights or {})
    dests = dests if dests is not None else [
        {"id": "drive", "label": "Bureau", "mode": "drive", "members": ["p1"], "max_minutes": 45, "role": "score"},
        {"id": "paris", "label": "Gare", "mode": "transit", "members": [], "max_minutes": None, "role": "score"},
        {"id": "d_k3f9zq2m", "label": "École", "mode": "bike", "members": [], "max_minutes": 20, "role": "cut"},
    ]
    return household.Household(s, dests, source="seed")


def dep(**doc) -> deploy.Deploy:
    return deploy.from_doc(doc, env={})


def test_registry_is_valid_and_ids_unique():
    reg = criteria.registry()
    assert criteria.validate_registry(reg) == []
    ids = [c["id"] for c in reg]
    assert len(ids) == len(set(ids)) == 12
    assert {c["id"] for c in reg if c["kind"] == "optional"} == {"parking", "energy_cost", "rent_cap", "employer_reserved"}
    # lot K: the first household's tastes are no registry entries any more (a household writes its own criterion)
    assert not {"layout", "summer", "aesthetic", "office", "pets"} & set(ids)
    assert all(not c["id"].startswith("d_") for c in reg)
    keys = {c["weight_key"]: c["default_weight"] for c in reg if c["weight_key"]}
    # lot K: neutral round defaults, not those of one household
    assert keys == {"cost": 20, "surface": 20, "outdoor": 5, "safety": 5, "supermarket": 5, "pharmacy": 5, "parking": 5,
                    "capped": 5}
    by = {c["id"]: c for c in reg}
    assert by["safety"]["pack"] == "fr"                              # French crime statistics (SSMSI)
    assert by["surface"]["label"] == "Surface" and by["surface"]["features"] == ["surface", "rooms"]
    reg[0]["id"] = "changed"
    assert criteria.registry()[0]["id"] == "cost"                    # a copy each time


def test_validation_catches_mistakes():
    reg = criteria.registry()
    bad = copy.deepcopy(reg)
    bad.append(copy.deepcopy(reg[0]))
    assert any("duplicate id" in e for e in criteria.validate_registry(bad))
    bad = copy.deepcopy(reg)
    bad[0]["kind"] = "destination"
    bad[1]["parent"] = "nothing"
    bad[2]["requires"] = ["teleport"]
    del bad[3]["prompt"]
    errs = " | ".join(criteria.validate_registry(bad))
    assert "kind" in errs and "unknown parent" in errs and "requires" in errs and "missing ['prompt']" in errs


def test_resolved_adds_one_criterion_per_destination():
    h = hh(weights={"drive": 17, "paris": 18, "cost": 20})
    res = criteria.resolved(h, dep())
    assert len(res) == len(criteria.registry()) + 3
    by = {c["id"]: c for c in res}
    drive, paris, school = by["drive"], by["paris"], by["d_k3f9zq2m"]
    assert drive["kind"] == "destination" and drive["group"] == "Trajets" and drive["label"] == "Bureau"
    assert drive["weight_key"] == "drive" and drive["weight"] == 17 and drive["cuts"] == ["drive"]
    assert paris["weight"] == 18 and paris["requires"] == ["journeys"]
    assert school["weight_key"] is None and school["weight"] is None and school["cuts"] == ["d_k3f9zq2m"]
    assert by["cost"]["weight"] == 20 and by["surface"]["weight"] == 20         # household, else registry
    assert all(c["enabled"] and c["available"] for c in res if c["kind"] in ("base", "destination"))
    assert by["employer_reserved"]["params"] == {"eligible": False}
    assert [c["id"] for c in res][-3:] == ["drive", "paris", "d_k3f9zq2m"]       # position order


def test_enabled_and_available():
    h = hh(enabled=["parking", "energy_cost"])
    by = {c["id"]: c for c in criteria.resolved(h, dep())}
    assert by["parking"]["enabled"] and not by["rent_cap"]["enabled"]
    assert by["safety"]["enabled"] and by["safety"]["available"]
    no_fr = {c["id"]: c for c in criteria.resolved(h, dep(region={"packs": []}))}
    assert not no_fr["energy_cost"]["enabled"] and not no_fr["energy_cost"]["available"]
    assert not no_fr["safety"]["enabled"] and not no_fr["safety"]["available"]      # pack fr
    assert not no_fr["rent_cap"]["available"] and no_fr["parking"]["available"]
    no_journeys = {c["id"]: c for c in criteria.resolved(h, dep(journeys={"enabled": False}))}
    assert not no_journeys["paris"]["available"] and no_journeys["drive"]["available"]


def test_enabled_function(monkeypatch):
    monkeypatch.setattr(deploy, "get", lambda: dep())
    h = hh(enabled=["parking"])
    assert criteria.enabled("cost", h) and criteria.enabled("parking", h)
    assert not criteria.enabled("rent_cap", h) and not criteria.enabled("jacuzzi", h)
    assert not criteria.enabled("office", h) and not criteria.enabled("aesthetic", h)   # retired ids (lot K)
    assert criteria.enabled("drive", h) and not criteria.enabled("d_nothing", h)
    monkeypatch.setattr(deploy, "get", lambda: dep(region={"packs": []}))
    assert not criteria.enabled("rent_cap", hh(enabled=["rent_cap"]))


@pytest.mark.parametrize("cid", ["parking", "rent_cap", "employer_reserved"])
def test_optional_criteria_with_a_prompt_fragment(cid):
    c = next(x for x in criteria.registry() if x["id"] == cid)
    assert c["prompt"] == cid


# ------------------------------------------------------------------------------------------------ lot H (H0)
def test_buy_turns_off_the_rent_only_criteria():
    h = hh()
    rent = {c["id"]: c for c in criteria.resolved(h, dep())}
    assert all(rent[k]["available"] for k in ("rent_cap", "employer_reserved", "furnished"))
    assert all("unavailable_reason" not in rent[k] for k in ("rent_cap", "employer_reserved", "furnished"))
    h.settings["search"]["kind"] = "buy"
    buy = {c["id"]: c for c in criteria.resolved(h, dep())}
    for k in ("rent_cap", "employer_reserved", "furnished"):
        assert buy[k]["available"] is False and buy[k]["unavailable_reason"] == "rent_only", k
    assert buy["parking"]["available"] and buy["cost"]["available"] and buy["surface"]["available"]
    assert list(buy) == list(rent)                                                   # nothing added, nothing dropped


def test_registry_refuses_custom_ids_and_kinds_and_checks_deals():
    reg = criteria.registry()
    assert {c["id"]: c.get("deals") for c in reg if "deals" in c} == {
        "furnished": ["rent"], "rent_cap": ["rent"], "employer_reserved": ["rent"]}
    bad = copy.deepcopy(reg)
    bad[0]["id"] = "x_cost"
    bad[1]["kind"] = "custom"
    bad[2]["deals"] = ["lease"]
    bad[3]["deals"] = []
    errs = " | ".join(criteria.validate_registry(bad))
    assert "x_cost" in errs and "kind" in errs and "deals" in errs
    assert "custom" in criteria.KINDS


def test_resolved_appends_the_custom_entries_after_the_destinations(monkeypatch):
    from appart import customcrit
    assert customcrit.entries(hh(), dep()) == []                                   # H0: none
    entry = {"id": "x_calme", "kind": "custom", "label": "Calme", "enabled": True, "available": True}
    monkeypatch.setattr(customcrit, "entries", lambda household, deploy: [dict(entry)])
    res = criteria.resolved(hh(), dep())
    assert [c["id"] for c in res][-4:] == ["drive", "paris", "d_k3f9zq2m", "x_calme"]
