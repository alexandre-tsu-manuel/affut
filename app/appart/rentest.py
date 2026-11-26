"""Rent stated WITHOUT charges only: an ESTIMATED rent with charges, for scoring, filters and selection.

Some listings state their rent "hors charges" and give no amount of charges ("charges sur justificatif", or nothing):
`rent_cc` is NULL, `rent_hc` is set, `charges` is NULL. The facts stay as stated — nothing here is ever written
into `listings.rent_cc` or `listings.charges`. What is added, at read time, is an estimate:

    charges  ~  surface x the MEDIAN charges per m² of the listings that state both a rent without charges and an
                amount of charges (`rent_hc` and `charges` > 0, any status), taken from
                  1. the same commune (`insee`)      when at least MIN_SAMPLE such listings exist,
                  2. else the same source            (same rule),
                  3. else every such listing.
    rent_cc_estimate = rent_hc + charges, rounded to the euro.

Used by the read layer (`rent_cc_estimate`, `rent_cc_estimated`, `charges_estimate`, and the rent inside
`total_cost_month`) and by `enrich` (selection of the listings under the rent limit). Always flagged; the basis of
the estimate travels with it.
"""
from __future__ import annotations

from statistics import median

MIN_SAMPLE = 5                   # listings needed for a commune (or a source) to speak for itself
PER_M2_RANGE = (0.3, 12.0)       # charges per m² outside this range are input errors (a yearly amount, a deposit...)


class ChargesModel:
    """Median charges per m², by commune, by source and overall."""

    def __init__(self, rows=()):
        by_commune: dict[str, list[float]] = {}
        by_source: dict[str, list[float]] = {}
        every: list[float] = []
        for r in rows:
            charges, surface = r["charges"], r["surface"]
            if not charges or not surface or charges <= 0 or surface <= 0:
                continue
            x = charges / surface
            if not PER_M2_RANGE[0] <= x <= PER_M2_RANGE[1]:
                continue
            every.append(x)
            if r["insee"]:
                by_commune.setdefault(str(r["insee"]), []).append(x)
            if r["source"]:
                by_source.setdefault(r["source"], []).append(x)
        self.commune = {k: (median(v), len(v)) for k, v in by_commune.items() if len(v) >= MIN_SAMPLE}
        self.source = {k: (median(v), len(v)) for k, v in by_source.items() if len(v) >= MIN_SAMPLE}
        self.all = (median(every), len(every)) if every else None

    @classmethod
    def from_conn(cls, conn) -> "ChargesModel":
        return cls(conn.execute("SELECT insee, source, charges, surface FROM listings "
                                "WHERE rent_hc IS NOT NULL AND charges > 0 AND surface > 0").fetchall())

    def estimate(self, listing) -> dict | None:
        """The estimate for a listing whose rent is stated without charges only, else None.
        {"rent_cc": estimated rent with charges, "charges": estimated charges, "per_m2": median used, "basis":
        "commune" | "source" | "all", "of": the commune (INSEE code) or the source, "n": listings behind the median}."""
        if listing.get("rent_cc") is not None or listing.get("rent_hc") is None or listing.get("charges") is not None:
            return None
        surface = listing.get("surface")
        if not surface or surface <= 0:
            return None
        insee, source = listing.get("insee"), listing.get("source")
        if insee and str(insee) in self.commune:
            (per_m2, n), basis, of = self.commune[str(insee)], "commune", str(insee)
        elif source in self.source:
            (per_m2, n), basis, of = self.source[source], "source", source
        elif self.all:
            (per_m2, n), basis, of = self.all, "all", None
        else:
            return None
        charges = round(per_m2 * surface)
        return {"rent_cc": round(listing["rent_hc"] + charges), "charges": charges, "per_m2": round(per_m2, 2),
                "basis": basis, "of": of, "n": n}

    def rent(self, listing) -> float | None:
        """The rent with charges to compare with a limit: stated (`rent_cc`, or `rent_hc` + `charges`), else estimated."""
        if listing.get("rent_cc") is not None:
            return listing["rent_cc"]
        if listing.get("rent_hc") is not None and listing.get("charges") is not None:
            return listing["rent_hc"] + listing["charges"]
        est = self.estimate(listing)
        return est["rent_cc"] if est else None
