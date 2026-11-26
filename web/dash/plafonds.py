"""Legal Pinel / LLI rent cap (monthly, excluding charges), from the pack "fr" (packs/fr/rent_caps.json).

The pack holds public data only: the per-m² scale by year and an example zone table (docs/ARCHITECTURE.md §5).
The communes of a search area are added locally, in <paths.data_dir>/rent_caps.json (same format, "zones" alone is
enough); a former installation's <data_dir>/regles_plafonds.md (markdown tables) is still read for its zones. A
local row replaces the pack's row of the same INSEE code. The constants below are the fallback of the scale.
    coef       = min(1.2, round(0.7 + 19 / S, 2))
    cap per m² = round(zone cap * coef, 2)
    max rent   = cap per m² * S
"""
from __future__ import annotations

import json
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

CAP_YEAR = "2026"
FALLBACK_CAPS = {"A bis": 19.71, "A": 14.64, "B1": 11.80}
ZONES = ("A bis", "A", "B1")
PACK_FILE = Path(__file__).resolve().parents[2] / "packs" / "fr" / "rent_caps.json"
LOCAL_FILE = "rent_caps.json"                 # in paths.data_dir
LEGACY_FILE = "regles_plafonds.md"            # in paths.data_dir, former installations
_ZONE_ROW = re.compile(r"^\|\s*\**([^|*]+?)\**\s*\|\s*(\d[\dAB]\d{3})\s*\|\s*\w{2,3}\s*\|\s*\**(A bis|A|B1)\**\s*\|", re.M)


def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    return re.sub(r"\bST\b", "SAINT", re.sub(r"\bSTE\b", "SAINTE", s))


def _r2(x: float) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _read(path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8") if path else ""
    except OSError:
        return ""


class Plafonds:
    """`pack`: the pack's JSON file (None: no table, every cap is None). `local`: further files of zones, JSON (the
    pack's format) or markdown (former regles_plafonds.md), read in order, later rows winning."""

    def __init__(self, pack: str | Path | None = PACK_FILE, local: tuple = ()):
        self.caps = dict(FALLBACK_CAPS)
        self.year = CAP_YEAR
        self.zone_by_insee: dict[str, str] = {}
        self.zone_by_name: dict[str, str] = {}
        self.parsed = False
        for i, path in enumerate((pack, *local)):
            text = _read(path)
            if str(path).endswith(".md"):
                for name, insee, zone in _ZONE_ROW.findall(text):
                    self._add(name, insee, zone)
            elif text:
                try:
                    doc = json.loads(text)
                except ValueError:
                    continue
                if isinstance(doc, dict):
                    self._load(doc, scale=(i == 0))

    def _add(self, name, insee, zone) -> None:
        if zone not in ZONES:
            return
        if insee:
            self.zone_by_insee[str(insee)] = zone
        if name:
            self.zone_by_name[_norm(name)] = zone

    def _load(self, doc: dict, scale: bool) -> None:
        if scale:
            caps = (doc.get("caps_per_m2") or {}).get(CAP_YEAR)
            if isinstance(caps, dict) and all(isinstance(caps.get(z), (int, float)) for z in FALLBACK_CAPS):
                self.caps = {z: float(caps[z]) for z in FALLBACK_CAPS}
                self.parsed = True
        for row in doc.get("zones") or []:
            if isinstance(row, dict):
                self._add(row.get("name"), row.get("insee"), row.get("zone"))

    def zone(self, insee: str | None, city: str | None) -> str | None:
        return self.zone_by_insee.get(insee or "") or self.zone_by_name.get(_norm(city))

    def cap(self, surface: float | None, insee: str | None, city: str | None) -> dict | None:
        """{"zone", "year", "coef", "cap_m2", "max_hc"} or None (unknown zone or surface)."""
        zone = self.zone(insee, city)
        if not zone or not surface or surface <= 0:
            return None
        coef = min(1.2, _r2(0.7 + 19.0 / surface))
        cap_m2 = _r2(self.caps[zone] * coef)
        return {"zone": zone, "year": self.year, "coef": coef, "cap_m2": cap_m2, "max_hc": _r2(cap_m2 * surface)}
