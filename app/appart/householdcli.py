"""`python -m appart household …`: read and write the household settings from the command line (docs/ARCHITECTURE-H.md
§11.3), after the first start (before it, the [household] seed of affut.toml is the place to write).

    python -m appart household show [--json]                    # settings, destinations, custom criteria, revision
    python -m appart household set <path> <JSON value>          # e.g. household set budget.rent_max 1600
    python -m appart household destination add --label Bureau --lat 48.8566 --lon 2.3522 --mode transit
            [--role score|cut|info] [--max-minutes 40] [--members p1,p2]
    python -m appart household destination archive <id>

Same writes as the Réglages page (web/dash/settings_api.py): the whole object validated by household.schema.json
(household.settings_errors), one revision for every write of the household (revision + 1, updated_by = 'cli'), and
the jobs of §6.6 (zone or excluded departments: scope-build; destination: jobs.plan_destination_change), which
`python -m appart jobs` runs. An invalid value is refused with the faulty path; nothing is written.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import secrets
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import deploy as deploy_mod
from . import household as household_mod
from . import jobs as jobs_mod

BY = "cli"


class Refused(Exception):
    """A write refused: [{"path", "message"}] (nothing written)."""

    def __init__(self, errors: list[dict]):
        super().__init__("; ".join(f"{e['path'] or '(racine)'} : {e['message']}" for e in errors))
        self.errors = errors


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ database
def connect(path: Path) -> sqlite3.Connection:
    """dashboard.db for writing. Refused while the server has never created it (the seed is then the place)."""
    path = Path(path)
    if not path.is_file():
        raise Refused([{"path": "", "message": f"base du foyer absente ({path}) : avant le premier démarrage, "
                                               "écrivez la graine [household] de affut.toml"}])
    conn = jobs_mod.connect(path)                       # Row factory, busy timeout, jobs table
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"household_settings", "destinations"} <= have:
        conn.close()
        raise Refused([{"path": "", "message": "base du foyer pas encore migrée : démarrez le serveur une fois"}])
    return conn


def read_settings(conn, pack_fr: bool = True) -> tuple[dict, int]:
    """(settings with the keys added since the row was written, revision), as settings_api._read_settings."""
    row = conn.execute("SELECT data, revision FROM household_settings WHERE id = 1").fetchone()
    settings = household_mod.default_settings(pack_fr)
    if row is None:
        return settings, 0
    deploy_mod.deep_merge(settings, json.loads(row["data"]))
    return settings, int(row["revision"])


def _bump(conn, settings: dict | None, revision: int, now: str) -> int:
    """Writes the settings row (None: only its revision), revision + 1, updated_by 'cli' (settings_api._bump)."""
    if conn.execute("SELECT 1 FROM household_settings WHERE id = 1").fetchone() is None:
        data = settings if settings is not None else read_settings(conn)[0]
        conn.execute("INSERT INTO household_settings(id, data, revision, updated_at, updated_by) VALUES (1, ?, ?, ?, ?)",
                     (json.dumps(data, ensure_ascii=False, separators=(",", ":")), revision + 1, now, BY))
    elif settings is None:
        conn.execute("UPDATE household_settings SET revision = revision + 1, updated_at = ?, updated_by = ? WHERE id = 1",
                     (now, BY))
    else:
        conn.execute("UPDATE household_settings SET data = ?, revision = revision + 1, updated_at = ?, updated_by = ? "
                     "WHERE id = 1", (json.dumps(settings, ensure_ascii=False, separators=(",", ":")), now, BY))
    return revision + 1


def _enqueue(conn, plan: list[tuple[str, dict]]) -> list[dict]:
    """The jobs (jobs.enqueue_all commits the transaction): [{id, kind}], a job already pending under the same key
    reported with that job's id."""
    out = []
    ids = jobs_mod.enqueue_all(conn, plan, BY) if plan else []
    for (kind, payload), jid in zip(plan, ids):
        if jid is None:
            r = conn.execute("SELECT id FROM jobs WHERE dedup_key = ? AND state = 'pending'",
                             (jobs_mod.dedup_key(kind, payload),)).fetchone()
            jid = r["id"] if r is not None else None
        out.append({"id": jid, "kind": kind})
    return out


def _anchor_id(settings: dict) -> str | None:
    zone = (settings.get("search") or {}).get("zone") or {}
    return zone.get("destination") if zone.get("kind") == "isochrone" else None


def _transaction(conn, work):
    """Run `work()` in one immediate transaction; rolled back on any error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        out = work()
        if conn.in_transaction:
            conn.execute("COMMIT")
        return out
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


# ------------------------------------------------------------------------------------------------ set
def parse_path(path: str) -> list:
    """`budget.rent_max` -> ["budget", "rent_max"]; a numeric part indexes a list (`criteria.enabled.0`)."""
    if not path or not re.match(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$", path):
        raise Refused([{"path": path or "", "message": "chemin invalide (ex. : budget.rent_max)"}])
    return [int(p) if p.isdigit() else p for p in path.split(".")]


def put_value(settings: dict, parts: list, value) -> dict:
    """A copy of `settings` with `value` at `parts`; a missing or null object on the way is created."""
    out = copy.deepcopy(settings)
    node = out
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        where = ".".join(str(p) for p in parts[:i + 1])
        if isinstance(node, list):
            if not isinstance(part, int) or part > len(node):
                raise Refused([{"path": where, "message": "indice de liste invalide"}])
            if last:
                if part == len(node):
                    node.append(value)
                else:
                    node[part] = value
                return out
            node = node[part]
            continue
        if not isinstance(node, dict):
            raise Refused([{"path": ".".join(str(p) for p in parts[:i]), "message": "n'est pas un objet"}])
        key = str(part)
        if last:
            node[key] = value
            return out
        if node.get(key) is None:
            node[key] = {}
        node = node[key]
    return out


def set_value(conn, path: str, raw: str, pack_fr: bool = True, now: str | None = None) -> dict:
    """`household set`: {"settings", "revision", "jobs"}. Raises Refused (nothing written) on an invalid path, JSON
    or value: the errors carry the paths of the settings object."""
    parts = parse_path(path)
    try:
        value = json.loads(raw)
    except ValueError:
        raise Refused([{"path": path, "message": "valeur JSON invalide (une chaîne s'écrit entre guillemets : "
                                                 "'\"buy\"')"}]) from None
    now = now or _now()

    def work():
        old, revision = read_settings(conn, pack_fr)
        new = put_value(old, parts, value)
        errs = household_mod.settings_errors(new, household_mod.read_destinations(conn))
        if errs:
            raise Refused(errs)
        setup = new["setup"]
        if setup["done"]:
            setup["done_at"] = setup.get("done_at") or (old.get("setup") or {}).get("done_at") or now
        else:
            setup["done_at"] = None
        plan = []
        if (old["search"].get("zone") != new["search"]["zone"]
                or sorted(old["search"].get("exclude_departments") or [])
                != sorted(new["search"]["exclude_departments"])):
            plan += jobs_mod.plan_zone_change()
        revision = _bump(conn, new, revision, now)
        return {"settings": new, "revision": revision, "jobs": _enqueue(conn, plan)}

    return _transaction(conn, work)


# ------------------------------------------------------------------------------------------------ destinations
def _new_dest_id(conn) -> str:
    taken = {r[0] for r in conn.execute("SELECT id FROM destinations")}          # never reused, archived included
    while True:
        x = "d_" + "".join(secrets.choice(household_mod.ID_ALPHABET) for _ in range(8))
        if x not in taken:
            return x


def _renumber(conn, order: list[str]) -> None:
    for i, dest_id in enumerate(order):
        conn.execute("UPDATE destinations SET position = ? WHERE id = ? AND position != ?", (i, dest_id, i))


def add_destination(conn, fields: dict, pack_fr: bool = True, now: str | None = None) -> dict:
    """`household destination add`: {"destination", "revision", "jobs"}. Raises Refused on invalid fields."""
    sch = deploy_mod.schema("household")
    fields = {k: v for k, v in fields.items() if v is not None or k in ("max_minutes",)}
    fields.setdefault("members", [])
    errs = deploy_mod.schema_errors(fields, {"$ref": "#/$defs/destination", "$defs": sch["$defs"]})
    if errs:
        raise Refused(errs)
    now = now or _now()

    def work():
        settings, revision = read_settings(conn, pack_fr)
        actives = household_mod.read_destinations(conn)
        bad = []
        known = {r["id"] for r in conn.execute("SELECT id FROM members")}
        for i, m in enumerate(fields["members"]):
            if m not in known:
                bad.append({"path": f"members.{i}", "message": "membre inconnu"})
        if not str(fields["label"]).strip():
            bad.append({"path": "label", "message": "le libellé est vide"})
        if len(actives) >= household_mod.MAX_DESTINATIONS:
            bad.append({"path": "", "message": f"au plus {household_mod.MAX_DESTINATIONS} destinations actives : "
                                               "archivez-en une d'abord"})
        if bad:
            raise Refused(bad)
        dest_id = _new_dest_id(conn)
        row = {"id": dest_id, "label": str(fields["label"]).strip(), "lat": float(fields["lat"]),
               "lon": float(fields["lon"]), "address": fields.get("address"), "mode": fields["mode"],
               "members": list(fields["members"]), "max_minutes": fields.get("max_minutes"), "role": fields["role"],
               "transit_stops": fields.get("transit_stops") or None}
        plan = jobs_mod.plan_destination_change(None, row, _anchor_id(settings))
        conn.execute(
            "INSERT INTO destinations(id, label, lat, lon, address, mode, members, max_minutes, role, transit_stops, "
            "position, geo_rev, created_at, updated_at, archived_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (dest_id, row["label"], row["lat"], row["lon"], row["address"], row["mode"], json.dumps(row["members"]),
             row["max_minutes"], row["role"], json.dumps(row["transit_stops"]) if row["transit_stops"] else None,
             len(actives), plan["geo_rev"], now, now))
        revision = _bump(conn, None, revision, now)
        return {"destination": {**row, "position": len(actives), "geo_rev": plan["geo_rev"]}, "revision": revision,
                "jobs": _enqueue(conn, plan["jobs"])}

    return _transaction(conn, work)


def archive_destination(conn, dest_id: str, pack_fr: bool = True, now: str | None = None) -> dict:
    """`household destination archive`: {"archived", "revision", "jobs"}. The zone's anchor is refused."""
    now = now or _now()

    def work():
        settings, revision = read_settings(conn, pack_fr)
        old = next((x for x in household_mod.read_destinations(conn, archived=True) if x["id"] == dest_id), None)
        if old is None or old.get("archived_at"):
            raise Refused([{"path": "id", "message": f"destination introuvable : {dest_id}"}])
        anchor = _anchor_id(settings)
        if anchor == dest_id:
            raise Refused([{"path": "id", "message": "cette destination délimite la zone de recherche : changez d'abord "
                                                     "la zone (household set search.zone …)"}])
        order = [x["id"] for x in household_mod.read_destinations(conn)]
        conn.execute("UPDATE destinations SET archived_at = ?, updated_at = ? WHERE id = ?", (now, now, dest_id))
        plan = jobs_mod.plan_destination_change(old, {**old, "archived_at": now}, anchor)
        _renumber(conn, [x for x in order if x != dest_id])
        revision = _bump(conn, None, revision, now)
        return {"archived": dest_id, "revision": revision, "jobs": _enqueue(conn, plan["jobs"])}

    return _transaction(conn, work)


# ------------------------------------------------------------------------------------------------ show
def show(d: deploy_mod.Deploy) -> dict:
    """What `household show` prints: the household as the backend reads it (household.load)."""
    h = household_mod.load(d)
    return {"source": h.source, "revision": h.revision, "updated_at": h.updated_at, "updated_by": h.updated_by,
            "kind": h.kind, "settings": h.settings, "destinations": h.destinations, "custom_criteria": h.custom}


def _print_show(doc: dict) -> None:
    where = {"db": "base du foyer", "seed": "graine [household] de affut.toml (base pas encore créée)",
             "default": "défauts d'une installation neuve"}[doc["source"]]
    print(f"Foyer : {doc['settings'].get('name')} ({where}), révision {doc['revision']}"
          + (f", modifié le {doc['updated_at']} par {doc['updated_by']}" if doc["updated_at"] else ""))
    print(f"Recherche : {'achat' if doc['kind'] == 'buy' else 'location'}")
    for key in ("search", "budget", "margins", "finance", "criteria", "default_weights", "map", "prompt_context",
                "capture", "setup"):
        if key in doc["settings"]:
            print(f"  {key} = {json.dumps(doc['settings'][key], ensure_ascii=False)}")
    print(f"Destinations ({len(doc['destinations'])}) :")
    for x in doc["destinations"]:
        mm = f", {x['max_minutes']} min au plus" if x.get("max_minutes") is not None else ""
        print(f"  {x['id']}  {x['label']}  ({x['mode']}, rôle {x['role']}{mm})")
    print(f"Critères personnalisés ({len(doc['custom_criteria'])}) :")
    for c in doc["custom_criteria"]:
        print(f"  {c['id']}  {c['label']}  ({c['method']}, {c['state']}) : {c['phrase']}")


# ------------------------------------------------------------------------------------------------ command line
def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="appart household", description="Réglages du foyer (après le premier démarrage).")
    ap.add_argument("--config", help="chemin de affut.toml")
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("show", help="réglages, destinations, critères personnalisés, révision")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("set", help="pose une valeur JSON à un chemin des réglages (ex. : budget.rent_max 1600)")
    p.add_argument("path")
    p.add_argument("value")
    p = sub.add_parser("destination", help="ajoute ou archive une destination")
    dsub = p.add_subparsers(dest="dest_action", required=True)
    a = dsub.add_parser("add")
    a.add_argument("--label", required=True)
    a.add_argument("--lat", type=float, required=True)
    a.add_argument("--lon", type=float, required=True)
    a.add_argument("--mode", required=True, choices=("drive", "transit", "bike"))
    a.add_argument("--role", default="score", choices=("score", "cut", "info"))
    a.add_argument("--max-minutes", type=int)
    a.add_argument("--members", help="identifiants de membres séparés par des virgules (absent : tout le foyer)")
    a.add_argument("--address")
    r = dsub.add_parser("archive")
    r.add_argument("id")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        d = deploy_mod.load(args.config)
    except deploy_mod.ConfigError as e:
        print(f"household : {e}", file=sys.stderr)
        return 1
    if args.action == "show":
        doc = show(d)
        if args.json:
            print(json.dumps(doc, ensure_ascii=False, indent=2))
        else:
            _print_show(doc)
        return 0
    pack_fr = d.pack_enabled("fr")
    try:
        conn = connect(d.path("dashboard_db"))
        try:
            if args.action == "set":
                out = set_value(conn, args.path, args.value, pack_fr)
                out = {"path": args.path, "value": json.loads(args.value), "revision": out["revision"],
                       "jobs": out["jobs"]}
            elif args.dest_action == "add":
                members = [m.strip() for m in args.members.split(",") if m.strip()] if args.members else []
                out = add_destination(conn, {"label": args.label, "lat": args.lat, "lon": args.lon, "mode": args.mode,
                                             "role": args.role, "max_minutes": args.max_minutes, "members": members,
                                             "address": args.address}, pack_fr)
            else:
                out = archive_destination(conn, args.id, pack_fr)
        finally:
            conn.close()
    except Refused as e:
        for err in e.errors:
            print(f"refusé : {err['path'] or '(racine)'} : {err['message']}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
