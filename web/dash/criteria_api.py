"""Criteria of the household (docs/ARCHITECTURE.md §8.9, §9.3, §12.3), for the
Réglages page.

    GET    api/household/criteria/custom             viewer: {"criteria": [entry of §8.9], "limit": 8, "enrich": true,
                                                     "revision": 14}; both origins: `page` (custom_criteria) and
                                                     `disk` (local_criteria, with `custom.path`, its folder)
    POST   api/household/criteria/custom             owner, If-Match: creates one (201, job criteria-eval)
    PUT    api/household/criteria/custom/{id}        owner, If-Match: changes one (job only when its version changes)
    DELETE api/household/criteria/custom/{id}        owner, If-Match: archives it
    POST   api/household/criteria/custom/test        owner: trial on 5 listings (immediate, or a job criteria-test)
    GET    api/household/criteria/custom/test        owner: ?version=… follows a pending trial

Writes go through the functions of the command line (appart.customcrit.add, update, archive), in dashboard.db, with
the one revision of the household (§4.3). Errors: 428 {"detail": "if_match_required"}; 409 {"detail": "stale",
"revision"}; 422 {"detail": "invalid", "errors": [{"path", "message"}]}; 409 {"detail": "limit", "max": 8}; 404
{"detail": "not_found"}; 429 {"detail": "tests_per_day"} (trials of the method `model`, counted per UTC day).

A trial of a method without model is computed in the request (state "done"). The web server never calls the model
(§1.2): a `model` trial writes a job criteria-test and answers state "pending" (or "done" when every listing already has
its answer under that version, or "unavailable" with unavailable_reason "enrich_disabled" when the model is off).
The trial's answers land in criteria_evals under the criterion's version: saving it as it is does not redo them.
The rates (`coverage` of each entry) are read from appart.db at most once a minute (customcrit.cached_coverage).

A criterion written on the server (origin `disk`, <criteria_dir>/<slug>/) is read-only here: PUT, DELETE and a trial
naming it (body `id`) answer 409 {"detail": "disk_criterion", "path": "<folder>"}; the file is the authority. The web
server never imports critlocal nor critrun, and never loads a criterion's module: it reads the rows of local_criteria
that `critlocal.sync` wrote, nothing else (test_local_code.py).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from .langjson import JSONResponse

from appart import customcrit
from appart import deploy as deploy_mod
from appart import household as household_mod
from appart import jobs as jobs_mod

from . import adapter, auth, settings_api
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from .auth import Actor

router = APIRouter()
PATH = "/api/household/criteria/custom"
OWNER = Depends(auth.require_role("owner"))
TEST_KEYS_MAX = 5


# ------------------------------------------------------------------------------------------------ helpers
def _etag(revision: int) -> dict:
    return settings_api._etag(revision)


def _invalid(errors: list[dict]) -> JSONResponse:
    return JSONResponse({"detail": "invalid", "errors": errors}, status_code=422)


def _enrich_on(d) -> bool:
    try:
        return bool(d.service_enabled("enrich"))
    except Exception:  # noqa: BLE001
        return False


def _main_ro():
    """appart.db read-only, None before the first collection."""
    from appart.db import connect_readonly
    path = adapter.main_db_path()
    return connect_readonly(path) if path.is_file() else None


def _app_cfg():
    """The app configuration, for the `poi` method's context; None when it cannot be read (poi answers unknown)."""
    try:
        from appart.config import load_config
        return load_config(deploy_mod.get().config_path)
    except Exception:  # noqa: BLE001
        return None


async def _write(request: Request, actor: Actor, work, status: int = 200):
    """The common frame of POST / PUT / DELETE: If-Match, body, the customcrit call, its errors."""
    want = settings_api._if_match(request)
    if want is None:
        return JSONResponse({"detail": "if_match_required"}, status_code=428)
    body = None
    if request.method != "DELETE":
        body = await settings_api._body(request)
        if isinstance(body, settings_api._Bad) or not isinstance(body, dict):
            return _invalid([{"path": "", "message": Bi("objet JSON attendu", "JSON object expected")}])
    limit = int(customcrit.conf().get("max_active", 8))
    conn = settings_api._db()
    try:
        out = work(conn, body, want, limit, actor.member_id)
    except customcrit.Stale as e:
        return settings_api._stale(e.revision)
    except customcrit.Refused as e:
        return _invalid(e.errors)
    except customcrit.Limit as e:
        return JSONResponse({"detail": "limit", "max": e.max}, status_code=409)
    except customcrit.NotFound:
        return JSONResponse({"detail": "not_found"}, status_code=404)
    finally:
        conn.close()
    settings_api._changed()
    return JSONResponse(out, status_code=status, headers=_etag(out["revision"]))


# ------------------------------------------------------------------------------------------------ disk criteria
def _folder(slug: str) -> str:
    """The folder of a criterion written on the server: criteria_dir / slug (read from the configuration, no file
    touched, critlocal not imported)."""
    try:
        return str(deploy_mod.get().path("criteria_dir") / str(slug))
    except Exception:  # noqa: BLE001 - a configuration that cannot be read: the slug alone still says which one
        return str(slug)


def _disk_rows() -> dict:
    """{id: row} of local_criteria (removed folders included), in the shape of household.read_local."""
    conn = settings_api._db()
    try:
        return {r["id"]: r for r in household_mod.read_local(conn, removed=True)}
    finally:
        conn.close()


def _disk_refusal(criterion_id) -> JSONResponse | None:
    """409 disk_criterion when `criterion_id` names a criterion written on the server, else None."""
    if not isinstance(criterion_id, str) or not criterion_id:
        return None
    row = _disk_rows().get(criterion_id)
    if row is None:
        return None
    return JSONResponse({"detail": "disk_criterion", "path": _folder(row.get("slug") or criterion_id[2:])},
                        status_code=409)


def _asks(d: dict) -> list[dict]:
    return [{"id": a.get("id"), "analyzer": a.get("analyzer"), "question": a.get("question")}
            for a in (d.get("ask") or []) if isinstance(a, dict)]


def _with_origin(entries: list[dict], household) -> list[dict]:
    """Every entry says its origin; a disk one its folder, its error and what its criterion.toml declares (mode, unit,
    curve, values, questions), each only when customcrit.entries has not set it already."""
    rows = {c.get("id"): c for c in (getattr(household, "custom", None) or [])}
    for e in entries:
        row = rows.get(e.get("id")) or {}
        cust = e.setdefault("custom", {})
        origin = row.get("origin") or cust.get("origin") or "page"
        cust.setdefault("origin", origin)
        if origin != "disk":
            continue
        d = row.get("def") if isinstance(row.get("def"), dict) else {}
        cust.setdefault("path", _folder(row.get("slug") or str(e.get("id", ""))[2:]))
        cust.setdefault("error", row.get("error"))
        for k in ("mode", "unit", "curve", "values"):
            if d.get(k) is not None:
                cust.setdefault(k, d[k])
        cust.setdefault("asks", _asks(d))
    return entries


# ------------------------------------------------------------------------------------------------ CRUD
@router.get(PATH)
def list_custom(actor: Actor = Depends(auth.current_actor)):
    d = deploy_mod.get()
    h = household_mod.load(d)
    body = {"criteria": _with_origin(customcrit.entries(h, d), h), "limit": int(customcrit.conf().get("max_active", 8)),
            "enrich": _enrich_on(d), "revision": int(h.revision or 0)}
    return JSONResponse(body, headers=_etag(int(h.revision or 0)))


@router.post(PATH, status_code=201)
async def post_custom(request: Request, actor: Actor = OWNER):
    return await _write(request, actor, lambda conn, body, want, limit, by: customcrit.add(
        conn, body, by, expect_revision=want, max_active=limit), status=201)


@router.put(PATH + "/{criterion_id}")
async def put_custom(criterion_id: str, request: Request, actor: Actor = OWNER):
    refused = _disk_refusal(criterion_id)
    if refused is not None:
        return refused
    return await _write(request, actor, lambda conn, body, want, limit, by: customcrit.update(
        conn, criterion_id, body, by, expect_revision=want, max_active=limit))


@router.delete(PATH + "/{criterion_id}")
async def delete_custom(criterion_id: str, request: Request, actor: Actor = OWNER):
    refused = _disk_refusal(criterion_id)
    if refused is not None:
        return refused
    return await _write(request, actor, lambda conn, body, want, limit, by: customcrit.archive(
        conn, criterion_id, by, expect_revision=want))


# ------------------------------------------------------------------------------------------------ trials
def _trial_crit(body: dict) -> tuple[dict | None, list, list[dict]]:
    """(criterion, keys, errors) of a trial body: a criterion's fields plus `keys` (5 listing keys at most)."""
    body = dict(body)
    keys = body.pop("keys", None)
    errs = []
    if keys is not None and (not isinstance(keys, list) or len(keys) > TEST_KEYS_MAX
                             or not all(isinstance(k, str) and ":" in k for k in keys)):
        errs.append({"path": "keys", "message": Bi(f"liste de {TEST_KEYS_MAX} clés d'annonce au plus (source:identifiant)",
                                      f"list of at most {TEST_KEYS_MAX} listing keys (source:identifier)")})
    for k in ("id", "state", "position"):
        body.pop(k, None)
    if isinstance(body.get("phrase"), str) and not body.get("label"):
        body["label"] = body["phrase"][:customcrit.LABEL_MAX]
    clean, more = customcrit.clean_fields(body)
    errs += more
    if errs:
        return None, [], errs
    crit = {"id": "x_essai", "label": clean["label"], "phrase": clean["phrase"], "answer": clean["answer"],
            "polarity": clean["polarity"], "method": clean["method"], "spec": clean["spec"]}
    crit["version"] = customcrit.version(crit)
    return crit, keys or [], []


def _public_rows(rows: list[dict]) -> list[dict]:
    keep = ("key", "title", "value", "score", "confidence", "evidence", "note", "state")
    return [{k: r.get(k) for k in keep} for r in rows]


def _today_tests(conn) -> int:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    r = conn.execute("SELECT COUNT(*) FROM jobs WHERE kind = 'criteria-test' AND requested_at >= ?", (day,)).fetchone()
    return int(r[0])


@router.post(PATH + "/test")
async def post_test(request: Request, actor: Actor = OWNER):
    body = await settings_api._body(request)
    if isinstance(body, settings_api._Bad) or not isinstance(body, dict):
        return _invalid([{"path": "", "message": Bi("objet JSON attendu", "JSON object expected")}])
    refused = _disk_refusal(body.get("id"))                     # a criterion written on the server is never tried here
    if refused is not None:
        return refused
    crit, keys, errs = _trial_crit(body)
    if errs:
        return _invalid(errs)
    c = customcrit.conf()
    d = deploy_mod.get()
    out = {"version": crit["version"], "state": "done", "job": None, "results": []}
    if crit["method"] == "model" and not _enrich_on(d):
        return JSONResponse({**out, "state": "unavailable", "unavailable_reason": "enrich_disabled"},
                            headers={"Cache-Control": "no-store"})
    main = _main_ro()
    if main is None:
        return JSONResponse(out, headers={"Cache-Control": "no-store"})
    try:
        ids = (customcrit.ids_of_keys(main, keys) if keys
               else customcrit.sample_ids(main, crit, int(c.get("test_sample", 5))))[:TEST_KEYS_MAX]
        if crit["method"] != "model":
            out["results"] = _public_rows(customcrit.trial_plain(main, crit, ids, _app_cfg()))
            return JSONResponse(out, headers={"Cache-Control": "no-store"})
        rows = customcrit.trial_rows(main, crit, ids)
    finally:
        main.close()
    out["results"] = _public_rows(rows)
    if not any(r["state"] == "pending" for r in rows):          # every answer already there under this version
        return JSONResponse(out, headers={"Cache-Control": "no-store"})
    payload = {"version": crit["version"], "criterion": crit, "listing_ids": ids}
    conn = settings_api._db()
    try:
        pending = conn.execute("SELECT id FROM jobs WHERE dedup_key = ? AND state IN ('pending', 'running') "
                               "ORDER BY id DESC LIMIT 1",
                               (jobs_mod.dedup_key("criteria-test", payload),)).fetchone()
        if pending is not None:
            jid = pending[0]
        else:
            if _today_tests(conn) >= int(c.get("tests_per_day", 20)):
                return JSONResponse({"detail": "tests_per_day"}, status_code=429)
            jid = jobs_mod.enqueue(conn, "criteria-test", payload, actor.member_id)
    finally:
        conn.close()
    return JSONResponse({**out, "state": "pending", "job": {"id": jid, "kind": "criteria-test"}},
                        headers={"Cache-Control": "no-store"})


@router.get(PATH + "/test")
def get_test(version: str = "", actor: Actor = OWNER):
    conn = settings_api._db()
    try:
        r = conn.execute("SELECT id, payload, state, error FROM jobs WHERE kind = 'criteria-test' AND dedup_key = ? "
                         "ORDER BY id DESC LIMIT 1", (jobs_mod.dedup_key("criteria-test", {"version": version}),)
                         ).fetchone()
    finally:
        conn.close()
    if r is None:
        return JSONResponse({"detail": "not_found"}, status_code=404)
    payload = json.loads(r["payload"])
    crit = dict(payload.get("criterion") or {}, version=version)
    main = _main_ro()
    try:
        rows = customcrit.trial_rows(main, crit, payload.get("listing_ids") or []) if main is not None else []
    finally:
        if main is not None:
            main.close()
    out = {"version": version, "job": {"id": r["id"], "kind": "criteria-test"}, "results": _public_rows(rows)}
    if r["state"] in ("pending", "running"):
        out["state"] = "pending"
    elif r["state"] == "failed":
        out.update(state="failed", error=(r["error"] or "")[:200])
    else:
        out["state"] = "done"
    return JSONResponse(out, headers={"Cache-Control": "no-store"})
