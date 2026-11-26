"""Configuration (Config.raw) and reference data (communes, stations, work place). docs/ARCHITECTURE.md §5.1.

Config.raw merges, in this order: app/appart/defaults.toml (algorithms), regions/<id>/region.toml, packs/<id>/pack.toml,
then what affut.toml and the household (dashboard.db) decide, then [advanced.<section>] of affut.toml. Its sections
keep the names of the former config.toml (scope, enrich, transit, journeys, ...): the readers do not change.

A former config.toml (AFFUT_CONFIG pointing at one, or app/config.toml during the transition) is still read as it is.
"""
from __future__ import annotations

import copy
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from . import deploy as deploy_mod
from . import household as household_mod

log = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = APP_DIR / "config.toml"            # former local configuration (transition only, never committed)
CONFIG_ENV = deploy_mod.CONFIG_ENV

from .communes import CommuneResolver, norm_name  # noqa: E402,F401

# Keys of Config.raw that hold a path: relative values of layer 1 are relative to app/, of layer 2 to paths.data_dir,
# of [advanced.*] to the directory of affut.toml. "*" = every key of the section.
PATH_KEYS: dict[str, set[str] | str] = {
    "paths": "*", "routing": {"python", "script", "rush_file"}, "journeys": {"gtfs_dir", "data_dir"},
    "transit": {"coverage_iso_file"}, "context": {"dir"}, "captures": {"dir", "dashboard_db", "capture_config"},
    "mail": {"dir", "env_file"}, "enrich": {"photo_dir"}, "sources.jinka": {"token_file"},
}
DATA_RELATIVE = {("paths", "stations"), ("paths", "communes_all"), ("paths", "communes"), ("paths", "workplace"),
                 ("journeys", "gtfs_dir")}


def is_path_key(section: str, key: str) -> bool:
    keys = PATH_KEYS.get(section)
    return keys == "*" or (isinstance(keys, set) and key in keys)


@dataclass
class Config:
    raw: dict
    base: Path = field(default=APP_DIR)
    deploy: deploy_mod.Deploy | None = field(default=None, compare=False, repr=False)
    household: household_mod.Household | None = field(default=None, compare=False, repr=False)

    def path(self, key: str) -> Path:
        p = Path(self.raw["paths"][key])
        return p if p.is_absolute() else (self.base / p).resolve()

    @property
    def db_path(self) -> Path:
        return self.path("db")

    @property
    def scope(self) -> dict:
        return self.raw["scope"]

    @property
    def deal(self) -> str:
        """"rent" | "buy": the kind of search of this installation (`scope.kind`, set by household_sections only for
        a purchase: a rental installation keeps the exact scope it always had). docs/ARCHITECTURE.md §10.1."""
        k = self.raw.get("scope", {}).get("kind")
        return k if k in ("rent", "buy") else "rent"

    @property
    def http(self) -> dict:
        return self.raw["http"]

    @property
    def features(self) -> dict:
        return self.raw["features"]

    def source(self, name: str) -> dict:
        return self.raw.get("sources", {}).get(name, {})

    # ---- reference data -------------------------------------------------
    @cached_property
    def communes(self) -> list[dict]:
        """Scope communes: communes.json minus the excluded departments."""
        data = json.loads(self.path("communes").read_text(encoding="utf-8"))
        excl = set(self.scope.get("exclude_departments", []))
        return [c for c in data["communes"] if c["department"] not in excl]

    @cached_property
    def commune_index(self) -> CommuneResolver:
        """Resolver over every commune of the region; `.find()` answers only for scope communes."""
        scope = {c["insee"] for c in self.communes}
        ref = self.raw["paths"].get("communes_all")
        if ref and self.path("communes_all").exists():
            return CommuneResolver.load(self.path("communes_all"), scope)
        # without the reference file: the scope communes alone, name matching only
        return CommuneResolver([dict(c, bbox=[0, 0, 0, 0], polygons=[]) for c in self.communes], scope)

    @cached_property
    def stations(self) -> list[dict]:
        return json.loads(self.path("stations").read_text(encoding="utf-8"))["stations"]

    @cached_property
    def stations_radius_km(self) -> float | None:
        """stations.json only holds the stations within this distance of the work place."""
        meta = json.loads(self.path("stations").read_text(encoding="utf-8")).get("meta", {})
        return meta.get("workplace_radius_km")

    @cached_property
    def workplace(self) -> dict:
        """The household's first driving destination; the file of paths.workplace as a fallback (§6.2)."""
        dest = self.household.primary("drive") if self.household is not None else None
        if dest is not None:
            return {"lat": float(dest["lat"]), "lon": float(dest["lon"])}
        w = json.loads(self.path("workplace").read_text(encoding="utf-8"))
        return {"lat": float(w["lat"]), "lon": float(w["lon"])}


# ------------------------------------------------------------------------------------------------ layers
def _absolute(raw: dict, base_for) -> None:
    """Relative path values of `raw` made absolute; base_for(section, key) gives the directory."""
    for section, keys in PATH_KEYS.items():
        parts = section.split(".")
        node = raw
        for p in parts:
            node = node.get(p) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            continue
        for k, v in node.items():
            if (keys == "*" or k in keys) and isinstance(v, str) and v:
                p = Path(v).expanduser()
                node[k] = str(p if p.is_absolute() else (base_for(section, k) / p).resolve())


def region_sections(region: Mapping) -> dict:
    """The parts of a region description that land in Config.raw, under the former section names."""
    out: dict = {"transit": {}, "features": {}, "sources": {}, "journeys": {}}
    if "hubs" in region:
        out["transit"]["hubs"] = copy.deepcopy(region["hubs"])
    if "hubs_walk" in region:
        out["transit"]["intra_hub_walk_min"] = copy.deepcopy(region["hubs_walk"])
    if "hubs_fallback" in region:
        out["transit"]["hub_to_hub_fallback"] = copy.deepcopy(region["hubs_fallback"])
    deploy_mod.deep_merge(out["features"], region.get("features", {}))
    deploy_mod.deep_merge(out["sources"], region.get("sources", {}))
    deploy_mod.deep_merge(out["journeys"], region.get("journeys", {}))
    out["region"] = {k: copy.deepcopy(region[k]) for k in
                     ("id", "label", "country", "timezone", "packs", "departments", "map", "osm", "gtfs")
                     if k in region}
    return {k: v for k, v in out.items() if v}


def base_raw(d: deploy_mod.Deploy) -> dict:
    """Layers 1 to 3 (defaults, region, packs), paths absolute."""
    raw = deploy_mod.read_toml(deploy_mod.DEFAULTS_FILE)
    deploy_mod.deep_merge(raw, region_sections(d.region()))
    for pack in d.raw["region"]["packs"]:
        doc = deploy_mod.read_toml(deploy_mod.PACKS_DIR / pack / "pack.toml")
        doc.pop("pack", None)
        deploy_mod.deep_merge(raw, doc)
    data_dir = d.path("data_dir")
    _absolute(raw, lambda s, k: data_dir if (s, k) in DATA_RELATIVE else APP_DIR)
    return raw


def deploy_sections(d: deploy_mod.Deploy) -> dict:
    """What affut.toml decides, under the former section names (layer 4)."""
    P = lambda name: str(d.path(name))  # noqa: E731
    r = d.raw
    data_dir = d.path("data_dir")
    out: dict = {
        "paths": {k: P(k) for k in ("db", "log_dir", "cache_dir", "lock_file")},
        "collect": {"sources": list(r["sources"]["enabled"])},
        "captures": {"dir": P("captures_dir"), "dashboard_db": P("dashboard_db"), "capture_config": P("capture_config")},
        "enrich": {k: r["enrich"][k] for k in ("enabled", "backend", "model", "base_url", "api_key_env",
                                               "claude_bin", "per_run_cap", "timeout_seconds", "max_photos") if k in r["enrich"]}
                  | {"photo_dir": P("photos_dir")},
        "routing": {"enabled": bool(r["routing"]["enabled"])},
        "journeys": {"enabled": bool(r["journeys"]["enabled"]), "data_dir": str(data_dir / "transit")},
        "context": {"dir": str(data_dir)},
        "transit": {"coverage_iso_file": str(d.path("routing_dir") / "iso_drive.geojson")},
        "dashboard": {"url": d.internal_url},
        "mail": {"dir": P("mail_dir")},
    }
    mail = r["sources"].get("mail")
    if mail:
        out["mail"].update({k: v for k, v in mail.items() if k != "env_file"})
        if mail.get("env_file"):
            p = Path(mail["env_file"]).expanduser()
            out["mail"]["env_file"] = str(p if p.is_absolute() else (d.base_dir / p).resolve())
    jk = r["sources"].get("jinka")
    if jk:
        out["sources"] = {"jinka": copy.deepcopy(jk)}
        if jk.get("token_file"):
            p = Path(jk["token_file"]).expanduser()
            out["sources"]["jinka"]["token_file"] = str(p if p.is_absolute() else (d.base_dir / p).resolve())
    return out


def household_sections(h: household_mod.Household) -> dict:
    """What the household decides, under the former section names (layer 5). A null threshold is left out."""
    collect, enrich = h.thresholds("collect"), h.thresholds("enrich")
    scope = {k: v for k, v in collect.items() if k != "max_minutes" and v is not None}
    scope["exclude_departments"] = list(h.settings["search"]["exclude_departments"])
    if h.kind == "buy":                      # rent: no key, the scope stays the one of before (§10.1)
        scope["kind"] = "buy"                # price_max came with the thresholds of the purchase (§10.1)
    out: dict = {"scope": scope, "enrich": {k: v for k, v in enrich.items() if k != "furnished" and v is not None}}
    anchor = h.zone_anchor()
    if anchor is not None:
        if anchor["id"] in collect["max_minutes"]:
            scope["drive_max_store_min"] = collect["max_minutes"][anchor["id"]]
        out["transit"] = {"coverage_iso_minutes": h.settings["search"]["zone"]["minutes"]}
    target = h.destination("paris") or h.primary("transit")
    if target is not None and target.get("transit_stops"):
        out["journeys"] = {"target_parents": list(target["transit_stops"]), "target_label": target["label"]}
    return out


def apply_advanced(raw: dict, advanced: Mapping, base_dir: Path) -> dict:
    """[advanced.<section>] of affut.toml over Config.raw; relative paths are relative to affut.toml's directory."""
    adv = copy.deepcopy(dict(advanced))
    _absolute(adv, lambda s, k: base_dir)
    return deploy_mod.deep_merge(raw, adv)


def layered_raw(d: deploy_mod.Deploy, h: household_mod.Household | None = None, advanced: bool = True) -> dict:
    """Config.raw of an affut.toml installation: layers 1 to 5, then [advanced.*]."""
    raw = base_raw(d)
    deploy_mod.deep_merge(raw, deploy_sections(d))
    if h is not None:
        deploy_mod.deep_merge(raw, household_sections(h))
    if advanced:
        apply_advanced(raw, d.raw.get("advanced", {}), d.base_dir)
    return raw


def default_config_path() -> Path | None:
    """$AFFUT_CONFIG, ./affut.toml, /etc/affut/affut.toml, then app/config.toml (transition); None: defaults only."""
    return deploy_mod.find_config()


def load_config(path: str | Path | None = None) -> Config:
    """The configuration: affut.toml (or a former config.toml, read as it is), the layers, the household."""
    d = deploy_mod.load(path)
    if d.legacy:
        return Config(raw=deploy_mod.read_toml(d.config_path), base=d.config_path.resolve().parent, deploy=d)
    h = household_mod.load(d)
    return Config(raw=layered_raw(d, h), base=APP_DIR, deploy=d, household=h)


# ------------------------------------------------------------------------------------------------ migration
def _norm(section: str, key: str, value, base: Path):
    if is_path_key(section, key) and isinstance(value, str) and value:
        p = Path(value).expanduser()
        return str(p if p.is_absolute() else (base / p).resolve())
    return value


def _overrides(legacy: Mapping, layered: Mapping, base: Path, section: str) -> dict:
    """Keys of `legacy` whose value differs in `layered` (paths compared resolved), as an [advanced] table."""
    out: dict = {}
    for k, v in legacy.items():
        if isinstance(v, Mapping) and isinstance(layered.get(k), Mapping):
            sub = _overrides(v, layered[k], base, f"{section}.{k}")
            if sub:
                out[k] = sub
            continue
        mine = _norm(section, k, v, base)
        if layered.get(k, object()) != mine:
            out[k] = copy.deepcopy(mine)
    return out


# Sections of a former config.toml whose feature was removed: what the migration says about each.
RETIRED_SECTIONS = {
    "surface_eff": "the effective surface is retired; the surface line now reads the stated surface. Effective "
                   "surfaces computed before stay readable as frozen legacy data (never refreshed). To score an "
                   "adjusted surface, write a local criterion (examples/criteria/surface_ponderee) and run "
                   "`python -m appart migrate-formulas`",
}


def migrate_legacy(src: str | Path, base: str | Path | None = None) -> tuple[dict, list[str]]:
    """An affut.toml document equivalent to the former config.toml `src`: deployment, [household] seed, and
    [advanced.*] for each algorithm value that the layers would give otherwise. Relative paths of `src` are relative
    to `base` (default: the directory of `src`, never the current directory). Returns (document, notes)."""
    src = Path(src).expanduser().resolve()
    legacy = deploy_mod.read_toml(src)
    if not deploy_mod.is_legacy(legacy):
        raise deploy_mod.ConfigError([{"path": "", "message": f"{src} is not a former config.toml"}])
    base = Path(base).expanduser().resolve() if base else src.parent
    doc, notes = deploy_mod.legacy_to_affut(legacy, base)
    d = deploy_mod.from_doc(doc, base, env={})
    settings, dests = household_mod.seed(d)
    h = household_mod.Household(settings, dests, source="seed")
    layered = layered_raw(d, h, advanced=False)
    allowed = deploy_mod.advanced_sections()
    advanced = {}
    for section, v in legacy.items():
        if section in allowed and isinstance(v, Mapping):
            sub = _overrides(v, layered.get(section, {}), base, section)
            if sub:
                advanced[section] = sub
        elif section in RETIRED_SECTIONS:
            notes.append(f"section [{section}] not carried over: {RETIRED_SECTIONS[section]}")
        elif section not in allowed and section not in ("scope",):
            notes.append(f"section [{section}] not carried over (no layer reads it)")
    notes.append("the member formulas in dashboard.db may still weigh lines of retired criteria (layout, summer "
                 "comfort, looks, office, floor tiles, the cat-safe outdoor value, the effective surface): run "
                 "`python -m appart migrate-formulas` to see what each member loses and to carry it over to local "
                 "criteria (docs/MIGRATING.md)")
    if advanced:
        doc["advanced"] = advanced
    return doc, notes


MIGRATE_HEADER = """affut.toml written by `python -m appart migrate-config` from {src}.
Deployment of this installation (docs/ARCHITECTURE.md §5.2). [household] is a seed: copied into dashboard.db on the
first start, ignored afterwards (the Réglages page edits the household). [advanced.*] keeps the values of the former
file that differ from the defaults, the region and the packs: delete a line to take the shared value."""


def migrate_text(src: str | Path, base: str | Path | None = None) -> tuple[str, list[str]]:
    doc, notes = migrate_legacy(src, base)
    return deploy_mod.dump_toml(doc, MIGRATE_HEADER.format(src=Path(src).name)), notes
