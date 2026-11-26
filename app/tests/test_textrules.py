"""Text rules on French phrasings, negations included."""
import pytest

from appart.features import textrules as t


@pytest.mark.parametrize("text,value", [
    ("Une place de parking en sous-sol complète ce bien.", "yes"),
    ("Pas de parking.", "no"),
    ("Appartement sans ascenseur ni parking", "no"),
    ("Parking : non", "no"),
    ("Parking possible en supplément (80 €/mois).", "optional"),
    ("Possibilité de louer un box fermé dans la résidence", "optional"),
    ("Box fermé en sus du loyer", "optional"),
    ("Stationnement facile dans la rue.", "nearby"),
    ("Parking public à proximité immédiate", "nearby"),
    ("Local vélos, garage à vélos et box internet inclus", None),
    ("Double garage et jardin", "yes"),
    ("Proche gare et commerces", None),
    ("Pas de parking privatif. Emplacement de stationnement possible en supplément.", "optional"),
    ("Un emplacement de stationnement privatif en sous-sol", "yes"),
])
def test_parking(text, value):
    assert t.parking(text)["value"] == value


def test_parking_kinds_and_evidence():
    r = t.parking("Bel appartement. Un box et une place de parking extérieure complètent ce bien.")
    assert r["value"] == "yes" and r["kinds"] == ["box", "parking"] and "box" in r["evidence"]


@pytest.mark.parametrize("text,value", [
    ("Une cave complète ce bien", "yes"), ("Appartement sans cave", "no"), ("Pas de cave ni de parking", "no"),
    ("Cave en supplément", "optional"), ("Cave à vin encastrée dans la cuisine", None), ("Belle hauteur", None),
])
def test_cellar(text, value):
    assert t.cellar(text)["value"] == value


@pytest.mark.parametrize("text,value,kind", [
    ("Climatisation réversible dans le séjour", True, "climatisation"),
    ("Appartement climatisé", True, "climatisation"),
    ("Chauffage par pompe à chaleur réversible", True, "pac_reversible"),
    ("Plancher chauffant rafraîchissant", True, "rafraichissement"),
    ("Système de rafraîchissement d'air", True, "rafraichissement"),
    ("Pas de climatisation", False, "climatisation"),
    ("Logement non climatisé", False, "climatisation"),
    ("Chauffage par pompe à chaleur", None, None),
    ("Chauffage collectif au gaz", None, None),
])
def test_cooling(text, value, kind):
    r = t.cooling(text)
    assert (r["value"], r["kind"]) == (value, kind)


@pytest.mark.parametrize("text,value", [
    ("Appartement traversant est-ouest", True), ("Séjour traversante lumineuse", True),
    ("Non traversant", False), ("Double exposition", None),
])
def test_through(text, value):
    assert t.through(text)["value"] == value


def test_multi_exposure():
    assert t.through("Double exposition")["multi_exposure"] is True


@pytest.mark.parametrize("text,value", [
    ("Au 5ème et dernier étage avec ascenseur", True), ("Situé au dernier étage", True),
    ("Appartement en attique", True), ("À l'avant-dernier étage", False), ("Au 2ème étage", None),
    ("Cuisine équipée dernier cri", None),
])
def test_top_floor(text, value):
    assert t.top_floor(text)["value"] == value


@pytest.mark.parametrize("text,value,kinds", [
    ("Volets roulants électriques dans toutes les pièces", True, ["volets"]),
    ("Stores bannes et brise-soleil orientables", True, ["brise_soleil", "stores"]),
    ("Fenêtres double vitrage sans volets", False, ["volets"]),
    ("Persiennes d'origine", True, ["volets"]),
    ("Parquet au sol", None, []),
])
def test_shutters(text, value, kinds):
    r = t.shutters(text)
    assert (r["value"], r["kinds"]) == (value, kinds)


@pytest.mark.parametrize("text,label,directions", [
    ("Séjour exposé plein sud", "sud", ["S"]),
    ("Exposition sud-ouest", "sud-ouest", ["O", "S"]),
    ("Appartement orienté est/ouest", "est-ouest", ["E", "O"]),
    ("Exposition : Sud Ouest", "sud-ouest", ["O", "S"]),
    ("Séjour exposé sud est très lumineux", "sud", ["S"]),     # "est" is the verb here
    ("Plein de charme, proche de la gare de l'Est", None, []),
])
def test_exposure(text, label, directions):
    r = t.exposure(text)
    assert (r["value"], r["directions"]) == (label, directions)


@pytest.mark.parametrize("text,mentions", [
    ("Logement soumis à plafonds de ressources (dispositif Pinel)", ["plafonds de ressources", "pinel"]),
    ("Logement LLI neuf", ["LLI"]),
    ("Résidence à loyer intermédiaire, financement PLS ou PLI", ["loyer intermédiaire", "PLS", "PLI"]),
    ("Sous conditions de ressources", ["sous conditions de ressources"]),
    ("Appartement plein de charme", []),
    ("Séjour avec plis de rideaux", []),
])
def test_rent_cap_mentions(text, mentions):
    assert t.rent_cap_mentions(text)["mentions"] == mentions


@pytest.mark.parametrize("text,value", [
    ("Appartement loué meublé", True), ("Location meublée de standing", True), ("Loué vide", False),
    ("Appartement non meublé", False), ("Cuisine aménagée et meublée", None), ("Meuble vasque dans la salle d'eau", None),
])
def test_furnished(text, value):
    assert t.furnished(text)["value"] == value


@pytest.mark.parametrize("text,value", [
    ("Idéal colocation", None), ("Colocation possible", None), ("Pas de colocation", "no"),
    ("Colocation non acceptée", "no"), ("Colocataires s'abstenir", "no"), ("Idéal famille", None),
    ("COLOCATION IMPOSSIBLE", "no"),
    # owner's bug report: the whole flat is rented, flat sharing is merely possible -> no flag
    ("Ce bien est idéal pour une famille ou une colocation", None),
    ("Ce bien est idéal pour une famille ou une colocation, grâce à son agencement optimisé", None),
    ("La colocation est autorisée", None), ("Colocation acceptée", None), ("Parfait pour une colocation", None),
    ("Appartement adapté à la colocation, convient à une famille", None),
    ("Offre de location (possibilité de colocation) d'un appartement de Type F3", None),
    ("Appartement de 3 chambres disponible immédiatement", None),
    # a room in a shared flat is what is rented -> flag (real wording of stored listings)
    ("Chambre disponible dans une colocation à Colombes", "yes"),
    ("Chambre en colocation disponible à Aubervilliers", "yes"),
    ("Belle maison entièrement rénovée, en colocation de 5 personnes, avec une ambiance calme", "yes"),
    ("Colocation de 4 chambres, bail individuel", "yes"), ("Une chambre est disponible, 650 € par chambre", "yes"),
    ("Bien loué en colocation, prévu pour 3 colocataires", "yes"), ("Résidence de coliving", "yes"),
])
def test_flat_sharing(text, value):
    assert t.flat_sharing(text)["value"] == value


@pytest.mark.parametrize("text,rooms,bedrooms", [
    ("T3 dont 2 chambres", 3, 2),
    ("Appartement trois pièces comprenant deux chambres", 3, 2),
    ("F4 avec une chambre parentale, une chambre d'enfant et un bureau", 4, 2),
    ("3 pièces de 68 m2 : séjour, 1 chambre", 3, 1),
    ("Appartement de type 4 avec 3 belles chambres", 4, 3),
    ("Proche bureau de poste", None, None),
])
def test_room_hints(text, rooms, bedrooms):
    r = t.room_hints(text)
    assert (r["rooms"], r["bedrooms"]) == (rooms, bedrooms)
    assert "office" not in r                         # lot K: an office room is a household's taste, not a fact


@pytest.mark.parametrize("listing,ai,expected", [
    ({"year_built": 2018, "description": "Bel appartement", "dpe": "B"}, None,
     {"year": 2018, "period": None, "new": False, "renovated": False, "dpe": "B"}),
    ({"title": "T2 neuf", "description": "Résidence neuve, livraison 2027"}, None,
     {"year": None, "period": None, "new": True, "renovated": False, "dpe": None}),
    ({"description": "Appartement entièrement rénové", "year_built": 1650}, None,
     {"year": None, "period": None, "new": False, "renovated": True, "dpe": None}),
    ({"description": "Ancien"}, {"building_period": {"value": "after_2015"}, "renovated_or_recent": {"value": "yes"}},
     {"year": None, "period": "after_2015", "new": True, "renovated": True, "dpe": None}),
])
def test_recency_facts(listing, ai, expected):
    """Age and state of the building (moved from the former features/look.py): facts only."""
    assert t.recency(listing, ai) == expected


def test_extract_uses_title_and_description():
    r = t.extract("T3 traversant avec parking", "Au dernier étage.\nPas de cave.")
    assert r["rooms"]["rooms"] == 3 and r["through"]["value"] is True and r["parking"]["value"] == "yes"
    assert r["top_floor"]["value"] is True and r["cellar"]["value"] == "no"
    assert t.extract(None, None)["parking"]["value"] is None
