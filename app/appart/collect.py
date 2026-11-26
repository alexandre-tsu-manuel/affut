"""One collection run per source: search, upsert, history, removal checks, features of touched listings."""
from __future__ import annotations

import fcntl
import json
import logging
import logging.handlers
import os
from contextlib import contextmanager
from pathlib import Path

from . import deal
from .communes import canonicalize
from .config import Config
from .db import connect, utcnow
from .features.commute import drive_times
from .features.compute import compute_for
from .http import FetchError, PoliteClient, SourceBlocked
from .sources import SOURCES
from .sources.base import Source, scope_check
from .store import Check, apply_removals, get_listing, mark_seen, upsert_listing

log = logging.getLogger("appart.collect")


def setup_logging(cfg: Config, verbose: bool = False) -> None:
    log_dir = cfg.path("log_dir")
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("appart")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if root.handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(log_dir / "collect.log", maxBytes=2_000_000, backupCount=5,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)


@contextmanager
def run_lock(path: Path):
    """Exclusive, non-blocking lock: yields False when another collect is running."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        yield True
    finally:
        os.close(fd)        # closing releases the lock, also when the process dies


def _merge(search_rec: dict, detail_rec: dict) -> dict:
    """Detail values win; the search answer fills what the detail page does not state."""
    out = dict(search_rec)
    out.update({k: v for k, v in detail_rec.items() if v is not None and v != []})
    return out


def _too_far(conn, cfg: Config, source: Source, items, skips) -> dict[str, float]:
    """New listings whose routed rush-hour drive exceeds scope.drive_max_store_min: {source_id: minutes}.
    One call of the routing engine for the whole run; nothing is excluded on a straight-line estimate."""
    limit = cfg.scope.get("drive_max_store_min")
    if not limit:
        return {}
    known = {r[0] for r in conn.execute("SELECT source_id FROM listings WHERE source=?", (source.name,))}
    cands = [it for it in items if it.source_id not in known and it.scope is not False
             and it.record.get("lat") is not None and it.record.get("lon") is not None
             and not (it.source_id in skips and skips[it.source_id]["search_sig"] == it.sig)]
    if not cands:
        return {}
    rows = drive_times([(it.record["lat"], it.record["lon"]) for it in cands], cfg)
    return {it.source_id: r["minutes"] for it, r in zip(cands, rows)
            if r["method"] != "estimate" and r["minutes"] > float(limit)}


def run_source(conn, cfg: Config, source: Source, client, now_fn=utcnow) -> dict:
    """One full run of one source. Returns the finished `runs` row as a dict.

    The run is 'ok' only when every search page was read and nothing was blocked; removal marking
    happens only then. Whatever was read before a failure is still stored.
    """
    started = now_fn()
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES (?,?)", (source.name, started)).lastrowid
    conn.commit()
    c = dict(n_seen=0, n_new=0, n_changed=0, n_details=0, n_missing=0, n_removed=0, n_reopened=0, n_out_of_scope=0)
    errors: list[str] = []
    notes: dict = {}
    touched: set[int] = set()
    complete, blocked = False, False
    max_details = int(cfg.raw.get("collect", {}).get("max_detail_pages_per_run", 60))
    skips = {r["source_id"]: r for r in conn.execute("SELECT * FROM scope_skips WHERE source=?", (source.name,))}

    def skip(item, reason):
        conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, decided_at) "
                     "VALUES (?,?,?,?,?)", (source.name, item.source_id, item.sig, reason, now_fn()))
        c["n_out_of_scope"] += 1

    def detail(item):
        """(record, raw, ok). Never raises FetchError; SourceBlocked goes up."""
        if c["n_details"] >= max_details:
            return None, None, False
        c["n_details"] += 1
        try:
            rec, raw = source.fetch_detail(client, item.source_id, item.record)
            return rec, raw, True
        except FetchError as e:
            log.warning("%s %s: detail not read (%s)", source.name, item.source_id, e)
            return None, None, False

    try:
        result = source.search(client)
        try:                     # ads a Jinka row names and the search did not show (appart/originfill.py)
            from .originfill import backfill
            backfill(conn, source, client, result, now_fn())
        except Exception:        # never breaks the run of the source
            log.exception("%s: origin back-fill failed", source.name)
            conn.rollback()
        complete = result.complete
        errors += result.errors
        notes.update(result.notes)
        now = now_fn()
        too_far = _too_far(conn, cfg, source, result.items, skips)
        for item in result.items:
            conn.commit()        # short write transactions: readers and `enrich` are never locked out for long
            row = get_listing(conn, source.name, item.source_id)
            if row is not None:
                # a known listing stays tracked as long as the source shows it, even if it left the scope
                c["n_seen"] += 1
                if mark_seen(conn, run_id, now, row["id"]):
                    c["n_reopened"] += 1
                    touched.add(row["id"])
                if row["search_sig"] == item.sig and not row["needs_detail"]:
                    continue
                rec, raw, needs = item.record, {"search": item.raw}, False
                got = False
                if source.has_detail:
                    drec, draw, got = detail(item)
                    if got:
                        rec, raw["detail"] = _merge(rec, drec), draw
                    needs = not got
                lid, state = upsert_listing(conn, run_id, now, source.name, item.source_id,
                                            canonicalize(cfg.commune_index, rec), raw, item.sig,
                                            needs_detail=needs, detail_fetched=got)
                if state == "changed":
                    c["n_changed"] += 1
                touched.add(lid)
                continue

            known_skip = skips.get(item.source_id)
            if known_skip is not None and known_skip["search_sig"] == item.sig:
                c["n_out_of_scope"] += 1
                continue
            if item.scope is False:
                skip(item, item.scope_reason or "out of scope")
                continue
            if item.source_id in too_far:
                skip(item, f"drive {too_far[item.source_id]:.0f} min > {cfg.scope['drive_max_store_min']}")
                continue
            rec, raw, needs, got = item.record, {"search": item.raw}, False, False
            scope, reason = item.scope, item.scope_reason
            if source.has_detail:
                drec, draw, got = detail(item)
                if got:
                    rec, raw["detail"] = _merge(rec, drec), draw
                    scope, reason = scope_check(cfg, rec)
                    if scope is None and cfg.commune_index.find(rec.get("city"), rec.get("postal_code"),
                                                                rec.get("insee")) is not None:
                        scope = True            # commune in scope, rooms or surface simply not published
                needs = not got
            if scope is False:
                skip(item, reason or "out of scope")
                continue
            if scope is None:
                continue                         # undecided without its detail page: retried on the next run
            lid, _ = upsert_listing(conn, run_id, now, source.name, item.source_id,
                                            canonicalize(cfg.commune_index, rec), raw, item.sig,
                                    needs_detail=needs, detail_fetched=got)
            c["n_seen"] += 1
            c["n_new"] += 1
            touched.add(lid)
        conn.execute("UPDATE runs SET search_complete=? WHERE id=?", (1 if complete else 0, run_id))
        conn.commit()

        if complete:
            rm = cfg.raw.get("removal", {})
            kind = cfg.deal                  # a search of one kind says nothing of the ads of the other
            before = {r["id"] for r in conn.execute(
                "SELECT id, deal FROM listings WHERE source=? AND status IN ('active','missing') "
                "AND (last_seen_run_id IS NULL OR last_seen_run_id != ?)", (source.name, run_id))
                if deal.of(r) == kind}

            def check(row):
                try:
                    return source.check_removed(client, row)
                except FetchError as e:
                    return Check("inconclusive", f"error: {e}"[:200])
                except SourceBlocked as e:
                    # the search itself was complete: the run stays valid, the checks stop here
                    errors.append(f"blocked during removal checks: {e}")
                    raise

            r = apply_removals(conn, run_id, now_fn(), check, int(rm.get("absent_after_runs", 3)),
                               int(cfg.raw.get("collect", {}).get("max_removal_checks_per_run", 40)),
                               absence_is_evidence=source.absence_is_evidence,
                               skip_fn=lambda row: source.skip_check(row, now_fn()), kind=kind)
            c["n_missing"], c["n_removed"] = r["missing"], r["removed"]
            touched |= before
        else:
            log.warning("%s: search incomplete, no listing is marked missing or removed in this run", source.name)
    except SourceBlocked as e:
        blocked = True
        errors.append(f"blocked: {e}")
        log.error("%s: %s - source stopped for this run", source.name, e)
    except Exception as e:  # a bug or an unexpected page must not kill the other sources
        complete = False
        errors.append(f"{type(e).__name__}: {e}")
        log.exception("%s: run failed", source.name)

    ok = complete and not blocked
    conn.execute(
        "UPDATE runs SET finished_at=?, status=?, requests=?, n_seen=?, n_new=?, n_changed=?, n_details=?, "
        "n_missing=?, n_removed=?, n_reopened=?, n_out_of_scope=?, error=?, notes=? WHERE id=?",
        (now_fn(), "ok" if ok else "failed", getattr(client, "requests_made", 0), c["n_seen"], c["n_new"],
         c["n_changed"], c["n_details"], c["n_missing"], c["n_removed"], c["n_reopened"], c["n_out_of_scope"],
         "; ".join(errors)[:2000] or None, json.dumps(notes, ensure_ascii=False) if notes else None, run_id))
    conn.commit()
    try:
        compute_for(conn, cfg, touched)
    except Exception:
        log.exception("%s: feature computation failed", source.name)
    run = dict(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
    log.info("%s: %s requests=%s seen=%s new=%s changed=%s details=%s missing=%s removed=%s reopened=%s "
             "out_of_scope=%s%s", source.name, run["status"], run["requests"], run["n_seen"], run["n_new"],
             run["n_changed"], run["n_details"], run["n_missing"], run["n_removed"], run["n_reopened"],
             run["n_out_of_scope"], f" error={run['error']}" if run["error"] else "")
    return run


def make_client(cfg: Config, save_dir: Path | None = None) -> PoliteClient:
    h = cfg.http
    return PoliteClient(user_agent=h["user_agent"], delay=float(h.get("delay_seconds", 1.5)),
                        timeout=float(h.get("timeout_seconds", 30)), save_dir=save_dir)


def run_jobs(cfg: Config) -> None:
    """The pending jobs of the household's changes (docs/ARCHITECTURE.md §6.3), before the sources: a moved
    destination is recomputed before the new listings are scored against it. The criteria jobs are left to the
    scheduled `jobs` command. Never fails."""
    try:
        from . import jobs
        res = jobs.run(cfg, kinds=("transit-profile", "dest-features", "scope-build"))
        if res["done"] or res["failed"]:
            log.info("jobs: %s done, %s failed", res["done"], res["failed"])
    except Exception as e:  # noqa: BLE001  a job never stops a collection
        log.warning("jobs not run: %s: %s", type(e).__name__, e)


def collect(cfg: Config, only: str | None = None, save_raw: Path | None = None) -> int:
    """Run every configured source once. Exit code: 0 when at least one source succeeded (or another
    collect holds the lock), 1 when every source failed, 2 on a usage error."""
    names = [only] if only else list(cfg.raw.get("collect", {}).get("sources", SOURCES))
    with_mail = "mail" in names                  # the e-mail alert channel (appart/mail.py), run after the sources
    with_captures = "captures" in names          # the browser captures (appart/captures.py), run after the mail
    names = [n for n in names if n not in ("mail", "captures")]
    unknown = [n for n in names if n not in SOURCES]
    if unknown:
        log.error("unknown source: %s (known: %s, mail, captures)", ", ".join(unknown), ", ".join(SOURCES))
        return 2
    # a purchase (§10.1): only the sources that can collect sales (deal.SOURCES) run; the others are left out
    # with one line each, never an error
    kind = cfg.deal
    rent_only = [n for n in names + ["mail"] * with_mail + ["captures"] * with_captures
                 if not deal.source_supported(n, kind)] if kind == "buy" else []      # a rental: unchanged
    for n in rent_only:
        log.info("%s: rentals only, not collected for a purchase", n)
    if rent_only:
        names = [n for n in names if n not in rent_only]
        with_mail = with_mail and "mail" not in rent_only
        with_captures = with_captures and "captures" not in rent_only
        if not (names or with_mail or with_captures):
            return 0                         # nothing this kind of search can collect: not a failure
    with run_lock(cfg.path("lock_file")) as locked:
        if not locked:
            log.info("another collect is running, nothing done")
            return 0
        run_jobs(cfg)
        conn = connect(cfg.db_path)
        try:
            runs = []
            ran = {}                         # source name -> (Source, client, run): the re-check step asks them again
            for name in names:
                try:
                    client = make_client(cfg, save_raw / name if save_raw else None)
                    source = SOURCES[name](cfg)
                    runs.append(run_source(conn, cfg, source, client))
                    ran[name] = (source, client, runs[-1])
                except Exception:            # must not take the following sources (or the mail poll) down
                    log.exception("%s: run aborted", name)
                    conn.rollback()
            if with_mail:
                try:
                    from .mail import poll
                    runs += poll(conn, cfg)["runs"]
                except Exception:            # a mailbox problem never breaks the collect
                    log.exception("mail: poll aborted")
                    conn.rollback()
            if with_captures:
                try:
                    from .captures import run as run_captures
                    runs += run_captures(conn, cfg)["runs"]
                except Exception:            # a capture problem never breaks the collect
                    log.exception("captures: step aborted")
                    conn.rollback()
            try:                             # photo fingerprints of the new listings, then the duplicate groups
                from .dedupcmd import after_collect
                after_collect(conn, cfg)
            except Exception:                # never breaks the collect
                log.exception("dedup: step aborted")
                conn.rollback()
            try:                             # a publication went missing / was removed: the other publications of
                from .recheck import enabled, step    # the same flat are asked again (appart/recheck.py)
                if enabled(cfg):
                    step(conn, cfg, ran)
            except Exception:                # never breaks the collect
                log.exception("recheck: step aborted")
                conn.rollback()
            if only == "captures" and not runs:      # nothing was waiting: not a failure
                return 0
            return 0 if any(r["status"] == "ok" for r in runs) else 1
        finally:
            conn.close()
