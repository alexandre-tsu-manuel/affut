"""Cross-site re-check: a listing is only withdrawn when it is withdrawn everywhere.

Owner's rule: "I only want to consider a listing removed if it is removed everywhere. When a listing is removed
somewhere, the check must be launched on the other sites."

Trigger (`enqueue`): a publication of a flat that is `missing` or `removed` (any source, any evidence; never the
rows set aside as out of scope). Every OTHER publication of the same flat that is not removed gets one request in
`recheck_queue` per trigger event (trigger listing, its status, its missing_since / removed_at). "Same flat" =
same `listing_dups.group_id` AND same `flat_id`: in a group of kind `lots` the twin lots are other flats and are
never asked. The function reads the current state, so it is idempotent and also takes the backlog.

Execution, by channel (decided when the request is made):
  server   bienici, inli, cdchabitat, jinka: `run_source` asks the source itself with its own `check_removed` (the
           detail path of the normal removal machine, same polite client), at most `[recheck] max_per_source_per_run`
           publications per run, oldest request first, and applies the normal lifecycle (store.mark_seen /
           store.apply_removals with the source's own evidence).
  browser  leboncoin, seloger, pap: the server never requests these sites. The pending requests are read by the
           dashboard (web/dash/capture.py), which puts the publication at the top of `api/capture/todo`; the capture or
           the `gone` event of the owner's browser then follows the normal path and `settle` closes the request.
  none     a browser-fed row without an ad address to open (mail-only placeholder): closed at once, outcome
           `uncheckable`. See readlayer (`flat_state` "unknown") for how such rows count.

SCHEMA.md "Cross-site re-check".

The read layer imports this module (`uncheckable`, the defaults): nothing at module level may need more than the
standard library and what appart/readlayer.py already imports (the dashboard's environment has no HTTP client).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from .config import Config
from .db import MAIL_SOURCES, utcnow
from .store import OUT_OF_SCOPE, Check, apply_removals, mark_seen

log = logging.getLogger("appart.recheck")

SERVER_SOURCES = ("bienici", "inli", "cdchabitat", "jinka")
DEFAULTS = {"max_per_source_per_run": 30,      # server channel: publications asked per source and run
            "fresh_hours": 3.0,                # ... not asked when the source itself confirmed it online this recently
            "max_attempts": 5,                 # ... inconclusive answers before the request is closed as such
            "max_errors_per_run": 3,           # ... consecutive network errors that stop a source for the run
            "browser_retry_hours": 12.0,       # browser channel: one opening per publication and 12 h (web/dash/capture.py)
            "placeholder_unknown_days": 7.0}   # read layer: an uncheckable row not seen for this long is "état inconnu"
TS = "%Y-%m-%dT%H:%M:%SZ"


ENABLED_DEFAULT = True


def enabled(cfg: Config | None) -> bool:
    """Kill switch of the step run by `collect`: `[recheck] enabled = false` (the `recheck` command still works)."""
    return bool((((cfg.raw if cfg is not None else {}) or {}).get("recheck", {}) or {}).get("enabled", ENABLED_DEFAULT))


def conf(cfg: Config | None) -> dict:
    raw = ((cfg.raw if cfg is not None else {}) or {}).get("recheck", {}) or {}
    return {k: type(v)(raw.get(k, v)) for k, v in DEFAULTS.items()}


def _hours(a: str | None, b: str) -> float | None:
    """Hours from `a` to `b` (ISO, UTC); None when `a` is absent or unreadable."""
    try:
        return (datetime.strptime(b[:19] + "Z", TS) - datetime.strptime(a[:19] + "Z", TS)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


PLACEHOLDER = "img-"         # = mail.PLACEHOLDER: id of a SeLoger row known only by a picture of an alert e-mail
SITE_DOMAINS = {"leboncoin": "leboncoin.fr", "seloger": "seloger.com", "pap": "pap.fr"}     # = captures.SITE_DOMAINS


def uncheckable(source: str, source_id, url) -> bool:
    """True for a row of a browser-fed site that nothing can check: no address of an ad page of its site (the SeLoger
    rows known from a picture of an alert e-mail only, id `img-…`, whose only address is a tracking link).
    Checkable = a real id and an https address with a path on the site itself (`domain` or `www.domain`; a tracking
    host such as click.by.seloger.com is not one).
    (Standard library only: the dashboard's environment imports this through the read layer.)"""
    if source not in MAIL_SOURCES:
        return False
    sid = str(source_id or "")
    if not sid or sid.startswith(PLACEHOLDER) or not url:
        return True
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str(url).strip())
        host = (u.hostname or "").lower()
    except ValueError:
        return True
    domain = SITE_DOMAINS.get(source)
    return not (domain and u.scheme == "https" and host in (domain, "www." + domain) and u.path.strip("/"))


def reason_for(site: str, status: str, at: str | None) -> str:
    try:
        day = datetime.strptime((at or "")[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        day = at or "date inconnue"
    what = "a été retirée" if status == "removed" else "n'est plus visible"
    return f"une autre publication de ce logement {what} ({site}, {day})"


# ---- trigger -----------------------------------------------------------------------------------------------------
PAIRS_SQL = f"""
SELECT t.id AS trigger_id, t.source AS trigger_site, t.status AS trigger_status,
       COALESCE(t.removed_at, t.missing_since) AS trigger_at,
       l.id AS listing_id, l.source, l.source_id, l.url, l.status, d.group_id, d.flat_id
FROM listings t
JOIN listing_dups dt ON dt.listing_id = t.id
JOIN dup_groups g ON g.group_id = dt.group_id
JOIN listing_dups d ON d.group_id = dt.group_id AND d.listing_id != t.id
     AND (d.flat_id = dt.flat_id OR (d.flat_id IS NULL AND dt.flat_id IS NULL AND g.kind = 'same'))
JOIN listings l ON l.id = d.listing_id
WHERE t.status IN ('missing', 'removed') AND COALESCE(t.removal_evidence, '') != '{OUT_OF_SCOPE}'
  AND l.status IN ('active', 'missing')
ORDER BY trigger_at, t.id, l.id
"""


def mixed_flats(conn) -> dict:
    """Backlog figures: flats that hold at least one missing / removed publication and at least one not removed."""
    flats, removed_flats, pubs = set(), set(), {}
    for r in conn.execute(PAIRS_SQL):
        flats.add((r["group_id"], r["flat_id"]))
        if r["trigger_status"] == "removed":
            removed_flats.add((r["group_id"], r["flat_id"]))
        pubs[r["listing_id"]] = r["source"]
    by_source: dict[str, int] = {}
    for s in pubs.values():
        by_source[s] = by_source.get(s, 0) + 1
    return {"flats": len(flats), "flats_with_removed": len(removed_flats), "publications": len(pubs),
            "by_source": dict(sorted(by_source.items()))}


def enqueue(conn, now: str | None = None) -> dict:
    """Write the missing requests (see the module text). Returns {"requested": n, "by_source": {...}, "uncheckable": n}."""
    now = now or utcnow()
    out = {"requested": 0, "by_source": {}, "uncheckable": 0}
    try:
        rows = conn.execute(PAIRS_SQL).fetchall()
    except Exception as e:  # noqa: BLE001  database without the duplicate tables: nothing to ask
        log.debug("recheck: no duplicate tables (%s)", e)
        return out
    for r in rows:
        at = r["trigger_at"] or now
        if conn.execute("SELECT 1 FROM recheck_queue WHERE listing_id=? AND trigger_listing_id=? AND trigger_status=? "
                        "AND trigger_at=?", (r["listing_id"], r["trigger_id"], r["trigger_status"], at)).fetchone():
            continue
        if r["source"] in SERVER_SOURCES:
            channel = "server"
        elif uncheckable(r["source"], r["source_id"], r["url"]):
            channel = "none"
        elif r["source"] in MAIL_SOURCES:
            channel = "browser"
        else:
            channel = "none"
        done = (now, "uncheckable") if channel == "none" else (None, None)
        conn.execute(
            "INSERT INTO recheck_queue(listing_id, source, channel, group_id, flat_id, reason, trigger_listing_id, "
            "trigger_site, trigger_status, trigger_at, requested_at, done_at, outcome) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["listing_id"], r["source"], channel, r["group_id"], r["flat_id"],
             reason_for(r["trigger_site"], r["trigger_status"], at), r["trigger_id"], r["trigger_site"],
             r["trigger_status"], at, now, *done))
        if channel == "none":
            out["uncheckable"] += 1
        else:
            out["requested"] += 1
            out["by_source"][r["source"]] = out["by_source"].get(r["source"], 0) + 1
    conn.commit()
    return out


# ---- closing what the normal paths settled ---------------------------------------------------------------------------
def _confirmed_at(row) -> str | None:
    """Last time the SOURCE ITSELF confirmed the publication online on its own page: an `alive` answer of its
    removal check, or its detail page read. (A place in a search answer is not counted here.)"""
    alive = row["last_check_at"] if (row["last_check_result"] or "").startswith("alive") else None
    return max([t for t in (alive, row["detail_fetched_at"]) if t], default=None)


def _close(conn, listing_id: int, now: str, outcome: str, only_ids=None) -> int:
    q = "UPDATE recheck_queue SET done_at=?, outcome=? WHERE listing_id=? AND done_at IS NULL"
    params = [now, outcome[:300], listing_id]
    if only_ids is not None:
        q += f" AND id IN ({','.join('?' * len(only_ids))})"
        params += list(only_ids)
    return conn.execute(q, params).rowcount


def settle(conn, now: str | None = None) -> dict:
    """Close the pending requests that the normal paths answered since they were made:
      - the publication is now removed (its own source said so, or the browser's `gone` event)  -> `removed: <evidence>`
      - browser channel: it was displayed again (capture of its ad page or of a search page) at or after the
        request                                                                                 -> `alive: seen <time>`
      - server channel: its source confirmed it online on its own page at or after the request  -> `alive: ...`
      - the trigger publication is back online: nothing left to ask                             -> `obsolete: ...`
    """
    now = now or utcnow()
    out: dict[str, int] = {}
    rows = conn.execute(
        "SELECT q.id, q.listing_id, q.channel, q.requested_at, l.status, l.removal_evidence, l.last_seen_at, "
        "l.last_check_at, l.last_check_result, l.detail_fetched_at, t.status AS t_status "
        "FROM recheck_queue q JOIN listings l ON l.id = q.listing_id "
        "LEFT JOIN listings t ON t.id = q.trigger_listing_id WHERE q.done_at IS NULL ORDER BY q.id").fetchall()
    for r in rows:
        outcome = None
        if r["status"] == "removed":
            outcome = OUT_OF_SCOPE if r["removal_evidence"] == OUT_OF_SCOPE else f"removed: {r['removal_evidence']}"
        elif r["channel"] == "browser" and r["status"] == "active" and (r["last_seen_at"] or "") >= r["requested_at"]:
            outcome = f"alive: seen {r['last_seen_at']}"
        elif r["channel"] == "server" and (_confirmed_at(r) or "") >= r["requested_at"]:
            outcome = f"alive: confirmed {_confirmed_at(r)}"
        elif r["t_status"] == "active":
            outcome = "obsolete: trigger back online"
        if outcome:
            conn.execute("UPDATE recheck_queue SET done_at=?, outcome=? WHERE id=?", (now, outcome[:300], r["id"]))
            key = outcome.split(":")[0]
            out[key] = out.get(key, 0) + 1
    conn.commit()
    return out


# ---- server channel ----------------------------------------------------------------------------------------------------
def run_source(conn, cfg: Config, source, client, run_id: int, now_fn=utcnow, limit: int | None = None) -> dict:
    """Ask `source` (a sources.base.Source of SERVER_SOURCES) about the publications waiting in the queue, oldest
    request first, at most `limit` (default `[recheck] max_per_source_per_run`) per call, with the source's own
    `check_removed` and the given polite client. No retry: an inconclusive answer or a network error leaves the
    request open for the next run (closed as `inconclusive` after `max_attempts`); a challenge / block or a token
    problem stops the source for this run.

    alive   -> store.mark_seen (confirmed sighting: `last_seen_at`, a missing listing is active again) and the check
               is recorded (`last_check_at` / `last_check_result`)
    removed -> the normal machine (store.apply_removals, evidence path) with the source's own evidence

    Not asked in this run (the request stays open): a publication its source confirmed online less than
    `fresh_hours` ago, or that the source's own rule spares (`skip_check`: Jinka's `recheck_hours`).
    `run_id`: a run of that source (history rows and `last_seen_run_id` point to it)."""
    from .http import FetchError, SourceBlocked      # here: the read layer imports this module without the HTTP client
    c = conf(cfg)
    budget = c["max_per_source_per_run"] if limit is None else int(limit)
    out = {"checked": 0, "alive": 0, "removed": 0, "inconclusive": 0, "deferred": 0, "closed": 0, "stopped": None,
           "changed": []}
    pending = conn.execute(
        "SELECT q.listing_id, MIN(q.requested_at) AS requested_at, MAX(q.attempts) AS attempts FROM recheck_queue q "
        "WHERE q.done_at IS NULL AND q.channel='server' AND q.source=? GROUP BY q.listing_id "
        "ORDER BY requested_at, q.listing_id", (source.name,)).fetchall()
    errors = 0
    for p in pending:
        lid = p["listing_id"]
        row = conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
        now = now_fn()
        if row is None or row["source"] != source.name:
            out["closed"] += _close(conn, lid, now, "obsolete: listing gone or moved")
            continue
        if row["status"] == "removed":
            out["closed"] += _close(conn, lid, now, f"removed: {row['removal_evidence']}")
            continue
        confirmed = _confirmed_at(row)
        if confirmed and confirmed >= p["requested_at"]:
            out["closed"] += _close(conn, lid, now, f"alive: confirmed {confirmed}")
            continue
        age = _hours(confirmed, now)
        if (age is not None and age < c["fresh_hours"]) or source.skip_check(row, now):
            out["deferred"] += 1
            continue
        if out["checked"] >= budget:
            break
        out["checked"] += 1
        try:
            check = source.check_removed(client, row)
            errors = 0
        except SourceBlocked as e:
            out["stopped"] = f"blocked: {e}"
            out["checked"] -= 1
            break
        except FetchError as e:
            if type(e).__name__ == "TokenError":            # Jinka token expired / rejected: nothing can be asked
                out["stopped"] = f"token: {e}"
                out["checked"] -= 1
                break
            check = Check("inconclusive", f"error: {e}"[:200])
            errors += 1
        result = f"{check.outcome}: {check.evidence}"
        conn.execute("UPDATE recheck_queue SET attempts=attempts+1, last_attempt_at=?, last_result=? "
                     "WHERE listing_id=? AND done_at IS NULL", (now, result[:300], lid))
        if check.outcome == "alive":
            mark_seen(conn, run_id, now, lid)
            conn.execute("UPDATE listings SET last_check_at=?, last_check_result=? WHERE id=?", (now, result, lid))
            _close(conn, lid, now, result)
            out["alive"] += 1
            if row["status"] != "active":
                out["changed"].append(lid)
        elif check.outcome == "removed":
            done = apply_removals(conn, run_id, now, check_fn=lambda _row, _c=check: _c, only_ids=[lid], missing_at=now)
            if done["removed"]:
                _close(conn, lid, now, result)
                out["removed"] += 1
                out["changed"].append(lid)
            else:                                           # not applied (should not happen): the request stays open
                out["inconclusive"] += 1
        else:
            conn.execute("UPDATE listings SET last_check_at=?, last_check_result=? WHERE id=?", (now, result, lid))
            out["inconclusive"] += 1
            if p["attempts"] + 1 >= c["max_attempts"]:
                _close(conn, lid, now, f"inconclusive: {check.evidence}")
        conn.commit()
        if errors >= c["max_errors_per_run"]:
            out["stopped"] = "network errors"
            break
    conn.commit()
    return out


def _note_run(conn, run_id: int, client, res: dict) -> None:
    """Keep what the re-checks did with the run of the source: `runs.notes.recheck`, and the requests they made
    (`client`: the client of that very run, whose count goes on; None when the step runs outside a collect)."""
    row = conn.execute("SELECT notes FROM runs WHERE id=?", (run_id,)).fetchone()
    try:
        notes = json.loads(row["notes"]) if row and row["notes"] else {}
    except ValueError:
        notes = {}
    notes["recheck"] = {k: v for k, v in res.items() if k != "changed" and v}
    made = getattr(client, "requests_made", None)
    if isinstance(made, int) and made:
        conn.execute("UPDATE runs SET notes=?, requests=MAX(requests, ?) WHERE id=?",
                     (json.dumps(notes, ensure_ascii=False), made, run_id))
    else:
        conn.execute("UPDATE runs SET notes=? WHERE id=?", (json.dumps(notes, ensure_ascii=False), run_id))
    conn.commit()


def step(conn, cfg: Config, ran: dict | None = None, now_fn=utcnow, limit: int | None = None) -> dict:
    """The re-check step of `collect` (after every source, the mail, the captures and the duplicate groups):
    requests for what went missing / was removed, then the server sources that ran fine in this collect are asked
    (`ran`: {source name: (Source, client, finished `runs` row)}), then what is settled is closed."""
    out = {"enqueue": enqueue(conn, now_fn()), "settled": settle(conn, now_fn()), "sources": {}}
    changed: set[int] = set()
    for name, (source, client, run) in (ran or {}).items():
        if name not in SERVER_SOURCES:
            continue
        if run is None or run.get("status") != "ok":
            out["sources"][name] = {"stopped": "run of the source failed: no re-check in this run"}
            continue
        try:
            res = run_source(conn, cfg, source, client, run["id"], now_fn, limit)
        except Exception:  # noqa: BLE001  one source never breaks the others
            log.exception("recheck: %s aborted", name)
            conn.rollback()
            continue
        changed |= set(res["changed"])
        out["sources"][name] = {k: v for k, v in res.items() if k != "changed"}
        if res["checked"] or res["closed"] or res["stopped"]:
            _note_run(conn, run["id"], None if run.get("standalone") else client, res)
            log.info("recheck %s: checked=%s alive=%s removed=%s inconclusive=%s deferred=%s%s", name, res["checked"],
                     res["alive"], res["removed"], res["inconclusive"], res["deferred"],
                     f" stopped={res['stopped']}" if res["stopped"] else "")
    if changed:
        try:
            from .features.compute import compute_for
            compute_for(conn, cfg, changed)
        except Exception:  # noqa: BLE001
            log.exception("recheck: feature computation failed")
        # what these answers removed is itself a trigger for the other publications of the flat
        more = enqueue(conn, now_fn())
        out["enqueue"]["requested"] += more["requested"]
        out["enqueue"]["uncheckable"] += more["uncheckable"]
        for k, v in more["by_source"].items():
            out["enqueue"]["by_source"][k] = out["enqueue"]["by_source"].get(k, 0) + v
    for k, v in settle(conn, now_fn()).items():
        out["settled"][k] = out["settled"].get(k, 0) + v
    if out["enqueue"]["requested"] or out["enqueue"]["uncheckable"]:
        log.info("recheck: %s new requests (%s), %s uncheckable", out["enqueue"]["requested"],
                 " ".join(f"{k}={v}" for k, v in sorted(out["enqueue"]["by_source"].items())) or "-",
                 out["enqueue"]["uncheckable"])
    return out


# ---- status ------------------------------------------------------------------------------------------------------------
def status(conn) -> dict:
    """{"pending": {source: publications waiting}, "pending_channel": {channel: n}, "oldest": requested_at | None,
    "done": {first word of the outcome: publications-requests closed}}."""
    out = {"pending": {}, "pending_channel": {}, "oldest": None, "done": {}}
    try:
        for r in conn.execute("SELECT source, channel, COUNT(DISTINCT listing_id) n, MIN(requested_at) o FROM recheck_queue "
                              "WHERE done_at IS NULL GROUP BY source, channel ORDER BY source"):
            out["pending"][r["source"]] = r["n"]
            out["pending_channel"][r["channel"]] = out["pending_channel"].get(r["channel"], 0) + r["n"]
            out["oldest"] = min(out["oldest"] or r["o"], r["o"])
        for r in conn.execute("SELECT outcome FROM recheck_queue WHERE done_at IS NOT NULL"):
            k = (r["outcome"] or "?").split(":")[0]
            out["done"][k] = out["done"].get(k, 0) + 1
    except Exception:  # noqa: BLE001  older database
        pass
    return out


def run_now(cfg: Config, only: str | None = None, fetch: bool = True, limit: int | None = None) -> dict | None:
    """The `recheck` command: the same step outside a collect (under the collect lock). The server sources are asked
    with fresh Source objects; their latest run is the one the history rows point to. None: a collect is running."""
    from .collect import make_client, run_lock
    from .db import connect
    from .sources import SOURCES
    with run_lock(cfg.path("lock_file")) as locked:
        if not locked:
            return None
        conn = connect(cfg.db_path)
        try:
            ran = {}
            if fetch:
                for name in ([only] if only else SERVER_SOURCES):
                    if name not in SERVER_SOURCES or name not in SOURCES:
                        continue
                    run = conn.execute("SELECT * FROM runs WHERE source=? ORDER BY id DESC LIMIT 1", (name,)).fetchone()
                    if run is None:
                        continue
                    ran[name] = (SOURCES[name](cfg), make_client(cfg), dict(run, status="ok", standalone=True))
            return step(conn, cfg, ran, limit=limit)
        finally:
            conn.close()
