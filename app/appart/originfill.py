"""Origin back-fill: the ads a Jinka row says it copied from a site the server also collects, read on that site by id.

Jinka names the site and the site's own id of most ads it shows (`listings.origin` / `origin_id`, from its `source` /
`external_id`). When that site is one the server collects (a source with `origin_names` and `fetch_by_id`: Bien'ici)
and the id is neither in `listings` nor in `scope_skips`, the search missed the ad (before 2026-11-22, on one
search: 20 of the 52 Bien'ici ads Jinka showed, all with Bien'ici's furnished flag unset). `backfill` is called by
`collect.run_source` right after the source's search, inside the run of that source, and adds such ads to the
search answer as ordinary items: the normal path then applies the scope rules (`scope_skips`), the drive limit, the
upsert, the history, and `dedup`'s `origin` basis groups the Bien'ici row with the Jinka row at the end of the collect.

  - budget: `[sources.<name>] origin_fill_per_run` requests per run (default 20; 0 = off), oldest Jinka row first;
  - once per id (`origin_fetches`): an id read alive (`found`) or gone at the origin (`gone: <evidence>`) is never asked
    again as a new id; a network error or an unusable answer (`error: …`) is asked again on the next runs, at most
    `origin_fill_max_attempts` times (then `failed: …`);
  - kept alive: a back-filled listing that the search still does not show is read again by id at each run (first,
    within the same budget) and counts as seen while Bien'ici says it is on the market; when the site says it is gone
    it is simply not added, and the normal removal machine closes it (absent, then its own removal check);
  - never for the sites the server must not request (leboncoin, seloger, pap: `photosrc.CAPTURE_SOURCES` and the
    blocked hosts): only a source of `SERVER_ORIGINS` that declares `origin_names` is ever asked, so a Jinka row
    copied from any other site changes nothing.

Jinka usually runs after Bien'ici in a collect: the pointers read are those of the previous Jinka run (an hour old).
SCHEMA.md "Origin back-fill".
"""
from __future__ import annotations

import logging

from .http import FetchError, SourceBlocked
from .photosrc import CAPTURE_SOURCES
from .sources.base import Item, scope_check
from .store import signature

log = logging.getLogger("appart.originfill")

SERVER_ORIGINS = ("bienici",)            # collected sources whose ads may be read by id for a Jinka pointer
POINTER_SOURCES = ("jinka",)             # aggregators whose rows name the ad they copied
DEFAULT_PER_RUN = 20
DEFAULT_MAX_ATTEMPTS = 3



def conf(source) -> tuple[int, int]:
    c = source.conf or {}
    return int(c.get("origin_fill_per_run", DEFAULT_PER_RUN)), int(c.get("origin_fill_max_attempts", DEFAULT_MAX_ATTEMPTS))


def enabled_for(source) -> bool:
    return (source.name in SERVER_ORIGINS and source.name not in CAPTURE_SOURCES
            and bool(getattr(source, "origin_names", ())) and hasattr(source, "fetch_by_id"))


def pending(conn, source, exclude: set[str] = frozenset()) -> list[dict]:
    """Ids named by a (not removed) aggregator row that we know neither as a listing nor as a scope skip, and that
    were never settled (`found` counts as settled only once the run stored it: a listing or a scope skip):
    [{"source_id", "pointer_listing_id", "attempts"}], oldest aggregator row first."""
    names = list(source.origin_names)
    rows = conn.execute(
        f"SELECT j.id AS pointer_listing_id, j.origin_id AS source_id, COALESCE(f.attempts, 0) AS attempts "
        f"FROM listings j LEFT JOIN origin_fetches f ON f.source=? AND f.source_id=j.origin_id "
        f"WHERE j.source IN ({','.join('?' * len(POINTER_SOURCES))}) AND j.status != 'removed' "
        f"AND j.origin IN ({','.join('?' * len(names))}) AND j.origin_id IS NOT NULL AND j.origin_id != '' "
        f"AND (COALESCE(f.done, 0) = 0 OR f.outcome = 'found') "     # found but stored nowhere: the run died before
        f"AND NOT EXISTS (SELECT 1 FROM listings b WHERE b.source=? AND b.source_id=j.origin_id) "
        f"AND NOT EXISTS (SELECT 1 FROM scope_skips s WHERE s.source=? AND s.source_id=j.origin_id) "
        f"ORDER BY j.first_seen_at, j.id",
        [source.name, *POINTER_SOURCES, *names, source.name, source.name]).fetchall()
    out, seen = [], set(exclude)
    for r in rows:
        if r["source_id"] in seen:
            continue
        seen.add(r["source_id"])
        out.append(dict(r))
    return out


def kept(conn, source, exclude: set[str] = frozenset()) -> list[str]:
    """Back-filled listings (outcome `found`) still active or missing that this run's search did not show."""
    rows = conn.execute(
        "SELECT l.source_id FROM origin_fetches f JOIN listings l ON l.source=f.source AND l.source_id=f.source_id "
        "WHERE f.source=? AND f.outcome='found' AND l.status IN ('active','missing') ORDER BY l.last_seen_at, l.id",
        (source.name,)).fetchall()
    return [r["source_id"] for r in rows if r["source_id"] not in exclude]


def _record(conn, source, sid, pointer, now, outcome, done):
    conn.execute(
        "INSERT INTO origin_fetches(source, source_id, pointer_listing_id, first_tried_at, last_tried_at, attempts, "
        "outcome, done) VALUES (?,?,?,?,?,1,?,?) ON CONFLICT(source, source_id) DO UPDATE SET "
        "last_tried_at=excluded.last_tried_at, attempts=attempts+1, outcome=excluded.outcome, done=excluded.done, "
        "pointer_listing_id=COALESCE(pointer_listing_id, excluded.pointer_listing_id)",
        (source.name, sid, pointer, now, now, outcome[:300], 1 if done else 0))


def _item(source, sid, check) -> Item:
    rec = check.record
    ad = (check.raw or {}).get("search") or {}
    scope, reason = scope_check(source.cfg, rec)
    return Item(source_id=sid, record=rec, raw=ad, sig=signature(rec),
                scope=scope if scope is not None else True, scope_reason=reason)


def backfill(conn, source, client, result, now: str) -> dict:
    """Add to `result.items` the ads of `source` that aggregator rows name and the search did not show (module
    text). Never raises for a network problem or a block: a block stops the back-fill for the run (noted), the
    removal checks that follow meet it too. Writes `origin_fetches`; returns the counts, also put in
    `result.notes["origin_fill"]` when anything was asked."""
    out = {"kept": 0, "asked": 0, "found": 0, "gone": 0, "errors": 0, "waiting": 0, "stopped": None}
    if not enabled_for(source):
        return out
    budget, max_attempts = conf(source)
    if budget <= 0:
        return out
    shown = {it.source_id for it in result.items}
    todo_kept = kept(conn, source, shown)
    todo_new = pending(conn, source, shown)
    asked = 0
    try:
        for sid in todo_kept:
            if asked >= budget:
                break
            asked += 1
            try:
                check = source.fetch_by_id(client, sid)
            except FetchError as e:
                log.warning("%s %s: back-filled ad not read again (%s)", source.name, sid, e)
                continue
            if check.outcome == "alive" and check.record is not None:
                result.items.append(_item(source, sid, check))
                shown.add(sid)
                out["kept"] += 1
        for p in todo_new:
            if asked >= budget:
                break
            sid = p["source_id"]
            if sid in shown:
                continue
            asked += 1
            out["asked"] += 1
            try:
                check = source.fetch_by_id(client, sid)
            except FetchError as e:
                check, err = None, str(e)
            if check is not None and check.outcome == "alive" and check.record is not None:
                result.items.append(_item(source, sid, check))
                shown.add(sid)
                _record(conn, source, sid, p["pointer_listing_id"], now, "found", True)
                out["found"] += 1
            elif check is not None and check.outcome == "removed":
                _record(conn, source, sid, p["pointer_listing_id"], now, f"gone: {check.evidence}", True)
                out["gone"] += 1
            else:
                err = check.evidence if check is not None else err
                last = p["attempts"] + 1 >= max_attempts
                _record(conn, source, sid, p["pointer_listing_id"], now, f"{'failed' if last else 'error'}: {err}", last)
                out["errors"] += 1
            conn.commit()
    except SourceBlocked as e:
        out["stopped"] = f"blocked: {e}"
        log.error("%s: origin back-fill stopped (%s)", source.name, e)
    conn.commit()
    out["waiting"] = len(pending(conn, source, shown))
    if asked or out["stopped"]:
        result.notes["origin_fill"] = {k: v for k, v in out.items() if v}
        log.info("%s origin back-fill: kept=%s asked=%s found=%s gone=%s errors=%s waiting=%s%s", source.name,
                 out["kept"], out["asked"], out["found"], out["gone"], out["errors"], out["waiting"],
                 f" stopped={out['stopped']}" if out["stopped"] else "")
    return out
