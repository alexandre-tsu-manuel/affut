"""Duplicate publications: photo fingerprints of the listings that lack them, then the groups (`dedup` command,
and the last step of `collect`). The rule itself is in features/dedup.py."""
from __future__ import annotations

import logging

from .config import Config
from .db import utcnow
from .features import dedup, photohash

log = logging.getLogger("appart.dedup")


def run(conn, cfg: Config, fetch: bool = True, max_fetch_listings: int | None = None, cache=None,
        sleep=None, gallery_budget: int | None = 0, gallery_retry: bool = False, progress=None) -> tuple[dict, dedup.Result | None]:
    """(fingerprint statistics, groups). The groups are None when `[dedup] enabled` is false.
    Then the merged galleries (features/gallery.py): every photo of the listings that share a flat is looked at once;
    `gallery_budget` = photos that may be downloaded for it in this pass (0: none, files already here only; None: all).
    `stats["gallery"]` holds what was done."""
    conf = cfg.raw.get("dedup", {})
    kw = {} if sleep is None else {"sleep": sleep}
    stats = photohash.hash_pending(conn, cfg, fetch=fetch and bool(conf.get("fetch_photos", True)),
                                   max_fetch_listings=max_fetch_listings, cache=cache, **kw)
    if not conf.get("enabled", False):
        return stats, None
    res = dedup.regroup(conn, cfg.raw, utcnow())
    try:
        from .features import gallery
        may = fetch and bool(conf.get("fetch_photos", True)) and gallery_budget != 0
        stats["gallery"] = gallery.refresh(conn, cfg, fetch=may, budget=gallery_budget, retry_failed=gallery_retry,
                                           progress=progress, **kw)
        # one picture framed differently on two sites (features/cropmatch.py): each pair of a flat is compared once
        crop_budget = None if gallery_budget is None else int(conf.get("gallery_crop_pairs_per_run", 5000))
        stats["gallery"]["crops"] = gallery.refresh_crops(conn, cfg, budget=crop_budget)
        # what each photo is (floor plan, logo, ...: features/photokind.py); the model is asked about the uncertain band only
        from . import llm                    # the model off: no call at all (kind_ai = 0), the statistics only
        fetching = fetch and bool(conf.get("fetch_photos", True)) and bool(conf.get("kind_ai", True)) and llm.enabled(cfg)
        ai = 0 if not fetching else (None if gallery_budget is None else int(conf.get("kind_ai_per_run", 40)))
        stats["gallery"]["kinds"] = gallery.refresh_kinds(conn, cfg, ai_budget=ai)
    except Exception as e:  # noqa: BLE001  the galleries are a bonus: the groups are written already
        conn.rollback()
        log.warning("gallery: step failed (%s: %s)", type(e).__name__, e)
    return stats, res


def after_collect(conn, cfg: Config, gallery_fetch: bool = True) -> None:
    """Called once at the end of `collect`: at most `max_photo_fetch_listings_per_run` listings have their
    pictures downloaded in one run (the others on the next runs); the groups are then refreshed."""
    conf = cfg.raw.get("dedup", {})
    if not conf.get("enabled", False):
        return
    stats, res = run(conn, cfg, max_fetch_listings=int(conf.get("max_photo_fetch_listings_per_run", 20)),
                     gallery_budget=int(conf.get("gallery_fetch_photos_per_run", 150)) if gallery_fetch else 0)
    g = stats.get("gallery") or {}
    if g.get("listings") or g.get("fetched") or g.get("failed") or g.get("gone") or g.get("left"):
        log.info("gallery: %s listings looked at (%s uploaded, %s cached, %s downloaded, %s failed, %s gone), %s photos left",
                 g["listings"], g["local"], g["cached"], g["fetched"], g["failed"], g["gone"], g["left"])
    if stats["listings"]:
        log.info("dedup: %s listings fingerprinted (%s pictures, %s listings downloaded, %s left), %s groups",
                 stats["listings"], stats["hashed"], stats["fetched_listings"], stats["left"],
                 len(res.members) if res else 0)


def listings_for_report(conn) -> list[dict]:
    return dedup.load_listings(conn)
