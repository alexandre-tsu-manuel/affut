"""Read layer for the dashboard: every listing as a plain JSON-serializable dict.

    from appart.readlayer import load_listings, export
    listings = load_listings()            # list[dict]
    payload = export()                    # {"generated_at", "schema_version", "count", "sources", "listings"}

The exact shape is documented in SCHEMA.md. The database is opened read-only.
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import Config, load_config
from .db import (BOOL_FIELDS, FIELD_NAMES, SCHEMA_VERSION, connect_readonly, dest_from_door, dest_from_workplace,
                 utcnow)
from .features import adkind, employer, gallery, look, programme
from .features.home import ENERGY_DETAIL_KEYS, LAYOUT_KEYS, OUTDOOR_KEYS
from .photosrc import CAPTURE_SOURCES, captures_dir, local_photos
from . import deal, recheck
from .rentest import ChargesModel
from .store import is_out_of_scope, out_of_scope_ids

PRICE_FIELDS = ("rent_cc", "rent_hc", "charges")
SALE_PRICE_FIELDS = ("price",)       # a sale (docs/ARCHITECTURE-H.md §11.2.3): the points of its price history
STATE_FIELDS = ("status", "first_seen_at", "last_seen_at", "missing_since", "removed_at", "removal_evidence",
                "last_check_at", "last_check_result", "detail_fetched_at", "updated_at")


def _loads(s):
    return None if s is None else json.loads(s)


def _ai(enr) -> tuple[dict | None, str | None]:
    """(`ai` object, status) from an enrichments row: the validated answer plus `meta`; None unless ok."""
    if enr is None:
        return None, None
    if enr["status"] != "ok" or not enr["data"]:
        return None, enr["status"]
    ai = json.loads(enr["data"])
    ai["meta"] = {"model": enr["model"], "model_resolved": enr["model_resolved"],
                  "prompt_version": enr["prompt_version"], "enriched_at": enr["created_at"],
                  "photos_given": enr["photos_given"], "photos_read": enr["photos_read"],
                  "input_hash": enr["input_hash"]}
    return ai, "ok"


def _capture_photos(out: dict, captures_root) -> None:
    """Pictures of a leboncoin / seloger listing, for display. The server never requests those sites' image hosts:
    when the owner's browser uploaded the pictures (photosrc.local_photos) `photos` holds their dashboard-relative
    URLs (`api/capture/photo/<site>/<id>/<file>`, gallery order) and `photos_origin` is "captured"; otherwise the
    sites' own URLs, which only the owner's browser loads ("remote"), or the single `thumbnail_url` ("thumbnail").
    `photos_remote` always holds the sites' own URLs."""
    remote = out.get("photos") or []
    out["photos_remote"] = remote
    local = local_photos(None, out["source"], out["source_id"], root=captures_root, photos=remote,
                         ad_seen=bool(out.get("detail_fetched_at"))) if captures_root is not None else []
    if local:
        out["photos"], out["photos_origin"] = [p["rel"] for p in local], "captured"
    elif remote:
        out["photos_origin"] = "remote"
    elif out.get("thumbnail_url"):
        out["photos"], out["photos_origin"] = [out["thumbnail_url"]], "thumbnail"
    else:
        out["photos_origin"] = None


def _captures_root(db_path, cfg):
    """Captures directory: the one of the config, else `captures/` next to the database (the live layout)."""
    try:
        return captures_dir(cfg) if cfg is not None else Path(db_path).resolve().parent / "captures"
    except Exception:  # noqa: BLE001
        return None


def _dest_rows(conn, listing_id: int | None = None) -> dict[int, dict]:
    """{listing id: {destination id: {"mode", "geo_rev", "data"}}} of features_dest ({} on a database without it)."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='features_dest'").fetchone():
        return {}
    q, params = "SELECT listing_id, destination_id, geo_rev, mode, data FROM features_dest", []
    if listing_id is not None:
        q, params = q + " WHERE listing_id=?", [listing_id]
    out: dict[int, dict] = {}
    for r in conn.execute(q, params):
        out.setdefault(r["listing_id"], {})[r["destination_id"]] = {"mode": r["mode"], "geo_rev": r["geo_rev"],
                                                                     "data": _loads(r["data"])}
    return out


def _dest(rows: dict | None, features: dict | None) -> dict:
    """`dest` of a listing (§6.5): the rows of features_dest, and without a row for `drive` / `paris`, the former keys
    `workplace` / `door_to_door` of features.data at geo_rev 1 (a database not migrated yet, read-only)."""
    out = dict(rows or {})
    f = features or {}
    if "drive" not in out and isinstance(f.get("workplace"), dict):
        out["drive"] = {"mode": "drive", "geo_rev": 1, "data": dest_from_workplace(f["workplace"])}
    if "paris" not in out and isinstance(f.get("door_to_door"), dict):
        out["paris"] = {"mode": "transit", "geo_rev": 1, "data": dest_from_door(f["door_to_door"])}
    return out


def _listing(row, feat, history: list[dict], with_raw: bool, enr=None, captures_root=None, charges=None,
             kind: dict | None = None, scheme=False, dest: dict | None = None, sale: dict | None = None) -> dict:
    """`kind`: the listing's row of `ad_kinds` ({kind, basis, reason}); computed here when there is none yet.
    `scheme`: its row of `employer_schemes` ({scheme, basis, reason}), None when it has none (not flagged), False
    when the database has no such table yet (then computed here). `sale`: its row of `sale_kinds` ({kind, reason}),
    read for a sale only (docs/ARCHITECTURE-H.md §11.2.3)."""
    out = {"id": row["id"], "source": row["source"], "source_id": row["source_id"]}
    for f in STATE_FIELDS:
        out[f] = row[f]
    have = row.keys()
    for f in FIELD_NAMES:
        v = row[f] if f in have else None      # a column added by a later migration may not exist yet
        if f in BOOL_FIELDS and v is not None:
            v = bool(v)
        elif f == "photos":
            v = _loads(v) or []
        out[f] = v
    # the site's latest date for the ad (refresh / bump included); `published_at` is its earliest publication date
    out["site_updated_at"] = row["site_updated_at"] if "site_updated_at" in have else None
    if row["source"] in CAPTURE_SOURCES:
        _capture_photos(out, captures_root)
    out["dup_group"] = feat["dup_group"] if feat else None
    out["features"] = _loads(feat["data"]) if feat else None
    # per destination (features_dest, §6.2): {id: {"mode", "geo_rev", "data"}}; the page shape is the adapter's
    out["dest"] = _dest(dest, out["features"])
    _home(out, (out["features"] or {}).pop("home", None) or {}, charges)
    out["features_computed_at"] = feat["computed_at"] if feat else None
    # price history: one point per moment at which rent_cc, rent_hc or charges changed (first sight included);
    # for a sale, the moments at which its price changed
    points: dict[str, dict] = {}
    fields = SALE_PRICE_FIELDS if deal.of(out) == "buy" else PRICE_FIELDS
    state = {f: None for f in fields}
    for h in history:
        if h["field"] in fields:
            state[h["field"]] = h["new"]
            points[h["at"]] = {"at": h["at"], **state}
    out["price_history"] = list(points.values())
    # AI enrichment (optional): full sheet under "ai", three shortcuts at top level
    ai, ai_status = _ai(enr)
    out["ai"], out["ai_status"] = ai, ai_status
    out["aesthetic"] = ai["aesthetic"]["score"] if ai else None
    out["parquet"] = ai["parquet"]["value"] if ai else None
    out["renovated_or_recent"] = ai["renovated_or_recent"]["value"] if ai else None
    # wood-look floor notion (`parquet` follows it) and the aesthetic estimate every listing carries, with its basis
    look.attach(out, ai)
    home_ai = (ai or {}).get("home") or {}
    out["room_only"] = home_ai.get("room_only")
    out["room_only_reason"] = home_ai.get("room_only_reason") or None
    # offer of a dwelling, "demande de location" or doubtful (features/adkind.py)
    kind = kind or adkind.resolve(row, ai)
    out["ad_kind"], out["ad_kind_basis"], out["ad_kind_reason"] = kind["kind"], kind["basis"], kind["reason"]
    if deal.of(out) == "buy":                # nature of the sale (features/buyrules.py): only on a sale row
        out["sale_kind"] = sale["kind"] if sale else None
        out["sale_kind_reason"] = sale["reason"] if sale else None
    # reserved through an employer-funded scheme, Action Logement (features/employer.py): null | reserved | probable
    out.update(employer.exposed(scheme, row, ai))
    out["history"] = history
    if with_raw:
        out["raw"] = _loads(row["raw_json"])
    return out


def _home(out: dict, home: dict, charges: ChargesModel | None = None) -> None:
    """Real monthly cost and effective surface, at the top level of the listing (computed in `features.home`,
    which is moved here). Every key is always present; with nothing computed yet the total is the rent with
    charges, `total_cost_complete` is false and `surface_eff` is the stated surface.

    RENT STATED WITHOUT CHARGES ONLY (`rent_cc` and `charges` unknown, `rent_hc` known): the facts stay as they are
    and an estimate is added (`rentest.ChargesModel`): `rent_cc_estimate` (rent_hc + estimated charges),
    `charges_estimate` ({charges, per_m2, basis, of, n}) and `rent_cc_estimated` = true. `total_cost_month` then
    uses that estimated rent and `total_cost_complete` is false. For every other listing the three keys are
    None / None / false.

    A SALE (docs/ARCHITECTURE-H.md §11.2.3): no rent, no estimate of rental charges (`rentest` is not called);
    `total_cost_month` is None, the page computes the monthly cost from the household's loan settings."""
    energy = dict(home.get("energy") or {})
    month = energy.pop("month", None)
    out["energy_cost_month"] = month
    out["energy_cost_detail"] = {**{k: None for k in ENERGY_DETAIL_KEYS}, **energy,
                                 "assumptions": energy.get("assumptions") or []}
    sale = deal.of(out) == "buy"
    rent = None if sale else out.get("rent_cc")
    if not sale and rent is None and out.get("rent_hc") is not None and out.get("charges") is not None:
        rent = out["rent_hc"] + out["charges"]
    est = charges.estimate(out) if charges is not None and rent is None and not sale else None
    out["rent_cc_estimated"] = est is not None
    out["rent_cc_estimate"] = est["rent_cc"] if est else None
    out["charges_estimate"] = {k: est[k] for k in ("charges", "per_m2", "basis", "of", "n")} if est else None
    stated = rent
    if est:
        rent = est["rent_cc"]
    out["total_cost_month"] = None if rent is None else round(rent + (month or 0))
    out["total_cost_complete"] = stated is not None and month is not None
    out["surface_eff"] = home["surface_eff"] if "surface_eff" in home else out.get("surface")
    out["surface_eff_detail"] = home.get("surface_eff_detail") or []
    out["layout"] = {**{k: None for k in LAYOUT_KEYS}, **(home.get("layout") or {})}
    out["outdoor"] = {**{k: None for k in OUTDOOR_KEYS}, **(home.get("outdoor") or {})}


# ---- duplicate publications ---------------------------------------------------------------
STATUS_ORDER = {"active": 0, "missing": 1, "removed": 2}
AGGREGATORS = ("jinka", "leboncoin", "seloger", "pap")     # a direct source is preferred as the primary


def _rent(l: dict):
    """The amount a publication is compared on: the price of a sale (deal.amount); for a rental the rent with charges,
    else the estimated one, else the bare rent excluding charges."""
    if deal.of(l) == "buy":
        return deal.amount(l)
    if l.get("rent_cc") is not None:
        return l["rent_cc"]
    if l.get("rent_hc") is not None and l.get("charges") is not None:
        return l["rent_hc"] + l["charges"]
    if l.get("rent_cc_estimate") is not None:        # stated without charges only: the estimate, not the bare rent
        return l["rent_cc_estimate"]
    return l.get("rent_hc")


def _sale_rows(conn, listing_id: int | None = None) -> dict[int, dict]:
    """{listing id: {kind, reason}} of `sale_kinds` (features/buyrules.py); {} on a database without the table."""
    try:
        q = "SELECT listing_id, kind, reason FROM sale_kinds" + (" WHERE listing_id=?" if listing_id is not None else "")
        return {r["listing_id"]: {"kind": r["kind"], "reason": r["reason"]}
                for r in conn.execute(q, () if listing_id is None else (listing_id,))}
    except Exception:  # noqa: BLE001  table not created yet (older database)
        return {}


def _completeness(l: dict) -> float:
    known = sum(1 for f in FIELD_NAMES if l.get(f) not in (None, "", [], "unknown"))
    return known + (1 if l.get("ai") else 0) + min(len(l.get("photos") or []), 50) / 100


def choose_primary(members: list[dict], tie_eur: float = 1.0) -> dict:
    """The publication a card shows first: the cheapest one still online (active before missing before
    removed). Cost = total monthly cost when every candidate has a complete one, else the rent with charges
    (the energy part is the same flat's: comparing a complete total with a rent alone would be wrong).
    Within `tie_eur`: the best-documented one, then a direct source rather than an aggregator, then the oldest."""
    best = min(STATUS_ORDER.get(m.get("status"), 3) for m in members)
    pool = [m for m in members if STATUS_ORDER.get(m.get("status"), 3) == best]
    total = all(m.get("total_cost_complete") and m.get("total_cost_month") is not None for m in pool)
    cost = (lambda m: m["total_cost_month"]) if total else _rent
    known = [cost(m) for m in pool if cost(m) is not None]
    if known:
        pool = [m for m in pool if cost(m) is not None and cost(m) <= min(known) + tie_eur]
    return min(pool, key=lambda m: (-_completeness(m), m.get("source") in AGGREGATORS, m["id"]))


def _dup_tables(conn) -> tuple[dict, dict]:
    """(listing id -> listing_dups row, group label -> kind); both empty on a database without the tables."""
    try:
        rows = {r["listing_id"]: r for r in conn.execute("SELECT * FROM listing_dups")}
        kinds = {f"dup-{r['group_id']}": r["kind"] for r in conn.execute("SELECT group_id, kind FROM dup_groups")}
        return rows, kinds
    except Exception:  # noqa: BLE001  tables not created yet (older database): groups without evidence
        return {}, {}


def _tie_eur(cfg) -> float:
    try:
        return float(((cfg.raw if cfg else {}) or {}).get("dedup", {}).get("price_tie_eur", 1.0))
    except Exception:  # noqa: BLE001
        return 1.0


def _unknown_days(cfg) -> float:
    try:
        return recheck.conf(cfg)["placeholder_unknown_days"]
    except Exception:  # noqa: BLE001
        return recheck.DEFAULTS["placeholder_unknown_days"]


def _gallery_rule(cfg) -> gallery.Rule:
    try:
        return gallery.Rule.from_config((cfg or load_config()).raw)
    except Exception:  # noqa: BLE001
        return gallery.Rule()


def _presence(pubs: list[dict], now: str, unknown_days: float) -> str:
    """"online" | "unknown" | "removed" for the publications of one flat (or of one card).
    removed: every publication is removed (the only case in which a flat / a card is withdrawn).
    unknown ("état inconnu"): the only publications not removed are UNCHECKABLE rows (recheck.uncheckable: known from
    an alert e-mail only, no ad page to open) that no e-mail or capture has shown for `unknown_days`: nothing says
    the flat is still offered and nothing can be asked. Such a flat must not count as online in a statistic; its
    rows keep their `status` and nothing is deleted.
    online: anything else."""
    live = [p for p in pubs if p.get("status") != "removed"]
    if not live:
        return "removed"
    for p in live:
        if not p.get("uncheckable"):
            return "online"
        age = recheck._hours(p.get("last_seen_at"), now)
        if age is None or age <= unknown_days * 24:
            return "online"
    return "unknown"


def attach_dups(listings: list[dict], rows: dict, kinds: dict, tie_eur: float = 1.0,
                photo_rows: dict | None = None, rule: gallery.Rule | None = None, crops: dict | None = None,
                unknown_days: float | None = None, now: str | None = None) -> None:
    """Sets `dup` on every listing: None when it is the only publication of its flat, else the group
    (shape in SCHEMA.md). The group comes from `dup_group`; the evidence is added when the tables have it.
    Also sets `photos_merged`: the merged gallery of the listing's FLAT (`gallery.merge`: the union of the photos of
    its publications, one entry per distinct picture), None for a flat published once, while its photos are not all
    looked at yet, or without `photo_rows` (`gallery.load_rows`; a database without the table). `photos` stays the
    listing's own gallery. Computed here from the current groups: nothing merged is stored.
    Also sets on every listing `uncheckable` (recheck.uncheckable) and `flat_state` (`_presence` over the publications
    of ITS flat: itself when published once, the same `flat_id` in a group), and `dup.card_state` (the same over the
    whole card: every member of the group)."""
    now = now or utcnow()
    days = recheck.DEFAULTS["placeholder_unknown_days"] if unknown_days is None else float(unknown_days)
    groups: dict[str, list[dict]] = {}
    for l in listings:
        l["dup"] = None
        l["photos_merged"] = None
        l["uncheckable"] = recheck.uncheckable(l.get("source"), l.get("source_id"), l.get("url"))
        l["flat_state"] = _presence([l], now, days)
        if l.get("dup_group"):
            groups.setdefault(l["dup_group"], []).append(l)
    for label, members in groups.items():
        if len(members) < 2:
            continue
        primary = choose_primary(members, tie_eur)
        base = _rent(primary)

        def flat_of(m):                      # the flat inside the group; an older database has no such column
            row = rows.get(m["id"])
            return row["flat_id"] if row is not None and "flat_id" in row.keys() and row["flat_id"] is not None else None
        pubs = []
        for m in sorted(members, key=lambda m: (m is not primary, STATUS_ORDER.get(m.get("status"), 3),
                                                _rent(m) if _rent(m) is not None else 1e9, m["id"])):
            r = _rent(m)
            sale = deal.of(m) == "buy"       # a group never holds both kinds (features/dedup.py)
            pubs.append({"id": m["id"], "source": m["source"], "source_id": m["source_id"], "origin": m.get("origin"),
                         "url": m.get("url"), "status": m.get("status"), "primary": m is primary,
                         "rent": None if sale else r, "rent_cc": m.get("rent_cc"), "total_cost_month": m.get("total_cost_month"),
                         "rent_diff": None if sale or r is None or base is None else round(r - base, 2),
                         **({"price": r, "price_diff": None if r is None or base is None else round(r - base, 2)}
                            if sale else {}),
                         "floor": m.get("floor"), "surface": m.get("surface"),
                         "first_seen_at": m.get("first_seen_at"), "removed_at": m.get("removed_at"), "flat_id": flat_of(m),
                         "uncheckable": m["uncheckable"]})
        status = min((m.get("status") for m in members), key=lambda s: STATUS_ORDER.get(s, 3))
        removed = [m.get("removed_at") for m in members if m.get("removed_at")]
        flat = {"status": status, "first_seen_at": min(m["first_seen_at"] for m in members),
                # the flat is gone only when every publication is: the last removal is the flat's
                "removed_at": max(removed) if status == "removed" and removed else None}
        card_state = _presence(members, now, days)
        by_flat: dict = {}
        for m in members:                    # `flat_state`: the publications of the same flat (a lot of a "lots" group alone)
            f = flat_of(m)
            by_flat.setdefault(f if f is not None or kinds.get(label, "same") == "same" else ("alone", m["id"]), []).append(m)
        for ms in by_flat.values():
            st = _presence(ms, now, days)
            for m in ms:
                m["flat_state"] = st
        for m in members:
            row = rows.get(m["id"])
            m["dup"] = {"group": label, "kind": kinds.get(label, "same"), "primary": m is primary,
                        "flat_id": flat_of(m), "n_flats": len({p["flat_id"] for p in pubs}) if all(p["flat_id"] is not None for p in pubs) else None,
                        "primary_id": primary["id"], "n": len(members), "flat": flat, "card_state": card_state,
                        "matched_id": row["matched_id"] if row else None, "basis": row["basis"] if row else None,
                        "n_photos": row["n_photos"] if row else None, "desc_sim": row["desc_sim"] if row else None,
                        "publications": pubs}
        if photo_rows is None:
            continue
        flats: dict = {}
        for m in members:                    # one gallery per FLAT: the lots of a "lots" group are never mixed
            f = flat_of(m)
            if f is not None or kinds.get(label, "same") == "same":
                flats.setdefault(f, []).append(m)
        for ms in flats.values():
            if len(ms) < 2:
                continue
            first = primary if any(m is primary for m in ms) else choose_primary(ms, tie_eur)
            merged = gallery.merge(ms, first, photo_rows, rule, crops)
            for m in ms:
                m["photos_merged"] = merged


def load_listings(db_path: str | Path | None = None, cfg: Config | None = None, statuses=None,
                  with_raw: bool = False, include_wanted: bool = False, include_out_of_scope: bool = False,
                  kind: str | None = None) -> list[dict]:
    """Every listing (optionally only some statuses: 'active', 'missing', 'removed'), newest first.
    The ads of people LOOKING FOR a dwelling (`ad_kind` "wanted") are left out unless `include_wanted`: they stay in
    the database and `get_listing` still returns them, but nothing derived from this list sees them.
    So are, unless `include_out_of_scope`, the listings SET ASIDE as outside the collection scope (`status` "removed"
    with `removal_evidence` "out_of_scope": captures.scope_recheck). Their ad did not leave its site, we stopped
    following it: for everything derived from this list (the dashboard, its market statistics, the duplicate groups
    shown) such a listing was never tracked — neither an arrival nor a removal.
    Only the listings of the household's kind of search are returned (`kind`: "rent" | "buy"; None = the kind of
    `cfg`, else of the household of this installation, docs/ARCHITECTURE-H.md §11.2): the rows of the other kind
    stay in the database untouched, a household that switches back finds them again. A rental installation (every
    row `deal` NULL) gets every listing, as before."""
    kind = kind if kind in deal.KINDS else _kind(cfg)
    if db_path is None:
        cfg = cfg or load_config()
        db_path = cfg.db_path
    croot = _captures_root(db_path, cfg)
    conn = connect_readonly(db_path)
    try:
        feats = {r["listing_id"]: r for r in conn.execute("SELECT * FROM features")}
        dests = _dest_rows(conn)
        has_enr = conn.execute("SELECT 1 FROM sqlite_master WHERE name='enrichments'").fetchone()
        enrs = {r["listing_id"]: r for r in conn.execute("SELECT * FROM enrichments")} if has_enr else {}
        hist: dict[int, list[dict]] = {}
        for h in conn.execute("SELECT * FROM listing_history ORDER BY id"):
            hist.setdefault(h["listing_id"], []).append(
                {"at": h["changed_at"], "field": h["field"], "old": _loads(h["old_value"]),
                 "new": _loads(h["new_value"]), "note": h["note"], "run_id": h["run_id"]})
        # every listing is read, also with a status filter: the duplicate groups span the statuses
        model = ChargesModel.from_conn(conn)
        kinds = adkind.rows(conn)
        schemes = employer.rows(conn) if employer.has_table(conn) else None
        sales = _sale_rows(conn)
        out = [_listing(r, feats.get(r["id"]), hist.get(r["id"], []), with_raw, enrs.get(r["id"]), croot, model,
                        kinds.get(r["id"]), False if schemes is None else schemes.get(r["id"]), dests.get(r["id"]),
                        sales.get(r["id"]))
               for r in conn.execute("SELECT * FROM listings ORDER BY first_seen_at DESC, id DESC")
               if deal.of(r) == kind]
        if not include_wanted:
            out = [l for l in out if l["ad_kind"] != "wanted"]
        if not include_out_of_scope:
            out = [l for l in out if not is_out_of_scope(l)]
        prog = programme.load_rows(conn)     # lots of one new-build programme: one aesthetic note, one floor
        for l in out:
            programme.apply(l, prog.get(l["id"]))
        photo_rows = gallery.load_rows(conn)
        for l in out:                        # display order of each gallery: floor plans first (`photos_kinds`, `photos_pos`)
            gallery.arrange(l, (photo_rows or {}).get(l["id"]))
        attach_dups(out, *_dup_tables(conn), tie_eur=_tie_eur(cfg), photo_rows=photo_rows,
                    rule=_gallery_rule(cfg), crops=gallery.load_crops(conn), unknown_days=_unknown_days(cfg))
        return [l for l in out if l["status"] in statuses] if statuses else out
    finally:
        conn.close()


def _kind(cfg: Config | None) -> str:
    """The kind of search: `cfg.deal`, else the household of this installation's; "rent" when it cannot be read."""
    if cfg is not None:
        return cfg.deal
    try:
        return deal.kind()
    except Exception:  # noqa: BLE001  no installation to read (a former config.toml, a test): a rental
        return "rent"


def source_status(conn) -> list[dict]:
    """Per source: last run, last successful run, counts by status, last error. The "demandes de location"
    (ad_kind wanted) are not in `counts`: their number is `wanted`. Neither are the listings set aside as outside the
    collection scope (not removals: `store.is_out_of_scope`): their number is `out_of_scope`."""
    out = []
    wanted = adkind.wanted_ids(conn)
    aside = out_of_scope_ids(conn)
    sources = [r[0] for r in conn.execute(
        "SELECT source FROM runs UNION SELECT source FROM listings ORDER BY 1")]
    for s in sources:
        last = conn.execute("SELECT * FROM runs WHERE source=? ORDER BY id DESC LIMIT 1", (s,)).fetchone()
        ok = conn.execute("SELECT * FROM runs WHERE source=? AND status='ok' ORDER BY id DESC LIMIT 1", (s,)).fetchone()
        err = conn.execute("SELECT * FROM runs WHERE source=? AND error IS NOT NULL ORDER BY id DESC LIMIT 1",
                           (s,)).fetchone()
        counts = {"active": 0, "missing": 0, "removed": 0}
        n_wanted = n_aside = 0
        for r in conn.execute("SELECT id, status FROM listings WHERE source=?", (s,)):
            if r["id"] in wanted:
                n_wanted += 1
            elif r["id"] in aside:
                n_aside += 1
            else:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
        out.append({
            "source": s,
            "unresolved_cities": conn.execute(
                "SELECT COUNT(*) FROM listings WHERE source=? AND insee IS NULL", (s,)).fetchone()[0],
            "last_run": {k: last[k] for k in last.keys()} if last else None,
            "last_ok_at": ok["finished_at"] if ok else None,
            "counts": counts,
            "wanted": n_wanted,
            "out_of_scope": n_aside,
            "last_error": {"at": err["started_at"], "error": err["error"]} if err else None,
        })
    return out


def export(db_path: str | Path | None = None, cfg: Config | None = None, statuses=None,
           with_raw: bool = False, include_wanted: bool = False, include_out_of_scope: bool = False) -> dict:
    cfg = cfg or load_config()
    db_path = db_path or cfg.db_path
    listings = load_listings(db_path, cfg, statuses, with_raw, include_wanted, include_out_of_scope)
    conn = connect_readonly(db_path)
    try:
        sources = source_status(conn)
        from .mail import mail_status
        mail = mail_status(conn, detail=False)
    finally:
        conn.close()
    return {"generated_at": utcnow(), "schema_version": SCHEMA_VERSION, "count": len(listings),
            "sources": sources, "mail": mail, "listings": listings}


# ---- slim list view ---------------------------------------------------------------------
SLIM_DROP = ("history", "raw", "photos_remote", "photos_pos", "last_check_at", "last_check_result", "detail_fetched_at", "updated_at",
             "features_computed_at", "heating", "address", "reference", "origin_id", "city_raw", "parking_rent",
             "energy_cost_detail", "surface_eff_detail", "room_only_reason")
DESCRIPTION_CHARS = 200
SLIM_PHOTOS = 3


def _brief_option(o: dict | None, full: bool) -> dict | None:
    """Door-to-hub option: full breakdown for the hubs that weigh in paris_minutes, a short form otherwise."""
    if o is None:
        return None
    keys = ("minutes", "minutes_min", "minutes_max", "station", "line", "mode", "access_mode", "access_min",
            "wait_min", "ride_min") if full else ("minutes", "line")
    out = {k: o.get(k) for k in keys}
    if full:
        t = o.get("transfer")
        out["transfer"] = None if not t else {k: t.get(k) for k in (
            "via", "board_station", "penalty_min", "walk_min", "wait_min", "ride_min", "line")}
    return out


def _brief_door(d: dict) -> dict:
    """Door-to-door journeys to a transit destination, numbers only: the headline of each period and, per access mode, the minutes
    (average wait included, and "planned"), the scored minutes, the number of bus rides and of changes, and the one-line summary. Legs, paths and the bus
    lines nearby stay in the full object."""
    keep = ("minutes", "minutes_average", "minutes_planned", "minutes_scored", "bus_legs", "transfers", "summary")
    out = {k: d.get(k) for k in ("version", "service_date", "approx", "loc_basis", "access_method", "headline")}
    for mode in ("walk_only", "walk_no_bus", "bike"):
        out[mode] = {p: (None if j is None else {k: j.get(k) for k in keep}) for p, j in (d.get(mode) or {}).items()}
    return out


def slim(listing: dict) -> dict:
    """The same listing with the same key paths, cut down to what a list, the map and the scoring need:
    3 photo URLs (+ photo_count), 200 characters of description, no history / raw / evidence quotes,
    nearest items only, best transit option per access mode only. Everything removed stays in the full object."""
    out = {k: v for k, v in listing.items() if k not in SLIM_DROP}
    photos = listing.get("photos") or []
    out["photo_count"], out["photos"] = len(photos), photos[:SLIM_PHOTOS]
    out.pop("photos_kinds", None)             # what each photo is ("Photo kinds"): in the full listing only
    merged = listing.get("photos_merged")
    out["photo_count_merged"] = None if merged is None else len(merged)
    out["photos_merged"] = None if merged is None else [{k: v for k, v in e.items() if k not in ("kind", "variant")}
                                                        for e in merged[:SLIM_PHOTOS]]
    desc = listing.get("description") or ""
    out["description"], out["description_truncated"] = desc[:DESCRIPTION_CHARS], len(desc) > DESCRIPTION_CHARS
    f = listing.get("features")
    if f:
        g = dict(f)
        g["text"] = {k: {kk: vv for kk, vv in v.items() if kk != "evidence"} for k, v in (f.get("text") or {}).items()}
        if f.get("stations"):
            keep = ("station", "line", "distance_km", "walk_min", "walk_min_min", "walk_min_max", "bike_min",
                    "peak_trains_per_hour", "minutes_to")
            g["stations"] = {slot: None if s is None else {k: s.get(k) for k in keep}
                             for slot, s in f["stations"].items()}
        if f.get("shops"):
            near = ("name", "class", "source", "walk_min", "walk_min_min", "walk_min_max", "to_verify")
            g["shops"] = {k: ({kk: v[kk] for kk in near if kk in v} if isinstance(v, dict) else v)
                          for k, v in f["shops"].items()}
        if f.get("door_to_door"):
            g["door_to_door"] = _brief_door(dest_from_door(f["door_to_door"]))
        weights = f.get("transit_weights") or {}
        if f.get("transit_hubs"):
            # full breakdown only for the off-peak route to the hubs that weigh in paris_minutes
            g["transit_hubs"] = {hub: {mode: {p: _brief_option(o, weights.get(hub, 0) > 0 and p == "offpeak")
                                              for p, o in per.items()}
                                       for mode, per in modes.items()} for hub, modes in f["transit_hubs"].items()}
            g.pop("transit_weights", None)          # given once at the top of the slim export
        if f.get("transit_options") is not None:
            # best option per access mode only: the ones used by the off-peak route to the weighted hubs
            used = {(o["station"], o["line"]) for hub, modes in (f.get("transit_hubs") or {}).items()
                    if weights.get(hub, 0) > 0 for per in modes.values() for o in [per.get("offpeak")] if o}
            g["transit_options"] = [
                {k: o.get(k) for k in ("station", "line", "mode", "walk_min", "walk_min_min", "walk_min_max",
                                       "bike_min", "walk_reachable", "bike_reachable", "peak_trains_per_hour",
                                       "offpeak_trains_per_hour", "wait_peak_min", "wait_offpeak_min")}
                for o in f["transit_options"] if (o["station"], o["line"]) in used]
        if f.get("safety"):
            g["safety"] = {"insee": f["safety"]["insee"], "commune": f["safety"]["commune"],
                           "composites": f["safety"]["composites"],
                           "rates": {k: {kk: v.get(kk) for kk in ("rate_3y", "estimated", "percentile_scope")}
                                     for k, v in f["safety"]["rates"].items()}}
        if f.get("neighbourhood"):
            nb = f["neighbourhood"]
            park = nb.get("nearest_park")
            g["neighbourhood"] = {"within_10min": nb["within_10min"], "vie_quartier": nb.get("vie_quartier"),
                                  "nearest_park": None if not park else {k: park.get(k) for k in (
                                      "name", "area_m2", "walk_min", "walk_min_min", "walk_min_max")}}
        if f.get("town"):
            keep = ("commune", "vie_commune", "restaurants_cafes_bars_pour_1000", "boulangeries_pour_1000",
                    "lieux_culturels_pour_1000", "part_vert_ou_eau", "equipements_presents", "a_marche", "a_cinema",
                    "a_piscine", "a_bibliotheque", "a_theatre", "bord_eau")
            g["town"] = {k: f["town"].get(k) for k in keep}
        out["features"] = g
    if listing.get("dest"):
        # transit: numbers only, as door_to_door above; drive / bike rows are small and travel as they are
        out["dest"] = {k: (dict(v, data=_brief_door(v["data"])) if v.get("mode") == "transit" and isinstance(v.get("data"), dict)
                           else v) for k, v in listing["dest"].items()}
    est = listing.get("aesthetic_estimate")
    if est and est.get("basis") != look.RULE_BASIS:     # the model's own words stay in ai.aesthetic.justification: not twice
        out["aesthetic_estimate"] = {k: v for k, v in est.items() if k != "note"}
    ai = listing.get("ai")
    if ai:
        a = {}
        for k, v in ai.items():
            if k in ("photo_notes", "questions_for_visit", "look_previous"):
                continue
            if k == "meta":
                a[k] = {m: v.get(m) for m in ("model", "prompt_version", "enriched_at", "photos_read")}
            elif k == "red_flags":
                a[k] = [x.get("flag") for x in v]
            elif isinstance(v, dict):
                a[k] = {kk: vv for kk, vv in v.items() if kk not in ("evidence", "reasons")}
            else:
                a[k] = v
        out["ai"] = a
    return out


def load_listings_slim(db_path: str | Path | None = None, cfg: Config | None = None, statuses=None) -> list[dict]:
    """Slim list view (see `slim`). The detail view reads the full object with `get_listing(id)`."""
    return [slim(l) for l in load_listings(db_path, cfg, statuses)]


def export_slim(db_path: str | Path | None = None, cfg: Config | None = None, statuses=None) -> dict:
    cfg = cfg or load_config()
    full = export(db_path, cfg, statuses)
    weights = next((l["features"]["transit_weights"] for l in full["listings"]
                    if l.get("features") and l["features"].get("transit_weights")), None)
    full["listings"] = [slim(l) for l in full["listings"]]
    full["view"] = "slim"
    full["transit_weights"] = weights
    return full


def get_listing(listing_id: int, db_path: str | Path | None = None, cfg: Config | None = None,
                with_raw: bool = False) -> dict | None:
    """The full object of one listing (same shape as an item of `load_listings`), or None."""
    if db_path is None:
        cfg = cfg or load_config()
        db_path = cfg.db_path
    croot = _captures_root(db_path, cfg)
    conn = connect_readonly(db_path)
    try:
        has_enr = conn.execute("SELECT 1 FROM sqlite_master WHERE name='enrichments'").fetchone()
        has_kinds = adkind.has_table(conn)
        has_schemes = employer.has_table(conn)
        model = ChargesModel.from_conn(conn)

        def one(lid: int, raw: bool) -> dict | None:
            row = conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
            if row is None:
                return None
            feat = conn.execute("SELECT * FROM features WHERE listing_id=?", (lid,)).fetchone()
            enr = conn.execute("SELECT * FROM enrichments WHERE listing_id=?", (lid,)).fetchone() if has_enr else None
            kind = (conn.execute("SELECT kind, basis, reason FROM ad_kinds WHERE listing_id=?", (lid,)).fetchone()
                    if has_kinds else None)
            hist = [{"at": h["changed_at"], "field": h["field"], "old": _loads(h["old_value"]),
                     "new": _loads(h["new_value"]), "note": h["note"], "run_id": h["run_id"]}
                    for h in conn.execute("SELECT * FROM listing_history WHERE listing_id=? ORDER BY id", (lid,))]
            o = _listing(row, feat, hist, raw, enr, croot, model, dict(kind) if kind else None,
                         employer.row(conn, lid) if has_schemes else False, _dest_rows(conn, lid).get(lid),
                         _sale_rows(conn, lid).get(lid))
            programme.apply(o, programme.load_row(conn, lid))
            return o

        out = one(listing_id, with_raw)
        if out is None:
            return None
        members = [out]
        if out.get("dup_group"):
            members += [m for (i,) in conn.execute("SELECT listing_id FROM features WHERE dup_group=? AND listing_id<>?",
                                                   (out["dup_group"], listing_id)).fetchall()
                        if (m := one(i, False)) is not None]
        photo_rows = gallery.load_rows(conn, [m["id"] for m in members])
        for m in members:
            gallery.arrange(m, (photo_rows or {}).get(m["id"]))
        attach_dups(members, *_dup_tables(conn), tie_eur=_tie_eur(cfg),
                    photo_rows=photo_rows if len(members) > 1 else None,
                    rule=_gallery_rule(cfg), crops=gallery.load_crops(conn) if len(members) > 1 else None,
                    unknown_days=_unknown_days(cfg))
        return out
    finally:
        conn.close()
