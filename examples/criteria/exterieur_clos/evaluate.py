"""An enclosed private outdoor space.

The text answer decides when it is known. Otherwise the fields can only say "no": the sheet says there is no
outdoor space, or the listing says neither balcony nor terrace and the sheet names no garden.
"""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    said, kind = answers["clos"], answers["genre"]
    if said.known:
        return Result(said.value, said.confidence, said.evidence)
    if kind.known and kind.value == "aucun":
        return Result.no(evidence="aucun extérieur", confidence=0.8)
    balcony, terrace = answers["balcon"], answers["terrasse"]
    none_listed = balcony.known and terrace.known and not balcony.value and not terrace.value
    if none_listed and not (kind.known and kind.value == "jardin"):
        return Result.no(evidence="ni balcon, ni terrasse, ni jardin", confidence=0.6)
    return unknown("extérieur clos ou non : l'annonce ne le dit pas")
