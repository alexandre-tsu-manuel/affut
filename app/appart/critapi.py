"""Everything a criterion written on the server sees of the core (docs/ARCHITECTURE.md §8.4).

A criterion folder `<criteria_dir>/<slug>/` may hold an `evaluate.py`. That module imports only this module and the
standard library, and defines

    def evaluate(listing: Listing, answers: Mapping[str, Answer], params: Mapping[str, Any]) -> Result
    def consolidate(results: Mapping[int, Result], listings: Mapping[int, Listing],
                    params: Mapping[str, Any]) -> Mapping[int, Result]          # optional

`consolidate` gets the results of the listings just evaluated, and in `listings` those listings plus every other
publication and lot of their duplicate groups and programmes, whatever their status (those have no result); it
returns new results for some ids of `results` (other ids are ignored). `params` is one table for the whole
household, never per member.

A module never talks to a model: it declares its questions in `criterion.toml` ([[ask]]), the core asks them, caps
and caches them, then `evaluate` combines the answers. It receives read-only copies: no database, no configuration,
no secret, no file path. This API is versioned: API_VERSION enters the fingerprint of every criterion value.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

API_VERSION = 1
EVIDENCE_MAX = 200
REASONS = ("unknown", "no_text", "no_photo", "no_plan", "model_off", "failed", "not_yet")
SETTLED_REASONS = tuple(r for r in REASONS if r != "not_yet")     # an answer that will not change by waiting

__all__ = ["API_VERSION", "Answer", "Listing", "Photo", "Result", "unknown", "frozen"]


def frozen(v: Any) -> Any:
    """A read-only deep copy: dicts become MappingProxyType, lists become tuples."""
    if isinstance(v, Mapping):
        return MappingProxyType({k: frozen(x) for k, x in v.items()})
    if isinstance(v, (list, tuple)):
        return tuple(frozen(x) for x in v)
    return v


def _empty() -> Mapping[str, Any]:
    return MappingProxyType({})


@dataclass(frozen=True)
class Photo:
    n: int                            # 1-based position in the listing's gallery, as shown on the page
    kind: str | None = None           # photo | plan | energy | logo | situation | None (not classified yet)
    cached: bool = False              # the file is in the photo cache (a `photos` question can read it)


@dataclass(frozen=True)
class Listing:
    id: int
    key: str                                              # "source:source_id"
    deal: str = "rent"                                    # rent | buy
    title: str = ""
    description: str = ""
    fields: Mapping[str, Any] = field(default_factory=_empty)     # normalised columns: surface, rooms, bedrooms,
    #                                     floor, elevator, cellar, balcony, terrace, parking, year_built, dpe,
    #                                     rent_cc, price, city, insee...
    facts: Mapping[str, Any] = field(default_factory=_empty)      # what the source publishes outside the columns
    features: Mapping[str, Any] = field(default_factory=_empty)   # features.data: home, text, stations...
    dest: Mapping[str, float] = field(default_factory=_empty)     # minutes per destination id
    sheet: Mapping[str, Any] | None = None                # enrichment sheet as stored, former fields included
    photos: tuple[Photo, ...] = ()                        # never a file path
    plan: Mapping[str, Any] | None = None                 # what the floor plan prints: surface, rooms, lot, floor
    flat: str | None = None                               # "flat-<n>": the home this publication shows, shared by
    #                                     its other publications (n: smallest listing id of the home); None when
    #                                     the listing is in no duplicate group (published once)
    group: Mapping[str, Any] | None = None                # duplicate group {"id": "dup-<n>", "kind": "same" | "lots"}:
    #                                     same = one home published several times; lots = twin lots of one
    #                                     programme, each lot its own `flat`; None when published once
    programme: Mapping[str, Any] | None = None            # {"id": "prg-<n>", "lots", "listings"} of a new-build
    #                                     programme (lots: its flats, listings: its publications); None outside any
    legacy: Mapping[str, Any] | None = None               # frozen legacy data: what the former version computed
    #                                     and the current one no longer does, {"surface_eff": m², "office_room": bool,
    #                                     "cat_safe": bool} (keys holding a value only): a one-time copy at migration
    #                                     time, never refreshed, possibly stale; None for a listing collected since.
    #                                     Prefer the current facts; use it only as a fallback (ARCHITECTURE §2.4)


@dataclass(frozen=True)
class Answer:
    """The answer of a core analyzer to one [[ask]] question."""
    known: bool
    value: bool | float | str | None = None   # tri: bool; scale: 0..1; number: a number; enum: one of the choices
    confidence: float = 0.0
    evidence: str = ""
    reason: str | None = None                 # when not known: one of REASONS

    @property
    def settled(self) -> bool:
        """Known, or unknown for a final reason (not `not_yet`)."""
        return self.known or self.reason != "not_yet"

    @classmethod
    def not_yet(cls) -> "Answer":
        return cls(False, None, 0.0, "", "not_yet")


def _clean(text: str) -> str:
    s = "".join(ch if ch.isprintable() else " " for ch in str(text or ""))
    return " ".join(s.split())[:EVIDENCE_MAX]


@dataclass(frozen=True)
class Result:
    """The value of a criterion for one listing. `value` None: unknown."""
    value: bool | float | str | None
    confidence: float = 1.0
    evidence: str = ""

    @classmethod
    def yes(cls, evidence: str = "", confidence: float = 1.0) -> "Result":
        return cls(True, confidence, _clean(evidence))

    @classmethod
    def no(cls, evidence: str = "", confidence: float = 1.0) -> "Result":
        return cls(False, confidence, _clean(evidence))

    @classmethod
    def number(cls, x: float, evidence: str = "", confidence: float = 1.0) -> "Result":
        return cls(float(x), confidence, _clean(evidence))

    @classmethod
    def choice(cls, v: str, evidence: str = "", confidence: float = 1.0) -> "Result":
        return cls(str(v), confidence, _clean(evidence))

    @classmethod
    def score(cls, t: float, evidence: str = "", confidence: float = 1.0) -> "Result":
        """A degree of truth 0..1 (answer `scale`); clamped."""
        t = float(t)
        if math.isfinite(t):
            t = min(1.0, max(0.0, t))
        return cls(t, confidence, _clean(evidence))

    @property
    def known(self) -> bool:
        return self.value is not None


def unknown(why: str = "") -> Result:
    """The listing does not allow to know (shown with its neutral, member-set note)."""
    return Result(None, 0.0, _clean(why))
