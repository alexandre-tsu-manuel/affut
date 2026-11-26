"""The evaluation run of the household's criteria, both origins (docs/ARCHITECTURE.md §8.6).

    critrun.run(cfg, criterion_id=None, limit=None, retry_failed=False, dry_run=False) -> dict

1. critlocal.sync (folders -> local_criteria); 2. analyzers without a model on every active listing; 3. analyzers
with a model within the budgets ([criteria] per_run_cap text calls, photo_per_run_cap photos and plan calls,
calls_per_day for all, counted in analyzer_calls), listings passing the household's cuts first, most recent first
(photos and plan questions are asked to those listings only); 4. `evaluate` of each listing whose non-optional
questions are settled, then `consolidate`; the values go to criteria_evals (only when they changed).

A page criterion is a criterion with one question whose fingerprint is its version: its answer IS its value (the
same rows as before). A disk criterion is read from its folder, never from a database row: its module is imported
by critlocal.load_module(..., allow_code=True), only here and in customcli. A criterion never fails the run: a module
that raises gives `failed` rows, twenty failures in a row suspend it for the run.

Without a model ([enrich] enabled = false): the criteria whose non-optional questions need no model are evaluated,
the others are left alone (served `available: false`, `unavailable_reason: "enrich_disabled"` by customcrit.entries);
an optional model question is answered unknown, reason model_off.
"""
from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timezone
from types import MappingProxyType

from . import analyzers as an, critapi

log = logging.getLogger("appart.critrun")

FAILURES_IN_A_ROW = 20
_SAME = ("status", "value", "score", "num", "cat", "confidence", "evidence", "input_hash", "error")
# listing columns never passed to a module as `fields` (long texts and raw payloads)
_NOT_FIELDS = ("description", "title", "photos", "payload", "raw", "url", "photos_remote")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------------------------------------------ plans
def plan_of(c: dict, folder: dict | None = None, module=None) -> dict:
    """What the run needs of one criterion: {id, version, origin, method, answer, values, params, asks, module,
    bound, crit}. `folder` (disk): the validated folder of critlocal, authoritative over the database row."""
    from . import customcrit as cc
    if folder is not None:
        d = folder["def"]
        c = dict(c, version=folder["version"], answer=d.get("answer") or "tri", origin="disk", **{"def": d})
    asks = cc.asks_of(c)
    d = c.get("def") or {}
    return {"id": c["id"], "version": c["version"], "origin": c.get("origin", "page"), "method": c.get("method"),
            "answer": c.get("answer") or "tri", "values": d.get("values") or {}, "params": d.get("params") or {},
            "asks": asks, "module": module, "bound": any(a["analyzer"] in an.MODEL_ANALYZERS for a in asks),
            "needs_model": any(a["analyzer"] in an.MODEL_ANALYZERS and not a.get("optional") for a in asks),
            "crit": c}


def disk_plans(cfg, crits: list[dict], allow_code: bool = True) -> tuple[list[dict], dict]:
    """(plans, {id: error}) of the disk criteria among `crits`, from their folders (module imported)."""
    from . import critlocal
    plans, errors = [], {}
    if not any(c.get("origin") == "disk" for c in crits):
        return plans, errors
    try:
        folders = {f["id"]: f for f in critlocal.folders(cfg)}
    except Exception as e:  # noqa: BLE001 - refused or unreadable: no disk criterion this run
        log.warning("criteria folders not usable (%s: %s)", type(e).__name__, str(e)[:200])
        return plans, {c["id"]: f"criteria_dir: {str(e)[:200]}" for c in crits if c.get("origin") == "disk"}
    for c in crits:
        if c.get("origin") != "disk":
            continue
        f = folders.get(c["id"])
        if c.get("error") or not c.get("version"):
            errors[c["id"]] = c.get("error") or "invalid"         # as sync found it (limits, collision...)
            continue
        if f is None:
            errors[c["id"]] = "absent from disk"
            continue
        if f["errors"] or f["version"] != c["version"]:
            errors[c["id"]] = f["errors"][0]["message"] if f["errors"] else "changed since the last sync"
            continue
        mod = None
        if (f["def"].get("value") or {}).get("module"):
            try:
                mod = critlocal.load_module(f, allow_code=allow_code)
            except Exception as e:  # noqa: BLE001 - the installer's code: never fails the run
                errors[c["id"]] = f"module: {type(e).__name__}: {str(e)[:200]}"
                continue
        plans.append(plan_of(c, f, mod))
    return plans, errors


def cut_ids(conn, cfg) -> set[int]:
    """Active listings inside the household's cuts (features.gallery.eligible: household.thresholds("display")): the
    first served, and the only ones asked photos and plan questions."""
    try:
        from .features.gallery import eligible
        return {r["id"] for r in eligible(conn, getattr(cfg, "household", None))}
    except Exception as e:  # noqa: BLE001 - no household readable: no listing is prioritised, no photo is asked
        log.warning("household cuts not readable for the criteria (%s)", type(e).__name__)
        return set()


# ------------------------------------------------------------------------------------------------ budgets
def calls_today(conn) -> int:
    try:
        r = conn.execute("SELECT COALESCE(SUM(n), 0) FROM analyzer_calls WHERE day = ?", (_today(),)).fetchone()
        return int(r[0] or 0)
    except Exception:  # noqa: BLE001 - an older database without the table
        return 0


def count_call(conn, analyzer: str) -> None:
    conn.execute("INSERT INTO analyzer_calls(day, analyzer, n) VALUES (?, ?, 1) "
                 "ON CONFLICT(day, analyzer) DO UPDATE SET n = n + 1", (_today(), analyzer))


def purge_answers(conn, keep_fps, days: int = 30) -> int:
    """analyzer_answers rows computed more than `days` ago whose fingerprint no criterion asks any more."""
    from datetime import timedelta
    limit = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = sorted(set(keep_fps))
    sql = "DELETE FROM analyzer_answers WHERE computed_at < ?"
    if keep:
        sql += f" AND ask_fp NOT IN ({','.join('?' * len(keep))})"
    try:
        n = conn.execute(sql, [limit, *keep]).rowcount
    except Exception:  # noqa: BLE001
        return 0
    conn.commit()
    return n


# ------------------------------------------------------------------------------------------------ module side
def _dest_of(conn) -> dict:
    """{listing_id: {destination id: minutes}} of features_dest."""
    from .customcrit import _minutes_of, _tables
    out: dict = {}
    if "features_dest" not in _tables(conn):
        return out
    for lid, did, data in conn.execute("SELECT listing_id, destination_id, data FROM features_dest"):
        try:
            m = _minutes_of(json.loads(data or "null"))
        except ValueError:
            continue
        if m is not None:
            out.setdefault(lid, {})[did] = m
    return out


def to_listing(l: dict, pics: list[dict] | None = None, dest: dict | None = None) -> critapi.Listing:
    """The read-only critapi.Listing of one listing row (customcrit.load_listings): copies, never a file path."""
    try:
        from .features.home import source_facts
        facts = {k: v for k, v in source_facts(l).items() if v not in (None, [], "")}
    except Exception:  # noqa: BLE001 - an unreadable payload: no source fact
        facts = {}
    fields = {k: v for k, v in l.items() if not k.startswith("_") and k not in _NOT_FIELDS
              and isinstance(v, (str, int, float, bool, type(None)))}
    pics = pics or []
    dup = l.get("_dup")                                         # customcrit.group_rows
    plan = None
    plans = an.plan_items(pics, l) if pics else []
    if plans and isinstance(plans[0].get("info"), dict):
        plan = {k: plans[0]["info"][k] for k in ("surface", "rooms", "lot", "floor") if k in plans[0]["info"]}
    return critapi.Listing(
        id=int(l["id"]), key=f"{l.get('source')}:{l.get('source_id')}", deal=l.get("deal") or "rent",
        title=l.get("title") or "", description=l.get("description") or "", fields=critapi.frozen(fields),
        facts=critapi.frozen(facts), features=critapi.frozen(l.get("_features") or {}),
        dest=critapi.frozen(dest or {}), sheet=critapi.frozen(l["_sheet"]) if l.get("_sheet") is not None else None,
        photos=tuple(critapi.Photo(p["n"], p.get("kind"), p.get("file") is not None) for p in pics),
        plan=critapi.frozen(plan) if plan else None, flat=dup.get("flat") if dup else None,
        group=critapi.frozen({"id": dup["group"], "kind": dup["kind"]}) if dup else None,
        programme=critapi.frozen(dict(l["_programme"])) if l.get("_programme") else None,
        legacy=critapi.frozen(dict(l["_legacy"])) if l.get("_legacy") else None)


def check_result(answer: str, values: dict, res) -> dict:
    """A module's Result as a criteria_evals row (§8.4): type matching `answer`, an enum value among `[values]`,
    a finite number, confidence 0..1, evidence of 200 characters without control characters; else `failed`,
    error bad_result."""
    bad = {"status": "failed", "value": None, "score": None, "num": None, "cat": None, "confidence": None,
           "evidence": None, "error": "bad_result"}
    if not isinstance(res, critapi.Result):
        return bad
    conf = res.confidence
    if not an._finite(conf) or not 0 <= conf <= 1 or not isinstance(res.evidence, str):
        return bad
    ev = critapi._clean(res.evidence)
    out = {"status": "ok", "value": "unknown", "score": None, "num": None, "cat": None, "confidence": float(conf),
           "evidence": ev, "error": None}
    v = res.value
    if v is None:
        return dict(out, confidence=0.0)
    if answer == "tri":
        if not isinstance(v, bool):
            return bad
        return dict(out, value="yes" if v else "no", score=1.0 if v else 0.0)
    if answer == "scale":
        if not an._finite(v) or not 0 <= v <= 1:
            return bad
        return dict(out, value="yes" if v >= 0.5 else "no", score=float(v))
    if answer == "number":
        if not an._finite(v):
            return bad
        return dict(out, value="yes", num=float(v))
    if answer == "enum":
        if not isinstance(v, str) or (values and v not in values):
            return bad
        return dict(out, value="yes", cat=v)
    return bad


def _unknown_why(r: dict | None) -> str:
    return r.get("reason") or "" if r else ""


# ------------------------------------------------------------------------------------------------ the run
def run(cfg, criterion_id: str | None = None, limit: int | None = None, retry_failed: bool = False,
        dry_run: bool = False) -> dict:
    """Evaluate what is missing (§8.6): `python -m appart criteria eval` and the job criteria-eval. Active
    listings, most recent first (`limit`: the first N). Returns {"evaluated", "failed", "calls", "planned_calls",
    "model_listings", "stopped", "by_criterion", "by_analyzer", "errors", "synced", "purged"}. LLMStop stops the
    model calls (nothing stored of the call it interrupted). `dry_run`: no sync, no write, no call; `by_analyzer`
    gives per analyzer {listings, calls, this_run, remaining, days}."""
    from . import customcrit as cc, llm
    from .db import connect
    c = cc.conf(cfg)
    out = {"evaluated": 0, "calls": 0, "planned_calls": 0, "model_listings": 0, "failed": 0, "stopped": None,
           "by_criterion": {}, "by_analyzer": {}, "errors": {}, "synced": None}
    if not dry_run:
        try:
            from . import critlocal
            out["synced"] = critlocal.sync(cfg, enqueue=False)
        except Exception as e:  # noqa: BLE001 - a broken folder never fails the run
            log.warning("criteria sync failed (%s: %s)", type(e).__name__, str(e)[:200])
    h = cc.household_now(cfg)
    crits = [x for x in cc.criteria_of(h, criterion_id) if x.get("version") or x.get("origin") == "disk"]
    out["by_criterion"] = {x["id"]: 0 for x in crits}
    conn = connect(cfg.db_path)
    try:
        if not dry_run and criterion_id is None:
            every = cc.criteria_of(h, active_only=False)
            out["purged"] = cc.purge(conn, [x["version"] for x in every if x.get("version")])
            purge_answers(conn, [a["fp"] for x in every for a in cc.asks_of(x)])
        plans = [plan_of(x) for x in crits if x.get("origin", "page") == "page"]
        more, errors = disk_plans(cfg, crits)
        plans += more
        out["errors"].update(errors)
        if not plans:
            return out
        model_on = llm.enabled(cfg)
        listings = cc.load_listings(conn, limit=limit)
        inside = cut_ids(conn, cfg)
        listings.sort(key=lambda l: 0 if l["id"] in inside else 1)     # stable: most recent first in each part
        ctx = cc.Ctx(conn, cfg)
        asks: dict = {}                                                # fp -> ask (the first asker's)
        unless: dict = {}                                              # fp -> [[fp...] per asker]
        for p in plans:
            ids = {a["id"]: a["fp"] for a in p["asks"]}
            for a in p["asks"]:
                if a["fp"] not in asks:
                    asks[a["fp"]] = dict(a, prompt_id=a["id"] if p["origin"] == "page" else f"{p['id']}__{a['id']}")
                unless.setdefault(a["fp"], []).append([ids[i] for i in a.get("unless_known") or [] if i in ids])
        existing = an.stored(conn, asks)
        answers: dict = {}
        now = _now()

        # 2. analyzers without a model, every listing (recomputed in seconds, stored when changed)
        for fp, a in asks.items():
            if a["analyzer"] not in an.PLAIN_ANALYZERS:
                continue
            for l in listings:
                r = an.plain(a, l, ctx)
                answers[(l["id"], fp)] = r
                old = existing.get((l["id"], fp))
                if not dry_run and (old is None or any(old.get(k) != r.get(k) for k in
                                                       ("status", "value", "score", "num", "choice", "evidence",
                                                        "input_hash", "reason"))):
                    an.store(conn, l["id"], fp, a["analyzer"], r, None, now)
        if not dry_run:
            conn.commit()

        # 3. analyzers with a model: what is valid in the cache, what is pending
        model_fps = [fp for fp, a in asks.items() if a["analyzer"] in an.MODEL_ANALYZERS]
        pending: dict = {}                                            # (listing id, fp) -> ask, pending a call
        for l in listings:
            for fp in model_fps:
                a = asks[fp]
                if not model_on and not dry_run:
                    answers[(l["id"], fp)] = an.row("unknown", reason="model_off")
                if l.get("_sheet") is None:
                    continue                                          # not enriched: not evaluated
                old = existing.get((l["id"], fp))
                h_ = l.get("_enrich_hash") or ""
                if old is not None and old["input_hash"] == h_ and (old["status"] == "ok" or not retry_failed):
                    answers[(l["id"], fp)] = old
                    continue
                if a["analyzer"] != "text" and l["id"] not in inside:
                    continue                                          # photos only inside the cuts
                pending[(l["id"], fp)] = a
        by_id = {l["id"]: l for l in listings}
        text_todo: dict = {}
        photo_todo: dict = {}
        for (lid, fp), a in pending.items():
            if a["analyzer"] == "text":
                if not _skip(a, lid, unless, answers, asks):
                    text_todo.setdefault(lid, []).append(a)
            else:
                photo_todo.setdefault((lid, a.get("select") or ("plan" if a["analyzer"] == "plan" else "photos")),
                                      []).append(a)
        size = max(1, int(c.get("batch_size", 5)))
        text_ids = [l["id"] for l in listings if l["id"] in text_todo]
        batches = [text_ids[i:i + size] for i in range(0, len(text_ids), size)]
        cap = max(0, int(c.get("per_run_cap", 20)))
        pcap = max(0, int(c.get("photo_per_run_cap", 10)))
        per_day = max(0, int(c.get("calls_per_day", 150)))
        day_left = max(0, per_day - calls_today(conn))
        out["model_listings"] = len({lid for lid, _ in pending})
        n_photo = len(photo_todo)
        out["planned_calls"] = min(len(batches), cap, day_left) + min(n_photo, pcap,
                                                                       max(0, day_left - min(len(batches), cap)))
        for name, calls, per_run in (("text", len(batches), cap), ("photos", n_photo, pcap)):
            this = min(calls, per_run, day_left)
            out["by_analyzer"][name] = {"listings": len(text_ids) if name == "text" else len({k[0] for k in photo_todo}),
                                        "calls": calls, "this_run": this, "remaining": calls - this,
                                        "days": math.ceil(calls / per_day) if per_day and calls else 0}
        if dry_run:
            return out
        if pending and not model_on:
            out["stopped"] = llm.DISABLED
        min_conf = float(c.get("min_confidence", 0.4))
        max_chars = int(c.get("max_description_chars", 6000))
        stop = not model_on
        # 3a. text: five listings per call, all their pending text questions
        for batch in batches:
            if stop:
                break
            if out["calls"] >= cap:
                out["stopped"] = f"plafond de {cap} appels atteint"
                break
            if day_left <= 0:
                out["stopped"] = f"plafond quotidien de {per_day} appels atteint"
                break
            items = []
            for i, lid in enumerate(batch, 1):
                l = by_id[lid]
                crits_ = [dict(a, id=a["prompt_id"]) for a in text_todo[lid]]
                items.append({"ref": f"L{i}", "listing_id": lid, "doc": an.listing_data(l, f"L{i}", max_chars),
                              "crits": crits_, "hash": l.get("_enrich_hash") or "", "asks": text_todo[lid]})
            try:
                got, error, model = an.ask_text(cfg, items, min_conf)
            except llm.LLMStop as e:
                out["stopped"] = str(e)[:200] or "stop"
                stop = True
                break
            out["calls"] += 1
            day_left -= 1
            count_call(conn, "text")
            _keep(conn, out, answers, items, got, error, model or c.get("model"), "text")
        # 3b. photos and plan: one listing per call and per `select`
        n_calls = 0
        for (lid, select), todo in photo_todo.items():
            if stop:
                break
            l = by_id[lid]
            todo = [a for a in todo if not _skip(a, lid, unless, answers, asks)]
            todo = [a for a in todo if not _waits(a, lid, unless, answers)]
            if not todo:
                continue
            n_max = min(int(c.get("max_photos", 4)), max(int(a.get("max_photos") or 4) for a in todo))
            files = an.pick_photos(cfg, conn, l, select, n_max)
            if not files:
                why = "no_plan" if select == "plan" else "no_photo"
                for a in todo:
                    answers[(lid, a["fp"])] = an.row("unknown", reason=why, input_hash=l.get("_enrich_hash") or "")
                continue
            if n_calls >= pcap:
                out["stopped"] = out["stopped"] or f"plafond de {pcap} appels photo atteint"
                break
            if day_left <= 0:
                out["stopped"] = out["stopped"] or f"plafond quotidien de {per_day} appels atteint"
                break
            crits_ = [dict(a, id=a["prompt_id"]) for a in todo]
            try:
                got, error, model = an.ask_photos(cfg, l, crits_, files, select, min_conf)
            except llm.LLMStop as e:
                out["stopped"] = str(e)[:200] or "stop"
                stop = True
                break
            n_calls += 1
            out["calls"] += 1
            day_left -= 1
            count_call(conn, "plan" if select == "plan" else "photos")
            item = {"listing_id": lid, "hash": l.get("_enrich_hash") or "", "crits": crits_, "asks": todo}
            _keep(conn, out, answers, [item], got, error, model or c.get("model"), todo[0]["analyzer"])
        conn.commit()
        # unless_known questions not asked because another answer is known: unknown, settled
        for (lid, fp), a in pending.items():
            if (lid, fp) not in answers and _skip(a, lid, unless, answers, asks):
                answers[(lid, fp)] = an.row("unknown", reason="unknown", input_hash=by_id[lid].get("_enrich_hash") or "")

        # 4. the values
        _evaluate(conn, cfg, c, plans, listings, answers, model_on, out)
        return out
    finally:
        conn.close()


def _keep(conn, out, answers, items, got, error, model, analyzer) -> None:
    """Store the answers of one call (failed rows for the whole call on error)."""
    now = _now()
    for b in items:
        for a, x in zip(b["asks"], b["crits"]):
            if error is not None:
                r = an.failed_row(error, b["hash"])
            else:
                g = got[(b["listing_id"], x["id"])]
                r = an.row(g["value"], score=g["score"], num=g.get("num"), choice=g.get("choice"),
                           confidence=g["confidence"], evidence=g["evidence"], error=g.get("error"),
                           input_hash=b["hash"])
            r["model"] = model
            answers[(b["listing_id"], a["fp"])] = r
            an.store(conn, b["listing_id"], a["fp"], a["analyzer"], r, model, now)
    conn.commit()
    if error is not None:
        log.warning("criteria %s call failed: %s", analyzer, str(error)[:200])


def _skip(a, lid, unless, answers, asks) -> bool:
    """Every criterion asking this question lists `unless_known` questions, and one of them is known."""
    lists = unless.get(a["fp"]) or [[]]
    if any(not fps for fps in lists):
        return False
    return all(any(an.known(answers.get((lid, fp)), asks[fp]["answer"]) for fp in fps) for fps in lists)


def _waits(a, lid, unless, answers) -> bool:
    """An `unless_known` question whose other answers are not settled yet waits (no call this run)."""
    lists = unless.get(a["fp"]) or [[]]
    if any(not fps for fps in lists):
        return False
    return any(answers.get((lid, fp)) is None for fps in lists for fp in fps)


def _evaluate(conn, cfg, c, plans, listings, answers, model_on, out) -> None:
    """Step 4: the value of each criterion for each listing whose non-optional questions are settled, then
    `consolidate`; criteria_evals rows written when they changed."""
    from . import customcrit as cc
    budget = float(c.get("module_seconds", 120))
    spent = 0.0
    existing = cc._existing(conn, {p["version"] for p in plans})
    dest = None
    pics_of: dict = {}
    views: dict = {}
    by_id = {l["id"]: l for l in listings}
    now = _now()
    for p in plans:
        if p["needs_model"] and not model_on:
            continue                                            # served available: false (enrich_disabled)
        mod = p["module"]
        rows: dict = {}
        results: dict = {}
        in_a_row = 0
        for l in listings:
            lid = l["id"]
            got = {a["id"]: answers.get((lid, a["fp"])) for a in p["asks"]}
            ans = {a["id"]: an.as_answer(got[a["id"]], a["answer"]) for a in p["asks"]}
            if not all(ans[a["id"]].settled for a in p["asks"] if not a.get("optional")):
                continue                                        # not evaluated yet: key absent from the page
            ihash = (l.get("_enrich_hash") or "") if p["bound"] else None
            if mod is None:
                if not p["asks"]:
                    continue
                a = p["asks"][0]
                r = got[a["id"]]
                if r is None or (p["origin"] == "page" and r.get("reason") == "no_text"):
                    continue                                    # a page keyword criterion, no description
                row = {"status": r["status"], "value": r.get("value"), "score": r.get("score"), "num": r.get("num"),
                       "cat": r.get("choice"), "confidence": r.get("confidence"), "evidence": r.get("evidence"),
                       "error": r.get("error"), "model": r.get("model")}
                if row["status"] == "ok" and not an.known(r, p["answer"]):
                    row.update(value="unknown", score=None, num=None, cat=None)
                row["input_hash"] = ihash if ihash is not None else r.get("input_hash") or ""
                rows[lid] = row
                continue
            if spent >= budget:
                out["errors"][p["id"]] = f"module_seconds: {int(budget)} s spent, the rest waits for the next run"
                break
            if dest is None:
                dest = _dest_of(conn)
            if lid not in pics_of:
                pics_of[lid] = an.gallery(cfg, conn, l)
            if lid not in views:
                views[lid] = to_listing(l, pics_of[lid], dest.get(lid))
            t0 = time.monotonic()
            try:
                res = mod.evaluate(views[lid], MappingProxyType(ans), critapi.frozen(p["params"]))
                row = check_result(p["answer"], p["values"], res)
                in_a_row = 0 if row["status"] == "ok" else in_a_row + 1
                if row["status"] == "ok":
                    results[lid] = res
            except Exception as e:  # noqa: BLE001 - the installer's code: a failed row, never a failed run
                row = {"status": "failed", "value": None, "score": None, "num": None, "cat": None,
                       "confidence": None, "evidence": None, "error": f"{type(e).__name__}: {e}"[:300]}
                in_a_row += 1
            spent += time.monotonic() - t0
            row["input_hash"] = ihash if ihash is not None else ""
            rows[lid] = row
            if in_a_row >= FAILURES_IN_A_ROW:
                out["errors"][p["id"]] = f"suspended for this run after {FAILURES_IN_A_ROW} failures in a row"
                log.warning("criterion %s suspended for this run (%s)", p["id"], row.get("error"))
                break
        if mod is not None and hasattr(mod, "consolidate") and results and p["id"] not in out["errors"]:
            try:
                seen = {i: views[i] for i in results}
                more = cc.relatives(conn, results)                 # the other publications and lots, any status
                todo = [i for i in more if i not in views]
                found = {i: by_id[i] for i in todo if i in by_id}
                found.update({x["id"]: x for x in cc.load_listings(conn, ids=[i for i in todo if i not in by_id])})
                if found and dest is None:
                    dest = _dest_of(conn)
                for i, x in found.items():
                    views[i] = to_listing(x, an.gallery(cfg, conn, x), dest.get(i))
                seen.update({i: views[i] for i in more if i in views})
                t0 = time.monotonic()
                new = mod.consolidate(MappingProxyType(dict(results)), MappingProxyType(seen),
                                      critapi.frozen(p["params"]))
                spent += time.monotonic() - t0
                for lid, res in dict(new or {}).items():
                    if lid in results and lid in rows:
                        rows[lid] = dict(check_result(p["answer"], p["values"], res),
                                         input_hash=rows[lid]["input_hash"])
            except Exception as e:  # noqa: BLE001
                out["errors"][p["id"]] = f"consolidate: {type(e).__name__}: {str(e)[:200]}"
        method = p["method"] if p["origin"] == "page" else (p["crit"].get("method") or "module")
        for lid, row in rows.items():
            old = existing.get((lid, p["version"]))
            if old is not None and all(old.get(k) == row.get(k) for k in _SAME):
                continue
            cc._write(conn, lid, p["version"], method, row, row.get("model"), now)
            if row["status"] == "ok":
                out["evaluated"] += 1
            else:
                out["failed"] += 1
            out["by_criterion"][p["id"]] = out["by_criterion"].get(p["id"], 0) + 1
        conn.commit()
