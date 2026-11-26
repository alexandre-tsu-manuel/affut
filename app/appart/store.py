"""Listing upsert, append-only history and the removal state machine.

Removal state machine (per listing, driven only by runs whose search was complete):

    active --(absent from a complete run)--> missing --(source confirms)--------------> removed
                                                |--(still absent after N complete runs)--> removed ("absent")
    missing / removed --(seen again in any search)--> active   (episode kept in listing_history)

`removed_at` is always the start time of the first complete run in which the listing was absent.

`leboncoin` / `seloger` (db.MAIL_SOURCES) have no complete run: they go through the same functions listing by
listing, on explicit evidence only (`apply_removals(only_ids=..., missing_at=...)`, called by appart/captures.py for
a complete walk of a search by the owner's browser extension and for an ad page his browser found gone). There too
`missing_since` / `removed_at` = the time of the first evidence of absence, and `last_seen_at` the last sighting:
the ad disappeared between the two.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import deal
from .features import adkind, buyrules, employer
from .db import BOOL_FIELDS, FIELD_NAMES, HISTORY_FIELDS, INITIAL_HISTORY_FIELDS, JSON_FIELDS, MAIL_SOURCES

log = logging.getLogger("appart.store")

INT_FIELDS = {"rooms", "bedrooms", "floor", "floors_in_building", "year_built",
              "condo_lots"}                                       # a sale (docs/ARCHITECTURE-H.md §11.2.3)
REAL_FIELDS = {"rent_cc", "rent_hc", "charges", "surface", "lat", "lon", "geo_precision_m", "parking_rent",
               # a sale: never written on a rental row (its record has none of these keys)
               "price", "price_excl_fees", "fees_pct", "condo_fees_year", "property_tax_year"}


def signature(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def to_db(field: str, value):
    """Coerce a normalized value to its stored form."""
    if value is None or value == "":
        return None
    if field in BOOL_FIELDS:
        return 1 if value else 0
    if field in JSON_FIELDS:
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if field in INT_FIELDS:
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return None
    if field in REAL_FIELDS:
        try:
            return round(float(value), 6)
        except (TypeError, ValueError):
            return None
    if field == "parking":
        return value if value in ("yes", "no", "unknown") else "unknown"
    return str(value) if not isinstance(value, (int, float)) else value


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 0.005
    return a == b


def add_history(conn, listing_id, run_id, now, field, old, new, note=None):
    conn.execute(
        "INSERT INTO listing_history(listing_id, run_id, changed_at, field, old_value, new_value, note) "
        "VALUES (?,?,?,?,?,?,?)",
        (listing_id, run_id, now, field,
         None if old is None else json.dumps(old, ensure_ascii=False),
         None if new is None else json.dumps(new, ensure_ascii=False), note))


# ---- dates given by the sites (SCHEMA.md "Publication date and site refresh date") ------------------------------
SITE_TZ = ZoneInfo("Europe/Paris")          # a site date without time zone is the site's local time (leboncoin, pap)
SITE_DATE_FLOOR = datetime(2000, 1, 1, tzinfo=timezone.utc)     # Bien'ici masks the date of older ads as 1970-01-01
SITE_DATE_SLACK = timedelta(minutes=2)      # clock difference between a site and us


def site_time(value) -> datetime | None:
    """A date written by a site ("2026-11-12T13:08:20.000Z", "2026-11-12 10:31:26", "2026-11-17") as an aware
    datetime. A date without time zone is Paris time; a date without time is the start of that day. None when it
    cannot be read or is before 2000 (not a date: Bien'ici's 1970-01-01 of an ad whose real date it hides)."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=SITE_TZ)
    return dt if dt >= SITE_DATE_FLOOR else None


def _utc(stamp: str | None) -> datetime | None:
    """One of our own time stamps (UTC, "2026-11-12T13:08:20Z") as an aware datetime; None when unreadable."""
    if not stamp or not isinstance(stamp, str):
        return None
    try:
        dt = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def site_dates(stored_pub, stored_upd, first_seen: str | None, now: str, pub=None, upd=None) -> tuple:
    """(`published_at`, `site_updated_at`) of a listing after a source reported `pub` (its publication date) and
    `upd` (its own refresh / bump date, when it gives one: leboncoin `index_date`).

    `published_at` is the EARLIEST publication date ever reported that is not after our first sighting
    (`first_seen_at`, or `now` when this sighting is earlier: a capture processed late): it never moves forward, and
    a site date after our first sighting is not a publication date (the site re-dated the ad: renewal, re-import,
    re-publication), so it is refused, and a stored value that such a sighting shows to be after it is dropped.
    `site_updated_at` is the LATEST date the site ever gave for the ad (publication dates included): it never moves
    back; "remontée en tête" = `site_updated_at` later than `published_at`. Strings are kept as the site wrote them;
    an unreadable or pre-2000 value counts as not given, and a value not given never erases a stored one."""
    seen = [d for d in (_utc(first_seen), _utc(now)) if d is not None]
    limit = min(seen) + SITE_DATE_SLACK if seen else None
    pubs = [(v, t) for v in (stored_pub, pub) if (t := site_time(v)) is not None and (limit is None or t <= limit)]
    published = min(pubs, key=lambda x: x[1])[0] if pubs else None          # ties: the stored string stays
    dates = [(v, t) for v in (stored_upd, stored_pub, pub, upd) if (t := site_time(v)) is not None]
    latest = max(dates, key=lambda x: x[1])[0] if dates else None           # ties: the stored string stays
    return published, latest


def get_listing(conn, source: str, source_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM listings WHERE source=? AND source_id=?", (source, source_id)).fetchone()


def upsert_listing(conn, run_id, now, source, source_id, record: dict, raw: dict | None = None,
                   sig: str | None = None, needs_detail: bool = False, detail_fetched: bool = False,
                   seen: bool = True) -> tuple[int, str]:
    """Insert or update one listing from a (possibly partial) normalized record.

    Only the keys present in `record` are written; absent keys keep their stored value. Exception: the site's
    dates, `published_at` and `site_updated_at` (a record key, not a normalized field), follow `site_dates`
    (earliest publication date, latest refresh date; a value not given never erases a stored one).
    Returns (listing_id, 'new' | 'changed' | 'same').
    """
    values = {k: to_db(k, v) for k, v in record.items() if k in FIELD_NAMES}
    pub, upd = values.pop("published_at", None), to_db("site_updated_at", record.get("site_updated_at"))
    row = get_listing(conn, source, source_id)
    if row is None:
        values["published_at"], site_upd = site_dates(None, None, None, now, pub, upd)
        values.setdefault("parking", "unknown")
        values.setdefault("housing_category", "unknown")
        if "charges_known" not in values:
            values["charges_known"] = 1 if values.get("charges") is not None else 0
        cols = list(values) + ["source", "source_id", "raw_json", "search_sig", "needs_detail", "detail_fetched_at",
                               "status", "first_seen_at", "last_seen_at", "first_run_id", "last_seen_run_id",
                               "updated_at", "site_updated_at"]
        vals = list(values.values()) + [source, source_id, json.dumps(raw or {}, ensure_ascii=False), sig,
                                        1 if needs_detail else 0, now if detail_fetched else None,
                                        "active", now, now, run_id, run_id, now, site_upd]
        cur = conn.execute(f"INSERT INTO listings({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        lid = cur.lastrowid
        add_history(conn, lid, run_id, now, "status", None, "active", "first seen")
        for f in INITIAL_HISTORY_FIELDS:
            if values.get(f) is not None:
                add_history(conn, lid, run_id, now, f, None, values[f], "first seen")
        adkind.refresh_one(conn, lid, now)         # offer or "demande de location": decided as soon as it is stored
        if values.get("deal") == "buy":            # a sale (lot H §11.2): its nature; Action Logement is a rental notion
            buyrules.refresh_one(conn, lid, now)
        else:
            employer.refresh_one(conn, lid, now)   # reserved through Action Logement (features/employer.py)
        return lid, "new"

    lid = row["id"]
    # the site's dates: earliest publication, latest refresh (site_dates); the refresh date alone is no change
    keys = row.keys()
    values["published_at"], site_upd = site_dates(
        row["published_at"], row["site_updated_at"] if "site_updated_at" in keys else None, row["first_seen_at"],
        now, pub, upd)
    changed = {k: v for k, v in values.items() if not _same(row[k], v)}
    for f in HISTORY_FIELDS:
        if f in changed:
            add_history(conn, lid, run_id, now, f, row[f], changed[f])
    sets, params = [], []
    for k, v in changed.items():
        sets.append(f"{k}=?")
        params.append(v)
    if raw:
        try:
            merged = json.loads(row["raw_json"] or "{}")
        except ValueError:
            merged = {}
        merged.update(raw)
        sets.append("raw_json=?")
        params.append(json.dumps(merged, ensure_ascii=False))
    if sig is not None:
        sets.append("search_sig=?")
        params.append(sig)
    sets.append("needs_detail=?")
    params.append(1 if needs_detail else 0)
    if detail_fetched:
        sets.append("detail_fetched_at=?")
        params.append(now)
    if changed:
        sets.append("updated_at=?")
        params.append(now)
    if "site_updated_at" in keys and row["site_updated_at"] != site_upd:
        sets.append("site_updated_at=?")
        params.append(site_upd)
    conn.execute(f"UPDATE listings SET {', '.join(sets)} WHERE id=?", params + [lid])
    if seen:
        mark_seen(conn, run_id, now, lid)
    if raw or "title" in changed or "description" in changed or not _has_kind(conn, lid):
        adkind.refresh_one(conn, lid, now)
    if raw or "title" in changed or "description" in changed:
        if deal.of(row) == "buy" or values.get("deal") == "buy":
            buyrules.refresh_one(conn, lid, now)
        else:
            employer.refresh_one(conn, lid, now)
    return lid, ("changed" if changed else "same")


def _has_kind(conn, listing_id) -> bool:
    try:
        return conn.execute("SELECT 1 FROM ad_kinds WHERE listing_id=?", (listing_id,)).fetchone() is not None
    except sqlite3.OperationalError:
        return True                                # database without the table: nothing to refresh


# `removal_evidence` of a stored listing set aside because its now-known facts are outside the collection scope
# (captures.scope_recheck; SCHEMA.md "Scope re-check"): status `removed`, never reopened by a sighting.
OUT_OF_SCOPE = "out_of_scope"


def is_out_of_scope(row) -> bool:
    """True for a listing set aside as outside the collection scope: its ad is (as far as we know) still online, we
    stopped following it. Such a row is NOT a removal: nothing that counts or shows removed ads may count it."""
    return row["status"] == "removed" and row["removal_evidence"] == OUT_OF_SCOPE


def out_of_scope_ids(conn) -> set[int]:
    """Ids of the listings set aside as outside the collection scope (see `is_out_of_scope`)."""
    return {r[0] for r in conn.execute("SELECT id FROM listings WHERE status='removed' AND removal_evidence=?",
                                       (OUT_OF_SCOPE,))}


def mark_seen(conn, run_id, now, listing_id) -> bool:
    """The listing is present in a search answer. Returns True when this reopens a missing/removed listing."""
    row = conn.execute("SELECT status, removed_at, removal_evidence, missing_since FROM listings WHERE id=?",
                       (listing_id,)).fetchone()
    if row["status"] == "removed" and row["removal_evidence"] == OUT_OF_SCOPE:
        # set aside by the scope re-check (captures.scope_recheck), not because it went offline: being displayed
        # again does not bring it back (only that re-check does, when its facts or its membership change)
        conn.execute("UPDATE listings SET last_seen_at=MAX(last_seen_at, ?) WHERE id=?", (now, listing_id))
        return False
    reopened = row["status"] != "active"
    if reopened:
        add_history(conn, listing_id, run_id, now, "status", row["status"], "active",
                    f"reappeared (missing since {row['missing_since']})")
        if row["removed_at"] is not None:
            add_history(conn, listing_id, run_id, now, "removed_at", row["removed_at"], None, "reappeared")
            add_history(conn, listing_id, run_id, now, "removal_evidence", row["removal_evidence"], None, "reappeared")
    conn.execute(
        "UPDATE listings SET status='active', last_seen_at=?, last_seen_run_id=?, missing_since=NULL, miss_count=0, "
        "removed_at=NULL, removal_evidence=NULL WHERE id=?", (now, run_id, listing_id))
    return reopened


@dataclass
class Check:
    """Answer of a source to 'is this listing gone?'."""
    outcome: str                 # 'removed' | 'alive' | 'inconclusive'
    evidence: str                # short code, e.g. 'detail_404'
    record: dict | None = None   # fresh normalized fields when the source returned the listing
    raw: dict | None = None


def _set_removed(conn, run_id, now, row, evidence):
    conn.execute("UPDATE listings SET status='removed', removed_at=?, removal_evidence=? WHERE id=?",
                 (row["missing_since"], evidence, row["id"]))
    add_history(conn, row["id"], run_id, now, "status", "missing", "removed", evidence)
    add_history(conn, row["id"], run_id, now, "removed_at", None, row["missing_since"], evidence)
    add_history(conn, row["id"], run_id, now, "removal_evidence", None, evidence)


def apply_removals(conn, run_id: int, now: str, check_fn=None, absent_after: int = 3,
                   max_checks: int = 40, absence_is_evidence: bool = True, skip_fn=None,
                   only_ids=None, missing_at: str | None = None, kind: str | None = None) -> dict:
    """Run the removal state machine for the source of `run_id`.

    Refuses to do anything unless the run's search was complete: a failed or partial run never marks a listing.
    `check_fn(listing_row) -> Check` asks the source for its own signal; it may raise to stop further checks.

    Never does anything for the mail sources (`db.MAIL_SOURCES`): an alert e-mail is no "seen in search" signal.

    `absence_is_evidence=False` (source whose list only holds recent ads): being absent proves nothing.
    A listing is then touched only by an answer of the source: 'removed' closes it, 'alive' counts as
    seen, anything else leaves it exactly as it was. `skip_fn(row)` spares listings checked recently.

    Evidence-based path (`only_ids`: listing ids, `missing_at`: time of the evidence): the caller names the listings
    of the run's source that an explicit piece of evidence says are absent, and when. Only those are looked at,
    whatever the run (no complete search is needed, and the mail sources are accepted: this is the only way they
    are ever marked); `missing_since` is `missing_at` instead of the start of the run. Everything else is the same
    machine.

    `kind` ("rent" | "buy", docs/ARCHITECTURE-H.md §11.2): only the listings of that kind are looked at. A search of
    one kind never shows the ads of the other: their absence from it is no evidence (a household that switched from
    rent to buy keeps its rental rows exactly as they were). None: every listing of the source (before lot H).
    """
    run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    counts = {"missing": 0, "removed": 0, "checks": 0}
    evidence = only_ids is not None
    if not run or (evidence and not only_ids):
        return counts
    if not evidence and not run["search_complete"]:
        return counts
    if not evidence and run["source"] in MAIL_SOURCES:      # absence from a mail / capture run means nothing
        return counts
    if evidence:
        ids = sorted({int(i) for i in only_ids})
        rows = [r for i in range(0, len(ids), 500) for r in conn.execute(
            f"SELECT * FROM listings WHERE source=? AND status IN ('active','missing') AND id IN ({','.join('?' * len(ids[i:i + 500]))}) "
            "ORDER BY id", [run["source"]] + ids[i:i + 500])]
    else:
        rows = conn.execute(
            "SELECT * FROM listings WHERE source=? AND status IN ('active','missing') "
            "AND (last_seen_run_id IS NULL OR last_seen_run_id != ?) "
            "ORDER BY last_check_at IS NOT NULL, last_check_at, id", (run["source"], run_id)).fetchall()
    if kind is not None:
        rows = [r for r in rows if deal.of(r) == kind]
    since = missing_at if evidence and missing_at else run["started_at"]
    can_check = check_fn is not None

    def ask(row):
        nonlocal can_check
        if not can_check or counts["checks"] >= max_checks:
            return None
        counts["checks"] += 1
        try:
            check = check_fn(row)
        except Exception as e:  # blocked or network error: no more checks in this run
            log.warning("removal check stopped for %s: %s", run["source"], e)
            can_check = False
            conn.execute("UPDATE listings SET last_check_at=?, last_check_result=? WHERE id=?",
                         (now, f"error: {type(e).__name__}", row["id"]))
            return None
        conn.execute("UPDATE listings SET last_check_at=?, last_check_result=? WHERE id=?",
                     (now, f"{check.outcome}: {check.evidence}", row["id"]))
        return check

    def to_missing(row):
        conn.execute("UPDATE listings SET status='missing', missing_since=?, miss_count=1 WHERE id=?",
                     (since, row["id"]))
        add_history(conn, row["id"], run_id, now, "status", "active", "missing",
                    "absence established by evidence" if evidence else "absent from a complete run")
        counts["missing"] += 1

    for row in rows:
        lid = row["id"]
        if not absence_is_evidence:
            if skip_fn is not None and skip_fn(row):
                continue
            check = ask(row)
            if check is None or check.outcome == "inconclusive":
                continue
            if check.outcome == "alive":
                mark_seen(conn, run_id, now, lid)       # the source itself says it is still online
                continue
            if row["status"] == "active":
                to_missing(row)
            row = conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
            _set_removed(conn, run_id, now, row, check.evidence)
            counts["removed"] += 1
            continue

        if row["status"] == "active":
            to_missing(row)
        else:
            conn.execute("UPDATE listings SET miss_count=miss_count+1 WHERE id=?", (lid,))
        row = conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
        check = ask(row)
        if check is not None:
            if check.outcome == "removed":
                _set_removed(conn, run_id, now, row, check.evidence)
                counts["removed"] += 1
                continue
            if check.outcome == "alive" and check.record:
                # still published but outside the search (e.g. rent raised above the collected range)
                upsert_listing(conn, run_id, now, row["source"], row["source_id"], check.record, check.raw,
                               seen=False, needs_detail=bool(row["needs_detail"]))
        if row["miss_count"] >= absent_after:
            _set_removed(conn, run_id, now, row, "absent")
            counts["removed"] += 1
    return counts


def counts_by_status(conn, source: str) -> dict:
    out = {"active": 0, "missing": 0, "removed": 0}
    for r in conn.execute("SELECT status, COUNT(*) n FROM listings WHERE source=? GROUP BY status", (source,)):
        out[r["status"]] = r["n"]
    return out
