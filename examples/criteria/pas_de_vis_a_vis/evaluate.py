"""No facing building: the text answer when known, else the photos answer, else unknown."""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    for ask_id in ("texte", "vue"):
        a = answers[ask_id]
        if a.known:
            return Result(a.value, a.confidence, a.evidence)
    return unknown("ni le texte ni les photos ne montrent la vue")
