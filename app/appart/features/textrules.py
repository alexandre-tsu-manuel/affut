"""Rule-based extraction from the French free text of a listing (title + description).

No model, only regular expressions. Every rule returns {"value": ..., "evidence": "<matched snippet>"}
(value None when the text says nothing). The text is cut into clauses; a keyword is judged with the
words right before and after it inside its clause:

  - negation ("pas de parking", "sans cave", "non climatisé")           -> "no" / False
  - extra-cost or optional ("parking possible en supplément", "en sus") -> "optional"
  - public / street parking ("stationnement facile dans la rue")        -> "nearby"
"""
from __future__ import annotations

import re

RULES_VERSION = 1

_CLAUSE_SPLIT = re.compile(r"[.;!?\n\r•●▪■]+|\s[-–—*]\s|\s{3,}")
_NEG_BEFORE = re.compile(
    r"(?:\bpas\s+(?:de|d['’])|\bsans|\baucune?|\bni|\bnon|\babsence\s+(?:de|d['’])|\bpoint\s+de)\s*"
    r"(?:(?:de|d['’]|la|le|les|une?|possibilit[ée]|place|emplacement)\s*){0,3}$", re.I)
_NEG_AFTER = re.compile(r"^\s*(?::\s*)?(?:non\b|aucune?\b|n[ée]ant\b|pas\b|0\b)", re.I)
_OPTIONAL = re.compile(
    r"possib\w+|en\s+suppl[ée]ment|suppl[ée]mentaire|en\s+sus\b|en\s+option|optionnel\w*|en\s+plus\b|"
    r"sur\s+demande|moyennant|non\s+inclus\w*|non\s+compris\w*|[àa]\s+louer|louable|"
    r"\+\s*\d+\s*(?:€|euros?)|pour\s+\d+\s*(?:€|euros?)|\d+\s*(?:€|euros?)\s*(?:/|par)\s*mois", re.I)
_WORDS = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6}


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(text or "") if c and c.strip()]


def _snippet(clause: str, start: int, end: int, pad: int = 40) -> str:
    return re.sub(r"\s+", " ", clause[max(0, start - pad):end + pad]).strip()


def _judge(clause: str, m: re.Match, optional: bool = True) -> str:
    before, after = clause[max(0, m.start() - 45):m.start()], clause[m.end():m.end() + 45]
    if _NEG_BEFORE.search(before) or _NEG_AFTER.match(after):
        return "no"
    if optional and (_OPTIONAL.search(after) or _OPTIONAL.search(clause[max(0, m.start() - 30):m.start()])):
        return "optional"
    return "yes"


def _scan(text: str, pattern: re.Pattern, optional: bool = True, skip: re.Pattern | None = None) -> list[tuple]:
    """All judged matches: (verdict, matched text, snippet)."""
    out = []
    for clause in _clauses(text):
        for m in pattern.finditer(clause):
            if skip and skip.search(clause[max(0, m.start() - 30):m.end() + 30]):
                continue
            out.append((_judge(clause, m, optional), m.group(0).lower(), _snippet(clause, m.start(), m.end())))
    return out


def _pick(found: list[tuple], order=("yes", "optional", "no", "nearby")):
    for verdict in order:
        for f in found:
            if f[0] == verdict:
                return f
    return None


# ---- parking ---------------------------------------------------------------
_PARKING = re.compile(r"\b(?:parkings?|stationnements?|box(?:es)?|garages?)\b", re.I)
_PARKING_SKIP = re.compile(
    r"\bbox\s+(?:internet|fibre|adsl|tv|wifi|s[ée]curis[ée]e? pour v[ée]los?)|"
    r"(?:parkings?|garages?|stationnements?|box|local|locaux)\s+(?:[àa]\s+|pour\s+|des?\s+|deux[- ]roues|motos?)*"
    r"(?:v[ée]los?|deux[- ]roues|motos?|poussettes?)", re.I)
_PARKING_NEARBY = re.compile(
    r"(?:parkings?|stationnements?)\s+(?:est\s+|tr[èe]s\s+)*(?:publics?|gratuits?|faciles?|ais[ée]s?|dans\s+la\s+rue|"
    r"sur\s+(?:la\s+)?rue|sur\s+voirie|visiteurs?|[àa]\s+proximit[ée]|municipa\w+|payants?|r[ée]sidentiel)|"
    r"(?:facilit[ée]s?\s+de|proche\s+(?:du\s+|d['’]un\s+|des\s+)?)(?:parkings?|stationnements?)", re.I)


def parking(text: str) -> dict:
    """value: 'yes' (a place/box/garage comes with the flat), 'optional' (available at extra cost or on request),
    'no' (explicitly none), 'nearby' (only public/street parking is mentioned), None."""
    found = []
    for clause in _clauses(text):
        for m in _PARKING.finditer(clause):
            window = clause[max(0, m.start() - 30):m.end() + 30]
            if _PARKING_SKIP.search(window):
                continue
            near = _PARKING_NEARBY.search(clause[max(0, m.start() - 25):m.end() + 35])
            verdict = "nearby" if near else _judge(clause, m)
            found.append((verdict, m.group(0).lower(), _snippet(clause, m.start(), m.end())))
    best = _pick(found)
    if not best:
        return {"value": None, "evidence": None, "kinds": []}
    kinds = sorted({"box" if f[1].startswith("box") else "garage" if f[1].startswith("garage") else "parking"
                    for f in found if f[0] == best[0]})
    return {"value": best[0], "evidence": best[2], "kinds": kinds}


# ---- cellar ----------------------------------------------------------------
_CAVE = re.compile(r"\bcaves?\b(?!\s+[àa]\s+vins?)", re.I)


def cellar(text: str) -> dict:
    best = _pick(_scan(text, _CAVE))
    return {"value": best[0] if best else None, "evidence": best[2] if best else None}


# ---- cooling ---------------------------------------------------------------
_COOLING = re.compile(
    r"\bclimatisations?\b|\bclimatis[ée]e?s?\b|\bclim\b|pompes?\s+[àa]\s+chaleur\s+(?:air[/ -]air\s+)?r[ée]versibles?|"
    r"\bpac\s+(?:air[/ -]air\s+)?r[ée]versibles?|\br[ée]versibles?\b|rafra[iî]chissement|rafra[iî]chissante?s?|"
    r"\brafra[iî]chie?s?\b", re.I)


def cooling(text: str) -> dict:
    """value True / False (explicitly none) / None; kind: 'climatisation' | 'pac_reversible' | 'rafraichissement'."""
    found = _scan(text, _COOLING, optional=False)
    best = _pick(found)
    if not best:
        return {"value": None, "evidence": None, "kind": None}
    word = best[1]
    kind = ("climatisation" if word.startswith("clim") else
            "rafraichissement" if word.startswith("rafra") else "pac_reversible")
    return {"value": best[0] == "yes", "evidence": best[2], "kind": kind}


# ---- through apartment, top floor, shutters ---------------------------------
_THROUGH = re.compile(r"\btraversante?s?\b", re.I)
_MULTI_EXPO = re.compile(r"\b(?:double|triple)\s+(?:exposition|orientation)s?\b|\bbi[- ]orient[ée]e?\b", re.I)
_TOP = re.compile(r"(?<!avant-)(?<!avant )\bdernier\s+(?:[ée]tage|niveau)|\bet\s+dernier\b(?!\s+(?:cri|mot))|"
                  r"\bau\s+dernier\b(?!\s+(?:cri|moment))|\bsous\s+les\s+toits\b|\ben\s+attique\b", re.I)
_BEFORE_TOP = re.compile(r"\bavant[- ]dernier\s+(?:[ée]tage|niveau)", re.I)
_SHUTTERS = re.compile(r"\bvolets?\b(?:\s+(?:roulants?|[ée]lectriques?|motoris[ée]s?|battants?))*|\bpersiennes?\b|"
                       r"\bbrise[- ]soleil\b|\bbso\b|\bstores?\b(?:\s+(?:bannes?|[ée]lectriques?|occultants?|"
                       r"v[ée]nitiens?|ext[ée]rieurs?))?", re.I)


def _boolean(text: str, pattern: re.Pattern) -> dict:
    best = _pick(_scan(text, pattern, optional=False))
    return {"value": (best[0] == "yes") if best else None, "evidence": best[2] if best else None}


def through(text: str) -> dict:
    out = _boolean(text, _THROUGH)
    multi = _boolean(text, _MULTI_EXPO)
    out["multi_exposure"] = multi["value"]
    if out["evidence"] is None:
        out["evidence"] = multi["evidence"]
    return out


def top_floor(text: str) -> dict:
    m = _BEFORE_TOP.search(text or "")
    out = _boolean(text, _TOP)
    if out["value"] is None and m:
        return {"value": False, "evidence": m.group(0)}
    return out


def shutters(text: str) -> dict:
    found = _scan(text, _SHUTTERS, optional=False)
    best = _pick(found)
    if not best:
        return {"value": None, "evidence": None, "kinds": []}
    kinds = sorted({"brise_soleil" if f[1].startswith(("brise", "bso")) else "stores" if f[1].startswith("store")
                    else "volets" for f in found if f[0] == best[0]})
    return {"value": best[0] == "yes", "evidence": best[2], "kinds": kinds}


# ---- exposure ---------------------------------------------------------------
_CARD = r"(?:nord|sud|est|ouest)"
_EXPO = re.compile(
    rf"\b(?:expos(?:ition|[ée]e?s?)|orient(?:ation|[ée]e?s?)|plein)\s*(?:plein\s+|au\s+|c[oô]t[ée]\s+)?(?::\s*)?"
    rf"({_CARD}(?:\s*[-/]\s*{_CARD}|\s+et\s+{_CARD}|\s+ouest|\s+est(?=\s*(?:[,.;)]|$|et\b|avec\b)))*)", re.I)
_LETTER = {"nord": "N", "sud": "S", "est": "E", "ouest": "O"}


def parse_directions(value: str | None) -> list[str]:
    """'Sud Ouest' / 'est-ouest' -> ['O', 'S'] / ['E', 'O'] (set of cardinal points named)."""
    return sorted({_LETTER[w] for w in re.findall(_CARD, (value or "").lower())})


def exposure(text: str) -> dict:
    for clause in _clauses(text):
        m = _EXPO.search(clause)
        if m:
            label = re.sub(r"\s*[-/]\s*|\s+et\s+|\s+", "-", m.group(1).lower())
            return {"value": label, "directions": parse_directions(label),
                    "evidence": _snippet(clause, m.start(), m.end())}
    return {"value": None, "directions": [], "evidence": None}


# ---- rent-capped housing ----------------------------------------------------
_CAP_CI = re.compile(
    r"\bpinel\b|(?:sous\s+)?(?:plafonds?|conditions?)\s+de\s+(?:ressources?|revenus?|loyers?)|"
    r"loyers?\s+interm[ée]diaires?|logements?\s+interm[ée]diaires?|"
    r"loyers?\s+(?:plafonn[ée]s?|ma[iî]tris[ée]s?|mod[ée]r[ée]s?)|\bduflot\b|\bscellier\b|\bborloo\b|"
    r"pr[êe]t\s+locatif\s+(?:interm[ée]diaire|social)", re.I)
_CAP_ACRONYM = re.compile(r"\b(LLI|PLI|PLS)\b")


def rent_cap_mentions(text: str) -> dict:
    text = text or ""
    hits = [(m.start(), re.sub(r"\s+", " ", m.group(0).lower())) for m in _CAP_CI.finditer(text)]
    hits += [(m.start(), m.group(1)) for m in _CAP_ACRONYM.finditer(text)]
    hits.sort()
    mentions = list(dict.fromkeys(h[1] for h in hits))
    ev = _snippet(text, hits[0][0], hits[0][0] + len(hits[0][1])) if hits else None
    return {"value": bool(mentions) or None, "mentions": mentions, "evidence": ev}


# ---- furnished, flat sharing -------------------------------------------------
_FURNISHED = re.compile(
    r"\bmeubl[ée]e?s?\b(?<!meuble)(?<!meubles)|"
    r"\b(?:appartement|appart|studio|logement|location|lou[ée]e?|bien|maison|t\d|f\d)\s+(?:enti[èe]rement\s+)?"
    r"meubl[ée]e?\b", re.I)
_FURNISHED_SKIP = re.compile(r"(?:cuisine|salle\s+de\s+bains?|salle\s+d['’]eau|sdb|sde)\s+(?:est\s+)?"
                             r"(?:enti[èe]rement\s+)?(?:am[ée]nag[ée]e\s+(?:et\s+)?)?meubl", re.I)
_UNFURNISHED = re.compile(r"\bnon[- ]meubl[ée]e?s?\b|\blou[ée]e?\s+vide\b|\blocation\s+vide\b|\bvide\s+de\s+meubles?\b|"
                          r"\blocation\s+nue\b|\blou[ée]e?\s+nue?\b", re.I)


def furnished(text: str) -> dict:
    """value True when the text says the flat is let furnished, False when it says unfurnished."""
    m = _UNFURNISHED.search(text or "")
    if m:
        return {"value": False, "evidence": _snippet(text, m.start(), m.end())}
    for clause in _clauses(text):
        for m in _FURNISHED.finditer(clause):
            if _FURNISHED_SKIP.search(clause[max(0, m.start() - 45):m.end()]):
                continue
            verdict = _judge(clause, m, optional=False)
            return {"value": verdict == "yes", "evidence": _snippet(clause, m.start(), m.end())}
    return {"value": None, "evidence": None}


_COLOC = re.compile(r"\bco-?locations?\b|\bco-?locataires?\b", re.I)
_COLOC_NO = re.compile(r"(?:non\s+(?:accept[ée]e?s?|autoris[ée]e?s?|souhait[ée]e?s?|possible)|interdite?s?|impossible|"
                       r"refus[ée]e?s?|exclue?s?|s['’]abstenir|pas\s+accept[ée]e?s?)", re.I)
# Wording that says a ROOM of a shared flat is rented (not what a household looking for a dwelling wants), not the whole dwelling.
# "idéal pour / possible / acceptée / adapté à une colocation", "famille ou colocation" say the whole flat is
# rented and match nothing here: they are no flag at all.
_ROOM_ONLY = re.compile(
    r"\bchambres?\b[^.;!?\n]{0,40}?\b(?:en|dans\s+(?:une|la|cette|notre)|au\s+sein\s+d['’]une|d['’]une)\s+co-?location|"
    r"\bco-?location\s+de\s+\d+\s+(?:chambres?|personnes?|co-?locataires?)|"
    r"\ben\s+co-?location\s+de\s+\d+|"
    r"\blou[ée]e?s?\s+en\s+co-?location|\bpr[ée]vue?\s+pour\s+\d+\s+co-?locataires?|"
    r"\b(?:grande|belle|nouvelle)\s+co-?location\b|"
    r"\bune\s+chambre\s+(?:est\s+|se\s+)?(?:disponible|libre|lib[èe]re|[àa]\s+louer)|"
    r"\bchambres?\s+(?:disponibles?|libres?)\s+(?:dans|en)\b|"
    r"\b(?:bail|baux)\s+individuels?\b|"
    r"\bloyer\s+(?:par|/)\s*chambre|\d\s*(?:€|euros?)\s*(?:par|/)\s*chambre|"
    r"\bco-?living\b|"
    r"\b(?:rejoindre|rejoignez|int[ée]grer|int[ée]grez)\b[^.;!?\n]{0,30}\bco-?location|"
    r"\b(?:re)?cherch\w+\s+(?:(?:un|une|des|son|notre|nos|le|la)\s+)?(?:\w+\s+)?co-?locataires?|"
    r"\bco-?locataires?\s+(?:en\s+place|actuels?|d[ée]j[àa]|pr[ée]sents?)", re.I)


def flat_sharing(text: str) -> dict:
    """value 'yes' only when the wording says a room of a shared flat is rented (room in a flat-share,
    individual lease, rent per room, co-living); 'no' when flat sharing is explicitly refused; None otherwise,
    including "idéal pour / possible / acceptée ... colocation", which means the whole dwelling is rented.
    A fallback before the AI sheet's `room_only`."""
    found = []
    for clause in _clauses(text):
        for m in _COLOC.finditer(clause):
            if _judge(clause, m, optional=False) == "no" or _COLOC_NO.search(clause[m.end():m.end() + 40]):
                found.append(("no", m.group(0).lower(), _snippet(clause, m.start(), m.end())))
    for m in _ROOM_ONLY.finditer(text or ""):
        found.append(("yes", m.group(0).lower(), _snippet(text, m.start(), m.end())))
    best = _pick(found, order=("yes", "no"))
    return {"value": best[0] if best else None, "evidence": best[2] if best else None}


# ---- room hints -----------------------------------------------------------
_TYPE = re.compile(r"\b[TF]\s?([1-9])\b(?!\s*(?:m²|m2))|\btype\s+([1-9])\b", re.I)
_PIECES = re.compile(r"\b(\d{1,2}|deux|trois|quatre|cinq|six)\s+pi[èe]ces\b", re.I)
_BEDROOMS = re.compile(r"\b(\d|une?|deux|trois|quatre|cinq)\s+(?:(?:belles?|grandes?|vraies?|petites?|spacieuses?)\s+)?"
                       r"chambres?\b", re.I)
_DONT = re.compile(r"\bdont\s+(\d|une?|deux|trois|quatre|cinq)\s+chambres?\b", re.I)


def _n(tok: str) -> int:
    tok = tok.lower()
    return _WORDS[tok] if tok in _WORDS else int(tok)


def room_hints(text: str) -> dict:
    """Rooms and bedrooms as the text states them ('T3 dont 2 chambres', 'trois pièces', 'deux chambres')."""
    text = text or ""
    out = {"rooms": None, "bedrooms": None, "evidence": None}
    m = _TYPE.search(text)
    if m:
        out["rooms"] = int(m.group(1) or m.group(2))
        out["evidence"] = _snippet(text, m.start(), m.end(), 30)
    else:
        m = _PIECES.search(text)
        if m:
            out["rooms"] = _n(m.group(1))
            out["evidence"] = _snippet(text, m.start(), m.end(), 30)
    m = _DONT.search(text)
    if m:
        out["bedrooms"] = _n(m.group(1))
        out["evidence"] = _snippet(text, m.start(), m.end(), 30)
    else:
        counts = [_n(m.group(1)) for m in _BEDROOMS.finditer(text)]
        if counts:
            # "deux chambres" wins; several "une chambre ..." mentions are counted one by one
            out["bedrooms"] = max(counts) if max(counts) > 1 else min(len(counts), 4)
    return out


# ---- age and state of the building -----------------------------------------------
# New-build or recent residence, renovation: facts the text states. No judgement is drawn from them here (lot K:
# a household that wants a note on them writes its own criterion).
_NEW_RE = re.compile(
    r"(?:programme|r[ée]sidence|immeuble|construction|b[âa]timent|appartement|logement|copropri[ée]t[ée])s?\s+"
    r"(?:de\s+standing\s+)?(?:tr[èe]s\s+)?(?:neu[fv]e?s?|r[ée]cente?s?)\b|\bjamais\s+habit|\bRT\s?2012\b|\bRE\s?2020\b|\bBBC\b|"
    r"\b(?:construi\w*|construction|livr\w+|achev\w+)\b[^.\n]{0,25}\b20(?:1[2-9]|2\d)\b", re.I)
_RENO_RE = re.compile(
    r"refai(?:t|te|ts|tes)\s+(?:enti[èe]rement\s+|totalement\s+)?[àa]\s+neuf|remis(?:e|es)?\s+[àa]\s+neuf|[ée]tat\s+neuf|"
    r"r[ée]novation\s+(?:compl[èe]te|totale|r[ée]cente|int[ée]grale)|(?<!non )(?<!pas )(?<!jamais )\br[ée]nov[ée]e?s?\b", re.I)


def _sheet_value(ai: dict | None, key: str):
    v = (ai or {}).get(key)
    return v.get("value") if isinstance(v, dict) else None


def recency(listing: dict, ai: dict | None = None) -> dict:
    """What the listing says about its age and state, without a model: {"year" (year_built when plausible),
    "period" (the sheet's building_period), "new" (new-build or recent residence in the text, or the sheet's
    building_period after_2015), "renovated" (in the text, or the sheet's renovated_or_recent), "dpe" (A..G or None)}."""
    year = listing.get("year_built")
    year = int(year) if isinstance(year, (int, float)) and not isinstance(year, bool) and 1700 <= year <= 2100 else None
    text = f"{listing.get('title') or ''}\n{listing.get('description') or ''}"
    dpe = listing.get("dpe") if listing.get("dpe") in tuple("ABCDEFG") else None
    period = _sheet_value(ai, "building_period")
    return {"year": year, "period": period, "new": bool(_NEW_RE.search(text)) or period == "after_2015",
            "renovated": bool(_RENO_RE.search(text)) or _sheet_value(ai, "renovated_or_recent") == "yes", "dpe": dpe}


def extract(title: str | None, description: str | None) -> dict:
    """Every text rule on title + description."""
    text = "\n".join(t for t in (title, description) if t)
    return {
        "parking": parking(text),
        "cellar": cellar(text),
        "cooling": cooling(text),
        "through": through(text),
        "top_floor": top_floor(text),
        "shutters": shutters(text),
        "exposure": exposure(text),
        "rent_cap": rent_cap_mentions(text),
        "furnished": furnished(text),
        "flat_sharing": flat_sharing(text),
        "rooms": room_hints(text),
    }


# ---- ad kind: an OFFER of a dwelling, or the ad of someone LOOKING FOR one ("demande de location") ------------
# Conservative on purpose: "wanted" needs a seeker who says, in the first person or as the first words of a
# sentence, that he looks for a DWELLING ("Recherche maison à louer", "je cherche un T3", "nous sommes à la recherche
# d'une maison", "Famille recherche T3"). Never matched: an owner looking for a tenant ("recherche locataire
# sérieux", "nous recherchons un locataire"), the reader described in an offer ("idéal pour une famille à la
# recherche d'un logement", "pour ceux qui recherchent un logement", "personne recherchant le calme"), the second
# person of an agency ("Vous recherchez un appartement ?", "à la recherche d'un bien ? contactez-nous"),
# "quartier recherché".
_AK_DWELLING = (r"(?:appartements?|apparts?|app\b|maisons?|pavillons?|logements?|locations?|studios?|duplex|villas?|"
                r"biens?\b|[tf]\s?[1-7]\b|\d\s*pi[èe]ces|chambres?)")
_AK_GAP = (r"(?:(?:[àa]\s+louer|en\s+location|en\s+urgence|urgent|urgemment|activement|actuellement|toujours|donc)\s+)*"
           r"(?:(?:une?|des|d['’]une?|petite?|grande?|belle?|jolie?)\s+){0,3}")
_AK_OBJECT = _AK_GAP + _AK_DWELLING
_AK_VERB = r"(?:re)?cherch(?:e|ons)\b"
# anywhere in a sentence: first person
_AK_FIRST = re.compile(
    rf"\b(?:je|j['’]|nous|on)\s*{_AK_VERB}\s+{_AK_OBJECT}|"
    rf"\b(?:je\s+suis|nous\s+sommes|on\s+est)\s+(?:\w+\s+){{0,2}}?[àa]\s+la\s+recherche\s+(?:de\s+|d['’]\s*){_AK_OBJECT}", re.I)
# first words of a sentence only: "Recherche maison", "Famille recherche T3", "Jeune famille sérieuse cherche appartement"
_AK_SUBJECT = (r"(?:(?:jeunes?\s+)?(?:couples?|familles?|[ée]tudiante?s?|dames?|hommes?|femmes?|retrait[ée]e?s?|salari[ée]e?s?|"
               r"fonctionnaires?|mamans?|parents?|personnes?|actifs?|infirmi[èe]re?s?|militaires?)|jeunes?\s+\w+)")
_AK_START = re.compile(
    rf"^(?:{_AK_VERB}|{_AK_SUBJECT}(?:\s+(?!qui\b|recherch|cherch)[\w'’-]+){{0,4}}\s+(?:re)?cherch(?:e|ent)\b)\s+{_AK_OBJECT}", re.I)
# an agency or a hunter looking on behalf of clients: no specific dwelling is offered
_AK_CLIENTS = re.compile(
    r"\b(?:re)?cherch(?:e|ons|ent)\s+(?:activement\s+|actuellement\s+)?pour\s+(?:(?:l['’]\s*)?une?\s+de\s+)?"
    r"(?:ses|nos|notre|mes|mon|une?|des)\s+clients?", re.I)
_AK_LEAD = re.compile(r"^(?:[^\w]+|(?:bonjour|bonsoir|bjr|bsr|salut|hello|urgent|svp|annonce)\b[^\w]*)+", re.I)
# wording of an offer that a seeker does not use: with it a match in the description is only a doubt
_AK_OFFER = re.compile(r"d[ée]p[oô]t\s+de\s+garantie|\bhonoraires\b|\bse\s+compos|\bcomprenant\b|\bcompos[ée]e?\s+d|"
                       r"\bvous\s+propos|\bclasse\s+[ée]nergie|\bDPE\b|\b(?:je|nous)\s+(?:loue|louons|propos)", re.I)
# a doubt on their own
_AK_WEAK = re.compile(r"\b[ée]change\s+(?:de\s+|d['’]\s*)?(?:logements?|appartements?|maisons?|hlm|[tf]\s?[1-7]\b)|"
                      r"\b(?:mon|notre)\s+budget\b|\bbudget\s+max|"
                      r"\b[ée]tudi\w+\s+toutes?\s+(?:les\s+)?propositions?", re.I)

# a description that only sends the reader to a picture ("Merci de prendre connaissance des informations sur la
# seconde photo", "voir photo"): the real text, often a search request, is written INSIDE the picture. A doubt, never
# "wanted" on its own; the AI sheet reads the pictures and decides (features/adkind.py).
PHOTO_DEFERRAL = re.compile(
    r"\b(?:voir|cf|regarde[rz]|consulte[rz]|lire|lisez|prendre\s+connaissance|informations?|infos?|d[ée]tails?|"
    r"renseignements?|descripti(?:f|on)|pr[ée]cisions?|tout\s+est(?:\s+\w+)?|indiqu[ée]e?s?|[ée]crite?s?|mentionn[ée]e?s?)"
    r"\b[^.;!?\n]{0,50}?\b(?:(?:sur|dans|en|[àa])\s+)?(?:(?:la|les|l['’]|ma|mes|chaque)\s*)?"
    r"(?:(?:premi[èe]re|seconde|deuxi[èe]me|troisi[èe]me|derni[èe]re|1[èe]?re|2[èe]?me|2nde|3[èe]?me)\s+)?(?:photo|image)s?\b", re.I)
_AK_PHOTO_MAX = 300             # characters of a description that says almost nothing else
# anything that describes a dwelling or its letting: with it the description does not "only" point at a picture
_AK_CONTENT = re.compile(
    r"\d{2}|\b[tf]\s?[1-7]\b|m²|€|\beuros?\b|\bloyer|\bcharges?\b|\bpi[èe]ces?\b|\bchambres?\b|\bs[ée]jour\b|\bsalon\b|\bcuisine|\bsalle\b|"
    r"\b[ée]tages?\b|\bascenseur|\bbalcon|\bterrasse|\bjardin|\bparking|\bgarage|\bcave\b|\bmeubl|\br[ée]nov|\bneuf|"
    r"\blumineu|\bcalme\b|\bproche\b|\bquartier|\btransports?\b|\bm[ée]tro\b|\bgare\b|\bcommerces?\b|\bvisites?\b|"
    r"\bbail\b|\bgarant|\bdossier|\blibre\b|\bdisponible\s+(?:le|[àa]\s+partir|d[èe]s|de\s+suite|imm[ée]diatement)", re.I)


def _ak_photo_only(description: str) -> str | None:
    """The wording of a SHORT description that sends the reader to a picture and says nothing of a dwelling."""
    if not description or len(description.strip()) > _AK_PHOTO_MAX:
        return None
    m = PHOTO_DEFERRAL.search(description)
    if not m or _AK_OFFER.search(description) or _AK_CONTENT.search(description):
        return None
    return _snippet(description, m.start(), m.end())


def _ak_find(text: str) -> tuple[str, str] | None:
    """(kind of match, snippet) of the first seeker wording of `text`: 'seeker' or 'clients'."""
    for clause in _clauses(text):
        body = _AK_LEAD.sub("", clause)
        m = _AK_START.search(body) or _AK_FIRST.search(body)
        if m:
            return "seeker", _snippet(body, m.start(), m.end())
        m = _AK_CLIENTS.search(body)
        if m:
            return "clients", _snippet(body, m.start(), m.end())
    return None


def ad_kind(title: str | None, description: str | None) -> dict:
    """value 'wanted' (the ad of someone looking for a dwelling), 'unknown-suspect' (it may be one) or 'offer';
    `evidence`: the wording found (None for an offer). NOT part of `extract`: the verdict is stored in the table
    `ad_kinds` (features/adkind.py), where the structured field and the AI sheet are weighed too.

    wanted           seeker wording in the TITLE; or in the description without any offer wording
    unknown-suspect  seeker wording in the description of a text that also reads like an offer; "recherche pour nos
                     clients" in a description; a housing exchange; "notre budget", "budget max", "étudie toute
                     proposition" alone; a short description that only sends the reader to a picture ("voir
                     photo", "informations sur la seconde photo") and says nothing of a dwelling"""
    title, description = title or "", description or ""
    t = _ak_find(title)
    if t:
        return {"value": "wanted", "evidence": t[1]}
    d = _ak_find(description)
    weak = _AK_WEAK.search(title) or _AK_WEAK.search(description)
    if weak and re.match(r"[ée]change", weak.group(0), re.I):         # a swap: a dwelling exists, but it is not to let
        return {"value": "unknown-suspect", "evidence": _snippet(weak.string, weak.start(), weak.end())}
    if d:
        doubt = d[0] == "clients" or _AK_OFFER.search(description)
        return {"value": "unknown-suspect" if doubt else "wanted", "evidence": d[1]}
    if weak:
        return {"value": "unknown-suspect", "evidence": _snippet(weak.string, weak.start(), weak.end())}
    photo = _ak_photo_only(description)
    if photo:
        return {"value": "unknown-suspect", "evidence": photo}
    return {"value": "offer", "evidence": None}


# ---- employer-funded housing (Action Logement, "1 % logement") -------------------------------------------------
# Housing reserved through Action Logement is only for an employee of a private company of 10 staff or more that
# contributes: such a dwelling is flagged and the dashboard can cut it for a household that is not eligible
# (criterion `employer_reserved`, features/employer.py). CONSERVATIVE: only a sentence that makes the employer a CONDITION is flagged. Merely naming
# Action Logement is not: a landlord of its group (in'li, Immobilière 3F, Seqens, Foncière Logement as a name), the
# Visale guarantee, the Loca-Pass / Mobili-Pass aids, "1 % logement" as the old name of those aids.
_EM_SAL = r"salari[ée]e?s?"
_SAL_OR_EMP = r"(?:salari[ée]e?s?|employ[ée]e?s?)"
_EM_AL = r"(?:action\s*logement|1\s*%\s*(?:logement|patronal|employeur)|participation\s+des\s+employeurs)"
_EM_OF = r"(?:d['’]\s*(?:une?\s+)?|des\s+|de\s+(?:leur|votre|l['’])\s*)"
_EM_PRIVATE = (rf"(?:du\s+(?:secteur\s+)?priv[ée]|{_EM_OF}entreprises?\s+(?:du\s+secteur\s+)?priv[ée]e?s?|"
               rf"{_EM_OF}entreprises?\s+(?:du\s+secteur\s+priv[ée]\s+)?(?:non\s+agricoles?\s+)?"
               rf"(?:de\s+)?(?:plus\s+de|d['’]\s*au\s+moins|au\s+moins)\s+(?:9|10|dix|20|50|cinquante)\s+salari|"
               rf"{_EM_OF}entreprises?\s+(?:\w+\s+){{0,2}}(?:cotisant|cotisantes|adh[ée]rentes?|participant)|"
               rf"{_EM_OF}entreprises?\s+(?:du\s+|au\s+)?{_EM_AL}|"
               rf"(?:du|au)\s+{_EM_AL})")
_EM_RESERVED = re.compile("|".join((
    # "réservé aux salariés d'entreprises cotisant à Action Logement", "Réservé aux salariés du privé",
    # "accessible aux salariés du secteur privé (entreprises de plus de 10 salariés)"
    rf"\b(?:r[ée]serv[ée]e?s?|accessibles?|ouverte?s?|destin[ée]e?s?|attribu[ée]e?s?|propos[ée]e?s?)\s+"
    rf"(?:exclusivement\s+|uniquement\s+|en\s+priorit[ée]\s+)?(?:aux|pour\s+les|[àa]\s+des)\s+{_EM_SAL}\s+{_EM_PRIVATE}",
    # "logement réservé Action Logement", "réservation Action Logement", "contingent Action Logement"
    rf"\b(?:r[ée]serv[ée]e?s?|r[ée]servations?|contingent|r[ée]servataire)\s+(?:(?:par|de|d['’]|du|au|[àa]|au\s+titre\s+d['’]|"
    rf"du\s+groupe)\s*)?{_EM_AL}",
    rf"\b{_EM_AL}\s+(?:r[ée]servataire|contingent)",
    # "salarié d'une entreprise du secteur privé non agricole", "vous devez être employé par une entreprise
    # participant au dispositif du 1 % logement", "salarié d'entreprise cotisant au 1 %"
    rf"\b{_SAL_OR_EMP}\s+(?:par\s+|d['’]\s*|de\s+)(?:une?\s+)?entreprises?\s+(?:du\s+secteur\s+)?priv[ée]e?s?\s+non\s+agricoles?",
    rf"\b{_SAL_OR_EMP}\s+(?:par\s+|d['’]\s*|de\s+)(?:une?\s+)?entreprises?\s+(?:\w+\s+){{0,2}}(?:participant|cotisant|adh[ée]rente?)\s+"
    rf"(?:au\s+|[àa]\s+(?:l['’]\s*)?)?(?:dispositif\s+(?:du\s+|d['’]\s*)?)?(?:1\s*%|action\s*logement|participation\s+des\s+employeurs|peec)",
    # "locataire devant être salarié du secteur privé", "le locataire doit être salarié d'une entreprise privée"
    rf"\blocataires?\s+(?:devant|devra|devront|doit|doivent)\s+(?:obligatoirement\s+|imp[ée]rativement\s+)?[êe]tre\s+"
    rf"{_SAL_OR_EMP}\s+{_EM_PRIVATE}",
    # "via la plateforme AL'in", "candidature sur AL'in", "al-in.fr"
    r"\b(?:via|sur|par|plateforme|candidat\w*\s+(?:sur|via))\s+(?:la\s+plateforme\s+)?al['’ -]?in\b(?![\w'’-])",
    r"\bal-in\.fr\b",
    # "logement 1 % logement", "attribution 1 % patronal"
    r"\b(?:logements?|appartements?|attribu\w+|conventionn[ée]e?s?|r[ée]sidence)\s+(?:au\s+titre\s+du\s+|du\s+|au\s+)?"
    r"1\s*%\s*(?:logement|patronal|employeur)",
    # "conditions d'attribution Action Logement", "sous conditions Action Logement"
    rf"\b(?:sous\s+)?conditions?\s+(?:d['’]\s*(?:attribution|acc[eè]s|[ée]ligibilit[ée])\s+)?{_EM_AL}",
)), re.I)
# Foncière Logement's own stock is let to private-sector employees, but whether the employer condition is strict is
# unclear: "probable", a verdict of its own that the household can switch apart
_EM_PROBABLE = re.compile(
    r"\b(?:bar[èeêé]mes?|plafonds?(?:\s+de\s+ressources)?|conditions?(?:\s+de\s+ressources)?|crit[èeê]res?|r[èeê]gles?)\s+"
    r"(?:de\s+(?:la\s+)?|du\s+)?fonci[èeê]re\s+logement\b|"
    r"\bsoumis\w*\s+(?:aux?\s+)?(?:conditions?\s+|crit[èeê]res?\s+)?(?:de\s+(?:la\s+)?)?fonci[èeê]re\s+logement\b|"
    # "logement réservé aux salariés." with nothing more: most often the employer-funded scheme ("réservé aux
    # salariés en CDI", "… de moins de 30 ans" are other conditions: not this)
    rf"\br[ée]serv[ée]e?s?\s+(?:exclusivement\s+|uniquement\s+)?(?:aux|pour\s+les)\s+{_EM_SAL}\s*(?:[.;,!)\n\r]|$)",
    re.I)
# the words right before a match that deny it: "non réservé aux salariés", "pas de contingent Action Logement"
_EM_DENIED = re.compile(r"(?:\bpas|\bnon|\bni|\bsans|\baucune?|\bn['’]est\s+pas|\bplus)\s+(?:(?:de|d['’]|un|une|le|la|les|du|au|aux)\s*){0,2}$", re.I)
# a guarantee or an aid of Action Logement named in the same sentence, right before: "Visale (Action Logement)",
# "aides Action Logement (Loca-Pass)", "avance Loca-Pass ex-1 % logement"
_EM_AID = re.compile(r"(?:garanties?|aides?|avances?|cautions?|pr[êe]ts?|subventions?|ex[- ]|anciennement|filiale|"
                     r"groupe|bailleur|marque)\W*(?:\w+\W+){0,3}$", re.I)
# ... or up to 60 characters before it in the sentence: the guarantee and the aids themselves
_EM_AID_NAMES = re.compile(r"visale|loca[- ]?pass|mobili[- ]?(?:pass|jeune)", re.I)
_EM_SENTENCE_END = re.compile(r"[.!?\n\r•●▪■–—]")
_EM_QUOTE_MAX = 180


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence holding text[start:end], whitespace collapsed, at most _EM_QUOTE_MAX characters around it."""
    a = start
    while a > 0 and not _EM_SENTENCE_END.match(text[a - 1]) and start - a < 140:
        a -= 1
    b = end
    while b < len(text) and not _EM_SENTENCE_END.match(text[b]) and b - end < 140:
        b += 1
    s = re.sub(r"\s+", " ", text[a:b]).strip(" -–—*:;,")
    if len(s) > _EM_QUOTE_MAX:
        m0 = max(0, (start - a) - 60)
        s = "…" + s[m0:m0 + _EM_QUOTE_MAX - 2].strip() + "…"
    return s


def _em_find(regex: re.Pattern, text: str, aid_guard: bool = True) -> str | None:
    for m in regex.finditer(text):
        before = text[max(0, m.start() - 40):m.start()]
        if _EM_DENIED.search(before):
            continue
        if _EM_AID.search(before):
            continue
        window = _EM_SENTENCE_END.split(text[max(0, m.start() - 60):m.start()])[-1]
        if aid_guard and _EM_AID_NAMES.search(window):
            continue
        return _sentence(text, m.start(), m.end())
    return None


def employer_scheme(title: str | None, description: str | None) -> dict:
    """value 'reserved' (the dwelling is reserved for, or conditioned on, an employer-funded scheme: Action Logement,
    "1 % logement", employees of private companies), 'probable' (Foncière Logement's barème, "réservé aux
    salariés" alone) or None; `evidence`: the sentence found (None when nothing). Not part of `extract`: the
    verdict is kept in the table `employer_schemes` (features/employer.py), where the AI sheet and a decision
    made by hand are weighed too."""
    text = f"{title or ''}\n{description or ''}"
    if not text.strip():
        return {"value": None, "evidence": None}
    s = _em_find(_EM_RESERVED, text, aid_guard=True)
    if s:
        return {"value": "reserved", "evidence": s}
    s = _em_find(_EM_PROBABLE, text)
    if s:
        return {"value": "probable", "evidence": s}
    return {"value": None, "evidence": None}
