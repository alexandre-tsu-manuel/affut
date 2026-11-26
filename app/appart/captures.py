"""Browser captures -> listings (`python -m appart captures [--reprocess]`, and one step of `collect`).

The owner's Chrome extension posts what leboncoin / seloger / pap pages showed while HE browsed them (pap: first
parser, UNVALIDATED — capture_parsers, "PAP"); the dashboard stores
each capture as a JSON file plus a row of `captures` in its own database (web/dash/capture.py). This module reads
those two, never the sites: it makes NO network request (the only one of the whole step is the local routing engine
for the drive-time cut, like every source).

    pending capture --capture_parsers.parse--> drafts --scope rules--> store.upsert_listing (source = site)

Merge rules (per listing, state kept in `raw_json.capture`):
- a draft of an ad page (`ad`) and a draft of a search result (`search`) are kept apart; the listing's fields are
  the search fields overridden by the ad-page fields, except the rent when a NEWER search page shows another one;
- within one kind a newer capture overrides an older one field by field; an older one (reprocessing, captures
  processed out of order) only fills what is still unknown;
- `first_seen_at` = the earliest capture (or alert e-mail), `last_seen_at` = the latest page that displayed the ad;
- a listing first known from an alert e-mail (same source and id; for SeLoger also the same picture, see
  `_adopt_placeholder`) is completed in place: one row, its history kept;
- nothing is inferred from the absence of an ad from ONE captured page (one page of a filtered search). Absence only
  counts in a COMPLETE WALK of a search by the extension's autopilot, and an ad page found gone in the owner's
  browser closes a listing: see "absences" below (`apply_absences`).

Bookkeeping: table `capture_log` of the main database (one row per capture, with the parser version: a capture is
processed again when `capture_parsers.PARSER_VERSION` is higher, or with `--reprocess`), and `captures.processed_at`
of the dashboard database, set when a capture was parsed without error.
"""
from __future__ import annotations

import json
import os
import logging
import sqlite3
import time
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import capture_parsers as cp
from . import deal as deal_mod
from . import sale_rules
from .communes import canonicalize
from .config import Config
from .db import utcnow
from .photosrc import GUARDED_SOURCES, REJECTED_DIR, captures_dir, is_foreign, local_photos, own_keys
from .sources.base import scope_check
from .store import OUT_OF_SCOPE, Check, add_history, apply_removals, get_listing, mark_seen, signature, site_time, upsert_listing

log = logging.getLogger("appart.captures")

MAX_CAPTURES_PER_RUN = 400
BUSY_SECONDS = 120              # clean_photos leaves alone a photo folder the dashboard wrote this recently
RENT_FIELDS = ("rent_cc", "rent_hc", "charges", "charges_known")


def dashboard_db(cfg: Config) -> Path:
    conf = cfg.raw.get("captures", {})
    return (cfg.base / conf.get("dashboard_db", "../var/dashboard.db")).resolve()


# ---- reading the dashboard's side -----------------------------------------------------------------------------
def _dash_connect(cfg: Config, readonly: bool = True):
    path = dashboard_db(cfg)
    if not path.exists():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10) if readonly else sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def capture_rows(cfg: Config) -> list[dict]:
    """Rows of `captures` (dashboard database), oldest first, without those replaced by a later capture of the same
    page view (`superseded_by`; column absent in older databases). [] when the database or the table is absent."""
    conn = _dash_connect(cfg)
    if conn is None:
        return []
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM captures ORDER BY received_at, id")]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    # the same page view captured again (progressive captures): only its latest version counts
    return [r for r in rows if not r.get("superseded_by")]


def _mark_processed(cfg: Config, ids: list[str], now: str) -> None:
    if not ids:
        return
    conn = _dash_connect(cfg, readonly=False)
    if conn is None:
        return
    try:
        with conn:
            conn.executemany("UPDATE captures SET processed_at=? WHERE id=? AND processed_at IS NULL",
                             [(now, i) for i in ids])
    finally:
        conn.close()


def pending(conn, cfg: Config, reprocess: bool = False, site: str | None = None) -> list[dict]:
    """Captures to process, oldest first: never processed, or processed by an older parser version (errors
    included); every capture with `reprocess`. `site`: only the captures of that site (with `reprocess`: the
    targeted way to read one site's captures again after ITS parser changed, without raising PARSER_VERSION, which
    makes every stored capture of every site be read again, MAX_CAPTURES_PER_RUN per run)."""
    rows = capture_rows(cfg)
    if site:
        rows = [r for r in rows if r["site"] == site]
    if reprocess:
        return rows
    done = {r["capture_id"]: r for r in conn.execute(
        "SELECT capture_id, parser_version, deal_kind, household_kind, sale_rules FROM capture_log")}
    kind = getattr(cfg, "deal", "rent")

    def again(r) -> bool:
        d = done.get(r["id"])
        if d is None or d["parser_version"] < cp.PARSER_VERSION:
            return True
        # a sale page read with other sale rules than today's (sale_rules.fingerprint): read again, it may now be
        # understood; a page of the household's kind processed while the household searched the other kind (its
        # ads were set aside as `deal:<kind>`): read again for the kind searched now
        if d["deal_kind"] == "buy" and d["sale_rules"] != sale_rules.fingerprint(r["site"]):
            return True
        return bool(d["household_kind"]) and d["household_kind"] != kind and d["deal_kind"] == kind
    return [r for r in rows if again(r)]


def read_capture(cfg: Config, row: dict) -> dict:
    root = captures_dir(cfg)
    path = (root / row["path"]).resolve()
    if root not in path.parents:
        raise cp.ParseProblem("capture path outside the captures directory")
    return json.loads(path.read_text(encoding="utf-8"))


# ---- merge ---------------------------------------------------------------------------------------------------
@dataclass
class Seen:
    """One draft with the capture it comes from."""
    draft: cp.Draft
    capture_id: str
    received_at: str
    path: str


def _part(old: dict | None, s: Seen) -> tuple[dict, bool]:
    """State of one kind (`search` or `ad`) after this draft. Returns (part, newer): `newer` False when the stored
    state comes from a later capture (the draft then only fills unknown fields)."""
    d = s.draft
    new = {"capture_id": s.capture_id, "received_at": s.received_at, "path": s.path, "basis": d.basis,
           "record": d.record, "facts": d.facts, "extra": d.extra}
    if not old:
        return new, True
    if (old.get("extra") or {}).get("parser") == "pap-unvalidated" and (d.extra or {}).get("parser") == "pap-ad":
        # what the first, unvalidated pap parser read is not merged into the reading of the validated one (it took
        # the commune for a street, the commune's postal code for the ad's, a site slogan for the description…)
        return new, True
    # an ad the page did not display comes from a stale blob (state of an earlier page of the tab): its data is
    # older than the capture, so it only fills what is unknown
    if d.shown and (s.received_at, s.capture_id) >= (old.get("received_at") or "", old.get("capture_id") or ""):
        first, last, meta = old, new, new
    else:
        first, last, meta = new, old, old
    out = {k: meta.get(k) for k in ("capture_id", "received_at", "path", "basis")}
    for k in ("record", "facts", "extra"):
        out[k] = {**(first.get(k) or {}), **(last.get(k) or {})}
    # the later page STATES what its price is (with or without charges) and the earlier one said otherwise, or
    # only assumed: the earlier rent fields are not mixed with the stated ones
    fb, lb = (first.get("extra") or {}).get("price_basis"), (last.get("extra") or {}).get("price_basis")
    if lb in ("cc", "hc") and fb != lb:
        for f in RENT_FIELDS:
            if f not in (last.get("record") or {}):
                out["record"].pop(f, None)
    # a rent stated WITHOUT charges and no charges amount: the rent with charges cannot be known. A `rent_cc` here
    # is the same price once assumed "with charges" by a result card (states merged before this rule existed)
    if out["extra"].get("price_basis") == "hc" and out["record"].get("charges") is None:
        out["record"].pop("rent_cc", None)
    # a full photo list is not replaced by the few pictures of a result card
    if (last.get("extra") or {}).get("photos_partial") and not (first.get("extra") or {}).get("photos_partial") \
            and (first.get("record") or {}).get("photos"):
        out["record"]["photos"] = first["record"]["photos"]
        out["record"]["thumbnail_url"] = first["record"].get("thumbnail_url") or out["record"].get("thumbnail_url")
        out["extra"].pop("photos_partial", None)
    # ... nor a full description by a cut one
    fd, ld = (first.get("record") or {}).get("description"), (last.get("record") or {}).get("description")
    if fd and ld and (last.get("extra") or {}).get("description_is_truncated") and len(fd) >= len(ld) \
            and fd.startswith(ld.rstrip(". …")[:200]):
        out["record"]["description"] = fd
        if not (first.get("extra") or {}).get("description_is_truncated"):
            out["extra"].pop("description_is_truncated", None)
    _keep_established(out["extra"], first.get("extra") or {}, last.get("extra") or {})
    return out, meta is new


def _keep_established(extra: dict, first: dict, last: dict) -> None:
    """pap, result cards. `proximity`: False (seen among the exact results of a search) is never lost to a later
    sighting among the nearby results (True) or of unknown kind (None); True is not lost to unknown. `featured`
    ("À la une" card): stays only while EVERY sighting was one. Parts written before these keys existed (no
    `proximity` key) say nothing."""
    said = [(p["proximity"], p.get("proximity_basis")) for p in (last, first) if "proximity" in p]
    if said:
        value, basis = next((x for x in said if x[0] is False), None) or next((x for x in said if x[0] is True), None) or said[0]
        extra["proximity"], extra["proximity_basis"] = value, basis
    if "proximity" in first and "proximity" in last and not (first.get("featured") and last.get("featured")):
        extra.pop("featured", None)


def in_search(d: cp.Draft) -> bool:
    """Does this result card make its ad one of the ads the SEARCH lists (`listing_searches`, the base of "absent
    from a complete walk = missing")? Not when pap.fr showed it among the nearby results (`extra.proximity` True),
    nor when that is unknown (None: a capture of a `/proximite/` address without card-level information), nor for
    an "À la une" card (promoted: shown on the page whatever the page; seen once, 2026-11-17, with a furnished flat
    in a search for unfurnished ones). Such an ad is stored and shown online like any other; it is simply never
    EXPECTED in the walks of that search. Every other site: always."""
    ex = d.extra or {}
    if "proximity" in ex and ex["proximity"] is not False:
        return False
    return not ex.get("featured")


def combine(search: dict | None, ad: dict | None) -> tuple[dict, dict, dict]:
    """(record, facts, extra) of the listing from its two parts: the ad page wins, the search page fills; a newer
    search page showing another rent wins for the rent. When the ad page states the basis of its price (with /
    without charges) and the search page did not, or said otherwise, the rent fields are the ad page's alone."""
    s_rec, a_rec = dict((search or {}).get("record") or {}), dict((ad or {}).get("record") or {})
    facts = {**((search or {}).get("facts") or {}), **((ad or {}).get("facts") or {})}
    extra = {**((search or {}).get("extra") or {}), **((ad or {}).get("extra") or {})}
    s_basis, a_basis = ((search or {}).get("extra") or {}).get("price_basis"), ((ad or {}).get("extra") or {}).get("price_basis")
    card_price = None
    if a_basis in ("cc", "hc") and s_basis != a_basis and (a_rec.get("rent_cc") is not None or a_rec.get("rent_hc") is not None):
        # the ad page states the basis of its price; the result page said otherwise or only assumed "with charges"
        # (a SeLoger result card shows no label): the rent fields come from the ad page alone
        card_price = s_rec.get("rent_cc") if s_rec.get("rent_cc") is not None else s_rec.get("rent_hc")
        for f in RENT_FIELDS:
            s_rec.pop(f, None)
        if s_basis is not None:
            extra["price_basis_was"] = s_basis
    rec = {**s_rec, **a_rec}
    # the site's dates (store.site_dates): the earliest publication date of the two parts, the latest date of all
    pubs = [v for v in (s_rec.get("published_at"), a_rec.get("published_at")) if site_time(v)]
    dates = pubs + [v for v in (s_rec.get("site_updated_at"), a_rec.get("site_updated_at")) if site_time(v)]
    if pubs:
        rec["published_at"] = min(pubs, key=site_time)
    if dates:
        rec["site_updated_at"] = max(dates, key=site_time)
    if card_price is not None and (search.get("received_at") or "") > (ad.get("received_at") or ""):
        # ... and a NEWER result page showing another amount: it is the same headline price, on the ad's basis
        f = "rent_hc" if a_basis == "hc" else "rent_cc"
        if a_rec.get(f) is not None and abs(card_price - a_rec[f]) >= 1:
            other, ch = ("rent_cc" if f == "rent_hc" else "rent_hc"), rec.get("charges")
            rec[f], extra["price_from"] = card_price, "newer search page"
            rec[other] = None if ch is None or a_rec.get(other) is None else (card_price + ch if f == "rent_hc" else card_price - ch)
    elif search and ad and (search.get("received_at") or "") > (ad.get("received_at") or ""):
        for f in ("rent_cc", "rent_hc"):
            if s_rec.get(f) is not None and a_rec.get(f) is not None and abs(s_rec[f] - a_rec[f]) >= 1:
                rec[f] = s_rec[f]
                extra["price_from"] = "newer search page"
                other = "rent_hc" if f == "rent_cc" else "rent_cc"
                ch = rec.get("charges")
                if s_rec.get(other) is not None:
                    rec[other] = s_rec[other]
                elif ch is not None:
                    rec[other] = rec[f] - ch if f == "rent_cc" else rec[f] + ch
                else:
                    rec[other] = None                    # the split of the ad page no longer adds up
                break
    if rec.get("deal") == "buy" and search and ad and (search.get("received_at") or "") > (ad.get("received_at") or "") \
            and s_rec.get("price") is not None and a_rec.get("price") is not None and abs(s_rec["price"] - a_rec["price"]) >= 1:
        rec["price"], extra["price_from"] = s_rec["price"], "newer search page"      # a sale: the headline price
    if extra.get("price_basis") == "hc" and rec.get("rent_cc") is None and rec.get("rent_hc") is not None:
        rec["rent_cc"] = None        # written as unknown: the column may still hold the price once ASSUMED with charges
    if ad and (ad.get("record") or {}).get("photos"):
        extra.pop("photos_partial", None)
    if ad and (ad.get("record") or {}).get("description"):
        extra.pop("description_is_truncated", None)
    return rec, facts, extra


def _raw_of(row) -> dict:
    try:
        raw = json.loads(row["raw_json"] or "{}") if row is not None else {}
    except ValueError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def _adopt_placeholder(conn, s: Seen) -> None:
    """SeLoger alert e-mails for new ads quote no ad address (opaque click-tracking links), only a picture of the
    ad: such a listing is stored by `mail.py` under the id `img-<picture key>`. When a capture shows an ad whose
    gallery holds that picture, the e-mail's row becomes this ad (id and URL corrected, history kept)."""
    d = s.draft
    if d.site != "seloger" or get_listing(conn, d.site, d.external_id) is not None:
        return
    for key in d.extra.get("image_keys") or []:
        row = get_listing(conn, d.site, f"img-{key}")
        if row is not None:
            conn.execute("UPDATE listings SET source_id=?, url=? WHERE id=?",
                         (d.external_id, d.record.get("url") or row["url"], row["id"]))
            conn.execute("DELETE FROM scope_skips WHERE source=? AND source_id=?", (d.site, f"img-{key}"))
            log.info("seloger: e-mail listing img-%s is ad %s", key[:8], d.external_id)
            return
    for key in d.extra.get("image_keys") or []:
        conn.execute("DELETE FROM scope_skips WHERE source=? AND source_id=?", (d.site, f"img-{key}"))


def _too_far(conn, cfg: Config, seens: list[Seen]) -> dict[tuple, float]:
    """New ads with a position whose routed drive exceeds scope.drive_max_store_min (one call of the local routing
    engine; nothing is excluded on a straight-line estimate, nor on a city-level position)."""
    limit = cfg.scope.get("drive_max_store_min")
    if not limit:
        return {}
    cands: dict[tuple, cp.Draft] = {}
    for s in seens:
        d = s.draft
        key = (d.site, d.external_id)
        if d.record.get("lat") is None or d.record.get("lon") is None or d.record.get("geo_precision_m") is None:
            continue
        if key in cands or get_listing(conn, *key) is not None:
            continue
        if scope_check(cfg, canonicalize(cfg.commune_index, dict(d.record)))[0] is False:
            continue
        cands[key] = d
    if not cands:
        return {}
    from .features.commute import drive_times
    rows = drive_times([(d.record["lat"], d.record["lon"]) for d in cands.values()], cfg)
    return {k: r["minutes"] for k, r in zip(cands, rows) if r["method"] != "estimate" and r["minutes"] > float(limit)}


PAP_SHARED_SLUG = re.compile(r"/annonces/colocation-", re.I)


def shared_ad(site: str | None, url, facts: dict | None) -> bool:
    """A ROOM in a shared flat ("colocation"), not a whole dwelling. pap: the ad page says so (`facts.shared`, read
    from "Type de bien: Colocation" / the tag "Chambre en colocation"), or the ad address does
    (`/annonces/colocation-…-r<digits>`), or the kind read from that slug by a result card."""
    facts = facts or {}
    if facts.get("shared") is True:
        return True
    if site == "pap":
        return str(facts.get("kind_label") or "").strip().lower() == "colocation" \
            or bool(isinstance(url, str) and PAP_SHARED_SLUG.search(urlsplit(url).path))
    return False


def scope_of(cfg: Config, rec: dict, facts: dict | None = None, site: str | None = None) -> tuple[bool | None, str | None]:
    """`scope_check` plus what the columns do not hold: a flat-share room is outside the scope unless
    `[scope] shared = true` (config.toml)."""
    if not cfg.scope.get("shared", False) and shared_ad(site, rec.get("url"), facts):
        return False, "flat-share"
    return scope_check(cfg, rec)


def apply(conn, cfg: Config, run_id: int, s: Seen, too_far: dict | None = None) -> tuple[str, int | None]:
    """Store one draft. Returns (state, listing id): state = new | changed | same | out_of_scope."""
    d = s.draft
    _adopt_placeholder(conn, s)
    row = get_listing(conn, d.site, d.external_id)
    if row is not None and deal_mod.of(row) != deal_mod.of(d.record):
        # the same ad id, read as the other kind (rent / sale): the stored row is never turned into the other kind,
        # nor mixed with it (a sale price never in a rent column); the draft is set aside
        conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, decided_at) VALUES (?,?,?,?,?)",
                     (d.site, d.external_id, signature(d.record), f"deal:{deal_mod.of(d.record)}", s.received_at))
        return "out_of_scope", None
    raw = _raw_of(row)
    state = dict(raw.get("capture") or {})
    before = state.get(d.kind) or {}
    part, newer = _part(state.get(d.kind), s)
    state[d.kind] = part
    rec, facts, extra = combine(state.get("search"), state.get("ad"))
    if (before.get("extra") or {}).get("parser") == "pap-unvalidated" and (part.get("extra") or {}).get("parser") == "pap-ad":
        # the reading of the unvalidated first parser was replaced (`_part`): a field only IT gave is written back
        # as unknown (it had stored the commune's name as the street of an ad whose owner gives none)
        for k in before.get("record") or {}:
            if k not in rec:
                rec[k] = None
    state["facts"], state["extra"] = facts, extra
    rec = canonicalize(cfg.commune_index, rec)
    if row is None:
        sig = signature({k: v for k, v in rec.items() if k not in ("photos", "thumbnail_url", "site_updated_at")})
        skip = conn.execute("SELECT search_sig, reason FROM scope_skips WHERE source=? AND source_id=?",
                            (d.site, d.external_id)).fetchone()
        reason = None
        # a `deal:` verdict depends on the kind the household searches, not on the ad: always decided again
        if skip is not None and skip[0] == sig and not str(skip[1] or "").startswith("deal:"):
            return "out_of_scope", None
        scope, reason = scope_of(cfg, rec, facts, d.site)
        if scope is not False and too_far and (d.site, d.external_id) in too_far:
            scope = False
            reason = f"drive {too_far[(d.site, d.external_id)]:.0f} min > {cfg.scope['drive_max_store_min']}"
        if scope is False:                             # unknown commune / rooms / surface (None) is stored
            conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, decided_at) "
                         "VALUES (?,?,?,?,?)", (d.site, d.external_id, sig, reason or "out of scope", s.received_at))
            return "out_of_scope", None
    new_raw = {"capture": state}
    key = "detail" if d.kind == "ad" else "search"
    # the site's own object: kept from the newest capture, but a result card never replaces a blob object
    old_basis = ((raw.get("capture") or {}).get(d.kind) or {}).get("item_basis")
    if key not in raw or (newer and not (d.basis == "html" and old_basis not in (None, "html"))):
        new_raw[key] = d.item
        state[d.kind]["item_basis"] = d.basis
    else:
        state[d.kind]["item_basis"] = old_basis
    lid, st = upsert_listing(conn, run_id, s.received_at, d.site, d.external_id, rec, new_raw, seen=False,
                             detail_fetched=d.kind == "ad")
    cur = conn.execute("SELECT first_seen_at, last_seen_at, status, missing_since FROM listings WHERE id=?", (lid,)).fetchone()
    if s.received_at < cur["first_seen_at"]:
        conn.execute("UPDATE listings SET first_seen_at=? WHERE id=?", (s.received_at, lid))
    # the page displayed it: evidence that it is online — at the time of the capture. A capture older than the
    # evidence of absence (reprocessing, captures processed late) never reopens a missing / removed listing.
    if d.shown and st != "new" and (cur["missing_since"] is None or s.received_at > cur["missing_since"]) \
            and (s.received_at > cur["last_seen_at"] or (s.received_at == cur["last_seen_at"] and cur["status"] != "active")):
        mark_seen(conn, run_id, s.received_at, lid)
    return st, lid


# ---- absences: complete walks of a search, ad pages found gone ---------------------------------------------------
# The dashboard stores what the extension reports (tables `capture_walks` and `capture_gone` of its database, read
# here, never written). Rules, applied once per walk / event, in the order they were received, after the captures:
#
#   complete walk of search S on site X, at time T (reception of its first page capture):
#     listing of X displayed earlier by a search capture of S (`listing_searches`), not listed by the walk, not
#     shown online by any page since T
#       first walk without it   -> `missing`, `missing_since` = T                       (store.apply_removals)
#       again absent from a complete walk of S at least INFER_HOURS after that first one, never shown since
#                               -> `removed`, `removed_at` = `missing_since`, evidence `absent_2_walks` (INFERRED)
#       shown online since its first absence (its ad page was opened) and absent from S again
#                               -> it left that search, not the site: S no longer speaks for it (`left_at`)
#   suspect walk (no ad, or fewer than SUSPECT_RATIO of the previous complete walk of S, or of the number of results
#     the site announced) and incomplete walks: nothing changes; a suspect walk is a PROBLEM line of `status`
#   `gone` event (the ad address answered 404 / 410 or showed the site's "no longer online" page) at time G
#       -> `removed`; `removed_at` = `missing_since` when a walk had already missed it, else G; evidence
#          `detail_404` / `detail_410` / `page_expired`. An `unknown` event changes nothing.
#   a missing / removed listing displayed again by any LATER capture -> `active` (`apply` above, store.mark_seen)
#
# Timestamps follow the convention of the other sources: `last_seen_at` = last sighting, `missing_since` /
# `removed_at` = first evidence of absence; the ad disappeared between the two (both bounds are stored).
# A listing never displayed by a search capture (known from alert e-mails only) has no `listing_searches` row: no
# walk ever touches it.
SUSPECT_RATIO = 0.6
INFER_HOURS = 12.0
GONE_EVIDENCE = {"http-404": "detail_404", "http-410": "detail_410"}
INFERRED_EVIDENCE = "absent_2_walks"
# pap: an ad address redirected to a LISTING page of the site (`capture_gone.evidence = 'redirect'`, `to_kind =
# 'search'`): evidence, not proof — see `_apply_redirect`. `removal_evidence` of a listing closed that way:
REDIRECT_SITES = ("pap",)
REDIRECT_EVIDENCE = "redirect_2"                        # redirected twice, INFER_HOURS apart
REDIRECT_WALK_EVIDENCE = "redirect_absent_walk"         # redirected, then absent from a complete walk of its search
REDIRECT_AFTER_ABSENCE = "absent_walk_redirect"         # absent from a complete walk, then redirected INFER_HOURS later
SITE_DOMAINS = {"leboncoin": "leboncoin.fr", "seloger": "seloger.com", "pap": "pap.fr"}
SEARCH_PATHS = {     # = SEARCH_PATHS of the extension (lib/core.js)
    # pap (real captures, 2026-11-17): `/annonce/<slug>` — and, as the list is scrolled, the address pap.fr rewrites
    # (history API) to `/annonce/<slug>-<N>` for the result pages N = 2.., then `/proximite/<slug>-<N>` once the exact
    # results are exhausted and it lists nearby places. Never an ad address (…-r<digits>). The signature is computed
    # by `PAP_SEARCH` below; this pattern only says "a search address".
    "pap": (re.compile(r"^/(?:annonce|proximite)/(?![a-z0-9-]*-r\d{6,}/?$)[a-z0-9-]+/?$", re.I),),
    "leboncoin": (re.compile(r"^/(?:recherche|c|cl|f)(?:/|$)", re.I), re.compile(r"^/[a-z_]+/(?:offres|demandes)(?:/|$)", re.I)),
    "seloger": (re.compile(r"^/(?:list\.html?|classified-search|recherche)(?:[/.]|$)", re.I), re.compile(r"^/(?:immobilier|annonces)/.", re.I)),
}
# Parameters that do not change which ads a search lists: = SEARCH_VOLATILE of the extension. Keep the two in step.
SEARCH_VOLATILE = re.compile(r"^(?:page|from|sa|saved_id_view|m|serp_view|ln|utm_.*|at_.*|gclid|fbclid|xtor)$", re.I)
# pap: the whole search is in the PATH (place, geo codes and criteria are in the slug), so every query parameter is
# dropped — tracking, and the `a=<alert id>` PAP's own e-mails add: a search opened from an e-mail is the same search.
# = sites[].volatile_params of pap in web/dash/capture_config.json (the extension applies that file).
SEARCH_VOLATILE_BY_SITE = {"pap": re.compile(r"^.{0,200}$", re.S)}
# pap: EXACT rule shared with the extension. Path in lower case, trailing slash removed, must match PAP_SEARCH and not
# be an ad address (PAP_AD); signature = "pap /annonce/" + group 1 + "?" for both prefixes: the page suffix
# `-<1 to 3 digits>` is dropped, and `/proximite/<slug>-N` is the SAME search as `/annonce/<slug>` (its nearby
# results). A slug whose own last token is 1-3 digits would lose it (accepted; none seen in real addresses).
PAP_SEARCH = re.compile(r"^/(?:annonce|proximite)/([a-z0-9-]+?)(?:-(\d{1,3}))?$")
PAP_AD = re.compile(r"-r\d{6,}$")
MAX_SIGNATURE = 2000


def search_signature(url: str | None) -> str | None:
    """The search an address belongs to, whatever its page: "<site> <path>?<key=value&...>", parameters decoded and
    sorted, without the volatile ones, comma-separated values sorted. None when it is not a search address of one
    of the capture sites. Same rule as `searchSignature` of the extension (shared test vectors)."""
    try:
        u = urlsplit((url or "").strip())
        host = (u.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    site = next((n for n, d in SITE_DOMAINS.items() if host == d or host.endswith("." + d)), None)
    if u.scheme.lower() != "https" or site is None or not any(rx.search(u.path) for rx in SEARCH_PATHS[site]):
        return None
    if site == "pap":
        path = u.path.lower().rstrip("/")
        m = PAP_SEARCH.match(path)
        if not m or PAP_AD.search(path):
            return None
        sig = f"pap /annonce/{m.group(1)}?"
        return sig if len(sig) <= MAX_SIGNATURE else None
    volatile = SEARCH_VOLATILE_BY_SITE.get(site, SEARCH_VOLATILE)
    pairs = sorted(k + "=" + (",".join(sorted(x.strip() for x in v.split(","))) if "," in v else v)
                   for k, v in parse_qsl(u.query, keep_blank_values=True) if not volatile.match(k))
    sig = f"{site} {u.path.lower().rstrip('/') or '/'}?{'&'.join(pairs)}"
    return sig if len(sig) <= MAX_SIGNATURE else None


WALK_MODES = (None, "", "param", "scroll")


# ---- the owner's own searches: which search captures and walks count ---------------------------------------------
# A search page captured in the owner's browser is not always HIS search. Seen 2026-11-17: pap.fr answered the address
# of a removed ad with the listing page of its town (`/annonce/locations-pontoise-95-g43636`); the extension captured
# that page as a search, and its autopilot then walked it and opened its ads. Such a FOREIGN search must never say
# which ads the owner's search lists.
# Rule (explicit, per site): a site DECLARES the owner's search(es) by
#   - `sites[].autopilot.start_search` of the capture configuration (web/dash/capture_config.json), and / or
#   - a row of `capture_walk_start(site, url, set_at, login)` of the dashboard database (the search the owner pinned;
#     table absent in older dashboards: read defensively).
# For a site with at least one declared search, ONLY the search captures and walks whose signature is a declared one
# count: they alone write `listing_searches` and are applied as walks. Every other search of that site is foreign:
# its ads are still stored (scope rules, merge, "seen online": unchanged) but it gives no membership
# (`capture_log.search_role = 'foreign'`, an existing membership of that signature gets `left_at`), and its walks are
# logged `foreign` and mark nothing. A COMPLETE walk does not make a search the owner's: the autopilot walks whatever
# search the browser last showed, which is exactly how the foreign one was walked.
# A site that declares nothing (leboncoin, seloger today) keeps the former behaviour: every search counts.
def capture_config_path(cfg: Config) -> Path:
    """The capture configuration served to the extension (owned by the web server; read-only here):
    `[captures] capture_config` of config.toml, else `$APPART_CAPTURE_CONFIG`, else web/dash/capture_config.json."""
    conf = cfg.raw.get("captures", {})
    path = conf.get("capture_config") or os.environ.get("APPART_CAPTURE_CONFIG") or "../web/dash/capture_config.json"
    return (cfg.base / path).resolve()


def owner_searches(cfg: Config, conn=None) -> dict[str, set[str]]:
    """{site: {signatures of the owner's declared searches}}; a site without declaration is absent (= every search
    of it counts). With `conn`, the configuration file's part is remembered in `meta.owner_searches`: when the file
    cannot be read (being rewritten, invalid JSON) the last declaration read stays in force instead of none."""
    out: dict[str, set[str]] = defaultdict(set)

    def add(site, url):
        sig = search_signature(url) if isinstance(url, str) else None
        if isinstance(site, str) and sig and sig.startswith(site + " "):
            out[site].add(sig)

    path = capture_config_path(cfg)
    from_file: dict[str, list[str]] | None = None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        for s in doc.get("sites") or []:
            if isinstance(s, dict) and isinstance(s.get("autopilot"), dict):
                ap = s["autopilot"]
                add(s.get("id"), ap.get("start_search_buy") if getattr(cfg, "deal", "rent") == "buy" and ap.get("start_search_buy")
                    else ap.get("start_search"))
        from_file = {k: sorted(v) for k, v in out.items()}
    except FileNotFoundError:
        from_file = {}                                   # no configuration at all: nothing declared by it
    except (OSError, ValueError, AttributeError, TypeError):
        log.warning("captures: capture configuration %s unreadable, last known owner's searches kept", path)
    if conn is not None:
        try:
            if from_file is None:
                row = conn.execute("SELECT value FROM meta WHERE key='owner_searches'").fetchone()
                for site, sigs in (json.loads(row[0]) if row else {}).items():
                    out[site].update(x for x in sigs if isinstance(x, str))
            else:
                value = json.dumps(from_file, sort_keys=True)
                row = conn.execute("SELECT value FROM meta WHERE key='owner_searches'").fetchone()
                if row is None or row[0] != value:
                    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('owner_searches', ?)", (value,))
                    conn.commit()
        except (sqlite3.Error, ValueError, AttributeError):
            pass
    for r in _dash_rows(cfg, "SELECT site, url FROM capture_walk_start"):       # [] when the table does not exist
        add(r.get("site"), r.get("url"))
    return dict(out)


def foreign_search(owned: dict[str, set[str]], site: str, sig: str | None) -> bool:
    """A search of a site that declares the owner's search(es), and is none of them."""
    return bool(sig) and site in owned and sig not in owned[site]


def site_id(site: str, external_id) -> str:
    """An ad id as `listings.source_id` writes it. pap: "r<digits>" (capture_parsers.pap_id_from_url); a walk or a
    `gone` event that names the same ad by its digits alone is read as that id — a walk whose ids had another
    shape than the listings' would otherwise find every known ad "absent"."""
    sid = str(external_id).strip()
    if site == "pap":
        sid = sid.lower()
        return "r" + sid if sid.isdigit() else sid
    return sid


def note_search(conn, listing_id: int, site: str, sig: str, received_at: str, capture_id: str) -> None:
    """A search capture of search `sig` displayed the listing at `received_at`."""
    row = conn.execute("SELECT * FROM listing_searches WHERE listing_id=? AND signature=?", (listing_id, sig)).fetchone()
    if row is None:
        conn.execute("INSERT INTO listing_searches(listing_id, signature, site, first_seen_at, last_seen_at, last_capture_id) "
                     "VALUES (?,?,?,?,?,?)", (listing_id, sig, site, received_at, received_at, capture_id))
        return
    if received_at < row["first_seen_at"]:
        conn.execute("UPDATE listing_searches SET first_seen_at=? WHERE listing_id=? AND signature=?", (received_at, listing_id, sig))
    if received_at > row["last_seen_at"]:
        # back in that search: whatever a walk concluded before this capture is over
        back = row["absent_since"] is None or received_at > row["absent_since"]
        conn.execute("UPDATE listing_searches SET last_seen_at=?, last_capture_id=?, n_seen=n_seen+1"
                     + (", absent_since=NULL, absent_walk_id=NULL, left_at=NULL" if back else "")
                     + " WHERE listing_id=? AND signature=?", (received_at, capture_id, listing_id, sig))


def backfill_searches(conn, cfg: Config) -> int:
    """Once: `listing_searches` for the listings stored before the table existed, from the newest search capture
    each one keeps in `raw_json.capture.search` (its address is in the dashboard's `captures` table)."""
    if conn.execute("SELECT 1 FROM meta WHERE key='listing_searches_backfill'").fetchone():
        return 0
    urls = {r["id"]: r["url"] for r in capture_rows(cfg) if r["page_type"] == "search"}
    owned = owner_searches(cfg, conn)                    # a search that is not the owner's gives no membership
    n = 0
    for r in conn.execute("SELECT id, source, raw_json FROM listings WHERE source IN ('leboncoin','seloger','pap')").fetchall():
        part = (_raw_of(r).get("capture") or {}).get("search") or {}
        sig = search_signature(urls.get(part.get("capture_id")))
        ex = part.get("extra") or {}
        if ("proximity" in ex and ex["proximity"] is not False) or ex.get("featured"):
            continue                                     # a nearby / promoted result: not an ad that search lists
        if sig and part.get("received_at") and sig.startswith(r["source"] + " ") and not foreign_search(owned, r["source"], sig):
            note_search(conn, r["id"], r["source"], sig, part["received_at"], part["capture_id"])
            n += 1
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('listing_searches_backfill', ?)", (str(n),))
    conn.commit()
    return n


def _dash_rows(cfg: Config, query: str) -> list[dict]:
    """Rows of a table of the dashboard database; [] when the database or the table is absent (older dashboard)."""
    conn = _dash_connect(cfg)
    if conn is None:
        return []
    try:
        return [dict(r) for r in conn.execute(query)]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _hours(a: str, b: str) -> float:
    """Hours from a to b (UTC ISO stamps); 0 when unreadable."""
    try:
        x, y = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (a, b))
        x, y = (t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in (x, y))
        return (y - x).total_seconds() / 3600
    except (ValueError, AttributeError):
        return 0.0


def _redirect_missing(conn, listing_id: int, missing_since: str | None) -> bool:
    """Is this listing `missing` because its ad address was redirected to a listing page (first redirect event,
    `gone_log.outcome = 'missing'`), and not seen since?"""
    return bool(missing_since) and conn.execute(
        "SELECT 1 FROM gone_log WHERE listing_id=? AND evidence='redirect' AND outcome='missing' AND received_at=?",
        (listing_id, missing_since)).fetchone() is not None


PAP_TOTAL = re.compile(r'"annonces_total"\s*:\s*"?(\d{1,6})')


def pap_walk_exact(cfg: Config, pages: list) -> tuple[int | None, int, int]:
    """pap, the captures of a walk's pages read again: (results the site announced, distinct ads shown as EXACT
    results, captures read). Announced = `annonces_total` of the blocks' `data-infinite-scroll` JSON (`cards[].batch`;
    the highest when the blocks disagree), None when no block says it. Exact = a card that is neither "À la une"
    (promoted: 3 per block, not counted by the site) nor a nearby result (`in_search`). Real walk of 2026-11-17:
    6 pages, 147 cards, 80 distinct ads, 64 of them exact = the 64 announced."""
    rows = {r["id"]: r for r in _dash_rows(cfg, "SELECT id, site, page_type, url, path, received_at FROM captures")}
    totals, exact, n_read = set(), set(), 0
    for p in pages if isinstance(pages, list) else []:
        row = rows.get(p.get("capture_id")) if isinstance(p, dict) else None
        if row is None:
            continue
        try:
            doc = read_capture(cfg, row)
            doc.setdefault("site", row["site"]), doc.setdefault("page_type", row["page_type"]), doc.setdefault("url", row["url"])
            drafts = cp.parse(doc)
        except (cp.ParseProblem, OSError, ValueError, AttributeError, TypeError):
            continue
        n_read += 1
        raw_cards = (doc.get("capture") or {}).get("cards")
        said = [c.get("batch") for c in (raw_cards if isinstance(raw_cards, list) else []) if isinstance(c, dict)]
        for d in drafts:
            if d.kind != "search":
                continue
            said.append((d.item or {}).get("batch"))
            if d.shown and in_search(d):
                exact.add(d.external_id)
        for b in said:
            m = PAP_TOTAL.search(b) if isinstance(b, str) else None
            if m:
                totals.add(int(m.group(1)))
    return (max(totals) if totals else None), len(exact), n_read


def _apply_walk(conn, cfg: Config, w: dict, run_for, now: str, owned: dict | None = None) -> dict:
    """One walk summary -> its `walk_log` row (as a dict). Changes listings only for a complete, plausible walk."""
    conf = cfg.raw.get("captures", {})
    ratio, infer_h = float(conf.get("walk_suspect_ratio", SUSPECT_RATIO)), float(conf.get("walk_infer_hours", INFER_HOURS))
    site, sig = w["site"], search_signature(w.get("url"))
    walk_at = w.get("first_capture_at") or w.get("started_at")
    rec = {"walk_id": w["id"], "site": site, "signature": sig, "walk_at": walk_at, "received_at": w.get("received_at"),
           "processed_at": now, "outcome": "incomplete", "n_ads": w.get("n_ads"), "n_known": None, "n_missing": 0,
           "n_removed": 0, "n_left": 0, "run_id": None, "note": None,
           # what the dashboard's row said when it was read: a row that says otherwise later is read again
           "complete": int(bool(w.get("complete")))}
    # `mode` (column added to `capture_walks` for pap; absent from an older dashboard database = "param"):
    #   param   the pages of the search loaded one after the other (page=N)
    #   scroll  ONE page view scrolled to the end of its list: `pages` = one entry holding the cumulative,
    #           de-duplicated ad ids, `capture_id` = the last (cumulative) capture of that page view
    # Both are read the same way — the ads a walk lists are the union of its `pages[].ads`, whatever their number —
    # and follow the same rules. A mode this code does not know is never applied.
    mode = w.get("mode")
    rec["mode"] = mode if isinstance(mode, str) and mode else "param"
    if mode not in WALK_MODES:
        rec["note"] = f"unknown walk mode {str(mode)[:40]!r}: not applied"
        return rec
    if foreign_search(owned or {}, site, sig):
        # not one of the searches the owner declared for this site (see `owner_searches`): it says nothing
        rec.update(outcome="foreign", note="not one of the owner's searches of this site: nothing marked")
        return rec
    if not w.get("complete"):
        rec["note"] = str(w.get("why") or "incomplete")[:200]
        return rec
    try:
        pages = json.loads(w.get("pages") or "[]")
        listed = {site_id(site, a) for p in pages for a in (p.get("ads") or [])}
    except (ValueError, AttributeError, TypeError):
        pages, listed = [], set()
    if not sig or not sig.startswith(site + " ") or not walk_at or not pages:
        rec["note"] = "unreadable walk (search address, time or pages)"
        return rec
    rec["n_ads"] = len(listed)
    if site == "pap":
        # pap announces the number of results of the search in each block of results (`annonces_total`): a walk
        # whose captures hold FEWER distinct exact results (not "À la une", not nearby) than that is not believed
        total_said, n_exact, _ = pap_walk_exact(cfg, pages)
        if total_said is not None:
            rec["note"] = f"{n_exact} distinct exact results in the walk's captures, the site announced {total_said}"
            if n_exact < total_said:
                rec["outcome"] = "short"
                return rec
    prev = conn.execute("SELECT walk_id, n_ads FROM walk_log WHERE site=? AND signature=? AND outcome IN ('applied','suspect') "
                        "ORDER BY walk_at DESC, processed_at DESC LIMIT 1", (site, sig)).fetchone()
    total = w.get("site_total")
    why = None
    if not listed:
        why = "no ad listed"
    elif prev is not None and prev["n_ads"] and len(listed) < ratio * prev["n_ads"]:
        why = f"{len(listed)} ads, the previous complete walk of this search ({prev['walk_id']}) had {prev['n_ads']}"
    elif isinstance(total, int) and total > 0 and len(listed) < ratio * total:
        why = f"{len(listed)} ads, the site announced {total} results"
    if why:
        rec.update(outcome="suspect", note=why)
        return rec

    known = conn.execute(
        "SELECT s.listing_id, s.last_seen_at AS search_seen_at, s.absent_since, l.source_id, l.status, l.last_seen_at, l.missing_since "
        "FROM listing_searches s JOIN listings l ON l.id = s.listing_id "
        "WHERE s.site=? AND s.signature=? AND s.left_at IS NULL AND l.source=? AND l.status IN ('active','missing')",
        (site, sig, site)).fetchall()
    rec["n_known"] = len(known)
    absent, infer, confirm = [], [], []
    for r in known:
        if r["source_id"] in listed or r["search_seen_at"] >= walk_at or r["last_seen_at"] >= walk_at:
            continue                                     # listed by this walk, or shown online since it began
        if r["absent_since"] is None:
            conn.execute("UPDATE listing_searches SET absent_since=?, absent_walk_id=? WHERE listing_id=? AND signature=?",
                         (walk_at, w["id"], r["listing_id"], sig))
            if r["status"] == "missing" and r["missing_since"] < walk_at and _redirect_missing(conn, r["listing_id"], r["missing_since"]):
                confirm.append(r["listing_id"])          # its address already redirected to a listing page: confirmed
            else:
                absent.append(r["listing_id"])
        elif r["absent_since"] >= walk_at:
            continue                                     # a walk older than the one that already missed it
        elif r["last_seen_at"] > r["absent_since"]:
            # its ad page (or an alert e-mail) showed it online after this search stopped listing it
            conn.execute("UPDATE listing_searches SET left_at=? WHERE listing_id=? AND signature=?", (walk_at, r["listing_id"], sig))
            rec["n_left"] += 1
        elif r["status"] == "missing" and _hours(r["absent_since"], walk_at) >= infer_h:
            infer.append(r["listing_id"])
        elif r["status"] == "active":
            absent.append(r["listing_id"])
    if absent or infer or confirm:
        rec["run_id"] = run_for(site)
    if absent:
        c = apply_removals(conn, rec["run_id"], now, only_ids=absent, missing_at=walk_at, absent_after=10 ** 9)
        rec["n_missing"] = c["missing"]
    if infer:
        c = apply_removals(conn, rec["run_id"], now, only_ids=infer, missing_at=walk_at, absence_is_evidence=False,
                           check_fn=lambda row: Check("removed", INFERRED_EVIDENCE), max_checks=len(infer))
        rec["n_removed"] = c["removed"]
    if confirm:
        c = apply_removals(conn, rec["run_id"], now, only_ids=confirm, missing_at=walk_at, absence_is_evidence=False,
                           check_fn=lambda row: Check("removed", REDIRECT_WALK_EVIDENCE), max_checks=len(confirm))
        rec["n_removed"] += c["removed"]
    rec["outcome"] = "applied"
    return rec


def _apply_redirect(conn, cfg: Config, g: dict, rec: dict, run_for, now: str) -> dict:
    """pap: the ad address answered with a LISTING page of the site (`state = unknown`, `evidence = redirect`,
    `to_kind = search`). Evidence of removal, not proof (seen 2026-11-17: a removed ad sent to its town's listing):
      first such event (listing active)        -> `missing`, `missing_since` = its reception     outcome `missing`
      again, >= INFER_HOURS after `missing_since`, nothing displayed the ad in between
                                               -> `removed`, `removed_at` = `missing_since`      outcome `removed`
      again, sooner                            -> nothing more                                   outcome `redirect_again`
    (the other confirmation — absent from the next complete walk of its search — is in `_apply_walk`). Any ad-page or
    search capture received later reopens the listing (`apply`, store.mark_seen), as for every missing listing."""
    infer_h = float(cfg.raw.get("captures", {}).get("walk_infer_hours", INFER_HOURS))
    at = g["received_at"]
    row = get_listing(conn, g["site"], rec["external_id"])
    if row is None:
        rec["outcome"] = "no_listing"
        return rec
    rec["listing_id"] = row["id"]
    if row["status"] == "removed":
        rec["outcome"] = "already_removed"
    elif row["last_seen_at"] > at:
        rec["outcome"] = "seen_later"                    # a later page displayed it: the evidence is out of date
    elif row["status"] == "active":
        rec["run_id"] = run_for(g["site"])
        c = apply_removals(conn, rec["run_id"], now, only_ids=[row["id"]], missing_at=at, absent_after=10 ** 9)
        rec["outcome"] = "missing" if c["missing"] else "unknown"
    elif row["missing_since"] and row["missing_since"] < at and _hours(row["missing_since"], at) >= infer_h:
        rec["run_id"] = run_for(g["site"])
        evidence = REDIRECT_EVIDENCE if _redirect_missing(conn, row["id"], row["missing_since"]) else REDIRECT_AFTER_ABSENCE
        c = apply_removals(conn, rec["run_id"], now, only_ids=[row["id"]], missing_at=at, absence_is_evidence=False,
                           check_fn=lambda r: Check("removed", evidence), max_checks=1)
        rec["outcome"] = "removed" if c["removed"] else "unknown"
    else:
        rec["outcome"] = "redirect_again"                # already missing, too soon to conclude
    return rec


def _apply_gone(conn, g: dict, run_for, now: str, cfg: Config | None = None) -> dict:
    """One `gone` event -> its `gone_log` row (as a dict)."""
    rec = {"gone_id": g["id"], "site": g["site"], "external_id": site_id(g["site"], g["external_id"]), "state": g["state"],
           "evidence": g.get("evidence"), "received_at": g.get("received_at"), "processed_at": now, "outcome": "unknown",
           "listing_id": None, "run_id": None}
    if g["state"] != "gone":
        # `unknown` changes nothing — except, for pap only, a redirect to a listing page of the site (`to_kind`:
        # column added with extension 0.5.2; absent or NULL = unknown kind = nothing)
        if cfg is not None and g["site"] in REDIRECT_SITES and g.get("evidence") == "redirect" and g.get("to_kind") == "search":
            return _apply_redirect(conn, cfg, g, rec, run_for, now)
        return rec
    row = get_listing(conn, g["site"], rec["external_id"])
    if row is None:
        rec["outcome"] = "no_listing"
        return rec
    rec["listing_id"] = row["id"]
    if row["status"] == "removed":
        rec["outcome"] = "already_removed"
    elif row["last_seen_at"] > g["received_at"]:
        rec["outcome"] = "seen_later"                    # a later page displayed it: the evidence is out of date
    else:
        rec["run_id"] = run_for(g["site"])
        evidence = GONE_EVIDENCE.get(g.get("evidence"), "page_expired")
        c = apply_removals(conn, rec["run_id"], now, only_ids=[row["id"]], missing_at=g["received_at"],
                           absence_is_evidence=False, check_fn=lambda r: Check("removed", evidence), max_checks=1)
        rec["outcome"] = "removed" if c["removed"] else "unknown"
    return rec


def apply_absences(conn, cfg: Config, run_for, now_fn=utcnow) -> dict:
    """Apply the walks and `gone` events not applied yet (see the rules above). `run_for(site)` gives the `runs`
    row id the changes are attached to. Returns {"walks": [walk_log rows], "gone": [gone_log rows], "deferred": n}.
    Idempotent: `walk_log` / `gone_log` say what was applied. A walk or event waits (deferred) while captures of
    its site received before it are still to process, so that nothing older can contradict it afterwards."""
    out = {"walks": [], "gone": [], "deferred": 0}
    walks = _dash_rows(cfg, "SELECT * FROM capture_walks ORDER BY received_at, id")
    gones = _dash_rows(cfg, "SELECT * FROM capture_gone ORDER BY received_at, id")
    if not walks and not gones:
        return out
    backfill_searches(conn, cfg)
    # a walk already looked at is looked at again only when it was incomplete and its summary was replaced since (a
    # walk cut by a challenge and resumed keeps its id: the dashboard then stores its later, longer summary)
    # ... or when the dashboard's row no longer says what was logged about its completeness: the web server evaluates
    # a stored walk again when the site's rules change (pap, 2026-11-17: a walk stored `unvalidated` became complete
    # once the rules were validated — same row, same `received_at`). `walk_log.complete` keeps what was read; a row
    # older than that column and logged `incomplete` is taken as read with `complete = 0`. An `applied` or `suspect`
    # walk is never applied twice, a `foreign` one never looked at again.
    logged = {r[0]: (r[1], r[2] or "", r[3]) for r in conn.execute("SELECT walk_id, outcome, received_at, complete FROM walk_log")}

    def again(w: dict) -> bool:
        outcome, received, complete = logged[w["id"]]
        if outcome not in ("incomplete", "short"):
            return False
        if (w.get("received_at") or "") > received:
            return True
        was = complete if complete is not None else (0 if outcome == "incomplete" else None)
        return was is not None and bool(w.get("complete")) != bool(was)

    done_w = {w["id"] for w in walks if w["id"] in logged and not again(w)}
    done_g = {r[0] for r in conn.execute("SELECT gone_id FROM gone_log")}
    owned = owner_searches(cfg, conn)
    todo = [(w["received_at"], 0, str(w["id"]), w) for w in walks if w["id"] not in done_w] \
        + [(g["received_at"], 1, f"{g['id']:012d}", g) for g in gones if g["id"] not in done_g]
    if not todo:
        return out
    waiting: dict[str, str] = {}                         # site -> reception of its oldest capture still to process
    for r in pending(conn, cfg):
        waiting[r["site"]] = min(waiting.get(r["site"], r["received_at"]), r["received_at"])
    for received_at, kind, _, item in sorted(todo, key=lambda t: t[:3]):
        if item["site"] in waiting and waiting[item["site"]] <= received_at:
            out["deferred"] += 1
            continue
        now = now_fn()
        try:
            if kind == 0:
                rec = _apply_walk(conn, cfg, item, run_for, now, owned)
                conn.execute(f"INSERT OR REPLACE INTO walk_log({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
                out["walks"].append(rec)
            else:
                rec = _apply_gone(conn, item, run_for, now, cfg)
                conn.execute(f"INSERT OR REPLACE INTO gone_log({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
                out["gone"].append(rec)
            conn.commit()
        except Exception:  # noqa: BLE001  one unreadable walk or event never stops the others (it is tried again)
            conn.rollback()
            log.exception("captures: %s %s not applied", "walk" if kind == 0 else "gone event", item.get("id"))
    return out


# ---- scope re-check of STORED listings ---------------------------------------------------------------------------
# The scope rules (`scope_of`: furnished, rent, rooms, surface, commune, flat-share) are applied to an ad when it is
# first seen; a result card often says too little (no "furnished", a foreign search lists anything), so an ad can be
# stored and turn out to be outside the scope once its ad page is read. A stored listing of a capture site is set
# aside — status `removed`, `removal_evidence = 'out_of_scope'`, a `scope_skips` row with the reason; the row and its
# history stay — when
#   (a) `ad_page`        the facts of its AD PAGE, read by a validated parser, fail the scope rules; or
#   (b) `no_membership`  it is in no search of the owner (no `listing_searches` row still open in one of the owner's
#                        searches of its site: seen only promoted, nearby, in a foreign search or in an e-mail) and its
#                        own facts (the listing's columns) fail them.
# A current member of the owner's search is never touched by (b). Rule (a) is HELD BACK (reported under `held`, nothing
# changed) for a current member of a search the owner DECLARED, unless `[captures] scope_recheck_members = true`: on
# 2026-11-17 five exact results of the owner's pap search for UNFURNISHED flats had an ad page saying "Meublé : Oui"
# (one text: "meublé OU non meublé") — the search the owner declared and the page disagree, a person decides.
# Unknown facts exclude nothing. A listing set aside
# is not reopened by a later sighting (store.mark_seen); it comes back (`active`) when neither rule holds any more.
# The drive-time cut is not re-checked.
SCOPE_RECHECK_SITES = ("pap",)                          # default of `[captures] scope_recheck_sites`
AD_VALIDATED = {"pap": lambda part: (part.get("extra") or {}).get("parser") == "pap-ad",
                "seloger": lambda part: True, "leboncoin": lambda part: True}


def scope_verdict(cfg: Config, row, member: bool) -> tuple[str, str] | None:
    """(rule, reason) when this stored listing is outside the scope by rule (a) or (b) above, else None."""
    site = row["source"]
    cap = _raw_of(row).get("capture") or {}
    ad = cap.get("ad") or {}
    if ad and AD_VALIDATED.get(site, lambda part: False)(ad):
        rec = canonicalize(cfg.commune_index, dict(ad.get("record") or {}))
        rec.setdefault("url", row["url"])
        ok, reason = scope_of(cfg, rec, ad.get("facts") or {}, site)
        if ok is False:
            return "ad_page", reason or "out of scope"
    if not member:
        ok, reason = scope_of(cfg, dict(row), cap.get("facts") or {}, site)
        if ok is False:
            return "no_membership", reason or "out of scope"
    return None


def scope_recheck(conn, cfg: Config, apply: bool = False, sites=None, run_for=None, now: str | None = None,
                  owned: dict | None = None) -> dict:
    """Re-check the stored listings of the capture sites `sites` (default: all three) against the scope rules.
    Returns {"out": [{listing_id, source, source_id, status, rule, reason}], "held": [the same: rule (a) on a current
    member of a declared search of the owner — never changed], "back": [the same, for listings set aside earlier that
    neither rule excludes any more], "applied"}. Dry run unless `apply` (then `run_for(site)` gives the `runs` row
    the history is attached to). Idempotent."""
    sites = tuple(SITE_DOMAINS) if sites is None else tuple(x for x in sites if x in SITE_DOMAINS)
    out = {"out": [], "held": [], "back": [], "applied": bool(apply)}
    if not sites:
        return out
    owned = owner_searches(cfg, conn) if owned is None else owned
    members = {r["listing_id"]: r["site"] in owned
               for r in conn.execute("SELECT listing_id, site, signature FROM listing_searches WHERE left_at IS NULL")
               if not foreign_search(owned, r["site"], r["signature"])}
    hold = not cfg.raw.get("captures", {}).get("scope_recheck_members", False)
    now = now or utcnow()
    # only the rows of the kind searched (rent / sale): the other kind is not served, never closed by this check
    rows = conn.execute(f"SELECT * FROM listings WHERE source IN ({','.join('?' * len(sites))}) AND (status IN ('active','missing') "
                        "OR (status='removed' AND removal_evidence=?)) AND COALESCE(deal, 'rent')=? ORDER BY id",
                        [*sites, OUT_OF_SCOPE, getattr(cfg, "deal", "rent")]).fetchall()
    for row in rows:
        verdict = scope_verdict(cfg, row, row["id"] in members)
        item = {"listing_id": row["id"], "source": row["source"], "source_id": row["source_id"], "status": row["status"],
                "rule": verdict[0] if verdict else None, "reason": verdict[1] if verdict else None}
        if verdict and hold and members.get(row["id"]):
            if row["status"] != "removed":
                out["held"].append(item)                 # the owner's declared search lists it: reported, not changed
            verdict = None
        if row["status"] != "removed" and verdict:
            out["out"].append(item)
            if apply:
                rid = run_for(row["source"])
                note = f"out of scope ({verdict[0]}): {verdict[1]}"
                conn.execute("UPDATE listings SET status='removed', missing_since=COALESCE(missing_since, ?), removed_at=?, "
                             "removal_evidence=? WHERE id=?", (now, now, OUT_OF_SCOPE, row["id"]))
                add_history(conn, row["id"], rid, now, "status", row["status"], "removed", note)
                add_history(conn, row["id"], rid, now, "removed_at", None, now, note)
                add_history(conn, row["id"], rid, now, "removal_evidence", None, OUT_OF_SCOPE, note)
                conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, decided_at) VALUES (?,?,?,?,?)",
                             (row["source"], row["source_id"], f"recheck:{verdict[0]}", verdict[1], now))
        elif row["status"] == "removed" and not verdict:
            out["back"].append(item)
            if apply:
                rid = run_for(row["source"])
                conn.execute("UPDATE listings SET status='active', missing_since=NULL, miss_count=0, removed_at=NULL, "
                             "removal_evidence=NULL WHERE id=?", (row["id"],))
                add_history(conn, row["id"], rid, now, "status", "removed", "active", "back in scope")
                add_history(conn, row["id"], rid, now, "removed_at", row["removed_at"], None, "back in scope")
                add_history(conn, row["id"], rid, now, "removal_evidence", OUT_OF_SCOPE, None, "back in scope")
                conn.execute("DELETE FROM scope_skips WHERE source=? AND source_id=? AND search_sig LIKE 'recheck:%'",
                             (row["source"], row["source_id"]))
    if apply:
        conn.commit()
    return out


# ---- the step -------------------------------------------------------------------------------------------------
def _start_run(conn, site: str, now: str) -> int:
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES (?,?)", (site, now)).lastrowid
    conn.commit()
    return rid


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def clean_photos(conn, cfg: Config, apply: bool = False, now_fn=utcnow) -> dict:
    """Uploaded `gallery` files that are not pictures of the ad they were stored for (SeLoger: the extension before
    0.4.0 took the "similar ads" carousel and agency banners of the ad page for its gallery). An index entry is
    FOREIGN when the ad's own picture keys are known (`listings.photos`) and its original URL holds none of them
    (`photosrc.is_foreign`); thumbnails are never touched; an ad whose keys are unknown is left alone.

    Dry run by default: only counts. With `apply`, each foreign file is MOVED to `<ad folder>/rejected/` (never
    deleted), its index line goes to `rejected/index.json` (plus `rejected_at`, `reason`) and leaves `index.json`:
    the dashboard no longer serves it, and refuses to store the same address again. Idempotent.
    Returns {"ads", "ads_changed", "rejected", "kept_gallery", "kept_thumb", "no_keys", "no_listing",
    "left_without_gallery", "left_without_photo", "listing_ids": [changed], "applied", "busy": folders skipped by
    `apply` because their index changed in the last BUSY_SECONDS (run again later)}."""
    out = {"ads": 0, "ads_changed": 0, "rejected": 0, "kept_gallery": 0, "kept_thumb": 0, "no_keys": 0, "no_listing": 0,
           "left_without_gallery": 0, "left_without_photo": 0, "listing_ids": [], "applied": bool(apply), "busy": 0}
    root = captures_dir(cfg) / "photos"
    for source in GUARDED_SOURCES:
        try:
            folders = sorted(p for p in (root / source).iterdir() if p.is_dir())
        except OSError:
            continue
        for folder in folders:
            try:
                index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(index, list):
                continue
            out["ads"] += 1
            row = conn.execute("SELECT id, photos, detail_fetched_at FROM listings WHERE source=? AND source_id=?",
                               (source, folder.name)).fetchone()
            if row is None:
                out["no_listing"] += 1
                continue
            keys = own_keys(source, row["photos"], bool(row["detail_fetched_at"]))
            if keys is None:
                out["no_keys"] += 1
                continue
            foreign = [it for it in index if is_foreign(source, it, keys)]
            keep = [it for it in index if not is_foreign(source, it, keys)]
            n_gallery = sum(1 for it in keep if isinstance(it, dict) and it.get("kind") != "thumb")
            if foreign and apply:
                try:                                     # the dashboard is writing this folder right now (an upload in
                    busy = time.time() - (folder / "index.json").stat().st_mtime < BUSY_SECONDS  # progress): next time
                except OSError:
                    busy = True
                if busy:
                    out["busy"] += 1
                    continue
            out["kept_gallery"] += n_gallery
            out["kept_thumb"] += len(keep) - n_gallery
            if not foreign:
                continue
            out["ads_changed"] += 1
            out["rejected"] += len(foreign)
            out["listing_ids"].append(row["id"])
            out["left_without_gallery"] += n_gallery == 0
            out["left_without_photo"] += not keep
            if not apply:
                continue
            rej = folder / REJECTED_DIR
            rej.mkdir(mode=0o700, exist_ok=True)
            try:
                old = json.loads((rej / "index.json").read_text(encoding="utf-8"))
                old = old if isinstance(old, list) else []
            except (OSError, ValueError):
                old = []
            now = now_fn()
            names = {it.get("file") for it in foreign}
            old = [it for it in old if not (isinstance(it, dict) and it.get("file") in names)]
            old += [{**it, "rejected_at": now, "reason": "not one of the ad's own pictures"} for it in foreign]
            _write_private(rej / "index.json", json.dumps(old, ensure_ascii=False, indent=1).encode("utf-8"))
            for it in foreign:
                name = it.get("file")
                if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", name) and (folder / name).is_file():
                    os.replace(folder / name, rej / name)
            _write_private(folder / "index.json", json.dumps(keep, ensure_ascii=False, indent=1).encode("utf-8"))
    return out


def photo_state(conn, cfg: Config) -> dict:
    """Listings of the capture sources whose uploaded pictures changed since they were last looked at:
    {"with_photos": n, "to_fingerprint": [ids], "to_enrich": [ids]}. Read-only: the fingerprints are refreshed by
    the dedup step that follows (`photohash.pending` sees the same change) and `enrich` re-reads a listing whose
    input hash changed (the uploaded files are part of it)."""
    from .enrich import ensure_table, input_hash, local_names, merged_inputs
    ensure_table(conn)
    merged = merged_inputs(cfg)
    max_photos = int(cfg.raw.get("enrich", {}).get("max_photos", 6))
    have: dict[int, list[str]] = defaultdict(list)
    for r in conn.execute("SELECT listing_id, url FROM photo_hashes ORDER BY listing_id, idx"):
        have[r["listing_id"]].append(r["url"])
    done = {r["listing_id"]: r["input_hash"] for r in conn.execute("SELECT listing_id, input_hash FROM enrichments")}
    out = {"with_photos": 0, "to_fingerprint": [], "to_enrich": []}
    for r in conn.execute("SELECT id, source, source_id, description, photos, detail_fetched_at FROM listings "
                          "WHERE source IN ('leboncoin','seloger','pap')"):
        files = local_photos(cfg, r["source"], r["source_id"], photos=r["photos"], ad_seen=bool(r["detail_fetched_at"]))
        if not files:
            continue
        out["with_photos"] += 1
        if [f["rel"] for f in files[:max_photos]] != have.get(r["id"], []):
            out["to_fingerprint"].append(r["id"])
        l = dict(r)
        l["_local_photos"] = local_names(cfg, l)
        l["_merged"] = merged.get(r["id"])
        if r["id"] in done and done[r["id"]] != input_hash(l, max_photos):
            out["to_enrich"].append(r["id"])
    return out


def run(conn, cfg: Config, reprocess: bool = False, now_fn=utcnow, with_features: bool = True,
        site: str | None = None) -> dict:
    """Process the pending captures, then the walks and `gone` events (`apply_absences`). Returns {"captures",
    "drafts", "sites": {site: counts}, "skip_reasons", "errors": [...], "runs": [<runs rows>], "touched": [listing
    ids], "photos": {...}, "absences": {"walks", "gone", "deferred"}}. Idempotent.
    Rent or sale (sale_rules): every page is read; a draft of the other kind than the household's search is set
    aside (`deal:<kind>`, scope_skips). A household that buys gets the NOT VALIDATED warning of each site
    (`sale_unvalidated`): the sale tables are hypotheses until docs/SOURCES.md's validation is done."""
    kind = getattr(cfg, "deal", "rent")
    rows = pending(conn, cfg, reprocess, site)[:MAX_CAPTURES_PER_RUN]
    out = {"captures": 0, "drafts": 0, "errors": [], "runs": [], "touched": [], "photos": {},
           "absences": {"walks": [], "gone": [], "deferred": 0}, "scope_recheck": {"out": [], "held": [], "back": [], "applied": True},
           "sites": defaultdict(lambda: dict(captures=0, ad_pages=0, search_pages=0, drafts=0, ads=0, n_new=0,
                                             n_changed=0, n_same=0, n_out_of_scope=0, errors=0, n_missing=0,
                                             n_removed=0)),
           "skip_reasons": Counter()}
    if kind == "buy":
        out["sale_unvalidated"] = [x for x in sale_rules.unvalidated(cp.SITES) if sale_rules.warn_once(x, log)]
    parsed: list[tuple[dict, list[Seen] | None, str | None]] = []
    page_kind: dict[str, str | None] = {}
    for row in rows:
        try:
            doc = read_capture(cfg, row)
            doc.setdefault("site", row["site"])
            doc.setdefault("page_type", row["page_type"])
            doc.setdefault("url", row["url"])
            page_kind[row["id"]] = sale_rules.page_deal(row["site"], doc)
            drafts = cp.parse(doc)
            if page_kind[row["id"]] is None and any(d.record.get("deal") == "buy" for d in drafts):
                page_kind[row["id"]] = "buy"
            parsed.append((row, [Seen(d, row["id"], row["received_at"], row["path"]) for d in drafts], None))
        except cp.ParseProblem as e:
            parsed.append((row, None, str(e)[:500]))
        except Exception as e:  # noqa: BLE001  one unreadable capture never stops the others
            log.exception("capture %s: not parsed", row["id"])
            parsed.append((row, None, f"{type(e).__name__}: {e}"[:500]))
    try:
        too_far = _too_far(conn, cfg, [s for _, ss, _ in parsed for s in ss or []])
    except Exception:  # noqa: BLE001  the routing engine is a bonus
        log.exception("captures: drive-time cut skipped")
        too_far = {}
    owned = owner_searches(cfg, conn)                    # per site: the searches the owner declared (else every one counts)
    run_ids: dict[str, int] = {}
    touched: set[int] = set()
    seen_ads: dict[str, set] = defaultdict(set)
    ok_ids: list[str] = []
    for row, seens, error in parsed:
        site = row["site"]
        c = out["sites"][site]
        c["captures"] += 1
        c["ad_pages" if row["page_type"] == "ad" else "search_pages"] += 1
        out["captures"] += 1
        n_stored = n_skip = 0
        sig = search_signature(row["url"]) if row["page_type"] == "search" else None
        foreign = foreign_search(owned, site, sig)
        if seens is not None:
            if site not in run_ids:
                run_ids[site] = _start_run(conn, site, now_fn())
            try:
                for s in seens:
                    st, lid = apply(conn, cfg, run_ids[site], s, too_far)
                    if foreign:
                        # a search that is not the owner's: the ad is stored like any other, but that search never
                        # speaks for it (a membership written before the rule existed is closed)
                        if lid is not None:
                            conn.execute("UPDATE listing_searches SET left_at=? WHERE listing_id=? AND signature=? AND left_at IS NULL",
                                         (s.received_at, lid, sig))
                    elif lid is not None and sig and s.draft.kind == "search" and s.draft.shown and sig.startswith(site + " ") \
                            and in_search(s.draft):
                        note_search(conn, lid, site, sig, s.received_at, s.capture_id)     # which search displayed it
                    elif lid is not None and sig and s.draft.kind == "search" and not in_search(s.draft):
                        # the SAME capture, read by an earlier parser, had counted this card as a result of the
                        # search (reprocessing): that search no longer speaks for the ad (`left_at`; a later
                        # sighting among its exact results brings it back, `note_search`)
                        conn.execute("UPDATE listing_searches SET left_at=? WHERE listing_id=? AND signature=? AND left_at IS NULL "
                                     "AND last_capture_id=? AND first_seen_at=last_seen_at",
                                     (s.received_at, lid, sig, s.capture_id))
                    conn.commit()                # short write transactions: readers are never locked out for long
                    c["drafts"] += 1
                    out["drafts"] += 1
                    key = s.draft.external_id
                    first = key not in seen_ads[site]
                    seen_ads[site].add(key)
                    if st == "out_of_scope":
                        n_skip += 1
                        if first:
                            c["n_out_of_scope"] += 1
                        continue
                    n_stored += 1
                    if st == "new":
                        c["n_new"] += 1
                    elif st == "changed":
                        c["n_changed"] += 1
                    if st != "same":
                        touched.add(lid)
            except Exception as e:  # noqa: BLE001
                conn.rollback()
                log.exception("capture %s: not stored", row["id"])
                error = f"{type(e).__name__}: {e}"[:500]
        if error:
            c["errors"] += 1
            out["errors"].append(f"{row['id']} ({site} {row['page_type']}): {error}")
        else:
            ok_ids.append(row["id"])
        conn.execute(
            "INSERT OR REPLACE INTO capture_log(capture_id, site, page_type, received_at, processed_at, parser_version, "
            "n_drafts, n_stored, n_out_of_scope, error, signature, search_role, deal_kind, household_kind, sale_rules) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["id"], site, row["page_type"], row["received_at"], now_fn(), cp.PARSER_VERSION,
             len(seens) if seens is not None else None, n_stored, n_skip, error, sig,
             None if not sig or site not in owned else "foreign" if foreign else "owner",
             page_kind.get(row["id"]), kind, sale_rules.fingerprint(site)))
        conn.commit()
    try:
        _mark_processed(cfg, ok_ids, now_fn())
    except sqlite3.Error as e:              # the dashboard's database is busy: capture_log already knows
        log.warning("captures: processed_at not written in the dashboard database (%s)", e)
        out["errors"].append(f"dashboard database not updated: {type(e).__name__}")
    def run_for(site: str) -> int:
        if site not in run_ids:
            run_ids[site] = _start_run(conn, site, now_fn())
        return run_ids[site]
    try:
        out["absences"] = apply_absences(conn, cfg, run_for, now_fn)
        for w in out["absences"]["walks"]:
            out["sites"][w["site"]]["n_missing"] += w["n_missing"]
            out["sites"][w["site"]]["n_removed"] += w["n_removed"]
            if w["outcome"] == "suspect":
                log.warning("captures: suspect walk %s (%s): %s — nothing marked", w["walk_id"], w["site"], w["note"])
        for g in out["absences"]["gone"]:
            out["sites"][g["site"]]["n_removed"] += g["outcome"] == "removed"
    except Exception:  # noqa: BLE001  the captures themselves are stored: the absences wait for the next run
        conn.rollback()
        log.exception("captures: walks and gone events not applied")
    try:
        # stored listings whose now-known facts are outside the scope (`scope_recheck`), for the sites of
        # `[captures] scope_recheck_sites`
        rs = cfg.raw.get("captures", {}).get("scope_recheck_sites", SCOPE_RECHECK_SITES)
        if rs:
            out["scope_recheck"] = scope_recheck(conn, cfg, apply=True, sites=rs, run_for=run_for, now=now_fn(), owned=owned)
            touched |= {x["listing_id"] for k in ("out", "back") for x in out["scope_recheck"][k]}
            if out["scope_recheck"]["out"] or out["scope_recheck"]["back"]:
                log.info("captures: scope re-check: %s listing(s) set aside, %s back", len(out["scope_recheck"]["out"]),
                         len(out["scope_recheck"]["back"]))
    except Exception:  # noqa: BLE001
        conn.rollback()
        log.exception("captures: scope re-check not applied")
    for site, ids in seen_ads.items():
        out["sites"][site]["ads"] = len(ids)
    for r in conn.execute("SELECT reason, COUNT(*) n FROM scope_skips WHERE source IN ('leboncoin','seloger','pap') GROUP BY reason"):
        out["skip_reasons"][r["reason"]] = r["n"]
    for site, rid in run_ids.items():
        c = out["sites"][site]
        errs = [e for e in out["errors"] if f"({site} " in e]
        notes = {"channel": "capture", "reprocess": reprocess, "captures": c["captures"], "ad_pages": c["ad_pages"],
                 "search_pages": c["search_pages"], "drafts": c["drafts"], "parser_version": cp.PARSER_VERSION,
                 "walks": [w["walk_id"] for w in out["absences"]["walks"] if w["site"] == site and w["run_id"] == rid],
                 "gone": sum(1 for g in out["absences"]["gone"] if g["site"] == site and g["run_id"] == rid),
                 "scope_out": sum(1 for x in out["scope_recheck"]["out"] if x["source"] == site),
                 "scope_back": sum(1 for x in out["scope_recheck"]["back"] if x["source"] == site)}
        conn.execute(
            "UPDATE runs SET finished_at=?, status=?, search_complete=0, requests=0, n_seen=?, n_new=?, n_changed=?, "
            "n_out_of_scope=?, n_missing=?, n_removed=?, error=?, notes=? WHERE id=?",
            (now_fn(), "ok" if c["errors"] < c["captures"] or not c["captures"] else "failed", c["ads"] - c["n_out_of_scope"],
             c["n_new"], c["n_changed"], c["n_out_of_scope"], c["n_missing"], c["n_removed"],
             "; ".join(errs)[:2000] or None, json.dumps(notes), rid))
        conn.commit()
        out["runs"].append(dict(conn.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()))
    try:
        # uploads that are not pictures of their ad (an extension before 0.4.0 still in use, an ad page merged since)
        # are set aside at each run: they would otherwise fill the 30 places of the ad's photo folder.
        # `[captures] clean_photos = false` switches it off.
        cleaned = clean_photos(conn, cfg, apply=True, now_fn=now_fn) if cfg.raw.get("captures", {}).get("clean_photos", True) else None
        out["photos"] = photo_state(conn, cfg)
        if cleaned and cleaned["rejected"]:
            out["photos"]["rejected"] = cleaned["rejected"]
            log.info("captures: %s foreign gallery file(s) of %s ad(s) moved to rejected/", cleaned["rejected"], cleaned["ads_changed"])
        touched |= set(out["photos"]["to_fingerprint"])      # their features (and the read layer) follow
    except Exception:  # noqa: BLE001
        log.exception("captures: uploaded pictures not looked at")
    if touched and with_features:
        try:
            from .features.compute import compute_for
            compute_for(conn, cfg, touched)
        except Exception:  # noqa: BLE001
            log.exception("captures: feature computation failed")
    out["touched"] = sorted(touched)
    out["sites"] = {k: dict(v) for k, v in out["sites"].items()}
    out["skip_reasons"] = dict(out["skip_reasons"])
    if out["captures"] or out["photos"].get("to_fingerprint") or out["photos"].get("to_enrich"):
        log.info("captures: %s processed, %s drafts, sites=%s errors=%s photos=%s", out["captures"], out["drafts"],
                 out["sites"], len(out["errors"]),
                 {k: (len(v) if isinstance(v, list) else v) for k, v in out["photos"].items()})
    ab = out["absences"]
    if ab["walks"] or ab["gone"] or ab["deferred"]:
        log.info("captures: walks=%s gone events=%s deferred=%s", Counter(w["outcome"] for w in ab["walks"]),
                 Counter(g["outcome"] for g in ab["gone"]), ab["deferred"])
    return out


def diagnose(cfg: Config, site: str | None = None, limit: int = 20, every: bool = False) -> list[dict]:
    """What the sale rules (sale_rules) read in the latest captures: per capture {capture_id, site, page_type, url,
    page_kind, page_rule, error, drafts: [{id, kind, rule, price, found: {sale field: value}, missing, rent_keys}]}.
    Only the pages recognised as sale pages, unless `every`. Reads the stored captures only: no database write, no
    network (docs/SOURCES.md, "Validating the sale mode of a site")."""
    rows = [r for r in capture_rows(cfg) if site is None or r["site"] == site]
    out = []
    for row in reversed(rows):
        if len(out) >= limit:
            break
        item = {"capture_id": row["id"], "site": row["site"], "page_type": row["page_type"], "url": row.get("url"),
                "page_kind": None, "page_rule": None, "error": None, "drafts": []}
        try:
            doc = read_capture(cfg, row)
            doc.setdefault("site", row["site"])
            doc.setdefault("page_type", row["page_type"])
            doc.setdefault("url", row["url"])
            item["page_kind"], item["page_rule"] = sale_rules.page_deal_why(row["site"], doc)
            drafts = cp.parse(doc)
        except (cp.ParseProblem, OSError, ValueError) as e:
            item["error"] = f"{type(e).__name__}: {e}"[:300]
            drafts = []
        for d in drafts:
            kind, rule = sale_rules.draft_deal_why(d.site, d, item["page_kind"])
            sale = d.extra.get("sale") or {}
            item["drafts"].append({"id": d.external_id, "kind": d.record.get("deal") or "rent", "rule": rule,
                                   "price": d.record.get("price"),
                                   "found": {k: d.record[k] for k in sale_rules.SALE_FIELDS if d.record.get(k) is not None},
                                   "missing": sale.get("missing", []), "nature_hint": sale.get("nature_hint"),
                                   "rent_keys": [k for k in sale_rules.RENT_RECORD_KEYS if k in d.record]})
        if every or item["page_kind"] == "buy" or any(x["kind"] == "buy" for x in item["drafts"]):
            out.append(item)
    return out


def status(conn, cfg: Config) -> dict:
    """For `status`: captures received / waiting / in error."""
    rows = capture_rows(cfg)
    log_rows = {r["capture_id"]: r for r in conn.execute("SELECT * FROM capture_log")}
    waiting = pending(conn, cfg)
    errors = [dict(r) for r in log_rows.values() if r["error"]]
    walks = [dict(r) for r in conn.execute("SELECT * FROM walk_log ORDER BY walk_at, processed_at")]
    last = {}                                            # per (site, search): its last complete walk
    for w in walks:
        if w["outcome"] in ("applied", "suspect"):
            last[(w["site"], w["signature"])] = w
    gone = dict(Counter(r[0] for r in conn.execute("SELECT outcome FROM gone_log")))
    known = {r["id"] for r in _dash_rows(cfg, "SELECT id FROM capture_walks")}
    foreign = Counter(r["signature"] for r in log_rows.values() if r["search_role"] == "foreign")
    return {"foreign_searches": dict(foreign), "owner_searches": {k: sorted(v) for k, v in owner_searches(cfg).items()}, "total": len(rows), "waiting": len(waiting), "last_received_at": max((r["received_at"] for r in rows), default=None),
            "by_site": dict(Counter(f"{r['site']} {r['page_type']}" for r in rows)), "errors": errors,
            "walks": {"outcomes": dict(Counter(w["outcome"] for w in walks)), "waiting": len(known - {w["walk_id"] for w in walks}),
                      "last_complete": {s: max((w["walk_at"] for w in last.values() if w["site"] == s), default=None)
                                        for s in SITE_DOMAINS},
                      # a search whose LAST complete walk is suspect: nothing was marked, someone should look
                      "suspect": [w for w in last.values() if w["outcome"] == "suspect"],
                      # pap: the newest walk of a search held fewer exact results than the site announced
                      "short": [w for w in {(x["site"], x["signature"]): x for x in walks}.values() if w["outcome"] == "short"]},
            "gone": gone,
            # a household that buys: the sites whose sale reading is not validated (sale_rules.SALE_VALIDATED)
            "sale_unvalidated": sale_rules.unvalidated(cp.SITES) if getattr(cfg, "deal", "rent") == "buy" else [],
            "sale_pages": dict(Counter(r["site"] for r in log_rows.values() if r["deal_kind"] == "buy"))}
