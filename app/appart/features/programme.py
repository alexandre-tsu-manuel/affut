"""Lots of one new-build programme / residence: which listings belong together (SCHEMA.md, "Programmes").

Identity only (lot K): the read layer gives every lot `programme: {id, lots, listings}`. No note is pooled here: a
household that wants one judgement for the lots of a programme writes it in its own criterion (`consolidate`).

Deterministic post-step, no model call: `refresh(conn)` reads the listings, their sheets (`enrichments`, never
written here) and the duplicate groups, and rewrites the table `programmes` (one row per listing that belongs to a
programme). Run at the end of every `enrich` run and by `python -m appart.features.programme`.

Identity (conservative; `group`). Only listings that are NEW or RECENT (`is_new`: built from
`[dedup] programme_recent_year` on, or new-build / recent residence in the text or in the sheet), plus the other
publications of their flats, are linked:
  * two publications of one duplicate group (same flat, or `lots` of one programme decided by features.dedup);
  * same advertiser and commune, and the same reference stem ("45_1321_01_0004" / "45_1321_01_0012": the lot number
    is the last, short, numeric part), not farther than STEM_MAX_M when both are located;
  * same advertiser and commune, and the same street address (with a number);
  * same advertiser, both located precisely, within NEAR_M, with no different DPE class nor construction year.
A duplicate group of kind `lots` whose members are not new is a programme too (the reviewers said: lots of one
programme). Never linked: two flats of one agency that merely share a commune. A programme has at least two flats.
"""
from __future__ import annotations

import json
import math
import re

from .textrules import recency

VERSION = 2             # 2 (lot K): identity only; rows of version 1 also held a pooled note, no longer read
NEW_FROM_YEAR = 2012    # fallback of [dedup] programme_recent_year: built from that year on is a recent building
NEAR_M = 100            # same advertiser, both located precisely, this close: one residence
PRECISE_M = 50          # geo_precision_m at most this: "located precisely"
STEM_MAX_M = 1000       # same reference stem but farther apart than this: not linked

DDL = """
CREATE TABLE IF NOT EXISTS programmes (
    listing_id   INTEGER PRIMARY KEY,
    programme_id TEXT NOT NULL,          -- "prg-<smallest listing id of the programme>"
    data         TEXT NOT NULL,          -- JSON {"id", "version", "lots", "listings"} (features/programme.py `compute`)
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS programmes_by_programme ON programmes(programme_id);
"""


def new_from_year(raw: dict | None) -> int:
    """`[dedup] programme_recent_year` of Config.raw (NEW_FROM_YEAR without one)."""
    return int(((raw or {}).get("dedup") or {}).get("programme_recent_year", NEW_FROM_YEAR))


def agency_key(l: dict) -> str:
    """Advertiser name as features.dedup spells it for its programme rule: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", str(l.get("agency_name") or "").lower())


def ref_stem(reference) -> str | None:
    """The part of an advertiser's reference shared by the lots of one programme: everything before a last, short,
    numeric part ("45_1321_01_0004" -> "45_1321_01"). None when the reference has no such shape (a plain number, a
    long id, a free text): then it says nothing about a programme."""
    m = re.fullmatch(r"\s*(.+?)[\s_\-/.]+(\d{1,4})\s*", str(reference or ""))
    if not m:
        return None
    stem = re.sub(r"[^a-z0-9]+", "_", m.group(1).lower()).strip("_")
    return stem if len(stem) >= 6 and re.search(r"\d", stem) and len(re.findall(r"[a-z0-9]+", stem)) >= 2 else None


def address_key(l: dict) -> str | None:
    """A street address with a number, normalized; None for a district or residence name alone."""
    a = re.sub(r"[^a-z0-9]+", " ", str(l.get("address") or "").lower()).strip()
    return a if re.search(r"\b\d{1,4}\b", a) and len(a) >= 8 else None


def _dist_m(a: dict, b: dict) -> float | None:
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return None
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def _precise(l: dict) -> bool:
    p = l.get("geo_precision_m")
    return l.get("lat") is not None and isinstance(p, (int, float)) and p <= PRECISE_M


def is_new(l: dict, ai: dict | None = None, from_year: int = NEW_FROM_YEAR) -> bool:
    """New or recent: built from `from_year` on, or a new-build / recent residence in the text or the sheet."""
    r = recency(l, ai)
    return bool(r["new"] or (r["year"] is not None and r["year"] >= from_year))


def group(listings: list[dict], sheets: dict[int, dict] | None = None, dups: dict[int, dict] | None = None,
          kinds: dict | None = None, from_year: int = NEW_FROM_YEAR) -> dict[int, list[int]]:
    """{smallest listing id of the programme: sorted ids of its listings} (module docstring, "Identity").
    `sheets`: {listing id: ai sheet}; `dups`: {listing id: {"group_id", "flat_id"}} (listing_dups);
    `kinds`: {group_id: "same" | "lots"}; `from_year`: `new_from_year(cfg.raw)`."""
    sheets, dups, kinds = sheets or {}, dups or {}, kinds or {}
    by_id = {l["id"]: l for l in listings}
    parent = {i: i for i in by_id}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        a, b = find(a), find(b)
        if a != b:
            parent[max(a, b)] = min(a, b)

    new = {i for i, l in by_id.items() if is_new(l, sheets.get(i), from_year)}
    dup_members: dict = {}
    for i in by_id:
        if i in dups:
            dup_members.setdefault(dups[i]["group_id"], []).append(i)
    # eligible: new listings, the other publications of their duplicate groups, and every `lots` group
    eligible = set(new)
    for g, ms in dup_members.items():
        if kinds.get(g) == "lots" or any(m in new for m in ms):
            eligible.update(ms)
            for m in ms[1:]:
                union(ms[0], m)
    # same advertiser: reference stem, street address, precise position
    by_agency: dict = {}
    for i in sorted(new):
        if agency_key(by_id[i]):
            by_agency.setdefault(agency_key(by_id[i]), []).append(i)
    for ids in by_agency.values():
        for n, i in enumerate(ids):
            a = by_id[i]
            for j in ids[n + 1:]:
                b = by_id[j]
                d = _dist_m(a, b)
                same_town = a.get("insee") and a.get("insee") == b.get("insee")
                if same_town and ref_stem(a.get("reference")) and ref_stem(a.get("reference")) == ref_stem(b.get("reference")) \
                        and (d is None or d <= STEM_MAX_M):
                    union(i, j)
                elif same_town and address_key(a) and address_key(a) == address_key(b):
                    union(i, j)
                elif d is not None and d <= NEAR_M and _precise(a) and _precise(b) \
                        and not (a.get("dpe") and b.get("dpe") and a["dpe"] != b["dpe"]) \
                        and not (a.get("year_built") and b.get("year_built") and a["year_built"] != b["year_built"]):
                    union(i, j)
    out: dict[int, list[int]] = {}
    for i in sorted(eligible):
        out.setdefault(find(i), []).append(i)
    flat = lambda i: ("f", dups[i]["group_id"], dups[i].get("flat_id")) if i in dups else ("l", i)      # noqa: E731
    return {k: v for k, v in out.items() if len({flat(i) for i in v}) >= 2}


def compute(listings: list[dict], sheets: dict[int, dict], dups: dict[int, dict] | None = None,
            kinds: dict | None = None, from_year: int = NEW_FROM_YEAR) -> dict[int, dict]:
    """{listing id: {"id": "prg-<smallest id>", "version", "lots" (flats: a flat published several times counts
    once), "listings"}} for every listing that belongs to a programme."""
    dups = dups or {}
    flat = lambda i: ("f", dups[i]["group_id"], dups[i].get("flat_id")) if i in dups else ("l", i)      # noqa: E731
    out: dict[int, dict] = {}
    for ids in group(listings, sheets, dups, kinds, from_year).values():
        row = {"id": f"prg-{min(ids)}", "version": VERSION, "lots": len({flat(i) for i in ids}), "listings": len(ids)}
        out.update({i: dict(row) for i in ids})
    return out


# ---- database --------------------------------------------------------------------------
_COLUMNS = "id, source, title, description, agency_name, reference, address, insee, lat, lon, geo_precision_m, dpe, year_built"


def _load(conn) -> tuple[list[dict], dict, dict, dict]:
    def has(name: str) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None

    cols = [d[0] for d in conn.execute(f"SELECT {_COLUMNS} FROM listings LIMIT 0").description]
    listings = [dict(zip(cols, r)) for r in conn.execute(f"SELECT {_COLUMNS} FROM listings WHERE status != 'removed'")]
    sheets = {}
    if has("enrichments"):
        for lid, data in conn.execute("SELECT listing_id, data FROM enrichments WHERE status='ok' AND data IS NOT NULL"):
            sheets[lid] = json.loads(data)
    dups, kinds = {}, {}
    if has("listing_dups") and has("dup_groups"):
        dups = {r[0]: {"group_id": r[1], "flat_id": r[2]} for r in conn.execute("SELECT listing_id, group_id, flat_id FROM listing_dups")}
        kinds = {r[0]: r[1] for r in conn.execute("SELECT group_id, kind FROM dup_groups")}
    return listings, sheets, dups, kinds


def refresh(conn, now: str | None = None, from_year: int = NEW_FROM_YEAR) -> dict:
    """Recompute the table `programmes` from the listings that are not removed, their sheets and the duplicate
    groups. Writes nothing else. Returns {"programmes", "listings"}."""
    from ..db import utcnow
    conn.executescript(DDL)
    rows = compute(*_load(conn), from_year=from_year)
    now = now or utcnow()
    conn.execute("DELETE FROM programmes")
    conn.executemany("INSERT INTO programmes(listing_id, programme_id, data, updated_at) VALUES (?,?,?,?)",
                     [(i, r["id"], json.dumps(r, ensure_ascii=False), now) for i, r in sorted(rows.items())])
    conn.commit()
    return {"programmes": len({r["id"] for r in rows.values()}), "listings": len(rows)}


def load_rows(conn) -> dict[int, dict]:
    """{listing id: row} from the table; {} when it does not exist yet."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='programmes'").fetchone() is None:
        return {}
    return {r[0]: json.loads(r[1]) for r in conn.execute("SELECT listing_id, data FROM programmes")}


def load_row(conn, listing_id: int) -> dict | None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='programmes'").fetchone() is None:
        return None
    r = conn.execute("SELECT data FROM programmes WHERE listing_id=?", (listing_id,)).fetchone()
    return json.loads(r[0]) if r else None


def of(row: dict | None) -> dict | None:
    """What a listing of the read layer carries of its programme row: {"id", "lots", "listings"}; None outside any
    programme. A row of version 1 is read the same way (its pooled note is left aside)."""
    if not row:
        return None
    return {k: row.get(k) for k in ("id", "lots", "listings")}


if __name__ == "__main__":      # uv run python -m appart.features.programme [--dry]
    import sys
    from ..config import load_config
    from ..db import connect, connect_readonly
    cfg = load_config()
    year = new_from_year(cfg.raw)
    if "--dry" in sys.argv:
        ro = connect_readonly(cfg.db_path)
        rows = compute(*_load(ro), from_year=year)
        print(f"programmes (dry run): {len({r['id'] for r in rows.values()})} programmes, {len(rows)} listings")
    else:
        c = connect(cfg.db_path)
        try:
            print("programmes:", refresh(c, from_year=year))
        finally:
            c.close()
