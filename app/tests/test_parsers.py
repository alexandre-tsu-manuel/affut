"""Parsers of the three sources against saved pages. No network."""
import json

import pytest

from appart.sources import bienici, cdchabitat, inli
from appart.sources.base import num, scope_check

from conftest import FIXTURES, read_fixture


# ---- Bien'ici ---------------------------------------------------------------
@pytest.fixture(scope="module")
def ads():
    return {a["id"]: a for a in json.loads(read_fixture("bienici_search.json"))["realEstateAds"]}


def test_bienici_rent_split_and_blur(ads, cfg):
    r = bienici.normalize(ads["exemple-agence-1001"], cfg.commune_index)
    assert r["url"] == "https://www.bienici.com/annonce/exemple-agence-1001"
    assert (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (1390, 1250, 140, True)
    assert (r["surface"], r["rooms"], r["bedrooms"]) == (82, 4, 3)
    assert (r["city"], r["postal_code"], r["insee"]) == ("Argenteuil", "95100", "95018")
    assert r["geo_precision_m"] == 50.0 and 48.9 < r["lat"] < 49.0
    assert r["floors_in_building"] == 3 and r["elevator"] is False
    assert r["dpe"] == "C" and r["ges"] == "B"
    assert r["available_at"] == "2026-12-01" and r["published_at"].startswith("2026-11-08")
    assert r["agency_name"] == "AGENCE EXEMPLE NORD" and r["reference"] == "EX-1001-A"
    assert r["parking"] == "unknown"            # no quantity field: the text rule will find the place
    assert r["housing_category"] == "unknown" and r["furnished"] is False
    assert len(r["photos"]) == 2 and r["photos"][0].startswith("https://")
    assert "<" not in r["description"]


def test_bienici_city_level_position_and_unknown_charges(ads, cfg):
    r = bienici.normalize(ads["exemple-agence-1002"], cfg.commune_index)
    assert r["geo_precision_m"] is None and r["lat"] is not None
    assert r["charges"] is None and r["charges_known"] is False and r["rent_cc"] == 2600
    assert r["parking"] == "yes" and r["exposition"] == "ouest"
    assert scope_check(cfg, r) == (False, "rent>2200")


def test_bienici_equipment_flags(ads, cfg):
    r = bienici.normalize(ads["exemple-reseau-2001_7"], cfg.commune_index)
    assert r["air_conditioning"] is True and r["exposition"] == "Sud Ouest" and r["parking"] == "yes"
    r = bienici.normalize(ads["exemple-logiciel-3001"], cfg.commune_index)
    assert (r["floor"], r["floors_in_building"]) == (3, 4) and r["cellar"] is True
    assert r["air_conditioning"] is False and r["rent_hc"] == 2480 - 260
    r = bienici.normalize(ads["exemple-mandataire-appt-4001"], cfg.commune_index)
    assert r["geo_precision_m"] == 500.0 and r["parking"] == "yes"   # enclosedParkingQuantity only
    assert scope_check(cfg, r) == (True, None)


def test_bienici_filters_follow_the_scope(cfg):
    f = bienici.Bienici(cfg).base_filters()
    assert f["minRooms"] == 3 and f["minArea"] == 60 and f["maxPrice"] == 2200
    assert f["filterType"] == "rent" and f["onTheMarket"] == [True]
    # unfurnished scope: every ad NOT stated furnished, the unknown flag (null) included
    assert f["isNotFurnished"] is True and "isFurnished" not in f


# ---- Bien'ici sales (field names NOT VALIDATED, hand-written fixture) ----------------------------------------------
# The record of each rental ad of bienici_search.json and its search signature, frozen before sales existed: a rental
# installation must store exactly the same rows (sha256 of the sorted JSON record, first 16 digits; store.signature).
RENT_FROZEN = {
    "exemple-agence-1001": ("899a92263263cca6baf713b613c7f9b905744c3d", "c25332e55ea64f1e"),
    "exemple-agence-1002": ("523f58f61505e8d1e69ad682fb17bb56cc81908c", "2ad35ff91ccf652f"),
    "exemple-reseau-2001_7": ("534643c4574877bd8f1a979b0a6353ecaf2d1955", "86f1ebd5f42a2402"),
    "exemple-logiciel-3001": ("248a3f1cd13f92020d6cd630c5114b9777f9f367", "a2d01f7669721b1b"),
    "exemple-mandataire-appt-4001": ("3d1cb7db85223768c28d7684c8a1d6d7d85f9cd2", "9e400d8c008ecd80"),
}


def test_bienici_rental_record_and_signature_are_those_of_before_lot_h(ads):
    import hashlib
    from appart.store import signature
    for sid, (sig, digest) in RENT_FROZEN.items():
        r = bienici.normalize(ads[sid])
        assert r == bienici.normalize(ads[sid], None, "rent")
        assert signature(r) == sig
        assert hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()[:16] == digest
        assert not {"deal", "price", "price_kind"} & set(r)


@pytest.fixture(scope="module")
def sales():
    return {a["id"]: a for a in json.loads(read_fixture("bienici_search_buy.json"))["realEstateAds"]}


def test_bienici_sale_fields_through_the_mapping_table(sales):
    assert bienici.SALE_VALIDATED is False                     # until a real answer is read (docs/SOURCES.md)
    r = bienici.normalize(sales["exemple-vente-5001"], None, "buy")
    assert (r["deal"], r["price"], r["price_kind"]) == ("buy", 320000, "sale")
    assert (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (None, None, None, None)
    assert (r["price_excl_fees"], r["fees_pct"], r["fees_payer"]) == (305000, 4.92, "buyer")
    assert (r["condo_fees_year"], r["property_tax_year"], r["condo_lots"]) == (1800, 1100, 42)
    assert r["condo_procedure"] is False and r["new_build"] is False and r["surface"] == 64
    viager = bienici.normalize(sales["exemple-vente-5002"], None, "buy")
    assert viager["fees_payer"] == "seller" and viager["price_excl_fees"] is None and viager["condo_lots"] is None
    assert "viager" in viager["description"]
    odd = bienici.normalize(sales["exemple-vente-5003"], None, "buy")   # values of the wrong type: unknown, no error
    assert odd["price_excl_fees"] is None and odd["condo_lots"] is None and odd["new_build"] is True
    assert set(bienici.SALE_FIELDS) <= set(r)


def test_bienici_filters_of_a_purchase(cfg):
    from test_buy import buy_cfg
    f = bienici.Bienici(buy_cfg(cfg, price_max=350000)).base_filters()
    assert f["filterType"] == "buy" and f["maxPrice"] == 350000 and f["onTheMarket"] == [True]
    assert not {"isNotFurnished", "isFurnished"} & set(f)


def test_bienici_buy_search_warns_that_the_sale_is_not_validated(cfg, caplog, tmp_path):
    from test_buy import buy_cfg

    class NoZone:                                              # no request: every commune left unresolved
        def get(self, *a, **k):
            from types import SimpleNamespace
            return SimpleNamespace(status=503)
    b = buy_cfg(cfg)
    with caplog.at_level("WARNING", logger="appart.bienici"):
        res = bienici.Bienici(b).search(NoZone())
    assert any("NOT VALIDATED" in r.getMessage() for r in caplog.records)
    assert res.notes["sale_validated"] is False


# ---- CDC Habitat -------------------------------------------------------------
def test_cdc_search_bootstrap_and_cards():
    boot, cards = cdchabitat.parse_search(read_fixture("cdc_search.html"))
    assert boot["lotCount"] == 5 and len(boot["lots"]) == 5 and len(cards) == 3     # the programme card is no lot
    lot = boot["lots"][0]
    assert lot["id_lot"] == "900101" and num(lot["nb_prix"]) == 612.40
    card = cards["900101"]
    assert (card["rooms"], card["floor"], card["surface"]) == (2, 0, 47.0)
    assert (card["city"], card["postal_code"]) == ("LIMAY", "78520")
    assert card["url"].endswith("/yvelines/limay/900101") and card["category_label"] == "Logement intermédiaire"
    assert cards["900102"]["url"].startswith("https://www.cdc-habitat.fr/annonces-immobilieres/")   # relative link


def test_cdc_search_not_a_result_page():
    with pytest.raises(ValueError):
        cdchabitat.parse_search("<html><body>Maintenance</body></html>")


def test_cdc_detail():
    d = cdchabitat.parse_detail(read_fixture("cdc_detail.html"))
    r = cdchabitat.normalize_detail(d)
    assert r["title"] == "3 pièces - 2ème étage - 64m²"
    assert (r["rooms"], r["floor"], r["surface"]) == (3, 2, 64.0)
    assert (r["rent_cc"], r["charges"], r["rent_hc"], r["charges_known"]) == (1236.50, 112.30, 1124.20, True)
    assert (r["address"], r["city"], r["postal_code"]) == ("12 RUE DE L'EXEMPLE", "MAISONS LAFFITTE", "78600")
    assert (r["lat"], r["lon"], r["geo_precision_m"]) == (48.9465, 2.1471, 0.0)
    assert (r["dpe"], r["ges"], r["year_built"]) == ("C", "B", 2019)
    assert r["reference"] == "Z062-900201"
    assert r["parking"] == "yes" and r["elevator"] is True and r["balcony"] is True
    assert "cellar" not in r                      # not stated: stays unknown, never "no"
    assert r["housing_category"] == "intermediaire" and r["rent_capped_hint"] == "category_intermediaire"
    assert "plafonds de ressources" in d["resource_ceiling_note"]
    assert r["photos"] and all(p.startswith("https://") for p in r["photos"])


def test_cdc_detail_takes_only_the_gallery_of_its_own_lot():
    """Page of lot 900301 (synthetic, reduced): its own carousel holds 6 photos, the "similar housings" section below
    holds 4 cards of other lots (other addresses) with 18 more. Those were stored as photos of the listing."""
    from bs4 import BeautifulSoup
    page = read_fixture("cdc_detail_similar.html")
    soup = BeautifulSoup(page, "html.parser")
    cards = soup.select("section.similarHousings article.residenceCard")
    foreign = {i["src"] for a in cards for i in a.select(".carousel img[src]")}
    assert len(cards) == 4 and len(foreign) > 15            # the fixture does hold the trap
    d = cdchabitat.parse_detail(page)
    assert d["reference"] == "Z636-900301" and d["address"] == "7 ALLEE DES EXEMPLES"
    assert len(d["photos"]) == 6 and len(set(d["photos"])) == 6
    assert d["photos"] == [i["src"] for i in soup.select("#carousel900301 .images img")]
    assert not set(d["photos"]) & foreign
    assert cdchabitat.normalize_detail(d)["photos"] == d["photos"]
    # same answer when the lot id is not known (no canonical URL) or when the carousel carries no id
    assert cdchabitat.own_photos(soup) == d["photos"]
    del soup.select_one("#carousel900301")["id"]
    assert cdchabitat.own_photos(soup, d["url"]) == d["photos"]


def test_cdc_detail_foreign_carousel_never_wins():
    """A page whose own carousel is missing yields no photo rather than those of the cards."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(read_fixture("cdc_detail_similar.html"), "html.parser")
    soup.select_one("#carousel900301").decompose()
    assert cdchabitat.own_photos(soup, "https://www.cdc-habitat.fr/annonces-immobilieres/location/x/-/900301") == []
    # a card named after the lot of the page (the page listing itself among the similar lots) is still a card
    card = soup.select_one("article.residenceCard .carousel")
    card["id"] = "carousel900301"
    assert cdchabitat.own_photos(soup, "https://www.cdc-habitat.fr/annonces-immobilieres/location/x/-/900301") == []


def test_cdc_search_card_photos_are_per_card():
    _, cards = cdchabitat.parse_search(read_fixture("cdc_search.html"))
    with_photos = [c for c in cards.values() if c["photos"]]
    assert with_photos
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(read_fixture("cdc_search.html"), "html.parser")
    for lot_id, c in cards.items():
        own = soup.select(f"#carousel{lot_id} img[src]")
        if own:
            assert c["photos"] == [i["src"] for i in own]


def test_cdc_title_parsing():
    assert cdchabitat.parse_title("3 pièces - RDC - 68,5m²") == {"rooms": 3, "surface": 68.5, "floor": 0}
    assert cdchabitat.parse_title("4 pièces - 1er étage - 81m²") == {"rooms": 4, "surface": 81.0, "floor": 1}


def test_cdc_commune_matching_ignores_case_and_hyphens(cfg):
    assert cfg.commune_index.find("MAISONS LAFFITTE", "78600")["insee"] == "78358"
    assert cfg.commune_index.find("ST GERMAIN EN LAYE", "78100")["name"] == "Saint-Germain-en-Laye"
    assert cfg.commune_index.find("LIMAY", "78520") is None
    assert cfg.commune_index.find("Paris 17e Arrondissement", "75017") is None      # Paris is out of scope


# ---- in'li -------------------------------------------------------------------
inli_pages = pytest.mark.skipif(not (FIXTURES / "inli_search.html").exists(), reason="in'li fixtures not saved")


@inli_pages
def test_inli_search():
    items, checks = inli.parse_search(read_fixture("inli_search.html"))
    expected = json.loads(read_fixture("inli_expected.json"))
    assert len(items) == expected["n_items"] == checks["site_count"] and checks["cards_without_marker"] == 0
    first = inli.normalize_search(next(i for i in items if expected["search"]["link"] == i["link"]))
    for k, v in expected["search"]["record"].items():
        assert first[k] == v, k
    assert first["url"].startswith("https://www.inli.fr/location-") and first["geo_precision_m"] == 0.0


@inli_pages
def test_inli_detail():
    d = inli.parse_detail(read_fixture("inli_detail.html"))
    r = inli.normalize_detail(d)
    expected = json.loads(read_fixture("inli_expected.json"))["detail"]
    for k, v in expected.items():
        assert r.get(k) == v, k
    assert r["rent_cc"] == pytest.approx(r["rent_hc"] + r["charges"] + (r.get("parking_rent") or 0), abs=1)
    assert r["description"] and r["photos"] and r["charges_known"] is True
    assert r["housing_category"] == "unknown" and r["rent_capped_hint"] == "landlord_intermediate_housing"


def test_inli_carousel_site_assets_are_not_photos():
    page = """<html><body><div class="advert-page-title"><h1>Appartement 3 pièces</h1></div>
    <div class="advert-carousel">
      <img src="https://cdn.example/photos/PRV%201/a.jpg"><img src="https://cdn.example/photos/PRV%201/b.jpg">
      <a class="advert-carousel-3d" href="https://visite.example.invalid/show/?m=x"><img alt="Visite virtuelle 360°" src="/images/360-badge.svg"></a>
      <img src="/images/placeholder.png">
    </div>
    <div class="featured-item"><a href="/location-x"><img class="featured-image" src="https://cdn.example/photos/PRV%202/z.jpg"></a></div>
    </body></html>"""
    assert inli.parse_detail(page)["photos"] == ["https://cdn.example/photos/PRV%201/a.jpg",
                                                 "https://cdn.example/photos/PRV%201/b.jpg"]


def test_inli_search_not_a_result_page():
    with pytest.raises(ValueError):
        inli.parse_search("<html><body>Erreur</body></html>")


def test_inli_markers_grouped_by_residence():
    page = ('<script>window.ALENTOOR_LISTING = { markers: [{"lat":48.9,"lng":2.1,"items":['
            '{"link":"/location-appartement-trappes-78190/PRV-1","price":"1 190 €","area":64.0,"room":3.0,'
            '"city":"TRAPPES","postalCode":"78190","lat":48.9,"lng":2.1,"address":"12 Rue des Exemples"},'
            '{"link":"/location-appartement-trappes-78190/PRV-2","price":"1 395 €","area":68.0,"room":3.0,'
            '"city":"TRAPPES","postalCode":"78190","lat":48.9,"lng":2.1}]}] };</script>'
            '<div class="featured-item"><a href="/location-appartement-trappes-78190/PRV-1">x</a></div>'
            '<div class="featured-item"><a href="/location-appartement-colombes-92700/441-9000-02">'
            '<img class="featured-image" src="https://img.example/1.jpg">'
            '<div class="featured-price"><span>2 015 € </span><span>cc</span></div>'
            '<div class="featured-details"><span> 5 pièces · 96.42 m²<br> Colombes </span></div></a></div>'
            ' 3 logements')
    items, checks = inli.parse_search(page)
    assert [inli._id(i["link"]) for i in items] == ["PRV-1", "PRV-2", "441-9000-02"]
    assert checks == {"markers": 2, "cards": 2, "cards_without_marker": 1, "site_count": 3}
    r = inli.normalize_search(items[1])
    assert r["rent_cc"] == 1395.0 and r["surface"] == 68.0 and r["rooms"] == 3.0 and r["lon"] == 2.1
    r = inli.normalize_search(items[2])             # a result without a map marker, read from its card
    assert (r["rent_cc"], r["surface"], r["rooms"], r["city"], r["postal_code"]) == (2015.0, 96.42, 5, "Colombes", "92700")
    assert r["lat"] is None and r["geo_precision_m"] is None and r["photos"] == ["https://img.example/1.jpg"]


def test_num():
    assert num("1 395 €") == 1395.0 and num("71,00 m²") == 71.0 and num("1 236,50") == 1236.5
    assert num(None) is None and num("sur demande") is None


def _inli_page(ids, total):
    items = ",".join('{"link":"/location-appartement-trappes-78190/PRV-%d","price":"1 300 €","area":70.0,'
                     '"room":3.0,"city":"TRAPPES","postalCode":"78190","lat":48.9,"lng":2.1}' % i for i in ids)
    return "<script>window.ALENTOOR_LISTING = { markers: [%s] };</script> %d logements" % (items, total)


class _InliClient:
    def __init__(self, pages):
        self.pages, self.urls, self.requests_made = pages, [], 0

    def get(self, url, params=None, accept=None, retries=0, headers=None):
        from appart.http import Response
        self.urls.append((url, (params or {}).get("page", 1)))
        dept = url.split("_d:")[1].strip("/")
        body = self.pages.get((dept, (params or {}).get("page", 1)))
        return Response(url, 200 if body else 404, {}, body or "")


def test_inli_search_reads_every_page(cfg):
    cfg.raw["sources"]["inli"]["departments"] = {"92": "hauts-de-seine"}
    client = _InliClient({("92", 1): _inli_page([1, 2], 5), ("92", 2): _inli_page([3, 4], 5),
                          ("92", 3): _inli_page([5], 5)})
    res = inli.Inli(cfg).search(client)
    assert res.complete and sorted(i.source_id for i in res.items) == [f"PRV-{i}" for i in range(1, 6)]
    assert [p for _, p in client.urls] == [1, 2, 3]
    assert client.urls[0][0].endswith("hauts-de-seine_d:92/") and client.urls[1][0].endswith("hauts-de-seine_d:92")
    # a page that cannot be read: the run is incomplete, so nothing can be marked missing
    client = _InliClient({("92", 1): _inli_page([1, 2], 5)})
    res = inli.Inli(cfg).search(client)
    assert not res.complete and "page 2: HTTP 404" in res.errors[0]
    # fewer results than announced, although every page answered
    client = _InliClient({("92", 1): _inli_page([1, 2], 5), ("92", 2): _inli_page([1, 2], 5)})
    res = inli.Inli(cfg).search(client)
    assert not res.complete and "2 of 5 results read" in res.errors[0]
