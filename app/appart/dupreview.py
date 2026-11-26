"""Review of the duplicate detection by the owners: the decisions (`dup_decisions`), the queue of pairs to review
(`dup_candidates`) and what `dedup --report` says about both. The rule and the grouping are in features/dedup.py;
SCHEMA.md, "Review of the doubtful pairs", documents the tables and the meaning of a decision.

    conn = dupreview.connect(db_path)                       # light read-write connection (the dashboard's)
    row = dupreview.decide(conn, a_id, b_id, "same", by="p2", note=None, now=utcnow())
    res = dupreview.apply(conn, cfg.raw, utcnow())          # groups again, at once
    dupreview.queue(conn)                                   # {"pending": [...], "decided": [...], "counts": {...}}
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .features import dedup

QUEUE_CLASSES = ("uncertain", "near_miss")          # what "to review" counts; `probable` pairs are listed apart
AI_DECIDERS = ("claude",)                           # reviewers that are not the owners: a human decision always wins


class Superseded(ValueError):
    """An automatic reviewer tried to change a pair the owners decided themselves."""


def connect(path: str | Path, timeout: float = 15.0) -> sqlite3.Connection:
    """Read-write connection for the review (no schema work besides the two review tables)."""
    conn = sqlite3.connect(str(path), timeout=timeout)
    conn.row_factory = sqlite3.Row
    dedup.ensure_review_tables(conn)
    conn.commit()
    return conn


def _key(row) -> str:
    return f"{row['source']}:{row['source_id']}"


def decide(conn, a_id: int, b_id: int, decision: str, by: str | None, note: str | None, now: str) -> dict:
    """Record (or change) the decision about one pair of listings. Raises ValueError on a wrong argument."""
    if decision not in dedup.DECISIONS:
        raise ValueError(f"unknown decision: {decision}")
    if a_id == b_id:
        raise ValueError("a listing cannot be compared with itself")
    a_id, b_id = sorted((int(a_id), int(b_id)))
    rows = {r["id"]: r for r in conn.execute("SELECT id, source, source_id FROM listings WHERE id IN (?,?)", (a_id, b_id))}
    if len(rows) < 2:
        raise ValueError("unknown listing")
    old = conn.execute("SELECT decided_by, decision FROM dup_decisions WHERE a_id=? AND b_id=?", (a_id, b_id)).fetchone()
    if by in AI_DECIDERS and old is not None and old["decided_by"] not in AI_DECIDERS:
        raise Superseded(f"listings #{a_id} and #{b_id} were decided by {old['decided_by'] or 'an owner'} ({old['decision']}): "
                         f"a decision of {by} never replaces it")
    cand = conn.execute("SELECT * FROM dup_candidates WHERE a_id=? AND b_id=?", (a_id, b_id)).fetchone()
    snapshot = None
    if cand is not None:
        snapshot = json.dumps({**{k: cand[k] for k in ("class", "rule", "merged", "basis", "veto", "n_photos", "desc_sim")},
                               "facts": json.loads(cand["evidence"] or "{}")}, ensure_ascii=False)
    note = (note or "").strip() or None
    conn.execute(
        "INSERT INTO dup_decisions(a_id, b_id, decision, decided_by, decided_at, note, a_key, b_key, class_at, rule_at, evidence) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(a_id, b_id) DO UPDATE SET decision=excluded.decision, "
        "decided_by=excluded.decided_by, decided_at=excluded.decided_at, note=excluded.note, a_key=excluded.a_key, "
        "b_key=excluded.b_key, class_at=COALESCE(dup_decisions.class_at, excluded.class_at), "
        "rule_at=COALESCE(dup_decisions.rule_at, excluded.rule_at), evidence=COALESCE(dup_decisions.evidence, excluded.evidence)",
        (a_id, b_id, decision, by, now, note, _key(rows[a_id]), _key(rows[b_id]),
         cand["class"] if cand is not None else None, cand["rule"] if cand is not None else None, snapshot))
    conn.commit()
    return dict(conn.execute("SELECT * FROM dup_decisions WHERE a_id=? AND b_id=?", (a_id, b_id)).fetchone())


def get(conn, decision_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM dup_decisions WHERE id=?", (decision_id,)).fetchone()
    return dict(r) if r else None


def change(conn, decision_id: int, decision: str, by: str | None, note: str | None, now: str) -> dict | None:
    """Change an existing decision (None when it does not exist). `note` None keeps the note."""
    old = get(conn, decision_id)
    if old is None:
        return None
    return decide(conn, old["a_id"], old["b_id"], decision, by, old["note"] if note is None else note, now)


def revoke(conn, decision_id: int, by: str | None = None) -> dict | None:
    """Forget a decision: the pair goes back to what the rule says. Returns the deleted row."""
    old = get(conn, decision_id)
    if old is not None and by in AI_DECIDERS and old["decided_by"] not in AI_DECIDERS:
        raise Superseded(f"decision #{decision_id} was taken by {old['decided_by'] or 'an owner'}: {by} cannot delete it")
    if old is not None:
        conn.execute("DELETE FROM dup_decisions WHERE id=?", (decision_id,))
        conn.commit()
    return old


def apply(conn, raw_config: dict | None, now: str) -> dedup.Result | None:
    """Recompute the groups under the decisions. None when `[dedup] enabled` is false (kill switch: the decision
    is stored and will be applied by the first pass after the switch is back on)."""
    if not (raw_config or {}).get("dedup", {}).get("enabled", False):
        return None
    return dedup.regroup(conn, raw_config, now)


# ---- what the dashboard shows ---------------------------------------------------------------------------------------
def _listings(conn) -> dict[int, dict]:
    return {r["id"]: {"id": r["id"], "key": _key(r), "source": r["source"], "status": r["status"], "removed_at": r["removed_at"]}
            for r in conn.execute("SELECT id, source, source_id, status, removed_at FROM listings")}


def _facts_now(conn, a_id: int, b_id: int) -> dict | None:
    """The stored fields of two listings side by side, for a pair decided by hand (no evidence was kept)."""
    rows = {r["id"]: dict(r) for r in conn.execute(f"SELECT {dedup.COLUMNS} FROM listings WHERE id IN (?,?)", (a_id, b_id))}
    return dedup.basic_facts(rows[a_id], rows[b_id]) if len(rows) == 2 else None


def _group_context(conn, listings: dict[int, dict]) -> dict[int, dict]:
    """listing id -> {"label", "kind", "members": [keys of the other members]}."""
    kinds = {r["group_id"]: r["kind"] for r in conn.execute("SELECT group_id, kind FROM dup_groups")}
    members: dict[int, list[int]] = {}
    of: dict[int, int] = {}
    for r in conn.execute("SELECT listing_id, group_id FROM listing_dups ORDER BY listing_id"):
        members.setdefault(r["group_id"], []).append(r["listing_id"])
        of[r["listing_id"]] = r["group_id"]
    return {i: {"label": f"dup-{g}", "kind": kinds.get(g, "same"),
                "members": [listings[m]["key"] for m in members[g] if m != i and m in listings]} for i, g in of.items()}


def queue(conn, archive_days: float | None = 7, now: str | None = None) -> dict:
    """Everything the review page needs, as plain dicts: the pairs waiting (`pending`, every class but `sure`), the
    decisions taken (`decided`, newest first, each with `state`: applied | conflict | orphan), and the counts.
    A pending pair whose two listings were removed more than `archive_days` ago is `archived`: still listed and
    decidable, but out of the counts (the page shows it only on demand). None: nothing is archived."""
    dedup.ensure_review_tables(conn)
    listings = _listings(conn)
    ctx = _group_context(conn, listings)
    side = lambda i: {k: v for k, v in {**listings[i], "group": ctx.get(i)}.items() if k != "removed_at"}
    limit = None
    if archive_days is not None:
        from datetime import datetime, timedelta, timezone
        t = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ") if now else datetime.now(timezone.utc).replace(tzinfo=None)
        limit = (t - timedelta(days=archive_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = lambda i: limit is not None and listings[i]["status"] == "removed" and (listings[i]["removed_at"] or "9") <= limit
    decisions = dedup.load_decisions(conn)
    dec = dedup.resolve_decisions(decisions, listings)
    decided_pairs = {(d["a"], d["b"]) for d in decisions}
    pending = []
    for r in conn.execute("SELECT * FROM dup_candidates ORDER BY a_id, b_id"):
        if (r["a_id"], r["b_id"]) in decided_pairs or r["a_id"] not in listings or r["b_id"] not in listings:
            continue
        pending.append({"a": side(r["a_id"]), "b": side(r["b_id"]), "class": r["class"], "rule": r["rule"], "merged": r["merged"],
                        "basis": r["basis"], "veto": r["veto"], "n_photos": r["n_photos"], "desc_sim": r["desc_sim"],
                        "score": r["score"], "facts": json.loads(r["evidence"] or "{}"), "created_at": r["created_at"],
                        "archived": old(r["a_id"]) and old(r["b_id"])})
    state = {id(d): "applied" for d in dec.applied}
    state.update({id(c["ignored"]): "conflict" for c in dec.conflicts})
    against = {id(c["ignored"]): [x["id"] for x in c["against"]] for c in dec.conflicts}
    decided = []
    for d in sorted(decisions, key=lambda d: (d["decided_at"] or "", d["id"]), reverse=True):
        snap = json.loads(d["evidence"]) if d.get("evidence") else None
        known = d["a"] in listings and d["b"] in listings
        decided.append({"id": d["id"], "decision": d["decision"], "decided_by": d["decided_by"], "decided_at": d["decided_at"],
                        "note": d["note"], "class_at": d["class_at"], "rule_at": d["rule_at"],
                        "a": side(d["a"]) if known else {"id": d["a"], "key": d["a_key"]},
                        "b": side(d["b"]) if known else {"id": d["b"], "key": d["b_key"]},
                        "state": state.get(id(d), "orphan"), "against": against.get(id(d), []),
                        "facts": (snap or {}).get("facts") or (_facts_now(conn, d["a"], d["b"]) if known else None), "n_photos": (snap or {}).get("n_photos"),
                        "desc_sim": (snap or {}).get("desc_sim"), "basis": (snap or {}).get("basis"),
                        "veto": (snap or {}).get("veto"), "merged": (snap or {}).get("merged")})
    counts = {c: 0 for c in dedup.CLASSES[1:]}
    for p in pending:
        if not p["archived"]:
            counts[p["class"]] += 1
    return {"pending": pending, "decided": decided,
            "counts": {**counts, "to_review": sum(counts[c] for c in QUEUE_CLASSES), "decided": len(decided),
                       "conflicts": len(dec.conflicts), "archived": sum(1 for p in pending if p["archived"]),
                       "by_claude": sum(1 for d in decided if d["decided_by"] in AI_DECIDERS)}}


# ---- for a reviewer (command `dup-cases`) ----------------------------------------------------------------------------
def local_photos(var_dir: Path, source: str, source_id, listing_id: int, photos=None, ad_seen=False) -> list[dict]:
    """Picture files of a listing that exist on this server: [{"url": original address, "path": Path}], in display
    order. Collected sources: the photo cache (`<var>/photos/<listing id>/manifest.json`, first pictures only).
    leboncoin / seloger: the copies uploaded by the owner's browser (`<var>/captures/photos/<site>/<id>/`)."""
    from .photosrc import CAPTURE_SOURCES
    from .photosrc import local_photos as captured
    if source in CAPTURE_SOURCES:
        return [{"url": p.get("url"), "rel": p["rel"], "path": p["path"]} for p in captured(None, source, source_id, root=Path(var_dir) / "captures", photos=photos,
                                                                                              ad_seen=ad_seen)]
    folder = Path(var_dir) / "photos" / str(listing_id)
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for url, name in manifest.items() if isinstance(manifest, dict) else ():
        if isinstance(name, str) and name and "/" not in name and ".." not in name and (folder / name).is_file():
            out.append({"url": url, "rel": None, "path": folder / name})
    return out


REVIEW_FIELDS = ("id", "source", "source_id", "origin", "url", "title", "status", "rent_cc", "rent_hc", "charges", "total_cost_month",
                 "total_cost_complete", "surface", "rooms", "bedrooms", "floor", "floors_in_building", "city", "postal_code", "address",
                 "lat", "lon", "geo_precision_m", "agency_name", "reference", "published_at", "first_seen_at", "last_seen_at",
                 "removed_at", "description")


SALE_REVIEW_FIELDS = ("deal", "price", "price_excl_fees", "fees_payer", "condo_fees_year", "property_tax_year")


def review_cases(conn, db_path: str | Path, classes=None, limit: int | None = None) -> list[dict]:
    """The pending pairs with everything a reviewer needs to decide without the dashboard: both listings in full
    (`REVIEW_FIELDS`, `photo_urls`, `local_photos` = files on this server), the other members of each side's group,
    and the evidence. Order: uncertain, near_miss, probable; inside a class the review score, highest first."""
    from . import readlayer
    q = queue(conn)
    order = {"uncertain": 0, "near_miss": 1, "probable": 2}
    rows = sorted((c for c in q["pending"] if (not classes or c["class"] in classes) and not c["archived"]),
                  key=lambda c: (order.get(c["class"], 9), -(c["score"] or 0), c["a"]["id"], c["b"]["id"]))
    var_dir = Path(db_path).resolve().parent
    cache: dict[int, dict | None] = {}

    def full(i: int) -> dict | None:
        if i not in cache:
            l = readlayer.get_listing(i, db_path)
            if l is not None:
                out = {k: l.get(k) for k in REVIEW_FIELDS}
                if l.get("deal") == "buy":              # a sale (lot H §11.2.3): its price; a rental is unchanged
                    out.update({k: l.get(k) for k in SALE_REVIEW_FIELDS})
                out["key"] = f"{l['source']}:{l['source_id']}"
                out["photo_urls"] = l.get("photos_remote") or l.get("photos") or []
                out["thumbnail_url"] = l.get("thumbnail_url")
                out["local_photos"] = [str(p["path"]) for p in local_photos(var_dir, l["source"], l["source_id"], i,
                                                                             photos=l.get("photos_remote"),
                                                                             ad_seen=bool(l.get("detail_fetched_at")))]
                l = out
            cache[i] = l
        return cache[i]

    ids = {l["key"]: l["id"] for l in _listings(conn).values()}
    out = []
    for c in rows[:limit] if limit else rows:
        sides = {}
        for side in ("a", "b"):
            l = full(c[side]["id"]) or {"id": c[side]["id"], "key": c[side]["key"]}
            group = c[side]["group"]
            others = [k for k in (group or {}).get("members", []) if k not in (c["a"]["key"], c["b"]["key"])]
            sides[side] = {**l, "group": None if not group else {
                "label": group["label"], "kind": group["kind"],
                "other_members": [{"id": ids.get(k), "key": k, **{f: (full(ids[k]) or {}).get(f) for f in ("url", "rent_cc", "surface", "floor", "status")},
                                     **({"price": (full(ids[k]) or {}).get("price")} if (full(ids[k]) or {}).get("deal") == "buy" else {})}
                                  for k in others if k in ids]}}
        out.append({"a": sides["a"], "b": sides["b"], "class": c["class"], "rule": c["rule"], "stands": c["merged"],
                    "evidence": {"basis": c["basis"], "veto": c["veto"], "photos_in_common": c["n_photos"],
                                 "description_similarity": c["desc_sim"], **{k: c["facts"].get(k) for k in (
                                     "same_commune", "distance_m", "rent_gap", "reference_match", "photos", "photo_pairs", "placeholder", "note")}},
                    "created_at": c["created_at"]})
    return out


def outcome(res: dedup.Result | None, decision: dict | None = None) -> dict:
    """What a pass did with the decisions, for the answer of the dashboard: whether `decision` is in force, the
    decisions ignored (conflicts) and the ties cut by a decision."""
    if res is None:
        return {"applied": False, "reason": "disabled", "conflicts": [], "splits": []}
    conflicts = [{"ignored": c["ignored"]["id"], "against": [x["id"] for x in c["against"]]} for c in res.conflicts]
    ok = decision is None or any(d["id"] == decision["id"] for d in res.applied)
    return {"applied": ok, "reason": None if ok else "conflict", "conflicts": conflicts,
            "splits": [{"a": s["cut"]["a"], "b": s["cut"]["b"], "basis": s["cut"]["basis"], "decision": s["decision"]["id"]}
                       for s in res.splits]}


# ---- dedup --report ---------------------------------------------------------------------------------------------------
def feedback(conn) -> list[dict]:
    """Decisions taken on reviewed pairs, per class and rule the pair had when decided: how often the owners
    confirmed (`same`), rejected (`different`) or said "twin lots". For tuning the thresholds by hand."""
    out = {}
    for r in conn.execute("SELECT class_at, rule_at, decision, COUNT(*) n FROM dup_decisions GROUP BY 1, 2, 3"):
        row = out.setdefault((r["class_at"] or "by hand", r["rule_at"] or "-"),
                             {"class": r["class_at"] or "by hand", "rule": r["rule_at"] or "-", "same": 0, "different": 0, "lots": 0})
        row[r["decision"]] = r["n"]
    order = {c: n for n, c in enumerate(("uncertain", "near_miss", "probable", "by hand"))}
    return sorted(out.values(), key=lambda r: (order.get(r["class"], 9), r["rule"]))


def _name(d: dict) -> str:
    sign = {"same": "=", "different": "≠", "lots": "twin lot of"}[d["decision"]]
    return f"#{d['id']} (listing #{d['a']} {sign} #{d['b']})"


def report(conn, res: dedup.Result) -> str:
    """The review part of `dedup --report`: the queue by class and rule, the decisions, the PROBLEM lines (decisions
    that contradict each other, decisions about a listing that is gone), the ties a decision cut, the feedback."""
    out = []
    pairs = {(d["a"], d["b"]) for d in res.applied} | {(c["ignored"]["a"], c["ignored"]["b"]) for c in res.conflicts}
    cands = [e for e in res.candidates if (e["a"], e["b"]) not in pairs]
    n = {c: sum(1 for e in cands if e["cls"] == c) for c in dedup.CLASSES}
    out.append(f"\nreview queue: {n['uncertain'] + n['near_miss']} pairs to review "
               f"(uncertain {n['uncertain']}, near_miss {n['near_miss']}); probable {n['probable']} (merged, not queued)")
    rules: dict[tuple, int] = {}
    for e in cands:
        rules[(e["cls"], e["rule"], e["merged"])] = rules.get((e["cls"], e["rule"], e["merged"]), 0) + 1
    for (cls, rule, merged), k in sorted(rules.items(), key=lambda x: (-dedup.CLASS_RANK[x[0][0]], x[0][1])):
        out.append(f"  {cls:<10} {rule:<26} {merged:<6} {k:>4}")
    decisions = res.applied + [c["ignored"] for c in res.conflicts] + res.orphans
    kinds = {k: sum(1 for d in decisions if d["decision"] == k) for k in dedup.DECISIONS}
    out.append(f"\ndecisions: {len(decisions)} ({kinds['same']} same, {kinds['different']} different, {kinds['lots']} twin lots)")
    for d in sorted(decisions, key=lambda d: d["id"]):
        was = f"  [was {d['class_at']} / {d['rule_at']}]" if d.get("class_at") else "  [reported by hand]"
        out.append(f"  {_name(d)} by {d.get('decided_by') or '?'} at {d.get('decided_at')}{was}"
                   + (f"  note: {d['note']}" if d.get("note") else ""))
    for c in res.conflicts:
        out.append(f"PROBLEM    decision {_name(c['ignored'])} is ignored: it contradicts the more recent "
                   + ", ".join(_name(x) for x in c["against"]) + " (change or delete one of them in the dashboard)")
    for d in res.orphans:
        out.append(f"PROBLEM    decision {_name(d)} is about a listing that no longer exists ({d.get('a_key')}, {d.get('b_key')})")
    for s in res.splits:
        e = s["cut"]
        out.append(f"  split: #{e['a']} and #{e['b']} stay apart ({e['basis']}, {e['n_photos']} photos in common) "
                   f"because of decision {_name(s['decision'])}: the weakest tie of the chain is the one cut")
    rows = feedback(conn)
    if rows:
        out.append("\nfeedback (decisions per class and rule of the pair when decided): confirmed / rejected / twin lots")
        for r in rows:
            out.append(f"  {r['class']:<10} {r['rule']:<26} {r['same']:>3} / {r['different']:>3} / {r['lots']:>3}")
    return "\n".join(out)
