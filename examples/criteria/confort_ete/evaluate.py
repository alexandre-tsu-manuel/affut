"""Summer comfort, a score 0..1: `base`, plus or minus the points of [params] for each sign found.

Signs: through flat (keyword), air conditioning (keyword), top floor (floor == floors_in_building). With no sign
known at all, the score is unknown rather than `base`.
"""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    score, signs = params.get("base", 0.5), []
    if answers["traversant"].known and answers["traversant"].value:
        score += params.get("traversant", 0.25)
        signs.append("traversant")
    if answers["clim"].known and answers["clim"].value:
        score += params.get("climatisation", 0.25)
        signs.append("climatisé")
    floor, floors = answers["etage"], answers["etages"]
    if floor.known and floors.known:
        if floor.value >= floors.value:
            score += params.get("dernier_etage", -0.25)
            signs.append("dernier étage")
        else:
            signs.append("pas au dernier étage")
    if not signs:
        return unknown("aucun indice sur le confort d'été")
    return Result.score(score, evidence=", ".join(signs), confidence=0.6)
