"""The household: its settings and destinations, read from dashboard.db (docs/ARCHITECTURE.md §5.3).

The single source of the thresholds that were written in six places (scope, enrichment, capture, gallery, page):

    household.thresholds("collect")    # {"rent_max": ..., "surface_min": ..., "max_minutes": {"drive": ...}, ...}

Read only: the web server writes these tables (web/dash/schema.py creates them, the Settings page edits them). While
the table is empty (installation not migrated yet, tests), the seed [household] of affut.toml is used, else the
defaults of a new installation.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import deal
from . import deploy as deploy_mod
from .texts import Bi

# Optional criteria removed from the registry (docs/ARCHITECTURE.md §8.1): they reflected one household's tastes.
# A stored household or an affut.toml seed that still enables one stays valid: the id is dropped when read.
RETIRED_OPTIONAL = frozenset({"office", "pets", "summer", "layout", "aesthetic"})


def drop_retired(settings: dict) -> dict:
    """`settings` with the retired optional criteria removed from criteria.enabled (in place; returned)."""
    crit = settings.get("criteria") if isinstance(settings, dict) else None
    if isinstance(crit, dict) and isinstance(crit.get("enabled"), list):
        crit["enabled"] = [c for c in crit["enabled"] if c not in RETIRED_OPTIONAL]
    return settings

USAGES = ("collect", "enrich", "display")
MAX_DESTINATIONS = 6
ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"          # userdb.CODE_ALPHABET
DEST_COLUMNS = ("id", "label", "lat", "lon", "address", "mode", "members", "max_minutes", "role", "transit_stops",
                "position", "geo_rev", "created_at", "updated_at", "archived_at")
MEMBER_COLUMNS = ("id", "display_name", "role", "color", "email", "created_at", "updated_at", "disabled_at")


CUSTOM_COLUMNS = ("id", "label", "phrase", "grp", "answer", "polarity", "method", "spec", "uses_photos",
                  "cut_default", "default_weight", "version", "state", "position", "created_by", "created_at",
                  "updated_at", "archived_at")                   # table custom_criteria (docs/ARCHITECTURE.md §8.3)


def _budget_keys() -> tuple[str, ...]:
    """The budget keys every household has (the required ones; `price_max` of a purchase is optional)."""
    return tuple(deploy_mod.schema("household")["properties"]["budget"]["required"])


# What each usage returns in rent (§5.3): the per-usage table of the contract. By kind: deal.usage_keys.
USAGE_KEYS = deal.usage_keys("rent")


def default_settings(pack_fr: bool = True) -> dict:
    """household_settings.data of a new installation (§5.3)."""
    budget = {k: None for k in _budget_keys()}
    budget["ppm_min"] = 9
    return {
        "schema": 1,
        "name": "Notre foyer",
        "search": {"zone": None, "exclude_departments": [], "furnished": False, "shared": False},
        "budget": budget,
        "margins": {"collect": {"rent_max": 0, "surface_min": 0, "max_minutes": 10}, "enrich": {}, "estimate_min": 5},
        "criteria": {"enabled": ["energy_cost"] if pack_fr else [], "params": {}},
        "default_weights": {},
        "map": {"center": None, "zoom": None, "emphasis_lines": None},
        "prompt_context": "",
        "capture": {"autopilot_sites": []},
        "setup": {"done": False, "done_at": None},
        "assistant": {"enabled": None},
    }


def _seed_dest_id(position: int, label: str) -> str:
    """A stable `d_` identifier for a seed destination given without `id` (the same on every read of the seed)."""
    h = hashlib.sha256(f"{position}:{label}".encode()).digest()
    return "d_" + "".join(ID_ALPHABET[b % len(ID_ALPHABET)] for b in h[:8])


SEED_LISTS = ("destinations", "custom_criteria")      # seed tables that go to their own table, not to the settings


def _split_seed(seed: Mapping, pack_fr: bool) -> tuple[dict, list, list]:
    """(settings, destinations, custom criteria) of a [household] seed."""
    settings = default_settings(pack_fr)
    deploy_mod.deep_merge(settings, {k: v for k, v in seed.items() if k not in SEED_LISTS})
    return settings, list(seed.get("destinations", [])), list(seed.get("custom_criteria", []))


def seed_errors(seed: Mapping, pack_fr: bool = True, use_jsonschema: bool | None = None) -> list[dict]:
    """Errors of the [household] seed of affut.toml (paths relative to [household])."""
    for key in SEED_LISTS:
        if not isinstance(seed.get(key, []), list):
            return [{"path": key, "message": Bi(f"doit être une liste de tables [[household.{key}]]",
                                                    f"must be a list of tables [[household.{key}]]")}]
    settings, dests, customs = _split_seed(seed, pack_fr)
    sch = deploy_mod.schema("household")
    errs = deploy_mod.schema_errors(settings, sch, use_jsonschema)
    dest_sch = {"$ref": "#/$defs/destination", "$defs": sch["$defs"]}
    ids = []
    for i, d in enumerate(dests):
        for e in deploy_mod.schema_errors(d, dest_sch, use_jsonschema):
            errs.append({"path": f"destinations.{i}" + (f".{e['path']}" if e["path"] else ""),
                         "message": e["message"]})
        if isinstance(d, Mapping):
            ids.append(d.get("id") or _seed_dest_id(i, str(d.get("label", ""))))
    if len(dests) > MAX_DESTINATIONS:
        errs.append({"path": "destinations", "message": Bi(f"au plus {MAX_DESTINATIONS} destinations",
                                                                     f"at most {MAX_DESTINATIONS} destinations")})
    for i, x in enumerate(ids):
        if x in ids[:i]:
            errs.append({"path": f"destinations.{i}.id", "message": Bi("identifiant en double", "duplicate identifier")})
    errs += _custom_seed_errors(customs, sch, use_jsonschema)
    if not errs:
        zone = settings["search"]["zone"]
        if zone and zone.get("kind") == "isochrone" and zone["destination"] not in ids:
            errs.append({"path": "search.zone.destination", "message": Bi("aucune destination de ce nom",
                                                                                 "no destination with this id")})
        from . import criteria
        optional = {c["id"] for c in criteria.registry() if c["kind"] == "optional"}
        for i, cid in enumerate(settings["criteria"]["enabled"]):
            if cid not in optional and cid not in RETIRED_OPTIONAL:
                errs.append({"path": f"criteria.enabled.{i}", "message": Bi("critère optionnel inconnu", "unknown optional criterion")})
    return errs


def _custom_seed_errors(customs: list, sch: dict, use_jsonschema: bool | None) -> list[dict]:
    """Errors of [[household.custom_criteria]]: $defs.custom_criterion, unique ids, [criteria] max_active."""
    errs = []
    item_sch = {"$ref": "#/$defs/custom_criterion", "$defs": sch["$defs"]}
    for i, c in enumerate(customs):
        for e in deploy_mod.schema_errors(c, item_sch, use_jsonschema):
            errs.append({"path": f"custom_criteria.{i}" + (f".{e['path']}" if e["path"] else ""),
                         "message": e["message"]})
    if errs:
        return errs
    given = [c.get("id") for c in customs]
    for i, x in enumerate(given):
        if x and x in given[:i]:
            errs.append({"path": f"custom_criteria.{i}.id", "message": Bi("identifiant en double", "duplicate identifier")})
    limit = _max_active()
    if sum(1 for c in customs if c.get("state", "active") == "active") > limit:
        errs.append({"path": "custom_criteria", "message": Bi(f"au plus {limit} critères personnalisés actifs",
                                                                  f"at most {limit} active custom criteria")})
    return errs


def _max_active() -> int:
    try:
        return int(deploy_mod.read_toml(deploy_mod.DEFAULTS_FILE).get("criteria", {}).get("max_active", 8))
    except (OSError, ValueError, TypeError):
        return 8


def custom_rows(customs: list, by: str, now: str, taken=()) -> list[dict]:
    """Rows of the table custom_criteria (keys CUSTOM_COLUMNS, spec as JSON text) for custom criteria given as in the
    seed: `id` given, else derived from the label (customcrit.slug_id, never one of `taken` nor of another entry),
    `version` computed, position = order of the list."""
    from . import customcrit
    out: list[dict] = []
    taken = set(taken) | {c["id"] for c in customs if isinstance(c, Mapping) and c.get("id")}
    for i, c in enumerate(customs):
        cid = c.get("id") or customcrit.slug_id(c.get("label", ""), taken)
        taken.add(cid)
        row = {
            "id": cid, "label": c.get("label", ""), "phrase": c.get("phrase", ""), "grp": c.get("group", "Logement"),
            "answer": c.get("answer", "tri"), "polarity": c.get("polarity", "good"),
            "method": c.get("method", "model"),
            "spec": json.dumps(c.get("spec") or {}, ensure_ascii=False, sort_keys=True),
            "uses_photos": int(bool(c.get("uses_photos", False))), "cut_default": int(bool(c.get("cut", False))),
            "default_weight": c.get("weight", 4), "version": None, "state": c.get("state", "active"), "position": i,
            "created_by": by, "created_at": now, "updated_at": now, "archived_at": None,
        }
        row["version"] = customcrit.version(row)
        out.append(row)
    return out


def seed_custom_list(d: deploy_mod.Deploy | None = None) -> list[dict]:
    """[[household.custom_criteria]] of the seed, as written there (schema.write_seed turns them into rows)."""
    d = d or deploy_mod.get()
    if "household" not in d.raw:
        return []
    return [dict(c) for c in _split_seed(d.raw["household"], d.pack_enabled("fr"))[2]]


def seed_custom(d: deploy_mod.Deploy | None = None, by: str = "seed", now: str = "") -> list[dict]:
    """The custom criteria of the [household] seed as rows of custom_criteria."""
    return custom_rows(seed_custom_list(d), by, now)


def settings_errors(s, destinations: list[dict], use_jsonschema: bool | None = None) -> list[dict]:
    """Errors of a complete settings object (§5.3): the JSON Schema, then what it cannot say (the zone's destination
    is an active one, the optional criteria are known ones). Shared by the Réglages page (web/dash/settings_api.py,
    which adds the capture sites) and `python -m appart household set` (householdcli)."""
    if not isinstance(s, dict):
        return [{"path": "", "message": Bi("un objet JSON est attendu", "a JSON object is expected")}]
    errs = deploy_mod.schema_errors(s, deploy_mod.schema("household"), use_jsonschema)
    if errs:
        return errs
    zone = s["search"].get("zone")
    if zone and zone.get("kind") == "isochrone" and zone["destination"] not in {x["id"] for x in destinations}:
        errs.append({"path": "search.zone.destination", "message": Bi("aucune destination active de ce nom",
                                                                             "no active destination with this id")})
    from . import criteria
    optional = {c["id"] for c in criteria.registry() if c["kind"] == "optional"}
    for i, cid in enumerate(s["criteria"]["enabled"]):
        if cid not in optional and cid not in RETIRED_OPTIONAL:
            errs.append({"path": f"criteria.enabled.{i}", "message": Bi("critère optionnel inconnu", "unknown optional criterion")})
    return errs


def seed(d: deploy_mod.Deploy | None = None) -> tuple[dict, list[dict]]:
    """(settings, destinations) that an empty dashboard.db receives: the [household] seed of affut.toml, else the
    defaults of a new installation without any destination. Destinations get `id` and `position`."""
    d = d or deploy_mod.get()
    pack_fr = d.pack_enabled("fr")
    if "household" not in d.raw:
        return default_settings(pack_fr), []
    settings, dests, _ = _split_seed(d.raw["household"], pack_fr)
    drop_retired(settings)
    out = []
    for i, x in enumerate(dests):
        x = copy.deepcopy(dict(x))
        x.setdefault("id", _seed_dest_id(i, str(x.get("label", ""))))
        x.setdefault("address", None)
        x.setdefault("members", [])
        x.setdefault("max_minutes", None)
        x.setdefault("transit_stops", None)
        x["position"] = i
        x.setdefault("geo_rev", 1)
        x.setdefault("archived_at", None)
        out.append(x)
    return settings, out


@dataclass
class Household:
    settings: dict
    destinations: list[dict]                 # not archived, sorted by position
    members: list[dict] = field(default_factory=list)
    revision: int = 0
    updated_at: str | None = None
    updated_by: str | None = None
    source: str = "default"                  # db | seed | default
    custom: list[dict] = field(default_factory=list)   # custom_criteria rows, not archived, by position (§8.3),
    #                                                    then local_criteria rows in the same shape (read_local)

    @property
    def kind(self) -> str:
        """"rent" | "buy" (search.kind; absent = "rent")."""
        return deal.kind(self)

    def thresholds(self, usage: str) -> dict:
        return thresholds(usage, self)

    def destination(self, dest_id: str) -> dict | None:
        return next((x for x in self.destinations if x["id"] == dest_id), None)

    def zone_anchor(self) -> dict | None:
        """The destination whose isochrone delimits the zone (the only one that drops a listing at collection)."""
        zone = self.settings["search"].get("zone") or {}
        return self.destination(zone["destination"]) if zone.get("kind") == "isochrone" else None

    def primary(self, mode: str) -> dict | None:
        """First destination of `mode` (position order), role score or cut first."""
        rows = [x for x in self.destinations if x["mode"] == mode]
        return next((x for x in rows if x["role"] != "info"), rows[0] if rows else None)

    def criterion_enabled(self, criterion_id: str) -> bool:
        return criterion_id in self.settings["criteria"]["enabled"]


def _json_col(value, default):
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _connect_ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def read_members(conn) -> list[dict]:
    if "members" not in _tables(conn):
        return []
    rows = conn.execute("SELECT * FROM members ORDER BY created_at, id").fetchall()
    return [{k: r[k] for k in MEMBER_COLUMNS if k in r.keys()} for r in rows]


def read_destinations(conn, archived: bool = False) -> list[dict]:
    if "destinations" not in _tables(conn):
        return []
    sql = "SELECT * FROM destinations" + ("" if archived else " WHERE archived_at IS NULL") + " ORDER BY position, id"
    out = []
    for r in conn.execute(sql):
        x = {k: r[k] for k in DEST_COLUMNS if k in r.keys()}
        x["members"] = _json_col(x.get("members"), [])
        x["transit_stops"] = _json_col(x.get("transit_stops"), None)
        out.append(x)
    return out


def read_custom(conn, archived: bool = False) -> list[dict]:
    """Rows of custom_criteria (keys CUSTOM_COLUMNS, spec decoded), by position; [] without the table."""
    if "custom_criteria" not in _tables(conn):
        return []
    sql = "SELECT * FROM custom_criteria" + ("" if archived else " WHERE archived_at IS NULL") + " ORDER BY position, id"
    out = []
    for r in conn.execute(sql):
        x = {k: r[k] for k in CUSTOM_COLUMNS if k in r.keys()}
        x["spec"] = _json_col(x.get("spec"), {})
        out.append(x)
    return out


LOCAL_COLUMNS = ("id", "slug", "version", "state", "position", "def", "source_hash", "error", "synced_at",
                 "removed_at")                                   # table local_criteria (docs/ARCHITECTURE.md §8.4)


def local_row_as_custom(r: Mapping) -> dict:
    """A row of local_criteria in the shape of a custom_criteria row (CUSTOM_COLUMNS), plus `origin: "disk"`, `slug`,
    `def` (the validated criterion.toml) and `error`. `method` is "module" when the criterion has a module, else the
    analyzer of its single question (a page-style method name), "none" without any question."""
    d = _json_col(r.get("def"), {})
    asks = d.get("ask") or []
    module = (d.get("value") or {}).get("module")
    if module:
        method = "module"
    elif len(asks) == 1:
        method = {"text": "model"}.get(asks[0].get("analyzer"), asks[0].get("analyzer") or "none")
    else:
        method = "none"
    return {
        "id": r["id"], "label": d.get("label") or r["id"], "phrase": d.get("description") or "",
        "grp": d.get("group") or "Logement", "answer": d.get("answer") or "tri",
        "polarity": d.get("polarity") or "good", "method": method, "spec": {},
        "uses_photos": int(any(a.get("analyzer") in ("photos", "plan") for a in asks)),
        "cut_default": int(bool(d.get("cut"))), "default_weight": d.get("weight", 4),
        "version": r.get("version") or "", "state": r.get("state") or "active",
        "position": r.get("position") or 0, "created_by": "disk", "created_at": r.get("synced_at"),
        "updated_at": r.get("synced_at"), "archived_at": r.get("removed_at"),
        "origin": "disk", "slug": r.get("slug"), "def": d, "error": r.get("error"),
    }


def read_local(conn, removed: bool = False) -> list[dict]:
    """Rows of local_criteria in the shape of read_custom (local_row_as_custom), by position; [] without the table.
    Removed folders are left out unless `removed`."""
    if "local_criteria" not in _tables(conn):
        return []
    sql = "SELECT * FROM local_criteria" + ("" if removed else " WHERE removed_at IS NULL") + " ORDER BY position, id"
    return [local_row_as_custom({k: r[k] for k in LOCAL_COLUMNS if k in r.keys()}) for r in conn.execute(sql)]


def _seed_custom_rows(d: deploy_mod.Deploy) -> list[dict]:
    rows = seed_custom(d)
    for x in rows:
        x["spec"] = _json_col(x["spec"], {})
    return rows


def load(deploy: deploy_mod.Deploy | None = None) -> Household:
    """The household as stored in dashboard.db (read only); the seed while household_settings is empty."""
    d = deploy or deploy_mod.get()
    pack_fr = d.pack_enabled("fr")
    conn = None
    try:
        conn = _connect_ro(d.path("dashboard_db"))
        if conn is not None and "household_settings" in _tables(conn):
            row = conn.execute("SELECT data, revision, updated_at, updated_by FROM household_settings "
                               "WHERE id = 1").fetchone()
            if row is not None:
                settings = default_settings(pack_fr)                     # keys added after the row was written
                deploy_mod.deep_merge(settings, json.loads(row["data"]))
                drop_retired(settings)
                return Household(settings, read_destinations(conn), read_members(conn), row["revision"],
                                 row["updated_at"], row["updated_by"], "db",
                                 read_custom(conn) + read_local(conn))
        members = read_members(conn) if conn is not None else []
        local = read_local(conn) if conn is not None and "local_criteria" in _tables(conn) else []
    except sqlite3.Error:
        members, local = [], []
    finally:
        if conn is not None:
            conn.close()
    settings, dests = seed(d)
    # criteria written on the server count before the household is first saved too (docs/ARCHITECTURE.md §8.2)
    return Household(settings, dests, members, 0, None, None, "seed" if "household" in d.raw else "default",
                     _seed_custom_rows(d) + local)


def _plus(base, margin):
    if base is None:
        return None                          # a null budget key cuts nothing, whatever the usage
    out = base + (margin or 0)
    return int(out) if isinstance(out, float) and out.is_integer() and isinstance(base, int) else out


def thresholds(usage: str, household: Household | None = None) -> dict:
    """Cuts for `usage` ("collect" | "enrich" | "display"): budget + margins[usage] (§5.3). A key at None cuts
    nothing. `max_minutes`: {destination id: minutes} for each destination with a max_minutes (collect: plus
    margins.collect.max_minutes). The keys depend on the kind of search (deal.usage_keys): in rent the table of §5.3
    exactly; in buy `price_max` instead of the rent keys and flags (docs/ARCHITECTURE.md §10.1)."""
    if usage not in USAGES:
        raise ValueError(f"usage must be one of {USAGES}: {usage!r}")
    h = household or load()
    s = h.settings
    spec = deal.usage_keys(deal.kind(h))[usage]
    margins = s["margins"].get(usage, {}) if usage != "display" else {}
    out: dict = {k: _plus(s["budget"].get(k), margins.get(k)) for k in spec["budget"]}
    for k in spec["flags"]:
        out[k] = bool(s["search"].get(k, False))
    if spec["max_minutes"]:
        extra = margins.get("max_minutes", 0) if usage == "collect" else 0
        out["max_minutes"] = {x["id"]: _plus(x["max_minutes"], extra) for x in h.destinations
                              if x.get("max_minutes") is not None}
    if spec["estimate"]:
        out["estimate_margin_min"] = s["margins"].get("estimate_min")
    return out


def setup_missing(h: Household) -> list[str]:
    """What the first-run setup still lacks for the thresholds (setup.missing of GET api/household): in rent `budget`
    when rent_max, surface_min and rooms_min are all null; in buy `budget` when price_max is null and `finance` when
    no rate is set (no default rate: §10.2)."""
    b = h.settings.get("budget", {})
    if h.kind != "buy":
        return ["budget"] if all(b.get(k) is None for k in ("rent_max", "surface_min", "rooms_min")) else []
    out = ["budget"] if b.get("price_max") is None else []
    fin = h.settings.get("finance")
    if not isinstance(fin, Mapping) or fin.get("rate_pct") is None:
        out.append("finance")
    return out
