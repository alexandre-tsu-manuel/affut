"""The region: its description (preset regions/<id>/region.toml or [region.custom] of affut.toml), its validation,
and the data pipeline that builds the reference files from it (docs/ARCHITECTURE.md §6.6).

    region.load(d)                 # the region dict, paths resolved
    region.validate(region_dict)   # [{"path", "message"}], empty when valid
    region.build(cfg, steps=None)  # runs the steps in order: osm graph gtfs stations lines context scope transit

Each step is a subprocess of a script of data/build or routing (their own interpreter when it exists), except gtfs
(standard library, here) and transit (appart.features.journeys). Outputs go to the deploy's data_dir and
routing_dir. Network: osm (OpenStreetMap extract), gtfs (the [[gtfs]] urls, skipped when the files are on disk,
file:// and local paths copied), context (French bulk public files, pack fr only), scope (commune contours of the
French departments missing on disk).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import deploy as deploy_mod

log = logging.getLogger(__name__)

STEPS = ("osm", "graph", "gtfs", "stations", "lines", "context", "scope", "transit")
LINE_LABELS = ("idfm", "generic")
GTFS_FILES = ("stops.txt", "routes.txt", "trips.txt", "stop_times.txt")
STEP_TIMEOUT = 6 * 3600

_DEPT = {"type": "string", "pattern": "^[0-9A-Za-z]{1,3}$"}
SCHEMA = {
    "type": "object",
    "required": ["id", "label", "country", "departments", "gtfs"],
    "properties": {
        "id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]*$"},
        "label": {"type": "string", "minLength": 1},
        "country": {"type": "string", "pattern": "^[A-Z]{2}$"},
        "timezone": {"type": "string"},
        "packs": {"type": "array", "items": {"type": "string"}},
        "departments": {"type": "array", "items": _DEPT, "minItems": 1},
        "osm": {"type": "object", "properties": {"extract_url": {"type": "string", "minLength": 1}}},
        "gtfs": {"type": "array", "items": {
            "type": "object", "required": ["id", "url"],
            "properties": {"id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]*$"},
                           "url": {"type": "string", "minLength": 1},
                           "id_prefix": {"type": "string"},
                           "line_labels": {"type": "string", "enum": list(LINE_LABELS)},
                           "dir": {"type": "string"}}}},
        "journeys": {"type": "object", "properties": {"service_date": {"type": "string"},
                                                      "gtfs_dir": {"type": "string"}}},
        "map": {"type": "object", "properties": {
            "center": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            "zoom": {"type": "number"},
            "emphasis_lines": {"type": "array", "items": {"type": "string"}}}},
        "hubs": {"type": "object", "additionalProperties": {
            "type": "object", "required": ["stations"],
            "properties": {"stations": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                           "keys": {"type": "array", "items": {"type": "string"}},
                           "key_station": {"type": "object", "additionalProperties": {"type": "string"}},
                           "weight": {"type": "number"}}}},
        "hubs_walk": {"type": "object", "additionalProperties": {"type": "number"}},
        "hubs_fallback": {"type": "object", "additionalProperties": {"type": "number"}},
        "features": {"type": "object"},
        "sources": {"type": "object"},
        "routing": {"type": "object", "properties": {"rush_file": {"type": "string"}}},
    },
}


# ------------------------------------------------------------------------------------------------ description
def load(d: deploy_mod.Deploy | None = None) -> dict:
    """The region of the deploy (deploy.Deploy.region()), relative paths made absolute: against regions/<id>/ for a
    preset, against the directory of affut.toml for `custom`. [[gtfs]] url stays as written unless it is a relative
    local path."""
    d = d or deploy_mod.get()
    reg = d.region()
    preset = d.raw["region"]["preset"]
    base = d.base_dir if preset == "custom" else deploy_mod.REGIONS_DIR / preset
    out = copy.deepcopy(reg)
    rf = (out.get("routing") or {}).get("rush_file")
    if rf:
        out["routing"]["rush_file"] = str(_abs(rf, base))
    for g in out.get("gtfs") or []:
        url = str(g.get("url", ""))
        if url and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
            g["url"] = str(_abs(url, base))
    return out


def _abs(p, base: Path) -> Path:
    p = Path(p).expanduser()
    return p if p.is_absolute() else (Path(base) / p).resolve()


def validate(region: dict) -> list[dict]:
    """Errors of a region description, [{"path", "message"}] (deploy.schema_errors format); empty when valid."""
    if not isinstance(region, dict):
        return [deploy_mod._err([], "la région doit être une table")]
    errors = list(deploy_mod.schema_errors(region, SCHEMA))
    seen = set()
    for i, g in enumerate(region.get("gtfs") or []):
        if isinstance(g, dict) and g.get("id") in seen:
            errors.append(deploy_mod._err(["gtfs", i, "id"], f"identifiant en double : {g['id']}"))
        if isinstance(g, dict):
            seen.add(g.get("id"))
    sd = (region.get("journeys") or {}).get("service_date")
    if sd is not None and not (sd == "auto" or re.fullmatch(r"\d{8}", str(sd))):
        errors.append(deploy_mod._err(["journeys", "service_date"], "« auto » ou une date AAAAMMJJ attendue"))
    center = (region.get("map") or {}).get("center")
    if isinstance(center, list) and len(center) == 2 and all(isinstance(v, (int, float)) for v in center):
        lon, lat = center
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            errors.append(deploy_mod._err(["map", "center"], "[longitude, latitude] hors limites"))
    hubs = region.get("hubs") or {}
    if isinstance(hubs, dict):
        for name, h in hubs.items():
            if isinstance(h, dict):
                for key, st in (h.get("key_station") or {}).items():
                    if st not in (h.get("stations") or []):
                        errors.append(deploy_mod._err(["hubs", name, "key_station", key],
                                                      f"gare absente de stations : {st}"))
        for k in list(region.get("hubs_fallback") or {}):
            a, _, b = str(k).partition(">")
            if not b or a not in hubs or b not in hubs:
                errors.append(deploy_mod._err(["hubs_fallback", k], "clé « pôle>pôle » attendue, pôles de [hubs]"))
    uniq = {(e["path"], e["message"]): e for e in errors}
    return sorted(uniq.values(), key=lambda e: (e["path"], e["message"]))


# ------------------------------------------------------------------------------------------------ helpers
def anchor(cfg) -> dict:
    """The point the search zone is drawn around: the household's zone anchor, else cfg.workplace.
    {"id", "lat", "lon", "mode"}."""
    h = getattr(cfg, "household", None)
    a = h.zone_anchor() if h is not None else None
    if a is not None and a.get("lat") is not None and a.get("lon") is not None:
        return {"id": a.get("id"), "lat": float(a["lat"]), "lon": float(a["lon"]), "mode": a.get("mode", "drive")}
    w = cfg.workplace
    return {"id": None, "lat": float(w["lat"]), "lon": float(w["lon"]), "mode": "drive"}


def zone_minutes(cfg) -> int | float:
    h = getattr(cfg, "household", None)
    zone = (h.settings["search"].get("zone") or {}) if h is not None else {}
    m = zone.get("minutes") or 45
    return int(m) if float(m).is_integer() else float(m)


def rush_file(cfg, region: dict | None = None) -> str | None:
    """[advanced.routing] rush_file (cfg.raw routing.rush_file), else the region's [routing] rush_file, else None
    (drive.py then uses the published rush.toml)."""
    v = (cfg.raw.get("routing") or {}).get("rush_file")
    if v:
        return str(v)
    region = region if region is not None else load(_deploy(cfg))
    return (region.get("routing") or {}).get("rush_file") or None


def service_date(region: dict, gtfs_dir: Path | None = None) -> str | None:
    """[journeys] service_date as YYYYMMDD: a date as written; `auto` resolved on the GTFS of gtfs_dir (the first
    source by default) when it is on disk, else None."""
    sd = str((region.get("journeys") or {}).get("service_date", "auto"))
    if sd != "auto":
        return sd
    if gtfs_dir is None or not (Path(gtfs_dir) / "trips.txt").is_file():
        return None
    sys.path.insert(0, str(deploy_mod.REPO_ROOT / "data" / "build"))
    try:
        import common
    finally:
        sys.path.pop(0)
    return common.auto_service_date(Path(gtfs_dir))


def gtfs_dirs(region: dict, data_dir: Path) -> list[dict]:
    """[[gtfs]] with defaults: id_prefix "", line_labels "generic", dir <data_dir>/raw/gtfs/<id>."""
    out = []
    for g in region.get("gtfs") or []:
        g = dict(g)
        g.setdefault("id_prefix", "")
        g.setdefault("line_labels", "generic")
        g["dir"] = str(_abs(g["dir"], data_dir) if g.get("dir") else Path(data_dir) / "raw" / "gtfs" / g["id"])
        out.append(g)
    return out


def _deploy(cfg) -> deploy_mod.Deploy:
    return getattr(cfg, "deploy", None) or deploy_mod.get()


def _routing_python(cfg) -> str:
    p = (cfg.raw.get("routing") or {}).get("python")
    if p:
        p = Path(p) if Path(p).is_absolute() else Path(cfg.base) / p
        if p.exists():
            return str(p)
    return sys.executable


def _data_python() -> str:
    p = deploy_mod.REPO_ROOT / "data" / "build" / ".venv" / "bin" / "python"
    return str(p) if p.exists() else sys.executable


def _run(cmd: list, env: dict, cwd: Path) -> str:
    log.info("region build: %s", " ".join(str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env, capture_output=True, text=True,
                       timeout=STEP_TIMEOUT)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-15:]
        raise RuntimeError(f"{Path(str(cmd[1])).name} failed (exit {r.returncode}): " + " | ".join(tail))
    lines = (r.stdout or "").strip().splitlines()
    return lines[-1] if lines else ""


def _is_local(url: str) -> Path | None:
    u = urllib.parse.urlparse(url)
    if u.scheme == "file":
        return Path(urllib.request.url2pathname(u.path))
    if not u.scheme or len(u.scheme) == 1:
        return Path(url)
    return None


def fetch_gtfs(feed: dict, data_dir: Path, force: bool = False) -> str:
    """One [[gtfs]] source into feed["dir"] (unpacked). Skipped when the files are already there (unless `force`).
    url: http(s) (downloaded to <data_dir>/raw/gtfs/<id>.zip), file:// or a local path (a .zip, or a directory of
    .txt files)."""
    dest = Path(feed["dir"])
    if not force and all((dest / f).is_file() for f in GTFS_FILES):
        return f"{feed['id']}: on disk"
    url = str(feed["url"])
    src = _is_local(url)
    if src is not None and src.is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        for f in src.glob("*.txt"):
            shutil.copyfile(f, dest / f.name)
        return f"{feed['id']}: copied from a directory"
    zpath = Path(data_dir) / "raw" / "gtfs" / f"{feed['id']}.zip"
    zpath.parent.mkdir(parents=True, exist_ok=True)
    tmp = zpath.with_name(zpath.name + ".part")
    if src is not None:
        shutil.copyfile(src, tmp)
        how = "copied"
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "open-data-client"})
        with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        how = "downloaded"
    tmp.replace(zpath)
    new = dest.with_name(dest.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            name = Path(m.filename).name                     # flat: no path from the archive is trusted
            if m.is_dir() or not name.endswith(".txt"):
                continue
            new.mkdir(parents=True, exist_ok=True)
            with z.open(m) as s, open(new / name, "wb") as t:
                shutil.copyfileobj(s, t, 1 << 20)
    missing = [f for f in GTFS_FILES if not (new / f).is_file()]
    if missing:
        shutil.rmtree(new, ignore_errors=True)
        raise RuntimeError(f"{feed['id']}: not a GTFS (missing {', '.join(missing)})")
    old = dest.with_name(dest.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        dest.rename(old)
    new.rename(dest)
    shutil.rmtree(old, ignore_errors=True)
    return f"{feed['id']}: {how}"


# ------------------------------------------------------------------------------------------------ pipeline
class _Ctx:
    def __init__(self, cfg, tmp: Path):
        self.cfg = cfg
        self.d = _deploy(cfg)
        self.region = load(self.d)
        self.data_dir = Path(self.d.path("data_dir"))
        self.routing_dir = Path(self.d.path("routing_dir"))
        self.repo = deploy_mod.REPO_ROOT
        self.feeds = gtfs_dirs(self.region, self.data_dir)
        doc = dict(self.region, gtfs=self.feeds)
        self.region_file = tmp / "region.json"
        self.region_file.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        self.env = dict(os.environ, AFFUT_ROUTING_DIR=str(self.routing_dir), PYTHONIOENCODING="utf-8")

    def routing(self, script: str, *args) -> str:
        return _run([_routing_python(self.cfg), "-I", self.repo / "routing" / script, *args], self.env,
                    self.repo / "routing")

    def data(self, script: str, *args, python: str | None = None) -> str:
        return _run([python or _data_python(), "-I", self.repo / "data" / "build" / script, *args], self.env,
                    self.repo / "data" / "build")


def _step_osm(c: _Ctx) -> str:
    url = (c.region.get("osm") or {}).get("extract_url")
    if not url:
        raise RuntimeError("the region has no [osm] extract_url")
    return c.routing("build_graph.py", "--url", url, "--routing-dir", c.routing_dir, "--download", "--no-build")


def _step_graph(c: _Ctx) -> str:
    url = (c.region.get("osm") or {}).get("extract_url")
    if not url:
        raise RuntimeError("the region has no [osm] extract_url")
    return c.routing("build_graph.py", "--url", url, "--routing-dir", c.routing_dir)


def _step_gtfs(c: _Ctx) -> str:
    return "; ".join(fetch_gtfs(f, c.data_dir) for f in c.feeds)


def _step_stations(c: _Ctx) -> str:
    a = anchor(c.cfg)
    args = ["--data-dir", c.data_dir, "--region", c.region_file, "--center", f"{a['lat']:.6f},{a['lon']:.6f}",
            "--routing-dir", c.routing_dir, "--zone-minutes", str(int(round(zone_minutes(c.cfg))))]
    sd = (c.region.get("journeys") or {}).get("service_date")
    if sd and sd != "auto":
        args += ["--service-date", str(sd)]
    return c.data("build.py", *args, python=sys.executable)


def _step_lines(c: _Ctx) -> str:
    idfm = any(f["line_labels"] == "idfm" for f in c.feeds)
    # the idfm course file needs shapely (data/build venv); the generic path is standard library only
    return c.data("build_lines.py", "--data-dir", c.data_dir, "--region", c.region_file,
                  python=None if idfm else sys.executable)


def _step_context(c: _Ctx) -> str:
    if not c.d.pack_enabled("fr") or c.region.get("country", "FR") != "FR":
        return "skipped: French public datasets (pack fr) not enabled for this region"
    return c.data("build_context.py", "all", "--data-dir", c.data_dir, "--region", c.region_file,
                  "--osm-dir", c.routing_dir / "osm", "--scope-file", c.data_dir / "communes_scope.json")


def _step_scope(c: _Ctx) -> str:
    a = anchor(c.cfg)
    costing = {"drive": "auto", "bike": "bicycle"}.get(a["mode"])
    if costing is None:
        raise RuntimeError(f"the zone anchor is a {a['mode']} destination: the routing engine draws isochrones by car "
                           "or bicycle only")
    m = zone_minutes(c.cfg)
    args = ["--dest", f"{a['lat']:.6f},{a['lon']:.6f}", "--costing", costing, "--routing-dir", c.routing_dir,
            "--minutes", str(m), "--drive"]
    rf = rush_file(c.cfg, c.region)
    if rf:
        args += ["--rush", rf]
    c.routing("isochrones.py", *args)
    script = deploy_mod.APP_DIR / "scripts" / "build_scope.py"
    sys.path.insert(0, str(script.parent))
    try:
        import build_scope
    finally:
        sys.path.pop(0)
    h = getattr(c.cfg, "household", None)
    exclude = h.settings["search"].get("exclude_departments", []) if h is not None else []
    res = build_scope.build(c.data_dir, c.routing_dir, m, c.region.get("departments", []), exclude, a,
                            c.region.get("country", "FR"))
    return f"{res['scope']} communes in the zone, {res['all']} in the region ({res['geometry']})"


def _step_transit(c: _Ctx) -> str:
    from .features import journeys                       # lazy: heavy, and edited apart
    res = journeys.build_all(c.cfg)
    return json.dumps(res, ensure_ascii=False, default=str)[:300]


_RUN = {"osm": _step_osm, "graph": _step_graph, "gtfs": _step_gtfs, "stations": _step_stations,
        "lines": _step_lines, "context": _step_context, "scope": _step_scope, "transit": _step_transit}


def build(cfg, steps=None) -> dict:
    """Run `steps` (default: all) in the canonical order STEPS. Returns {"region", "steps": {step: {"ok",
    "seconds", "detail"}}}. Stops at the first failing step and raises RuntimeError (the report so far in
    .report). An invalid region raises deploy.ConfigError."""
    wanted = list(STEPS) if not steps else [s for s in (steps if not isinstance(steps, str) else [steps])]
    unknown = [s for s in wanted if s not in STEPS]
    if unknown:
        raise ValueError(f"unknown step(s): {', '.join(unknown)} (steps: {', '.join(STEPS)})")
    errs = validate(load(_deploy(cfg)))
    if errs:
        raise deploy_mod.ConfigError([dict(e, path="region." + e["path"] if e["path"] else "region")
                                      for e in errs])
    report: dict = {"region": None, "steps": {}}
    with tempfile.TemporaryDirectory(prefix="affut-region-") as tmp:
        c = _Ctx(cfg, Path(tmp))
        report["region"] = c.region.get("id")
        for step in [s for s in STEPS if s in wanted]:
            t0 = time.monotonic()
            try:
                detail = _RUN[step](c)
            except Exception as e:
                report["steps"][step] = {"ok": False, "seconds": round(time.monotonic() - t0, 1),
                                         "detail": f"{type(e).__name__}: {e}"}
                err = RuntimeError(f"region build, step {step}: {type(e).__name__}: {e}")
                err.report = report
                raise err from e
            report["steps"][step] = {"ok": True, "seconds": round(time.monotonic() - t0, 1), "detail": detail}
            log.info("region build: %s done (%s)", step, detail)
    return report
