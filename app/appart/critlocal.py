"""Criteria written on the server: discovery, validation, fingerprints and sync of `<criteria_dir>/<slug>/`
(docs/ARCHITECTURE.md §8.4, §8.7, §12.3).

    critlocal.criteria_dir(cfg) -> Path
    critlocal.folders(cfg) -> list                 # discover() after the location check (Refused under var_dir)
    critlocal.discover(criteria_dir) -> list       # the folders, read and validated, no module imported
    critlocal.check(cfg, slug=None, allow_code=False) -> dict   # what `python -m appart criteria check` prints
    critlocal.sync(cfg, enqueue=True) -> dict      # folders -> table local_criteria of dashboard.db
    critlocal.load_module(crit, allow_code=False)  # imports the module; only customcli and critrun pass allow_code

A module is the installer's own code, not a sandbox: it is loaded from disk only, never named by a database row,
never by the web server (which imports neither this module nor critrun). The static checks below (imports, calls,
file permissions) help the review; they are not a barrier.
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import math
import os
import re
import stat
import sys
import tomllib
import types
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("appart.critlocal")

SLUG_RE = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)*$")
SLUG_MAX = 30
PARAMS_MAX = 2048
MODULE_PREFIX = "affut_local_"
ALLOWED_IMPORTS = ("appart.critapi", "re", "math", "statistics", "datetime", "json", "unicodedata", "collections",
                   "itertools", "functools", "typing", "dataclasses")
FORBIDDEN_CALLS = ("eval", "exec", "open", "compile", "__import__")
SCHEMA_FILE = Path(__file__).resolve().parent / "schema" / "criterion.schema.json"
STATE_TEXT = {"new": "new", "changed": "changed", "unchanged": "unchanged", "absent": "absent from disk"}

# the table of dashboard.db written by sync (same DDL as web/dash/schema.py: whoever runs first creates it)
DDL = """
CREATE TABLE IF NOT EXISTS local_criteria (
    id          TEXT PRIMARY KEY,
    slug        TEXT NOT NULL,
    version     TEXT,
    state       TEXT NOT NULL DEFAULT 'active',
    position    INTEGER NOT NULL DEFAULT 0,
    def         TEXT NOT NULL DEFAULT '{}',
    source_hash TEXT,
    error       TEXT,
    synced_at   TEXT NOT NULL,
    removed_at  TEXT
);
"""


class Refused(ValueError):
    """The criteria folder may not be used at all (under var_dir: the web server writes there)."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ location
def _raw_path(cfg, name):
    raw = (getattr(cfg, "raw", None) or {}).get("paths", {}).get(name)
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (Path(getattr(cfg, "base", None) or ".") / p).resolve()


def criteria_dir(cfg) -> Path:
    """[paths] criteria_dir (AFFUT_CRITERIA_DIR), by default `criteria/` next to affut.toml."""
    d = getattr(cfg, "deploy", None)
    if d is not None:
        try:
            return d.path("criteria_dir")
        except (KeyError, AttributeError):
            pass
    return _raw_path(cfg, "criteria_dir") or (Path(getattr(cfg, "base", None) or ".") / "criteria").resolve()


def var_dir(cfg) -> Path:
    d = getattr(cfg, "deploy", None)
    if d is not None:
        try:
            return d.path("var_dir")
        except (KeyError, AttributeError):
            pass
    return _raw_path(cfg, "var_dir") or Path(cfg.db_path).resolve().parent


def _web_dirs(cfg) -> list[Path]:
    """Folders the web server writes: var_dir, and the photo and capture folders wherever they are."""
    out = [var_dir(cfg)]
    raw = getattr(cfg, "raw", None) or {}
    for p in ((raw.get("enrich") or {}).get("photo_dir"), (raw.get("captures") or {}).get("dir")):
        if p:
            q = Path(p).expanduser()
            out.append(q if q.is_absolute() else (Path(getattr(cfg, "base", None) or ".") / q))
    return [p.resolve() for p in out]


def _under(p: Path, root: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def refusal(cfg, cdir: Path | None = None) -> str | None:
    """Why criteria_dir may not be used (§12.3), or None."""
    cdir = Path(cdir or criteria_dir(cfg)).resolve()
    for w in _web_dirs(cfg):
        if _under(cdir, w):
            return f"criteria_dir {cdir} is under {w}, a folder the web server writes: refused"
    return None


def folders(cfg) -> list[dict]:
    """discover(criteria_dir(cfg)) once the location is accepted; raises Refused."""
    cdir = criteria_dir(cfg)
    why = refusal(cfg, cdir)
    if why:
        raise Refused(why)
    return discover(cdir)


# ------------------------------------------------------------------------------------------------ checks
def _err(path: str, message: str) -> dict:
    return {"path": path, "message": message}


def _perm_errors(p: Path, root: Path, label: str) -> list[dict]:
    """§12.3: no file or folder writable by the group or the others, no symbolic link leaving `root`, an
    owner that is the current user or root."""
    out = []
    try:
        if p.is_symlink() and not _under(p, root):
            return [_err(label, f"symbolic link leaving {Path(root).name}/: refused")]
        st = p.stat()
    except OSError as e:
        return [_err(label, f"not readable ({e.strerror or type(e).__name__})")]
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        out.append(_err(label, f"writable by the group or the others (mode {stat.S_IMODE(st.st_mode):o}): "
                               "chmod g-w,o-w"))
    uid = os.getuid() if hasattr(os, "getuid") else st.st_uid
    if st.st_uid not in (uid, 0):
        out.append(_err(label, f"owned by uid {st.st_uid}, neither the current user nor root"))
    return out


def _schema_errors(doc: dict) -> list[dict]:
    import jsonschema
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema)
    out = []
    for e in sorted(v.iter_errors(doc), key=lambda e: [str(x) for x in e.absolute_path]):
        path = "".join(f"[{p}]" if isinstance(p, int) else (f".{p}" if i else str(p))
                       for i, p in enumerate(e.absolute_path))
        msg = e.message[:200]
        if e.validator == "additionalProperties":
            extra = re.findall(r"'([^']+)' was unexpected", e.message)
            if extra:
                path = (path + "." if path else "") + extra[0]
                msg = f"unknown key {extra[0]!r}"
        out.append(_err(path or "(root)", msg))
    return out


def module_errors(source: str, label: str, unsafe: bool = False) -> list[dict]:
    """Compiles, defines evaluate(listing, answers, params); imports only ALLOWED_IMPORTS, uses none of
    FORBIDDEN_CALLS (unless `[value] unsafe = true`)."""
    try:
        tree = ast.parse(source, filename=label)
        compile(tree, label, "exec")
    except SyntaxError as e:
        return [_err(label, f"does not compile: line {e.lineno}: {e.msg}")]
    out = []
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "evaluate"), None)
    if fn is None:
        out.append(_err(label, "no function evaluate(listing, answers, params)"))
    elif len(fn.args.posonlyargs) + len(fn.args.args) != 3 or fn.args.vararg or fn.args.kwonlyargs:
        out.append(_err(label, "evaluate takes exactly three parameters (listing, answers, params)"))
    cons = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "consolidate"), None)
    if cons is not None and len(cons.args.posonlyargs) + len(cons.args.args) != 3:
        out.append(_err(label, "consolidate takes exactly three parameters (results, listings, params)"))
    if unsafe:
        return out
    for n in ast.walk(tree):
        names = []
        if isinstance(n, ast.Import):
            names = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names = ["." * n.level + (n.module or "")]
        for name in names:
            if name not in ALLOWED_IMPORTS:
                out.append(_err(f"{label}:{n.lineno}", f"import {name!r} not allowed (allowed: "
                                                         f"{', '.join(ALLOWED_IMPORTS)}; or [value] unsafe = true)"))
        if isinstance(n, ast.Name) and n.id in FORBIDDEN_CALLS:
            out.append(_err(f"{label}:{n.lineno}", f"{n.id} not allowed (or [value] unsafe = true)"))
        if isinstance(n, ast.Attribute) and n.attr in ("__import__", "__builtins__", "__subclasses__", "__globals__"):
            out.append(_err(f"{label}:{n.lineno}", f"{n.attr} not allowed (or [value] unsafe = true)"))
    return out


def _sub_errors(p: str, errs: list[dict]) -> list[dict]:
    return [_err(f"{p}.{e['path'].split('.', 1)[-1]}", e["message"]) for e in errs]


def _ask_errors(d: dict) -> list[dict]:
    from . import customcrit as cc
    out = []
    asks = d.get("ask") or []
    ids = [a.get("id") for a in asks]
    if len(ids) != len(set(ids)):
        out.append(_err("ask", "two questions with the same id"))
    for i, a in enumerate(asks):
        p = f"ask[{i}]"
        kind = a.get("analyzer")
        ans = a.get("answer") or d.get("answer")
        if kind in ("text", "photos", "plan") and not a.get("question"):
            out.append(_err(f"{p}.question", "a question is required for this analyzer"))
        if kind not in ("photos", "plan") and ("select" in a or "max_photos" in a):
            out.append(_err(f"{p}.select", "select and max_photos are for the photos and plan analyzers"))
        if kind == "field":
            if cc._path_type(a.get("path")) is None:
                out.append(_err(f"{p}.path", "unknown path: see customcrit.FIELD_PATHS (floor, dpe, "
                                             "home.living_m2, dest.<id>.minutes...)"))
            elif ans in ("tri", "scale"):
                spec = {k: a[k] for k in ("path", "op", "value", "zero", "full") if k in a}
                out += _sub_errors(p, cc.spec_errors("field", ans, spec))
        elif "path" in a:
            out.append(_err(f"{p}.path", "path is for the field analyzer"))
        if kind == "poi":
            if a.get("category") not in cc.POI_CATEGORIES:
                out.append(_err(f"{p}.category", f"unknown place category (one of {', '.join(cc.POI_CATEGORIES)})"))
            elif ans in ("tri", "scale"):
                spec = {k: a[k] for k in ("category", "max_walk_min", "full_min", "zero_min") if k in a}
                out += _sub_errors(p, cc.spec_errors("poi", ans, spec))
        if kind == "keyword":
            if not (a.get("any") or a.get("none")):
                out.append(_err(f"{p}.any", "at least one expression in any or none"))
            if ans != "tri":
                out.append(_err(f"{p}.answer", "the keyword analyzer answers tri"))
        if ans == "enum" and kind in ("text", "photos", "plan") and not a.get("choices"):
            out.append(_err(f"{p}.choices", "an enum question lists its choices"))
        for u in a.get("unless_known") or []:
            if u not in ids or u == a.get("id"):
                out.append(_err(f"{p}.unless_known", f"{u!r} is not another question of this criterion"))
    return out


def _coherence_errors(d: dict, has_module: bool) -> list[dict]:
    out = []
    ans = d.get("answer")
    asks = d.get("ask") or []
    if "curve" in d and ans != "number":
        out.append(_err("curve", "[curve] goes with answer = \"number\""))
    if ans == "number" and "curve" in d and d["curve"].get("zero") == d["curve"].get("full"):
        out.append(_err("curve", "zero and full must differ"))
    if "values" in d and ans != "enum":
        out.append(_err("values", "[values] goes with answer = \"enum\""))
    if ans == "enum" and not d.get("values"):
        out.append(_err("values", "an enum criterion lists its [values]"))
    if "unit" in d and ans != "number":
        out.append(_err("unit", "unit goes with answer = \"number\""))
    if d.get("mode") == "like" and ans != "tri":
        out.append(_err("mode", "mode = \"like\" goes with answer = \"tri\""))
    tk = d.get("takes_over") or {}               # read by migrate-formulas (migformulas.py) only
    if "line" in tk and d.get("mode", "weight") != "weight":
        out.append(_err("takes_over.line", "a criterion taking over a line of the formula has mode = \"weight\""))
    if "like" in tk and d.get("mode") != "like":
        out.append(_err("takes_over.like", "a criterion taking over a like has mode = \"like\""))
    if "cut" in tk and d.get("cut") is not True:
        out.append(_err("takes_over.cut", "a criterion taking over a cut has cut = true"))
    if len(json.dumps(d.get("params") or {}, ensure_ascii=False).encode()) > PARAMS_MAX:
        out.append(_err("params", f"[params] is {PARAMS_MAX} bytes at most"))
    if not has_module:
        if len(asks) != 1:
            out.append(_err("ask", "without [value] module, exactly one [[ask]] question gives the value"))
        elif (asks[0].get("answer") or ans) != ans:
            out.append(_err("ask[0].answer", "without a module, the question answers the criterion's type"))
        elif ans == "enum" and asks[0].get("choices") and d.get("values") \
                and set(asks[0]["choices"]) != set(d["values"]):
            out.append(_err("ask[0].choices", "the choices are the keys of [values]"))
        if d.get("params"):
            out.append(_err("params", "[params] is passed to a module: none here"))
    return out


def fingerprint(d: dict, module_source: bytes | None) -> str:
    """sha256([API_VERSION, answer, every ask_fp, params, sha256 of the module])[:16] (§8.8): the label, the
    description, the weight, the curve or the values never change it (no computation)."""
    from . import critapi
    from .analyzers import ask_fp
    ans = d.get("answer") or "tri"
    parts = [critapi.API_VERSION, ans, [ask_fp(a, ans) for a in d.get("ask") or []], d.get("params") or {},
             hashlib.sha256(module_source).hexdigest() if module_source is not None else None]
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def read_folder(folder: Path, root: Path) -> dict:
    """One criterion folder, validated, no module imported: {id, slug, path, def, version, errors, module_path,
    module_hash, source_hash, cases_path, state}. `version` None when it has errors."""
    slug = folder.name
    out = {"id": f"x_{slug}", "slug": slug, "path": str(folder), "def": {}, "version": None, "errors": [],
           "module_path": None, "module_hash": None, "source_hash": None, "cases_path": None, "state": "active",
           "warnings": []}
    errs = out["errors"]
    if not SLUG_RE.match(slug) or len(slug) > SLUG_MAX:
        errs.append(_err(slug, f"folder name: {SLUG_RE.pattern}, {SLUG_MAX} characters at most"))
        return out
    errs += _perm_errors(folder, root, f"{slug}/")
    for p in sorted(folder.rglob("*")):
        if "__pycache__" in p.parts:
            continue
        errs += _perm_errors(p, folder, f"{slug}/{p.relative_to(folder)}")
    toml_path = folder / "criterion.toml"
    if not toml_path.is_file():
        errs.append(_err(f"{slug}/criterion.toml", "missing"))
        return out
    try:
        raw_toml = toml_path.read_bytes()
        d = tomllib.loads(raw_toml.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        errs.append(_err(f"{slug}/criterion.toml", f"not readable: {str(e)[:200]}"))
        return out
    out["def"] = d
    out["state"] = d.get("state") if d.get("state") in ("active", "off") else "active"
    where = f"{slug}/criterion.toml: "
    errs += [_err(where + e["path"], e["message"]) for e in _schema_errors(d)]
    if errs:
        return out
    if "answers" in (d.get("takes_over") or {}):      # accepted so that an existing file stays valid; never read
        out["warnings"].append(_err(where + "takes_over.answers", "deprecated and ignored: remove it"))
    errs += [_err(where + e["path"], e["message"]) for e in _ask_errors(d)]
    module = (d.get("value") or {}).get("module")
    errs += [_err(where + e["path"], e["message"]) for e in _coherence_errors(d, bool(module))]
    source = None
    if module:
        mp = folder / module
        label = f"{slug}/{module}"
        if not _under(mp, root):
            errs.append(_err(where + "value.module", "the module must be under criteria_dir"))
        elif not mp.is_file():
            errs.append(_err(where + "value.module", f"{module}: no such file"))
        else:
            if not _under(mp, folder):                                  # a module shared by several folders
                errs += _perm_errors(mp, root, label)
            try:
                source = mp.read_bytes()
                errs += module_errors(source.decode("utf-8"), label, bool(d["value"].get("unsafe")))
            except (OSError, UnicodeDecodeError) as e:
                errs.append(_err(label, f"not readable: {str(e)[:200]}"))
            out["module_path"] = str(mp.resolve())
            out["module_hash"] = hashlib.sha256(source or b"").hexdigest()
    cases = folder / "cases.toml"
    h = hashlib.sha256(raw_toml)
    if source is not None:
        h.update(source)
    if cases.is_file():
        out["cases_path"] = str(cases)
        try:
            h.update(cases.read_bytes())
        except OSError:
            pass
    out["source_hash"] = h.hexdigest()[:16]
    if not errs:
        out["version"] = fingerprint(d, source)
    return out


def discover(cdir) -> list[dict]:
    """The criterion folders of `cdir` by slug (read_folder each), no module imported; [] when it does not exist.
    Folders starting with `_` or `.` are not criteria (shared modules, drafts)."""
    root = Path(cdir)
    if not root.is_dir():
        return []
    root_errs = _perm_errors(root, root.parent, str(root))
    out = []
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith(("_", ".")):
            continue
        f = read_folder(p, root.resolve())
        f["errors"] = root_errs + f["errors"]
        if f["errors"]:
            f["version"] = None
        out.append(f)
    return out


# ------------------------------------------------------------------------------------------------ dashboard.db
def _dash(cfg):
    from . import jobs
    conn = jobs.connect(jobs.dash_path(cfg))
    conn.executescript(DDL)
    return conn


def _page_rows(conn) -> list:
    try:
        return list(conn.execute("SELECT id, method, state, archived_at FROM custom_criteria"))
    except Exception:  # noqa: BLE001 - no page criterion yet
        return []


def _limits(cfg, fs: list[dict], conn) -> None:
    """§8.4: no collision with a page criterion; [criteria] max_model and max_total over the active criteria
    (page ones first, then the folders by slug): the folders beyond get an error."""
    from . import customcrit as cc
    from .analyzers import MODEL_ANALYZERS
    c = cc.conf(cfg)
    max_model, max_total = int(c.get("max_model", 8)), int(c.get("max_total", 30))
    pages = _page_rows(conn) if conn is not None else []
    ids = {r[0] for r in pages}
    active = [r for r in pages if r[2] == "active" and r[3] is None]
    total, model = len(active), sum(1 for r in active if r[1] == "model")
    for f in fs:
        if f["id"] in ids:
            f["errors"].append(_err(f["slug"], f"{f['id']} is already the id of a criterion created on the page"))
        if f["errors"] or f["state"] != "active":
            continue
        asks_model = any(a.get("analyzer") in MODEL_ANALYZERS and not a.get("optional")
                         for a in f["def"].get("ask") or [])
        if total + 1 > max_total:
            f["errors"].append(_err(f["slug"], f"more than max_total = {max_total} active criteria"))
        elif asks_model and model + 1 > max_model:
            f["errors"].append(_err(f["slug"], f"more than max_model = {max_model} active criteria asking a model"))
        else:
            total += 1
            model += asks_model
    for f in fs:
        if f["errors"]:
            f["version"] = None


def _stored(conn) -> dict:
    try:
        return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM local_criteria")}
    except Exception:  # noqa: BLE001
        return {}


def _state_of(f: dict, old: dict | None) -> str:
    if old is None or old.get("removed_at"):
        return "new"
    same = old.get("source_hash") == f["source_hash"] and (old.get("version") or None) == f["version"]
    return "unchanged" if same else "changed"


def sync(cfg, enqueue: bool = True) -> dict:
    """Folders -> local_criteria of dashboard.db (§8.4): one row per folder (`def` the validated criterion.toml as
    JSON, never the code; `version` None and `error` set when invalid), `removed_at` for a folder gone. Idempotent:
    an unchanged folder rewrites nothing. A new or changed active criterion gets a job criteria-eval (`enqueue`).
    Returns {"new", "changed", "unchanged", "removed", "errors": {id: message}, "jobs", "refused"}."""
    from . import jobs as jobs_mod
    out = {"new": [], "changed": [], "unchanged": [], "removed": [], "errors": {}, "jobs": [], "refused": None}
    why = refusal(cfg)
    if why:
        log.warning(why)
        out["refused"] = why
        return out
    fs = discover(criteria_dir(cfg))
    conn = _dash(cfg)
    try:
        _limits(cfg, fs, conn)
        old = _stored(conn)
        now = _now()
        seen = set()
        for pos, f in enumerate(fs):
            seen.add(f["id"])
            o = old.get(f["id"])
            state = _state_of(f, o)
            err = f["errors"][0]["path"] + ": " + f["errors"][0]["message"] if f["errors"] else None
            if err:
                out["errors"][f["id"]] = err
            row = (f["id"], f["slug"], f["version"], f["state"], pos,
                   json.dumps(f["def"], ensure_ascii=False, sort_keys=True), f["source_hash"], err)
            if o is not None and not o.get("removed_at") and (
                    o["slug"], o["version"], o["state"], o["position"], o["def"], o["source_hash"], o["error"]) \
                    == row[1:]:
                out["unchanged"].append(f["id"])
                continue
            conn.execute("INSERT OR REPLACE INTO local_criteria(id, slug, version, state, position, def, source_hash, "
                         "error, synced_at, removed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)", (*row, now))
            out["new" if state == "new" else "changed"].append(f["id"])
            fresh = o is None or o.get("removed_at") or o.get("version") != f["version"] or o.get("state") != "active"
            if enqueue and f["version"] and f["state"] == "active" and fresh:
                jid = jobs_mod.enqueue(conn, "criteria-eval", {"criterion_id": f["id"]}, "sync")
                out["jobs"].append({"id": jid, "kind": "criteria-eval", "criterion_id": f["id"]})
        for cid, o in old.items():
            if cid not in seen and not o.get("removed_at"):
                conn.execute("UPDATE local_criteria SET removed_at = ? WHERE id = ?", (now, cid))
                out["removed"].append(cid)
        conn.commit()
    finally:
        conn.close()
    return out


# ------------------------------------------------------------------------------------------------ module
def load_module(crit: dict, allow_code: bool = False) -> types.ModuleType:
    """Imports the module of a folder read by discover(), as `affut_local_<slug>`. Only customcli and critrun pass
    allow_code=True; the file is read again and must be the one fingerprinted."""
    if not allow_code:
        raise PermissionError("local criterion code is loaded only by the command line and the job runner")
    path = crit.get("module_path")
    if not path or crit.get("errors"):
        raise ValueError(f"{crit.get('id')}: no valid module")
    source = Path(path).read_bytes()
    if hashlib.sha256(source).hexdigest() != crit.get("module_hash"):
        raise ValueError(f"{crit.get('id')}: the module changed since it was checked")
    name = MODULE_PREFIX + crit["slug"]
    mod = types.ModuleType(name)
    mod.__file__ = path
    sys.modules[name] = mod                     # dataclasses and typing look the module up by name
    try:
        exec(compile(source, path, "exec"), mod.__dict__)  # noqa: S102 - the installer's own code (§12.3)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    if not callable(getattr(mod, "evaluate", None)):
        raise ValueError(f"{crit['id']}: no function evaluate")
    return mod


# ------------------------------------------------------------------------------------------------ cases
def _case_listing(case: dict):
    """(listing row for the analyzers without model, critapi.Listing) of a case's `listing` table: fields, title,
    description, home (the sheet's home block), sheet, features, facts, dest, photos (kinds), plan, deal."""
    from . import critapi
    spec = case.get("listing") or {}
    fields = dict(spec.get("fields") or {})
    sheet = dict(spec.get("sheet") or {})
    if spec.get("home"):
        sheet["home"] = spec["home"]
    row = {"id": 0, "source": "case", "source_id": "0", "title": spec.get("title") or "",
           "description": spec.get("description") or "", **fields,
           "_sheet": sheet or None, "_features": spec.get("features") or {}, "_enrich_hash": "case"}
    view = critapi.Listing(id=0, key="case:0", deal=spec.get("deal") or "rent", title=row["title"],
                           description=row["description"], fields=critapi.frozen(fields),
                           facts=critapi.frozen(spec.get("facts") or {}),
                           features=critapi.frozen(spec.get("features") or {}),
                           dest=critapi.frozen(spec.get("dest") or {}),
                           sheet=critapi.frozen(sheet) if sheet else None,
                           photos=tuple(critapi.Photo(i + 1, k, True) for i, k in enumerate(spec.get("photos") or [])),
                           plan=critapi.frozen(spec["plan"]) if spec.get("plan") else None)
    return row, view


def _given_answer(given):
    from . import critapi
    if given is None:
        return None
    if not given.get("known", "value" in given):
        reason = given.get("reason") or "unknown"
        return critapi.Answer(False, None, 0.0, str(given.get("evidence") or ""),
                              reason if reason in critapi.REASONS else "unknown")
    return critapi.Answer(True, given.get("value"), float(given.get("confidence", 0.9)),
                          str(given.get("evidence") or ""), None)


class _CaseCtx:
    """The context of a case: destinations from the case, no place grid (a poi question is given in `answers`)."""

    def __init__(self, dest):
        self._d = dest or {}

    def dest(self, dest_id):
        return {0: self._d[dest_id]} if dest_id in self._d else {}

    def context(self):
        return None


def _value_of(answer: str, res):
    """A case's comparable value: "yes"/"no" (tri), the score (scale), the number, the choice; "unknown"."""
    if res is None or res.value is None:
        return "unknown"
    if answer == "tri":
        return "yes" if res.value else "no"
    return res.value


def _matches(answer: str, got, expect) -> bool:
    if answer == "scale" and expect in ("yes", "no") and isinstance(got, (int, float)):
        return expect == ("yes" if got >= 0.5 else "no")
    if isinstance(expect, (int, float)) and not isinstance(expect, bool) and isinstance(got, (int, float)) \
            and not isinstance(got, bool):
        return math.isclose(float(got), float(expect), rel_tol=1e-6, abs_tol=0.005)
    return got == expect


def run_case(f: dict, case: dict, module=None, conn=None, cfg=None) -> dict:
    """One case of cases.toml, without any call: the answers the case gives, the field and keyword analyzers computed
    on the case's listing; `listing_key`: the listing read from appart.db with its cached answers. {name, ok, got,
    expect, error}."""
    from types import MappingProxyType

    from . import analyzers as an, critapi, critrun
    d = f["def"]
    ans_type = d.get("answer") or "tri"
    out = {"name": str(case.get("name") or "?"), "ok": False, "got": None, "expect": case.get("expect"),
           "error": None}
    given = case.get("answers") or {}
    if case.get("listing_key"):
        if conn is None:
            out["error"] = "listing_key needs the database"
            return out
        from . import customcrit as cc
        ids = cc.ids_of_keys(conn, [case["listing_key"]])
        if not ids:
            out["error"] = f"listing {case['listing_key']} not in the database"
            return out
        row = cc.load_listings(conn, ids=ids)[0]
        view = critrun.to_listing(row, an.gallery(cfg, conn, row) if cfg is not None else [])
        ctx = cc.Ctx(conn, cfg)
        cache = an.stored(conn, [an.ask_fp(a, ans_type) for a in d.get("ask") or []])
    else:
        row, view = _case_listing(case)
        ctx = _CaseCtx((case.get("listing") or {}).get("dest"))
        cache = {}
    answers = {}
    for a in d.get("ask") or []:
        kind = a.get("answer") or ans_type
        x = _given_answer(given.get(a["id"]))
        if x is None and a["analyzer"] in ("field", "keyword"):
            x = an.as_answer(an.plain(dict(a, answer=kind), row, ctx), kind)
        if x is None:
            r = cache.get((row["id"], an.ask_fp(a, ans_type)))
            x = an.as_answer(r, kind) if r is not None else critapi.Answer(False, None, 0.0, "", "unknown")
        answers[a["id"]] = x
    try:
        if module is None:
            x = answers.get(d["ask"][0]["id"]) if d.get("ask") else None
            res = None if x is None or not x.known else critapi.Result(x.value, x.confidence, x.evidence)
        else:
            res = module.evaluate(view, MappingProxyType(answers), critapi.frozen(d.get("params") or {}))
            if critrun.check_result(ans_type, d.get("values") or {}, res)["status"] != "ok":
                out["error"] = "bad_result: the module returned " + repr(res)[:120]
                return out
    except Exception as e:  # noqa: BLE001 - a case reports the module's error
        out["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        return out
    out["got"] = _value_of(ans_type, res)
    out["ok"] = _matches(ans_type, out["got"], out["expect"])
    return out


def read_cases(f: dict) -> tuple[list[dict], dict | None]:
    """([[case]] tables of cases.toml, error or None)."""
    if not f.get("cases_path"):
        return [], None
    label = f"{f['slug']}/cases.toml"
    try:
        doc = tomllib.loads(Path(f["cases_path"]).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return [], _err(label, f"not readable: {str(e)[:200]}")
    cases = doc.get("case") or []
    if any(k != "case" for k in doc) or not isinstance(cases, list) or not all(isinstance(c, dict) for c in cases):
        return [], _err(label, "only [[case]] tables are expected")
    for i, c in enumerate(cases):
        extra = set(c) - {"name", "listing", "listing_key", "answers", "expect"}
        if extra or "expect" not in c:
            return [], _err(f"{label}: case[{i}]", "keys: name, listing | listing_key, answers, expect")
    return cases, None


# ------------------------------------------------------------------------------------------------ check
def cost(cfg, f: dict) -> dict | None:
    """Model calls a first evaluation would need: {"text": calls, "photos": calls, "listings": enriched listings};
    None when the database cannot be read. Answers already cached are not counted."""
    from . import customcrit as cc
    from .analyzers import MODEL_ANALYZERS, ask_fp
    asks = [a for a in f["def"].get("ask") or [] if a.get("analyzer") in MODEL_ANALYZERS]
    if not asks:
        return {"text": 0, "photos": 0, "listings": 0}
    if not Path(cfg.db_path).is_file():
        return None
    from . import analyzers as an, critrun
    from .db import connect_readonly
    try:
        conn = connect_readonly(cfg.db_path)
    except Exception:  # noqa: BLE001
        return None
    try:
        ls = [l for l in cc.load_listings(conn) if l.get("_sheet") is not None]
        inside = critrun.cut_ids(conn, cfg)
        ans = f["def"].get("answer") or "tri"
        fps = {a["id"]: ask_fp(a, ans) for a in asks}
        have = an.stored(conn, fps.values())
        text = photos = 0
        for l in ls:
            todo = [a for a in asks
                    if (have.get((l["id"], fps[a["id"]])) or {}).get("input_hash") != l.get("_enrich_hash")]
            if any(a["analyzer"] == "text" for a in todo):
                text += 1
            if l["id"] in inside:
                photos += len({a.get("select") or a["analyzer"] for a in todo if a["analyzer"] != "text"})
        size = max(1, int(cc.conf(cfg).get("batch_size", 5)))
        return {"text": math.ceil(text / size), "photos": photos, "listings": len(ls)}
    except Exception:  # noqa: BLE001 - an older database: no estimate
        return None
    finally:
        conn.close()


def _absent(cid, slug, path, errors=()) -> dict:
    return {"id": cid, "slug": slug, "path": str(path), "state": "absent", "version": None, "errors": list(errors),
            "cases": [], "cost": None, "active": False, "label": None}


def check(cfg, slug: str | None = None, allow_code: bool = False) -> dict:
    """`criteria check` (§8.7), nothing modified, no call: {"criteria_dir", "refused", "criteria": [{id, slug,
    path, state (new | changed | unchanged | absent), version, errors [{path, message}], cases, cost, active,
    label}], "ok"}. The cases of a module are replayed only with allow_code (the command line)."""
    from . import jobs
    from .db import connect_readonly
    cdir = criteria_dir(cfg)
    out = {"criteria_dir": str(cdir), "refused": refusal(cfg, cdir), "criteria": [], "ok": False}
    if out["refused"]:
        return out
    fs = discover(cdir)
    dconn = None
    try:
        p = jobs.dash_path(cfg)
        dconn = connect_readonly(p) if p.is_file() else None
        _limits(cfg, fs, dconn)
        old = _stored(dconn) if dconn is not None else {}
    finally:
        if dconn is not None:
            dconn.close()
    try:
        conn = connect_readonly(cfg.db_path) if Path(cfg.db_path).is_file() else None
    except Exception:  # noqa: BLE001
        conn = None
    try:
        for f in fs:
            if slug is not None and f["slug"] != slug:
                continue
            item = {"id": f["id"], "slug": f["slug"], "path": f["path"], "state": _state_of(f, old.get(f["id"])),
                    "version": f["version"], "errors": list(f["errors"]), "cases": [], "cost": None,
                    "warnings": list(f.get("warnings") or []),
                    "active": f["state"] == "active", "label": f["def"].get("label")}
            out["criteria"].append(item)
            if f["errors"]:
                continue
            cases, err = read_cases(f)
            if err:
                item["errors"].append(err)
                continue
            module = None
            if f["module_path"] and cases:
                if not allow_code:
                    item["cases"] = [{"name": c.get("name"), "ok": None, "skipped": "module not loaded"}
                                     for c in cases]
                    cases = []
                else:
                    try:
                        module = load_module(f, allow_code=True)
                    except Exception as e:  # noqa: BLE001
                        item["errors"].append(_err(f"{f['slug']}/{f['def']['value']['module']}",
                                                   f"import failed: {type(e).__name__}: {str(e)[:200]}"))
                        continue
            for c in cases:
                r = run_case(f, c, module, conn, cfg)
                item["cases"].append(r)
                if not r["ok"]:
                    item["errors"].append(_err(f"{f['slug']}/cases.toml: {r['name']}",
                                               r["error"] or f"expected {r['expect']!r}, got {r['got']!r}"))
            item["cost"] = cost(cfg, f)
        names = {f["id"] for f in fs}
        if slug is None:
            out["criteria"] += [_absent(cid, o.get("slug"), cdir / (o.get("slug") or ""))
                                for cid, o in old.items() if not o.get("removed_at") and cid not in names]
        elif not out["criteria"]:
            out["criteria"].append(_absent(f"x_{slug}", slug, cdir / slug, [_err(slug, f"no folder {cdir / slug}")]))
    finally:
        if conn is not None:
            conn.close()
    out["ok"] = all(not c["errors"] for c in out["criteria"])
    return out
