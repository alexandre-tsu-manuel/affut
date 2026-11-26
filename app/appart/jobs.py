"""Background jobs of the household's changes (docs/ARCHITECTURE.md §6.6): the table `jobs` of dashboard.db.

    plan = jobs.plan_destination_change(old, new, anchor_id)     # what a change of a destination asks for
    jobs.enqueue_all(conn, plan, requested_by)                   # the Réglages page (lot G) writes them
    python -m appart jobs [--once]                               # cron every 5 minutes, and the start of `collect`

Kinds and payloads:
    transit-profile {"destination_id"}   journeys.build(cfg, destination=id): the profile of a transit destination
    dest-features   {"destination_id"}   journey_cache2 purged of the versions no longer served, then features_dest
                                         of the destination recomputed (active listings first); archived: purged
    scope-build     {}                   isochrone around the anchor destination, then communes_scope.json
    region-build    {"steps": [...]}     the data pipeline (region.build); never created automatically

A job goes pending -> running -> done | failed (with `error`). A job running for more than an hour is put back to
pending (a process killed half way). At most one pending job per `dedup_key` (unique index of web/dash/schema.py).
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("appart.jobs")

KINDS = ("transit-profile", "dest-features", "scope-build", "region-build",
         "criteria-eval", "criteria-test")      # custom criteria (docs/ARCHITECTURE-H.md §11.1.3): customcrit.handle_job
STUCK_AFTER = timedelta(hours=1)
GEO_KEYS = ("lat", "lon", "mode", "transit_stops")          # a change of one of them: geo_rev + 1 (§6.6)

# Same DDL as web/dash/schema.py (the dashboard creates it; a backend run before the first page start creates it too)
DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,
    payload      TEXT NOT NULL,
    dedup_key    TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'done', 'failed')),
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    error        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_pending ON jobs(dedup_key) WHERE state = 'pending';
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def dash_path(cfg) -> Path:
    """dashboard.db of the installation (affut.toml paths.dashboard_db; a former config.toml: captures.dashboard_db)."""
    if getattr(cfg, "deploy", None) is not None:
        try:
            return cfg.deploy.path("dashboard_db")
        except (KeyError, AttributeError):
            pass
    return cfg.path("dashboard_db") if "dashboard_db" in (cfg.raw.get("paths") or {}) else \
        Path(cfg.raw["captures"]["dashboard_db"])


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.executescript(DDL)
    return conn


# ------------------------------------------------------------------------------------------------ planning
def dedup_key(kind: str, payload: dict) -> str:
    if kind in ("transit-profile", "dest-features"):
        return f"{kind}:{payload['destination_id']}"
    if kind == "region-build":
        return f"{kind}:{','.join(payload.get('steps') or []) or 'all'}"
    if kind == "criteria-eval":
        return f"{kind}:{payload['criterion_id']}"
    if kind == "criteria-test":
        return f"{kind}:{payload['version']}"
    return kind


def plan_destination_change(old: dict | None, new: dict | None, anchor_id: str | None = None) -> dict:
    """What a change of a destination asks for (§6.6): {"geo_rev": the new value, "jobs": [(kind, payload), ...]}.
    old None: a creation (geo_rev 1). new None or with `archived_at`: an archive (purge). Jobs in their order:
    the transit profile before the features. `anchor_id`: the destination that anchors the search zone."""
    if new is None or new.get("archived_at"):
        dest_id = (new or old or {})["id"]
        return {"geo_rev": (old or new or {}).get("geo_rev") or 1, "jobs": [("dest-features", {"destination_id": dest_id})]}
    dest_id = new["id"]
    if old is None:
        geo_rev = 1
    elif any(_norm(old.get(k)) != _norm(new.get(k)) for k in GEO_KEYS):
        geo_rev = int(old.get("geo_rev") or 1) + 1
    else:
        return {"geo_rev": int(old.get("geo_rev") or 1), "jobs": []}
    out = []
    if new.get("mode") == "transit":
        out.append(("transit-profile", {"destination_id": dest_id}))
    out.append(("dest-features", {"destination_id": dest_id}))
    if anchor_id is not None and anchor_id == dest_id:
        out.append(("scope-build", {}))
    return {"geo_rev": geo_rev, "jobs": out}


def plan_zone_change() -> list[tuple[str, dict]]:
    return [("scope-build", {})]


def plan_new_timetable(destinations: list[dict]) -> list[tuple[str, dict]]:
    """A new GTFS or service date: the profile of every transit destination, then its features."""
    out = []
    for d in destinations:
        if d.get("mode") == "transit" and not d.get("archived_at"):
            out += [("transit-profile", {"destination_id": d["id"]}), ("dest-features", {"destination_id": d["id"]})]
    return out


def _norm(v):
    if isinstance(v, float):
        return round(v, 7)
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def enqueue(conn, kind: str, payload: dict | None = None, requested_by: str = "system") -> int | None:
    """One job; None when the same job is already pending (it will see the latest state when it runs)."""
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    payload = payload or {}
    cur = conn.execute("INSERT OR IGNORE INTO jobs (kind, payload, dedup_key, state, requested_by, requested_at) "
                       "VALUES (?, ?, ?, 'pending', ?, ?)",
                       (kind, json.dumps(payload, sort_keys=True), dedup_key(kind, payload), requested_by, _iso(_now())))
    conn.commit()
    return cur.lastrowid if cur.rowcount else None


def enqueue_all(conn, jobs: list[tuple[str, dict]], requested_by: str = "system") -> list[int | None]:
    return [enqueue(conn, k, p, requested_by) for k, p in jobs]


# ------------------------------------------------------------------------------------------------ running
def reset_stuck(conn, now: datetime | None = None) -> int:
    """Jobs `running` for more than STUCK_AFTER go back to pending (unless the same job is pending already)."""
    limit = _iso((now or _now()) - STUCK_AFTER)
    n = 0
    for r in conn.execute("SELECT id, dedup_key FROM jobs WHERE state='running' AND started_at < ?", (limit,)).fetchall():
        if conn.execute("SELECT 1 FROM jobs WHERE state='pending' AND dedup_key=?", (r["dedup_key"],)).fetchone():
            conn.execute("UPDATE jobs SET state='failed', finished_at=?, error='stuck, replaced by a newer request' "
                         "WHERE id=?", (_iso(now or _now()), r["id"]))
        else:
            conn.execute("UPDATE jobs SET state='pending', started_at=NULL WHERE id=?", (r["id"],))
            n += 1
    conn.commit()
    return n


def _next(conn, kinds) -> sqlite3.Row | None:
    rows = conn.execute(f"SELECT * FROM jobs WHERE state='pending' AND kind IN ({','.join('?' * len(kinds))}) "
                        "ORDER BY id", list(kinds)).fetchall()
    for r in rows:
        if r["kind"] == "dest-features":          # the profile of the same destination first, whatever their order
            dest = json.loads(r["payload"]).get("destination_id")
            first = next((x for x in rows if x["kind"] == "transit-profile"
                          and json.loads(x["payload"]).get("destination_id") == dest), None)
            if first is not None:
                return first
        return r
    return None


def _handle(cfg, kind: str, payload: dict) -> str:
    """Run one job; returns a short note for the log. Raises on failure."""
    if kind == "transit-profile":
        from .features import journeys
        if not cfg.raw.get("journeys", {}).get("enabled", True):
            return "journeys disabled"
        res = journeys.build(cfg, destination=payload["destination_id"])
        return f"profile built ({res.get('service_date')})"
    if kind == "dest-features":
        from .db import connect as connect_main
        from .features import journeys
        from .features.compute import compute_dest
        conn = connect_main(cfg.db_path)
        try:
            purged = journeys.purge_cache(conn, cfg, payload["destination_id"])
            n = compute_dest(conn, cfg, payload["destination_id"])
        finally:
            conn.close()
        return f"{n} listings, {purged} cached journeys purged"
    if kind == "scope-build":
        from . import region
        region.build(cfg, ["scope"])
        return "scope built"
    if kind == "region-build":
        from . import region
        region.build(cfg, payload.get("steps") or None)
        return "region built"
    if kind in ("criteria-eval", "criteria-test"):
        from . import customcrit
        return customcrit.handle_job(cfg, kind, payload)
    raise ValueError(f"unknown job kind {kind!r}")


def _sync_local(cfg) -> dict | None:
    """critlocal.sync (docs/ARCHITECTURE-K.md §12.2.6): the folders of criteria_dir read, checked and recorded in
    local_criteria; no module is imported (only a static check). Never fails the run: None and a warning."""
    if cfg is None:
        return None
    try:
        from . import critlocal
        return critlocal.sync(cfg)
    except Exception as e:  # noqa: BLE001 - a bad folder or a refused criteria_dir must not stop the other jobs
        log.warning("criteria sync failed: %s: %s", type(e).__name__, str(e)[:200])
        return None


def run(cfg, once: bool = False, kinds=KINDS, conn=None, handler=None) -> dict:
    """Run the pending jobs in order ({"done", "failed", "reset"}); `once`: one job at most. `kinds`: the kinds this
    run may take (the start of `collect` leaves region-build to cron). A failure is stored, never raised."""
    synced = _sync_local(cfg)                  # criterion folders first: their criteria-eval jobs run below
    own = conn is None
    conn = conn or connect(dash_path(cfg))
    handler = handler or _handle
    out = {"done": 0, "failed": 0, "reset": reset_stuck(conn)}
    if synced and any(synced[k] for k in ("new", "changed", "removed", "errors")):
        out["synced"] = synced                 # only when the folders changed: the usual result stays the same
    try:
        while True:
            job = _next(conn, kinds)
            if job is None:
                break
            cur = conn.execute("UPDATE jobs SET state='running', started_at=? WHERE id=? AND state='pending'",
                               (_iso(_now()), job["id"]))
            conn.commit()
            if not cur.rowcount:                  # taken by another run meanwhile
                continue
            try:
                note = handler(cfg, job["kind"], json.loads(job["payload"]))
                conn.execute("UPDATE jobs SET state='done', finished_at=?, error=NULL WHERE id=?", (_iso(_now()), job["id"]))
                out["done"] += 1
                log.info("job %s %s: %s", job["id"], job["kind"], note)
            except Exception as e:  # noqa: BLE001  a failed job is recorded, the next one still runs
                conn.execute("UPDATE jobs SET state='failed', finished_at=?, error=? WHERE id=?",
                             (_iso(_now()), f"{type(e).__name__}: {e}"[:500], job["id"]))
                out["failed"] += 1
                log.warning("job %s %s failed: %s: %s", job["id"], job["kind"], type(e).__name__, e)
            conn.commit()
            if once:
                break
    finally:
        if own:
            conn.close()
    return out
