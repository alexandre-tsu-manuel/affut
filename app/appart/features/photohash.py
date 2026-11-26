"""Perceptual fingerprints of the listing photos (64-bit difference hash), stored in `photo_hashes`.

A re-encoded, resized or lightly watermarked copy of a picture keeps (nearly) the same hash: two pictures are
"the same" when their hashes differ by a few bits (`hamming`). The files are those of the enrichment photo cache
(`enrich.cache_photos`, var/photos/<listing id>/): each picture is downloaded once, for both uses.
Pillow is imported lazily: the read layer and the dashboard never need it.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..config import Config
from ..db import utcnow

log = logging.getLogger("appart.photohash")

HASH_SIZE = 8                       # 8 x 8 comparisons = 64 bits
# Sites whose pictures may be downloaded. Listings known from alert e-mails / browser captures (leboncoin,
# seloger, pap) are never fetched: those sites must not be contacted at all. Their fingerprints come from the
# pictures uploaded by the owner's browser, when there are some (photosrc.local_photos).
FETCH_SOURCES = ("bienici", "inli", "cdchabitat", "jinka")
# ... not even for a picture quoted by an aggregator: a listing with such a URL among its first photos is
# fingerprinted from the cache only. The list of hosts is in photosrc.py (shared with `enrich`).
from ..photosrc import BLOCKED_DOMAINS, CAPTURE_SOURCES, blocked, local_photos  # noqa: E402,F401


def dhash(source) -> int | None:
    """64-bit difference hash of an image file (path or file object); None when it cannot be read."""
    try:
        from PIL import Image
        with Image.open(source) as im:
            im.draft("L", (64, 64))                     # JPEG: decode at reduced size
            g = im.convert("L").resize((HASH_SIZE + 1, HASH_SIZE), Image.Resampling.LANCZOS)
            px = g.tobytes()
    except Exception as e:  # noqa: BLE001  a truncated or exotic file is simply not fingerprinted
        log.debug("image not hashed (%s)", type(e).__name__)
        return None
    h = 0
    w = HASH_SIZE + 1
    for y in range(HASH_SIZE):
        for x in range(HASH_SIZE):
            h = (h << 1) | (1 if px[y * w + x] > px[y * w + x + 1] else 0)
    return h


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def to_hex(h: int) -> str:
    return f"{h:016x}"


def is_flat(h: int, min_bits: int = 6) -> bool:
    """A nearly uniform picture (blank placeholder, white page): its hash carries almost no information."""
    n = h.bit_count()
    return n < min_bits or n > 64 - min_bits


def _photo_urls(photos, limit: int) -> list[str]:
    if isinstance(photos, str):
        photos = json.loads(photos or "[]")
    return [u for u in photos or [] if isinstance(u, str) and u.startswith(("http://", "https://"))][:limit]


def pending(conn, limit_photos: int, cfg: Config | None = None) -> list[dict]:
    """Listings whose first photos are not all fingerprinted yet (new listing, or its photo set changed).
    With `cfg`: a leboncoin / seloger listing whose pictures were uploaded by the owner's browser is identified by
    those files (`local`: their dashboard-relative URLs), so it becomes pending when they arrive or change."""
    have: dict[int, list[str]] = {}
    for r in conn.execute("SELECT listing_id, url FROM photo_hashes ORDER BY listing_id, idx"):
        have.setdefault(r["listing_id"], []).append(r["url"])
    out = []
    from .adkind import wanted_ids
    wanted = wanted_ids(conn)               # "demandes de location": no photo is downloaded for them
    for r in conn.execute("SELECT id, source, source_id, photos, detail_fetched_at FROM listings ORDER BY id DESC"):
        if r["id"] in wanted:
            continue
        urls = _photo_urls(r["photos"], limit_photos)
        item = {"id": r["id"], "source": r["source"], "source_id": r["source_id"], "photos": urls}
        if cfg is not None and r["source"] in CAPTURE_SOURCES:
            local = local_photos(cfg, r["source"], r["source_id"], photos=r["photos"],
                                 ad_seen=bool(r["detail_fetched_at"]))[:limit_photos]
            item["local"] = local           # [] too: `hash_listing` must not look again with the cut list
            if local:
                urls = [p["rel"] for p in local]
        if urls != have.get(r["id"], []):
            out.append(item)
    return out


def hash_listing(conn, cfg: Config, listing: dict, fetch: bool = True, cache=None) -> tuple[int, bool]:
    """Fingerprint the first photos of one listing and replace its rows of `photo_hashes`.
    Returns (pictures hashed, whether every picture could be looked at). Without `fetch` (or for a source that
    must not be contacted) only the files already in the photo cache are used, and the listing stays pending
    until all its pictures have been tried."""
    conf = cfg.raw.get("enrich", {})
    limit = int(conf.get("max_photos", 6))
    local = listing.get("local")
    if local is None and listing.get("source") in CAPTURE_SOURCES and listing.get("source_id") is not None:
        local = local_photos(cfg, listing["source"], listing["source_id"], photos=listing.get("photos"),
                             ad_seen=bool(listing.get("detail_fetched_at")))[:limit]
    if local:                                     # pictures uploaded by the owner's browser: no download, ever
        rows = []
        for idx, p in enumerate(local[:limit]):
            h = dhash(p["path"])
            if h is not None and is_flat(h):
                h = None
            rows.append((listing["id"], idx, p["rel"], None if h is None else to_hex(h), utcnow()))
        conn.execute("DELETE FROM photo_hashes WHERE listing_id=?", (listing["id"],))
        conn.executemany("INSERT INTO photo_hashes(listing_id, idx, url, phash, hashed_at) VALUES (?,?,?,?,?)", rows)
        conn.commit()
        return sum(1 for r in rows if r[3]), True
    urls = _photo_urls(listing.get("photos"), limit)
    folder = (cfg.base / conf.get("photo_dir", "../var/photos")).resolve() / str(listing["id"])
    may_fetch = listing.get("source") in FETCH_SOURCES and not any(blocked(u) for u in urls)
    if fetch and urls and may_fetch:
        if cache is None:
            from ..enrich import cache_photos as cache
        try:
            cache(cfg, {"id": listing["id"], "photos": urls})
        except Exception as e:  # noqa: BLE001  photos are a bonus: never break the caller
            log.warning("listing %s: photo cache failed (%s)", listing["id"], type(e).__name__)
    manifest_path = folder / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    except (OSError, ValueError):
        manifest = {}
    rows, complete = [], True
    for idx, url in enumerate(urls):
        name = manifest.get(url)
        if name is None and may_fetch:
            complete = False                      # never tried: stays pending
            continue
        h = dhash(folder / name) if name and (folder / name).exists() else None
        if h is not None and is_flat(h):
            h = None                              # blank picture: no information
        rows.append((listing["id"], idx, url, None if h is None else to_hex(h), utcnow()))
    if complete or rows:
        conn.execute("DELETE FROM photo_hashes WHERE listing_id=?", (listing["id"],))
        conn.executemany("INSERT INTO photo_hashes(listing_id, idx, url, phash, hashed_at) VALUES (?,?,?,?,?)", rows)
        conn.commit()
    return sum(1 for r in rows if r[3]), complete


def hash_pending(conn, cfg: Config, fetch: bool = True, max_fetch_listings: int | None = None,
                 pause: float | None = None, cache=None, sleep=time.sleep) -> dict:
    """Fingerprint every pending listing. Cached pictures are always used; at most `max_fetch_listings`
    listings have their missing pictures downloaded (one request at a time, the usual pause per host)."""
    limit = int(cfg.raw.get("enrich", {}).get("max_photos", 6))
    pause = float(cfg.http.get("delay_seconds", 1.5)) if pause is None else pause
    stats = {"listings": 0, "hashed": 0, "fetched_listings": 0, "left": 0}
    for l in pending(conn, limit, cfg):
        n, complete = hash_listing(conn, cfg, l, fetch=False)
        if not complete and fetch and (
                max_fetch_listings is None or stats["fetched_listings"] < max_fetch_listings):
            stats["fetched_listings"] += 1
            n, complete = hash_listing(conn, cfg, l, fetch=True, cache=cache)
            sleep(pause)
        stats["listings"] += 1
        stats["hashed"] += n
        if not complete:
            stats["left"] += 1
    return stats


def load_hashes(conn) -> dict[int, list[int]]:
    """{listing id: [hash, ...]} of the usable fingerprints, in photo order."""
    out: dict[int, list[int]] = {}
    for r in conn.execute("SELECT listing_id, phash FROM photo_hashes WHERE phash IS NOT NULL ORDER BY listing_id, idx"):
        out.setdefault(r["listing_id"], []).append(int(r["phash"], 16))
    return out
