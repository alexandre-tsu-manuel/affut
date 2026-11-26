"""Merged photo gallery of a flat published several times (SCHEMA.md, "Merged gallery").

A card shows ONE flat; each of its publications has its own gallery, and a photo may exist in one of them only.
The card's gallery is therefore the union of the publications' photos, without the copies of one picture:

  * `photo_gallery` (table): one row per photo of a grouped listing — two fingerprints, the size of the picture and
    of its file. Filled by `refresh` (the dedup step of `collect`, `dedup --photos-all`), which is the only part that
    opens pictures or downloads them (four collected sources only, never a host of `photosrc.blocked`).
  * `merge` (pure, no file, no network): what the read layer calls at each load, from the CURRENT groups and those
    rows. Nothing merged is stored: a group that changes has its new gallery at the next read.

Pillow is imported lazily (through photohash): the read layer and the dashboard never need it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from ..db import GALLERY_DDL as DDL, utcnow
from ..photosrc import CAPTURE_SOURCES, PHOTO_URL_PREFIX, blocked, image_key, local_photos

log = logging.getLogger("appart.gallery")

FETCH_SOURCES = ("bienici", "inli", "cdchabitat", "jinka")      # same list as photohash.FETCH_SOURCES
FILE_PREFIX = "g_"                  # files of this module in var/photos/<listing id>/: g_<sha1 of the URL, 16 hex><ext>
OK, BLANK, FAILED, GONE = "ok", "blank", "failed", "gone"
DENSITY_FLOOR = 0.6                 # crop cluster: the widest copy is kept unless its pixel density is under 60 % of the sharpest one's
MIN_REAL = 3                        # verified real photos needed before unverified ones are collapsed by default
SLICE = 20                          # photos per host between two writes to the database

@dataclass(frozen=True)
class Rule:
    max_hamming: int = 6             # [dedup] photo_max_hamming: the threshold of the duplicate detection
    max_vhamming: int = 8            # the vertical fingerprint must agree too
    ratio_tol: float = 0.15          # ... and the proportions (width / height), loosely: a site's 4:3 crop of a 3:2 photo is still that photo
    generic_max_hamming: int = 2     # two logos are one logo only when (nearly) identical
    generic_min_communes: int = 3
    max_photos: int = 40             # per listing: photos beyond are never fetched (kept, unverified)

    @classmethod
    def from_config(cls, raw: dict | None) -> "Rule":
        conf = ((raw or {}).get("dedup") or {})
        d = cls()
        try:
            return cls(max_hamming=int(conf.get("photo_max_hamming", d.max_hamming)),
                       max_vhamming=int(conf.get("gallery_max_vhamming", d.max_vhamming)),
                       ratio_tol=float(conf.get("gallery_ratio_tolerance", d.ratio_tol)),
                       generic_max_hamming=int(conf.get("generic_max_hamming", d.generic_max_hamming)),
                       generic_min_communes=int(conf.get("generic_min_communes", d.generic_min_communes)),
                       max_photos=int(conf.get("gallery_max_photos", d.max_photos)))
        except (TypeError, ValueError):
            return d


KIND_COLUMNS = (("kind", "TEXT"),            # photokind: plan | plan_3d | situation | dpe | logo | photo; NULL: not named (yet)
                ("kind_by", "TEXT"),         # rule | ai | ai-unsure (the model hesitated about "plan": kept a photo) | rule+ai (a plan by the statistics, the model hesitated: kept a plan)
                ("kind_version", "INTEGER"),  # photokind.VERSION when it was looked at; NULL: to do (or provisional)
                ("kind_info", "TEXT"))        # a plan: what it prints, JSON {"surface", "rooms", "lot", "floor"} (read by the model)


def ensure_table(conn) -> None:
    conn.executescript(DDL)
    have = {r[1] for r in conn.execute("PRAGMA table_info(photo_gallery)")}
    for name, typ in KIND_COLUMNS:           # additive: columns added after the table was first created
        if name not in have:
            conn.execute(f"ALTER TABLE photo_gallery ADD COLUMN {name} {typ}")
    if "info" not in {r[1] for r in conn.execute("PRAGMA table_info(photo_kind_ai)")}:
        conn.execute("ALTER TABLE photo_kind_ai ADD COLUMN info TEXT")
    conn.commit()


# ---- the pure part: what the read layer runs ------------------------------------------------------------------------
def load_rows(conn, ids=None) -> dict[int, dict[str, dict]] | None:
    """{listing id: {photo URL: row}} of every listing looked at (or of `ids`); None on a database without the table."""
    try:
        if ids is None:
            cur = conn.execute("SELECT * FROM photo_gallery")
        else:
            ids = list(ids)
            cur = conn.execute(f"SELECT * FROM photo_gallery WHERE listing_id IN ({','.join('?' * len(ids))})", ids)
        out: dict[int, dict[str, dict]] = {}
        for r in cur:
            out.setdefault(r["listing_id"], {})[r["url"]] = {
                "state": r["state"], "h": int(r["phash"], 16) if r["phash"] else None,
                "v": int(r["vhash"], 16) if r["vhash"] else None, "w": r["width"], "ht": r["height"],
                "bytes": r["bytes"], "generic": bool(r["generic"]), "kind": r["kind"] if "kind" in r.keys() else None,
                "info": json.loads(r["kind_info"]) if "kind_info" in r.keys() and r["kind_info"] else None}
        return out
    except Exception:  # noqa: BLE001  table not created yet (older database): no merged gallery
        return None


def is_local(url) -> bool:
    return isinstance(url, str) and url.startswith(PHOTO_URL_PREFIX + "/")


def triable(source: str | None, url) -> bool:
    """May `refresh` look at this photo: an uploaded file, or a URL of a collected source on an allowed host."""
    if is_local(url):
        return True
    return (source in FETCH_SOURCES and isinstance(url, str) and url.startswith(("http://", "https://"))
            and not blocked(url))


def same_photo(a: dict, b: dict, rule: Rule) -> bool:
    """Two verified photos are one picture: both fingerprints within their thresholds and the same proportions.
    A generic picture (logo, energy label) is only ever the same as another generic one, nearly bit for bit."""
    if a["generic"] != b["generic"]:
        return False
    if a["generic"]:
        return (a["h"] ^ b["h"]).bit_count() <= rule.generic_max_hamming and (
            a["v"] is None or b["v"] is None or (a["v"] ^ b["v"]).bit_count() <= rule.generic_max_hamming)
    if (a["h"] ^ b["h"]).bit_count() > rule.max_hamming:
        return False
    if a["v"] is not None and b["v"] is not None and (a["v"] ^ b["v"]).bit_count() > rule.max_vhamming:
        return False
    if a["w"] and a["ht"] and b["w"] and b["ht"]:
        ra, rb = a["w"] / a["ht"], b["w"] / b["ht"]
        if abs(ra - rb) > rule.ratio_tol * max(ra, rb):
            return False
    return True


def flat_pending(members: list[dict], rows: dict[int, dict[str, dict]], rule: Rule) -> bool:
    """True while `refresh` has not yet looked at every photo it may look at (the first `max_photos` of each
    publication): the union would show copies twice. Counted, not by position: the display order of `photos` is not
    the listing's (`arrange`)."""
    for m in members:
        have = rows.get(m["id"], {})
        photos = [u for u in m.get("photos") or [] if isinstance(u, str)]
        looked = sum(1 for u in photos if u in have or not triable(m.get("source"), u))
        if looked < min(len(photos), rule.max_photos):
            return True
    return False


# ---- kinds and display order ---------------------------------------------------------------------------------------
FRONT = ("plan_own", "plan", "plan_3d")     # shown first, in this order (the floor plan as the first photo)
BACK = ("plan_other", "situation", "dpe", "logo")   # shown after the real photos
PLAN_KINDS = ("plan_own", "plan", "plan_other", "plan_unknown")
SURFACE_SAME, SURFACE_OTHER = 1.5, 3.0      # m2 between the surface a plan prints and the listing's: this lot's plan / another lot's


def kind_of(row: dict | None) -> str | None:
    """Kind of a photo for the display: `photo_gallery.kind`; a generic picture (seen in several communes) that
    was not named something else is a logo. None: not looked at, or not named."""
    if not row or row.get("state") != OK:
        return None
    kind = row.get("kind")
    return "logo" if row.get("generic") and kind in (None, "photo") else kind


def _rank(kind: str | None) -> int:
    return FRONT.index(kind) if kind in FRONT else (len(FRONT) + 1 if kind in BACK else len(FRONT))


def plan_match(info: dict | None, facts: dict) -> bool | None:
    """Is a floor plan THIS dwelling's, by what it prints (`info`: read by the model) against the listing's facts
    (`surface`, `rooms`, `reference`)? True: its lot number is the listing's reference, or its total surface is
    within `SURFACE_SAME` m2 and its room count does not say otherwise; False: its surface is more than
    `SURFACE_OTHER` m2 away; None: nothing printed tells."""
    if not info:
        return None
    lot = "".join(ch for ch in str(info.get("lot") or "") if ch.isdigit())
    ref = "".join(ch for ch in str(facts.get("reference") or "") if ch.isdigit())
    if len(lot) >= 4 and ref.endswith(lot):
        return True
    lot_an = "".join(ch for ch in str(info.get("lot") or "").upper() if ch.isalnum())
    if len(lot_an) >= 4 and lot_an in "".join(ch for ch in str(facts.get("reference") or "").upper() if ch.isalnum()):
        return True                         # "A1-52" in the reference "COLOMBESA152_PPZ"
    a, b = info.get("surface"), facts.get("surface")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if abs(a - b) <= SURFACE_SAME and _rooms_agree(info, facts) is not False:
            return True
        if abs(a - b) > SURFACE_OTHER:
            return False
    return None


def _rooms_agree(info: dict | None, facts: dict) -> bool | None:
    a, b = (info or {}).get("rooms"), facts.get("rooms")
    return a == b if isinstance(a, int) and isinstance(b, int) else None


def _dwelling(info: dict | None):
    """What names the dwelling a plan shows: its lot number, else its total surface and room count; None when it
    prints neither. The two levels of a duplex print the same."""
    if not info:
        return None
    lot = "".join(ch for ch in str(info.get("lot") or "").upper() if ch.isalnum())
    if lot:
        return "lot", lot
    return ("surface", info["surface"], info.get("rooms")) if isinstance(info.get("surface"), (int, float)) else None


def plan_roles(infos: list[dict | None], facts: dict) -> list[str]:
    """What each DISTINCT floor plan of one gallery is. A landlord's gallery sometimes carries the plans of several
    unit types of the programme: only this dwelling's may come first.
    Plans of ONE dwelling (a single plan, or several that print the same lot / surface: the levels of a duplex):
    "plan_own" when what they print matches the listing, "plan" when nothing tells (first too); "plan_unknown" (it
    keeps its place) only when the surface contradicts the listing's and the room count does not confirm it.
    Plans of SEVERAL dwellings: the matching ones are "plan_own" (first, in their order), those that print another
    lot or surface "plan_other" (after the real photos), those that print nothing "plan_unknown" (in their place);
    when none matches all are "plan_unknown": none comes first."""
    verdicts = [plan_match(i, facts) for i in infos]
    names = [_dwelling(i) for i in infos]
    if len(infos) == 1 or (None not in names and len(set(names)) == 1):
        if any(verdicts):
            return ["plan_own"] * len(infos)
        if all(v is False for v in verdicts) and not any(_rooms_agree(i, facts) for i in infos):
            return ["plan_unknown"] * len(infos)
        return ["plan"] * len(infos)
    if any(verdicts):                       # a plan that prints nothing may be the other level: it keeps its place
        return ["plan_own" if v else "plan_other" if n is not None else "plan_unknown" for v, n in zip(verdicts, names)]
    return ["plan_unknown"] * len(infos)


def _facts(listings: list[dict]) -> dict:
    """Surface, room count and reference of a flat: the first publication (the primary) that states each."""
    return {k: next((l.get(k) for l in listings if l.get(k) not in (None, "")), None) for k in ("surface", "rooms", "reference")}


def arrange(listing: dict, have: dict[str, dict] | None) -> None:
    """Display order of ONE listing's own gallery, in place: floor plans first (then 3D plans), the other photos in
    the listing's order, site plans / energy labels / logos last. Sets `photos_kinds` (kind of each photo, None
    when unknown) and `photos_pos` (its position in the listing's own order), parallel to `photos`."""
    photos = [u for u in listing.get("photos") or []]
    rows = [(have or {}).get(u) if isinstance(u, str) else None for u in photos]
    kinds = [kind_of(r) for r in rows]
    plans = [i for i, k in enumerate(kinds) if k == "plan"]
    for i, role in zip(plans, plan_roles([rows[i].get("info") for i in plans], _facts([listing])) if plans else []):
        kinds[i] = role
    order = sorted(range(len(photos)), key=lambda i: (_rank(kinds[i]), i))
    listing["photos"] = [photos[i] for i in order]
    listing["photos_kinds"] = [kinds[i] for i in order]
    listing["photos_pos"] = order


def photo_id(row: dict) -> str:
    """Name of a fingerprinted FILE (what the crop verdicts are keyed by): its two hashes, its size, its weight."""
    return f"{row['h']:016x}{row['v'] or 0:016x}-{row['w']}x{row['ht']}-{row['bytes']}"


def load_crops(conn) -> dict[tuple[str, str], tuple[float, float]]:
    """{(photo id a, photo id b), a < b: (scale, fov)} of the pairs found to be one picture framed differently
    (`refresh_crops`; cropmatch.compare: scale = pixels of b per pixel of a, fov = scene of a / scene of b).
    {} on a database without the table."""
    from .cropmatch import VERSION
    try:
        return {(r["a"], r["b"]): (r["scale"] or 1.0, r["fov"] or 1.0)
                for r in conn.execute("SELECT a, b, scale, fov FROM photo_crop_pairs WHERE same = 1 AND version = ?", (VERSION,))}
    except Exception:  # noqa: BLE001
        return {}


def _crop_relation(crops: dict, x: str, y: str) -> tuple[float, float] | None:
    """(scene of x / scene of y, pixel density of x / that of y) when x and y are one picture framed differently."""
    if x == y:
        return None
    v = crops.get((x, y)) if x < y else crops.get((y, x))
    if v is None:
        return None
    scale, fov = v
    return (fov, 1.0 / scale) if x < y else (1.0 / fov, scale)


def merge(members: list[dict], primary: dict, rows: dict[int, dict[str, dict]], rule: Rule | None = None,
          crops: dict | None = None) -> list[dict] | None:
    """The gallery of ONE flat: union of its publications' photos, one entry per distinct picture.

    `members`: the read-layer listings of the flat (`id`, `source`, `status`, `photos` as displayed, `photos_origin`),
    `primary`: the one whose order is the backbone. `rows`: `load_rows`. Returns None while the flat is pending
    (`flat_pending`), else [{"url", "from": listing id of the copy kept, "sources": [{"id", "idx"}, ...] (every
    publication showing that picture, the primary first), "width", "height", "verified", "collapsed", "variant",
    "kind"}].

    * same picture = `same_photo` against the FIRST photo of a cluster (no chaining), the same URL, or the same picture
      key of one site (seloger / leboncoin);
    * a photo without usable fingerprint (never uploaded, blocked host, download failed, beyond the cap, blank) is
      "unverified different": kept, never merged except with its own URL / key;
    * `crops` (`load_crops`): two photos of two publications found to be one picture framed differently (a crop, a
      strip cut off, margins) are one entry too, marked "variant": "crop";
    * copy kept: one that still resolves (a file held here, or the URL of a publication not removed) first; then the
      one showing the most of the scene (the picture that contains the others), unless it is much coarser (under
      `DENSITY_FLOOR` of the sharpest copy's pixel density): then the sharpest; then the largest picture (width x
      height), the largest file, a file held here, the primary's, the first met;
    * order: the primary's, then each other publication's extra photos right after the photo they followed in their
      own gallery (at the end when they followed none). Deterministic: members by (status, id);
    * then the floor plans come first and the logos / energy labels / site plans last (`kind`, as `arrange`), and
      every unverified photo is moved after the verified ones (`collapsed`: see the end of the function)."""
    rule = rule or Rule()
    if flat_pending(members, rows, rule):
        return None
    status_rank = {"active": 0, "missing": 1, "removed": 2}
    order = [primary] + sorted((m for m in members if m is not primary),
                               key=lambda m: (status_rank.get(m.get("status"), 3), m["id"]))
    has_real = any(m.get("photos") and m.get("photos_origin") != "thumbnail" for m in order)
    clusters: list[dict] = []           # {"seed": fingerprint row | None, "keys": set, "items": [...]}
    by_key: dict[tuple, dict] = {}
    seqs: list[list[dict]] = []         # per member: the cluster of each of its photos, in its order
    n = 0
    for m in order:
        seq: list[dict] = []
        seqs.append(seq)
        if m.get("photos_origin") == "thumbnail" and has_real:
            continue                    # the one small picture of a result card: a copy of a photo the others show
        have = rows.get(m["id"], {})
        for idx, url in enumerate(m.get("photos") or []):
            if not isinstance(url, str):
                continue
            row = have.get(url)
            fp = row if row and row["state"] == OK and row["h"] is not None else None
            local = is_local(url)
            item = {"id": m["id"], "idx": idx, "url": url, "n": n, "local": local, "primary": m is primary,
                    "live": local or m.get("status") != "removed", "fp": fp,
                    "area": (fp["w"] or 0) * (fp["ht"] or 0) if fp else 0, "bytes": (fp["bytes"] or 0) if fp else 0,
                    "pid": photo_id(fp) if fp and crops else None, "fov": 1.0, "dens": 1.0}
            via = None                  # the photo of the cluster this one was recognised by, and how they relate
            n += 1
            keys = [("url", url)]
            k = image_key(m.get("source"), url) if not local else None
            if k:
                keys.append((m.get("source"), k))
            c = next((by_key[k] for k in keys if k in by_key), None)
            if c is None and fp is not None:
                c = next((c for c in clusters if c["seed"] is not None and same_photo(c["seed"], fp, rule)), None)
                if c is None:           # ... or a resized copy of a picture that joined a cluster as a crop
                    c = next((c for c in clusters if c["crop"] and any(
                        it["fp"] is not None and same_photo(it["fp"], fp, rule) for it in c["items"])), None)
                if c is None and crops and not fp["generic"]:
                    for cand in clusters:
                        hit = next(((it, rel) for it in cand["items"] if it["pid"] and it["id"] != m["id"] and not it["fp"]["generic"]
                                    for rel in [_crop_relation(crops, item["pid"], it["pid"])] if rel), None)
                        if hit:
                            c, via = cand, hit
                            c["crop"] = True
                            break
            if c is not None and fp is not None:
                if via is None:         # the same picture, resized: same scene, density as the sizes say
                    ref = next((it for it in c["items"] if it["fp"] is not None and same_photo(it["fp"], fp, rule)), None) \
                        or next((it for it in c["items"] if it["fp"] is not None), None)
                    if ref is not None:
                        item["fov"] = ref["fov"]
                        item["dens"] = ref["dens"] * (math.sqrt(item["area"] / ref["area"]) if item["area"] and ref["area"] else 1.0)
                else:
                    item["fov"], item["dens"] = via[0]["fov"] * via[1][0], via[0]["dens"] * via[1][1]
            if c is None:
                c = {"seed": fp, "items": [], "crop": False}
                clusters.append(c)
            elif c["seed"] is None and fp is not None:
                c["seed"] = fp
            for k in keys:
                by_key.setdefault(k, c)
            c["items"].append(item)
            seq.append(c)
    placed: list[dict] = []
    seen: set[int] = set()
    for seq in seqs:
        last = None
        for c in seq:
            if id(c) in seen:
                last = c
                continue
            seen.add(id(c))
            if last is None:
                placed.append(c)
            else:
                placed.insert(next(i for i, p in enumerate(placed) if p is last) + 1, c)
            last = c
    out = []
    for c in placed:
        pool = [it for it in c["items"] if it["live"]] or c["items"]
        if c["crop"]:
            widest = max(it["fov"] for it in pool)
            wide = [it for it in pool if it["fov"] >= 0.97 * widest]
            sharpest = max(it["dens"] for it in pool)
            if max(it["dens"] for it in wide) < DENSITY_FLOOR * sharpest:
                wide = [it for it in pool if it["dens"] >= 0.97 * sharpest]
            pool = wide
        best = max(pool, key=lambda it: (it["area"], it["bytes"], it["local"], it["primary"], -it["n"]))
        sources, got = [], set()
        for it in c["items"]:
            if it["id"] not in got:
                got.add(it["id"])
                sources.append({"id": it["id"], "idx": it["idx"]})
        fp = best["fp"]
        out.append({"url": best["url"], "from": best["id"], "sources": sources,
                    "width": fp["w"] if fp else None, "height": fp["ht"] if fp else None, "verified": fp is not None,
                    "collapsed": False, "variant": "crop" if c["crop"] else None,
                    "kind": next((k for k in ("plan", "plan_3d") if any(kind_of(it["fp"]) == k for it in c["items"])), kind_of(fp)),
                    "_info": next((it["fp"].get("info") for it in c["items"] if it["fp"] and it["fp"].get("info")), None),
                    "_real": fp is not None and not fp["generic"]})
    plans = [e for e in out if e["kind"] == "plan"]
    for e, role in zip(plans, plan_roles([e["_info"] for e in plans], _facts(order)) if plans else []):
        e["kind"] = role
    for e in out:
        del e["_info"]
    # floor plans first, site plans / energy labels / logos after the real photos (stable: `arrange` for a flat)
    out.sort(key=lambda e: _rank(e["kind"]))
    # The photos that could not be compared come AFTER every verified one (they may repeat them), in their order. Those
    # of a publication are `collapsed` (shown on request only) when the verified real photos (not generic) are at least
    # as many as its unverified ones, and at least MIN_REAL: that publication is then not the flat's only real gallery.
    # With no verified photo at all there is nothing they could repeat: the order is left as it is.
    real = sum(1 for e in out if e.pop("_real"))
    if any(e["verified"] for e in out):
        loose = [e for e in out if not e["verified"]]
        per: dict[int, int] = {}
        for e in loose:
            per[e["from"]] = per.get(e["from"], 0) + 1
        for e in loose:
            e["collapsed"] = real >= max(MIN_REAL, per[e["from"]])
        out = ([e for e in out if e["verified"]] + [e for e in loose if not e["collapsed"]]
               + [e for e in loose if e["collapsed"]])
    return out


# ---- fingerprints and downloads: the dedup step ---------------------------------------------------------------------
def fingerprint(path) -> dict | None:
    """{"phash", "vhash", "width", "height", "bytes", "state"} of an image file; None when it cannot be read."""
    from .photohash import HASH_SIZE, dhash, is_flat, to_hex
    h = dhash(path)
    if h is None:
        return None
    try:
        from PIL import Image
        with Image.open(path) as im:
            width, height = im.size
            im.draft("L", (64, 64))
            px = im.convert("L").resize((HASH_SIZE, HASH_SIZE + 1), Image.Resampling.LANCZOS).tobytes()
        size = os.path.getsize(path)
    except Exception:  # noqa: BLE001
        return None
    v = 0
    for y in range(HASH_SIZE):
        for x in range(HASH_SIZE):
            v = (v << 1) | (1 if px[y * HASH_SIZE + x] > px[(y + 1) * HASH_SIZE + x] else 0)
    if is_flat(h):
        return {"state": BLANK, "phash": None, "vhash": None, "width": width, "height": height, "bytes": size}
    return {"state": OK, "phash": to_hex(h), "vhash": to_hex(v), "width": width, "height": height, "bytes": size}


def photo_folder(cfg, listing_id) -> Path:
    return (cfg.base / cfg.raw.get("enrich", {}).get("photo_dir", "../var/photos")).resolve() / str(listing_id)


def _file_stem(url: str) -> str:
    return FILE_PREFIX + hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:16]


def cached_file(cfg, listing_id, url: str) -> Path | None | bool:
    """The file of a remote photo in the photo cache: a Path; False when `enrich` already tried it in vain; None when
    it was never downloaded. Reads the manifest of `enrich.cache_photos` (first photos) and this module's files."""
    folder = photo_folder(cfg, listing_id)
    try:
        manifest = json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError):
        manifest = {}
    name = manifest.get(url) if isinstance(manifest, dict) else None
    if name and (folder / name).is_file():
        return folder / name
    for p in sorted(folder.glob(_file_stem(url) + ".*")):
        if not p.name.endswith(".tmp"):
            return p
    return False if name == "" else None


def local_file(cfg, listing: dict, url: str) -> Path | None:
    """The file this server holds for a photo of `listing` (an uploaded picture, or the photo cache), or None."""
    if is_local(url):
        for p in local_photos(cfg, listing.get("source"), listing.get("source_id"), photos=listing.get("photos_remote",
                              listing.get("photos")), ad_seen=bool(listing.get("detail_fetched_at"))):
            if p["rel"] == url:
                return p["path"]
        return None
    f = cached_file(cfg, listing["id"], url)
    return f if isinstance(f, Path) else None


def download(cfg, listing_id, url: str, session=None) -> tuple[Path | None, str]:
    """Fetch one photo into the photo cache. (file, "ok") or (None, "failed" | "gone"). Follows at most 3 redirects,
    each checked against the block-list; only a generic User-Agent and Accept are sent."""
    import requests
    from ..enrich import _image_ext
    conf = cfg.raw.get("enrich", {})
    cap = int(conf.get("photo_max_bytes", 3_000_000))
    session = session or requests.Session()
    target = url
    try:
        for _ in range(4):
            if blocked(target):
                return None, FAILED
            r = session.get(target, timeout=float(cfg.http.get("timeout_seconds", 30)), stream=True, allow_redirects=False,
                            headers={"User-Agent": cfg.http["user_agent"], "Accept": "image/*"})
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                target = urljoin(target, r.headers["Location"])
                r.close()
                continue
            if r.status_code in (404, 410):
                r.close()
                return None, GONE
            body = b""
            if r.status_code == 200:
                for chunk in r.iter_content(65536):
                    body += chunk
                    if len(body) > cap:
                        body = b""
                        break
            r.close()
            ext = _image_ext(body[:16]) if body else None
            if not ext:
                return None, FAILED
            folder = photo_folder(cfg, listing_id)
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / (_file_stem(url) + ext)
            tmp = folder / (dest.name + f".{os.getpid()}.tmp")
            tmp.write_bytes(body)
            os.replace(tmp, dest)
            return dest, OK
        return None, FAILED
    except requests.RequestException as e:
        log.warning("photo not downloaded (%s)", type(e).__name__)
        return None, FAILED
    except OSError as e:
        log.warning("photo not stored (%s)", type(e).__name__)
        return None, FAILED


def targets(conn) -> list[dict]:
    """The listings whose flat has two publications or more (a twin lot published once has nothing to merge)."""
    rows = conn.execute(
        "SELECT l.id, l.source, l.source_id, l.status, l.photos, l.detail_fetched_at, l.insee, l.postal_code "
        "FROM listings l JOIN listing_dups d ON d.listing_id = l.id JOIN dup_groups g ON g.group_id = d.group_id "
        "WHERE (SELECT COUNT(*) FROM listing_dups o WHERE o.group_id = d.group_id "
        "       AND ((d.flat_id IS NULL AND g.kind = 'same') OR o.flat_id = d.flat_id)) >= 2 "
        "ORDER BY l.status = 'active' DESC, l.id DESC").fetchall()
    return [dict(r) for r in rows]


def cuts(household=None) -> dict:
    """The default hard cuts of the page, from the household (household.thresholds("display"),
    docs/ARCHITECTURE.md §5.3): rent, surface, rooms, furnished, and the max_minutes of the main driving destination
    (`drive_max`). A key at None cuts nothing."""
    from .. import household as household_mod
    h = household or household_mod.load()
    t = household_mod.thresholds("display", h)
    drive = h.primary("drive")
    out = {"rent_max": t.get("rent_max"), "surface_min": t.get("surface_min"), "rooms_min": t.get("rooms_min"),
           "drive_max": (t.get("max_minutes") or {}).get(drive["id"]) if drive else None,
           "furnished": bool(t.get("furnished", False))}
    if h.kind == "buy":                     # a purchase (docs/ARCHITECTURE.md §10.3): its price ceiling, no rental cut
        out.update(kind="buy", price_max=t.get("price_max"), rent_max=None, furnished=True)
    return out


def eligible(conn, household=None) -> list[dict]:
    """Active listings inside the default hard cuts (`cuts`), grouped or not: all their photos are looked at too (a
    floor plan is usually among the last ones). Rent with charges: stated, or estimated (rentest); an unknown surface,
    room count or drive never excludes; a furnished flat does unless the household accepts one.
    A purchase (§10.3): only the sales, inside its price ceiling (an unknown price never excludes); a rental
    household only the rentals (every row written before sales were supported)."""
    from .. import deal
    from ..rentest import ChargesModel
    cut = cuts(household)
    kind = cut.get("kind", "rent")
    model = ChargesModel.from_conn(conn)
    from .adkind import wanted_ids
    wanted = wanted_ids(conn)
    out = []
    for r in conn.execute(
            "SELECT l.id, l.source, l.source_id, l.status, l.photos, l.detail_fetched_at, l.insee, l.postal_code, l.rent_cc, l.rent_hc, "
            "l.charges, l.surface, l.rooms, l.furnished, l.city, json_extract(f.data, '$.workplace.drive_min') AS drive, "
            "l.deal AS _deal, l.price AS _price "
            "FROM listings l LEFT JOIN features f ON f.listing_id = l.id WHERE l.status = 'active' ORDER BY l.id DESC"):
        if r["id"] in wanted:               # "demandes de location" (features/adkind.py): no photo download
            continue
        l = dict(r)
        sale = {"deal": l.pop("_deal"), "price": l.pop("_price")}
        if deal.of(sale) != kind:           # the other kind of search: never looked at
            continue
        if kind == "buy":
            rent = None
            if cut.get("price_max") is not None and sale["price"] is not None and sale["price"] > cut["price_max"]:
                continue
        else:
            try:
                rent = model.rent(l)
            except Exception:  # noqa: BLE001
                rent = l["rent_cc"]
        if (cut["rent_max"] is not None and rent is not None and rent > cut["rent_max"]) \
                or (cut["surface_min"] is not None and l["surface"] is not None and l["surface"] < cut["surface_min"]) \
                or (cut["rooms_min"] is not None and l["rooms"] is not None and l["rooms"] < cut["rooms_min"]) \
                or (not cut["furnished"] and l["furnished"] == 1) \
                or (cut["drive_max"] is not None and isinstance(l["drive"], (int, float)) and l["drive"] > cut["drive_max"]):
            continue
        out.append(l)
    return out


def watched(conn, household=None) -> list[dict]:
    """Every listing whose photos are looked at: those sharing a flat (`targets`), then the eligible ones."""
    out = targets(conn)
    seen = {l["id"] for l in out}
    return out + [l for l in eligible(conn, household) if l["id"] not in seen]


def _store(conn, listing_id: int, url: str, fp: dict | None, state: str | None = None) -> None:
    fp = fp or {}
    conn.execute("INSERT OR REPLACE INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, "
                 "checked_at) VALUES (?,?,?,?,?,?,?,?,COALESCE((SELECT generic FROM photo_gallery WHERE listing_id=? AND url=?), 0),?)",
                 (listing_id, url, state or fp.get("state") or FAILED, fp.get("phash"), fp.get("vhash"), fp.get("width"),
                  fp.get("height"), fp.get("bytes"), listing_id, url, utcnow()))


def stale_rows(conn, cfg) -> list[tuple[int, str]]:
    """(listing id, url) of the rows of `photo_gallery` that no longer name a photo of their listing: its gallery
    changed (photos replaced on the site, uploaded files moved away) or the listing is gone. `merge` and `arrange`
    never read them (they go by the listing's current photos); `refresh` deletes them."""
    have: dict[int, list[str]] = {}
    for r in conn.execute("SELECT listing_id, url FROM photo_gallery"):
        have.setdefault(r["listing_id"], []).append(r["url"])
    out = []
    for r in conn.execute("SELECT id, source, source_id, photos, detail_fetched_at FROM listings"):
        urls = have.pop(r["id"], None)
        if not urls:
            continue
        if r["source"] in CAPTURE_SOURCES:
            now = {p["rel"] for p in local_photos(cfg, r["source"], r["source_id"], photos=r["photos"],
                                                  ad_seen=bool(r["detail_fetched_at"]))}
        else:
            try:
                now = {u for u in json.loads(r["photos"] or "[]") if isinstance(u, str)}
            except ValueError:
                continue                    # unreadable list: nothing is judged
        out += [(r["id"], u) for u in urls if u not in now]
    return out + [(i, u) for i, urls in have.items() for u in urls]


def prune(conn, cfg) -> int:
    """Delete the stale rows (`stale_rows`). The answers about a FILE (`photo_kind_ai`, `photo_crop_pairs`) are kept:
    a photo that comes back is not looked at again by the model."""
    gone = stale_rows(conn, cfg)
    conn.executemany("DELETE FROM photo_gallery WHERE listing_id=? AND url=?", gone)
    conn.commit()
    return len(gone)


def mark_generic(conn, rule: Rule) -> int:
    """Flag the pictures seen in several communes (same test as the duplicate detection, over every fingerprint
    known: the first photos of every listing and the whole galleries of the grouped ones). Returns the flags changed."""
    seen: dict[int, set] = {}
    place = {r["id"]: r["insee"] or r["postal_code"] or f"?{r['id']}" for r in conn.execute("SELECT id, insee, postal_code FROM listings")}
    rows = conn.execute("SELECT listing_id, url, phash, generic FROM photo_gallery WHERE phash IS NOT NULL").fetchall()
    for r in rows:
        seen.setdefault(int(r["phash"], 16), set()).add(place.get(r["listing_id"]))
    for r in conn.execute("SELECT listing_id, phash FROM photo_hashes WHERE phash IS NOT NULL"):
        seen.setdefault(int(r["phash"], 16), set()).add(place.get(r["listing_id"]))
    generic = [h for h, where in seen.items() if len(where) >= rule.generic_min_communes]
    changed = []
    for r in rows:
        h = int(r["phash"], 16)
        g = 1 if any((h ^ x).bit_count() <= rule.generic_max_hamming for x in generic) else 0
        if g != r["generic"]:
            changed.append((g, r["listing_id"], r["url"]))
    conn.executemany("UPDATE photo_gallery SET generic=? WHERE listing_id=? AND url=?", changed)
    conn.commit()
    return len(changed)


def refresh(conn, cfg, fetch: bool = True, budget: int | None = None, retry_failed: bool = False, session=None,
            sleep=time.sleep, pause: float | None = None, workers: int | None = None, progress=None) -> dict:
    """Look at every photo of the watched listings (`watched`: those sharing a flat, and the active ones inside the
    default hard cuts) not looked at yet, and store its row of `photo_gallery`.
    Uploaded pictures (leboncoin / seloger) and files already in the photo cache: read, no network. The others
    (collected sources, allowed hosts only): downloaded when `fetch`, at most `budget` photos (None: no limit), one
    request at a time per host with `pause` seconds between two, `workers` hosts at a time. Each photo is tried
    once (`retry_failed`: the failed ones again). Commits as it goes: never a long write transaction."""
    conf = cfg.raw.get("dedup", {})
    rule = Rule.from_config(cfg.raw)
    pause = float(conf.get("gallery_pause_seconds", 0.5)) if pause is None else pause
    workers = int(conf.get("gallery_workers", 3)) if workers is None else workers
    ensure_table(conn)
    conn.commit()
    pruned = prune(conn, cfg)
    have: dict[int, dict[str, str]] = {}
    for r in conn.execute("SELECT listing_id, url, state FROM photo_gallery"):
        have.setdefault(r["listing_id"], {})[r["url"]] = r["state"]
    stats = {"listings": 0, "flats_listings": 0, "local": 0, "cached": 0, "fetched": 0, "failed": 0, "gone": 0,
             "left": 0, "never": 0, "over_cap": 0, "pruned": pruned}
    queue: list[tuple[dict, str]] = []
    todo = watched(conn, getattr(cfg, "household", None))
    stats["flats_listings"] = len(todo)
    for l in todo:
        done = have.get(l["id"], {})
        touched = False

        def wanted(u, done=done):
            return u not in done or (retry_failed and done[u] == FAILED)
        if l["source"] in CAPTURE_SOURCES:
            files = local_photos(cfg, l["source"], l["source_id"], photos=l["photos"], ad_seen=bool(l["detail_fetched_at"]))
            stats["over_cap"] += max(0, len(files) - rule.max_photos)
            for p in files[:rule.max_photos]:
                if wanted(p["rel"]):
                    _store(conn, l["id"], p["rel"], fingerprint(p["path"]))
                    stats["local"] += 1
                    touched = True
        else:
            try:
                urls = [u for u in json.loads(l["photos"] or "[]") if isinstance(u, str) and u.startswith(("http://", "https://"))]
            except ValueError:
                urls = []
            stats["over_cap"] += max(0, len(urls) - rule.max_photos)
            for u in urls[:rule.max_photos]:
                if not triable(l["source"], u):
                    stats["never"] += 1
                    continue
                if not wanted(u):
                    continue
                f = cached_file(cfg, l["id"], u)
                if isinstance(f, Path):
                    _store(conn, l["id"], u, fingerprint(f))
                    stats["cached"] += 1
                    touched = True
                elif f is False and u not in done:
                    _store(conn, l["id"], u, None, FAILED)
                    stats["failed"] += 1
                    touched = True
                else:
                    queue.append((l, u))
        if touched:
            stats["listings"] += 1
            conn.commit()
    if not fetch:
        stats["left"] = len(queue)
    elif queue:
        take = queue if budget is None else queue[:max(0, budget)]
        stats["left"] = len(queue) - len(take)
        by_host: dict[str, list[tuple[dict, str]]] = {}
        for l, u in take:
            by_host.setdefault(urlsplit(u).netloc.lower(), []).append((l, u))
        if session is None:
            import requests
            make_session = requests.Session
        else:
            make_session = lambda: session  # noqa: E731

        def host_job(items, first):
            s, out = make_session(), []
            for k, (l, u) in enumerate(items):
                if k or not first:
                    sleep(pause)
                f, state = download(cfg, l["id"], u, session=s)
                out.append((l["id"], u, fingerprint(f) if f is not None else None, state))
            return out
        n_done, first = 0, True
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            # host lists are cut in slices so that the rows are written (and the progress shown) as the work goes
            while by_host:
                futures = {h: pool.submit(host_job, v[:SLICE], first) for h, v in by_host.items()}
                first = False
                for h, fut in futures.items():
                    for lid, u, fp, state in fut.result():
                        if fp is None and state == OK:
                            state = FAILED                      # downloaded, but not a picture that can be read
                        _store(conn, lid, u, fp, None if fp is not None else state)
                        stats["fetched" if fp is not None else ("gone" if state == GONE else "failed")] += 1
                        n_done += 1
                    conn.commit()
                    by_host[h] = by_host[h][SLICE:]
                    if not by_host[h]:
                        del by_host[h]
                if progress:
                    progress(n_done, len(take))
    stats["generic_changed"] = mark_generic(conn, rule)
    return stats


# ---- crops: the second-stage comparison (cropmatch), once per pair of photos of one flat ------------------------------
def refresh_crops(conn, cfg, budget: int | None = None, progress=None) -> dict:
    """Compare, with `cropmatch`, the photos of each flat published several times that the fingerprints call
    different: pairs of two DIFFERENT publications only, both fingerprinted, neither generic, files held here. Each
    pair is looked at once per `cropmatch.VERSION` (table `photo_crop_pairs`, positive or not); at most `budget`
    pairs in this pass (None: all). No network. Commits flat by flat."""
    from . import cropmatch
    stats = {"flats": 0, "pairs": 0, "same": 0, "left": 0, "seconds": 0.0}
    try:
        cropmatch._cv()[0].setNumThreads(int(cfg.raw.get("dedup", {}).get("gallery_crop_threads", 4)))
    except Exception as e:  # noqa: BLE001  OpenCV missing: the galleries stay as the fingerprints make them
        log.warning("crop comparison skipped (%s)", type(e).__name__)
        return {**stats, "skipped": True}
    rule = Rule.from_config(cfg.raw)
    conn.executescript(DDL)
    done = {(r["a"], r["b"]) for r in conn.execute("SELECT a, b FROM photo_crop_pairs WHERE version = ?", (cropmatch.VERSION,))}
    rows = load_rows(conn) or {}
    flats: dict[tuple, list[dict]] = {}
    flat_of = {r["listing_id"]: (r["group_id"], r["flat_id"] if r["kind"] != "same" else None) for r in conn.execute(
        "SELECT d.listing_id, d.group_id, d.flat_id, g.kind FROM listing_dups d JOIN dup_groups g ON g.group_id = d.group_id")}
    for l in targets(conn):
        flats.setdefault(flat_of[l["id"]], []).append(l)
    t0 = time.monotonic()
    for members in flats.values():
        items = []
        for l in members:
            have = rows.get(l["id"], {})
            for u, r in have.items():
                if r["state"] == OK and r["h"] is not None and not r["generic"]:
                    items.append((l, u, r, photo_id(r)))
        todo = []
        for i, (la, ua, ra, pa) in enumerate(items):
            for lb, ub, rb, pb in items[i + 1:]:
                if la["id"] == lb["id"] or pa == pb or same_photo(ra, rb, rule):
                    continue
                key = (pa, pb) if pa < pb else (pb, pa)
                if key not in done:
                    done.add(key)
                    todo.append((key, (la, ua), (lb, ub)) if pa < pb else (key, (lb, ub), (la, ua)))
        if not todo:
            continue
        if budget is not None and stats["pairs"] >= budget:
            stats["left"] += len(todo)
            continue
        if budget is not None and stats["pairs"] + len(todo) > budget:
            stats["left"] += len(todo) - (budget - stats["pairs"])
            todo = todo[:budget - stats["pairs"]]
        feats: dict[tuple, dict | None] = {}

        def feat(l, u):
            k = (l["id"], u)
            if k not in feats:
                f = local_file(cfg, l, u)
                feats[k] = cropmatch.features(f) if f is not None else None
            return feats[k]
        now, found = utcnow(), []
        for key, (la, ua), (lb, ub) in todo:          # the slow part first, nothing written meanwhile (no lock held)
            v = cropmatch.compare(feat(la, ua), feat(lb, ub))
            found.append((*key, cropmatch.VERSION, int(v["same"]), v["why"], v["inliers"], v["cover"], v["spread"], v["dh"], v["dv"],
                          v["ncc"], v["scale"], v["fov"], now))
            stats["pairs"] += 1
            stats["same"] += int(v["same"])
        conn.executemany("INSERT OR REPLACE INTO photo_crop_pairs(a, b, version, same, why, inliers, cover, spread, dh, dv, ncc, scale, "
                         "fov, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", found)
        stats["flats"] += 1
        conn.commit()
        if progress:
            progress(stats["pairs"], None)
    stats["seconds"] = round(time.monotonic() - t0, 1)
    return stats


# ---- kinds: plan, logo, ... (photokind), once per photo -----------------------------------------------------------------
_KIND_SELECT = ("SELECT g.listing_id, g.url, g.phash, g.vhash, g.width, g.height, g.bytes, l.source, l.source_id, l.photos, "
                "l.detail_fetched_at FROM photo_gallery g JOIN listings l ON l.id = g.listing_id ")


def _plans_to_read(conn, rule: Rule) -> list[dict]:
    """The floor plans named by the statistics alone (nothing read on them yet) that sit in a gallery (a listing's, or
    a duplicate group's) holding at least two DISTINCT plans."""
    group = {r["listing_id"]: r["group_id"] for r in conn.execute("SELECT listing_id, group_id FROM listing_dups")}
    galleries: dict[tuple, list[dict]] = {}
    for r in conn.execute(_KIND_SELECT.replace(" FROM ", ", g.kind_by, g.kind_info FROM ", 1) + "WHERE g.state = 'ok' AND g.kind = 'plan'"):
        r = dict(r)
        key = ("g", group[r["listing_id"]]) if r["listing_id"] in group else ("l", r["listing_id"])
        galleries.setdefault(key, []).append(r)
    out = []
    for plans in galleries.values():
        distinct: list[int] = []
        for r in plans:
            h = int(r["phash"], 16)
            if all((h ^ x).bit_count() > rule.max_hamming for x in distinct):
                distinct.append(h)
        if len(distinct) >= 2:
            out += [r for r in plans if r["kind_by"] == "rule" and not r["kind_info"]]
    return out


def refresh_kinds(conn, cfg, ai_budget: int | None = 0, ask=None, workers: int = 4, progress=None) -> dict:
    """Name the kind of every fingerprinted photo not named yet under `photokind.VERSION`: the image statistics
    first (an ordinary photo, or a floor plan beyond doubt: final, the model is not asked). For the uncertain band
    only (what the statistics cannot name), and for the plans of a gallery holding several distinct plans (to read
    what they print): the model's answer about that FILE when there is one (`photo_kind_ai`), else at most
    `ai_budget` calls now (None: no limit, 0: none), `workers` at a time; only the image is sent. An uncertain
    picture without an answer stays unnamed (it keeps its place) and is tried again at the next pass. A "plan" the
    model was not sure of is kept a photo. No other network use."""
    from concurrent.futures import ThreadPoolExecutor
    from . import photokind
    stats = {"photos": 0, "rule": 0, "ai_cached": 0, "asked": 0, "plans": 0, "left": 0, "stopped": None}
    ensure_table(conn)
    try:
        photokind._cv()[0].setNumThreads(1)
    except Exception as e:  # noqa: BLE001
        log.warning("photo kinds skipped (%s)", type(e).__name__)
        return {**stats, "skipped": True}
    todo = [dict(r) for r in conn.execute(
        _KIND_SELECT + "WHERE g.state = 'ok' AND g.phash IS NOT NULL AND (g.kind_version IS NULL OR g.kind_version <> ?)",
        (photokind.VERSION,))]
    answers = {r["pid"]: (r["kind"], bool(r["sure"]), r["info"]) for r in conn.execute(
        "SELECT pid, kind, sure, info FROM photo_kind_ai WHERE version = ?", (photokind.VERSION,))}

    rule = Rule.from_config(cfg.raw)

    def pid_of(r):
        return photo_id({"h": int(r["phash"], 16), "v": int(r["vhash"], 16) if r["vhash"] else 0, "w": r["width"], "ht": r["height"],
                         "bytes": r["bytes"]})

    def look(r):
        f = local_file(cfg, {"id": r["listing_id"], "source": r["source"], "source_id": r["source_id"], "photos": r["photos"],
                             "detail_fetched_at": r["detail_fetched_at"]}, r["url"])
        return f, (photokind.measures(f) if f is not None else None)

    def write(r, kind, by, info=None, final=True):
        conn.execute("UPDATE photo_gallery SET kind=?, kind_by=?, kind_version=?, kind_info=? WHERE listing_id=? AND url=?",
                     (kind, by, photokind.VERSION if final else None, info, r["listing_id"], r["url"]))
        stats["plans"] += kind == "plan" and final

    def settle(r, pid):
        kind, sure, info = answers[pid]
        ok = kind != "plan" or sure
        if not ok and r.get("kind_by") == "rule":      # a plan by the statistics, the model hesitated: it stays one, not read
            write(r, "plan", "rule+ai")
        else:
            write(r, kind if ok else "photo", "ai" if ok else "ai-unsure", info if ok and kind == "plan" else None)
    waiting: dict[str, tuple] = {}             # photo id -> (file, [rows]) of the candidates to ask about
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        looked = list(pool.map(look, todo))            # the slow part first, nothing written meanwhile (no lock held)
        for r, (f, m) in zip(todo, looked):
            stats["photos"] += 1
            if f is None or m is None:
                continue                                # file gone: stays to do
            kind = photokind.by_rule(m)
            if kind == "photo":
                write(r, kind, "rule")
                stats["rule"] += 1
                continue
            pid = pid_of(r)
            if pid in answers:                          # this file was shown to the model before (another listing's copy)
                settle(r, pid)
                stats["ai_cached"] += 1
            elif kind == "plan":                        # a plan beyond doubt by the statistics: the model is not asked
                write(r, "plan", "rule")
                stats["rule"] += 1
            else:                                       # the uncertain band
                waiting.setdefault(pid, (f, []))[1].append(r)
        conn.commit()
        # ... and the plans named by the statistics in a gallery that holds SEVERAL distinct plans: the model reads
        # what they print (surface, rooms, lot), which is what tells this dwelling's plan from the others'
        for r in _plans_to_read(conn, rule):
            pid = pid_of(r)
            if pid in answers:
                settle(r, pid)
                stats["ai_cached"] += 1
            elif pid not in waiting:
                f = local_file(cfg, {**r, "id": r["listing_id"]}, r["url"])
                if f is not None:
                    waiting[pid] = (f, [r])
            elif r not in waiting[pid][1]:
                waiting[pid][1].append(r)
        conn.commit()
        pids = list(waiting)
        take = pids if ai_budget is None else pids[:max(0, ai_budget)]
        stats["left"] = len(pids) - len(take)
        if take:
            from ..enrich import EnrichStop
            ask = ask or photokind.ask

            def one(pid):
                try:
                    return pid, ask(cfg, waiting[pid][0])
                except EnrichStop as e:
                    return pid, e
            for n, (pid, a) in enumerate(pool.map(one, take)):
                if isinstance(a, Exception):
                    stats["stopped"] = str(a)[:200]
                    stats["left"] += 1
                    continue
                if a is None:
                    stats["left"] += 1                  # failed call: next pass
                    continue
                stats["asked"] += 1
                info = json.dumps(a["info"], ensure_ascii=False) if a.get("info") and any(v is not None for v in a["info"].values()) else None
                answers[pid] = (a["kind"], a["sure"], info)
                conn.execute("INSERT OR REPLACE INTO photo_kind_ai(pid, version, kind, sure, model, checked_at, info) VALUES (?,?,?,?,?,?,?)",
                             (pid, photokind.VERSION, a["kind"], int(a["sure"]), a.get("model"), utcnow(), info))
                for r in waiting[pid][1]:
                    settle(r, pid)
                conn.commit()
                if progress and n % 20 == 19:
                    progress(n + 1, len(take))
    conn.commit()
    return stats
