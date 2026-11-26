"""Une pièce où travailler : plus de chambres que de chambres occupées, ou un bureau cité par l'annonce."""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    occupied = params.get("chambres_occupees", 1)
    home = (listing.sheet or {}).get("home") or {}
    beds = listing.fields.get("bedrooms")
    if beds is None:
        beds = home.get("bedroom_count")
    said = answers["bureau_cite"]                       # text analyzer, declared in criterion.toml
    if said.known and said.value is True:
        return Result.yes(evidence=said.evidence, confidence=said.confidence)
    if beds is not None and beds > occupied:
        return Result.yes(evidence=f"{beds} chambres pour {occupied} occupée(s)", confidence=0.7)
    if said.known:                                      # the text says there is none
        return Result.no(evidence=said.evidence, confidence=said.confidence)
    if beds is not None:
        return Result.no(evidence=f"{beds} chambre(s), aucun bureau cité", confidence=0.5)
    return unknown("ni nombre de chambres, ni mention d'un bureau")
