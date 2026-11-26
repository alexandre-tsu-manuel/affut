"""Programme-level finish: one aesthetic note and one floor for the lots of one new-build programme / residence
(SCHEMA.md, "Programme finish").

Why (owners, 11/2026): three lots of one new residence, same advertiser, same finish, got three notes (0.75 / 0.80 /
0.68) only because each ad showed other photos. The finish of a programme is ONE fact: it is computed here from the
pool of what the sheets of all its lots say, and every lot carries it.

Deterministic post-step, no model call: `refresh(conn)` reads the listings, their sheets (`enrichments`, never
written here) and the duplicate groups, and rewrites the table `programmes` (one row per listing that belongs to a
programme). Run at the end of every `enrich` run and by `python -m appart.features.programme`. The read layer lays
the row over the listing's own values (`apply`), which stay in the sheet and are repeated in the row (`own`).

Identity (conservative; `group`). Only listings that are NEW or RECENT (`is_new`: built from look.RECENT_YEAR, or
new-build / recent residence in the text or in the sheet), plus the other publications of their flats, are linked:
  * two publications of one duplicate group (same flat, or `lots` of one programme decided by features.dedup);
  * same advertiser and commune, and the same reference stem ("45_1321_01_0004" / "45_1321_01_0012": the lot number
    is the last, short, numeric part), not farther than STEM_MAX_M when both are located;
  * same advertiser and commune, and the same street address (with a number);
  * same advertiser, both located precisely, within NEAR_M, with no different DPE class nor construction year.
A duplicate group of kind `lots` whose members are not new is a programme too (the reviewers said: lots of one
programme). Never linked: two flats of one agency that merely share a commune. A programme has at least two flats.

Pool (`aggregate`), per flat (a flat published several times counts once):
  * aesthetic: the median of the flats' notes of real interior photos ("photos_interieur"; a flat's note is the
    median of its publications'); without any, the median of the estimates made from the text / partial pictures;
    without any sheet, of the rule estimates. Every lot gets that score, basis "programme".
  * a flat DEVIATES only on its own evidence: its own interior photos scored at least DEVIATION away from the
    programme with a confidence of DEVIATION_CONFIDENCE or more (a show flat against a raw one): it keeps its own
    note, and the note says so.
  * floor: the floor types the lots' sheets saw, room by room when their notes name the room ("séjour en carrelage",
    "parquet dans la chambre"). The living room decides; `note` records a mix.
Lot-specific facts (surface, layout, floor level, outdoor space, exposure) are not touched.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter

from . import look

PROGRAMME_BASIS = "programme"
VERSION = 1
DEVIATION = 0.20        # own interior photos this far from the programme note (ordinary noise between lots: about
DEVIATION_CONFIDENCE = 0.6     # 0.05), scored with at least this confidence: the lot keeps its own
NEAR_M = 100            # same advertiser, both located precisely, this close: one residence
PRECISE_M = 50          # geo_precision_m at most this: "located precisely"
STEM_MAX_M = 1000       # same reference stem but farther apart than this: not linked
_PHOTO, _TEXT, _RULE = 3, 2, 1          # tiers of evidence

DDL = """
CREATE TABLE IF NOT EXISTS programmes (
    listing_id   INTEGER PRIMARY KEY,
    programme_id TEXT NOT NULL,          -- "prg-<smallest listing id of the programme>"
    data         TEXT NOT NULL,          -- JSON, see features/programme.py `aggregate`
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS programmes_by_programme ON programmes(programme_id);
"""

_FLOOR_WORDS = (("stratifie", r"stratifi|parquet\s+flottant"), ("vinyle_bois", r"vinyle|pvc\s+imitation|imitation\s+(?:bois|parquet)"),
                ("parquet", r"parquet"), ("carrelage", r"carrel"), ("moquette", r"moquette"), ("lino", r"\blino"),
                ("beton", r"b[ée]ton"))
_LIVING_RE = re.compile(r"s[ée]jour|salon|pi[èe]ces?\s+de\s+vie|pi[èe]ce\s+principale", re.I)
_BEDROOM_RE = re.compile(r"chambre", re.I)
_FLOOR_LABEL = {"parquet": "parquet", "stratifie": "stratifié", "vinyle_bois": "vinyle imitation bois", "carrelage": "carrelage",
                "moquette": "moquette", "lino": "lino", "beton": "béton", "autre": "autre sol"}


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


def is_new(l: dict, ai: dict | None = None) -> bool:
    """New or recent: built from look.RECENT_YEAR on, or a new-build / recent residence in the text or the sheet."""
    r = look.recency(l, ai)
    return bool(r["new"] or (r["year"] is not None and r["year"] >= look.RECENT_YEAR))


def group(listings: list[dict], sheets: dict[int, dict] | None = None, dups: dict[int, dict] | None = None,
          kinds: dict | None = None) -> dict[int, list[int]]:
    """{smallest listing id of the programme: sorted ids of its listings} (module docstring, "Identity").
    `sheets`: {listing id: ai sheet}; `dups`: {listing id: {"group_id", "flat_id"}} (listing_dups);
    `kinds`: {group_id: "same" | "lots"}."""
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

    new = {i for i, l in by_id.items() if is_new(l, sheets.get(i))}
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


# ---- pool ------------------------------------------------------------------------------
def _tier(basis: str) -> int:
    return _PHOTO if basis == "photos_interieur" else _RULE if basis == look.RULE_BASIS else _TEXT


def room_floors(ai: dict | None) -> dict[str, list[str]]:
    """What a sheet says of the floors: {"living": [...], "bedroom": [...], "main": [...]} (floor types).
    "main" is its `floor_type` verdict; "living" / "bedroom" come from the clauses of its evidence and note that name
    both a room and a floor ("séjour en carrelage gris", "parquet dans la chambre")."""
    out: dict[str, list[str]] = {"living": [], "bedroom": [], "main": []}
    fl = look.floor_of(ai)
    if fl["floor_type"]:
        out["main"].append(fl["floor_type"])
    ft = (ai or {}).get("floor_type")
    text = " ; ".join(str(ft.get(k) or "") for k in ("evidence", "note")) if isinstance(ft, dict) else ""
    for clause in re.split(r"[;.()\n]|,| et (?=\w+ (?:dans|en|au)\b)", text):
        floors = []
        rest = clause
        for name, pat in _FLOOR_WORDS:
            if re.search(pat, rest, re.I):
                floors.append(name)
                rest = re.sub(pat, " ", rest, flags=re.I)
        if len(floors) != 1 or re.search(r"\b(?:pas|aucun|sans|non)\b", clause, re.I):
            continue
        living, bedroom = bool(_LIVING_RE.search(clause)), bool(_BEDROOM_RE.search(clause))
        if living != bedroom:
            out["living" if living else "bedroom"].append(floors[0])
    return out


def _most(values: list[str]) -> str | None:
    """The most frequent value; a tie between wood-look kinds is broken, any other tie is no answer."""
    if not values:
        return None
    ranked = Counter(values).most_common()
    top = [v for v, n in ranked if n == ranked[0][1]]
    if len(top) == 1:
        return top[0]
    return sorted(top)[0] if all(look.wood_of(v) for v in top) else None


def pool_floor(sheets: list[dict | None]) -> dict | None:
    """The programme's floor from its lots' sheets: {"floor_type", "wood_floor", "note", "lots" (sheets that saw a
    floor)}; None when no sheet saw one, or when they disagree and nothing says which room is which."""
    rooms = [room_floors(ai) for ai in sheets]
    seen = [r for r in rooms if r["main"] or r["living"] or r["bedroom"]]
    if not seen:
        return None
    living = _most([v for r in seen for v in r["living"]])
    bedroom = _most([v for r in seen for v in r["bedroom"]])
    mains = [r["main"][0] for r in seen if r["main"]]
    woods = {look.wood_of(v) for v in mains}
    if living is None and len(woods) > 1:
        # verdicts disagree and no sheet names the living room: the sheets whose verdict is not the bedrooms' floor
        # saw the living room
        others = [v for v in mains if v != bedroom]
        living = _most(others) if bedroom is not None else None
        if living is None:
            return None
    value = living or _most(mains) or bedroom
    if value is None:
        return None
    label = _FLOOR_LABEL.get(value, value)
    if bedroom is not None and look.wood_of(bedroom) != look.wood_of(value):
        note = f"Résidence : {label} dans le séjour, {_FLOOR_LABEL.get(bedroom, bedroom)} dans les chambres"
    else:
        note = f"Résidence : {label} dans les pièces de vie"
    n = len(seen)
    return {"floor_type": value, "wood_floor": look.wood_of(value), "lots": n,
            "note": f"{note} (d'après {n} annonce{'s' if n > 1 else ''} de la résidence)"}


def aggregate(members: list[dict], sheets: dict[int, dict], dups: dict[int, dict] | None = None) -> dict[int, dict]:
    """{listing id: row} for the listings of ONE programme (module docstring, "Pool"). Row:
    {"id", "lots" (flats), "listings", "photo_lots" (flats with interior photos), "from": tier of the pool
     ("photos_interieur" | "texte" | "regle"), "score" (the programme's),
     "aesthetic": {"score", "basis", "confidence", "note", "deviates"}: what the listing carries,
     "own": {"score", "basis"}: what its own sheet (or the rule) said,
     "floor": {"floor_type", "wood_floor", "note"} | None, "own_floor": its own floor type}."""
    dups = dups or {}
    flat = lambda i: ("f", dups[i]["group_id"], dups[i].get("flat_id")) if i in dups else ("l", i)      # noqa: E731
    own = {l["id"]: look.aesthetic_of(l, sheets.get(l["id"])) for l in members}
    flats: dict = {}
    for l in members:
        flats.setdefault(flat(l["id"]), []).append(l["id"])
    # the flat's own interior-photo note: the median of its publications' (never the luckiest one)
    photo = {}
    for f, ids in flats.items():
        seen = [own[i] for i in ids if _tier(own[i]["basis"]) == _PHOTO]
        if seen:
            photo[f] = {"score": round(statistics.median(a["score"] for a in seen), 3),
                        "confidence": max((a.get("confidence") or 0) for a in seen)}
    if photo:
        source, scores = "photos_interieur", [a["score"] for a in photo.values()]
        conf = max((a.get("confidence") or 0) for a in photo.values())
    else:
        tier = max(_tier(a["basis"]) for a in own.values())
        chosen = [a for a in own.values() if _tier(a["basis"]) == tier]
        source, scores = ("texte" if tier == _TEXT else "regle"), [a["score"] for a in chosen]
        conf = statistics.median((a.get("confidence") or 0) for a in chosen)
    score = round(statistics.median(scores), 2)
    if source != "photos_interieur":
        score = min(score, look.ESTIMATE_CAP)
    n_flats, n_photo = len(flats), len(photo)
    pid = f"prg-{min(l['id'] for l in members)}"
    floor = pool_floor([sheets.get(l["id"]) for l in members])
    out = {}
    for l in members:
        i, f = l["id"], flat(l["id"])
        mine = photo.get(f)
        others = n_photo - (1 if mine else 0)
        if source == "photos_interieur":
            how = (f"d'après les photos de {others} autre{'s' if others > 1 else ''} lot{'s' if others > 1 else ''} de la résidence"
                   if not mine else f"d'après les photos de {n_photo} lots de la résidence, dont celui-ci" if others
                   else "d'après les photos de ce lot, seul de la résidence à en montrer l'intérieur")
        else:
            how = ("d'après le texte des annonces de la résidence, aucune ne montre l'intérieur" if source == "texte"
                   else "d'après l'année, l'état et le DPE de la résidence")
        deviates = bool(mine and others and abs(mine["score"] - score) >= DEVIATION and mine["confidence"] >= DEVIATION_CONFIDENCE)
        if deviates:
            aes = {"score": mine["score"], "basis": "photos_interieur", "confidence": mine.get("confidence"), "deviates": True,
                   "note": f"Les photos de ce lot montrent un niveau différent du reste de la résidence "
                           f"({round(mine['score'] * 100)} % contre {round(score * 100)} % pour {n_flats} lots) : sa propre note est gardée."}
        else:
            aes = {"score": score, "basis": PROGRAMME_BASIS, "confidence": round(conf, 2), "deviates": False,
                   "note": f"Esthétique de la résidence ({n_flats} lots), {how}."}
        fl = None
        if floor:
            fl = {k: floor[k] for k in ("floor_type", "wood_floor", "note")}
        out[i] = {"id": pid, "version": VERSION, "lots": n_flats, "listings": len(members), "photo_lots": n_photo, "from": source,
                  "score": score, "aesthetic": aes, "own": {"score": own[i]["score"], "basis": own[i]["basis"]},
                  "floor": fl, "own_floor": look.floor_of(sheets.get(i))["floor_type"]}
    return out


def compute(listings: list[dict], sheets: dict[int, dict], dups: dict[int, dict] | None = None,
            kinds: dict | None = None) -> dict[int, dict]:
    """{listing id: row} for every listing that belongs to a programme."""
    by_id = {l["id"]: l for l in listings}
    out: dict[int, dict] = {}
    for ids in group(listings, sheets, dups, kinds).values():
        out.update(aggregate([by_id[i] for i in ids], sheets, dups))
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


def refresh(conn, now: str | None = None) -> dict:
    """Recompute the table `programmes` from the listings that are not removed, their sheets and the duplicate
    groups. Writes nothing else. Returns {"programmes", "listings"}."""
    from ..db import utcnow
    conn.executescript(DDL)
    rows = compute(*_load(conn))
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


def apply(out: dict, row: dict | None) -> None:
    """Lay the programme row over a listing of the read layer (after look.attach): `programme` {id, lots, listings,
    photo_lots, from, score, own, own_floor}; `aesthetic_estimate` / `aesthetic_basis` become the programme's (or the
    lot's own when it deviates, with the reason); `floor_type`, `wood_floor`, `floor_note`, `parquet` the programme's
    floor when it has one. The sheet under `ai` and the `aesthetic` shortcut keep the lot's own values."""
    if not row:
        out["programme"] = None
        return
    out["programme"] = {k: row.get(k) for k in ("id", "lots", "listings", "photo_lots", "from", "score", "own", "own_floor")}
    aes = row["aesthetic"]
    out["aesthetic_estimate"] = {"score": aes["score"], "basis": aes["basis"], "confidence": aes.get("confidence"), "note": aes["note"]}
    out["aesthetic_basis"] = aes["basis"]
    out["programme"]["deviates"] = bool(aes.get("deviates"))
    fl = row.get("floor")
    if fl:
        out["floor_type"], out["wood_floor"], out["floor_note"] = fl["floor_type"], fl["wood_floor"], fl["note"]
        out["parquet"] = {True: "yes", False: "no", None: "unknown"}[fl["wood_floor"]]


if __name__ == "__main__":      # uv run python -m appart.features.programme [--dry]
    import sys
    from ..config import load_config
    from ..db import connect, connect_readonly
    cfg = load_config()
    if "--dry" in sys.argv:
        ro = connect_readonly(cfg.db_path)
        rows = compute(*_load(ro))
        print(f"programmes (dry run): {len({r['id'] for r in rows.values()})} programmes, {len(rows)} listings")
    else:
        c = connect(cfg.db_path)
        try:
            print("programmes:", refresh(c))
        finally:
            c.close()
