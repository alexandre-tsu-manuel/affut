"""The core analyzers of the generic criteria framework (docs/ARCHITECTURE-K.md §12.2.3).

An analyzer receives one [[ask]] question and one listing and returns a critapi.Answer
{known, value, confidence, evidence, reason}. Three need no model (`field`, `keyword`, `poi`); three read the listing
with the enrichment model through llm.call (`text`, `photos`, `plan`). Lot K, sub-lot KA fills this module; the
names below are the frozen interface of K0.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

ANALYZER_VERSION = 1
ANALYZERS = ("text", "photos", "plan", "field", "keyword", "poi")
MODEL_ANALYZERS = ("text", "photos", "plan")
# keys of an [[ask]] that are the analyzer's own parameters (they enter its fingerprint as `spec`)
SPEC_KEYS = ("path", "op", "value", "zero", "full", "any", "none", "absent", "category", "max_walk_min", "full_min",
             "zero_min")


def normalise_question(q: str | None) -> str:
    """A question as it enters the fingerprint: spaces collapsed, trimmed."""
    return " ".join(str(q or "").split())


def ask_fp(ask: Mapping[str, Any], answer: str | None = None) -> str:
    """sha256([ANALYZER_VERSION, analyzer, normalised question, guidance, answer, choices, select, max_photos, spec])
    [:16]: the key of analyzer_answers. Two criteria asking the same question share the answer. `answer`: the
    criterion's answer type when the question does not give its own."""
    spec = {k: ask[k] for k in SPEC_KEYS if k in ask}
    parts = [ANALYZER_VERSION, ask.get("analyzer"), normalise_question(ask.get("question")),
             normalise_question(ask.get("guidance")), ask.get("answer") or answer, list(ask.get("choices") or []),
             ask.get("select"), ask.get("max_photos"), spec]
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
