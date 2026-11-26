"""Driving and cycling time to a destination of the household (docs/ARCHITECTURE.md §6.2).

`drive_times` is the single entry point used by the features step. It asks the local routing engine
(routing, Valhalla, run in a subprocess with its own interpreter) when it is enabled
and working, and falls back, per point, to the straight-line estimate. To plug another engine, replace
`_route` (or `drive_times`) and keep the returned keys: "minutes" and "method".
"""
from __future__ import annotations

import json
import logging
import subprocess
import tempfile
from pathlib import Path

from .geo import haversine_km

log = logging.getLogger("appart.commute")


def drive_time(origin: tuple[float, float], dest: tuple[float, float], params: dict) -> dict:
    """Fallback formula: straight line x detour factor at a flat rush-hour speed. Flagged `estimate`."""
    km = haversine_km(origin[0], origin[1], dest[0], dest[1])
    road_km = km * float(params.get("drive_detour", 1.35))
    minutes = road_km / float(params.get("drive_kmh", 22.0)) * 60.0
    return {"minutes": round(minutes, 1), "method": "estimate"}


def bike_time(origin: tuple[float, float], dest: tuple[float, float], params: dict) -> dict:
    """Fallback formula by bike: straight line x detour factor at the cycling speed of [features]."""
    km = haversine_km(origin[0], origin[1], dest[0], dest[1])
    minutes = km * float(params.get("bike_detour", 1.3)) / float(params.get("bike_kmh", 15.0)) * 60.0
    return {"minutes": round(minutes, 1), "method": "estimate"}


COSTING = {"drive": "auto", "bike": "bicycle"}


def _route(points: list[tuple[float, float]], cfg, dest: tuple[float, float] | None = None,
           costing: str = "auto") -> list[dict] | None:
    """Rows of routing/drive.py for the points towards `dest`, or None when the engine is unusable."""
    conf = cfg.raw.get("routing") or {}
    if not conf.get("enabled") or not points:
        return None
    python, script = (cfg.base / conf["python"]), (cfg.base / conf["script"]).resolve()
    if not python.exists() or not script.exists():
        log.warning("routing engine not found (%s), straight-line estimate used", script)
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="appart-route-") as tmp:
            fin, fout = Path(tmp) / "in.json", Path(tmp) / "out.json"
            fin.write_text(json.dumps([[la, lo] for la, lo in points]))
            args = ["--json-in", str(fin), "--json-out", str(fout), "--costing", costing]
            if dest is not None:
                args += ["--dest", f"{dest[0]:.6f},{dest[1]:.6f}"]
            rush = _rush_file(cfg)
            if rush:
                args += ["--rush", rush]
            subprocess.run([str(python), str(script), *args],
                           check=True, capture_output=True, timeout=float(conf.get("timeout_seconds", 180)),
                           cwd=str(script.parent))
            rows = json.loads(fout.read_text())
        if not isinstance(rows, list) or len(rows) != len(points):
            raise ValueError("unexpected answer of the routing engine")
        return rows
    except Exception as e:  # any failure of the engine must never break a collect
        log.warning("routing engine failed (%s: %s), straight-line estimate used", type(e).__name__,
                    str(e)[:200])
        return None


def _rush_file(cfg) -> str | None:
    """[advanced.routing] rush_file, else the region's [routing] rush_file; None: drive.py's published rush.toml."""
    try:
        from ..region import rush_file
        return rush_file(cfg)
    except Exception:  # noqa: BLE001  a former configuration without region: the published model
        return (cfg.raw.get("routing") or {}).get("rush_file")


def zone_dest(cfg) -> dict:
    """The point of the collection cut (scope.drive_max_store_min): the destination that anchors the search zone,
    else the primary driving destination (cfg.workplace, which falls back on the former work place file)."""
    h = getattr(cfg, "household", None)
    anchor = h.zone_anchor() if h is not None else None
    if anchor is not None and anchor.get("lat") is not None and anchor.get("lon") is not None:
        return {"lat": float(anchor["lat"]), "lon": float(anchor["lon"])}
    return cfg.workplace


def drive_times(points: list[tuple[float, float]], cfg, dest: dict | None = None, mode: str = "drive") -> list[dict]:
    """Time from each (lat, lon) to `dest` ({"lat", "lon"}), same order. `dest` None: the destination of the
    collection cut (`zone_dest`). `mode`: drive (rush hour) or bike (bicycle costing, no rush-hour multiplier).

    Each row: {"minutes", "method"} plus, when routed, "free_flow_min", "road_km", "back_minutes", "snap_m"
    (free_flow_min and back_minutes are None by bike). Callers of the features pass `dest` explicitly.
    method: the engine's own ("valhalla+road_class", "valhalla+flat") or "estimate" (straight-line fallback).
    """
    d = dest if dest is not None else zone_dest(cfg)
    target = (float(d["lat"]), float(d["lon"]))
    rows = _route(points, cfg, target, COSTING.get(mode, "auto"))
    fallback = bike_time if mode == "bike" else drive_time
    out = []
    for i, pt in enumerate(points):
        r = rows[i] if rows else None
        if r and r.get("rush_hour_min") is not None and str(r.get("method", "")).startswith("valhalla"):
            bike = mode == "bike"
            out.append({"minutes": r["rush_hour_min"], "method": r["method"],
                        "free_flow_min": None if bike else r.get("free_flow_min"), "road_km": r.get("distance_km"),
                        "back_minutes": None if bike else r.get("back_rush_hour_min"), "snap_m": r.get("snap_m")})
        else:
            out.append(fallback(pt, target, cfg.features))
    return out
