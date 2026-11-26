"""Weighted surface: surface * coef_surface + outdoor m² * coef_exterieur.

The surface comes from the `surface` field question, or else from the floor plan when it prints one. An unknown
outdoor space counts as 0 m²; an unknown surface makes the whole value unknown.
"""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    surface = answers["surface"].value if answers["surface"].known else (listing.plan or {}).get("surface")
    if surface is None:
        return unknown("surface inconnue")
    outdoor = answers["exterieur"].value if answers["exterieur"].known else 0
    total = surface * params.get("coef_surface", 1.0) + outdoor * params.get("coef_exterieur", 0.5)
    return Result.number(round(total, 1), evidence=f"{surface:g} m² + {outdoor:g} m² d'extérieur", confidence=0.9)
