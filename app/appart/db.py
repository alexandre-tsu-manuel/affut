"""SQLite schema and connection helpers. The schema is documented in SCHEMA.md."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

# Normalized listing fields, in column order: (name, sqlite type).
LISTING_FIELDS: list[tuple[str, str]] = [
    ("url", "TEXT"), ("title", "TEXT"),
    ("rent_cc", "REAL"), ("rent_hc", "REAL"), ("charges", "REAL"), ("charges_known", "INTEGER"),
    ("surface", "REAL"), ("rooms", "INTEGER"), ("bedrooms", "INTEGER"),
    ("city", "TEXT"), ("postal_code", "TEXT"), ("insee", "TEXT"), ("address", "TEXT"),
    ("lat", "REAL"), ("lon", "REAL"), ("geo_precision_m", "REAL"),
    ("floor", "INTEGER"), ("floors_in_building", "INTEGER"), ("elevator", "INTEGER"),
    ("parking", "TEXT"), ("parking_rent", "REAL"), ("cellar", "INTEGER"),
    ("balcony", "INTEGER"), ("terrace", "INTEGER"), ("furnished", "INTEGER"),
    ("dpe", "TEXT"), ("ges", "TEXT"), ("year_built", "INTEGER"), ("heating", "TEXT"),
    ("air_conditioning", "INTEGER"), ("exposition", "TEXT"), ("description", "TEXT"),
    ("photos", "TEXT"), ("published_at", "TEXT"), ("available_at", "TEXT"),
    ("agency_name", "TEXT"), ("reference", "TEXT"),
    ("housing_category", "TEXT"), ("rent_capped_hint", "TEXT"),
    ("property_type", "TEXT"),
    ("origin", "TEXT"), ("origin_id", "TEXT"), ("origin_url", "TEXT"), ("city_raw", "TEXT"),
    ("thumbnail_url", "TEXT"),      # leboncoin / seloger: one picture URL of the ad (text, never fetched by the server)
    # Rent or buy (docs/ARCHITECTURE.md §10.1). NULL on every rental row: a rent is never written into `price`,
    # a sale price never into rent_cc. deal.amount / deal.price_kind read the amount of either kind.
    ("deal", "TEXT"),               # 'rent' | 'buy'; NULL = 'rent' (every row written before sales were supported)
    ("price", "REAL"),              # sale: stated price, agency fees included
    ("price_kind", "TEXT"),         # 'sale'
    ("price_excl_fees", "REAL"), ("fees_pct", "REAL"), ("fees_payer", "TEXT"),    # fees_payer: 'buyer' | 'seller'
    ("condo_fees_year", "REAL"), ("property_tax_year", "REAL"), ("condo_lots", "INTEGER"),
    ("condo_procedure", "INTEGER"),  # 1: a procedure of the co-ownership is declared
    ("new_build", "INTEGER"),        # 1: new build or VEFA (reduced acquisition fees)
]
FIELD_NAMES = [f for f, _ in LISTING_FIELDS]
# Bookkeeping columns of `listings` added after databases existed (not source fields: never in FIELD_NAMES).
# site_updated_at: the latest date the site gave for the ad, publication or refresh (store.site_dates, 2026-11-22).
LISTING_BOOKKEEPING_ADDED: list[tuple[str, str]] = [("site_updated_at", "TEXT")]
BOOL_FIELDS = {"charges_known", "elevator", "cellar", "balcony", "terrace", "furnished", "air_conditioning",
               "condo_procedure", "new_build"}
JSON_FIELDS = {"photos"}

# Listings known from alert e-mails (appart/mail.py) and browser captures (appart/captures.py) only: the sites
# are never requested. An e-mail names an ad once and a single capture is one page of a filtered search: a run of
# these channels never says "this ad is gone", so store.apply_removals refuses them as a run-wide machine. They are
# only marked on explicit evidence, listing by listing (appart/captures.py, "absences": a complete walk of a search
# by the owner's extension, or an ad page found gone in his browser).
MAIL_SOURCES = ("leboncoin", "seloger", "pap")

# Fields whose changes are written to listing_history ("status", "removed_at" and
# "removal_evidence" are written by the removal state machine).
HISTORY_FIELDS = ["rent_cc", "rent_hc", "charges", "surface", "rooms", "title", "description",
                  "available_at", "furnished", "parking", "housing_category", "price"]
# Recorded at first sight too (old value NULL), so that the price history is self-contained. `price` is NULL on a
# rental row: no history row for it.
INITIAL_HISTORY_FIELDS = ["rent_cc", "rent_hc", "charges", "surface", "price"]

DDL = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    status          TEXT NOT NULL DEFAULT 'running',   -- running | ok | failed
    search_complete INTEGER NOT NULL DEFAULT 0,        -- 1 only when every search page was read
    requests        INTEGER NOT NULL DEFAULT 0,
    n_seen          INTEGER NOT NULL DEFAULT 0,
    n_new           INTEGER NOT NULL DEFAULT 0,
    n_changed       INTEGER NOT NULL DEFAULT 0,
    n_details       INTEGER NOT NULL DEFAULT 0,
    n_missing       INTEGER NOT NULL DEFAULT 0,
    n_removed       INTEGER NOT NULL DEFAULT 0,
    n_reopened      INTEGER NOT NULL DEFAULT 0,
    n_out_of_scope  INTEGER NOT NULL DEFAULT 0,
    error           TEXT,
    notes           TEXT
);
CREATE INDEX IF NOT EXISTS runs_source ON runs(source, id);

CREATE TABLE IF NOT EXISTS listings (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    source           TEXT NOT NULL,
    source_id        TEXT NOT NULL,
    {", ".join(f"{n} {t}" for n, t in LISTING_FIELDS)},
    raw_json         TEXT,
    search_sig       TEXT,
    needs_detail     INTEGER NOT NULL DEFAULT 0,
    detail_fetched_at TEXT,
    status           TEXT NOT NULL DEFAULT 'active',   -- active | missing | removed
    first_seen_at    TEXT NOT NULL,
    last_seen_at     TEXT NOT NULL,
    first_run_id     INTEGER REFERENCES runs(id),
    last_seen_run_id INTEGER REFERENCES runs(id),
    missing_since    TEXT,
    miss_count       INTEGER NOT NULL DEFAULT 0,
    removed_at       TEXT,
    removal_evidence TEXT,
    last_check_at    TEXT,
    last_check_result TEXT,
    updated_at       TEXT NOT NULL,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS listings_status ON listings(source, status);

CREATE TABLE IF NOT EXISTS listing_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    run_id      INTEGER REFERENCES runs(id),
    changed_at  TEXT NOT NULL,
    field       TEXT NOT NULL,
    old_value   TEXT,          -- JSON-encoded
    new_value   TEXT,          -- JSON-encoded
    note        TEXT
);
CREATE INDEX IF NOT EXISTS history_listing ON listing_history(listing_id, id);
CREATE TRIGGER IF NOT EXISTS history_no_update BEFORE UPDATE ON listing_history
BEGIN SELECT RAISE(ABORT, 'listing_history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS history_no_delete BEFORE DELETE ON listing_history
BEGIN SELECT RAISE(ABORT, 'listing_history is append-only'); END;

CREATE TABLE IF NOT EXISTS scope_skips (
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    search_sig  TEXT,
    reason      TEXT NOT NULL,
    decided_at  TEXT NOT NULL,
    PRIMARY KEY (source, source_id)
);

CREATE TABLE IF NOT EXISTS features (
    listing_id    INTEGER PRIMARY KEY REFERENCES listings(id),
    computed_at   TEXT NOT NULL,
    rules_version INTEGER NOT NULL,
    dup_group     TEXT,
    data          TEXT NOT NULL      -- JSON, shape documented in SCHEMA.md
);
"""


ENRICH_DDL = """
CREATE TABLE IF NOT EXISTS enrichments (
    listing_id      INTEGER PRIMARY KEY REFERENCES listings(id),
    status          TEXT NOT NULL,          -- ok | failed
    model           TEXT NOT NULL,          -- alias asked for (config enrich.model)
    model_resolved  TEXT,                   -- model that answered, as reported by the CLI
    prompt_version  INTEGER NOT NULL,
    input_hash      TEXT NOT NULL,          -- hash of description + photo set
    created_at      TEXT NOT NULL,
    duration_s      REAL,
    photos_given    INTEGER NOT NULL DEFAULT 0,
    photos_read     INTEGER NOT NULL DEFAULT 0,   -- successful Read calls seen in the CLI stream
    data            TEXT,                   -- validated answer (JSON); NULL when failed
    error           TEXT
);
"""
# Columns added to `enrichments` after its creation (additive; see migrate).
ENRICH_ADDED = [("home_version", "INTEGER"),   # HOME_VERSION of the `home` part of `data`; NULL = no home part
                ("home_at", "TEXT"),           # when the home part was written
                ("look_version", "INTEGER"),   # former `look` part of the sheet (removed): no longer written
                ("look_at", "TEXT")]           # nor read; both columns stay (migrations are additive only)


DUEL_DDL = """
CREATE TABLE IF NOT EXISTS duel_reason_jobs (
    duel_id        INTEGER PRIMARY KEY,     -- id of the duel in the dashboard
    text_hash      TEXT NOT NULL,           -- hash of the reason text: a changed text is analysed again
    status         TEXT NOT NULL,           -- ok | failed
    created_at     TEXT NOT NULL,
    model          TEXT,
    prompt_version INTEGER NOT NULL,
    mapping        TEXT,                    -- JSON list sent to the dashboard (NULL when failed)
    result         TEXT,                    -- validated answer of the model (kinds, contradiction, injection flag)
    error          TEXT
);
"""

MAIL_DDL = """
CREATE TABLE IF NOT EXISTS mail_messages (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    folder         TEXT NOT NULL,
    uidvalidity    INTEGER NOT NULL,
    uid            INTEGER NOT NULL,
    message_id     TEXT,                    -- Message-ID header
    sender         TEXT,                    -- address of the From header, lower case
    subject        TEXT,
    date           TEXT,                    -- Date header in UTC (ISO), NULL when unreadable
    auth           TEXT,                    -- dkim / spf verdicts of the receiving server, e.g. "dkim=pass(leboncoin.fr) spf=pass"
    size           INTEGER,
    sha256         TEXT,                    -- of the raw message
    path           TEXT,                    -- raw message, relative to the mail directory: <yyyy-mm>/<id>.eml
    fetched_at     TEXT NOT NULL,
    dup_of         INTEGER REFERENCES mail_messages(id),   -- same message already ingested (other folder / new UID)
    kind           TEXT NOT NULL DEFAULT 'other',  -- lbc_alert | seloger_alert | pap_alert | jinka_code | verification | other
    parsed_at      TEXT,                    -- NULL = not parsed yet (done by the next poll)
    parser_version INTEGER,
    n_listings     INTEGER,                 -- listings recognised in the message (alerts)
    n_stored       INTEGER,                 -- of which stored in `listings` (the others are outside the scope)
    error          TEXT,
    UNIQUE (folder, uidvalidity, uid)
);
CREATE INDEX IF NOT EXISTS mail_message_id ON mail_messages(message_id);
"""


# Merged gallery of a flat published several times (features/gallery.py; SCHEMA.md "Merged gallery").
GALLERY_DDL = """
CREATE TABLE IF NOT EXISTS photo_gallery (
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    url         TEXT NOT NULL,              -- the photo as the listing displays it: its URL, or api/capture/photo/<site>/<id>/<file>
    state       TEXT NOT NULL,              -- ok | blank (uniform picture) | failed (not downloaded / not an image) | gone (HTTP 404 / 410)
    phash       TEXT,                       -- 64-bit horizontal difference hash (the one of photo_hashes), 16 hex digits; NULL unless ok
    vhash       TEXT,                       -- 64-bit vertical difference hash: second opinion, so that two rooms are never one photo
    width       INTEGER,
    height      INTEGER,
    bytes       INTEGER,                    -- size of the file
    generic     INTEGER NOT NULL DEFAULT 0, -- 1: a picture seen in several communes (logo, placeholder, energy label)
    checked_at  TEXT NOT NULL,
    kind        TEXT,                       -- photokind: plan | plan_3d | situation | dpe | logo | photo; NULL: not named (yet)
    kind_by     TEXT,                       -- rule | ai | ai-unsure
    kind_version INTEGER,                   -- photokind.VERSION when named for good; NULL: to do, or provisional
    kind_info   TEXT,                       -- a plan: what it prints, JSON {"surface", "rooms", "lot", "floor"}
    PRIMARY KEY (listing_id, url)
);
-- What the model answered about the kind of a picture (features/photokind.py `ask`), once per FILE (gallery.photo_id)
-- and detector version: the copies of one file on several listings share the answer.
CREATE TABLE IF NOT EXISTS photo_kind_ai (
    pid         TEXT NOT NULL,
    version     INTEGER NOT NULL,           -- photokind.VERSION
    kind        TEXT NOT NULL,              -- plan | plan_3d | situation | dpe | logo | photo
    sure        INTEGER NOT NULL,           -- 0: it hesitated about "plan"
    model       TEXT,
    checked_at  TEXT NOT NULL,
    info        TEXT,                       -- a plan: what it prints (JSON), as photo_gallery.kind_info
    PRIMARY KEY (pid, version)
);
-- Pairs of photos of one flat compared by features/cropmatch.py: is one a crop / re-framed copy of the other?
-- One row per pair and method version, positive or not: a pair is looked at once.
CREATE TABLE IF NOT EXISTS photo_crop_pairs (
    a           TEXT NOT NULL,              -- photo ids (gallery.photo_id: hashes, size, weight of the file), a < b
    b           TEXT NOT NULL,
    version     INTEGER NOT NULL,           -- cropmatch.VERSION
    same        INTEGER NOT NULL,           -- 1: one picture framed differently
    why         TEXT,                       -- "ok", or the check that failed
    inliers     INTEGER,
    cover       REAL,
    spread      REAL,
    dh          INTEGER,
    dv          INTEGER,
    ncc         REAL,
    scale       REAL,                       -- pixels of b per pixel of a on the shared part
    fov         REAL,                       -- scene shown by a / scene shown by b
    checked_at  TEXT NOT NULL,
    PRIMARY KEY (a, b, version)
);
"""

DEDUP_DDL = """
CREATE TABLE IF NOT EXISTS photo_hashes (
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    idx         INTEGER NOT NULL,           -- position in listings.photos (0 = first)
    url         TEXT NOT NULL,
    phash       TEXT,                       -- 64-bit difference hash, 16 hex digits; NULL = picture not usable
    hashed_at   TEXT NOT NULL,
    PRIMARY KEY (listing_id, idx)
);
CREATE TABLE IF NOT EXISTS dup_groups (
    group_id    INTEGER PRIMARY KEY,        -- stable: the smallest listing id of the group when it was formed
    kind        TEXT NOT NULL DEFAULT 'same',   -- same = one flat published several times | lots = twin lots of one programme
    n_members   INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_dups (
    listing_id  INTEGER PRIMARY KEY REFERENCES listings(id),
    group_id    INTEGER NOT NULL,
    matched_id  INTEGER,                    -- the member this listing matches best
    basis       TEXT,                       -- origin | reference | photos | photos+description | description
    n_photos    INTEGER,                    -- distinct photos in common with matched_id
    desc_sim    REAL,                       -- description similarity with matched_id (0..1), NULL when not comparable
    evidence    TEXT,                       -- JSON: the pair's full evidence
    updated_at  TEXT NOT NULL,
    flat_id     INTEGER                     -- the flat inside the group (smallest listing id of the flat): a group of kind
);                                          -- "lots" holds several flats, each possibly published several times
CREATE INDEX IF NOT EXISTS listing_dups_group ON listing_dups(group_id);
"""

# Human review of the duplicate detection (SCHEMA.md, "Review of the doubtful pairs"). Also created on demand by
# `dedup.ensure_review_tables` (the dashboard writes decisions without going through `connect`).
DEDUP_REVIEW_DDL = """
CREATE TABLE IF NOT EXISTS dup_candidates (
    a_id        INTEGER NOT NULL,           -- a_id < b_id
    b_id        INTEGER NOT NULL,
    class       TEXT NOT NULL,              -- probable | uncertain | near_miss (the sure pairs are not stored)
    rule        TEXT NOT NULL,              -- which rule or veto decided (photos:few, description, facts, veto:reference...)
    merged      TEXT NOT NULL,              -- how the pair stands today: same | lots | apart
    basis       TEXT,                       -- evidence that merged it, when merged
    veto        TEXT,                       -- why the rule left it apart, when it did
    n_photos    INTEGER,
    desc_sim    REAL,
    score       REAL,                       -- review order inside a class (highest first), no other meaning
    evidence    TEXT,                       -- JSON: surface / rent / floor / reference comparison, matching photos
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (a_id, b_id)
);
CREATE TABLE IF NOT EXISTS dup_decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    a_id        INTEGER NOT NULL,           -- listings.id, a_id < b_id (ids survive a change of source_id)
    b_id        INTEGER NOT NULL,
    decision    TEXT NOT NULL,              -- same | different | lots
    decided_by  TEXT,                       -- dashboard profile (p1 / p2), or who ran the command
    decided_at  TEXT NOT NULL,
    note        TEXT,
    a_key       TEXT,                       -- "source:source_id" of each listing when decided (kept up to date, used
    b_key       TEXT,                       --  to find the listing again if the row was re-created under another id)
    class_at    TEXT,                       -- class and rule of the pair when it was decided (NULL: reported by hand)
    rule_at     TEXT,
    evidence    TEXT,                       -- JSON: the dup_candidates row as it was when decided (NULL: reported by hand)
    UNIQUE (a_id, b_id)
);
"""


CAPTURE_DDL = """
CREATE TABLE IF NOT EXISTS capture_log (
    capture_id     TEXT PRIMARY KEY,        -- id of the capture (table `captures` of the dashboard database)
    site           TEXT NOT NULL,           -- leboncoin | seloger | pap
    page_type      TEXT NOT NULL,           -- ad | search
    received_at    TEXT,                    -- when the dashboard received it
    processed_at   TEXT NOT NULL,           -- last processing by `appart captures`
    parser_version INTEGER NOT NULL,        -- capture_parsers.PARSER_VERSION then: a lower one is processed again
    n_drafts       INTEGER,                 -- ads recognised in the capture (NULL: not parsed)
    n_stored       INTEGER,                 -- of which stored or updated in `listings`
    n_out_of_scope INTEGER,                 -- of which outside the collection scope (scope_skips)
    error          TEXT,                    -- why nothing could be read (the capture then stays unprocessed for the dashboard)
    signature      TEXT,                    -- search captures: the search's signature (captures.search_signature)
    search_role    TEXT,                    -- search captures of a site that declares the owner's search(es): owner | foreign
                                            -- (foreign: gave no `listing_searches` membership); NULL otherwise
    deal_kind      TEXT,                    -- the page is a sale ('buy') or rental ('rent') page (sale_rules); NULL: unknown
    household_kind TEXT,                    -- the kind the household searched when the capture was processed
    sale_rules     TEXT                     -- sale_rules.fingerprint(site) then: a sale page is read again when it changes
);
-- One row per (listing, search) in which a search-page capture DISPLAYED the listing. A search is named by its
-- signature (captures.search_signature: site, path, sorted parameters without the page and the volatile ones).
CREATE TABLE IF NOT EXISTS listing_searches (
    listing_id      INTEGER NOT NULL REFERENCES listings(id),
    signature       TEXT NOT NULL,
    site            TEXT NOT NULL,
    first_seen_at   TEXT NOT NULL,          -- reception of the first search capture of that search showing it
    last_seen_at    TEXT NOT NULL,          -- ... of the last one
    last_capture_id TEXT,
    n_seen          INTEGER NOT NULL DEFAULT 1,
    absent_since    TEXT,                   -- time of the first complete walk of that search without it since last_seen_at
    absent_walk_id  TEXT,
    left_at         TEXT,                   -- shown online elsewhere after that absence: this search no longer speaks for it
    PRIMARY KEY (listing_id, signature)
);
CREATE INDEX IF NOT EXISTS listing_searches_sig ON listing_searches(site, signature);
-- One row per walk summary read from the dashboard database (`capture_walks`): a walk is applied once.
CREATE TABLE IF NOT EXISTS walk_log (
    walk_id      TEXT PRIMARY KEY,
    site         TEXT NOT NULL,
    signature    TEXT,                      -- computed here from the walk's search address
    walk_at      TEXT,                      -- the walk's time: reception of its first page capture
    received_at  TEXT,                      -- reception of its summary by the dashboard
    processed_at TEXT NOT NULL,
    outcome      TEXT NOT NULL,             -- applied | suspect | incomplete | foreign (not one of the owner's searches)
                                            -- | short (pap: fewer exact results in the walk's captures than announced)
    n_ads        INTEGER,                   -- distinct ads the walk listed
    n_known      INTEGER,                   -- listings known from that search before the walk
    n_missing    INTEGER NOT NULL DEFAULT 0,   -- newly marked missing
    n_removed    INTEGER NOT NULL DEFAULT 0,   -- removed (absent from two complete walks)
    n_left       INTEGER NOT NULL DEFAULT 0,   -- found online elsewhere: no longer followed through this search
    run_id       INTEGER,
    note         TEXT,
    mode         TEXT,                      -- param (pages loaded one after the other) | scroll (one page view scrolled to its end)
    complete     INTEGER                    -- `capture_walks.complete` (0/1) as read then; NULL in rows older than the column.
                                            -- A walk whose dashboard row says otherwise now is read again (captures.apply_absences)
);
-- One row per `gone` event read from the dashboard database (`capture_gone`).
CREATE TABLE IF NOT EXISTS gone_log (
    gone_id      INTEGER PRIMARY KEY,
    site         TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    state        TEXT NOT NULL,             -- gone | unknown, as received
    evidence     TEXT,
    received_at  TEXT,
    processed_at TEXT NOT NULL,
    outcome      TEXT NOT NULL,             -- removed | unknown | no_listing | already_removed | seen_later
                                            -- pap redirect to a listing page: missing | removed | redirect_again
    listing_id   INTEGER,
    run_id       INTEGER
);
"""


# Kind of each ad: offer, wanted ("demande de location") or doubtful (features/adkind.py; SCHEMA.md "Ad kind").
ADKIND_DDL = """
CREATE TABLE IF NOT EXISTS ad_kinds (
    listing_id   INTEGER PRIMARY KEY REFERENCES listings(id),
    kind         TEXT NOT NULL,             -- offer | wanted | unknown-suspect
    basis        TEXT NOT NULL,             -- structured | text | ai | human
    reason       TEXT,                      -- the wording found, or the model's reason; NULL for a plain offer
    rule_version INTEGER NOT NULL,          -- adkind.RULE_VERSION when decided
    decided_at   TEXT NOT NULL              -- last time the verdict CHANGED
);
CREATE INDEX IF NOT EXISTS ad_kinds_kind ON ad_kinds(kind);
"""


# Custom criteria (docs/ARCHITECTURE.md §8.3): evaluations keyed by the criterion's version (the definitions
# live in dashboard.db). Computed, rebuildable at the cost of the model calls.
CRITERIA_DDL = """
CREATE TABLE IF NOT EXISTS criteria_evals (
    listing_id   INTEGER NOT NULL REFERENCES listings(id),
    version      TEXT NOT NULL,
    input_hash   TEXT NOT NULL,
    method       TEXT NOT NULL,
    status       TEXT NOT NULL,             -- ok | failed
    value        TEXT,                      -- yes | no | unknown
    score        REAL,                      -- degree of truth 0..1; tri: 1 or 0; NULL = unknown
    confidence   REAL,
    evidence     TEXT,
    model        TEXT,
    computed_at  TEXT NOT NULL,
    error        TEXT,
    PRIMARY KEY (listing_id, version)
);
CREATE INDEX IF NOT EXISTS criteria_evals_version ON criteria_evals(version);
"""

# Generic criteria framework (docs/ARCHITECTURE.md §8.8). `criteria_evals` gains `num` (answer `number`) and
# `cat` (answer `enum`) by migrate(). analyzer_answers is the costly cache: one answer of a core analyzer to one
# [[ask]] question, keyed by the question's fingerprint (ask_fp), shared by every criterion that asks it.
# analyzer_calls counts the model calls of the criteria per day, for the daily cap.
ANALYZER_DDL = """
CREATE TABLE IF NOT EXISTS analyzer_answers (
    listing_id   INTEGER NOT NULL REFERENCES listings(id),
    ask_fp       TEXT NOT NULL,
    input_hash   TEXT NOT NULL,
    analyzer     TEXT,                      -- text | photos | plan | field | keyword | poi
    status       TEXT NOT NULL,             -- ok | failed
    value        TEXT,                      -- yes | no | unknown
    score        REAL,
    num          REAL,
    choice       TEXT,
    confidence   REAL,
    evidence     TEXT,
    reason       TEXT,                      -- when unknown: unknown | no_text | no_photo | no_plan | model_off | failed
    model        TEXT,
    computed_at  TEXT NOT NULL,
    error        TEXT,
    PRIMARY KEY (listing_id, ask_fp)
);
CREATE INDEX IF NOT EXISTS analyzer_answers_fp ON analyzer_answers(ask_fp);

CREATE TABLE IF NOT EXISTS analyzer_calls (
    day       TEXT NOT NULL,                -- YYYY-MM-DD, UTC
    analyzer  TEXT NOT NULL,
    n         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, analyzer)
);
"""

# Nature of a sale (docs/ARCHITECTURE.md §10.1), computed like ad_kinds. No row for a rental.
SALE_KINDS_DDL = """
CREATE TABLE IF NOT EXISTS sale_kinds (
    listing_id INTEGER PRIMARY KEY REFERENCES listings(id),
    kind       TEXT NOT NULL,               -- standard | viager | occupied | bare_ownership | auction | share
    reason     TEXT,                        -- the sentence of the ad, quoted
    decided_at TEXT NOT NULL
);
"""

# Values the former version computed and the current one no longer produces (docs/ARCHITECTURE.md §2.4,
# legacy_fields_v1): copied once from features.data.home, never refreshed, readable by a local criterion as
# `listing.legacy` (appart.critapi). data: {"surface_eff": m², "office_room": bool, "cat_safe": bool}, known keys only.
LEGACY_DDL = """
CREATE TABLE IF NOT EXISTS legacy_fields (
    listing_id  INTEGER PRIMARY KEY REFERENCES listings(id),
    data        TEXT NOT NULL,
    computed_at TEXT NOT NULL              -- when the former version computed them (features.computed_at)
);
"""
# key of legacy_fields.data: its path in the former features.data.home
LEGACY_FIELDS = {"surface_eff": ("surface_eff",), "office_room": ("layout", "office_room"),
                 "cat_safe": ("outdoor", "cat_safe")}


# Housing reserved through an employer-funded scheme (Action Logement, "1 % logement"): features/employer.py;
# SCHEMA.md "Employer scheme". One row per listing that is flagged, or decided by hand; no row = not flagged.
EMPLOYER_DDL = """
CREATE TABLE IF NOT EXISTS employer_schemes (
    listing_id   INTEGER PRIMARY KEY REFERENCES listings(id),
    scheme       TEXT NOT NULL,             -- reserved | probable | none (none: only set by hand)
    basis        TEXT NOT NULL,             -- text | ai | human
    reason       TEXT,                      -- the sentence quoted, the model's reason, or the note of a human decision
    rule_version INTEGER NOT NULL,          -- employer.RULE_VERSION when decided
    decided_at   TEXT NOT NULL              -- last time the verdict CHANGED
);
CREATE INDEX IF NOT EXISTS employer_schemes_scheme ON employer_schemes(scheme);
"""


# Cross-site re-check (appart/recheck.py; SCHEMA.md "Cross-site re-check"): when a publication of a flat becomes
# missing / removed, every other publication of the same flat that is not removed is asked again. One row per
# (publication to re-check, trigger event): requests are idempotent and stay as an audit trail. Additive table.
RECHECK_DDL = """
CREATE TABLE IF NOT EXISTS recheck_queue (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id         INTEGER NOT NULL REFERENCES listings(id),   -- the publication to re-check
    source             TEXT NOT NULL,           -- its source, as when requested
    channel            TEXT NOT NULL,           -- server (re-fetched by collect) | browser (top of api/capture/todo) | none (uncheckable)
    group_id           INTEGER,                 -- listing_dups.group_id / flat_id when requested (audit only)
    flat_id            INTEGER,
    reason             TEXT NOT NULL,           -- "une autre publication de ce logement a été retirée (<site>, <date>)"
    trigger_listing_id INTEGER NOT NULL,        -- the publication that went missing / was removed
    trigger_site       TEXT NOT NULL,
    trigger_status     TEXT NOT NULL,           -- missing | removed, when requested
    trigger_at         TEXT NOT NULL,           -- its missing_since / removed_at
    requested_at       TEXT NOT NULL,
    attempts           INTEGER NOT NULL DEFAULT 0,   -- server channel: checks tried (an inconclusive answer keeps the request open)
    last_attempt_at    TEXT,
    last_result        TEXT,
    done_at            TEXT,                    -- NULL = pending
    outcome            TEXT,                    -- alive: ... | removed: <evidence> | uncheckable | obsolete | inconclusive
    UNIQUE (listing_id, trigger_listing_id, trigger_status, trigger_at)
);
CREATE INDEX IF NOT EXISTS recheck_pending ON recheck_queue(done_at, source);
"""

# Origin back-fill (appart/originfill.py; SCHEMA.md "Origin back-fill"): the ads of a collected site that a Jinka row
# names and our search did not show, read by id. One row per (origin site, its ad id): asked once. Additive table.
ORIGIN_FILL_DDL = """
CREATE TABLE IF NOT EXISTS origin_fetches (
    source             TEXT NOT NULL,           -- the origin site, a collected source (bienici)
    source_id          TEXT NOT NULL,           -- that site's own ad id, as the aggregator row names it
    pointer_listing_id INTEGER,                 -- the aggregator row (Jinka) that named it first
    first_tried_at     TEXT NOT NULL,
    last_tried_at      TEXT NOT NULL,
    attempts           INTEGER NOT NULL DEFAULT 0,
    outcome            TEXT NOT NULL,           -- found | gone: <evidence> | error: <...> | failed: <...>
    done               INTEGER NOT NULL DEFAULT 0,   -- 1: never asked again as a new id (found, gone, failed)
    PRIMARY KEY (source, source_id)
);
"""


# Per-destination features (docs/ARCHITECTURE.md §2.2, §6.2). features.data keeps `workplace` and `door_to_door`
# (§6.2): they are the primary driving / transit destination, written for the readers that have not moved yet.
DEST_DDL = """
CREATE TABLE IF NOT EXISTS features_dest (
    listing_id     INTEGER NOT NULL REFERENCES listings(id),
    destination_id TEXT NOT NULL,
    geo_rev        INTEGER NOT NULL,   -- destinations.geo_rev when computed
    mode           TEXT NOT NULL,      -- drive | transit | bike
    computed_at    TEXT NOT NULL,
    data           TEXT NOT NULL,      -- JSON, shape of §6.2
    PRIMARY KEY (listing_id, destination_id)
);
CREATE INDEX IF NOT EXISTS features_dest_dest ON features_dest(destination_id);

CREATE TABLE IF NOT EXISTS journey_cache2 (
    destination_id TEXT NOT NULL,
    loc_key        TEXT NOT NULL,      -- as journey_cache.loc_key
    version        TEXT NOT NULL,      -- timetable | parameters | geo_rev of the destination
    computed_at    TEXT NOT NULL,
    data           TEXT NOT NULL,
    PRIMARY KEY (destination_id, loc_key)
);
"""

# features.data.workplace -> features_dest.data of a driving destination (§6.2)
WORKPLACE_KEYS = (("drive_min", "minutes"), ("drive_min_min", "minutes_min"), ("drive_min_max", "minutes_max"),
                  ("drive_method", "method"), ("drive_free_flow_min", "free_flow_min"), ("drive_road_km", "road_km"),
                  ("drive_back_min", "back_minutes"), ("drive_snap_m", "snap_m"), ("distance_km", "distance_km"),
                  ("distance_km_min", "distance_km_min"), ("distance_km_max", "distance_km_max"))
JOURNEY_MODES, JOURNEY_PERIODS = ("walk_only", "walk_no_bus", "bike"), ("peak", "offpeak")


def dest_from_workplace(wp) -> dict | None:
    """The §6.2 drive shape of a former `workplace` feature (None stays None)."""
    if not isinstance(wp, dict):
        return None
    return {new: wp.get(old) for old, new in WORKPLACE_KEYS}


def clean_journey(j, label) -> dict | None:
    """A journey of a former `door_to_door`: the label of the target out of `summary` (" → <label>" suffix) and out
    of the last walk (`"to": null, "to_dest": true`). A journey without the label is returned as it is."""
    if not isinstance(j, dict) or not label:
        return j
    out = dict(j)
    suffix = f" → {label}"
    if isinstance(out.get("summary"), str) and out["summary"].endswith(suffix):
        out["summary"] = out["summary"][:-len(suffix)]
    legs = out.get("legs")
    if isinstance(legs, list) and legs:
        last = legs[-1]
        if isinstance(last, dict) and last.get("kind") == "walk" and last.get("transfer") and last.get("to") == label:
            out["legs"] = legs[:-1] + [{**last, "to": None, "to_dest": True}]
    return out


def dest_from_door(d) -> dict | None:
    """The §6.2 transit shape of a former `door_to_door` feature: `target` dropped, its label out of the journeys."""
    if not isinstance(d, dict):
        return None
    label = d.get("target")
    out = {k: v for k, v in d.items() if k != "target"}
    if label:
        for mode in JOURNEY_MODES:
            if isinstance(out.get(mode), dict):
                out[mode] = {p: clean_journey(j, label) for p, j in out[mode].items()}
    return out


def _flag(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM meta WHERE key = ?", (name,)).fetchone() is not None


def migrate_destinations(conn: sqlite3.Connection) -> None:
    """features_dest_v1 and journey_cache_v2 (§2.4): one time each, guarded by a flag in `meta`; a replay does
    nothing. Rows already in features_dest are never overwritten (INSERT OR IGNORE)."""
    if not _flag(conn, "features_dest_v1"):
        rows = conn.execute("SELECT listing_id, computed_at, data FROM features").fetchall()
        out = []
        for lid, at, data in rows:
            try:
                f = json.loads(data)
            except (TypeError, ValueError):
                continue
            for dest_id, mode, d in (("drive", "drive", dest_from_workplace(f.get("workplace"))),
                                     ("paris", "transit", dest_from_door(f.get("door_to_door")))):
                if d is not None:
                    out.append((lid, dest_id, 1, mode, at, json.dumps(d, ensure_ascii=False)))
        conn.executemany("INSERT OR IGNORE INTO features_dest(listing_id, destination_id, geo_rev, mode, computed_at, "
                         "data) VALUES (?,?,?,?,?,?)", out)
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('features_dest_v1', ?)", (utcnow(),))
    if not _flag(conn, "journey_cache_v2"):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='journey_cache'").fetchone():
            # the version is kept as it was: features/journeys.py accepts it for `paris` while the timetable and the
            # parameters are those it was computed with, so that nothing is recomputed at the switch
            out = []
            for key, version, at, data in conn.execute("SELECT loc_key, version, computed_at, data FROM journey_cache"):
                try:
                    d = dest_from_door(json.loads(data))
                except (TypeError, ValueError):
                    continue
                out.append(("paris", key, version, at, json.dumps(d, ensure_ascii=False)))
            conn.executemany("INSERT OR IGNORE INTO journey_cache2(destination_id, loc_key, version, computed_at, data) "
                             "VALUES (?,?,?,?,?)", out)
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('journey_cache_v2', ?)", (utcnow(),))


def migrate_analyzer_answers(conn: sqlite3.Connection) -> None:
    """analyzer_answers_v1 (docs/ARCHITECTURE.md §2.4): for a criterion of origin `page`, the ask_fp of its one
    question IS its version, so its `model` rows of criteria_evals are copied into analyzer_answers once: no answer
    already paid for is asked again. Guarded by a flag in `meta`; rows already there are never overwritten."""
    if _flag(conn, "analyzer_answers_v1"):
        return
    conn.execute(
        "INSERT OR IGNORE INTO analyzer_answers(listing_id, ask_fp, input_hash, analyzer, status, value, score, "
        "confidence, evidence, model, computed_at, error) "
        "SELECT listing_id, version, input_hash, 'text', status, value, score, confidence, evidence, model, "
        "computed_at, error FROM criteria_evals WHERE method = 'model'")
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('analyzer_answers_v1', ?)", (utcnow(),))


def legacy_of(home) -> dict:
    """The LEGACY_FIELDS of a former features.data.home that hold a value."""
    out = {}
    for key, path in LEGACY_FIELDS.items():
        v = home
        for p in path:
            v = v.get(p) if isinstance(v, dict) else None
        if isinstance(v, (bool, int, float)):
            out[key] = v
    return out


def migrate_legacy_fields(conn: sqlite3.Connection) -> int:
    """legacy_fields_v1 (docs/ARCHITECTURE.md §2.4): before the current features code rewrites `home` without them,
    the effective surface, the office room and the cat-safe outdoor space computed by the former version are copied
    once into legacy_fields (frozen: never refreshed). Guarded by a flag in `meta`. Returns the rows copied."""
    if _flag(conn, "legacy_fields_v1"):
        return 0
    out = []
    for lid, at, data in conn.execute("SELECT listing_id, computed_at, data FROM features"):
        try:
            home = (json.loads(data) or {}).get("home")
        except (TypeError, ValueError, AttributeError):
            continue
        found = legacy_of(home)
        if found:
            out.append((lid, json.dumps(found, ensure_ascii=False), at or utcnow()))
    conn.executemany("INSERT OR IGNORE INTO legacy_fields(listing_id, data, computed_at) VALUES (?,?,?)", out)
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('legacy_fields_v1', ?)", (utcnow(),))
    return len(out)


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(DDL)
    conn.executescript(ENRICH_DDL)
    conn.executescript(DUEL_DDL)
    conn.executescript(MAIL_DDL)
    conn.executescript(DEDUP_DDL)
    conn.executescript(GALLERY_DDL)
    conn.executescript(DEDUP_REVIEW_DDL)
    conn.executescript(CAPTURE_DDL)
    conn.executescript(ADKIND_DDL)
    conn.executescript(EMPLOYER_DDL)
    conn.executescript(RECHECK_DDL)
    conn.executescript(ORIGIN_FILL_DDL)
    conn.executescript(DEST_DDL)
    conn.executescript(CRITERIA_DDL)
    conn.executescript(ANALYZER_DDL)
    conn.executescript(SALE_KINDS_DDL)
    conn.executescript(LEGACY_DDL)
    migrate(conn)
    migrate_destinations(conn)
    migrate_analyzer_answers(conn)
    migrate_legacy_fields(conn)
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.commit()
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    """Additive migrations only: columns added to LISTING_FIELDS / ENRICH_ADDED after a database was created."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    for name, typ in LISTING_FIELDS + LISTING_BOOKKEEPING_ADDED:
        if name not in have:
            conn.execute(f"ALTER TABLE listings ADD COLUMN {name} {typ}")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='listing_dups'").fetchone():
        if "flat_id" not in {r[1] for r in conn.execute("PRAGMA table_info(listing_dups)")}:
            conn.execute("ALTER TABLE listing_dups ADD COLUMN flat_id INTEGER")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='capture_log'").fetchone():
        have = {r[1] for r in conn.execute("PRAGMA table_info(capture_log)")}
        for name in ("signature", "search_role", "deal_kind", "household_kind", "sale_rules"):
            if name not in have:
                conn.execute(f"ALTER TABLE capture_log ADD COLUMN {name} TEXT")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='walk_log'").fetchone():
        if "mode" not in {r[1] for r in conn.execute("PRAGMA table_info(walk_log)")}:
            conn.execute("ALTER TABLE walk_log ADD COLUMN mode TEXT")
        if "complete" not in {r[1] for r in conn.execute("PRAGMA table_info(walk_log)")}:
            conn.execute("ALTER TABLE walk_log ADD COLUMN complete INTEGER")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='enrichments'").fetchone():
        have = {r[1] for r in conn.execute("PRAGMA table_info(enrichments)")}
        for name, typ in ENRICH_ADDED:
            if name not in have:
                conn.execute(f"ALTER TABLE enrichments ADD COLUMN {name} {typ}")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='criteria_evals'").fetchone():
        have = {r[1] for r in conn.execute("PRAGMA table_info(criteria_evals)")}
        for name, typ in (("num", "REAL"), ("cat", "TEXT")):
            if name not in have:
                conn.execute(f"ALTER TABLE criteria_evals ADD COLUMN {name} {typ}")


def migrate_existing(path: str | Path) -> bool:
    """The additive migrations of an existing appart.db (connect runs them), at server start-up: the one-time copies
    (legacy_fields_v1 first of all, before any command recomputes the features) then do not wait for the first
    command that writes. A missing database is not created. Returns whether it existed."""
    if not Path(path).is_file():
        return False
    connect(path).close()
    return True


def legacy_pending(conn: sqlite3.Connection) -> bool:
    """A database of the former version whose legacy_fields_v1 copy has not run yet (read-only check)."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "features" not in have or ("meta" in have and conn.execute(
            "SELECT 1 FROM meta WHERE key = 'legacy_fields_v1'").fetchone()):
        return False
    return conn.execute("SELECT 1 FROM features WHERE data LIKE '%surface_eff%' OR data LIKE '%office_room%' "
                        "OR data LIKE '%cat_safe%' LIMIT 1").fetchone() is not None


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn
