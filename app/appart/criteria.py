"""Criteria registry (docs/ARCHITECTURE.md §8.1): app/appart/data/criteria.json, plus one criterion per destination.

    criteria.registry()                       # the file, validated
    criteria.resolved(household, deploy)      # + destination and custom criteria, + "enabled", "available", "weight"
    criteria.enabled("parking")               # is this criterion active for the household
"""
from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path

from . import deal
from .texts import Bi

REGISTRY_FILE = Path(__file__).resolve().parent / "data" / "criteria.json"
GROUPS = ("Trajets", "Logement", "Prix", "Quartier")
# The groups are codes (the page and the custom criteria store the French word); their English names, for the page
GROUP_EN = {"Trajets": "Journeys", "Logement": "Home", "Prix": "Price", "Quartier": "Neighbourhood"}
KINDS = ("base", "optional", "destination", "custom")     # destination and custom: generated, never in the file
SERVICES = ("enrich", "routing", "journeys", "context")
FIELDS = ("id", "label", "group", "kind", "pack", "weight_key", "default_weight", "parent", "cuts", "questions",
          "likes", "requires", "features", "prompt")
# `deals`: the kinds of search the criterion applies to (deal.KINDS; absent = both). `custom`: the definition of a
# custom criterion (docs/ARCHITECTURE.md §9.3), on generated entries only. `label_en`: the English label (in the
# file only: registry() serves `label` as an appart.texts.Bi, French with its English version).
OPTIONAL_FIELDS = ("params", "deals", "custom", "label_en")
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
MODE_SERVICE = {"drive": "routing", "transit": "journeys", "bike": "routing"}


def validate_registry(entries: list) -> list[str]:
    """Problems of a registry (empty list: valid)."""
    errs: list[str] = []
    seen: set[str] = set()
    weight_keys: set[str] = set()
    for i, c in enumerate(entries):
        where = f"criteria[{i}]"
        if not isinstance(c, dict):
            errs.append(f"{where}: not an object")
            continue
        missing = [f for f in FIELDS if f not in c]
        extra = [f for f in c if f not in FIELDS + OPTIONAL_FIELDS]
        if missing or extra:
            errs.append(f"{where}: missing {missing}, unknown {extra}")
            continue
        cid = c["id"]
        if not isinstance(cid, str) or not ID_RE.match(cid) or cid.startswith(("d_", "x_")):
            errs.append(f"{where}: invalid id {cid!r}")
        if cid in seen:
            errs.append(f"{where}: duplicate id {cid!r}")
        seen.add(cid)
        if c["kind"] not in ("base", "optional"):
            errs.append(f"{cid}: kind {c['kind']!r} (destination and custom criteria are generated, not in the file)")
        if c["group"] not in GROUPS:
            errs.append(f"{cid}: group {c['group']!r}")
        if c["pack"] is not None and not (isinstance(c["pack"], str) and re.match(r"^[a-z]{2}$", c["pack"])):
            errs.append(f"{cid}: pack {c['pack']!r}")
        if c["weight_key"] is not None:
            if c["weight_key"] in weight_keys:
                errs.append(f"{cid}: weight_key {c['weight_key']!r} used twice")
            weight_keys.add(c["weight_key"])
        if not isinstance(c["default_weight"], (int, float)) or isinstance(c["default_weight"], bool) \
                or c["default_weight"] < 0:
            errs.append(f"{cid}: default_weight")
        for k in ("cuts", "questions", "likes", "requires", "features"):
            if not isinstance(c[k], list) or not all(isinstance(x, str) and x for x in c[k]):
                errs.append(f"{cid}: {k} must be a list of names")
        if any(s not in SERVICES for s in c["requires"] if isinstance(c["requires"], list)):
            errs.append(f"{cid}: requires {c['requires']}")
        if "label_en" in c and not (isinstance(c["label_en"], str) and c["label_en"].strip()):
            errs.append(f"{cid}: label_en")
        if c["prompt"] is not None and not isinstance(c["prompt"], str):
            errs.append(f"{cid}: prompt")
        if "params" in c and not isinstance(c["params"], dict):
            errs.append(f"{cid}: params")
        if "deals" in c and not (isinstance(c["deals"], list) and c["deals"]
                                 and all(k in deal.KINDS for k in c["deals"]) and len(set(c["deals"])) == len(c["deals"])):
            errs.append(f"{cid}: deals must be a non-empty list of {deal.KINDS}")
        if "custom" in c:
            errs.append(f"{cid}: custom (generated entries only)")
    ids = {c.get("id") for c in entries if isinstance(c, dict)}
    for c in entries:
        if isinstance(c, dict) and c.get("parent") is not None and c["parent"] not in ids:
            errs.append(f"{c.get('id')}: unknown parent {c['parent']!r}")
    for k in ("cuts", "questions", "likes"):
        owners: dict[str, str] = {}
        for c in entries:
            for x in c.get(k, []) if isinstance(c, dict) else []:
                if x in owners and k != "likes":
                    errs.append(f"{c['id']}: {k[:-1]} {x!r} already belongs to {owners[x]}")
                owners[x] = c["id"]
    return errs


@lru_cache(maxsize=1)
def _load() -> tuple:
    doc = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
    entries = doc.get("criteria")
    if not isinstance(entries, list):
        raise ValueError(f"{REGISTRY_FILE}: no criteria list")
    errs = validate_registry(entries)
    if errs:
        raise ValueError(f"{REGISTRY_FILE}: " + "; ".join(errs))
    return tuple(entries)


def registry() -> list[dict]:
    """The registry file, validated (a fresh copy). `label` is French and carries the file's `label_en`
    (appart.texts.Bi), which is not a key of the entries."""
    out = copy.deepcopy(list(_load()))
    for c in out:
        en = c.pop("label_en", None)
        if en:
            c["label"] = Bi(c["label"], en)
    return out


def group_label(group) -> Bi | str:
    """The name of a group for the page (French, with its English version); an unknown group as it is."""
    return Bi(group, GROUP_EN[group]) if group in GROUP_EN else group


def destination_criterion(dest: dict) -> dict:
    """The criterion generated for a destination (§6.1: its id is its key in weights, cuts, settings)."""
    role = dest.get("role", "score")
    return {
        "id": dest["id"], "label": dest.get("label") or dest["id"], "group": "Trajets", "kind": "destination",
        "pack": None, "weight_key": dest["id"] if role == "score" else None, "default_weight": 0, "parent": None,
        "cuts": [dest["id"]] if role in ("score", "cut") else [], "questions": [], "likes": [],
        "requires": [MODE_SERVICE.get(dest.get("mode"), "routing")], "features": [f"dest.{dest['id']}"],
        "prompt": None,
    }


def _services(deploy) -> dict:
    if deploy is None:
        return {s: True for s in SERVICES}
    return {s: deploy.service_enabled(s) for s in SERVICES}


def resolved(household, deploy) -> list[dict]:
    """The registry for this household: file entries then one criterion per destination (position order), each with
    `enabled` (base and destination: always; optional: listed in criteria.enabled and its pack active), `available`
    (required services on and pack active) and `weight` (default_weights of the household, else the registry's;
    None without weight_key). An entry whose `deals` does not hold the household's kind of search (deal.kind) is
    `available: false` with `unavailable_reason: "rent_only"` (docs/ARCHITECTURE.md §10.3). Then the custom
    criteria (customcrit.entries, already resolved: §9.3)."""
    from . import customcrit                        # lazy: customcrit reads the household and the registry
    services = _services(deploy)
    weights = household.settings.get("default_weights", {})
    on = set(household.settings["criteria"]["enabled"])
    params = household.settings["criteria"].get("params", {})
    kind = deal.kind(household)
    out = []
    for c in registry() + [destination_criterion(x) for x in household.destinations]:
        pack_ok = c["pack"] is None or (deploy.pack_enabled(c["pack"]) if deploy is not None else True)
        c["enabled"] = pack_ok and (c["kind"] != "optional" or c["id"] in on)
        c["available"] = pack_ok and all(services.get(s, True) for s in c["requires"])
        if "deals" in c and kind not in c["deals"]:
            c["available"] = False
            c["unavailable_reason"] = f"{c['deals'][0]}_only"          # "rent_only": the only case in v1
        c["weight"] = None if c["weight_key"] is None else weights.get(c["weight_key"], c["default_weight"])
        if c["id"] in params or "params" in c:
            c["params"] = {**c.get("params", {}), **params.get(c["id"], {})}
        out.append(c)
    return out + list(customcrit.entries(household, deploy))


def enabled(criterion_id: str, household=None) -> bool:
    """Whether a criterion applies to the household: base criteria and destinations always; an optional criterion when
    the household turned it on and its pack is active. Unknown id: False."""
    from . import deploy as deploy_mod, household as household_mod
    h = household or household_mod.load()
    for c in registry():
        if c["id"] == criterion_id:
            if c["kind"] == "base":
                return True
            if c["pack"] is not None and not deploy_mod.get().pack_enabled(c["pack"]):
                return False
            return criterion_id in h.settings["criteria"]["enabled"]
    return any(x["id"] == criterion_id for x in h.destinations)
