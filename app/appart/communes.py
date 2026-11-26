"""Resolve a listing to its commune (INSEE code) and give the official commune name.

Reference: data/communes_all.json (every commune of Île-de-France, Paris by arrondissement, with a
simplified contour), built by scripts/build_scope.py.

Resolution order
  1. an INSEE code given by the source;
  2. the position: exact position -> the commune that contains the point; blurred position -> the city
     stated by the source when it matches a commune of the stated postal code, else the commune that
     contains the point (blur of 500 m at most); city-level positions are never used;
  3. postal code + name, compared without case, accents, hyphens, "ST/STE", "CEDEX" and arrondissement
     suffixes, and tolerant of shortened or older names ("Herblay" for "Herblay-sur-Seine");
  4. the postal code alone, only when a single commune has it.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

MAX_BLUR_M = 500
PARTICLES = {"de", "du", "des", "la", "le", "les", "sur", "sous", "en", "et", "aux", "au", "lès", "les", "lez",
             "à", "a", "d", "l"}


def norm_name(s: str | None) -> str:
    """'ST GERMAIN EN LAYE CEDEX' / 'Saint-Germain-en-Laye' -> 'SAINT GERMAIN EN LAYE'."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    s = re.sub(r"\bCEDEX(?: \d+)?\b", " ", s)
    s = re.sub(r"\bSTE\b", "SAINTE", s)
    s = re.sub(r"\bST\b", "SAINT", s)
    s = re.sub(r"\b(\d{1,2}) ?(?:ER|E|EME|ME|ND) ?(?:ARRONDISSEMENT|ARR)?\b", r"\1", s)   # "13EME ARRONDISSEMENT"
    s = re.sub(r"\bARRONDISSEMENT\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def tidy(s: str | None) -> str | None:
    """Readable form of an unresolved city string: title case, French particles in lower case."""
    if not s or not s.strip():
        return None
    words = re.split(r"(\s+|-|')", re.sub(r"\s+", " ", s.strip()).lower())
    out, first = [], True
    for w in words:
        if not w or re.fullmatch(r"\s+|-|'", w):
            out.append(w)
            continue
        out.append(w if (w in PARTICLES and not first) else w[:1].upper() + w[1:])
        first = False
    return "".join(out)


def _in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _contains(commune: dict, lon: float, lat: float) -> bool:
    x0, y0, x1, y1 = commune["bbox"]
    if not (x0 <= lon <= x1 and y0 <= lat <= y1):
        return False
    for poly in commune["polygons"]:
        if _in_ring(lon, lat, poly[0]) and not any(_in_ring(lon, lat, hole) for hole in poly[1:]):
            return True
    return False


class CommuneResolver:
    def __init__(self, communes: list[dict], scope_insee: set[str] | None = None):
        self.communes = communes
        self.scope = scope_insee
        self.by_insee = {c["insee"]: c for c in communes}
        self.by_cp: dict[str, list[dict]] = {}
        self.by_name: dict[str, list[dict]] = {}
        for c in communes:
            c["_norm"] = norm_name(c["name"])
            self.by_name.setdefault(c["_norm"], []).append(c)
            for cp in c["postal_codes"]:
                self.by_cp.setdefault(cp, []).append(c)

    @classmethod
    def load(cls, path: Path, scope_insee: set[str] | None = None) -> "CommuneResolver":
        return cls(json.loads(Path(path).read_text(encoding="utf-8"))["communes"], scope_insee)

    # ---- the three ways ------------------------------------------------------
    def at(self, lat, lon) -> dict | None:
        """Commune whose contour contains the point."""
        if lat is None or lon is None:
            return None
        return next((c for c in self.communes if _contains(c, float(lon), float(lat))), None)

    @staticmethod
    def _same(a: str, b: str) -> bool:
        """Equal, or one is the other shortened at a word boundary ('HERBLAY' / 'HERBLAY SUR SEINE')."""
        if not a or not b:
            return False
        if a == b:
            return True
        short, long_ = sorted((a, b), key=len)
        return long_.startswith(short + " ")

    def by_name_and_cp(self, city: str | None, postal_code: str | None) -> tuple[dict | None, str | None]:
        n = norm_name(city)
        cands = self.by_cp.get(postal_code or "", [])
        if n and cands:
            exact = [c for c in cands if c["_norm"] == n]
            loose = exact or [c for c in cands if self._same(c["_norm"], n)]
            if len(loose) == 1:
                return loose[0], "postal_code+name"
            if n.startswith("PARIS") and len(cands) == 1:
                return cands[0], "postal_code+name"
        if n:
            named = self.by_name.get(n, [])
            if postal_code:                       # a homonym of another departement is not a match
                named = [c for c in named if c["department"] == postal_code[:2]]
            if len(named) == 1:
                return named[0], "name"
        if not n and len(cands) == 1:
            return cands[0], "postal_code"        # never when several communes share the postal code
        return None, None

    def resolve(self, city=None, postal_code=None, insee=None, lat=None, lon=None, precision_m=None
                ) -> tuple[dict | None, str | None]:
        """(commune, method) with method in insee | point | postal_code+name | name | postal_code, or (None, None)."""
        if insee and str(insee) in self.by_insee:
            return self.by_insee[str(insee)], "insee"
        named, how = self.by_name_and_cp(city, postal_code)
        has_point = lat is not None and lon is not None and precision_m is not None
        if has_point and float(precision_m) == 0:
            c = self.at(lat, lon)
            if c:
                return c, "point"
        elif has_point and float(precision_m) <= MAX_BLUR_M:
            if named and how == "postal_code+name":
                return named, how                 # near a border, the stated city wins over a blurred point
            c = self.at(lat, lon)
            if c:
                return c, "point"
        return named, how

    # ---- compatibility with the collectors (scope test) -------------------------
    def find(self, city: str | None, postal_code: str | None, insee: str | None = None) -> dict | None:
        """The commune when it is resolved AND inside the collection scope, else None."""
        c, _ = self.resolve(city, postal_code, insee)
        if c is None or (self.scope is not None and c["insee"] not in self.scope):
            return None
        return c


def canonicalize(resolver: CommuneResolver, record: dict) -> dict:
    """Normalized record -> same record with `city_raw` (the source's string), `city` (official commune
    name, or a tidied string when unresolved) and `insee`. Only touches records that carry a city."""
    if "city" not in record and "postal_code" not in record:
        return record
    raw = record.get("city_raw", record.get("city"))
    c, _ = resolver.resolve(raw, record.get("postal_code"), record.get("insee"), record.get("lat"),
                            record.get("lon"), record.get("geo_precision_m"))
    out = dict(record)
    out["city_raw"] = raw
    out["city"] = c["name"] if c else tidy(raw)
    out["insee"] = c["insee"] if c else None
    return out
