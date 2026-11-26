"""Look of a flat: the wood-look floor notion and the aesthetic estimate (SCHEMA.md, "Floor and aesthetic estimate").

Pure functions, no database, no model. Used by `enrich` (what is derived from the model's answer before it is
stored) and by the read layer (what every listing carries, enriched or not).

Rules (11/2026):
  * a laminate floor ("sol stratifié", "parquet flottant") or a wood-look vinyl is worth exactly a parquet: one
    notion, the WOOD-LOOK FLOOR (`wood_floor`), true for `floor_type` parquet / stratifie / vinyle_bois;
  * a listing always has an aesthetic estimate, with its basis: the model's when its sheet has one ("photos_interieur",
    "photos_partielles", "texte"), else the rule below ("regle"). Without interior photos an estimate never exceeds
    ESTIMATE_CAP: real photos can earn more.
"""
from __future__ import annotations

import re

FLOOR_TYPES = ("parquet", "stratifie", "vinyle_bois", "carrelage", "moquette", "lino", "beton", "autre", "inconnu")
WOOD_TYPES = ("parquet", "stratifie", "vinyle_bois")
BASES = ("photos_interieur", "photos_partielles", "texte")       # of the model; the rule's is RULE_BASIS
RULE_BASIS = "regle"
ESTIMATE_CAP = 0.85            # highest score of an estimate made without interior photos
NEUTRAL = 0.5                  # nothing known: the midpoint, with a low confidence; never zero
RECENT_YEAR = 2012             # built from that year on: most likely a modern, clean interior
MID_YEAR = 2000
OLD_YEAR = 1975

_TRI = {True: "yes", False: "no", None: "unknown"}
# former `flooring` enum (sheets before LOOK_VERSION 1) <-> floor_type
_OLD_FLOORING = {"parquet": "parquet", "tiles": "carrelage", "lino": "lino", "carpet": "moquette"}
_TO_OLD_FLOORING = {"parquet": "parquet", "carrelage": "tiles", "lino": "lino", "moquette": "carpet"}
# what the former sheets wrote in the evidence of `parquet` = "no" when the floor was a laminate / wood-look vinyl
_WOOD_LOOK_RE = re.compile(r"stratifi|parquet\s+flottant|(?:imitation|aspect|effet|fa[çc]on|type)\s+(?:bois|parquet)", re.I)

_NEW_RE = re.compile(
    r"(?:programme|r[ée]sidence|immeuble|construction|b[âa]timent|appartement|logement|copropri[ée]t[ée])s?\s+"
    r"(?:de\s+standing\s+)?(?:tr[èe]s\s+)?(?:neu[fv]e?s?|r[ée]cente?s?)\b|\bjamais\s+habit|\bRT\s?2012\b|\bRE\s?2020\b|\bBBC\b|"
    r"\b(?:construi\w*|construction|livr\w+|achev\w+)\b[^.\n]{0,25}\b20(?:1[2-9]|2\d)\b", re.I)
_RENO_RE = re.compile(
    r"refai(?:t|te|ts|tes)\s+(?:enti[èe]rement\s+|totalement\s+)?[àa]\s+neuf|remis(?:e|es)?\s+[àa]\s+neuf|[ée]tat\s+neuf|"
    r"r[ée]novation\s+(?:compl[èe]te|totale|r[ée]cente|int[ée]grale)|(?<!non )(?<!pas )(?<!jamais )\br[ée]nov[ée]e?s?\b", re.I)


def wood_of(floor_type: str | None) -> bool | None:
    """The wood-look notion of a floor type: True (parquet, laminate, wood-look vinyl), False (tiles, carpet, lino,
    concrete, other), None when the type is not known."""
    if floor_type in (None, "", "inconnu"):
        return None
    return floor_type in WOOD_TYPES


def derive_parquet(floor: dict) -> dict:
    """The former `parquet` field ({value yes|no|unknown, confidence, evidence}) of a sheet, derived from its
    `floor_type` part: kept so that older readers go on working; "yes" now means a wood-look floor."""
    return {"value": _TRI[wood_of(floor.get("value"))], "confidence": floor.get("confidence", 0),
            "evidence": floor.get("evidence", "")}


def derive_flooring(floor: dict) -> dict:
    """The former `flooring` field of a sheet written by the current prompt (which no longer asks for it). Its enum
    has no word for a laminate or a wood-look vinyl: those are "unknown" there; read `floor_type` instead."""
    return {"value": _TO_OLD_FLOORING.get(floor.get("value"), "unknown"), "confidence": floor.get("confidence", 0),
            "evidence": floor.get("evidence", "")}


def cap_estimate(aesthetic: dict, interior_possible: bool = True) -> dict:
    """The `aesthetic` part of an answer with the cap applied: a basis other than "photos_interieur" never
    scores above ESTIMATE_CAP; "photos_interieur" is not accepted when no photo was read (`interior_possible`
    false): it becomes "texte"."""
    out = dict(aesthetic)
    if out.get("basis") == "photos_interieur" and not interior_possible:
        out["basis"] = "texte"
    if out.get("basis") != "photos_interieur" and isinstance(out.get("score"), (int, float)):
        out["score"] = min(out["score"], ESTIMATE_CAP)
    return out


def floor_of(ai: dict | None) -> dict:
    """{"floor_type", "wood_floor", "note"} of a sheet (all None without one).
    A sheet with the `floor_type` part: its value ("inconnu" -> None). An older sheet: bridged from its former
    `parquet` / `flooring` fields until `enrich --outdated` rewrites it: parquet "yes" -> parquet; parquet "no" whose
    evidence names a laminate or a wood-look floor ("stratifié", "imitation bois") -> stratifie, wood-look true;
    else the former flooring word (tiles -> carrelage ...), wood-look false when parquet was "no"."""
    none = {"floor_type": None, "wood_floor": None, "note": None}
    if not ai:
        return none
    ft = ai.get("floor_type")
    if isinstance(ft, dict):
        value = None if ft.get("value") in (None, "inconnu") else ft["value"]
        return {"floor_type": value, "wood_floor": wood_of(value), "note": ft.get("note") or None}
    pq = ai.get("parquet") if isinstance(ai.get("parquet"), dict) else {}
    fl = ai.get("flooring") if isinstance(ai.get("flooring"), dict) else {}
    if pq.get("value") == "yes":
        return {"floor_type": "parquet", "wood_floor": True, "note": None}
    if _WOOD_LOOK_RE.search(str(pq.get("evidence") or "")):
        return {"floor_type": "stratifie", "wood_floor": True, "note": None}
    value = _OLD_FLOORING.get(fl.get("value"))
    if value == "parquet":                  # flooring said parquet while `parquet` did not confirm it
        return {"floor_type": "parquet", "wood_floor": True, "note": None}
    if pq.get("value") == "no" or value:
        return {"floor_type": value, "wood_floor": False, "note": None}
    return none


def recency(listing: dict, ai: dict | None = None) -> dict:
    """What the listing says about its age and state, without a model: {"year", "new" (new-build or recent residence
    in the text, or a sheet's building_period after_2015), "renovated" (text, or a sheet's renovated_or_recent),
    "dpe" (A..G or None)}."""
    year = listing.get("year_built")
    year = int(year) if isinstance(year, (int, float)) and 1700 <= year <= 2100 else None
    text = f"{listing.get('title') or ''}\n{listing.get('description') or ''}"
    dpe = listing.get("dpe") if listing.get("dpe") in tuple("ABCDEFG") else None
    period = ((ai or {}).get("building_period") or {}).get("value") if isinstance((ai or {}).get("building_period"), dict) else None
    reno_ai = ((ai or {}).get("renovated_or_recent") or {}).get("value") if isinstance((ai or {}).get("renovated_or_recent"), dict) else None
    return {"year": year, "period": period, "new": bool(_NEW_RE.search(text)) or period == "after_2015",
            "renovated": bool(_RENO_RE.search(text)) or reno_ai == "yes", "dpe": dpe}


def rule_estimate(listing: dict, ai: dict | None = None) -> dict:
    """Deterministic aesthetic estimate of a listing that has no model estimate (not enriched yet, or a sheet from
    before the estimate): {"score" 0..1, "basis": "regle", "confidence", "note" (French)}.

        situation (first that applies)                                   score   good DPE (A-C)  poor DPE (E-G)
        built >= 2012, new-build / recent residence in the text          0.75        +0.05           -0.05
        renovated / "refait à neuf" (text, or the sheet says so)         0.68        +0.04           -0.04
        built 2000-2011                                                  0.62        +0.04           -0.04
        built 1975-1999                                                  0.50        +0.05           -0.05
        built before 1975, no renovation mentioned                       0.42        +0.05           -0.08
        age unknown: DPE A or B 0.66, C 0.58, D 0.50, E-G 0.40, nothing known 0.50 (confidence 0.15)

    A wood-look floor known from the sheet adds 0.04, another known floor takes 0.03. Never above ESTIMATE_CAP,
    never zero. The model's estimate, when the sheet has one, replaces this (`aesthetic_of`)."""
    r = recency(listing, ai)
    year, dpe = r["year"], r["dpe"]
    good, poor = dpe in ("A", "B", "C"), dpe in ("E", "F", "G")
    mid = (year is not None and MID_YEAR <= year < RECENT_YEAR) or (year is None and r["period"] == "2000_2015")
    parts, conf = [], 0.3

    def adj(up: float, down: float) -> float:
        return up if good else -down if poor else 0.0

    if (year is not None and year >= RECENT_YEAR) or r["new"]:
        score = 0.75 + adj(0.05, 0.05)
        parts.append(f"construit en {year}" if year is not None and year >= RECENT_YEAR else "logement neuf ou résidence récente")
        conf = 0.45 if dpe else 0.4
    elif r["renovated"]:
        score = 0.68 + adj(0.04, 0.04)
        parts.append("rénové ou refait à neuf" + (f", construit en {year}" if year is not None else ""))
        conf = 0.35
    elif mid:
        score = 0.62 + adj(0.04, 0.04)
        parts.append(f"construit en {year}" if year is not None else "construit entre 2000 et 2015")
        conf = 0.35
    elif year is not None and year >= OLD_YEAR:
        score = 0.50 + adj(0.05, 0.05)
        parts.append(f"construit en {year}")
    elif year is not None:
        score = 0.42 + adj(0.05, 0.08)
        parts.append(f"construit en {year}, sans rénovation mentionnée")
    elif dpe:
        score = {"A": 0.66, "B": 0.66, "C": 0.58, "D": 0.50}.get(dpe, 0.40)
        parts.append("âge inconnu")
        conf = 0.25
    else:
        score, conf = NEUTRAL, 0.15
        parts.append("ni âge, ni état, ni DPE connus")
    if dpe:
        parts.append(f"DPE {dpe}")
    wood = floor_of(ai)["wood_floor"]
    if wood is True:
        score += 0.04
        parts.append("parquet ou stratifié")
    elif wood is False:
        score -= 0.03
        parts.append("ni parquet ni stratifié")
    return {"score": round(max(0.2, min(ESTIMATE_CAP, score)), 2), "basis": RULE_BASIS, "confidence": conf,
            "note": "Estimation par règle (année, état, DPE), sans avis de l'IA : " + ", ".join(parts)}


def aesthetic_of(listing: dict, ai: dict | None = None) -> dict:
    """The aesthetic estimate every listing carries: {"score", "basis", "confidence", "note"}.
    The sheet's when it has a score (basis: the one it states; a sheet from before the estimate only scored photos:
    "photos_interieur"); otherwise `rule_estimate` (basis "regle")."""
    a = (ai or {}).get("aesthetic")
    if isinstance(a, dict) and isinstance(a.get("score"), (int, float)):
        basis = a.get("basis") if a.get("basis") in BASES else "photos_interieur"
        return {"score": a["score"], "basis": basis, "confidence": a.get("confidence"),
                "note": a.get("justification") or None}
    return rule_estimate(listing, ai)


def attach(out: dict, ai: dict | None) -> None:
    """Sets on a listing of the read layer: `floor_type`, `wood_floor`, `floor_note`, `aesthetic_estimate`,
    `aesthetic_basis`; and makes the `parquet` shortcut follow the wood-look notion (None without a sheet)."""
    fl = floor_of(ai)
    out["floor_type"], out["wood_floor"], out["floor_note"] = fl["floor_type"], fl["wood_floor"], fl["note"]
    if ai:
        out["parquet"] = _TRI[fl["wood_floor"]]
    out["aesthetic_estimate"] = aesthetic_of(out, ai)
    out["aesthetic_basis"] = out["aesthetic_estimate"]["basis"]
