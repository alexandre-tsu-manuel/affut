"""How well-kept the interior looks on the photos (a score 0..1).

evaluate: the score of the photos analyzer, as is.
consolidate: called once per run after every evaluation; it rescales the known scores so that the lowest one of the
listings evaluated becomes 0 and the highest one 1 (a "min-max" spread). The photos analyzer tends to give close
scores; spreading them makes the criterion separate the listings better.
"""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    seen = answers["soin"]
    if not seen.known:
        return unknown("intérieur non visible sur les photos")
    return Result.score(seen.value, evidence=seen.evidence, confidence=seen.confidence)


def consolidate(results, listings, params):
    known = {i: r for i, r in results.items() if r.value is not None}
    if not params.get("spread", True) or len(known) < params.get("min_listings", 5):
        return results
    low, high = min(r.value for r in known.values()), max(r.value for r in known.values())
    if high == low:                                     # all the same: nothing to spread
        return results
    out = dict(results)
    for i, r in known.items():
        out[i] = Result.score((r.value - low) / (high - low), evidence=r.evidence, confidence=r.confidence)
    return out
