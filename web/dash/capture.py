"""Page captures sent by the Affût browser extension (extension).

Leboncoin and SeLoger are never requested by this server. When the owner browses them, his extension posts what
the page showed (raw material: embedded JSON, text, image URLs, sanitised HTML). This module only RECEIVES and
STORES; turning captures into listing fields is a later job that reads what is stored here:

    file   <captures dir>/<site>/<yyyy-mm-dd>/<id>.json      (dirs 0700, files 0600; default dir: var/captures)
    row    table `captures` of dashboard.db                  (`processed_at` is NULL until a parser has used it)
    photo  <captures dir>/photos/<site>/<external_id>/<sha1(original url)[:16]>.jpg, listed by the `index.json`
           next to it (the extension uploads the listing photos the browser showed: see "photos" below)

    from dash import capture
    for row in capture.pending():             # oldest first, dicts with the columns below
        data = capture.read(row)              # the stored JSON: envelope + "capture" (what the extension sent)
        ...
        capture.mark_processed(row["id"])

Nothing here authenticates: nginx does (HTTP basic auth). Layout and shapes: app/SCHEMA.md.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import zlib
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from PIL import Image

from . import adapter, auth, capture_config, userdb
from . import lang as dash_lang

MAX_BYTES = 3 * 1024 * 1024                 # of the request body, and of the JSON once un-gzipped
DEDUP_SECONDS = 600                         # same URL and same content again within this time: not stored twice
LISTINGS_CACHE_SECONDS = 60.0
class _Live(Mapping):
    """A read-only view of one table of the capture configuration in force (dash/capture_config.py): the file is
    read again when it changes, so a site added there is accepted here without a restart."""

    def __init__(self, attr: str):
        self._attr = attr

    def _d(self) -> dict:
        return getattr(capture_config.get(), self._attr)

    def __getitem__(self, k):
        return self._d()[k]

    def __iter__(self):
        return iter(self._d())

    def __len__(self):
        return len(self._d())


SITES = _Live("domains")                    # listings.source -> domain (or a subdomain of it): leboncoin, seloger, pap...
PAGE_TYPES = ("ad", "search")
PHOTO_MAX_BYTES = 1_500_000                 # of one uploaded photo (the extension sends JPEG, 1280 px on the long side)
PHOTO_MAX_PIXELS = 40_000_000               # refused before decoding: a small file can declare a huge picture
PHOTOS_PER_AD = 30
PHOTO_KINDS = ("gallery", "thumb")          # gallery: photo of the ad page, in gallery order; thumb: the one of a search result
PHOTO_FORMATS = ("JPEG", "PNG", "WEBP")
PHOTO_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{3,39}$")     # ad id as a directory name
PHOTO_FILE = re.compile(r"^[0-9a-f]{16}\.jpg$")
CAPTURE_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{8}$")
KNOWN_MAX_ITEMS = 400

# Ad id in the URL path: the same shapes as the alert e-mail links (app/appart/mail.py), so that it equals
# `listings.source_id`. A guess: NULL when the path has another shape. The patterns are those of the capture
# configuration (`sites[].ad_paths`), the very ones the extension applies: {site: ((regex, group), ...)}.
AD_PATHS = _Live("ad_paths")
PAGE_HOSTS = _Live("hosts")                 # site -> the hosts whose pages the extension loads (www.leboncoin.fr...)
# Second line of defence (the extension already refuses them): account, messaging, payment pages are never stored.
PRIVATE_SEGMENT = re.compile(
    r"^(?:compte|account|mon-?compte|espace[a-z-]*|messages?|messagerie|mes-[a-z-]+|favoris|favorites|login|logout|connexion|"
    r"deconnexion|inscription|auth[a-z-]*|oauth[a-z-]*|profile?|profil|paiement|payment|checkout|deposer[a-z-]*|panier|"
    r"parametres|settings|alertes?|dashboard|users?|membres?|member|transactions?|commandes?|reservations?|candidatures?|"
    r"dossier[a-z-]*)$", re.I)

DDL = """
CREATE TABLE IF NOT EXISTS captures (
    id TEXT PRIMARY KEY,                -- <yyyymmddThhmmssZ>-<8 hex>: sorts by time of reception
    site TEXT NOT NULL,                 -- leboncoin | seloger  (= listings.source)
    page_type TEXT NOT NULL,            -- ad | search
    url TEXT NOT NULL,                  -- address of the page, as the browser showed it
    external_id TEXT,                   -- ad id guessed from the URL (= listings.source_id when right); NULL for searches
    profile TEXT,                       -- member id of the sender (= member_id; former rows: p1 | p2 as the extension said)
    received_at TEXT NOT NULL,          -- UTC, ISO 8601
    bytes INTEGER NOT NULL,             -- size of the stored JSON file
    processed_at TEXT,                  -- NULL until a parser has consumed the capture
    content_hash TEXT,                  -- hash of the page text, computed by the extension
    known INTEGER NOT NULL DEFAULT 0,   -- 1 when the ad was already a listing at reception
    path TEXT NOT NULL,                 -- file, relative to the captures directory
    seq INTEGER NOT NULL DEFAULT 0,     -- 0: first capture of a page view; n: its n-th update (the page had grown)
    supersedes TEXT,                    -- id of the capture this one replaces (same page view, older content)
    superseded_by TEXT,                 -- id of the newer capture that replaces this one: NOT to be processed
    extension_version TEXT              -- version of the extension that sent it (NULL before this column existed)
);
CREATE INDEX IF NOT EXISTS captures_site_ext ON captures(site, external_id);
CREATE INDEX IF NOT EXISTS captures_pending ON captures(processed_at, received_at);
CREATE TABLE IF NOT EXISTS capture_walks (  -- one row per walk of a search by the extension's autopilot (see "walks")
    id TEXT PRIMARY KEY,                -- the extension's own id of the walk
    site TEXT NOT NULL,                 -- leboncoin | seloger
    signature TEXT NOT NULL,            -- the search, whatever its page: "<site> <path>?<sorted parameters>"
    url TEXT NOT NULL,                  -- page 1 of that search
    started_at TEXT NOT NULL,           -- browser clock, UTC ISO
    ended_at TEXT NOT NULL,             -- browser clock
    received_at TEXT NOT NULL,          -- server clock
    first_page INTEGER NOT NULL,        -- page the walk started at
    n_pages INTEGER NOT NULL,           -- pages captured
    n_ads INTEGER NOT NULL,             -- distinct ads listed by those pages
    site_total INTEGER,                 -- results the site announced, when the extension could read it
    ended_by TEXT NOT NULL,             -- 'end' (the site had nothing more) or why it was cut (run-cap, challenge, user...)
    complete INTEGER NOT NULL,          -- 1 only when the extension says so AND the checks of store_walk pass
    why TEXT,                           -- why it is not complete
    first_capture_at TEXT,              -- reception (server clock) of its first and last page captures
    last_capture_at TEXT,
    login TEXT,
    extension_version TEXT,
    pages TEXT NOT NULL,                -- JSON [{"page", "capture_id", "ads": [ad ids in page order]}]
    resumes TEXT                        -- JSON [{"page", "stopped_at", "resumed_at", "reason"}]: the walk was cut by a
                                        -- verification of the site and went on from that page (NULL: never)
    , mode TEXT                         -- NULL / 'param': pages ?page=1..n; 'scroll': ONE page view scrolled to its end
);
CREATE INDEX IF NOT EXISTS capture_walks_site ON capture_walks(site, received_at);
CREATE TABLE IF NOT EXISTS capture_gone (   -- one row per ad page the extension found gone (or could not tell)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site TEXT NOT NULL,
    external_id TEXT NOT NULL,          -- ad id of the address (= listings.source_id)
    path TEXT NOT NULL,                 -- path of the address, no query
    state TEXT NOT NULL,                -- gone | unknown (unknown changes nothing: it is there to be looked at)
    evidence TEXT NOT NULL,             -- http-404 | http-410 | title | text-start (gone); text | redirect (unknown)
    status INTEGER NOT NULL DEFAULT 0,  -- HTTP status of the page, 0 when unknown
    phrase TEXT,                        -- the wording that matched
    title TEXT,                         -- page title, at most 120 characters
    context TEXT,                       -- unknown only: the 200 characters around the wording
    to_path TEXT,                       -- unknown / redirect: path of the page the site showed instead
    to_kind TEXT,                       -- redirect (extension 0.5.2+): what that page is by the site's rules: search | ad | other
    at TEXT NOT NULL,                   -- browser clock, UTC ISO
    received_at TEXT NOT NULL,          -- server clock
    by TEXT NOT NULL,                   -- autopilot | user: who opened the page
    login TEXT,
    extension_version TEXT,
    page_status INTEGER,                -- gone only (extension 0.4.0+): what the page showed, to learn the sites' wording:
    page_title TEXT,                    --   HTTP status, title (200 characters),
    page_text TEXT,                     --   first 2 000 characters of the visible text (line breaks kept),
    page_text_length INTEGER            --   length of the whole visible text
);
CREATE INDEX IF NOT EXISTS capture_gone_ad ON capture_gone(site, external_id, received_at);
CREATE TABLE IF NOT EXISTS capture_walk_start (  -- the search the owner PINNED as the one to walk, per site (popup:
    site TEXT PRIMARY KEY,              -- "Utiliser la recherche de cet onglet"); survives browser restarts and reinstalls
    url TEXT NOT NULL,                  -- page 1 of that search
    set_at TEXT NOT NULL,
    login TEXT
);
CREATE TABLE IF NOT EXISTS capture_consents (  -- each declaration a member ticks or unticks in the extension (§11):
    id INTEGER PRIMARY KEY AUTOINCREMENT,      -- event `autopilot-consent`, kept for good (the owner reads them back)
    member_id TEXT,                     -- the author: the member of the token or session (NULL: basic access, no member)
    login TEXT,                         -- basic login of the transition, else NULL
    site TEXT NOT NULL,
    on_ INTEGER NOT NULL,               -- 1 ticked, 0 unticked
    text_version INTEGER,               -- version of the wording the member ticked (extension AP_CONSENT_VERSION)
    text TEXT,                          -- that wording, as the extension showed it (at most 2 000 characters)
    at TEXT,                            -- browser clock, as the extension wrote it
    received_at TEXT NOT NULL,          -- server clock, UTC ISO
    extension_version TEXT
);
CREATE INDEX IF NOT EXISTS capture_consents_member ON capture_consents(member_id, site, id);
"""

# columns added after a table was first created: (table, column, declaration). Additive only.
MIGRATIONS = (("captures", "seq", "INTEGER NOT NULL DEFAULT 0"), ("captures", "supersedes", "TEXT"), ("captures", "superseded_by", "TEXT"),
              ("captures", "extension_version", "TEXT"), ("capture_walks", "resumes", "TEXT"),
              ("capture_gone", "page_status", "INTEGER"), ("capture_gone", "page_title", "TEXT"), ("capture_gone", "page_text", "TEXT"),
              ("capture_gone", "page_text_length", "INTEGER"), ("capture_walks", "mode", "TEXT"), ("capture_gone", "to_kind", "TEXT"),
              # who sent it (docs/ARCHITECTURE.md §2.1): the member of the token, session or basic login; the token used
              ("captures", "member_id", "TEXT"), ("captures", "token_id", "TEXT"), ("capture_walks", "member_id", "TEXT"),
              ("capture_gone", "member_id", "TEXT"), ("capture_walk_start", "member_id", "TEXT"))

router = APIRouter()
log = logging.getLogger("affut.capture")
_lock = threading.Lock()
_photo_lock = threading.Lock()              # one index.json is read, changed and rewritten at a time
_listings_cache: dict = {"at": 0.0, "key": None, "items": [], "direct_groups": {}}


# ---- paths, storage ---------------------------------------------------------------------------------------------
def captures_dir() -> Path:
    from appart import deploy
    return deploy.get().path("captures_dir")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or adapter.dash_db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    userdb.connect(path).close()                             # the dashboard tables and their migrations first (members)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(DDL)
    have: dict[str, set] = {}
    for table, col, decl in MIGRATIONS:                      # databases created before these columns existed
        if table not in have:
            have[table] = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have[table]:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            except sqlite3.OperationalError:                 # added meanwhile by another connection
                pass
    if not conn.execute("SELECT 1 FROM meta WHERE key='capture_members_v1'").fetchone():
        from . import schema
        schema.migrate(conn, path)                           # capture_members_v1, now that the columns exist
    return conn


def startup() -> None:
    """At server start-up (create_app): the capture tables and their member_id columns are made sure of (additive,
    created empty when the installation never captured) and capture_members_v1 runs with the other migrations of
    §2.4, not at the first capture. A failure is logged; the requests then meet it again."""
    try:
        connect().close()
    except Exception:  # noqa: BLE001  the server still starts, as for the bootstrap invitation
        log.exception("Affût: migration of the capture tables failed at start-up")


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


# ---- for the future parsers ---------------------------------------------------------------------------------------
def pending(db_path: Path | None = None, site: str | None = None, page_type: str | None = None) -> list[dict]:
    """Captures no parser has consumed yet, oldest first. A capture replaced by a newer one of the same page view
    (`superseded_by`) is left out: the newest version is the one to process."""
    q, params = "SELECT * FROM captures WHERE processed_at IS NULL AND superseded_by IS NULL", []
    if site:
        q, params = q + " AND site=?", params + [site]
    if page_type:
        q, params = q + " AND page_type=?", params + [page_type]
    conn = connect(db_path)
    try:
        return [dict(r) for r in conn.execute(q + " ORDER BY received_at, id", params)]
    finally:
        conn.close()


def read(row: dict, root: Path | None = None) -> dict:
    """The stored JSON of a capture row."""
    return json.loads(((root or captures_dir()) / row["path"]).read_text(encoding="utf-8"))


def mark_processed(capture_id: str, db_path: Path | None = None, at: str | None = None) -> bool:
    conn = connect(db_path)
    try:
        with conn:
            return conn.execute("UPDATE captures SET processed_at=? WHERE id=?", (at or _iso(_now()), capture_id)).rowcount > 0
    finally:
        conn.close()


# ---- URLs -------------------------------------------------------------------------------------------------------
def site_of(url: str) -> str | None:
    """The site (`leboncoin`, `seloger`, `pap`...) of an https URL of one of the configured sites (or a subdomain), else None."""
    try:
        u = urlsplit(url.strip())
        host = (u.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if u.scheme.lower() != "https" or not host or u.username or u.password:
        return None
    for name, domain in SITES.items():
        if host == domain or host.endswith("." + domain):
            return name
    return None


def is_private_path(url: str) -> bool:
    """Account, messaging, payment pages. The built-in list always applies; the configuration can only ADD patterns
    (`defaults.private_segments`, and per site `private_paths`, matched on the whole path)."""
    path = urlsplit(url).path
    segs = [re.sub(r"\.html?$", "", s, flags=re.I) for s in path.split("/") if s][:2]
    cfg = capture_config.get()
    if any(PRIVATE_SEGMENT.match(s) or any(rx.search(s) for rx in cfg.private_segments) for s in segs):
        return True
    return any(rx.search(path) for rx in cfg.private_paths.get(site_of(url) or "", ()))


def external_id(site: str, url: str) -> str | None:
    path = urlsplit(url).path
    for rx, group in AD_PATHS.get(site, ()):
        m = rx.search(path)
        if m and m.group(group):
            return m.group(group)
    return None


def openable(site: str, url: str) -> bool:
    """Is this the address of an ad page the extension can open? Same rule as the extension's own (apKind): https, one
    of the site's page hosts, a path that is an ad by the site's rules, not a private page. The link of an alert
    e-mail that goes through a click-tracking host (click.by.seloger.com/?...) is not: nothing can open it."""
    try:
        u = urlsplit(url.strip())
        host = (u.hostname or "").lower()
    except (ValueError, AttributeError):
        return False
    if u.scheme.lower() != "https" or u.username or u.password or u.port or host not in PAGE_HOSTS.get(site, ()):
        return False
    return external_id(site, url) is not None and not is_private_path(url)


def _same_page(a: str | None, b: str | None) -> bool:
    """Two URLs of the same page: host and path equal, query and fragment ignored."""
    if not a or not b:
        return False
    try:
        x, y = urlsplit(a), urlsplit(b)
    except ValueError:
        return False
    return (x.hostname or "").lower() == (y.hostname or "").lower() and x.path.rstrip("/") == y.path.rstrip("/") and bool(x.path.strip("/"))


# ---- listings of the two sites (through the adapter: the only module that knows the backend) ------------------------
def site_listings() -> list[dict]:
    """Listings whose source is leboncoin or seloger and that are not removed. Empty when there is none, when the
    main database is absent or unreadable."""
    key = str(adapter.main_db_path())
    with _lock:
        c = _listings_cache
        if c["key"] != key or time.monotonic() - c["at"] > LISTINGS_CACHE_SECONDS:
            try:
                every = adapter.load()["listings"]
                items = [l for l in every if str(l.get("source") or "").lower() in SITES and l.get("status") != "removed"]
                groups: dict[str, set] = {}
                for l in every:
                    if l.get("dup_group") and l.get("source") in DIRECT_SOURCES and l.get("status") != "removed":
                        groups.setdefault(l["dup_group"], set()).add(l["source"])
            except Exception:  # noqa: BLE001  same rule as the dashboard: a backend failure is an empty answer, not a 500
                items, groups = [], {}
            c.update(at=time.monotonic(), key=key, items=items, direct_groups={g: sorted(v) for g, v in groups.items()})
        return c["items"]


def direct_groups() -> dict[str, list[str]]:
    """Duplicate groups (`dup_group` of a listing) that hold a publication collected directly and still online:
    {group: [its direct sources]}. Same cache as `site_listings`."""
    site_listings()
    return _listings_cache.get("direct_groups") or {}


def _matches(listing: dict, site: str, ext_id: str | None, url: str | None) -> bool:
    if str(listing.get("source") or "").lower() != site:
        return False
    return (ext_id is not None and str(listing.get("source_id")) == ext_id) or _same_page(listing.get("url"), url)


# ---- what is still to open in the browser ---------------------------------------------------------------------------
# A leboncoin / seloger listing is "to complete" while it is active and the backend never merged a capture of its ad
# page (`listings.detail_fetched_at` NULL: set by appart/captures.py when an ad-page capture is merged).
DIRECT_SOURCES = ("bienici", "inli", "cdchabitat", "jinka")     # collected by the server itself: full data already
TODO_MAX = 500
MAX_AD_FAILURES = 2             # ad-page captures of one listing processed without completing it; beyond: `problems`
DESCRIPTION_MIN = 80            # under this many characters a listing has no usable description (= appart/enrich.py)
# The texts the popup shows beside an item (`reason`): given in the language of the request (`_lang`), French by default.
# `_say(table, lang)` picks one; `{site}`, `{host}`, `{n}` are filled by the caller.
VERIFY_REASON = {"fr": "à vérifier : absente du dernier parcours", "en": "to re-check: missing from the last walk"}
UNOPENABLE_REASON = {"fr": "adresse non ouvrable par l'extension : {host} n'est pas une page d'annonce de {site}",
                     "en": "address the extension cannot open: {host} is not a listing page of {site}"}
TODO_CRITERIA = ("all", "in")   # ?criteria=in: without the listings out of the owners' criteria (priority 3)
PHOTOS_REASON = {"fr": "photos à récupérer", "en": "photos to fetch"}
RECHECK_REASONS = {"removed": {"fr": "à vérifier : retirée sur {site}", "en": "to re-check: withdrawn on {site}"},
                   "missing": {"fr": "à vérifier : absente sur {site}", "en": "to re-check: missing on {site}"}}
REASON_OUT = {"fr": "hors critères : ", "en": "outside the criteria: "}
REASON_IN = {"fr": "dans les critères", "en": "within the criteria"}
REASON_DUP = {"fr": "dans les critères, doublon d'une annonce ", "en": "within the criteria, duplicate of a listing "}
REASON_BARE = {"fr": ", sans description", "en": ", no description"}
REASON_PHOTOS_FAILED = {"fr": "photos non récupérées après {n} ouvertures de la page", "en": "photos not fetched after {n} openings of the page"}
REASON_NOT_COMPLETED = {"fr": "page capturée et lue, mais l'annonce n'a pas été complétée", "en": "page captured and read, but the listing was not completed"}


def _say(table: dict, lang: str) -> str:
    return dash_lang.pick(table, lang)


def _lang(request) -> str:
    """The language of the texts for the extension: the one it says it is in (X-Affut-Lang: its browser's language),
    else the request's (dash/lang.py)."""
    return dash_lang.norm(request.headers.get("x-affut-lang")) or dash_lang.for_request(request)
RECHECK_RETRY_SECONDS = 12 * 3600           # a publication to re-check is opened at most once per 12 h
PHOTO_EXTENSION = (0, 4, 0)     # first extension version that uploads an ad's own gallery (SeLoger: from the ad's blob)
PHOTO_TRIES = 2                 # ad page opened this many times by such an extension without a photo of the ad: `problems`
# Hard cuts, for the ORDER only (nothing is removed here): the household's display thresholds (appart.household,
# usage "display": budget, the furnished flag, the max_minutes of the first drive destination, the margin of an
# estimated time). A threshold at None cuts nothing; an unknown value of a listing never cuts.
def cuts(h=None) -> dict:
    """{"rent_max", "surface_min", "rooms_min", "ppm_min", "furnished", "drive_max", "drive_margin"} of the household."""
    from appart import household
    h = h or household.load()
    t = household.thresholds("display", h)
    drive = h.primary("drive")
    return {"rent_max": t.get("rent_max"), "surface_min": t.get("surface_min"), "rooms_min": t.get("rooms_min"),
            "ppm_min": t.get("ppm_min"), "furnished": bool(t.get("furnished")),
            "drive_max": t["max_minutes"].get(drive["id"]) if drive else None,
            "drive_margin": t.get("estimate_margin_min") or 0}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def hard_cuts(l: dict, c: dict | None = None, lang: str = "fr") -> list[str]:
    """Why the household's hard cuts reject this (dashboard-shaped) listing, in `lang`; [] when it passes. `c`: cuts()."""
    c = c or cuts()
    en = lang == "en"
    rent, surface, rooms, out = l.get("rent"), l.get("surface"), l.get("rooms"), []
    if _num(rent) and _num(c["rent_max"]) and rent > c["rent_max"]:
        out.append(f"rent €{round(rent)} > €{c['rent_max']:g}" if en else f"loyer {round(rent)} € > {c['rent_max']:g} €")
    if _num(surface) and _num(c["surface_min"]) and surface < c["surface_min"]:
        out.append(f"floor area {surface:g} m² < {c['surface_min']:g} m²" if en else f"surface {surface:g} m² < {c['surface_min']:g} m²")
    if _num(rooms) and _num(c["rooms_min"]) and rooms < c["rooms_min"]:
        out.append(f"{rooms:g} room(s) < {c['rooms_min']:g}" if en else f"{rooms:g} pièce(s) < {c['rooms_min']:g}")
    if l.get("furnished") is True and not c["furnished"]:
        out.append("furnished" if en else "meublé")
    if l.get("employer_scheme") == "reserved":            # cuts "employer" / "employer_probable", both on by default
        out.append("reserved for Action Logement" if en else "réservé Action Logement")
    elif l.get("employer_scheme") == "probable":
        out.append("Foncière Logement scale" if en else "barème Foncière Logement")
    if _num(rent) and _num(surface) and _num(c["ppm_min"]) and surface > 0 and rent / surface < c["ppm_min"]:
        out.append(f"€{rent / surface:.1f}/m² < €{c['ppm_min']:g}/m²" if en else f"{rent / surface:.1f} €/m² < {c['ppm_min']:g} €/m²")
    drive = l.get("drive") if isinstance(l.get("drive"), dict) else {}
    t, top = drive.get("mid"), c["drive_max"]
    if _num(t) and _num(top) and t > top and not (drive.get("estimate") and t - top <= c["drive_margin"]):
        out.append(f"journey {round(t)} min > {top:g} min" if en else f"trajet {round(t)} min > {top:g} min")
    return out


IMAGE_KEY = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")   # = appart/photosrc.py
KEYED_SITES = ("seloger",)      # sites whose picture addresses hold a key that names the picture


def image_key(url) -> str | None:
    m = IMAGE_KEY.search(url) if isinstance(url, str) else None
    return m.group(1) if m else None


def _backend_state() -> tuple[dict, dict, dict] | None:
    """What only the backend's database says, read with plain queries (read-only connection):
    ({(source, source_id): detail_fetched_at}, {capture id: error text, "" when none}, {(source, source_id): picture
    keys of the ad's own gallery}) — the second from `capture_log`, one row per capture the backend has processed;
    the third for the SeLoger listings whose ad page was merged (keys of `listings.photos`). None when the database
    is absent or unreadable."""
    path = adapter.main_db_path()
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return None
    try:
        detail, own = {}, {}
        for src, sid, at, photos in conn.execute(
                f"SELECT source, source_id, detail_fetched_at, photos FROM listings WHERE source IN ({','.join('?' * len(SITES))})", list(SITES)):
            detail[(src, str(sid))] = at
            if src in KEYED_SITES and at is not None and photos:
                try:
                    keys = {k for k in map(image_key, json.loads(photos)) if k}
                except (ValueError, TypeError):
                    keys = set()
                if keys:
                    own[(src, str(sid))] = keys
        try:
            log = {cid: err or "" for cid, err in conn.execute("SELECT capture_id, error FROM capture_log WHERE page_type='ad'")}
        except sqlite3.Error:                                # database older than the capture ingestion
            log = {}
        return detail, log, own
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _recheck_state() -> dict:
    """Publications of the sites that the backend asks to RE-CHECK because another publication of the same flat was
    removed or went missing (its table `recheck_queue`, channel "browser", not done; app/appart/recheck.py):
    {(source, source_id): {requested_at (the oldest pending request), site, status, at (the latest trigger: where,
    how and when the other publication disappeared), reason (the backend's sentence)}}. Read-only; empty when the
    database or the table is absent."""
    path = adapter.main_db_path()
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    out: dict = {}
    try:
        for src, sid, requested, t_site, t_status, t_at, reason in conn.execute(
                "SELECT l.source, l.source_id, q.requested_at, q.trigger_site, q.trigger_status, q.trigger_at, q.reason"
                " FROM recheck_queue q JOIN listings l ON l.id = q.listing_id"
                f" WHERE q.done_at IS NULL AND q.channel='browser' AND l.source IN ({','.join('?' * len(SITES))})"
                " ORDER BY q.trigger_at, q.id", list(SITES)):
            cur = out.setdefault((src, str(sid)), {"requested_at": requested})
            cur.update(requested_at=min(cur["requested_at"], requested), site=t_site, status=t_status, at=t_at, reason=reason)
    except sqlite3.Error:                                    # database older than the re-check queue
        return {}
    finally:
        conn.close()
    return out


def _day(iso) -> str:
    """"2026-11-18T10:00:00Z" -> "18/11/2026" ("" when unreadable)."""
    try:
        return datetime.strptime(str(iso)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return ""


def has_own_gallery(site: str, ext_id: str, keys: set, root: Path | None = None) -> bool:
    """True when a stored `gallery` photo of the ad is one of its own pictures (its address holds one of `keys`)."""
    if not PHOTO_ID.fullmatch(ext_id):
        return False
    return any(it.get("kind") == "gallery" and image_key(it.get("url")) in keys for it in photo_index(site, ext_id, root))


def _page_key(url: str | None):
    """Host and path of a page (the pair `_same_page` compares), None when there is no path."""
    try:
        u = urlsplit(url or "")
    except ValueError:
        return None
    return ((u.hostname or "").lower(), u.path.rstrip("/")) if u.path.strip("/") else None


def _buying() -> bool:
    """The household searches to buy (§10.3): the browser captures only read rentals in this version."""
    try:
        from appart import household
        return household.load().kind == "buy"
    except Exception:  # noqa: BLE001  no household readable: a rental, the default
        return False


def todo_state(db_path: Path | None = None, site: str | None = None, photos: bool = False, lang: str = "fr") -> tuple[list[dict], list[dict]]:
    """(items, problems). `items`: the active listings of the two sites whose ad page the backend has not merged yet,
    most useful first (see `priority` below); `problems`: those whose ad page was captured more than MAX_AD_FAILURES
    times without completing the listing — not proposed again, shown instead.

    Item: {key, source, origin: "listing", title, city, price, url, captured_at, priority, reason}; a listing to
    VERIFY also has `verify: true` (see below).
    `captured_at`: an ad-page capture was received and the backend has not processed it yet (the extension does not
    open such a page again), else None. Order, highest first:
      1. passes the default hard cuts of the scoring (`hard_cuts`)                                  priority 1 or 2
      2. is not grouped as a duplicate of a directly collected listing (DIRECT_SOURCES)             priority 1
      3. has no usable description (card-only rows have the most to gain), then the lower rent per m², then the
         newer listing
    Those failing the cuts come last (priority 3), in the same inner order; the ones waiting for the backend
    (`captured_at`) after everything else.

    Listings to verify: those the backend marked `missing` (known from a search, absent from its last complete walk:
    app/appart/captures.py). Opening their ad page settles it: the page is there (captured, the listing becomes
    active again) or it is gone (a `gone` event, the listing becomes removed). They come after the priority-1 items
    and before the rest, oldest absence first, with `priority` 2, `verify: true` and the reason VERIFY_REASON,
    whether their ad page was merged before or not. `captured_at` is then: an ad-page capture or a `gone` event
    received since the absence and not yet used by the backend, or an `unknown` event of the last
    GONE_UNKNOWN_RETRY_DAYS days (the extension could not tell: not asked again before that).

    Publications to RE-CHECK (`_recheck_state`: another publication of the same flat was removed or went missing, on
    any site): they come FIRST of all, oldest request first, with `priority` 0, `recheck: true`, the reason
    "à vérifier : retirée sur <site> (<date>)" (`RECHECK_REASONS`), and `recheck_site` / `recheck_status` /
    `recheck_at` / `recheck_requested_at` / `recheck_reason` (the backend's full sentence) for the popup. They are
    proposed whether their ad page was merged before or not (a re-check, not a completion), and even beyond
    MAX_AD_FAILURES. Opening the page settles it as for a listing to verify; the backend then closes the request and
    the item leaves. `captured_at` is then: an ad-page capture or a `gone` event received since the request AND
    within the last RECHECK_RETRY_SECONDS (12 h) — so a page that settled nothing is opened again, at most once per
    12 h. A listing that is also `missing` keeps `verify: true`.

    Photos to fetch (`photos=True` only: asked by the extension from 0.4.0, the first one that reads an ad's own
    gallery): active SeLoger listings whose ad page IS merged, whose own pictures are known (`listings.photos`) and
    of which no stored `gallery` photo is one — the pictures older extensions uploaded for them were those of other
    ads. Opening the page again is enough: the extension uploads the photos even when the page itself is unchanged.
    They come last of what is to open, with `priority` 4, `photos: true` and the reason PHOTOS_REASON (those passing
    the cuts first). The `reason` texts are in `lang` ("fr" or "en"; `_lang(request)` on the route). A page opened PHOTO_TRIES times by such an extension without any photo of the ad arriving is
    not proposed again: it goes to `problems`.

    A household that BUYS (§10.3): nothing to open, ([], []). The captures read sale pages (app/appart/
    sale_rules.py, NOT VALIDATED), but this list ranks by the rent cuts (rent_max, €/m²): it stays rent-only."""
    if _buying():
        return [], []
    state = _backend_state()
    if state is None:
        return [], []
    detail, log, own = state
    rechecks = _recheck_state()
    recheck_since = _iso(_now() - timedelta(seconds=RECHECK_RETRY_SECONDS))
    listings = [l for l in site_listings() if l.get("status") in ("active", "missing")]
    limits = cuts()                                          # the household's thresholds, read once
    groups = direct_groups()
    conn = connect(db_path)
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, site, external_id, url, received_at, extension_version FROM captures WHERE page_type='ad' AND superseded_by IS NULL")]
        gone: dict = {}                                      # (site, ad id) -> {state: last reception}
        for g_site, g_id, g_state, g_at in conn.execute(
                "SELECT site, external_id, CASE WHEN evidence='redirect' AND to_kind='search' THEN 'redirect' ELSE state END AS st, MAX(received_at)"
                " FROM capture_gone GROUP BY site, external_id, st"):
            gone.setdefault((g_site, str(g_id)), {})[g_state] = g_at
    finally:
        conn.close()
    unknown_since = _iso(_now() - timedelta(days=GONE_UNKNOWN_RETRY_DAYS))
    retry_since = {"gone": "", "unknown": unknown_since, "redirect": _iso(_now() - timedelta(seconds=GONE_REDIRECT_RETRY_SECONDS))}
    by_ext: dict = {}
    by_page: dict = {}
    for r in rows:
        if r["external_id"] is not None:
            by_ext.setdefault((r["site"], str(r["external_id"])), []).append(r)
        if _page_key(r["url"]):
            by_page.setdefault((r["site"], _page_key(r["url"])), []).append(r)
    items, problems = [], []
    for l in listings:
        src = str(l["source"]).lower()
        url = l.get("url")
        ident = (src, str(l.get("source_id")))
        verify = l.get("status") == "missing"
        if (site and src != site) or not url or site_of(url) != src or ident not in detail:
            continue                                         # not (yet) in the database
        mine = {r["id"]: r for r in by_ext.get(ident, []) + by_page.get((src, _page_key(url)), [])}
        rc = rechecks.get(ident)
        if rc:                                               # to re-check: first of all, completed or not
            since = max(rc["requested_at"], recheck_since)
            told = [r["received_at"] for r in mine.values() if r["received_at"] >= since] \
                + [at for at in gone.get(ident, {}).values() if at >= since]
            day = _day(rc["at"])
            items.append({"key": l.get("key"), "source": src, "origin": "listing", "title": l.get("title"), "city": l.get("city"),
                          "price": l.get("rent"), "url": url, "captured_at": max(told, default=None), "priority": 0,
                          "reason": _say(RECHECK_REASONS.get(rc["status"], RECHECK_REASONS["removed"]), lang).format(site=rc["site"]) + (f" ({day})" if day else ""),
                          "recheck": True, "recheck_site": rc["site"], "recheck_status": rc["status"], "recheck_at": rc["at"],
                          "recheck_requested_at": rc["requested_at"], "recheck_reason": rc["reason"], **({"verify": True} if verify else {}),
                          "_sort": (bool(told), 0, False, False, 0.0), "_seen": "", "_since": rc["requested_at"]})
            continue
        if not verify and detail[ident] is not None:         # completed ...
            if photos and ident in own and not has_own_gallery(src, ident[1], own[ident]):      # ... but for its photos
                if "gone" in gone.get(ident, {}):            # its page was reported gone: no photo to fetch there
                    continue
                tries = sorted(r["received_at"] for r in mine.values() if _version(r.get("extension_version")) >= PHOTO_EXTENSION)
                failed = hard_cuts(l, limits, lang)
                base = {"key": l.get("key"), "source": src, "origin": "listing", "title": l.get("title"), "city": l.get("city"),
                        "price": l.get("rent"), "url": url}
                if len(tries) >= PHOTO_TRIES:
                    problems.append({**base, "failures": len(tries), "last_capture_at": tries[-1],
                                     "reason": _say(REASON_PHOTOS_FAILED, lang).format(n=len(tries))})
                else:
                    items.append({**base, "captured_at": None, "priority": 4, "reason": _say(PHOTOS_REASON, lang), "photos": True,
                                  "_sort": (False, 4, bool(failed), False, 0.0), "_seen": str(l.get("first_seen") or "")})
            continue
        since = str(l.get("missing_since") or "") if verify else ""
        if verify:                                           # only what was captured since the absence says something
            mine = {i: r for i, r in mine.items() if r["received_at"] >= since}
        waiting = [r for r in mine.values() if r["id"] not in log]
        tried = sorted((r for r in mine.values() if r["id"] in log), key=lambda r: (r["received_at"], r["id"]))
        base = {"key": l.get("key"), "source": src, "origin": "listing", "title": l.get("title"), "city": l.get("city"),
                "price": l.get("rent"), "url": url}
        if len(tried) > MAX_AD_FAILURES:
            problems.append({**base, "failures": len(tried), "last_capture_at": tried[-1]["received_at"],
                             "reason": log[tried[-1]["id"]] or _say(REASON_NOT_COMPLETED, lang)})
            continue
        failed = hard_cuts(l, limits, lang)
        direct = groups.get(l.get("dup_group")) if l.get("dup_group") else None
        bare = len((l.get("description") or "").strip()) < DESCRIPTION_MIN
        rent, surface = l.get("rent"), l.get("surface")
        ppm = rent / surface if _num(rent) and _num(surface) and surface > 0 else None
        if verify:
            told = gone.get(ident, {})
            waiting += [{"received_at": at} for state, at in told.items()
                        if at >= since and at >= retry_since.get(state, unknown_since)]
            captured_at = max((r["received_at"] for r in waiting), default=None)
            items.append({**base, "captured_at": captured_at, "priority": 2, "reason": _say(VERIFY_REASON, lang), "verify": True,
                          "_sort": (captured_at is not None, 1.5, False, False, 0.0), "_seen": "", "_since": since})
            continue
        if failed:
            priority, reason = 3, _say(REASON_OUT, lang) + ", ".join(failed)
        elif direct:
            priority, reason = 2, _say(REASON_DUP, lang) + " / ".join(direct)
        else:
            priority, reason = 1, _say(REASON_IN, lang)
        reason += _say(REASON_BARE, lang) if bare else ""
        # the extension already told that this ad's page is gone (or redirected, less than 12 h ago): nothing to open,
        # the backend will settle it at its next run
        told = gone.get(ident, {})
        waiting += [{"received_at": at} for state, at in told.items()
                    if state in ("gone", "redirect") and at >= str(l.get("first_seen") or "") and at >= retry_since[state]]
        captured_at = max((r["received_at"] for r in waiting), default=None)
        items.append({**base, "captured_at": captured_at, "priority": priority, "reason": reason,
                      "_sort": (captured_at is not None, priority, not bare, ppm is None, ppm or 0.0),
                      "_seen": str(l.get("first_seen") or "")})
    # An address the extension cannot open (the click-tracking link of an alert e-mail, a path that is not an ad page)
    # is not "to open": neither the popup nor the autopilot would ever load it. It is told apart, with the reason.
    kept = []
    for it in items:
        if openable(it["source"], it["url"]):
            kept.append(it)
            continue
        try:
            host = urlsplit(it["url"]).hostname or "?"
        except ValueError:
            host = "?"
        problems.append({k: it.get(k) for k in ("key", "source", "title", "city", "price", "url")}
                        | {"failures": 0, "last_capture_at": "", "kind": "unopenable", "priority": it["priority"],
                           "reason": _say(UNOPENABLE_REASON, lang).format(host=host, site=capture_config.get().labels.get(it["source"], it["source"]))})
    items = kept
    items.sort(key=lambda it: str(it["key"]))
    items.sort(key=lambda it: it["_seen"], reverse=True)     # newer first; the sorts are stable
    items.sort(key=lambda it: it.get("_since", ""))          # to verify: the oldest absence first
    items.sort(key=lambda it: it["_sort"])
    for it in items:
        del it["_sort"], it["_seen"]
        it.pop("_since", None)
    problems.sort(key=lambda p: (p["last_capture_at"], str(p["key"])), reverse=True)
    return items, problems


def todo(db_path: Path | None = None, site: str | None = None) -> list[dict]:
    """The listings still to complete, in opening order (see `todo_state`)."""
    return todo_state(db_path, site)[0]


# ---- reception ---------------------------------------------------------------------------------------------------
async def _raw(request: Request, limit: int, what: str) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"{what} trop volumineuse")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, f"{what} trop volumineuse")
    return bytes(buf)


async def _body(request: Request) -> bytes:
    data = await _raw(request, MAX_BYTES, "capture")
    encoding = request.headers.get("content-encoding", "").strip().lower()
    if encoding == "gzip":
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = d.decompress(data, MAX_BYTES + 1)
            if len(data) > MAX_BYTES or d.unconsumed_tail:
                raise HTTPException(413, "capture trop volumineuse une fois décompressée")
        except zlib.error:
            raise HTTPException(400, "gzip illisible") from None
    elif encoding not in ("", "identity"):
        raise HTTPException(415, f"encodage non pris en charge: {encoding}")
    return data


def store(payload: dict, login: str | None = None, db_path: Path | None = None, root: Path | None = None,
          now: datetime | None = None, member_id: str | None = None, token_id: str | None = None) -> dict:
    """Validates one capture and stores it (file + row). Raises HTTPException(422) when it is not one of ours."""
    if not isinstance(payload, dict):
        raise HTTPException(422, "objet JSON attendu")
    url = payload.get("url")
    if not isinstance(url, str) or not url or len(url) > 4000:
        raise HTTPException(422, "url manquante")
    site = site_of(url)
    if site is None:
        raise HTTPException(422, f"page hors des sites acceptés ({', '.join(sorted(SITES.values()))}, en https)")
    if is_private_path(url):
        raise HTTPException(422, "page de compte ou de messagerie : refusée")
    page_type = payload.get("page_type")
    if page_type not in PAGE_TYPES:
        raise HTTPException(422, "page_type attendu : ad ou search")
    ext_id = external_id(site, url) if page_type == "ad" else None
    profile = member_id                     # the sender (never the `profile` the extension writes in the body)
    content_hash = payload.get("content_hash") if isinstance(payload.get("content_hash"), str) else None
    content_hash = content_hash[:64] if content_hash else None
    seq = payload.get("seq")
    seq = seq if isinstance(seq, int) and not isinstance(seq, bool) and 0 <= seq <= 99 else 0
    supersedes = payload.get("supersedes")
    supersedes = supersedes if isinstance(supersedes, str) and CAPTURE_ID.fullmatch(supersedes) else None
    now = now or _now()
    received_at = _iso(now)
    known = page_type == "ad" and any(_matches(l, site, ext_id, url) for l in site_listings())

    root = root or captures_dir()
    conn = connect(db_path)
    try:
        if content_hash:
            dup = conn.execute(
                "SELECT id, known FROM captures WHERE url=? AND content_hash=? AND received_at>=? ORDER BY received_at DESC LIMIT 1",
                (url, content_hash, _iso(now - timedelta(seconds=DEDUP_SECONDS)))).fetchone()
            if dup:
                return {"ok": True, "id": dup["id"], "known": bool(dup["known"]), "duplicate": True}
        cid = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
        rel = Path(site) / now.strftime("%Y-%m-%d") / f"{cid}.json"
        doc = {"id": cid, "received_at": received_at, "site": site, "page_type": page_type, "url": url,
               "external_id": ext_id, "profile": profile, "member_id": member_id, "token_id": token_id, "login": login,
               "known": known, "seq": seq,
               "supersedes": supersedes, "capture": payload}
        # A page text cut in the middle of an emoji leaves a lone surrogate, which UTF-8 cannot encode:
        # replace it instead of refusing the whole capture.
        data = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="replace")
        for d in (root, root / site, (root / rel).parent):
            _private_dir(d)
        _write_private(root / rel, data)
        try:
            with conn:
                if supersedes:                               # only a capture of the same page can be replaced
                    old = conn.execute("SELECT id FROM captures WHERE id=? AND site=? AND url=?", (supersedes, site, url)).fetchone()
                    supersedes = old["id"] if old else None
                conn.execute(
                    "INSERT INTO captures(id, site, page_type, url, external_id, profile, received_at, bytes, processed_at,"
                    " content_hash, known, path, seq, supersedes, extension_version, member_id, token_id)"
                    " VALUES (?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,?)",
                    (cid, site, page_type, url, ext_id, profile, received_at, len(data), content_hash, int(known), str(rel), seq, supersedes,
                     _version_in(payload.get("extension_version")), member_id, token_id))
                if supersedes:                               # the older versions stay on disk; the row says which one counts
                    conn.execute("UPDATE captures SET superseded_by=? WHERE id=? OR (superseded_by=? AND id<>?)",
                                 (cid, supersedes, supersedes, cid))
        except sqlite3.Error:
            (root / rel).unlink(missing_ok=True)                  # no row, no file: the two always go together
            raise
        return {"ok": True, "id": cid, "known": known, "duplicate": False}
    finally:
        conn.close()


def _version_in(value) -> str | None:
    return value[:20] if isinstance(value, str) and re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){0,3}[A-Za-z0-9.-]{0,10}", value) else None


def _version(value) -> tuple:
    """"0.4.0" -> (0, 4, 0), for comparisons; () when unreadable."""
    m = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", value or "")
    return tuple(int(x or 0) for x in m.groups()) if m else ()


def _sender(request: Request, payload=None) -> dict:
    """Who sends (§3.7): {"login", "member_id", "token_id"}, from the actor only. A token: its member, the body's
    `profile` ignored. A session: its member; a `profile` naming another member is refused (403). The basic access of
    the transition: the member of its login ([auth.legacy_basic] logins), else the body's `profile` when it is an
    active member, else nobody."""
    actor = auth.current_actor(request)
    claimed = payload.get("profile") if isinstance(payload, dict) and isinstance(payload.get("profile"), str) else None
    member = actor.member_id
    if actor.kind == "legacy" and member is None and claimed:
        member = claimed if claimed in userdb.member_ids(adapter.dash_db_path()) else None
    elif actor.via == "session" and claimed and claimed != member and claimed in userdb.all_member_ids(adapter.dash_db_path()):
        raise auth.AuthError(403, {"detail": "profile_mismatch"})
    return {"login": actor.login, "member_id": member, "token_id": actor.token_id}


@router.post("/api/capture")
async def post_capture(request: Request):
    """One page captured by the extension. Body: JSON (optionally `Content-Encoding: gzip`), at most 3 MB before and
    after decompression. Answer: {ok, id, known, duplicate}; `known`: the ad is already a listing of Affût."""
    data = await _body(request)
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "JSON illisible") from None
    who = _sender(request, payload)
    return await run_in_threadpool(lambda: store(payload, who["login"], member_id=who["member_id"], token_id=who["token_id"]))


# ---- events --------------------------------------------------------------------------------------------------------
# Small diagnostics of the extension, e.g. why its autopilot stopped on a site (rule that fired, page title, text
# length, frames' hosts and sizes, HTTP status, path). One JSON line each in <captures dir>/events.jsonl (0600).
EVENT_MAX_BYTES = 8192                      # of the JSON, gzipped or not
EVENTS_MAX_FILE = 2_000_000                 # beyond: the file becomes events.jsonl.1 and a new one starts
EVENT_KIND = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
_event_lock = threading.Lock()


def events_file(root: Path | None = None) -> Path:
    return Path(root or captures_dir()) / "events.jsonl"


def store_event(event: dict, login: str | None = None, root: Path | None = None, member_id: str | None = None) -> dict:
    if not isinstance(event, dict):
        raise HTTPException(422, "objet JSON attendu")
    site, kind = event.get("site"), event.get("kind")
    if site not in SITES:
        raise HTTPException(422, f"site attendu : {', '.join(sorted(SITES))}")
    if not isinstance(kind, str) or not EVENT_KIND.fullmatch(kind):
        raise HTTPException(422, "kind attendu : mot court en minuscules")
    path = events_file(root)
    line = json.dumps({"received_at": _iso(_now()), "login": login, "member_id": member_id, "site": site, "kind": kind, "event": event},
                      ensure_ascii=False, separators=(",", ":")) + "\n"
    with _event_lock:
        _private_dir(path.parent)
        if path.exists() and path.stat().st_size > EVENTS_MAX_FILE:
            os.replace(path, path.with_suffix(".jsonl.1"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8", errors="replace"))
        finally:
            os.close(fd)
    if kind == "autopilot-consent":
        store_consent(event, login, member_id)
    return {"ok": True}


def store_consent(event: dict, login: str | None = None, member_id: str | None = None, db_path: Path | None = None) -> None:
    """Keeps an `autopilot-consent` event (author, site, version of the wording, date) in capture_consents: unlike
    events.jsonl, which rotates, these rows are never dropped. The owner reads them with GET api/capture/consents."""
    version = event.get("text_version")
    version = version if isinstance(version, int) and not isinstance(version, bool) and 0 <= version < 10**6 else None
    at = event.get("at") if isinstance(event.get("at"), str) else None
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO capture_consents(member_id, login, site, on_, text_version, text, at, received_at,"
                         " extension_version) VALUES (?,?,?,?,?,?,?,?,?)",
                         (member_id, login, event["site"], 1 if event.get("on") is True else 0, version,
                          _text_in(event.get("text"), 2000), at[:40] if at else None, _iso(_now()),
                          _version_in(event.get("extension_version"))))
    finally:
        conn.close()


CONSENTS_SHOWN = 500


def consents_state(db_path: Path | None = None) -> dict:
    """{"current": [the last declaration of each (member, site)], "history": [the latest CONSENTS_SHOWN, newest
    first]}. Each: {member_id, member_name, login, site, on, text_version, text, at, received_at, extension_version}."""
    conn = connect(db_path)
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM capture_consents ORDER BY id DESC LIMIT ?", (CONSENTS_SHOWN,))]
        last = [dict(r) for r in conn.execute(
            "SELECT * FROM capture_consents WHERE id IN (SELECT MAX(id) FROM capture_consents"
            " GROUP BY COALESCE(member_id, ''), COALESCE(login, ''), site) ORDER BY site, member_id")]
    finally:
        conn.close()
    names = {m["id"]: m["display_name"] for m in userdb.get_members(adapter.dash_db_path() if db_path is None else db_path)}

    def shape(r):
        return {"member_id": r["member_id"], "member_name": names.get(r["member_id"]), "login": r["login"],
                "site": r["site"], "on": bool(r["on_"]), "text_version": r["text_version"], "text": r["text"],
                "at": r["at"], "received_at": r["received_at"], "extension_version": r["extension_version"]}
    return {"current": [shape(r) for r in last], "history": [shape(r) for r in rows]}


@router.post("/api/capture/event")
async def post_event(request: Request):
    """One diagnostic event of the extension. Body: JSON object {site, kind, ...} of at most 8 kB (optionally
    `Content-Encoding: gzip`, 8 kB once decompressed too). Appended to events.jsonl with the time of reception."""
    event = await _small_json(request, EVENT_MAX_BYTES, "événement")
    who = _sender(request, event)
    return await run_in_threadpool(lambda: store_event(event, who["login"], member_id=who["member_id"]))


# What the extension's autopilot last told about itself, per site (events `autopilot-start` / `autopilot-resume` /
# `autopilot-stop`, extension 0.5.3+; older ones only told the challenge stops): for GET api/capture/status.
AUTOPILOT_KEYS = ("reason", "at", "day", "extension_version", "today", "run_cap", "day_cap", "interval_s", "criteria", "queue_left",
                  "todo_loaded", "pages_run", "pages_done", "walk", "page_kind", "resume_at", "first_kind", "continued", "refused_start")
_autopilot_cache: dict = {"stamp": None, "state": None}


def _event_lines(root: Path | None = None):
    """The stored events, oldest first (the rotated file, then the current one). Unreadable lines are skipped."""
    path = events_file(root)
    for f in (path.with_suffix(".jsonl.1"), path):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and isinstance(e.get("event"), dict):
                        yield e
        except OSError:
            continue


def autopilot_state(root: Path | None = None, now: datetime | None = None) -> dict:
    """{site: {last_start, last_stop, last_refused, pages_today, pages_today_at}} for every configured site.
    last_start / last_stop / last_refused: {kind, received_at, reason, at, + the event's small context (counters,
    caps, queue left, walk)} or None; `last_refused`: a start that was refused (blocked, day cap...). `pages_today`:
    the day's page count of the site's latest event when that event is of today (the extension's own local day, as
    it wrote it in `day`), else 0 — it is as fresh as that event (`pages_today_at`)."""
    path = events_file(root)
    stamp = tuple((f.stat().st_mtime_ns, f.stat().st_size) if f.exists() else None for f in (path.with_suffix(".jsonl.1"), path))
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    if _autopilot_cache["stamp"] == (str(path), stamp, today):
        return _autopilot_cache["state"]
    out = {site: {"last_start": None, "last_stop": None, "last_refused": None, "pages_today": 0, "pages_today_at": None} for site in SITES}
    for e in _event_lines(root):
        site, kind, ev = e.get("site"), e.get("kind"), e["event"]
        if site not in out or kind not in ("autopilot-start", "autopilot-resume", "autopilot-stop"):
            continue
        rec = {"kind": kind, "received_at": e.get("received_at")} | {k: ev[k] for k in AUTOPILOT_KEYS if k in ev}
        if kind == "autopilot-stop" and isinstance(ev.get("diag"), dict):
            rec["rule"] = ev["diag"].get("rule")
        slot = "last_start" if kind != "autopilot-stop" else "last_refused" if ev.get("refused_start") else "last_stop"
        out[site][slot] = rec
        if isinstance(ev.get("today"), int) and not isinstance(ev.get("today"), bool) and isinstance(ev.get("day"), str):
            out[site]["pages_today"] = ev["today"] if ev["day"] == today else 0
            out[site]["pages_today_at"] = e.get("received_at")
    _autopilot_cache.update(stamp=(str(path), stamp, today), state=out)
    return out


async def _small_json(request: Request, limit: int, what: str):
    """The JSON of a small body (optionally gzipped), at most `limit` bytes before and after decompression."""
    data = await _raw(request, limit, what)
    encoding = request.headers.get("content-encoding", "").strip().lower()
    if encoding == "gzip":
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = d.decompress(data, limit + 1)
            if len(data) > limit or d.unconsumed_tail:
                raise HTTPException(413, f"{what} trop volumineux")
        except zlib.error:
            raise HTTPException(400, "gzip illisible") from None
    elif encoding not in ("", "identity"):
        raise HTTPException(415, f"encodage non pris en charge: {encoding}")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "JSON illisible") from None


# ---- walks ---------------------------------------------------------------------------------------------------------
# When the extension's autopilot loads the pages of one search from page 1 to its end, absence becomes meaningful:
# an ad known from that search and not listed by any page is no longer in it. The extension sends one summary per
# walk; this module only checks and stores it (table `capture_walks`). The backend (app/appart/captures.py) reads the
# COMPLETE walks and runs the listing lifecycle; an incomplete walk changes nothing.
WALK_MAX_BYTES = 1_000_000
WALK_MAX_PAGES = 500
WALK_MAX_ADS_PER_PAGE = 200
WALK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{5,39}$")
AD_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
WALKS_SHOWN = 10                            # last walks per site in GET api/capture/walks


def _iso_in(value, what: str) -> str:
    """A time stamp sent by the browser, checked and rewritten as UTC `YYYY-MM-DDTHH:MM:SSZ`."""
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        raise HTTPException(422, f"{what} : date ISO attendue")
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"{what} : date ISO attendue") from None
    return _iso((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc))


def _int_in(value, lo: int, hi: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise HTTPException(422, f"{what} : entier de {lo} à {hi} attendu")
    return value


WALK_RESUME_SECONDS = 3600                  # = WALK.resumeMs of the extension: a walk cut by a challenge may go on this long after
WALK_GAP_SECONDS = WALK_RESUME_SECONDS + 600    # ... so two consecutive pages are never further apart than that (load time included)
WALK_MAX_RESUMES = 20


def _resumes_in(value) -> list[dict]:
    """The pauses of a resumed walk, as sent by the extension: [{page, stopped_at, resumed_at, reason}], checked."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > WALK_MAX_RESUMES or not all(isinstance(r, dict) for r in value):
        raise HTTPException(422, f"resumes attendu : liste d'au plus {WALK_MAX_RESUMES} reprises")
    out = []
    for r in value:
        reason = r.get("reason") if isinstance(r.get("reason"), str) and re.fullmatch(r"[a-z0-9:-]{1,40}", r["reason"]) else "challenge"
        out.append({"page": _int_in(r.get("page"), 1, 10000, "resumes : page"), "stopped_at": _iso_in(r.get("stopped_at"), "resumes : stopped_at"),
                    "resumed_at": _iso_in(r.get("resumed_at"), "resumes : resumed_at"), "reason": reason})
    return out


def _seconds(a: str, b: str) -> float:
    return (datetime.fromisoformat(b.replace("Z", "+00:00")) - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()


def _walk_problem(cfg, site, scroll, first_page, end, pages, held, ads_seen) -> str | None:
    """Why a walk claimed complete is not (None: it is). `held`: {capture id: reception} of its pages' captures."""
    if not cfg.can_complete.get(site, False):            # rules of that site not validated yet (`walk.can_complete`)
        return "règles du site non validées"
    if scroll != (cfg.modes.get(site) == "scroll"):
        return "mode de parcours inattendu pour ce site"
    if scroll and len(pages) != 1:
        return "parcours par défilement : une seule vue attendue"
    if first_page != 1:
        return "ne commence pas à la page 1"
    if end != "end":
        return "interrompu"
    if not pages or [p["page"] for p in pages] != list(range(1, len(pages) + 1)):
        return "pages non consécutives depuis la page 1"
    if any(p["capture_id"] not in held for p in pages):
        return "une page sans capture reçue par ce serveur"
    if not ads_seen:
        return "aucune annonce"
    at = [held[p["capture_id"]] for p in pages]
    # (a page seen by hand just before the walk is the same capture, received up to DEDUP_SECONDS earlier)
    if any(_seconds(a, b) < -DEDUP_SECONDS for a, b in zip(at, at[1:])):
        return "pages capturées dans le désordre"
    if any(_seconds(a, b) > WALK_GAP_SECONDS for a, b in zip(at, at[1:])):
        return "plus d'une heure entre deux pages"
    return None


def reevaluate_walk(walk_id: str, db_path: Path | None = None) -> dict:
    """A stored walk that the EXTENSION itself reported incomplete for the only reason that the site's rules were not
    validated then (`why` = "unvalidated", or this server's "règles du site non validées"), checked again with the
    configuration now in force: when every other condition of a complete walk holds, it becomes complete (and
    `why` says it was re-evaluated). Nothing else about a walk is ever changed after the fact. To run by hand once
    a site's rules were validated on that very walk:
        cd web && uv run python -c "from dash import capture; print(capture.reevaluate_walk('<id>'))"
    """
    conn = connect(db_path)
    try:
        w = conn.execute("SELECT * FROM capture_walks WHERE id=?", (walk_id,)).fetchone()
        if w is None:
            return {"ok": False, "why": "parcours inconnu"}
        if w["complete"]:
            return {"ok": True, "complete": True, "changed": False}
        if w["why"] not in ("unvalidated", "serveur : règles du site non validées"):
            return {"ok": True, "complete": False, "changed": False, "why": w["why"]}
        cfg, site, pages = capture_config.get(), w["site"], json.loads(w["pages"])
        scroll = w["mode"] == "scroll"
        ids = [p["capture_id"] for p in pages if p.get("capture_id")]
        held = {r["id"]: r["received_at"] for r in conn.execute(
            f"SELECT id, received_at FROM captures WHERE site=? AND page_type='search' AND id IN ({','.join('?' * len(ids))})"
            + (" AND superseded_by IS NULL" if scroll else ""), [site] + ids)} if ids else {}
        problem = _walk_problem(cfg, site, scroll, w["first_page"], w["ended_by"], pages, held, {a for p in pages for a in p["ads"]})
        if problem:
            return {"ok": True, "complete": False, "changed": False, "why": "serveur : " + problem}
        with conn:
            conn.execute("UPDATE capture_walks SET complete=1, why=NULL WHERE id=?", (walk_id,))
        return {"ok": True, "complete": True, "changed": True}
    finally:
        conn.close()


def store_walk(walk: dict, login: str | None = None, db_path: Path | None = None, now: datetime | None = None,
               member_id: str | None = None) -> dict:
    """Validates the summary of one walk and stores it.

    `complete` is stored as 1 only when the extension claims it AND: the walk started at page 1, its pages are numbered
    1..n without a gap, each names a capture this server holds (same site, a search page), those captures were
    received in page order (within DEDUP_SECONDS: a page seen by hand just before is the same capture) and never
    more than WALK_GAP_SECONDS apart, it ended because the site had nothing more
    (`end` = "end") and it listed at least one ad. Otherwise 0, with `why`.

    RESUMED WALKS. A walk cut by a verification of the site (challenge) is first reported incomplete (`end` =
    "challenge"), then goes on from the refused page under the same id when the owner unblocks it within the hour;
    its later summary REPLACES the stored one (more pages, `resumes` = the pauses). The same rule then decides: every
    page 1..n captured in order, no pause over the limit, natural end -> complete. A complete walk is never replaced;
    the same summary again changes nothing."""
    if not isinstance(walk, dict):
        raise HTTPException(422, "objet JSON attendu")
    wid, site, sig, url = walk.get("id"), walk.get("site"), walk.get("signature"), walk.get("url")
    if not isinstance(wid, str) or not WALK_ID.fullmatch(wid):
        raise HTTPException(422, "id du parcours invalide")
    if site not in SITES:
        raise HTTPException(422, f"site attendu : {', '.join(sorted(SITES))}")
    if not isinstance(sig, str) or not 3 <= len(sig) <= 2000 or not sig.startswith(site + " /") or "\n" in sig:
        raise HTTPException(422, "signature de recherche invalide")
    if not isinstance(url, str) or len(url) > 4000 or site_of(url) != site or is_private_path(url) or external_id(site, url):
        raise HTTPException(422, "url de la recherche invalide")
    started, ended = _iso_in(walk.get("started_at"), "started_at"), _iso_in(walk.get("ended_at"), "ended_at")
    first_page = _int_in(walk.get("first_page"), 1, 10000, "first_page")
    end = walk.get("end")
    if not isinstance(end, str) or not re.fullmatch(r"[a-z0-9:-]{1,40}", end):
        raise HTTPException(422, "end attendu : mot court")
    total = walk.get("site_total")
    total = total if isinstance(total, int) and not isinstance(total, bool) and 0 <= total <= 10_000_000 else None
    raw_pages = walk.get("pages")
    if not isinstance(raw_pages, list) or len(raw_pages) > WALK_MAX_PAGES:
        raise HTTPException(422, f"pages attendu : liste d'au plus {WALK_MAX_PAGES} pages")
    pages, ads_seen = [], set()
    for p in raw_pages:
        if not isinstance(p, dict):
            raise HTTPException(422, "pages : objets {page, capture_id, ads} attendus")
        cid, ads = p.get("capture_id"), p.get("ads")
        if cid is not None and not (isinstance(cid, str) and CAPTURE_ID.fullmatch(cid)):
            raise HTTPException(422, "pages : capture_id invalide")
        if not isinstance(ads, list) or len(ads) > WALK_MAX_ADS_PER_PAGE or not all(isinstance(a, str) and AD_ID.fullmatch(a) for a in ads):
            raise HTTPException(422, f"pages : ads attendu, au plus {WALK_MAX_ADS_PER_PAGE} identifiants d'annonce")
        pages.append({"page": _int_in(p.get("page"), 1, 10000, "page"), "capture_id": cid, "ads": ads})
        ads_seen.update(ads)
    why = walk.get("why") if isinstance(walk.get("why"), str) else None
    why = why[:60] if why else None
    mode = walk.get("mode")
    if mode not in (None, "param", "scroll"):
        raise HTTPException(422, "mode attendu : param ou scroll")
    cfg = capture_config.get()
    scroll = (mode or cfg.modes.get(site)) == "scroll"
    mode = "scroll" if scroll else None
    resumes = _resumes_in(walk.get("resumes"))
    now = now or _now()
    conn = connect(db_path)
    try:
        old = conn.execute("SELECT complete, why, site, signature, n_pages, ended_by FROM capture_walks WHERE id=?", (wid,)).fetchone()
        # the same walk again: only a walk that was cut and went on (more pages, or the same pages and now its end) replaces its row
        grown = old is not None and not old["complete"] and old["site"] == site and old["signature"] == sig and (
            len(pages) > old["n_pages"] or (len(pages) == old["n_pages"] and end != old["ended_by"]))
        if old is not None and not grown:
            return {"ok": True, "id": wid, "complete": bool(old["complete"]), "why": old["why"], "duplicate": True}
        ids = [p["capture_id"] for p in pages if p["capture_id"]]
        held = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            held.update({r["id"]: r["received_at"] for r in conn.execute(
                f"SELECT id, received_at FROM captures WHERE site=? AND page_type='search' AND id IN ({','.join('?' * len(chunk))})"
                + (" AND superseded_by IS NULL" if scroll else ""),       # scroll: only the LAST cumulative capture of the page view counts
                [site] + chunk)})
        complete = walk.get("complete") is True
        if complete:                                         # the extension's claim, checked against what is stored here
            problem = _walk_problem(cfg, site, scroll, first_page, end, pages, held, ads_seen)
            if problem:
                complete, why = False, "serveur : " + problem
        elif not why:
            why = "incomplet"
        times = sorted(held[i] for i in ids if i in held)
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO capture_walks(id, site, signature, url, started_at, ended_at, received_at, first_page, n_pages, n_ads,"
                " site_total, ended_by, complete, why, first_capture_at, last_capture_at, login, extension_version, pages, resumes, mode,"
                " member_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (wid, site, sig, url, started, ended, _iso(now), first_page, len(pages), len(ads_seen), total, end, int(complete),
                 None if complete else why, times[0] if times else None, times[-1] if times else None, login,
                 str(walk.get("extension_version") or "")[:20] or None, json.dumps(pages, separators=(",", ":")),
                 json.dumps(resumes, separators=(",", ":")) if resumes else None, mode, member_id))
        return {"ok": True, "id": wid, "complete": complete, "why": None if complete else why, "duplicate": False, "replaced": old is not None}
    finally:
        conn.close()


@router.post("/api/capture/walk")
async def post_walk(request: Request):
    """The summary of one search walk of the extension's autopilot. Body (JSON, optionally gzipped, at most 1 MB):
    {id, site, signature, url, started_at, ended_at, first_page, end, complete, why, site_total, pages: [{page,
    capture_id, ads: [...]}], resumes: [{page, stopped_at, resumed_at, reason}]}. Answer {ok, id, complete, why, duplicate,
    replaced}: `complete` as this server stores it; `replaced`: this summary took the place of an earlier, incomplete
    one of the same walk (a walk resumed after a challenge)."""
    walk = await _small_json(request, WALK_MAX_BYTES, "parcours")
    who = _sender(request, walk)
    return await run_in_threadpool(lambda: store_walk(walk, who["login"], member_id=who["member_id"]))


def walks_state(db_path: Path | None = None, site: str | None = None, limit: int = WALKS_SHOWN) -> dict:
    """{"sites": {site: {"counts": {total, complete}, "last", "last_complete", "walks": [newest first]}}, "gone":
    {total, gone, unknown, last_received_at}}; a walk here is its row without the page lists."""
    cols = ("id, site, signature, url, started_at, ended_at, received_at, first_page, n_pages, n_ads, site_total,"
            " ended_by AS end, complete, why, first_capture_at, last_capture_at, extension_version, resumes, mode")
    conn = connect(db_path)
    try:
        sites = {}
        for name in (site,) if site else sorted(SITES):
            walks = [dict(r) for r in conn.execute(
                f"SELECT {cols} FROM capture_walks WHERE site=? ORDER BY received_at DESC, id DESC LIMIT ?", (name, limit))]
            last_ok = conn.execute(f"SELECT {cols} FROM capture_walks WHERE site=? AND complete=1 ORDER BY received_at DESC, id DESC LIMIT 1",
                                   (name,)).fetchone()
            total, n_ok = conn.execute("SELECT COUNT(*), COALESCE(SUM(complete), 0) FROM capture_walks WHERE site=?", (name,)).fetchone()
            last_ok = dict(last_ok) if last_ok else None
            for w in walks + ([last_ok] if last_ok else []):
                w["complete"] = bool(w["complete"])
                if not isinstance(w.get("resumes"), int):        # (last_ok may be one of `walks`: converted once)
                    w["resumes"] = len(json.loads(w["resumes"])) if w.get("resumes") else 0
            sites[name] = {"counts": {"total": total, "complete": n_ok}, "last": walks[0] if walks else None,
                           "last_complete": last_ok, "walks": walks}
        g = conn.execute("SELECT COUNT(*), COALESCE(SUM(state='gone'), 0), COALESCE(SUM(state='unknown'), 0), MAX(received_at) FROM capture_gone"
                         + (" WHERE site=?" if site else ""), (site,) if site else ()).fetchone()
        return {"sites": sites, "gone": {"total": g[0], "gone": g[1], "unknown": g[2], "last_received_at": g[3]},
                "start": {name: walk_start(name, conn, s["last_complete"]) for name, s in sites.items()}}
    finally:
        conn.close()


# ---- which search to walk -------------------------------------------------------------------------------------------
# The extension's autopilot walks ONE search per site from its page 1. Which one must not depend on what a browser
# remembers (a reinstalled extension, a new profile: nothing would ever be walked again). The server says it:
#   1. the search the owner pinned from the popup (table capture_walk_start), else
#   2. the site's `autopilot.start_search` of the capture configuration (the owner's declared search), else
#   3. the search of the last COMPLETE walk of the site (capture_walks.url).
# `due`: no complete walk yet, or the last one is older than `walk.due_hours` of the configuration (20 h by default).
def walk_start(site: str, conn: sqlite3.Connection, last_complete: dict | None = None, now: datetime | None = None) -> dict:
    cfg = capture_config.get()
    pinned = conn.execute("SELECT url, set_at FROM capture_walk_start WHERE site=?", (site,)).fetchone()
    url, origin = None, None
    # (a search DECLARED by the owner — pinned, or written in the configuration — comes before the last walked one)
    for cand, name in ((pinned["url"] if pinned else None, "pinned"), (cfg.start_search.get(site), "config"),
                       (last_complete["url"] if last_complete else None, "last-complete")):
        if cand and is_search_url(site, cand):
            url, origin = cand, name
            break
    at = last_complete["received_at"] if last_complete else None
    hours = cfg.due_hours.get(site, 20.0)
    due = at is None or _seconds(at, _iso(now or _now())) >= hours * 3600
    return {"start_url": url, "origin": origin, "pinned_at": pinned["set_at"] if pinned and origin == "pinned" else None,
            "last_complete_at": at, "last_complete_pages": last_complete["n_pages"] if last_complete else None,
            "last_complete_ads": last_complete["n_ads"] if last_complete else None, "due": due, "due_hours": hours}


def is_search_url(site: str, url) -> bool:
    """An https address of a search page of that site, by the configuration's rules (not private, not an ad)."""
    if not isinstance(url, str) or not 10 <= len(url) <= 2000 or site_of(url) != site or is_private_path(url) or external_id(site, url):
        return False
    path = urlsplit(url).path
    return any(rx.search(path) for rx in capture_config.get().search_paths.get(site, ()))


@router.post("/api/capture/walk-start")
async def post_walk_start(request: Request):
    """The owner pins the search to walk for a site (popup: "Utiliser la recherche de cet onglet"). Body {site, url};
    {site, url: null} removes the pin. Answer {ok, start: the site's walk-start object}."""
    body = await _small_json(request, 8192, "recherche")
    site, url = (body.get("site"), body.get("url")) if isinstance(body, dict) else (None, None)
    if site not in SITES:
        raise HTTPException(422, f"site attendu : {' ou '.join(sorted(SITES))}")
    if url is not None and not is_search_url(site, url):
        raise HTTPException(422, "url attendue : une page de recherche de ce site")
    who = _sender(request, body)

    def work():
        conn = connect()
        try:
            with conn:
                if url is None:
                    conn.execute("DELETE FROM capture_walk_start WHERE site=?", (site,))
                else:
                    conn.execute("INSERT OR REPLACE INTO capture_walk_start(site, url, set_at, login, member_id) VALUES (?,?,?,?,?)",
                                 (site, url, _iso(_now()), who["login"], who["member_id"]))
        finally:
            conn.close()
        return {"ok": True, "start": walks_state(site=site, limit=1)["start"][site]}
    return await run_in_threadpool(work)


@router.get("/api/capture/walks")
def get_walks(site: str | None = None, limit: int = WALKS_SHOWN):
    """The last walks per site (complete or not, newest first, at most `limit` = 1..50) with their counts, and the
    number of `gone` events: for the extension's popup and the dashboard. `?site=leboncoin|seloger`."""
    if site is not None and site not in SITES:
        raise HTTPException(422, f"site attendu : {' ou '.join(sorted(SITES))}")
    if not 1 <= limit <= 50:
        raise HTTPException(422, "limit attendu : entier de 1 à 50")
    return walks_state(site=site, limit=limit)


# ---- ad pages that are gone ------------------------------------------------------------------------------------------
# The extension tells when an ad address answered 404 / 410 or showed the site's "no longer online" page (state
# `gone`), or when it could not tell (`unknown`: wording found far down the page, or the site showed another page).
# Stored in `capture_gone`; the backend turns a `gone` into a removed listing, an `unknown` into nothing.
GONE_MAX_BYTES = 16384                      # the verdict, plus the small capture of the page (2 000 characters of text)
GONE_PAGE_TEXT = 2000
GONE_PAGE_TITLE = 200
GONE_EVIDENCE = {"gone": ("http-404", "http-410", "title", "text-start"), "unknown": ("text", "redirect", "unknown")}
GONE_DEDUP_SECONDS = 24 * 3600              # the same verdict about the same ad again: not stored twice
GONE_UNKNOWN_RETRY_DAYS = 7                 # an ad the extension could not verify is proposed again after this long
GONE_REDIRECT_RETRY_SECONDS = 12 * 3600     # ... but an ad whose address REDIRECTED is asked again after 12 h: a second
                                            # redirect then confirms the removal (app/appart/captures.py)


def _text_in(value, limit: int) -> str | None:
    return re.sub(r"\s+", " ", value).strip()[:limit] or None if isinstance(value, str) else None


def store_gone(event: dict, login: str | None = None, db_path: Path | None = None, now: datetime | None = None,
               member_id: str | None = None) -> dict:
    if not isinstance(event, dict):
        raise HTTPException(422, "objet JSON attendu")
    site, ext_id, path, state, evidence = (event.get(k) for k in ("site", "external_id", "path", "state", "evidence"))
    if site not in SITES:
        raise HTTPException(422, f"site attendu : {', '.join(sorted(SITES))}")
    if not isinstance(ext_id, str) or not PHOTO_ID.fullmatch(ext_id):
        raise HTTPException(422, "external_id invalide")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 300 or "?" in path or "#" in path \
            or external_id(site, "https://x" + path) != ext_id or is_private_path("https://x" + path):
        raise HTTPException(422, "path attendu : le chemin de la page de cette annonce")
    if state not in GONE_EVIDENCE:
        raise HTTPException(422, "state attendu : gone ou unknown")
    if evidence not in GONE_EVIDENCE[state]:
        raise HTTPException(422, f"evidence attendu pour {state} : {', '.join(GONE_EVIDENCE[state])}")
    status = event.get("status", 0)
    status = _int_in(0 if status is None else status, 0, 999, "status")
    if evidence.startswith("http-") and status != int(evidence[5:]):
        raise HTTPException(422, "status et evidence ne concordent pas")
    at = _iso_in(event.get("at"), "at")
    by = event.get("by") if event.get("by") in ("autopilot", "user") else "user"
    to_path = _text_in(event.get("to"), 300)
    # the small capture of a gone page: its title, the first characters of its visible text (line breaks kept), its status
    page = event.get("page") if state == "gone" and isinstance(event.get("page"), dict) else None
    p_status = p_title = p_text = p_len = None
    if page is not None:
        p_status = page.get("status") if isinstance(page.get("status"), int) and not isinstance(page.get("status"), bool) and 0 <= page["status"] <= 999 else None
        p_title = _text_in(page.get("title"), GONE_PAGE_TITLE)
        if isinstance(page.get("text"), str):
            p_text = re.sub(r"\n{3,}", "\n\n", re.sub(r" ?\n ?", "\n", re.sub(r"[^\S\n]+", " ", page["text"]))).strip()[:GONE_PAGE_TEXT] or None
        n = page.get("text_length")
        p_len = n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 100_000_000 else (len(p_text) if p_text else None)
    has_page = any(v is not None for v in (p_title, p_text))
    now = now or _now()
    conn = connect(db_path)
    try:
        dup = conn.execute("SELECT id, page_title, page_text FROM capture_gone WHERE site=? AND external_id=? AND state=? AND received_at>=?"
                           " AND evidence=? ORDER BY id DESC LIMIT 1",
                           (site, ext_id, state, _iso(now - timedelta(seconds=GONE_REDIRECT_RETRY_SECONDS - 600 if evidence == "redirect" else GONE_DEDUP_SECONDS)),
                            evidence)).fetchone()
        if dup:
            if has_page and dup["page_title"] is None and dup["page_text"] is None:      # the same verdict, now with what the page showed
                with conn:
                    conn.execute("UPDATE capture_gone SET page_status=?, page_title=?, page_text=?, page_text_length=? WHERE id=?",
                                 (p_status, p_title, p_text, p_len, dup["id"]))
            return {"ok": True, "id": dup["id"], "state": state, "duplicate": True}
        with conn:
            gid = conn.execute(
                "INSERT INTO capture_gone(site, external_id, path, state, evidence, status, phrase, title, context, to_path, at,"
                " received_at, by, login, extension_version, page_status, page_title, page_text, page_text_length, to_kind, member_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (site, ext_id, path, state, evidence, status, _text_in(event.get("phrase"), 80), _text_in(event.get("title"), 120),
                 _text_in(event.get("context"), 200) if state == "unknown" else None, to_path.split("?")[0].split("#")[0] if to_path else None,
                 at, _iso(now), by, login, str(event.get("extension_version") or "")[:20] or None,
                 p_status if has_page else None, p_title, p_text, p_len if has_page else None,
                 event.get("to_kind") if evidence == "redirect" and event.get("to_kind") in ("search", "ad", "other") else None,
                 member_id)).lastrowid
        return {"ok": True, "id": gid, "state": state, "duplicate": False}
    finally:
        conn.close()


@router.post("/api/capture/gone")
async def post_gone(request: Request):
    """One ad page found gone by the extension (or that it could not verify). Body (JSON, at most 16 kB): {site,
    external_id, path, state: gone | unknown, evidence, status, phrase, title, context, to, at, by, page: {title, text,
    status, text_length}}. `page` (gone only, extension 0.4.0+): a small capture of what the page showed — its title,
    the first 2 000 characters of its visible text, its HTTP status — stored with the event (`page_*` columns) so that
    the wording of the sites' "removed" pages can be learned. Answer {ok, id, state, duplicate}."""
    event = await _small_json(request, GONE_MAX_BYTES, "événement")
    who = _sender(request, event)
    return await run_in_threadpool(lambda: store_gone(event, who["login"], member_id=who["member_id"]))


# ---- photos --------------------------------------------------------------------------------------------------------
# The extension uploads the listing photos the browser showed (this server never requests the two sites nor their
# image hosts). CONTRACT read by the capture -> listing ingestion (app/SCHEMA.md, "Captured photos"):
#     <captures dir>/photos/<site>/<external_id>/<sha1(original url)[:16]>.jpg      (dirs 0700, files 0600, JPEG)
#     <captures dir>/photos/<site>/<external_id>/index.json
#         [{"url", "file", "order", "kind", "width", "height", "bytes", "received_at"}], gallery photos first, by order
def photos_dir(root: Path | None = None) -> Path:
    return (root or captures_dir()) / "photos"


def photo_file(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".jpg"


def _photo_ref(site, ext_id, url=None) -> tuple[str, str]:
    """Checks what names a photo: the site, the ad id (a safe directory name) and, when given, the original URL."""
    if site not in SITES:
        raise HTTPException(422, f"site attendu : {' ou '.join(sorted(SITES))}")
    if not isinstance(ext_id, str) or not PHOTO_ID.fullmatch(ext_id):
        raise HTTPException(422, "external_id invalide")
    if url is not None:
        if not isinstance(url, str) or not 10 <= len(url) <= 2000 or not re.fullmatch(r"https?://[^\s/]+/\S*", url):
            raise HTTPException(422, "url de la photo invalide")
    return site, ext_id


def photo_index(site: str, ext_id: str, root: Path | None = None) -> list[dict]:
    """The stored photos of one ad, in order ([] when there is none)."""
    try:
        items = json.loads((photos_dir(root) / site / ext_id / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []


REJECTED_DIR = "rejected"        # = appart/photosrc.py: files the backend found foreign to the ad (`appart captures --clean-photos`)


def rejected_files(site: str, ext_id: str, root: Path | None = None) -> set:
    """File names (hash of the original address) the backend moved out of an ad's photos: not stored again."""
    try:
        items = json.loads((photos_dir(root) / site / ext_id / REJECTED_DIR / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {it["file"] for it in items if isinstance(it, dict) and isinstance(it.get("file"), str)} if isinstance(items, list) else set()


def _photo_order(it: dict):
    return (it.get("kind") != "gallery", it.get("order") or 0, it.get("received_at") or "", it.get("file") or "")


def _decode_photo(data: bytes) -> tuple[bytes, int, int]:
    """-> (JPEG bytes, width, height). Raises 422 unless the content really decodes as JPEG, PNG or WebP."""
    try:
        with Image.open(io.BytesIO(data), formats=PHOTO_FORMATS) as im:
            fmt, (w, h) = im.format, im.size
            if w < 1 or h < 1 or w * h > PHOTO_MAX_PIXELS:
                raise HTTPException(422, "dimensions de l'image refusées")
            im.load()                                              # the whole picture, not only its header
            if fmt != "JPEG" or im.mode not in ("RGB", "L"):       # the stored file is always what its name says
                rgb = im.convert("RGBA") if im.mode in ("P", "LA", "PA", "RGBA") else im.convert("RGB")
                if rgb.mode == "RGBA":
                    flat = Image.new("RGB", rgb.size, (255, 255, 255))
                    flat.paste(rgb, mask=rgb.getchannel("A"))
                    rgb = flat
                out = io.BytesIO()
                rgb.save(out, "JPEG", quality=85)
                data = out.getvalue()
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001  Pillow raises many types on a broken or disguised file
        raise HTTPException(422, "ce n'est pas une image JPEG, PNG ou WebP lisible") from None
    return data, w, h


def store_photo(site, ext_id, url, data: bytes, order=0, kind="gallery", root: Path | None = None,
                now: datetime | None = None) -> dict:
    """Validates one photo and stores it (file + line of index.json). The same URL of the same ad again is not stored
    twice; a search thumbnail later seen in the ad's gallery becomes a gallery photo."""
    site, ext_id = _photo_ref(site, ext_id, url)
    if kind not in PHOTO_KINDS:
        raise HTTPException(422, "kind attendu : gallery ou thumb")
    if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= 999:
        raise HTTPException(422, "order attendu : entier de 0 à 999")
    if len(data) > PHOTO_MAX_BYTES:
        raise HTTPException(413, "photo trop volumineuse")
    base = photos_dir(root)
    folder, name = base / site / ext_id, photo_file(url)
    with _photo_lock:
        items = photo_index(site, ext_id, root)
        if name in rejected_files(site, ext_id, root):       # a picture of another ad, already set aside: not taken again
            return {"ok": True, "file": name, "duplicate": True, "rejected": True, "count": len(items)}
        old = next((it for it in items if it.get("file") == name), None)
        if old is not None and (folder / name).is_file():
            if kind == "gallery" and (old.get("kind") != "gallery" or old.get("order") != order):
                old.update(kind="gallery", order=order)
                items.sort(key=_photo_order)
                _write_private(folder / "index.json", json.dumps(items, ensure_ascii=False, indent=1).encode("utf-8"))
            return {"ok": True, "file": name, "duplicate": True, "count": len(items)}
        if old is None and len(items) >= PHOTOS_PER_AD:
            raise HTTPException(409, f"déjà {PHOTOS_PER_AD} photos pour cette annonce")
        jpeg, width, height = _decode_photo(data)
        if len(jpeg) > PHOTO_MAX_BYTES:
            raise HTTPException(413, "photo trop volumineuse")
        for d in (root or captures_dir(), base, base / site, folder):
            _private_dir(d)
        _write_private(folder / name, jpeg)
        items = [it for it in items if it.get("file") != name]
        items.append({"url": url, "file": name, "order": order, "kind": kind, "width": width, "height": height,
                      "bytes": len(jpeg), "received_at": _iso(now or _now())})
        items.sort(key=_photo_order)
        _write_private(folder / "index.json", json.dumps(items, ensure_ascii=False, indent=1).encode("utf-8"))
        return {"ok": True, "file": name, "duplicate": False, "count": len(items)}


def photo_counts(root: Path | None = None) -> dict:
    """{"ads": ads with at least one photo, "files": photos} of what is on disk."""
    ads = files = 0
    base = photos_dir(root)
    for site in SITES:
        try:
            folders = [e.path for e in os.scandir(base / site) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for folder in folders:
            try:
                n = sum(1 for e in os.scandir(folder) if PHOTO_FILE.fullmatch(e.name))
            except OSError:
                continue
            ads, files = ads + (n > 0), files + n
    return {"ads": ads, "files": files}


@router.post("/api/capture/photos/known")
async def post_photos_known(request: Request):
    """Before uploading: which of these photos are already stored. Body {site, items: [{external_id, url}]} (at most
    400). Answer {ok, known: [one boolean per item, same order], counts: {external_id: photos stored for that ad}}."""
    try:
        body = json.loads((await _body(request)).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "JSON illisible") from None
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or len(items) > KNOWN_MAX_ITEMS:
        raise HTTPException(422, f"items attendu : liste d'au plus {KNOWN_MAX_ITEMS} éléments")
    site = body.get("site")
    indexes: dict[str, list[dict]] = {}
    rejected: dict[str, set] = {}
    known = []
    for it in items:
        if not isinstance(it, dict):
            raise HTTPException(422, "items : objets {external_id, url} attendus")
        _, ext_id = _photo_ref(site, it.get("external_id"), it.get("url") or "")
        if ext_id not in indexes:
            indexes[ext_id] = photo_index(site, ext_id)
            rejected[ext_id] = rejected_files(site, ext_id)
        name = photo_file(it["url"])
        known.append(name in rejected[ext_id] or any(x.get("file") == name for x in indexes[ext_id]))
    if not items:
        _photo_ref(site, "000000")
    return {"ok": True, "known": known, "counts": {k: len(v) for k, v in indexes.items()}}


@router.post("/api/capture/photo")
async def post_photo(request: Request, site: str = "", external_id: str = "", url: str = "", order: str = "0",
                     kind: str = "gallery", capture_id: str = ""):
    """One listing photo, fetched and re-encoded by the extension in the owner's browser. Body: the raw image (JPEG,
    PNG or WebP, at most 1.5 MB); metadata in the query: site, external_id, url (the original address: it names the
    file), order (position in the gallery), kind (gallery | thumb), capture_id (the page capture it came with:
    checked, not stored). Answer {ok, file, duplicate, count}. 409 once the ad has 30 photos."""
    if capture_id and not CAPTURE_ID.fullmatch(capture_id):
        raise HTTPException(422, "capture_id invalide")
    if not re.fullmatch(r"\d{1,3}", order):
        raise HTTPException(422, "order attendu : entier de 0 à 999")
    _photo_ref(site, external_id, url)                            # before reading the body
    if kind not in PHOTO_KINDS:
        raise HTTPException(422, "kind attendu : gallery ou thumb")
    data = await _raw(request, PHOTO_MAX_BYTES, "photo")
    return await run_in_threadpool(store_photo, site, external_id, url, data, int(order), kind)


@router.get("/api/capture/photo/{site}/{external_id}/{file}")
def get_photo(site: str, external_id: str, file: str):
    """A stored photo, for the dashboard (relative address: api/capture/photo/<site>/<external_id>/<file>). The file
    never changes once written (its name is a hash of the original address): cached for a year."""
    if site not in SITES or not PHOTO_ID.fullmatch(external_id) or not PHOTO_FILE.fullmatch(file):
        raise HTTPException(404, "photo inconnue")
    path = photos_dir() / site / external_id / file
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "photo inconnue")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


def todo_counts(items: list[dict]) -> tuple[dict, dict]:
    """({priority: n}, {site: {priority: n}}) of the items still to open (no `captured_at`); keys are strings."""
    total: dict = {}
    by_site: dict = {}
    for it in items:
        if it["captured_at"]:
            continue
        p = str(it["priority"])
        total[p] = total.get(p, 0) + 1
        mine = by_site.setdefault(it["source"], {})
        mine[p] = mine.get(p, 0) + 1
    return total, by_site


@router.get("/api/capture/todo")
def get_todo(request: Request, site: str | None = None, limit: int = TODO_MAX, photos: int = 0, criteria: str = "all"):
    """Listings of leboncoin / seloger still to complete (active, ad page never merged by the backend) or to verify
    (`missing`: absent from the last complete walk of their search), in the order to open them, for the extension's
    popup and its autopilot. First of all (`recheck: true`, priority 0): the publications to re-check because another
    publication of the same flat was removed elsewhere. `?site=leboncoin|seloger`, `?limit=` (at most 500). `?photos=1` (extension 0.4.0+): also
    the listings whose photos are to fetch again (`photos: true`, priority 4, last).
    `?criteria=in` (extension 0.5.3+, unless its option "ouvrir aussi les annonces hors critères" is on): without the
    listings out of the owners' criteria (priority 3); `all` (default, older extensions): everything.
    {count, to_open, total, criteria, counts, counts_by_site, unopenable, items: [...], problems: [{key, source, title,
    city, price, url, failures, last_capture_at, reason}]}: `total` before the limit; `counts` ({priority: n}) and
    `counts_by_site` ({site: {priority: n}}) are those of everything still to open, BEFORE `criteria` and the limit —
    so the popup can say "105 hors critères, non ouvertes"; `problems` are left out of `items` (see `todo_state`),
    among them the listings whose address the extension cannot open (`kind: "unopenable"`, counted in `unopenable`).
    The `reason` texts are in the language of the extension (header X-Affut-Lang), else of the request (dash/lang.py)."""
    if site is not None and site not in SITES:
        raise HTTPException(422, f"site attendu : {' ou '.join(sorted(SITES))}")
    if not 1 <= limit <= TODO_MAX:
        raise HTTPException(422, f"limit attendu : entier de 1 à {TODO_MAX}")
    if criteria not in TODO_CRITERIA:
        raise HTTPException(422, f"criteria attendu : {' ou '.join(TODO_CRITERIA)}")
    every, problems = todo_state(site=site, photos=bool(photos), lang=_lang(request))
    counts, by_site = todo_counts(every)
    if criteria == "in":
        every = [it for it in every if it["priority"] != 3]
    items = every[:limit]
    return {"count": len(items), "to_open": sum(1 for it in items if not it["captured_at"]), "total": len(every),
            "criteria": criteria, "counts": counts, "counts_by_site": by_site,
            "unopenable": sum(1 for p in problems if p.get("kind") == "unopenable"),
            "items": items, "problems": problems}


@router.get("/api/capture/status")
def get_status(request: Request):
    """For the extension's "Tester la connexion" and its popup."""
    conn = connect()
    try:
        total, unprocessed, last = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(processed_at IS NULL), 0), MAX(received_at) FROM captures").fetchone()
        by_site = {site: None for site in SITES}        # last capture per site, for the dashboard's freshness card
        by_site.update({s: at for s, at in conn.execute("SELECT site, MAX(received_at) FROM captures GROUP BY site") if s in by_site})
    finally:
        conn.close()
    cfg = capture_config.get()
    actor = auth.current_actor(request)
    member = None
    if actor.member_id:
        row = next((m for m in userdb.get_members(adapter.dash_db_path()) if m["id"] == actor.member_id), None)
        if row is not None:
            member = {"id": row["id"], "name": row["display_name"], "color": row["color"]}
    return {"ok": True, "service": "affut", "api": 2, "member": member, "login": actor.login, "max_bytes": MAX_BYTES, "sites": sorted(SITES.values()),
            "config": {"config_version": cfg.model.config_version, "updated_at": cfg.model.updated_at, "min_ext": cfg.model.min_ext,
                       "source": cfg.source, "error": capture_config.error()},
            "captures": {"total": total, "unprocessed": unprocessed, "last_received_at": last, "last_by_site": by_site},
            "photos": photo_counts(),
            "autopilot": autopilot_state(),
            "todo": sum(1 for it in todo() if not it["captured_at"])}


@router.get("/api/capture/consents")
def get_consents():
    """The autopilot declarations of the members (events `autopilot-consent`), for the owner (policy `owner`)."""
    return consents_state()


@router.get("/api/capture/config")
def get_config():
    """The capture configuration (dash/capture_config.py): a declarative JSON document — data, never code — that the
    extension (0.5.0+) fetches at start, every hour and on "Mettre à jour la configuration", validates against its own
    hard limits, and applies. Top-level keys: config_version, schema, updated_at, min_ext, limits, defaults, sites.
    The file is read again when it changes (no restart); an invalid file is not served: the last valid one stays.
    Served with `capture_config.served()`: per site, `autopilot.allowed` from the household's
    `capture.autopilot_sites` (docs/ARCHITECTURE.md §11)."""
    return JSONResponse(capture_config.served(), headers={"Cache-Control": "no-store"})


@router.get("/ext")
def ext_redirect():
    """Short address of the extension's install page: a static page (static/ext/index.html, next to the zip built by
    extension/build.py). Relative redirects: they stay under the /appart/ prefix."""
    return RedirectResponse("static/ext/index.html")


@router.get("/ext/")
def ext_redirect_slash():
    return RedirectResponse("../static/ext/index.html")


@router.get("/static/ext/index.html")
def ext_page(request: Request):
    """The install page itself, with its <html lang> set to the language of the request (dash/lang.py), as the
    dashboard's page is. Registered before the static mount, so it wins over the plain file of the same address; the
    page's own texts come from the catalogue (static/i18n/{fr,en}/ext.js, filled by static/ext/index.js)."""
    text = (Path(__file__).resolve().parent.parent / "static" / "ext" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(auth.fonts_html(dash_lang.html(text, dash_lang.for_request(request))), headers={"Cache-Control": "no-cache", "Vary": "Cookie, Accept-Language"})
