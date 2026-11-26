"""Re-resolve the commune of the stored listings (no refetching): `python -m appart cities`."""
from __future__ import annotations

from .communes import canonicalize
from .config import Config
from .features.compute import regroup

CHUNK = 50      # rows per write transaction: other writers (collect, enrich) are never locked out for long


def _groups(conn) -> dict:
    return dict(conn.execute("SELECT listing_id, dup_group FROM features").fetchall())


def recompute(conn, cfg: Config) -> dict:
    """Set city_raw (the source's string, kept once), city (official name) and insee on every listing,
    then refresh the duplicate groups. Only these three columns are written."""
    resolver = cfg.commune_index
    rows = conn.execute("SELECT id, city, city_raw, postal_code, insee, lat, lon, geo_precision_m, raw_json "
                        "FROM listings ORDER BY id").fetchall()
    before = {r["city"] for r in rows}
    groups_before = _groups(conn)
    changed, pending = 0, 0
    for r in rows:
        raw = r["city_raw"] if r["city_raw"] is not None else r["city"]
        # the stored insee may itself come from an earlier name match: only a code given by the
        # source (Bien'ici district) is passed as such
        src_insee = None
        if '"insee_code"' in (r["raw_json"] or ""):
            src_insee = r["insee"]
        rec = canonicalize(resolver, {"city": raw, "city_raw": raw, "postal_code": r["postal_code"],
                                      "insee": src_insee, "lat": r["lat"], "lon": r["lon"],
                                      "geo_precision_m": r["geo_precision_m"]})
        if (rec["city"], rec["city_raw"], rec["insee"]) != (r["city"], r["city_raw"], r["insee"]):
            conn.execute("UPDATE listings SET city=?, city_raw=?, insee=? WHERE id=?",
                         (rec["city"], rec["city_raw"], rec["insee"], r["id"]))
            changed += 1
            pending += 1
            if pending >= CHUNK:
                conn.commit()
                pending = 0
    conn.commit()
    regroup(conn, cfg)
    conn.commit()
    groups_after = _groups(conn)
    after = {r[0] for r in conn.execute("SELECT city FROM listings")}
    return {"rows": len(rows), "changed": changed, "distinct_before": len(before), "distinct_after": len(after),
            "groups_before": len({g for g in groups_before.values() if g}),
            "groups_after": len({g for g in groups_after.values() if g}),
            "group_rows_changed": sum(1 for k, g in groups_after.items() if groups_before.get(k) != g)}


def unresolved(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT source, city_raw, city, postal_code, COUNT(*) n FROM listings WHERE insee IS NULL "
        "GROUP BY 1,2,3,4 ORDER BY n DESC")]
