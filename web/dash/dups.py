"""Review of the duplicate detection ("Doublons à vérifier"): api/dups/*.

The pairs to review and the decisions live in the main database (tables `dup_candidates`, `dup_decisions`, see
app/SCHEMA.md "Review of the doubtful pairs"); everything about them is done by the backend module
`appart.dupreview`. This router only checks the input, names the listings by their dashboard key
(`source:source_id`) and asks the server to forget its cached listings after a decision, so the page shows the new
groups at once. It is the only place of the dashboard that writes to the main database.

    app.include_router(dups.make_router(forget_cache))
"""
from __future__ import annotations

import io
import os
import sqlite3
import threading
from collections import OrderedDict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from . import adapter, auth
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from .auth import Actor

DECISIONS = ("same", "different", "lots")
AI_DECIDERS = ("claude",)                     # an automatic reviewer: the backend never lets it replace a human decision
CLASS_ORDER = {"uncertain": 0, "near_miss": 1, "probable": 2}
BUSY = Bi("La base est occupée par la collecte. Réessayez dans un instant.",
          "The database is busy with the collection. Try again in a moment.")
_lock = threading.Lock()                      # one decision at a time in this process


class DecisionIn(BaseModel):
    a: str = Field(min_length=3, max_length=330)          # listing key, source:source_id
    b: str = Field(min_length=3, max_length=330)
    decision: str
    profile: str | None = None            # only repeats the member of the session (§3.4)
    note: str | None = Field(default=None, max_length=500)


class ChangeIn(BaseModel):
    decision: str
    profile: str | None = None            # only repeats the member of the session (§3.4)
    note: str | None = Field(default=None, max_length=500)


class SeparateIn(BaseModel):
    key: str = Field(min_length=3, max_length=330)        # the publication that is not the same flat as its group
    profile: str | None = None            # only repeats the member of the session (§3.4)
    note: str | None = Field(default=None, max_length=500)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dedup_config() -> dict:
    """The `[dedup]` settings of the backend. APPART_DEDUP_FORCE=1 (tests) ignores its kill switch."""
    from appart.config import load_config
    raw = {"dedup": dict(load_config().raw.get("dedup", {}))}
    if os.environ.get("APPART_DEDUP_FORCE"):
        raw["dedup"]["enabled"] = True
    return raw


def _archive_days():
    """`[dedup] review_archive_days`: a pending pair whose two listings were removed that long ago leaves the queue."""
    try:
        return float(dedup_config()["dedup"].get("review_archive_days", 7))
    except Exception:  # noqa: BLE001
        return 7.0


def _open():
    path = adapter.main_db_path()
    if not path.exists():
        raise HTTPException(503, Bi("Pas encore de base de données.", "No database yet."))
    from appart import dupreview
    try:
        return dupreview, dupreview.connect(path)
    except sqlite3.Error as e:                    # locked by the collector, or not readable at all
        raise HTTPException(503, BUSY) from e


def _listing_id(conn, key: str) -> int:
    source, _, source_id = key.partition(":")
    row = conn.execute("SELECT id FROM listings WHERE source=? AND source_id=?", (source, source_id)).fetchone()
    if row is None:
        raise HTTPException(404, Bi(f"annonce introuvable : {key}", f"listing not found: {key}"))
    return row["id"]


def _public(d: dict) -> dict:
    return {k: d.get(k) for k in ("id", "decision", "decided_by", "decided_at", "note", "class_at", "rule_at", "a_key", "b_key")}


def _groups(conn) -> tuple[dict, dict]:
    """(listing id -> group id, group id -> kind) as stored now."""
    try:
        return ({r["listing_id"]: r["group_id"] for r in conn.execute("SELECT listing_id, group_id FROM listing_dups")},
                {r["group_id"]: r["kind"] for r in conn.execute("SELECT group_id, kind FROM dup_groups")})
    except sqlite3.OperationalError:
        return {}, {}


def _touched(before: tuple[dict, dict], after: tuple[dict, dict]) -> set[int]:
    """Listings whose card changes: they moved, or they belong to a group that gained, lost or changed kind."""
    (b, kb), (a, ka) = before, after
    moved = {i for i in set(b) | set(a) if b.get(i) != a.get(i)}
    gb = {b[i] for i in moved if i in b} | {g for g in kb if g in ka and ka[g] != kb[g]}
    ga = {a[i] for i in moved if i in a} | {g for g in ka if g in kb and ka[g] != kb[g]}
    return moved | {i for i, g in b.items() if g in gb} | {i for i, g in a.items() if g in ga}


def _changed(ids: set[int]) -> list[dict] | None:
    """The new `dup_group` / `dup` of the listings a decision touched, in the page's shape, so the page regroups its
    cards without waiting for the whole list to be read again. None when too many moved (the page reloads)."""
    if len(ids) > 60:
        return None
    from appart import readlayer
    out = []
    for i in sorted(ids):
        l = readlayer.get_listing(i, adapter.main_db_path())
        if l is not None:
            d = adapter.adapt(l)
            out.append({"key": d["key"], "dup_group": d["dup_group"], "dup": d["dup"], **adapter.merged_slim(d)})   # + the size of the flat's merged gallery, which follows the groups
    return out


# ---- complete cases: both listings as the page shows them, read straight from the database (a few ms each) and kept
# while the row does not change. The page never has to wait for the whole list (several seconds) to show a case.
SIDE_KEYS = ("key", "source", "origin", "url", "title", "rent", "rent_basis", "total_cost_month", "total_cost_complete", "surface", "rooms",
             "floor", "city", "postal_code", "address", "loc_basis", "loc_precision_m", "agency", "published_at", "first_seen", "status",
             "description", "thumbnail_url")
SALE_SIDE_KEYS = ("deal", "price", "price_m2")            # added for a sale only: a rental's side is unchanged
THUMB_WIDTH = 640
_sides: OrderedDict = OrderedDict()           # listing id -> (stamp, side)
_thumbs: OrderedDict = OrderedDict()          # (path, mtime) -> JPEG bytes
_cache_lock = threading.Lock()


def _var_dir():
    return adapter.main_db_path().resolve().parent


def _local(listing: dict) -> list[dict]:
    from appart import dupreview
    try:
        return dupreview.local_photos(_var_dir(), listing["source"], listing["source_id"], listing["id"])
    except Exception:  # noqa: BLE001  no local copy: the page shows the original addresses
        return []


def side_of(conn, listing_id: int) -> dict | None:
    """One listing as the review page shows it: the fields of `SIDE_KEYS` and `photos`, each
    {"src": address for the full picture, "thumb": small local copy served by api/dups/thumb, or null,
     "match": the address the fingerprints know it by}."""
    row = conn.execute("SELECT updated_at, last_seen_at, status FROM listings WHERE id=?", (listing_id,)).fetchone()
    if row is None:
        return None
    stamp = tuple(row)
    with _cache_lock:
        hit = _sides.get(listing_id)
        if hit and hit[0] == stamp:
            _sides.move_to_end(listing_id)
            return hit[1]
    from appart import readlayer
    l = readlayer.get_listing(listing_id, adapter.main_db_path())
    if l is None:
        return None
    d = adapter.adapt(l)
    side = {k: d.get(k) for k in SIDE_KEYS}
    if d.get("deal") == "buy":                              # a sale (docs/ARCHITECTURE.md §10.1): its price, no rent
        side.update({k: d.get(k) for k in SALE_SIDE_KEYS})
    local = _local(l)
    by_url = {p["url"]: n for n, p in enumerate(local) if p.get("url")}
    photos, seen = [], set()
    if local and local[0].get("rel"):                       # leboncoin / seloger: only the copies the owner's browser sent
        for n, p in enumerate(local):
            photos.append({"src": p["rel"], "thumb": f"api/dups/thumb/{listing_id}/{n}", "match": p["rel"]})
    else:
        for u in d.get("photos") or []:
            if u not in seen:
                seen.add(u)
                photos.append({"src": u, "thumb": f"api/dups/thumb/{listing_id}/{by_url[u]}" if u in by_url else None, "match": u})
    if not photos and d.get("thumbnail_url"):
        photos.append({"src": d["thumbnail_url"], "thumb": None, "match": d["thumbnail_url"]})
    side["photos"] = photos
    with _cache_lock:
        _sides[listing_id] = (stamp, side)
        while len(_sides) > 600:
            _sides.popitem(last=False)
    return side


def _thumb(listing_id: int, n: int) -> bytes | None:
    """Picture n of the local copies of a listing, at most THUMB_WIDTH wide, as JPEG."""
    path = adapter.main_db_path()
    if not path.exists():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT id, source, source_id FROM listings WHERE id=?", (listing_id,)).fetchone()
    finally:
        conn.close()
    local = _local(dict(row)) if row is not None else []
    if not 0 <= n < len(local):
        return None
    file = local[n]["path"]
    key = (str(file), file.stat().st_mtime_ns)
    with _cache_lock:
        if key in _thumbs:
            _thumbs.move_to_end(key)
            return _thumbs[key]
    from PIL import Image
    with Image.open(file) as im:
        im = im.convert("RGB")
        im.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 2))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=72, optimize=True)
    data = buf.getvalue()
    with _cache_lock:
        _thumbs[key] = data
        while len(_thumbs) > 400:
            _thumbs.popitem(last=False)
    return data


def make_router(forget_cache=lambda: None) -> APIRouter:
    router = APIRouter()

    def need(actor: Actor, profile: str | None, decision: str | None = None) -> str:
        """The member deciding: the session's (the automatic reviewer writes with dupreview, never through here)."""
        if profile in AI_DECIDERS:
            raise HTTPException(422, Bi(f"profil inconnu: {profile}", f"unknown profile: {profile}"))
        who = auth.own_profile(actor, profile)
        if decision is not None and decision not in DECISIONS:
            raise HTTPException(422, Bi(f"décision inconnue: {decision}", f"unknown decision: {decision}"))
        return who

    def write(fn):
        """Run fn(dupreview, conn) -> (decisions, extra), group again, forget the cached listings."""
        with _lock:
            dupreview, conn = _open()
            try:
                before = _groups(conn)
                decisions, extra = fn(dupreview, conn)
                res = dupreview.apply(conn, dedup_config(), _now())
                out = dupreview.outcome(res, decisions[-1] if decisions else None)
                counts = dupreview.queue(conn, _archive_days())["counts"]
                touched = _touched(before, _groups(conn))
            except sqlite3.OperationalError as e:
                raise HTTPException(503, BUSY) from e
            except ValueError as e:
                refused = type(e).__name__ == "Superseded"       # an automatic reviewer against a human decision
                raise HTTPException(409 if refused else 422, Bi("décision prise par une personne : elle ne peut pas être remplacée automatiquement",
                                                                      "decision made by a person: it cannot be replaced automatically") if refused else str(e)) from e
            finally:
                conn.close()
        forget_cache()
        try:
            changed = _changed(touched)
        except Exception:  # noqa: BLE001  the page then reloads its list
            changed = None
        return {"decisions": [_public(d) for d in decisions], "outcome": out, "counts": counts, "changed": changed, **extra}

    @router.get("/api/dups/cases")
    def cases(state: str = "pending", offset: int = 0, limit: int = 50, full: int = 0):
        """The pairs to review (`state=pending`: uncertain first, then near misses, then probable; inside a class the
        backend's review order) or the decisions taken (`state=decided`, newest first), by pages. The page sorts the
        pending ones again with what it knows (the flats that pass the cuts first). `full=1`: each side also carries
        its complete `listing` (see `side_of`), for pages of about 10 cases."""
        if state not in ("pending", "decided"):
            raise HTTPException(422, "state: pending ou decided")
        offset, limit = max(0, offset), max(1, min(limit, 200))
        dupreview, conn = _open()
        try:
            q = dupreview.queue(conn, _archive_days())
            rows = q[state]
            if state == "pending":             # archived pairs (both listings long removed) last
                rows = sorted(rows, key=lambda c: (bool(c.get("archived")), CLASS_ORDER.get(c["class"], 9), -(c["score"] or 0), c["a"]["id"], c["b"]["id"]))
            page = rows[offset:offset + limit]
            if full:
                page = [{**c, "a": {**c["a"], "listing": side_of(conn, c["a"]["id"])}, "b": {**c["b"], "listing": side_of(conn, c["b"]["id"])}}
                        for c in page[:50]]
        except sqlite3.Error as e:
            raise HTTPException(503, BUSY) from e
        finally:
            conn.close()
        return {"state": state, "total": len(rows), "offset": offset, "limit": limit, "counts": q["counts"], "cases": page}

    @router.get("/api/dups/sides")
    def sides(keys: str):
        """Complete listings (see `side_of`) for up to 40 keys separated by "|": what the page preloads for the next
        cases, in the order it will show them. {key: side | null}."""
        wanted = [k for k in keys.split("|") if k][:40]
        dupreview, conn = _open()
        try:
            out = {}
            for k in wanted:
                source, _, source_id = k.partition(":")
                row = conn.execute("SELECT id FROM listings WHERE source=? AND source_id=?", (source, source_id)).fetchone()
                out[k] = side_of(conn, row["id"]) if row is not None else None
            return {"sides": out}
        except sqlite3.Error as e:
            raise HTTPException(503, BUSY) from e
        finally:
            conn.close()

    @router.get("/api/dups/thumb/{listing_id}/{n}")
    def thumb(listing_id: int, n: int):
        """A small JPEG of a picture this server already holds (photo cache, or copies sent by the owner's browser).
        Never a request to another host."""
        try:
            data = _thumb(listing_id, n)
        except Exception:  # noqa: BLE001  unreadable file
            data = None
        if data is None:
            raise HTTPException(404, Bi("photo inconnue", "unknown photo"))
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

    @router.get("/api/dups/count")
    def count():
        """Counts for the header badge. Without a database: zeros and `db: false` (asked by every page load, so it
        never answers with an error for that)."""
        nothing = {"probable": 0, "uncertain": 0, "near_miss": 0, "to_review": 0, "decided": 0, "conflicts": 0, "archived": 0, "by_claude": 0, "db": False}
        if not adapter.main_db_path().exists():
            return nothing
        try:
            dupreview, conn = _open()
        except (HTTPException, sqlite3.Error):
            return nothing
        try:
            return dupreview.queue(conn, _archive_days())["counts"]
        except sqlite3.Error:
            return nothing
        finally:
            conn.close()

    @router.post("/api/dups/decisions")
    def decide(body: DecisionIn, actor: Actor = Depends(auth.current_actor)):
        """Decide one pair (also a pair that was never proposed: "Signaler un doublon"). Deciding a pair again
        replaces its decision."""
        who = need(actor, body.profile, body.decision)
        if body.a == body.b:
            raise HTTPException(422, Bi("les deux annonces sont la même", "both listings are the same one"))

        def fn(dupreview, conn):
            a, b = _listing_id(conn, body.a), _listing_id(conn, body.b)
            return [dupreview.decide(conn, a, b, body.decision, who, body.note, _now())], {}
        return write(fn)

    @router.post("/api/dups/separate")
    def separate(body: SeparateIn, actor: Actor = Depends(auth.current_actor)):
        """"Ce n'est pas le même appartement": the publication is declared different from every other publication
        of its group (one decision per pair)."""
        who = need(actor, body.profile)

        def fn(dupreview, conn):
            lid = _listing_id(conn, body.key)
            row = conn.execute("SELECT group_id FROM listing_dups WHERE listing_id=?", (lid,)).fetchone()
            others = [] if row is None else [r["listing_id"] for r in conn.execute(
                "SELECT listing_id FROM listing_dups WHERE group_id=? AND listing_id<>? ORDER BY listing_id", (row["group_id"], lid))]
            if not others:
                raise HTTPException(409, Bi("cette annonce n'est regroupée avec aucune autre", "this listing is grouped with no other"))
            previous = [_public(d) for o in others
                        if (d := conn.execute("SELECT * FROM dup_decisions WHERE a_id=? AND b_id=?", (min(lid, o), max(lid, o))).fetchone())]
            now = _now()
            return [dupreview.decide(conn, lid, o, "different", who, body.note, now) for o in others], {"previous": previous}
        return write(fn)

    @router.put("/api/dups/decisions/{decision_id}")
    def change(decision_id: int, body: ChangeIn, actor: Actor = Depends(auth.current_actor)):
        who = need(actor, body.profile, body.decision)

        def fn(dupreview, conn):
            d = dupreview.change(conn, decision_id, body.decision, who, body.note, _now())
            if d is None:
                raise HTTPException(404, Bi("décision introuvable", "decision not found"))
            return [d], {}
        return write(fn)

    @router.delete("/api/dups/decisions/{decision_id}")
    def delete(decision_id: int, profile: str | None = None, actor: Actor = Depends(auth.current_actor)):
        who = need(actor, profile)

        def fn(dupreview, conn):
            d = dupreview.revoke(conn, decision_id, by=who)
            if d is None:
                raise HTTPException(404, Bi("décision introuvable", "decision not found"))
            return [], {"deleted": _public(d)}
        return write(fn)

    return router
