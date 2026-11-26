"""Nature of a SALE (lot H, docs/ARCHITECTURE-H.md §11.2): a plain sale, or one the household may not want.

One verdict per sale row, kept in the table `sale_kinds` (db.py):

    kind    standard        a plain sale (nothing below found)
            viager          sold "en viager" (a lump sum and a life annuity), free or occupied
            bare_ownership  "nue-propriété": the usufruct stays with someone else
            auction         an auction: "vente aux enchères", "adjudication", "mise à prix", "vente interactive"
            share           shares or a part: "parts de SCI", "quote-part", "indivision", "multipropriété"
            occupied        sold with a tenant in place: "vendu loué", "locataire en place", "bail en cours"
    reason  the sentence of the ad that says it, quoted (« … »); None for a plain sale

Text rules only, conservative: a word said negatively ("pas de viager", "non occupé", "libre de toute occupation")
does not count. The first kind of the order above wins (a "viager occupé" is a viager). The page cuts the kinds the
household refuses (criteria.json, cost cut `sale_kind`) and shows the quoted sentence. Refreshed whenever a sale is
stored (store.upsert_listing); a rental row never gets a verdict.
"""
from __future__ import annotations

import re
import sqlite3

from ..db import utcnow
from . import textrules

KINDS = ("standard", "viager", "occupied", "bare_ownership", "auction", "share")
RULES = (            # checked in this order: the first that matches gives the kind
    ("viager", re.compile(r"\bviag(?:er|[eè]re)s?\b|\brente\s+viag", re.I)),
    ("bare_ownership", re.compile(r"\bnue?s?[-\s]propri[ée]t[ée]s?\b|\busufruit", re.I)),
    ("auction", re.compile(r"\bench[èe]res?\b|\badjudication\b|\bmise\s+[àa]\s+prix\b|\bvente\s+(?:notariale\s+)?interactive\b|"
                           r"\b36\s*h\s*immo\b|\bvente\s+judiciaire\b", re.I)),
    ("share", re.compile(r"\bparts?\s+(?:sociales?|de\s+(?:la\s+)?(?:sci|soci[ée]t[ée]))\b|\bquote[-\s]parts?\b|"
                         r"\bindivision\b|\bmultipropri[ée]t[ée]\b|\btemps\s+partag[ée]\b", re.I)),
    ("occupied", re.compile(r"\bvendue?s?\s+lou[ée]e?s?\b|\bvente\s+occup[ée]e\b|\blocataires?\s+en\s+place\b|\bbail\s+en\s+cours\b|"
                            r"\b(?:actuellement\s+)?(?:lou[ée]e?|occup[ée]e?)\s+par\s+(?:un|une|des|ses|le|la|les)?\s*locataires?\b|"
                            r"\b(?:bien|appartement|maison|logement)\s+(?:vendue?\s+)?occup[ée]e?\b", re.I)),
)
# a word said negatively just before: "pas de viager", "non occupé", "hors indivision", "sans locataire en place"
_DENIED = re.compile(r"(?:\bpas|\bnon|\bni|\bsans|\bhors|\baucune?|\bjamais)\s+(?:(?:de|d['’]|en|un|une|le|la|les|du)\s*){0,2}$", re.I)
_FREE = re.compile(r"\blibres?\s+(?:de\s+toute\s+occupation|d['’]\s*occupation|[àa]\s+la\s+vente)\b", re.I)


def classify(title: str | None, description: str | None) -> dict:
    """{kind, reason} of a sale from its title and description; reason = the sentence that says it, quoted."""
    clauses = textrules._clauses(title or "") + textrules._clauses(description or "")
    for kind, rule in RULES:
        for clause in clauses:
            for m in rule.finditer(clause):
                if _DENIED.search(clause[:m.start()]):
                    continue
                if kind == "occupied" and _FREE.search(clause):
                    continue
                return {"kind": kind, "reason": "« " + re.sub(r"\s+", " ", clause).strip()[:190] + " »"}
    return {"kind": "standard", "reason": None}


def refresh_one(conn, listing_id: int, now: str | None = None) -> str | None:
    """Recompute and store the verdict of one SALE inside the caller's transaction (no commit). Returns its kind,
    None for a rental row, an unknown id or a database without the table. Never raises on an older database."""
    try:
        row = conn.execute("SELECT title, description, deal FROM listings WHERE id=?", (listing_id,)).fetchone()
        if row is None or row[2] != "buy":
            return None
        v = classify(row[0], row[1])
        cur = conn.execute("SELECT kind, reason FROM sale_kinds WHERE listing_id=?", (listing_id,)).fetchone()
        if cur is None or tuple(cur) != (v["kind"], v["reason"]):
            conn.execute("INSERT INTO sale_kinds(listing_id, kind, reason, decided_at) VALUES (?,?,?,?) "
                         "ON CONFLICT(listing_id) DO UPDATE SET kind=excluded.kind, reason=excluded.reason, "
                         "decided_at=excluded.decided_at", (listing_id, v["kind"], v["reason"], now or utcnow()))
        return v["kind"]
    except sqlite3.OperationalError:
        return None
