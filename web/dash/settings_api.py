"""Writes of the household settings and destinations (docs/ARCHITECTURE.md §4.3), for the Réglages page.

    GET    api/household/settings                 {"settings", "revision", "updated_at", "updated_by"}
    PUT    api/household/settings                 If-Match: "<revision>"; body: the complete object of §5.3
    POST   api/household/destinations             If-Match; body: one destination without id, geo_rev, state (201)
    PUT    api/household/destinations/{id}        If-Match; complete body (`position` optional: moves it)
    DELETE api/household/destinations/{id}        If-Match; archives it
    GET    api/household/jobs                     the 50 latest jobs
    GET    api/household/status                   what the page shows read-only: sources, services, region data, jobs
    GET    api/household/places?q=                offline place search (communes, stations of the region's data files)

Every route has the policy `owner` (dash/auth.py). Writes answer {"settings" | "destination", "revision", "jobs"}.
Errors: 428 {"detail": "if_match_required"}; 409 {"detail": "stale", "revision"}; 422 {"detail": "invalid",
"errors": [{"path", "message"}]} (paths of the settings object, or of the destination body).

A change of a destination's point, mode or stops: geo_rev + 1 and the jobs of appart.jobs.plan_destination_change
(the web never computes: `python -m appart jobs` runs them). Label, members, max_minutes, role, position, address:
no job. A change of the search zone (or of the excluded departments): `scope-build`.

The place search never calls an online service: it reads the region's reference files (communes_all.json,
stations.json under paths.data_dir). Coordinates typed by hand and a click on the map are the other ways.
"""
from __future__ import annotations

import copy
import csv
import json
import secrets
import sqlite3
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from .langjson import JSONResponse

from appart import deploy as deploy_mod
from appart import household as household_mod
from appart import jobs as jobs_mod

from . import adapter, auth, userdb
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from .auth import Actor

router = APIRouter()
OWNER = Depends(auth.require_role("owner"))
JOBS_SHOWN = 50
DEST_FIELDS = ("label", "lat", "lon", "address", "mode", "members", "max_minutes", "role", "transit_stops")
SERVER_KEYS = ("id", "geo_rev", "state", "position", "created_at", "updated_at", "archived_at")
PLACES_SHOWN = 12


# ------------------------------------------------------------------------------------------------ helpers
def _db() -> sqlite3.Connection:
    return userdb.connect(adapter.dash_db_path())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _etag(revision: int) -> dict:
    return {"ETag": f'"{revision}"', "Cache-Control": "no-store"}


def _invalid(errors: list[dict]) -> JSONResponse:
    return JSONResponse({"detail": "invalid", "errors": errors}, status_code=422)


def _stale(revision: int) -> JSONResponse:
    return JSONResponse({"detail": "stale", "revision": revision}, status_code=409, headers=_etag(revision))


def _if_match(request: Request) -> str | None:
    """The revision the client wrote against (as text: `"12"`, `W/"12"` or `12`), None when the header is absent."""
    raw = request.headers.get("if-match")
    if raw is None or not raw.strip():
        return None
    v = raw.strip()
    if v.startswith("W/"):
        v = v[2:]
    return v.strip().strip('"')


class _Bad:
    """A body that is not JSON."""


async def _body(request: Request):
    try:
        return await request.json()
    except ValueError:
        return _Bad()


def _read_settings(conn) -> tuple[dict, int, str | None, str | None]:
    """(settings with the keys added since the row was written, revision, updated_at, updated_by). The row is written
    when the base is created (web/dash/schema.py); missing, the defaults at revision 0."""
    d = deploy_mod.get()
    row = conn.execute("SELECT data, revision, updated_at, updated_by FROM household_settings WHERE id = 1").fetchone()
    settings = household_mod.default_settings(d.pack_enabled("fr"))
    if row is None:
        return settings, 0, None, None
    deploy_mod.deep_merge(settings, json.loads(row["data"]))
    return settings, int(row["revision"]), row["updated_at"], row["updated_by"]


def _bump(conn, settings: dict | None, revision: int, by: str) -> int:
    """Writes the settings row (settings None: only its revision) and returns the new revision. In the caller's
    transaction. Every write of the household (settings or destination) moves the one revision (§4.3)."""
    now = _now()
    if conn.execute("SELECT 1 FROM household_settings WHERE id = 1").fetchone() is None:
        data = settings if settings is not None else _read_settings(conn)[0]
        conn.execute("INSERT INTO household_settings(id, data, revision, updated_at, updated_by) VALUES (1, ?, ?, ?, ?)",
                     (json.dumps(data, ensure_ascii=False, separators=(",", ":")), revision + 1, now, by))
    elif settings is None:
        conn.execute("UPDATE household_settings SET revision = revision + 1, updated_at = ?, updated_by = ? WHERE id = 1",
                     (now, by))
    else:
        conn.execute("UPDATE household_settings SET data = ?, revision = revision + 1, updated_at = ?, updated_by = ? "
                     "WHERE id = 1", (json.dumps(settings, ensure_ascii=False, separators=(",", ":")), now, by))
    return revision + 1


def _anchor_id(settings: dict) -> str | None:
    zone = (settings.get("search") or {}).get("zone") or {}
    return zone.get("destination") if zone.get("kind") == "isochrone" else None


def _enqueue(conn, plan: list[tuple[str, dict]], by: str) -> list[dict]:
    """Writes the jobs (appart.jobs.enqueue_all, which commits the caller's transaction) and returns [{id, kind}]; a
    job already pending under the same key is reported with that job's id (it will see the latest state)."""
    out = []
    ids = jobs_mod.enqueue_all(conn, plan, by) if plan else []
    for (kind, payload), jid in zip(plan, ids):
        if jid is None:
            r = conn.execute("SELECT id FROM jobs WHERE dedup_key = ? AND state = 'pending'",
                             (jobs_mod.dedup_key(kind, payload),)).fetchone()
            jid = r["id"] if r is not None else None
        out.append({"id": jid, "kind": kind})
    return out


def _changed() -> None:
    adapter._read_cache.pop("household", None)          # api/household is read again at once


def _dest_state(conn, dest_id: str) -> str:
    """pending (recomputation queued or running), failed, ready: the same rule as api/household (members_api)."""
    r = conn.execute("SELECT state FROM jobs WHERE dedup_key = ? ORDER BY id DESC LIMIT 1",
                     (jobs_mod.dedup_key("dest-features", {"destination_id": dest_id}),)).fetchone()
    if r is None:
        return "ready"
    return {"pending": "pending", "running": "pending", "failed": "failed"}.get(r["state"], "ready")


def _dest_out(conn, x: dict) -> dict:
    out = {k: x.get(k) for k in ("id",) + DEST_FIELDS + ("position", "geo_rev", "archived_at")}
    out["state"] = _dest_state(conn, x["id"])
    return out


# ------------------------------------------------------------------------------------------------ validation
def _capture_sites() -> list[dict]:
    try:
        from . import capture_config
        return [{"id": s.id, "label": s.label, "enabled": s.enabled, "validated": s.validated}
                for s in capture_config.get().model.sites]
    except Exception:                                        # noqa: BLE001  no capture configuration: no site
        return []


def settings_errors(s, destinations: list[dict]) -> list[dict]:
    """Errors of a complete settings object (§5.3): appart.household.settings_errors (the JSON Schema, the
    zone's destination, the optional criteria), then the autopilot sites, known ones."""
    errs = household_mod.settings_errors(s, destinations)
    if not isinstance(s, dict) or deploy_mod.schema_errors(s, deploy_mod.schema("household")):
        return errs
    sites = {x["id"] for x in _capture_sites()}
    if sites:
        for i, site in enumerate(s["capture"]["autopilot_sites"]):
            if site not in sites:
                errs.append({"path": f"capture.autopilot_sites.{i}",
                             "message": Bi("site inconnu de la configuration de capture", "site unknown to the capture configuration")})
    return errs


def _dest_schema() -> dict:
    sch = deploy_mod.schema("household")
    return {"$ref": "#/$defs/destination", "$defs": sch["$defs"]}


def destination_errors(body, conn, actives: list[dict], creating: bool) -> tuple[dict | None, int | None, list[dict]]:
    """(the destination's fields, the wanted position or None, errors). The keys the server keeps (id, geo_rev, state,
    created_at...) are ignored when the page sends back what it read; `position` moves the destination."""
    if not isinstance(body, dict):
        return None, None, [{"path": "", "message": Bi("un objet JSON est attendu", "a JSON object is expected")}]
    position = body.get("position")
    errs: list[dict] = []
    if position is not None and (not isinstance(position, int) or isinstance(position, bool) or position < 0):
        errs.append({"path": "position", "message": Bi("doit être un entier positif ou nul", "must be a positive integer or zero")})
    fields = {k: v for k, v in body.items() if k not in SERVER_KEYS}
    errs += deploy_mod.schema_errors(fields, _dest_schema())
    if errs:
        return None, None, errs
    known = {r["id"] for r in conn.execute("SELECT id FROM members")}
    for i, m in enumerate(fields.get("members") or []):
        if m not in known:
            errs.append({"path": f"members.{i}", "message": Bi("membre inconnu", "unknown member")})
    if not str(fields.get("label", "")).strip():
        errs.append({"path": "label", "message": Bi("le libellé est vide", "the label is empty")})
    if creating and len(actives) >= household_mod.MAX_DESTINATIONS:
        errs.append({"path": "", "message": Bi(f"au plus {household_mod.MAX_DESTINATIONS} destinations actives : "
                                                 "retirez-en une d'abord",
                                                 f"at most {household_mod.MAX_DESTINATIONS} active destinations: "
                                                 "remove one first")})
    out = {"label": str(fields.get("label", "")).strip(), "lat": float(fields["lat"]), "lon": float(fields["lon"]),
           "address": (str(fields.get("address") or "").strip() or None), "mode": fields["mode"],
           "members": list(fields.get("members") or []), "max_minutes": fields.get("max_minutes"),
           "role": fields["role"], "transit_stops": fields.get("transit_stops") or None}
    return out, position, errs


def _new_dest_id(conn) -> str:
    """A `d_` identifier never used before (archived ones included: an id is never reused)."""
    taken = {r[0] for r in conn.execute("SELECT id FROM destinations")}
    while True:
        x = "d_" + "".join(secrets.choice(household_mod.ID_ALPHABET) for _ in range(8))
        if x not in taken:
            return x


def _renumber(conn, order: list[str]) -> None:
    for i, dest_id in enumerate(order):
        conn.execute("UPDATE destinations SET position = ? WHERE id = ? AND position != ?", (i, dest_id, i))


# ------------------------------------------------------------------------------------------------ settings
@router.get("/api/household/settings")
def get_settings(actor: Actor = OWNER):
    conn = _db()
    try:
        settings, revision, updated_at, updated_by = _read_settings(conn)
    finally:
        conn.close()
    return JSONResponse({"settings": settings, "revision": revision, "updated_at": updated_at, "updated_by": updated_by},
                        headers=_etag(revision))


@router.put("/api/household/settings")
async def put_settings(request: Request, actor: Actor = OWNER):
    want = _if_match(request)
    if want is None:
        return JSONResponse({"detail": "if_match_required"}, status_code=428)
    body = await _body(request)
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            old, revision, _, _ = _read_settings(conn)
            if want != str(revision):
                conn.execute("ROLLBACK")
                return _stale(revision)
            errs = settings_errors(None if isinstance(body, _Bad) else body, household_mod.read_destinations(conn))
            if errs:
                conn.execute("ROLLBACK")
                return _invalid(errs)
            new = copy.deepcopy(body)
            setup = new["setup"]
            if setup["done"]:
                setup["done_at"] = setup.get("done_at") or (old.get("setup") or {}).get("done_at") or _now()
            else:
                setup["done_at"] = None
            plan = []
            if (old["search"].get("zone") != new["search"]["zone"]
                    or sorted(old["search"].get("exclude_departments") or [])
                    != sorted(new["search"]["exclude_departments"])):
                plan += jobs_mod.plan_zone_change()
            revision = _bump(conn, new, revision, actor.member_id)
            jobs = _enqueue(conn, plan, actor.member_id)
            if conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    _changed()
    return JSONResponse({"settings": new, "revision": revision, "jobs": jobs}, headers=_etag(revision))


# ------------------------------------------------------------------------------------------------ destinations
async def _dest_write(request: Request, actor: Actor, dest_id: str | None, archive: bool = False):
    """POST (dest_id None), PUT and DELETE (archive) of one destination: one transaction, then the jobs."""
    want = _if_match(request)
    if want is None:
        return JSONResponse({"detail": "if_match_required"}, status_code=428)
    body = None if archive else await _body(request)
    conn = _db()
    status = 200
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            settings, revision, _, _ = _read_settings(conn)
            old = None
            if dest_id is not None:
                old = next((x for x in household_mod.read_destinations(conn, archived=True) if x["id"] == dest_id), None)
                if old is None or old.get("archived_at"):
                    raise HTTPException(404, Bi("destination introuvable", "destination not found"))
            if want != str(revision):
                conn.execute("ROLLBACK")
                return _stale(revision)
            actives = household_mod.read_destinations(conn)
            order = [x["id"] for x in actives]
            now = _now()
            anchor = _anchor_id(settings)
            if archive:
                if anchor == dest_id:
                    conn.execute("ROLLBACK")
                    return JSONResponse({"detail": "zone_anchor", "message": Bi(
                        "Cette destination délimite la zone de recherche : choisissez d'abord une autre zone.",
                        "This destination defines the search area: choose another area first.")}, status_code=409)
                conn.execute("UPDATE destinations SET archived_at = ?, updated_at = ? WHERE id = ?", (now, now, dest_id))
                plan = jobs_mod.plan_destination_change(old, {**old, "archived_at": now}, anchor)
                _renumber(conn, [x for x in order if x != dest_id])
            else:
                fields, position, errs = destination_errors(None if isinstance(body, _Bad) else body, conn, actives,
                                                            creating=old is None)
                if errs:
                    conn.execute("ROLLBACK")
                    return _invalid(errs)
                stops = json.dumps(fields["transit_stops"]) if fields["transit_stops"] else None
                if old is None:
                    dest_id = _new_dest_id(conn)
                    plan = jobs_mod.plan_destination_change(None, {"id": dest_id, **fields}, anchor)
                    conn.execute(
                        "INSERT INTO destinations(id, label, lat, lon, address, mode, members, max_minutes, role, "
                        "transit_stops, position, geo_rev, created_at, updated_at, archived_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                        (dest_id, fields["label"], fields["lat"], fields["lon"], fields["address"], fields["mode"],
                         json.dumps(fields["members"]), fields["max_minutes"], fields["role"], stops, len(order),
                         plan["geo_rev"], now, now))
                    order.append(dest_id)
                    status = 201
                else:
                    plan = jobs_mod.plan_destination_change(old, {**old, **fields}, anchor)
                    conn.execute(
                        "UPDATE destinations SET label = ?, lat = ?, lon = ?, address = ?, mode = ?, members = ?, "
                        "max_minutes = ?, role = ?, transit_stops = ?, geo_rev = ?, updated_at = ? WHERE id = ?",
                        (fields["label"], fields["lat"], fields["lon"], fields["address"], fields["mode"],
                         json.dumps(fields["members"]), fields["max_minutes"], fields["role"], stops, plan["geo_rev"],
                         now, dest_id))
                if position is not None:
                    order.remove(dest_id)
                    order.insert(min(position, len(order)), dest_id)
                _renumber(conn, order)
            revision = _bump(conn, None, revision, actor.member_id)
            jobs = _enqueue(conn, plan["jobs"], actor.member_id)
            if conn.in_transaction:
                conn.execute("COMMIT")
            row = next(x for x in household_mod.read_destinations(conn, archived=True) if x["id"] == dest_id)
            out = _dest_out(conn, row)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    _changed()
    return JSONResponse({"destination": out, "revision": revision, "jobs": jobs}, status_code=status,
                        headers=_etag(revision))


@router.post("/api/household/destinations", status_code=201)
async def post_destination(request: Request, actor: Actor = OWNER):
    return await _dest_write(request, actor, None)


@router.put("/api/household/destinations/{dest_id}")
async def put_destination(dest_id: str, request: Request, actor: Actor = OWNER):
    return await _dest_write(request, actor, dest_id)


@router.delete("/api/household/destinations/{dest_id}")
async def delete_destination(dest_id: str, request: Request, actor: Actor = OWNER):
    return await _dest_write(request, actor, dest_id, archive=True)


# ------------------------------------------------------------------------------------------------ jobs
def _job_out(r) -> dict:
    try:
        payload = json.loads(r["payload"])
    except (TypeError, ValueError):
        payload = {}
    return {k: r[k] for k in ("id", "kind", "state", "requested_by", "requested_at", "started_at", "finished_at",
                              "error")} | {"payload": payload}


@router.get("/api/household/jobs")
def get_jobs(actor: Actor = OWNER):
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (JOBS_SHOWN,)).fetchall()
    finally:
        conn.close()
    return JSONResponse({"jobs": [_job_out(r) for r in rows]}, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------------------ status
_calendar_cache: dict = {}


def _gtfs_validity(gtfs_dir: Path) -> dict | None:
    """{"from": "YYYY-MM-DD", "to": ...}: the dates the GTFS calendar covers (calendar.txt, else calendar_dates.txt),
    None without a GTFS on disk. Cached on the files' dates."""
    files = [gtfs_dir / "calendar.txt", gtfs_dir / "calendar_dates.txt"]
    stamp = tuple((f.stat().st_mtime_ns if f.is_file() else None) for f in files)
    if not any(stamp):
        return None
    hit = _calendar_cache.get(str(gtfs_dir))
    if hit and hit[0] == stamp:
        return hit[1]
    lo = hi = None
    try:
        if files[0].is_file():
            with open(files[0], encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    a, b = r.get("start_date") or "", r.get("end_date") or ""
                    lo = a if a and (lo is None or a < lo) else lo
                    hi = b if b and (hi is None or b > hi) else hi
        if lo is None and files[1].is_file():
            with open(files[1], encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    d = r.get("date") or ""
                    if d:
                        lo = d if lo is None or d < lo else lo
                        hi = d if hi is None or d > hi else hi
    except (OSError, csv.Error, UnicodeDecodeError):
        return None

    def fmt(v):
        return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if v and len(v) == 8 and v.isdigit() else None
    out = {"from": fmt(lo), "to": fmt(hi)}
    _calendar_cache[str(gtfs_dir)] = (stamp, out)
    return out


TIMETABLE_WARN_DAYS = 14          # same as appart.setupcli: the region pipeline is run by hand, never by a job
TIMETABLE_REFRESH = ("python -m appart region build --step gtfs --step stations --step transit, "
                     "puis python -m appart journeys")
TIMETABLE_REFRESH_EN = ("python -m appart region build --step gtfs --step stations --step transit, "
                        "then python -m appart journeys")


def timetable_advice(validity: dict | None, today: date | None = None) -> dict:
    """{"days_left", "advice"}: days until the end of the GTFS calendar, and a sentence for the page when it is
    over or ends within TIMETABLE_WARN_DAYS (None otherwise). The refresh is a manual command (docs/REGION.md §4)."""
    end = (validity or {}).get("to")
    if not end:
        return {"days_left": None, "advice": None}
    today = today or date.today()
    left = (date.fromisoformat(end) - today).days
    if left < 0:
        advice = Bi(f"Les horaires ont expiré le {end} : lancez {TIMETABLE_REFRESH} sur le serveur.",
                    f"The timetables expired on {end}: run {TIMETABLE_REFRESH_EN} on the server.")
    elif left <= TIMETABLE_WARN_DAYS:
        advice = Bi(f"Les horaires ne sont valables que jusqu'au {end} : lancez {TIMETABLE_REFRESH} sur le serveur.",
                    f"The timetables are only valid until {end}: run {TIMETABLE_REFRESH_EN} on the server.")
    else:
        advice = None
    return {"days_left": left, "advice": advice}


def _mtime(p: Path) -> str | None:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return None


def region_freshness(d: deploy_mod.Deploy) -> dict:
    """What the page says of the region's data: the GTFS calendar's validity, when the timetable and the reference
    files were built. Only files are looked at (the timetable itself needs numpy, absent from the web server)."""
    data_dir = d.path("data_dir")
    reg = d.region()
    rj = reg.get("journeys") or {}
    transit_dir, gtfs_dir = data_dir / "transit", data_dir / str(rj.get("gtfs_dir") or "raw/gtfs")
    try:                                                     # the paths the backend resolves (affut.toml [advanced])
        from appart import config
        j = config.load_config().raw.get("journeys") or {}
        transit_dir = Path(j.get("data_dir") or transit_dir)
        gtfs_dir = Path(j.get("gtfs_dir") or gtfs_dir)
    except Exception:                                        # noqa: BLE001  the defaults above
        pass
    sd = str(rj.get("service_date", "auto"))
    validity = _gtfs_validity(gtfs_dir)
    return {"id": reg.get("id"), "label": reg.get("label") or reg.get("id"),
            "preset": d.raw["region"]["preset"], "packs": list(d.raw["region"]["packs"]),
            "departments": list(reg.get("departments") or []), "map": reg.get("map") or {},
            "timetable": {"validity": validity, "built_at": _mtime(transit_dir / "timetable.npz"),
                          "service_date": sd, **timetable_advice(validity)},
            "files": {name: _mtime(data_dir / name) for name in ("communes_all.json", "communes_scope.json",
                                                                  "stations.json")}}


@router.get("/api/household/status")
def get_status(actor: Actor = OWNER):
    d = deploy_mod.get()
    conn = _db()
    try:
        counts = {r["state"]: r["n"] for r in conn.execute("SELECT state, COUNT(*) AS n FROM jobs GROUP BY state")}
        last = conn.execute("SELECT value FROM meta WHERE key = 'legacy_basic_last_used'").fetchone()
    except sqlite3.Error:
        counts, last = {}, None
    finally:
        conn.close()
    enrich = d.raw.get("enrich") or {}
    try:
        region = region_freshness(d)
    except Exception as e:                                   # noqa: BLE001  shown, never a failure of the page
        region = {"error": f"{type(e).__name__}: {e}"[:200]}
    return JSONResponse({
        "sources": {"enabled": list(d.raw["sources"]["enabled"]), "known": list(deploy_mod.SOURCES),
                    "key": "sources.enabled"},
        "capture_sites": _capture_sites(),
        "services": {
            "enrich": {"enabled": d.service_enabled("enrich"), "backend": enrich.get("backend"),
                       "model": enrich.get("model"), "key": "enrich.enabled"},
            "routing": {"enabled": d.service_enabled("routing"), "key": "routing.enabled"},
            "journeys": {"enabled": d.service_enabled("journeys"), "key": "journeys.enabled"},
        },
        "region": region,
        "jobs": {k: counts.get(k, 0) for k in ("pending", "running", "failed", "done")},
        "legacy_basic": {"enabled": bool((d.raw.get("auth") or {}).get("legacy_basic", {}).get("enabled")),
                         "last_used": last["value"] if last is not None else None, "key": "auth.legacy_basic.enabled"},
    }, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------------------ places (offline)
_places_cache: dict = {}


def fold(s: str) -> str:
    """Lower case, without accents nor punctuation: « Saint-Ouen-sur-Seine » -> « saint ouen sur seine »."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


def _data_dirs() -> list[Path]:
    """Where the reference files are: paths.data_dir of affut.toml, then the dashboard's data directory."""
    dirs = []
    try:
        dirs.append(deploy_mod.get().path("data_dir"))
    except Exception:                                        # noqa: BLE001
        pass
    return dirs + [adapter.DATA_DIR]


def _places() -> list[dict]:
    """Communes (centroid) and stations of the region's reference files, read once per file date."""
    dirs = _data_dirs()
    names = ("communes_all.json", "stations.json")
    found = [next((x / n for x in dirs if (x / n).is_file()), None) for n in names]
    stamp = [(str(p), p.stat().st_mtime_ns) if p else None for p in found]
    if _places_cache.get("stamp") == stamp:
        return _places_cache["rows"]
    out: list[dict] = []
    for name, p in zip(names, found):
        if p is None:
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if name == "communes_all.json":
            for c in doc.get("communes") or []:
                lat, lon = c.get("centroid_lat", c.get("lat")), c.get("centroid_lon", c.get("lon"))
                if lat is None or lon is None or not c.get("name"):
                    continue
                cps = [str(x) for x in c.get("postal_codes") or []]
                out.append({"kind": "commune", "label": c["name"], "detail": ", ".join(cps[:3]) or c.get("department"),
                            "insee": c.get("insee"), "lat": float(lat), "lon": float(lon),
                            "_keys": [fold(c["name"])] + cps + [str(c.get("insee") or "")]})
        else:
            for s in doc.get("stations") or []:
                if s.get("lat") is None or s.get("lon") is None or not s.get("name"):
                    continue
                lines = sorted({str(x.get("line")) for x in s.get("lines") or [] if isinstance(x, dict) and x.get("line")})
                out.append({"kind": "station", "label": s["name"],
                            "detail": " · ".join([s.get("commune") or ""] + lines[:4]).strip(" ·"),
                            "insee": s.get("insee"), "lat": float(s["lat"]), "lon": float(s["lon"]),
                            "_keys": [fold(s["name"])]})
    _places_cache.update(stamp=stamp, rows=out)
    return out


@router.get("/api/household/places")
def get_places(q: str = "", actor: Actor = OWNER):
    """Places whose name (or postal code, or INSEE code) matches `q`: exact, then prefix, then inside the name;
    communes before stations; at most 12. Read from the region's files: no address ever leaves the server."""
    f = fold(q)[:80]
    if len(f) < 2:
        return {"places": [], "source": "offline"}
    scored = []
    for r in _places():
        best = None
        for k in r["_keys"]:
            if not k:
                continue
            rank = 0 if k == f else 1 if k.startswith(f) else 2 if f in k else None
            if rank is not None and (best is None or rank < best):
                best = rank
        if best is not None:
            scored.append((best, 0 if r["kind"] == "commune" else 1, r["label"], r))
    scored.sort(key=lambda t: t[:3])
    return {"places": [{k: v for k, v in r.items() if k != "_keys"} for *_, r in scored[:PLACES_SHOWN]],
            "source": "offline"}
