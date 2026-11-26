"""Housing reserved through Action Logement ("1 % logement"): the text rule (textrules.employer_scheme), the optional
field of the AI sheet, the decision by hand, the table `employer_schemes` and what the read layer exposes."""
import pytest

from appart import enrich
from appart.cli import main
from appart.collect import run_source
from appart.features import employer
from appart.features.textrules import employer_scheme
from appart.readlayer import export_slim, get_listing, load_listings
from appart.store import upsert_listing

from conftest import DESCRIPTION, FakeClient, FakeSource, record
from test_enrich import good_answer, good_home

FONCIERE = ("Appartement neuf, idéal pour profiter d'un logement moderne et confortable dans un environnement recherché."
            "LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT – PAS D'HONORAIRE DE LOCATION Les informations sur les risques "
            "auxquels ce bien est exposé sont disponibles sur le site Géorisques")
COLOMBES = ("Urban Campus : Appartement T3 à Colombes Pour être éligible à l’un de nos logements dans le bâtiment en LLI, "
            "en partenariat avec In’Li, vous devez être employé par une entreprise participant au dispositif du 1% "
            "logement (salarié d'une entreprise de plus de 50 salariés). Adresse : 5 rue Gisèle Halimi, Colombes")


# ---- the text rule
@pytest.mark.parametrize("description", [
    "Logement réservé aux salariés d'entreprises cotisant à Action Logement.",
    "Ce logement est réservé aux salariés des entreprises cotisantes à Action Logement",
    "Logement réservé Action Logement, dossier à déposer auprès de votre employeur.",
    "Attribution par réservation Action Logement.",
    "Appartement sur contingent Action Logement.",
    "Accessible aux salariés du secteur privé (entreprises de plus de 10 salariés).",
    "Le candidat doit être salarié d'une entreprise du secteur privé non agricole.",
    "Candidature uniquement via la plateforme AL'in.",
    "Dépôt des candidatures sur al-in.fr",
    "Logement 1 % logement, loyer maîtrisé.",
    "Locataire devant être salarié du secteur privé.",
    "*logements conventionnés sous conditions:*\n\n-Réservé aux salariés  du privé\n\n-Non disponible pour collocation",
    COLOMBES,
    "Garantie Visale acceptée pour tous les profils de locataires, logement réservé aux salariés du privé.",
])
def test_reserved(description):
    v = employer_scheme("Appartement 3 pièces", description)
    assert v["value"] == "reserved" and v["evidence"], (description, v)
    assert len(v["evidence"]) <= 180 and "\n" not in v["evidence"]


@pytest.mark.parametrize("description", [
    FONCIERE,
    "Location soumise aux plafonds de ressources de la Foncière Logement.",
    "Logement réservé aux salariés.",
])
def test_probable(description):
    v = employer_scheme("Appartement 3 pièces", description)
    assert v["value"] == "probable" and v["evidence"], (description, v)


def test_the_quote_is_the_sentence():
    assert employer_scheme("T3", FONCIERE)["evidence"] == "LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT"


@pytest.mark.parametrize("description", [
    # landlord names of the Action Logement group: in'li's intermediate housing is open to anyone under the ceilings
    "Sans frais d'agence, direct bailleur In'li, filiale du groupe Action Logement.",
    "in'li Property Management Groupe ActionLogement",
    "Immobilière 3F vous propose ce 3 pièces.",
    "Seqens vous présente cet appartement 4 pièces de 80 m² avec loggia.",
    "Bailleur : Foncière Logement. Résidence récente.",
    "Logement intermédiaire (LLI) soumis à des plafonds de ressources.",
    # the guarantee and the aids
    "Garantie Visale acceptée.",
    "Visale (Action Logement) accepté.",
    "Garantie Visale : dispositif Action Logement réservé aux salariés de moins de 30 ans.",
    "La garantie Visale est ouverte aux salariés du secteur privé de plus de 30 ans.",
    "Éligible aux aides Action Logement (Loca-Pass, Mobili-Pass).",
    "Possibilité Loca-Pass. Voir conditions en agence.",
    "Avance Loca-Pass (ex 1 % logement) possible.",
    # other conditions
    "Location soumise à conditions d'éligibilité.",
    "Location réservée aux salariés en CDI, 3 fois le loyer.",
    "Bien soumis à GLI, conditions d'accès : salarié (garant non accepté) en CDI hors période d'essai.",
    "Ce logement n'est pas réservé aux salariés du privé.",
    "Logement non réservé Action Logement.",
    DESCRIPTION,
    "",
])
def test_mentions_flag_nothing(description):
    assert employer_scheme("Appartement 3 pièces", description) == {"value": None, "evidence": None}, description


def test_title_counts_and_none_is_safe():
    assert employer_scheme("Réservé aux salariés du privé – T3", "")["value"] == "reserved"
    assert employer_scheme(None, None) == {"value": None, "evidence": None}


# ---- text rule and AI sheet
def test_resolve_stronger_verdict_wins():
    plain = {"title": "T3", "description": DESCRIPTION}
    found = {"title": "T3", "description": FONCIERE}
    assert employer.resolve(plain) is None and employer.resolve(plain, {"home": {"employer_scheme": "none"}}) is None
    assert employer.resolve(found) == {"scheme": "probable", "basis": "text",
                                       "reason": "« LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »"}
    # the model adds a flag ...
    assert employer.resolve(plain, {"home": {"employer_scheme": "reserved", "employer_scheme_reason": "Réservé Action Logement"}}) == {
        "scheme": "reserved", "basis": "ai", "reason": "« Réservé Action Logement »"}
    assert employer.resolve(found, {"home": {"employer_scheme": "reserved", "employer_scheme_reason": ""}})["basis"] == "ai"
    # ... never takes one away; a tie keeps the quote of the text
    assert employer.resolve(found, {"home": {"employer_scheme": "none"}})["basis"] == "text"
    assert employer.resolve(found, {"home": {"employer_scheme": "probable", "employer_scheme_reason": "x"}})["basis"] == "text"
    assert employer.resolve(found, {"home": {"room_only": False}}) == employer.resolve(found)


def test_the_sheet_schema_takes_the_field_without_requiring_it():
    assert (enrich.PROMPT_VERSION, enrich.HOME_VERSION) == (5, 1)        # 5 (a removal only): nothing is enriched again
    enrich.validate(good_answer())
    a = good_answer()
    a["home"] = good_home(employer_scheme="reserved", employer_scheme_reason="« Réservé aux salariés du privé »")
    enrich.validate(a)
    a["home"]["employer_scheme"] = "oui"
    with pytest.raises(ValueError):
        enrich.validate(a)
    assert "employer_scheme" in enrich.SYSTEM_PROMPT and "employer_scheme" in enrich.HOME_SYSTEM_PROMPT
    assert enrich.normalize_home(good_home(employer_scheme="none", employer_scheme_reason=" "))["employer_scheme_reason"] is None


# ---- storage, ingestion, read layer
def scheme(conn, lid):
    r = conn.execute("SELECT scheme, basis, reason FROM employer_schemes WHERE listing_id=?", (lid,)).fetchone()
    return tuple(r) if r else None


def three(conn, cfg, clock):
    src = FakeSource(cfg)
    src.listings = {"A": record(), "R": record(rent_cc=1450.0, lat=48.93, lon=2.19, description=COLOMBES),
                    "F": record(rent_cc=1600.0, lat=48.94, lon=2.20, description=FONCIERE)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    return {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM listings")}


def test_flagged_when_stored_and_again_when_the_text_changes(conn, clock):
    lid, _ = upsert_listing(conn, None, clock(), "leboncoin", "1", record(description=DESCRIPTION))
    assert scheme(conn, lid) is None
    upsert_listing(conn, None, clock(), "leboncoin", "1", {"description": COLOMBES})
    assert scheme(conn, lid)[:2] == ("reserved", "text") and "1% logement" in scheme(conn, lid)[2]
    upsert_listing(conn, None, clock(), "leboncoin", "1", {"description": DESCRIPTION})
    assert scheme(conn, lid) is None                                       # the row goes with the wording


def test_read_layer_exposes_the_verdict(conn, cfg, clock):
    ids = three(conn, cfg, clock)
    by = {l["source_id"]: l for l in load_listings(cfg.db_path, cfg)}
    assert {k: (by[k]["employer_scheme"], by[k]["employer_scheme_basis"]) for k in by} == {
        "A": (None, None), "R": ("reserved", "text"), "F": ("probable", "text")}
    assert by["F"]["employer_scheme_reason"] == "« LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »"
    assert get_listing(ids["R"], cfg.db_path, cfg)["employer_scheme"] == "reserved"
    assert get_listing(ids["A"], cfg.db_path, cfg)["employer_scheme"] is None
    slim = {l["source_id"]: l for l in export_slim(cfg=cfg)["listings"]}
    assert slim["F"]["employer_scheme"] == "probable" and slim["A"]["employer_scheme"] is None
    # an older database without the table: decided on the fly
    conn.execute("DROP TABLE employer_schemes")
    conn.commit()
    assert {l["source_id"]: l["employer_scheme"] for l in load_listings(cfg.db_path, cfg)} == {
        "A": None, "R": "reserved", "F": "probable"}
    r = employer.refresh_all(conn)
    assert r["changed"] == 2 and r["counts"]["fake"] == {"probable": {"text": 1}, "reserved": {"text": 1}}
    assert employer.refresh_all(conn)["changed"] == 0


def test_decision_by_hand_is_kept_and_can_be_undone(conn, cfg, clock):
    ids = three(conn, cfg, clock)
    assert employer.set_human(conn, ids["F"], "none", "barème vérifié : ouvert à tous") == {
        "scheme": "none", "basis": "human", "reason": "barème vérifié : ouvert à tous"}
    assert employer.refresh_all(conn)["changed"] == 0 and scheme(conn, ids["F"])[:2] == ("none", "human")
    upsert_listing(conn, None, clock(), "fake", "F", {"description": FONCIERE + " Nouveau texte."})
    assert scheme(conn, ids["F"])[:2] == ("none", "human")
    f = get_listing(ids["F"], cfg.db_path, cfg)
    assert (f["employer_scheme"], f["employer_scheme_basis"]) == (None, "human")
    assert employer.set_human(conn, ids["A"], "reserved")["reason"] == "décidé à la main"
    assert {l["source_id"]: l["employer_scheme"] for l in load_listings(cfg.db_path, cfg)}["A"] == "reserved"
    assert employer.set_human(conn, ids["F"], None)["scheme"] == "probable"            # auto: back to the rule
    assert employer.set_human(conn, ids["A"], None) == {"scheme": None, "basis": None, "reason": None}
    with pytest.raises(ValueError):
        employer.set_human(conn, ids["A"], "maybe")
    assert employer.set_human(conn, 99999, "reserved") is None


def test_cli_set_and_refresh(conn, cfg, clock, tmp_path, capsys, monkeypatch):
    ids = three(conn, cfg, clock)
    import appart.cli as cli
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg, raising=False)
    assert main(["employer", "--set", str(ids["A"]), "reserved", "--note", "vu à la visite"]) == 0
    assert "reserved (human: vu à la visite)" in capsys.readouterr().out
    assert main(["employer", "--set", str(ids["A"]), "peut-être"]) == 2
    assert main(["employer", "--list"]) == 0
    out = capsys.readouterr().out
    assert "verdicts written" in out and "vu à la visite" in out and "BARÊME" in out


def test_the_ai_field_adds_a_flag_when_the_sheet_is_written(conn, cfg, clock):
    ids = three(conn, cfg, clock)

    def call(answer):
        return lambda cfg_, prompt, workdir, mode="full": enrich.CallResult(structured=answer, tools_used=["StructuredOutput"])
    a = good_answer()
    a["home"] = good_home(employer_scheme="reserved", employer_scheme_reason="Contingent Action Logement")
    assert enrich.run(conn, cfg, ids=[ids["A"]], call=call(a))["ok"] == 1
    assert scheme(conn, ids["A"]) == ("reserved", "ai", "« Contingent Action Logement »")
    b = good_answer()
    b["home"] = good_home(employer_scheme="none", employer_scheme_reason="")
    assert enrich.run(conn, cfg, ids=[ids["F"]], call=call(b))["ok"] == 1
    assert scheme(conn, ids["F"])[:2] == ("probable", "text")              # the model never takes a flag away
