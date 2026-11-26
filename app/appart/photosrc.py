"""Where a listing's pictures may come from.

Two rules, used by `enrich` (photo cache), by the photo fingerprints (`features/photohash.py`) and by the read layer:

1. Hosts this server must NEVER request (`blocked`): leboncoin, seloger (and its image CDN), pap. A URL of such a host
   is text for the owner's browser only, whatever the source of the listing that quotes it.
2. Listings of the browser-capture sources (`CAPTURE_SOURCES`) are never downloaded at all. Their pictures, when the
   owner's extension uploaded them, are local files written by the dashboard (web/dash/capture.py):

       <captures dir>/photos/<site>/<external_id>/index.json     ordered list of
           {"url": <original URL>, "file": <name>, "order": n, "kind": "gallery" | "thumb", "width", "height", "bytes",
            "received_at"}
       <captures dir>/photos/<site>/<external_id>/<file>

   and the dashboard serves them at the relative URL `api/capture/photo/<site>/<external_id>/<file>`.
   Everything here works with no such folder (the usual case until the extension uploads pictures).
3. GUARD (`own_keys`, `is_foreign`): an uploaded `gallery` file counts as a picture of an ad only when its original
   URL names one of the ad's OWN pictures, once those are known. The picture's key is part of its address on both
   sites (seloger: a UUID; leboncoin: the file name under `/images/`, 40 hex digits), whatever the host or the size
   variant.
     seloger    known as soon as `listings.photos` holds a key (the ad's list comes from its page or result blob).
                Extensions before 0.4.0 uploaded the "similar ads" carousel and agency banners of the ad page as its
                gallery (every such file was foreign).
     leboncoin  known once the ad page is merged (`detail_fetched_at`): `listings.photos` is then the ad's whole
                list — possibly empty: for an ad without any picture the old extension uploaded those of the
                similar ads shown under it.
   A foreign file is never displayed, given to the model or fingerprinted; `captures.clean_photos` moves it into
   `rejected/`. Thumbnails (`kind: thumb`, taken from the ad's own result card) are not concerned.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

# listings.source values whose pictures are never downloaded by the server (same list as db.MAIL_SOURCES)
CAPTURE_SOURCES = ("leboncoin", "seloger", "pap")

# Host suffixes never requested. `cdnihddipa.cloudimg.io` is SeLoger's image CDN (other tenants of cloudimg.io
# are ordinary agency hosts and stay allowed).
BLOCKED_DOMAINS = ("leboncoin.fr", "leboncoin.com", "seloger.com", "selogerneuf.com", "pap.fr",
                   "cdnihddipa.cloudimg.io")
# ... and, as a second net, any host whose name contains one of these words.
BLOCKED_HOST_WORDS = ("leboncoin", "seloger")

PHOTO_URL_PREFIX = "api/capture/photo"
# sources whose picture URLs hold a key that identifies the picture -> how to read it
PHOTO_KEYS = {"seloger": re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"),
              "leboncoin": re.compile(r"/images/(?:[^/?#]+/)*([^/?#.]+)(?:\.[a-z0-9]{2,5})?(?:[?#]|$)")}
GUARDED_SOURCES = tuple(PHOTO_KEYS)
KEYS_NEED_AD_PAGE = ("leboncoin",)   # ... and whose list in `listings.photos` is only trusted once the ad page is merged
REJECTED_DIR = "rejected"            # sub-folder of a listing's photo folder: files found foreign (never served)
_SAFE_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def host_of(url: str) -> str:
    try:
        return (urlsplit(str(url).strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def blocked(url: str) -> bool:
    """True when the server must not request this URL. An unreadable URL is blocked too."""
    host = host_of(url)
    if not host:
        return True
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        return True
    return any(w in host for w in BLOCKED_HOST_WORDS)


def may_download(source: str | None, url: str) -> bool:
    return source not in CAPTURE_SOURCES and not blocked(url)


def captures_dir(cfg) -> Path:
    conf = cfg.raw.get("captures", {})
    return (cfg.base / conf.get("dir", "../var/captures")).resolve()


def image_key(source: str | None, url) -> str | None:
    rx = PHOTO_KEYS.get(source)
    m = rx.search(url) if rx is not None and isinstance(url, str) else None
    return m.group(1) if m else None


def own_keys(source: str | None, photos, ad_seen: bool = False) -> set[str] | None:
    """Picture keys of a listing's own gallery, from its `photos` (list, or the JSON text of the column).
    None when nothing can be told apart: another source, no key known, or (leboncoin) the ad page not merged yet
    (`ad_seen` false). An empty set: the ad page is merged and the ad has no picture."""
    if source not in GUARDED_SOURCES:
        return None
    if isinstance(photos, str):
        try:
            photos = json.loads(photos)
        except ValueError:
            photos = None
    keys = {k for k in (image_key(source, u) for u in photos) if k} if isinstance(photos, list) else set()
    if source in KEYS_NEED_AD_PAGE:
        return keys if ad_seen else None
    return keys or None


def is_foreign(source: str | None, entry: dict, keys: set[str] | None) -> bool:
    """True when an index entry is a `gallery` upload that does not belong to the ad whose keys are `keys`."""
    if keys is None or source not in GUARDED_SOURCES or not isinstance(entry, dict) or entry.get("kind") == "thumb":
        return False
    return image_key(source, entry.get("url")) not in keys


def local_photos(cfg, source: str | None, source_id, root: Path | None = None, photos=None, ad_seen=False) -> list[dict]:
    """Captured pictures of a listing, in display order: the gallery pictures when there are some, else the
    thumbnails. Each item: {"url": original URL, "file": name, "path": Path, "rel": dashboard-relative URL,
    "kind"}. [] when nothing was uploaded, when the index is unreadable or for another source.
    `root`: the captures directory, when there is no `cfg` (read layer opened on a database path).
    `photos`, `ad_seen`: the listing's own picture URLs (`listings.photos`, list or JSON text) and whether its ad page
    is merged (`detail_fetched_at`): every caller that knows the listing passes them, so that foreign gallery
    uploads are left out (rule 3 above)."""
    keys = own_keys(source, photos, bool(ad_seen))
    if source not in CAPTURE_SOURCES or source_id is None:
        return []
    sid = str(source_id)
    if not _SAFE_PART.match(sid) or ".." in sid:
        return []
    folder = (root if root is not None else captures_dir(cfg)) / "photos" / source / sid
    try:
        index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(index, list):
        return []
    items = []
    for pos, it in enumerate(index):
        if not isinstance(it, dict):
            continue
        name = it.get("file")
        if not isinstance(name, str) or not _SAFE_PART.match(name) or ".." in name:
            continue                                  # never a path outside the listing's folder
        path = folder / name
        if not path.is_file() or is_foreign(source, it, keys):
            continue
        order = it.get("order")
        items.append({"url": it.get("url") if isinstance(it.get("url"), str) else None, "file": name, "path": path,
                      "rel": f"{PHOTO_URL_PREFIX}/{source}/{sid}/{name}",
                      "kind": "thumb" if it.get("kind") == "thumb" else "gallery",
                      "_order": (order if isinstance(order, (int, float)) else 1e9, pos)})
    items.sort(key=lambda it: it["_order"])
    gallery = [it for it in items if it["kind"] == "gallery"]
    out, seen = [], set()
    for it in gallery or items:
        if it["file"] not in seen:
            seen.add(it["file"])
            out.append({k: v for k, v in it.items() if k != "_order"})
    return out
