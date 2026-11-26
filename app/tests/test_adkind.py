"""Offer of a dwelling or "demande de location" (features/adkind.py, textrules.ad_kind): the text rule, the site's
own field, the AI sheet, the ingestion channels, and the exclusion of the wanted ads from everything derived."""
import json

import pytest

import capture_fixtures as fx
from appart import captures, enrich
from appart.collect import run_source
from appart.features import adkind, dedup, photohash
from appart.features.textrules import ad_kind
from appart.mail import poll
from appart.readlayer import export, export_slim, get_listing, load_listings, source_status
from appart.store import upsert_listing

from conftest import DESCRIPTION, FakeClient, FakeSource, record
from test_captures import put
from test_enrich import good_answer, good_home
from test_mail import FakeMailbox, raw

OFFER = ("Bel appartement de trois pièces au deuxième étage, séjour lumineux, cuisine séparée et deux chambres. "
         "Loyer 1 250 € charges comprises, dépôt de garantie 1 100 €.")


# ---- the text rule
@pytest.mark.parametrize("title, description", [
    ("Recherche maison à louer", ""),
    ("Recherche maison a louer", "🏠 RECHERCHE MAISON À LOUER – ÎLE-DE-FRANCE Bonjour, Je recherche une maison à louer avec 3 ou 4 chambres."),
    ("Recherche location maison", "Bonjour je suis a la recherche d'un maison dans les alentours de Bois-Colombes"),
    ("Recherche urgent maison", "Je recherche une maison Avec jardin Nous sommes une petite famille"),
    ("Recherche pavillon t4 t5 idf", "Recherche à louer un pavillon t4 /t5 en idf"),
    ("Cherche maison ou app", None),
    ("🏡 Je cherche une maison à louer – 3 chambres minimum", "Budget : 1 500 à 1 600 € maximum par mois"),
    ("Je suis à la recherche d’une maison à louer sur long terme", "Bonjour je suis à la recherche d’une location maison dans le 95"),
    ("Famille recherche T3 ou T4 à louer – 1 300 /mois max", "Nous sommes un couple avec une petite fille. Nous recherchons un T3 ou T4 à louer."),
    ("Couple sérieux déjà locataire Corbeil cherche T3 calme max 850", ""),
    ("Étudiante recherche studio", ""),
    ("URGENT cherche appartement 3 pièces", ""),
    ("RECHERCHE location 3 chambres minimum – urgent", ""),
    # nothing in the title: the description says it
    ("Maison Vernouillet 78", "Bjr , je recherche une maison à louer à Vernouillet 78 ou dans les alentours.\n1 er contact sur la messagerie."),
    ("Location ou maison", "Bonjour je recherche un appartement ou maison a acheter sur plaisir avec jardin."),
    ("Maison 4 pièces", "Bonjour, nous recherchons un logement adapté à notre famille, avec un dossier sérieux."),
    # an agency or a hunter looking for its clients, in the title
    ("Agence recherche pour ses clients appartement T3", ""),
])
def test_wanted_ads(title, description):
    v = ad_kind(title, description)
    assert v["value"] == "wanted" and v["evidence"], (title, v)


@pytest.mark.parametrize("title, description", [
    ("Appartement 3 pièces 70 m²", OFFER),
    ("Appartement 3 pièces 70 m²", None),
    # an owner or an agency looking for a TENANT
    ("Appartement T3 bis traversant 68m2", "Proche toutes commodités. Recherche locataire respectueux, agréable et sérieux. Gestion directe avec propriétaire."),
    ("T3 de 67m2 neuf", "Je recherche profils sérieux et pas en difficulté financière."),
    ("Maison 5 pièces", "Nous recherchons un locataire sérieux, dossier complet exigé."),
    ("Recherche locataires sérieux pour T3 à Trappes", OFFER),
    ("Maison individuelle en location", "Profil recherché & Conditions : dossier complet et garanties solides exigés"),
    # the reader described in an offer
    ("Appartement 4 pièces 80 m²", "Appartement de 80 m², idéal pour une famille à la recherche d'un logement fonctionnel et bien situé."),
    ("Appartement 4 pièces 84 m²", "Idéal pour une famille ou pour ceux qui recherchent un logement spacieux à proximité des commodités."),
    ("Maison de ville 4 pièces", "Idéal pour personne recherchant le calme. Cette maison séduira les locataires recherchant un logement indépendant."),
    ("Duplex 4 pièces 75 m²", "Convient parfaitement à une famille ou à des colocataires cherchant un cadre de vie agréable."),
    ("T3 meublé avec services", "Idéal pour jeunes actifs, à la recherche d'un logement clé en main dans une résidence sécurisée."),
    ("Appartement 3 pièces", "Idéal couple. Famille qui recherche un logement calme bienvenue."),
    # the second person of an agency, its boilerplate
    ("Appartement 4 pièces - AUBERVILLIERS", "🏡 Vous recherchez un appartement familial avec de beaux espaces ? Ne cherchez plus !"),
    ("Maison 4 pièces 80 m²", "À la recherche de votre futur chez-vous ? Ne cherchez plus ! Nous avons le plaisir de vous proposer à la location cette maison."),
    ("Appartement 3 pièces", OFFER + " À la recherche d'un bien ? Contactez-nous."),
    ("Appartement Bezons 4 pièces", "N'hésitez pas à nous exposer vos critères de recherche, nous vous accompagnerons au mieux dans votre projet immobilier."),
    ("Appartement - 4 pièces - 96 m²", "Recevez toutes les locations qui correspondent à votre recherche. 1. Vous décrivez le logement que vous cherchez : ville, surface, budget."),
    # "recherché" is not "recherche"
    ("Maison 4 pièces 81 m²", "Dans le quartier recherché du Plan de Troux, découvrez cette agréable maison."),
    ("Appartement 3 pièces", "Situation recherchée, proche de toutes les commodités. Secteur très recherché."),
    # an owner letting his own flat
    ("Loue T3", "Je cherche à louer mon appartement de 65 m² à partir de janvier."),
])
def test_offers_are_not_taken_for_wanted_ads(title, description):
    assert ad_kind(title, description) == {"value": "offer", "evidence": None}, (title, ad_kind(title, description))


@pytest.mark.parametrize("title, description", [
    # a housing exchange: a dwelling exists, but it is not to let
    ("Échange de logement", "C'est une demande d'échange de logement social. C'est un f4 de 82m2. Nous recherchons un f5."),
    # seeker wording inside a text that also reads like an offer
    ("Appartement 3 pièces", OFFER + " Je recherche une maison plus grande, c'est pourquoi je quitte ce logement."),
    # an agency's sentence about its clients at the end of a real offer
    ("Appartement 3 pièces", OFFER + " Vous êtes propriétaire ? Nous recherchons pour nos clients des appartements à louer."),
    ("Appartement ou maison", "Notre budget est de 1 400 € par mois."),
    ("Location", "Bonjour, étudie toute proposition sur le secteur."),
])
def test_doubtful_ads_are_suspect_not_wanted(title, description):
    v = ad_kind(title, description)
    assert v["value"] == "unknown-suspect" and v["evidence"], (title, v)


# ---- the site's own field, the AI sheet
def test_structured_field_first_then_ai_then_text():
    offer = {"title": "Appartement 3 pièces", "description": OFFER}
    wanted = {"title": "Recherche maison à louer", "description": ""}
    lbc = lambda t: json.dumps({"search": {"list_id": 1, "ad_type": t}})
    assert adkind.structured_type(lbc("Demand")) == "demand" and adkind.structured_type('{"x": 1}') is None
    assert adkind.structured_type({"detail": {"ad_type": "offer"}, "search": {"ad_type": "demand"}}) == "offer"
    assert adkind.structured_type("not json ad_type") is None and adkind.structured_type(None) is None
    # the site says "demand": wanted, whatever the text
    assert adkind.resolve({**offer, "raw_json": lbc("demand")}) == {
        "kind": "wanted", "basis": "structured", "reason": "type d'annonce du site : demande"}
    # ... and it wins over the AI sheet
    assert adkind.resolve({**offer, "raw_json": lbc("demand")}, {"home": {"ad_kind": "offer"}})["basis"] == "structured"
    # the site says "offer": proves nothing (the real wanted ads are posted as offers) -> the text decides
    assert adkind.resolve({**wanted, "raw_json": lbc("offer")}) == {"kind": "wanted", "basis": "text", "reason": "Recherche maison à louer"}
    assert adkind.resolve({**offer, "raw_json": lbc("offer")}) == {"kind": "offer", "basis": "text", "reason": None}
    # the AI verdict overrides the text rule, both ways; "unknown" and a sheet without the key leave the text rule
    assert adkind.resolve(wanted, {"home": {"ad_kind": "offer", "ad_kind_reason": ""}}) == {"kind": "offer", "basis": "ai", "reason": None}
    assert adkind.resolve(offer, {"home": {"ad_kind": "wanted", "ad_kind_reason": "Annonce de recherche"}}) == {
        "kind": "wanted", "basis": "ai", "reason": "Annonce de recherche"}
    assert adkind.resolve(wanted, {"home": {"ad_kind": "unknown"}})["basis"] == "text"
    assert adkind.resolve(wanted, {"home": {"room_only": False}}) == adkind.resolve(wanted, None) == adkind.resolve(wanted)


def test_the_sheet_schema_takes_the_new_field_without_requiring_it():
    """No new prompt / home version: a sheet without `ad_kind` stays valid, nothing is enriched again."""
    assert (enrich.PROMPT_VERSION, enrich.HOME_VERSION, enrich.COMPATIBLE_VERSIONS) == (5, 1, (2, 3, 4))   # 5: lot K removal only
    enrich.validate(good_answer())                                         # as written before the field existed
    a = good_answer()
    a["home"] = good_home(ad_kind="wanted", ad_kind_reason="Annonce de recherche, aucun logement proposé")
    enrich.validate(a)
    a["home"]["ad_kind"] = "peut-être"
    with pytest.raises(ValueError):
        enrich.validate(a)
    assert "ad_kind" in enrich.SYSTEM_PROMPT and "ad_kind" in enrich.HOME_SYSTEM_PROMPT
    assert enrich.normalize_home(good_home(ad_kind="offer", ad_kind_reason=" "))["ad_kind_reason"] is None


# ---- ingestion and exclusion
def kind(conn, lid):
    r = conn.execute("SELECT kind, basis, reason FROM ad_kinds WHERE listing_id=?", (lid,)).fetchone()
    return tuple(r) if r else None


def three(conn, cfg, clock):
    """An offer (A), a wanted ad (W) and a doubtful one (S), through a normal collection run."""
    src = FakeSource(cfg)
    src.listings = {"A": record(), "W": record(title="Recherche maison à louer", description="Bonjour, je recherche une maison à louer avec 3 chambres. " + "x" * 80),
                    "S": record(title="Échange de logement", rent_cc=1600.0, lat=48.93, lon=2.19, description=DESCRIPTION + " Échange.")}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    return {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM listings")}


def test_a_listing_is_classified_when_it_is_stored_and_again_when_its_text_changes(conn, clock):
    lid, _ = upsert_listing(conn, None, clock(), "leboncoin", "1", record(title="Maison Vernouillet 78", description=None),
                            raw={"search": {"ad_type": "offer"}})
    assert kind(conn, lid) == ("offer", "text", None)                      # a search card: nothing says it yet
    upsert_listing(conn, None, clock(), "leboncoin", "1", {"description": "Bjr, je recherche une maison à louer à Vernouillet."})
    assert kind(conn, lid)[:2] == ("wanted", "text")                       # the ad page brought the description
    upsert_listing(conn, None, clock(), "leboncoin", "1", {"description": OFFER})
    assert kind(conn, lid) == ("offer", "text", None)
    upsert_listing(conn, None, clock(), "leboncoin", "1", {}, raw={"detail": {"ad_type": "demand"}})
    assert kind(conn, lid)[:2] == ("wanted", "structured")
    assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1          # the row itself is kept


def test_read_layer_leaves_wanted_ads_out_and_keeps_them_in_the_database(conn, cfg, clock):
    ids = three(conn, cfg, clock)
    assert kind(conn, ids["W"])[:2] == ("wanted", "text") and kind(conn, ids["S"])[0] == "unknown-suspect"
    ls = load_listings(cfg.db_path, cfg)
    assert {l["source_id"] for l in ls} == {"A", "S"}
    by = {l["source_id"]: l for l in ls}
    assert (by["A"]["ad_kind"], by["A"]["ad_kind_basis"], by["A"]["ad_kind_reason"]) == ("offer", "text", None)
    assert by["S"]["ad_kind"] == "unknown-suspect" and by["S"]["ad_kind_reason"] == "Échange de logement"
    assert {l["source_id"] for l in load_listings(cfg.db_path, cfg, statuses=["active"])} == {"A", "S"}
    # exports and counts
    e = export(cfg=cfg)
    assert e["count"] == 2 and e["sources"][0]["counts"] == {"active": 2, "missing": 0, "removed": 0} and e["sources"][0]["wanted"] == 1
    assert {l["source_id"] for l in export_slim(cfg=cfg)["listings"]} == {"A", "S"}
    assert source_status(conn)[0]["wanted"] == 1
    # nothing is deleted: the row, its history and its features are there, and it can still be read by id or on request
    assert conn.execute("SELECT status FROM listings WHERE id=?", (ids["W"],)).fetchone()[0] == "active"
    assert conn.execute("SELECT COUNT(*) FROM features WHERE listing_id=?", (ids["W"],)).fetchone()[0] == 1
    w = get_listing(ids["W"], cfg.db_path, cfg)
    assert w["ad_kind"] == "wanted" and w["ad_kind_basis"] == "text" and w["title"] == "Recherche maison à louer"
    assert {l["source_id"] for l in load_listings(cfg.db_path, cfg, include_wanted=True)} == {"A", "S", "W"}


def test_read_layer_decides_by_itself_on_a_database_without_the_table(conn, cfg, clock):
    three(conn, cfg, clock)
    conn.execute("DROP TABLE ad_kinds")
    conn.commit()
    assert {l["source_id"]: l["ad_kind"] for l in load_listings(cfg.db_path, cfg)} == {"A": "offer", "S": "unknown-suspect"}
    assert source_status(conn)[0]["counts"]["active"] == 3 and adkind.wanted_ids(conn) == set()     # counted until `adkind` has run
    assert upsert_listing(conn, None, clock(), "fake", "A", {"title": "Appartement"})[1] == "changed"   # ingestion does not need the table
    r = adkind.refresh_all(conn)
    assert r["listings"] == 3 and r["changed"] == 3 and r["counts"]["fake"] == {
        "offer": {"text": 1}, "unknown-suspect": {"text": 1}, "wanted": {"text": 1}}
    assert adkind.refresh_all(conn)["changed"] == 0 and source_status(conn)[0]["counts"]["active"] == 2


def test_wanted_ads_are_not_enriched_nor_fingerprinted_nor_grouped(conn, cfg, clock):
    ids = three(conn, cfg, clock)
    enrich.ensure_table(conn)
    assert {l["id"] for l in enrich.select_listings(conn, cfg)} == {ids["A"], ids["S"]}
    assert {l["id"] for l in enrich.select_listings(conn, cfg, ids=[ids["W"]])} == {ids["W"]}       # asked by hand: obeyed
    assert ids["W"] not in {l["id"] for l in dedup.load_listings(conn)} and len(dedup.load_listings(conn)) == 2
    assert ids["W"] not in {p["id"] for p in photohash.pending(conn, 6)}
    # a twin of the wanted ad is not its duplicate: the wanted ad is in no group, no candidate pair
    twin, _ = upsert_listing(conn, None, clock(), "other", "W2", record(title="Appartement 3 pièces"))
    dedup.regroup(conn, cfg.raw, clock())
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM listing_dups WHERE listing_id=?", (ids["W"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dup_candidates WHERE a_id=? OR b_id=?", (ids["W"],) * 2).fetchone()[0] == 0


def test_the_ai_verdict_overrides_the_text_rule_when_the_sheet_is_written(conn, cfg, clock):
    ids = three(conn, cfg, clock)

    def call(answer):
        return lambda cfg_, prompt, workdir, mode="full": enrich.CallResult(structured=answer, tools_used=["StructuredOutput"])
    a = good_answer()
    a["home"] = good_home(ad_kind="wanted", ad_kind_reason="Demande d'échange, aucun logement à louer")
    assert enrich.run(conn, cfg, ids=[ids["S"]], call=call(a))["ok"] == 1
    assert kind(conn, ids["S"]) == ("wanted", "ai", "Demande d'échange, aucun logement à louer")
    assert {l["source_id"] for l in load_listings(cfg.db_path, cfg)} == {"A"}
    b = good_answer()
    b["home"] = good_home(ad_kind="offer", ad_kind_reason="")
    assert enrich.run(conn, cfg, ids=[ids["W"]], call=call(b), force=True)["ok"] == 1
    assert kind(conn, ids["W"]) == ("offer", "ai", None)
    # a sheet without the field (written before it existed) changes nothing
    assert enrich.run(conn, cfg, ids=[ids["A"]], call=call(good_answer()))["ok"] == 1
    assert kind(conn, ids["A"]) == ("offer", "text", None)


def test_a_verdict_set_by_hand_is_kept(conn, cfg, clock):
    ids = three(conn, cfg, clock)
    assert adkind.set_human(conn, ids["W"], "offer", "vraie offre mal rédigée") == {
        "kind": "offer", "basis": "human", "reason": "vraie offre mal rédigée"}
    upsert_listing(conn, None, clock(), "fake", "W", {"description": "Je recherche une maison à louer, urgent."})
    assert adkind.refresh_all(conn)["changed"] == 0 and kind(conn, ids["W"])[:2] == ("offer", "human")
    assert {l["source_id"] for l in load_listings(cfg.db_path, cfg)} == {"A", "S", "W"}
    assert adkind.set_human(conn, ids["S"], "wanted")["basis"] == "human"
    assert {l["source_id"] for l in load_listings(cfg.db_path, cfg)} == {"A", "W"}
    assert adkind.set_human(conn, ids["W"], None)["basis"] == "text" and kind(conn, ids["W"])[0] == "wanted"      # back to the rule
    assert adkind.set_human(conn, 999999, "offer") is None
    with pytest.raises(ValueError):
        adkind.set_human(conn, ids["A"], "demande")


def test_status_prints_the_wanted_ads_left_out(conn, cfg, clock, capsys, monkeypatch):
    from appart import cli
    three(conn, cfg, clock)
    conn.commit()
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg, raising=False)
    monkeypatch.setattr("appart.config.load_config", lambda path=None: cfg)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "listings   active=2 missing=0 removed=0" in out and "demandes de location écartées: 1" in out


# ---- the two channels that never request the sites: browser captures, alert e-mails
def test_a_wanted_ad_of_a_search_capture_is_classified_at_ingestion(conn, cfg):
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad(list_id=9900000001), fx.lbc_ad(list_id=9900000002, subject="Recherche maison à louer", owner="private")]))
    captures.run(conn, cfg)
    rows = {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM listings WHERE source='leboncoin'")}
    assert set(rows) == {"9900000001", "9900000002"}                       # stored, both
    assert kind(conn, rows["9900000002"])[:2] == ("wanted", "text") and kind(conn, rows["9900000001"])[0] == "offer"
    assert [l["source_id"] for l in load_listings(cfg.db_path, cfg)] == ["9900000001"]


def test_a_wanted_ad_of_an_alert_mail_is_classified_at_ingestion(conn, cfg):
    eml = raw("lbc_alert_multi").replace(b"Appartement 3 p=\ni=C3=A8ces lumineux proche gare", b"Recherche maison =C3=A0 louer")
    assert eml != raw("lbc_alert_multi")
    r = poll(conn, cfg, mailbox=FakeMailbox({"INBOX": (7, {1: eml}), "Spam": (9, {})}))
    assert r["errors"] == []
    row = conn.execute("SELECT id, title FROM listings WHERE source='leboncoin' AND source_id='2900000001'").fetchone()
    assert row["title"] == "Recherche maison à louer" and kind(conn, row["id"])[:2] == ("wanted", "text")
    assert "2900000001" not in {l["source_id"] for l in load_listings(cfg.db_path, cfg)}
    assert "2900000002" in {l["source_id"] for l in load_listings(cfg.db_path, cfg)}


# ---- red flags of the AI sheet, description that only points at a photo (listing 1277, 11/2026)
# as stored: a search request written INSIDE the second photo, on a sheet older than `home.ad_kind`
T1277 = "Location appartement/maison Courbevoie 92400"
D1277 = ("Bonjour,\n\nMerci de bien vouloir prendre connaissance des informations sur la seconde photo.\n\n"
         "Je me tiens disponible pour la suite.\n\nCordialement,\n\nAH")
F1277 = [
    {"flag": "Fausse annonce : c'est une demande de location, pas une offre",
     "evidence": "photo 2: « Je suis en recherche d'un appartement en location longue durée : Type 5 (4 chambres) »"},
    {"flag": "Photos qui ne sont pas celles d'un logement",
     "evidence": "photos 1 et 3 : logo et panneau Courbevoie ; photo 2 : texte sur fond noir"},
    {"flag": "Les champs structurés (1100 € pour 80 m², 4 chambres) ne sont pas cohérents avec le contenu",
     "evidence": "description: « prendre connaissance des informations sur la seconde photo »"},
]
L1277 = {"title": T1277, "description": D1277}


def flags(*pairs):
    return {"red_flags": [{"flag": f, "evidence": e} for f, e in pairs]}


def test_listing_1277_a_search_request_written_inside_a_photo():
    # before any sheet: the text only points at a photo -> a doubt, never "wanted" on its own
    v = adkind.resolve(L1277)
    assert (v["kind"], v["basis"]) == ("unknown-suspect", "text") and "seconde photo" in v["reason"]
    # its sheet (no `home.ad_kind`): the red flag says it
    v = adkind.resolve(L1277, {"home": {"room_only": False}, "red_flags": F1277})
    assert v == {"kind": "wanted", "basis": "ai", "reason": (
        "Fausse annonce : c'est une demande de location, pas une offre — photo 2: « Je suis en recherche d'un "
        "appartement en location longue durée : Type 5 (4 chambres) »")}
    # each of the two other flags alone is only a doubt
    assert adkind.red_flag_kind({"red_flags": F1277[1:]}) == {"kind": "unknown-suspect", "reason": (
        "Photos qui ne sont pas celles d'un logement — photos 1 et 3 : logo et panneau Courbevoie ; photo 2 : texte sur fond noir")}
    assert adkind.red_flag_kind({"red_flags": F1277[2:]}) is None           # points at a photo, nothing on the photos


@pytest.mark.parametrize("flag, evidence", [
    ("Ce n'est pas une offre de location mais une recherche de logement", "Nous recherchons un T3 ou T4 à louer dans le 92"),
    ("Annonce de recherche et non offre de location", "texte de la photo 1"),
    ("Annonce de demande, pas d'offre de location", "photo 1"),
    ("Annonce trompeuse", "photo 3 : « Couple sérieux cherche un logement sur Colombes »"),
    ("Annonce trompeuse", "photo 1 : « Recherche maison ou appartement à louer, budget 1 400 € »"),
    ("L'annonceur est à la recherche d'une maison", "photo 2"),
])
def test_red_flags_that_state_a_search_request(flag, evidence):
    assert adkind.red_flag_kind(flags((flag, evidence))) == {"kind": "wanted", "reason": f"{flag} — {evidence}"}
    assert adkind.resolve({"title": "Appartement 3 pièces", "description": OFFER}, flags((flag, evidence)))["basis"] == "ai"


@pytest.mark.parametrize("flag, evidence", [
    # scam flags: another concern
    ("Annonce possiblement frauduleuse", "prix anormalement bas : 650 € pour 120 m²"),
    ("Arnaque probable", "« envoyez un mandat cash avant la visite », contact uniquement par WhatsApp"),
    ("Prix anormalement bas", "1 100 € pour 80 m² à Courbevoie"),
    ("Photos non contractuelles, pas celles du logement", "photos des logements non contractuelles, en illustration"),
    ("Photos volées à une autre annonce", "filigrane d'une agence de Lyon sur les photos 2 à 5"),
    # the words of a search, said of something else
    ("Annonce meublée alors que la recherche vise du non meublé", "Appartement meublé"),
    ("Annonce meublée alors qu'une location vide est recherchée", "field: furnished 1"),
    ("Le bailleur recherche un locataire avec trois garants", "« recherche locataire sérieux »"),
    ("Demande de paiement avant la visite", "« un acompte est demandé pour réserver »"),
    ("Texte de vente dans une annonce de location", "« 73m2 loi carrez »"),
    ("Loyer incohérent", "ce n'est pas une demande de location, mais le loyer du texte diffère du champ"),
    ("Annonce d'agence", "« Vous recherchez un appartement à louer ? Contactez-nous »"),
    ("Aucune photo de l'intérieur", "3 photos de la façade"),               # no interior alone: a new programme, a lazy ad
    ("Incohérence", "description: « voir photos »"),
])
def test_other_red_flags_are_left_alone(flag, evidence):
    assert adkind.red_flag_kind(flags((flag, evidence))) is None
    offer = {"title": "Appartement 3 pièces", "description": OFFER}
    assert adkind.resolve(offer, flags((flag, evidence))) == {"kind": "offer", "basis": "text", "reason": None}


def test_weaker_red_flags_are_a_doubt():
    for f in [("Photos qui ne sont pas celles d'un logement", "logo"), ("Photo inexploitable", "photo 1 : texte sur fond noir"),
              ("Images de texte uniquement", "photos 1 à 3")]:
        assert adkind.red_flag_kind(flags(f))["kind"] == "unknown-suspect", f
    # the text sends the reader to a picture AND no picture shows the dwelling
    v = adkind.red_flag_kind(flags(("Aucune photo du logement", "photo 1 : un panneau"), ("Description vide", "« voir la photo »")))
    assert v == {"kind": "unknown-suspect", "reason": "Description vide — « voir la photo »"}
    assert adkind.red_flag_kind(None) is None and adkind.red_flag_kind({"red_flags": []}) is None
    assert adkind.red_flag_kind({"red_flags": "x"}) is None and adkind.red_flag_kind({"red_flags": [None, {"flag": 3}]}) is None


def test_precedence_explicit_ai_field_then_red_flags_then_text():
    wanted_flag, doubt_flag = {"red_flags": F1277[:1]}, {"red_flags": F1277[1:2]}
    offer = {"title": "Appartement 3 pièces", "description": OFFER}
    seeker = {"title": "Recherche maison à louer", "description": ""}
    lbc = json.dumps({"search": {"ad_type": "demand"}})
    # the explicit field of the sheet wins over its red flags, both ways
    assert adkind.resolve(L1277, {"home": {"ad_kind": "offer", "ad_kind_reason": ""}, **wanted_flag}) == {
        "kind": "offer", "basis": "ai", "reason": None}
    assert adkind.resolve(offer, {"home": {"ad_kind": "wanted", "ad_kind_reason": "Annonce de recherche"}, **doubt_flag}) == {
        "kind": "wanted", "basis": "ai", "reason": "Annonce de recherche"}
    # "unknown" or no field: the red flags, then the text rule
    v = adkind.resolve(offer, {"home": {"ad_kind": "unknown"}, **wanted_flag})
    assert (v["kind"], v["basis"]) == ("wanted", "ai") and v["reason"].startswith("Fausse annonce")
    v = adkind.resolve(offer, doubt_flag)
    assert (v["kind"], v["basis"]) == ("unknown-suspect", "ai")
    # a red-flag doubt never weakens what the text says outright
    assert adkind.resolve(seeker, doubt_flag) == {"kind": "wanted", "basis": "text", "reason": "Recherche maison à louer"}
    assert adkind.resolve(seeker, wanted_flag)["basis"] == "ai"
    # the site's own field first, as before
    assert adkind.resolve({**offer, "raw_json": lbc}, {"home": {"ad_kind": "offer"}, **wanted_flag})["basis"] == "structured"


@pytest.mark.parametrize("description", [
    D1277,
    "Voir photo",
    "Bonjour, toutes les infos sont sur la photo. Merci",
    "Détails en photo 2, cordialement",
    "Tout est indiqué sur les photos.",
])
def test_a_description_that_only_points_at_a_photo_is_suspect(description):
    v = ad_kind(T1277, description)
    assert v["value"] == "unknown-suspect" and "photo" in v["evidence"].lower(), v


@pytest.mark.parametrize("description", [
    OFFER + " Voir photos pour plus de détails.",
    "Bel appartement T3 de 65 m², voir photos. Libre de suite.",
    "Maison avec jardin et garage, plus d'informations et de photos sur demande.",
    "Appartement lumineux, les photos parlent d'elles-mêmes.",
    "Photos sur demande.",
    "Voir photos. " + "Grand séjour traversant donnant sur un parc arboré, cuisine équipée. " * 6,
    "", None,
])
def test_an_offer_that_mentions_its_photos_stays_an_offer(description):
    assert ad_kind("Appartement 3 pièces", description) == {"value": "offer", "evidence": None}


def test_a_suspect_ad_is_enriched_and_its_sheet_decides(conn, cfg, clock):
    """`unknown-suspect` stays in the enrichment selection; once the sheet's red flag says wanted it leaves everything."""
    lid, _ = upsert_listing(conn, None, clock(), "fake", "P", record(title=T1277, description=D1277))
    conn.commit()
    assert kind(conn, lid)[:2] == ("unknown-suspect", "text")
    assert [(l["source_id"], l["ad_kind"]) for l in load_listings(cfg.db_path, cfg)] == [("P", "unknown-suspect")]
    enrich.ensure_table(conn)
    assert lid in {l["id"] for l in enrich.select_listings(conn, cfg)}

    def call(answer):
        return lambda cfg_, prompt, workdir, mode="full": enrich.CallResult(structured=answer, tools_used=["StructuredOutput"])
    # a sheet with scam flags only: nothing changes
    a = good_answer()
    a["red_flags"] = [{"flag": "Annonce possiblement frauduleuse", "evidence": "prix anormalement bas"}]
    assert enrich.run(conn, cfg, ids=[lid], call=call(a))["ok"] == 1
    assert kind(conn, lid)[:2] == ("unknown-suspect", "text")
    # the sheet of 1277 (no `home.ad_kind`)
    a = good_answer()
    a["red_flags"] = F1277
    assert "ad_kind" not in a["home"]
    assert enrich.run(conn, cfg, ids=[lid], call=call(a), force=True)["ok"] == 1
    assert kind(conn, lid)[:2] == ("wanted", "ai") and kind(conn, lid)[2].startswith("Fausse annonce : c'est une demande de location")
    assert load_listings(cfg.db_path, cfg) == [] and export_slim(cfg.db_path, cfg)["listings"] == []
    assert lid not in {l["id"] for l in enrich.select_listings(conn, cfg)}
    assert adkind.refresh_all(conn)["changed"] == 0                         # the full recompute reads the same flags
    assert get_listing(lid, cfg.db_path, cfg)["ad_kind_basis"] == "ai"
    # by hand: always wins
    assert adkind.set_human(conn, lid, "offer")["basis"] == "human"
    assert adkind.refresh_all(conn)["changed"] == 0 and kind(conn, lid)[:2] == ("offer", "human")
    # an explicit "offer" of the sheet wins over its own red flags
    adkind.set_human(conn, lid, None)
    a["home"] = good_home(ad_kind="offer", ad_kind_reason="")
    assert enrich.run(conn, cfg, ids=[lid], call=call(a), force=True)["ok"] == 1
    assert kind(conn, lid) == ("offer", "ai", None)
