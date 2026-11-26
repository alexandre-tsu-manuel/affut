"""`python -m appart migrate-formulas [--apply] [--json]`: carry the member formulas of an installation that predates
the removal of the first household's tastes (docs/MIGRATING.md, docs/ARCHITECTURE.md §9.1).

The page no longer has the lines `layout`, `summer` and `aesthetic`, the cuts `office`, `wc` and `sofa`, the like
`tiles`, nor the cat-safe note of the outdoor line; the surface line reads the stated surface where it read the
effective one. A stored formula keeps those keys (the page ignores them), so a member silently loses that part of
their weights. This command lists, for each stored formula (each member's, and the shared formula that the former
profiles copy), every weight, cut, like and scale bound to a retired line:

- when a criterion of `<criteria_dir>` declares that it takes it over (`[takes_over] line | cut | like` in its
  criterion.toml), it is MOVED: the member's weight, cut or points become that criterion's, and for the lines that
  still exist (`surface`, `outdoor`) the core line's weight is set to 0 so that nothing counts twice;
- otherwise it is listed as DROPPED, with the example criteria to start from (examples/criteria/).

Dry run by default: nothing is written. `--apply` first copies dashboard.db with the SQLite backup API to
`<backup_dir>/dashboard-YYYYMMDD-HHMMSS-formulas.db` (mode 0600), then writes. Idempotent: a value is only moved to
a criterion key that the formula does not have yet (an earlier run or the member set it: KEPT), and the former keys
stay where they are (additive; the former version reads them after a rollback).
"""
from __future__ import annotations

import argparse
import copy
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import critlocal
from . import deploy as deploy_mod

# The lines, cuts and likes removed from the page (commit "remove the first household's tastes"), with their label.
RETIRED_LINES = {"layout": "Agencement", "summer": "Confort d'été", "aesthetic": "Esthétique"}
CHANGED_LINES = {"surface": "Surface", "outdoor": "Extérieur"}        # still in the page, with another meaning
RETIRED_CUTS = {"office": "pièce pour un bureau", "wc": "WC séparés", "sofa": "canapé de 4 m"}
RETIRED_LIKES = {"tiles": "carrelage dans les pièces de vie"}
TAKES_OVER = {"line": tuple(RETIRED_LINES) + tuple(CHANGED_LINES), "cut": tuple(RETIRED_CUTS),
              "like": tuple(RETIRED_LIKES)}
# The weights of the page's defaults before the removal (formula version 5): a former formula without the key
# scored with them.
V5_WEIGHTS = {"layout": 6, "summer": 7, "aesthetic": 4, "surface": 7, "outdoor": 3}
V5_SURFACE = {"zero": 62, "full": 80, "curve": None}
V5_CAT_SAFE = 1
# Where to start a local criterion that does the same job (examples/criteria/<slug>/).
EXAMPLES = {"layout": ("chambre_principale", "grand_sejour", "wc_separes", "piece_bureau"),
            "summer": ("confort_ete",), "aesthetic": ("interieur_soigne",), "surface": ("surface_ponderee",),
            "outdoor": ("exterieur_clos",), "office": ("piece_bureau",), "wc": ("wc_separes",),
            "sofa": ("grand_sejour",), "tiles": ("sol_des_pieces",)}
SHARED = "(shared)"                                   # the former shared formula: settings key 'scoring'
BACKUP_SUFFIX = "formulas"


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_former(s: dict) -> bool:
    """A formula saved by the page before the removal (version 5 or less, or holding a retired key)."""
    if _num(s.get("version")) and s["version"] < 6:
        return True
    w = s.get("weights") if isinstance(s.get("weights"), dict) else {}
    cuts = s.get("cuts") if isinstance(s.get("cuts"), dict) else {}
    likes = s.get("likes") if isinstance(s.get("likes"), dict) else {}
    return (any(k in w or k in s for k in RETIRED_LINES) or any(k in cuts for k in RETIRED_CUTS)
            or any(k in likes for k in RETIRED_LIKES)
            or (isinstance(s.get("outdoor"), dict) and "cat_safe" in s["outdoor"]))


# ------------------------------------------------------------------------------------------------ declarations
def takeovers(criteria_dir: Path) -> tuple[dict, list[str]]:
    """{("line" | "cut" | "like", retired key): criterion} from the folders of criteria_dir, and the problems found
    (a declaration in an invalid folder, two criteria taking over the same key: neither is used)."""
    found: dict = {}
    problems: list[str] = []
    try:
        folders = critlocal.discover(criteria_dir) if Path(criteria_dir).is_dir() else []
    except Exception as e:                            # noqa: BLE001 (a refused folder must not stop the report)
        return {}, [f"criteria_dir {criteria_dir} not readable: {e}"]
    for f in folders:
        tk = (f.get("def") or {}).get("takes_over") or {}
        decl = {k: tk[k] for k in TAKES_OVER if isinstance(tk.get(k), str)}
        if not decl:
            continue
        if f["errors"]:
            problems.append(f"{f['id']} declares [takes_over] but has errors (python -m appart criteria check "
                            f"{f['slug']}): not used")
            continue
        d = f["def"]
        crit = {"id": f["id"], "slug": f["slug"], "label": d.get("label", f["id"]), "answer": d.get("answer", "tri"),
                "state": f.get("state", "active")}
        for kind, key in decl.items():
            if key not in TAKES_OVER[kind]:
                continue
            if (kind, key) in found:
                problems.append(f"{kind} {key!r} is taken over by both {found[(kind, key)]['id']} and {crit['id']}: "
                                "neither is used; keep one declaration")
                found[(kind, key)] = None
                continue
            found[(kind, key)] = crit
    return {k: v for k, v in found.items() if v is not None}, problems


# ------------------------------------------------------------------------------------------------ plan
HINT_OF = {"outdoor.cat_safe": ("line", "outdoor")}


# retired items whose former value is kept as frozen legacy data (appart.db legacy_fields, docs/ARCHITECTURE.md §2.4)
LEGACY_OF = {"surface": "surface_eff", "outdoor.cat_safe": "cat_safe", "office": "office_room"}


def _hint(kind: str, key: str) -> str:
    """How to keep a dropped item: the example to start from and the declaration to add."""
    ex = EXAMPLES.get(key, ())
    start = f"python -m appart criteria new <slug> --from examples/criteria/{ex[0]}" if ex else \
        "python -m appart criteria new <slug>"
    more = f" (or {', '.join(ex[1:])})" if len(ex) > 1 else ""
    return f"{start}{more}, then [takes_over] {kind} = \"{key}\" in its criterion.toml"


def plan(settings: dict, decl: dict) -> tuple[dict, list[dict]]:
    """(the settings after the move, the items): each item {action: moved | kept | dropped | changed | off, kind,
    key, value, to, text}. `settings` is not changed. A formula saved after the removal gives no item. A weight the
    member set to 0 (line turned off) is a value like any other: moved as 0, so that the criterion taking it over does
    not come back with its default weight; without such a criterion it is reported as `off` (nothing lost)."""
    items: list[dict] = []
    if not isinstance(settings, dict) or not is_former(settings):
        return copy.deepcopy(settings), items
    s = copy.deepcopy(settings)

    def sub(name: str) -> dict:
        """s[name] when it is a table (a missing one is created only when written to)."""
        return s[name] if isinstance(s.get(name), dict) else {}

    def put(name: str, key: str, value) -> None:
        if not isinstance(s.get(name), dict):
            s[name] = {}
        s[name][key] = value

    def weight(key):
        w = sub("weights")
        return (w[key], False) if _num(w.get(key)) else (V5_WEIGHTS.get(key), True)

    def add(action, kind, key, value, crit=None, text=""):
        hint = _hint(*HINT_OF.get(key, (kind, key))) if action in ("dropped", "changed") else None
        items.append({"action": action, "kind": kind, "key": key, "value": value,
                      "to": crit["id"] if crit else None, "text": text, "hint": hint})

    for key in list(RETIRED_LINES) + list(CHANGED_LINES):
        value, default = weight(key)
        if value is None:
            continue
        crit = decl.get(("line", key))
        label = CHANGED_LINES.get(key) or RETIRED_LINES[key]
        shown = f"{value:g}" + (" (former default)" if default else "") + (" (turned off)" if value == 0 else "")
        if crit is None:
            if value == 0:
                if key in RETIRED_LINES:          # nothing lost; said so that a criterion added later is set to 0 too
                    add("off", "line", key, 0, text=f"line {key} ({label}) turned off (weight 0): nothing lost; a "
                        "criterion taking it over later receives weight 0 here")
                continue
            if key == "surface":
                add("changed", "line", key, value, text=f"weight {shown} of line surface ({label}) stays, but the line "
                    "now scores the stated surface, no longer the effective one")
            elif key in RETIRED_LINES:
                add("dropped", "line", key, value, text=f"weight {shown} of line {key} ({label}) and its scale")
            continue
        if _num(sub("weights").get(crit["id"])):
            add("kept", "line", key, value, crit, f"line {key}: {crit['id']} already has a weight "
                f"({sub('weights')[crit['id']]:g}) in this formula: not changed")
            continue
        put("weights", crit["id"], value)
        extra = ""
        if key in CHANGED_LINES:
            put("weights", key, 0)
            extra = f"; core line {key} set to 0"
        if key == "surface" and crit["answer"] == "number" and crit["id"] not in s:
            sc = sub("surface")
            s[crit["id"]] = {k: sc.get(k, V5_SURFACE[k]) for k in ("zero", "full", "curve")}
            extra += f"; its scale (zero {s[crit['id']]['zero']}, full {s[crit['id']]['full']} m²) copied"
        add("moved", "line", key, value, crit, f"weight {shown} of line {key} ({label}) -> {crit['id']}{extra}")
    cat = sub("outdoor").get("cat_safe", V5_CAT_SAFE)
    if _num(cat) and ("line", "outdoor") not in decl and (weight("outdoor")[0] or 0) > 0:
        add("dropped", "scale", "outdoor.cat_safe", cat, text=f"note {cat:g} of a cat-safe outdoor space (the "
            "outdoor line keeps balcony, terrace, garden)")
    for key, label in RETIRED_CUTS.items():
        c = sub("cuts").get(key)
        if not (isinstance(c, dict) and c.get("on") is True):
            continue
        crit = decl.get(("cut", key))
        if crit is None:
            add("dropped", "cut", key, True, text=f"cut {key} ({label}), on")
        elif crit["id"] in sub("cuts"):
            add("kept", "cut", key, True, crit, f"cut {key}: {crit['id']} already has a cut setting: not changed")
        else:
            put("cuts", crit["id"], {"on": True})
            add("moved", "cut", key, True, crit, f"cut {key} ({label}) on -> cut {crit['id']} on")
    for key, label in RETIRED_LIKES.items():
        p = sub("likes").get(key)
        if not _num(p) or p == 0:
            continue
        crit = decl.get(("like", key))
        if crit is None:
            add("dropped", "like", key, p, text=f"{p:+g} points of like {key} ({label})")
        elif _num(sub("likes").get(crit["id"])):
            add("kept", "like", key, p, crit, f"like {key}: {crit['id']} already has points: not changed")
        else:
            put("likes", crit["id"], p)
            add("moved", "like", key, p, crit, f"{p:+g} points of like {key} ({label}) -> {crit['id']}")
    return s, items


def share_lost(settings: dict, items: list[dict]) -> tuple[float, float]:
    """(weight dropped, total weight of the formula's lines) as the member's former page counted them."""
    w = settings.get("weights") if isinstance(settings.get("weights"), dict) else {}
    total = sum(v for v in w.values() if _num(v) and v > 0)
    if is_former(settings):
        total += sum(v for k, v in V5_WEIGHTS.items() if k not in w)
    lost = sum(i["value"] for i in items if i["action"] == "dropped" and i["kind"] == "line" and _num(i["value"]))
    return lost, total


# ------------------------------------------------------------------------------------------------ database
def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _loads(text):
    try:
        v = json.loads(text) if text else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def rows(conn) -> list[dict]:
    """The stored formulas: [{profile, name, settings, base}], the shared one (settings key 'scoring') last."""
    have = _tables(conn)
    names: dict = {}
    if "members" in have:
        names = {r[0]: r[1] for r in conn.execute("SELECT id, display_name FROM members")}
    out = []
    if "formulas" in have:
        for r in conn.execute("SELECT profile, settings, base FROM formulas ORDER BY profile"):
            out.append({"profile": r[0], "name": names.get(r[0]), "settings": _loads(r[1]), "base": _loads(r[2]),
                        "raw": r[1], "raw_base": r[2]})
    if "settings" in have:
        r = conn.execute("SELECT value FROM settings WHERE key = 'scoring'").fetchone()
        if r:
            out.append({"profile": SHARED, "name": None, "settings": _loads(r[0]), "base": None, "raw": r[0],
                        "raw_base": None})
    return out


def backup(conn, backup_dir: Path, now: datetime) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    dest = backup_dir / f"dashboard-{stamp}-{BACKUP_SUFFIX}.db"
    n = 1
    while dest.exists():
        dest, n = backup_dir / f"dashboard-{stamp}-{BACKUP_SUFFIX}-{n}.db", n + 1
    dest.touch(mode=0o600)
    dest.chmod(0o600)
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()
    return dest


def run(db_path: Path, criteria_dir: Path, backup_dir: Path, apply: bool = False) -> dict:
    """The report (and, with apply, the writes): {db, criteria_dir, applied, backup, problems, takeovers,
    formulas: [{profile, name, items, lost, total}]}."""
    db_path = Path(db_path)
    report = {"db": str(db_path), "criteria_dir": str(criteria_dir), "applied": False, "backup": None,
              "problems": [], "takeovers": [], "formulas": []}
    decl, report["problems"] = takeovers(Path(criteria_dir))
    report["takeovers"] = [{"kind": k[0], "key": k[1], "to": c["id"], "state": c["state"]}
                           for k, c in sorted(decl.items())]
    if not db_path.is_file():
        report["problems"].append(f"no database {db_path}: nothing to migrate")
        return report
    uri = db_path.resolve().as_uri() + ("" if apply else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        writes = []
        for r in rows(conn):
            if r["settings"] is None:
                continue
            new, items = plan(r["settings"], decl)
            lost, total = share_lost(r["settings"], items)
            report["formulas"].append({"profile": r["profile"], "name": r["name"], "items": items, "lost": lost,
                                       "total": total})
            if any(i["action"] == "moved" for i in items):
                new_base = plan(r["base"], decl)[0] if r["base"] is not None else None
                writes.append((r, new, new_base))
        if apply and writes:
            now = _now()
            report["backup"] = str(backup(conn, Path(backup_dir), now))
            stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            with conn:                                # each row only when unchanged since it was read
                for r, new, new_base in writes:
                    text = json.dumps(new, ensure_ascii=False)
                    if r["profile"] == SHARED:
                        cur = conn.execute("UPDATE settings SET value = ? WHERE key = 'scoring' AND value = ?",
                                           (text, r["raw"]))
                    else:
                        base = json.dumps(new_base, ensure_ascii=False) if new_base is not None else r["raw_base"]
                        cur = conn.execute("UPDATE formulas SET settings = ?, base = ?, updated_at = ? WHERE profile = ? "
                                           "AND settings = ?", (text, base, stamp, r["profile"], r["raw"]))
                    if cur.rowcount != 1:
                        report["problems"].append(f"formula {r['profile']} changed while this ran: not written, "
                                                  "run again")
            report["applied"] = True
    finally:
        conn.close()
    return report


# ------------------------------------------------------------------------------------------------ command line
def _print(report: dict, apply: bool) -> None:
    print(f"dashboard.db: {report['db']}")
    print(f"criteria_dir: {report['criteria_dir']}")
    for t in report["takeovers"]:
        off = " (state = off: the moved values count once it is active)" if t["state"] != "active" else ""
        print(f"  takeover  {t['kind']} {t['key']} -> {t['to']}{off}")
    if not report["takeovers"]:
        print("  no criterion declares [takes_over]: nothing can be moved")
    for p in report["problems"]:
        print(f"  PROBLEM   {p}")
    verb = {"moved": "MOVED" if apply else "MOVE", "kept": "KEPT", "dropped": "DROPPED", "changed": "CHANGED",
            "off": "OFF"}
    dropped, hints = 0, {}
    for f in report["formulas"]:
        who = "shared formula (copied by a former profile without its own)" if f["profile"] == SHARED else \
            f"formula of {f['profile']}" + (f" ({f['name']})" if f["name"] else "")
        if not f["items"]:
            print(f"{who}: nothing bound to a retired line")
            continue
        print(f"{who}:")
        for i in f["items"]:
            print(f"  {verb[i['action']]:<8}  {i['text']}")
        if f["lost"] and f["total"]:
            print(f"  -> {f['lost']:g} of {f['total']:g} of this formula's weight ({100 * f['lost'] / f['total']:.0f} %) "
                  "is dropped unless a local criterion takes it over")
        dropped += sum(1 for i in f["items"] if i["action"] == "dropped")
        hints.update({i["hint"]: None for i in f["items"] if i.get("hint")})
    moves = sum(1 for f in report["formulas"] for i in f["items"] if i["action"] == "moved")
    if report["applied"]:
        print(f"written: {moves} value(s) moved; backup {report['backup']}. Members reload the page (a page left "
              "open saves its own copy over this one).")
    elif moves:
        print(f"dry run: {moves} value(s) would be moved; run again with --apply to write (dashboard.db is "
              "copied first). Best with the server stopped.")
    legacy = sorted({LEGACY_OF[i["key"]] for f in report["formulas"] for i in f["items"] if i["key"] in LEGACY_OF})
    if legacy:
        print(f"frozen legacy data: {', '.join(legacy)} computed by the former version stay readable by a local "
              "criterion as listing.legacy, never refreshed (new listings have none)")
    if hints:
        print(f"{dropped} item(s) dropped. To keep one, write a local criterion (docs/CUSTOMIZE.md), check it, make it "
              "active, then run this command again (docs/MIGRATING.md):")
        for h in hints:
            print(f"  {h}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="appart migrate-formulas", description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", help="path of affut.toml")
    ap.add_argument("--apply", action="store_true", help="write (dashboard.db is copied to backup_dir first)")
    ap.add_argument("--json", action="store_true", help="the report as JSON")
    ap.add_argument("--db", help="dashboard.db to read (default: [paths] dashboard_db)")
    ap.add_argument("--criteria-dir", help="folder of the local criteria (default: [paths] criteria_dir)")
    args = ap.parse_args(argv)
    try:
        d = deploy_mod.load(args.config)
    except deploy_mod.ConfigError as e:
        print(f"migrate-formulas: {e}", file=sys.stderr)
        return 1
    db = Path(args.db).expanduser() if args.db else d.path("dashboard_db")
    cdir = Path(args.criteria_dir).expanduser() if args.criteria_dir else d.path("criteria_dir")
    try:
        report = run(db, cdir, d.path("backup_dir"), apply=args.apply)
    except (OSError, sqlite3.Error) as e:
        print(f"migrate-formulas: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print(report, args.apply)
    return 0
