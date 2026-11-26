"""Browser captures: parsers (synthetic fixtures with the real structure), merge rules, scope, idempotence, the
host block-list and the pictures uploaded by the owner's browser. Nothing here touches the network or a live file."""
import email
import email.policy
import io
import json
import random
import sqlite3
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

import capture_fixtures as fx
from appart import capture_parsers as cp
from appart import captures, enrich, mail, photosrc
from appart.collect import collect
from appart.features import photohash
from appart.readlayer import export_slim, load_listings
from appart.store import upsert_listing

DASH_DDL = """CREATE TABLE IF NOT EXISTS captures (id TEXT PRIMARY KEY, site TEXT NOT NULL, page_type TEXT NOT NULL,
 url TEXT NOT NULL, external_id TEXT, profile TEXT, received_at TEXT NOT NULL, bytes INTEGER NOT NULL, processed_at TEXT,
 content_hash TEXT, known INTEGER NOT NULL DEFAULT 0, path TEXT NOT NULL)"""


def put(cfg, doc):
    """Store a capture the way the dashboard does: file + row."""
    root = Path(cfg.raw["captures"]["dir"])
    rel = Path(doc["site"]) / doc["received_at"][:10] / f"{doc['id']}.json"
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(doc, ensure_ascii=False)
    (root / rel).write_text(data, encoding="utf-8")
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.execute(DASH_DDL)
    db.execute("INSERT OR REPLACE INTO captures(id, site, page_type, url, external_id, received_at, bytes, path) "
               "VALUES (?,?,?,?,?,?,?,?)", (doc["id"], doc["site"], doc["page_type"], doc["url"], doc.get("external_id"),
                                            doc["received_at"], len(data), str(rel)))
    db.commit()
    db.close()


def dash(cfg, q):
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    try:
        return db.execute(q).fetchall()
    finally:
        db.close()


def row(conn, source, sid):
    r = conn.execute("SELECT * FROM listings WHERE source=? AND source_id=?", (source, sid)).fetchone()
    return dict(r) if r else None


def n(conn, table, where="1=1"):
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def picture(seed: int) -> bytes:
    rnd = random.Random(seed)
    im = Image.new("RGB", (320, 240), (rnd.randrange(256),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(30):
        x, y = rnd.randrange(320), rnd.randrange(240)
        d.rectangle([x, y, x + rnd.randrange(20, 130), y + rnd.randrange(20, 100)], fill=tuple(rnd.randrange(256) for _ in range(3)))
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


def upload(cfg, site, sid, seeds=(1, 2), kind="gallery"):
    """Pictures as the dashboard stores them when the extension uploads them."""
    folder = Path(cfg.raw["captures"]["dir"]) / "photos" / site / sid
    folder.mkdir(parents=True, exist_ok=True)
    index = []
    for i, seed in enumerate(seeds):
        name = f"{seed:016x}.jpg"
        (folder / name).write_bytes(picture(seed))
        index.append({"url": fx.LBC_IMG.format(f"p{seed}", "large"), "file": name, "order": i, "kind": kind,     # the fixture ad's own p1..p3
                      "width": 320, "height": 240, "bytes": 1, "received_at": "2026-11-12T12:00:00Z"})
    (folder / "index.json").write_text(json.dumps(index))
    return folder


# ---- parsers --------------------------------------------------------------------------------------------------
def test_leboncoin_search_blob_maps_every_field_and_drops_account_data():
    ad = fx.lbc_ad()
    doc = fx.lbc_search_doc(ads=[ad, fx.lbc_ad(9900000002, owner="private")], cards=[fx.lbc_card(9900000001)])
    drafts = {d.external_id: d for d in cp.parse(doc)}
    d = drafts["9900000001"]
    assert (d.kind, d.basis, d.shown) == ("search", "blob+html", True)
    r = d.record
    assert r["url"] == "https://www.leboncoin.fr/ad/locations/9900000001" and r["title"] == "Appartement 3 pièces 70 m²"
    assert (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (1500.0, 1350.0, 150.0, True)
    assert (r["surface"], r["rooms"], r["bedrooms"]) == (70.0, 3, 2)
    assert (r["city"], r["postal_code"], r["address"]) == ("Trappes", "78190", "Centre")
    assert (r["lat"], r["lon"], r["geo_precision_m"]) == (48.7751, 1.9992, 0.0)
    assert (r["floor"], r["floors_in_building"], r["elevator"], r["parking"], r["cellar"]) == (2, 4, True, "yes", True)
    assert r["terrace"] is True and "balcony" not in r and r["furnished"] is False
    assert (r["dpe"], r["ges"], r["year_built"]) == ("C", "D", 1998)
    assert r["heating"] == "Chauffage collectif gaz" and r["exposition"] == "Sud-Ouest"
    assert r["available_at"] == "2026-12-05" and r["published_at"] == "2026-11-10 09:00:00"
    assert (r["agency_name"], r["reference"], r["property_type"]) == ("AGENCE TEST", "REF-4521", "flat")
    assert len(r["photos"]) == 3 and r["thumbnail_url"].endswith("rule=ad-small") and "description" not in r
    assert d.facts["energy_cost_low"] == 900 and d.facts["energy_cost_high"] == 1250 and d.facts["deposit"] == 1350
    assert d.facts["garden"] is True and d.facts["heating_in_charges"] is True and d.facts["bathroom_count"] == 1
    assert d.extra["price_basis"] == "cc" and d.extra["advertiser_type"] == "pro"
    # nothing about accounts, nothing about a private advertiser
    p = drafts["9900000002"]
    assert p.shown is False and p.extra["advertiser_type"] == "private" and "agency_name" not in p.record
    blob = json.dumps([[x.record, x.item, x.facts, x.extra] for x in drafts.values()], ensure_ascii=False)
    for secret in ("SHOULD-NEVER-BE-COPIED", "Camille", "user_id", "store_id", "aaaaaaaa-0000", "siren", "profile_picture"):
        assert secret not in blob


def test_leboncoin_price_basis_and_geo_precision():
    hc = fx.lbc_ad(attributes=[fx.attr("charges_included", "2", "Non"), fx.attr("monthly_charges", "100"),
                               fx.attr("square", "70"), fx.attr("rooms", "3"), fx.attr("energy_rate", "v"),
                               fx.attr("nb_parkings", "0"), fx.attr("elevator", "2"), fx.attr("furnished", "1")])
    hc["location"].update(type="street")
    d = cp.lbc_ad_draft(hc, "search")
    assert (d.record["rent_hc"], d.record["rent_cc"], d.extra["price_basis"]) == (1500.0, 1600.0, "hc")
    assert d.record["geo_precision_m"] == cp.LBC_STREET_PRECISION_M
    assert d.record["parking"] == "no" and d.record["elevator"] is False and d.record["furnished"] is True
    assert "dpe" not in d.record and "heating" not in d.record                     # unknown stays unknown
    city = fx.lbc_ad()
    city["location"].update(source="city", type="district", is_shape=True)
    d = cp.lbc_ad_draft(city, "search")
    assert "geo_precision_m" not in d.record and d.record["lat"] == 48.7751 and d.extra["geo_basis"] == "city/district"
    unknown = fx.lbc_ad(attributes=[fx.attr("square", "70")])
    d = cp.lbc_ad_draft(unknown, "search")
    assert d.extra["price_basis"] == "assumed_cc" and d.record["rent_cc"] == 1500.0 and "rent_hc" not in d.record


def test_leboncoin_stale_blob_cards_win_and_cut_cards_are_dropped():
    """The blob is the state of the first page loaded: the cards tell what THIS page shows."""
    doc = fx.lbc_search_doc(
        ads=[fx.lbc_ad(9900000001)],
        cards=[fx.lbc_card(9900000005, price="1 420", summary="Maison · 4 pièces · 90m²", city="Chatou 78400 Nord",
                           store=None, tags=("Jardin", "Balcon"), drop=True),
               fx.lbc_card(9900000006, summary="Appartement · 3 pièces · 66,5m² · RDC/3", city="Guyancourt 78280"),
               '<article><div data-qa-id="aditem_container"><a href="/ad/locations/9900000007?x=1"></a><div><img src="'
               + fx.LBC_IMG.format("cut", "image") + '">'],                         # cut by the HTML size limit
        html_truncated=True)
    drafts = {d.external_id: d for d in cp.parse(doc)}
    assert set(drafts) == {"9900000001", "9900000005", "9900000006"}
    assert drafts["9900000001"].shown is False and drafts["9900000001"].basis == "blob"
    c = drafts["9900000005"]
    assert (c.basis, c.shown, c.kind) == ("html", True, "search")
    assert c.record == {"url": "https://www.leboncoin.fr/ad/locations/9900000005", "rent_cc": 1420.0, "surface": 90.0,
                        "rooms": 4, "city": "Chatou", "postal_code": "78400", "address": "Nord", "dpe": "C",
                        "property_type": "house", "photos": [fx.LBC_IMG.format("c99000000050", "image"),
                                                             fx.LBC_IMG.format("c99000000051", "image")],
                        "thumbnail_url": fx.LBC_IMG.format("c99000000050", "image"), "title": "Maison 4 pièces 90 m²",
                        "balcony": True}
    assert c.extra == {"price_basis": "assumed_cc", "photos_partial": True} and c.facts == {"garden": True, "balcony": True}
    g = drafts["9900000006"].record
    assert (g["floor"], g["floors_in_building"], g["surface"], g["agency_name"], g["parking"]) == (0, 3, 66.5, "AGENCE TEST", "yes")
    # newer extension: `cards[]` is complete even when the HTML was cut, and says what the page displayed
    doc2 = fx.lbc_search_doc(ads=[fx.lbc_ad(9900000001)], cards=[fx.lbc_card(9900000006)], blob_fresh=False, nav="spa")
    doc2["capture"]["cards"] = [
        {"id": "9900000001", "href": "https://www.leboncoin.fr/ad/locations/9900000001?x=2", "text": "x", "images": []},
        {"id": "9900000006", "href": "/ad/locations/9900000006", "text": "1 500 €", "images": []},
        {"id": "9900000008", "href": "/ad/locations/9900000008?y=1",
         "text": "1 390 €\nPrix: 1 390 €.\nMaison · 4 pièces · 85m² · Étage 1/1\nJardin\nJardin\nSituée à Chatou 78400 Nord.\nPro",
         "images": [fx.LBC_IMG.format("k1", "image"), "https://img.leboncoin.fr/api/v1/lbcpb1/images/zz?rule=bo-thumb"]}]
    got = {d.external_id: d for d in cp.parse(doc2)}
    assert {k: (d.shown, d.basis) for k, d in got.items()} == {
        "9900000001": (True, "blob+html"), "9900000006": (True, "html"), "9900000008": (True, "html")}
    assert got["9900000008"].record == {
        "url": "https://www.leboncoin.fr/ad/locations/9900000008", "rent_cc": 1390.0, "surface": 85.0, "rooms": 4,
        "city": "Chatou", "postal_code": "78400", "address": "Nord", "floor": 1, "floors_in_building": 1,
        "property_type": "house", "photos": [fx.LBC_IMG.format("k1", "image")],
        "thumbnail_url": fx.LBC_IMG.format("k1", "image"), "title": "Maison 4 pièces 85 m²"}
    assert got["9900000006"].record["agency_name"] == "AGENCE TEST"              # the HTML card completes the compact one
    sl = fx.sl_search_doc(entries=[fx.sl_entry()], cards=[])
    sl["capture"].update(blob_fresh=False, cards=[{"id": "26AAAAAAAAA7", "images": [fx.SL_IMG.format(fx.KEY3) + "&w=626&h=470"],
        "href": "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/palaiseau-91120/26AAAAAAAAA7?serp_view=list",
        "text": "1 448 €\nAppartement à louer\n3 pièces\n·\n2 chambres\n·\n65,3 m²\n·\nÉtage 3/4\nGambetta, Chatou (78400)\nUn texte (libre) ..."}])
    got = {d.external_id: d for d in cp.parse(sl)}
    assert got["26AAAAAAAAA1"].shown is False
    r = got["26AAAAAAAAA7"].record
    assert (r["rent_cc"], r["rooms"], r["bedrooms"], r["surface"], r["floor"], r["floors_in_building"]) == (1448.0, 3, 2, 65.3, 3, 4)
    assert (r["city"], r["postal_code"], r["address"], r["property_type"]) == ("Chatou", "78400", "Gambetta", "flat")
    assert r["photos"] == [fx.SL_IMG.format(fx.KEY3)]


def test_leboncoin_card_price_overrides_a_stale_blob_price():
    doc = fx.lbc_search_doc(ads=[fx.lbc_ad(9900000001)], cards=[fx.lbc_card(9900000001, price="1 450", drop=True)])
    d = cp.parse(doc)[0]
    assert (d.record["rent_cc"], d.record["rent_hc"], d.record["charges"]) == (1450.0, 1300.0, 150.0)
    assert d.extra["price_from"] == "card" and d.extra["price_drop"] is True


def test_leboncoin_ad_page_uses_the_same_object_with_its_text():
    ad = fx.lbc_ad(body="Bel appartement traversant.\nCave et parking.")
    d, = cp.parse(fx.lbc_ad_doc(ad))
    assert d.kind == "ad" and d.record["description"] == "Bel appartement traversant.\nCave et parking."
    assert d.item["owner"] == {"type": "pro", "name": "AGENCE TEST"} and "SHOULD-NEVER" not in json.dumps(d.item)
    other = fx.lbc_ad_doc(fx.lbc_ad(9900000099))
    other["url"] = "https://www.leboncoin.fr/ad/locations/9900000001"              # blob of another ad: not this page
    with pytest.raises(cp.ParseProblem):
        cp.parse(other)


def test_seloger_search_blob_and_cards():
    e1 = fx.sl_entry()
    e2 = fx.sl_entry("26AAAAAAAAA2", price=1200, label=("+ch", "plus charges"), keys=(fx.KEY3,),
                     description="Texte coupé par le site ...")
    doc = fx.sl_search_doc(entries=[e1, e2], cards=[
        fx.sl_card("26AAAAAAAAA1"),
        fx.sl_card("26AAAAAAAAA9", price="1 863", facts=("5 pièces", "3 chambres", "85 m²", "300 m² de terrain"),
                   address="Chatou (78400)", kind="Maison à louer", keys=(fx.KEY2, fx.KEY3)),
        fx.sl_card("26AAAAAAAAA8", kind="Colocation à louer", facts=("4 pièces", "2 chambres", "72 m²", "3ème étage"))])
    drafts = {d.external_id: d for d in cp.parse(doc)}
    d = drafts["26AAAAAAAAA1"]
    r = d.record
    assert (d.basis, d.shown) == ("blob+html", True)
    assert r["url"] == "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/26AAAAAAAAA1"
    assert (r["rent_cc"], r["surface"], r["rooms"], r["bedrooms"]) == (1450.0, 68.42, 3, 2)
    assert (r["city"], r["postal_code"], r["address"], r["floor"], r["floors_in_building"]) == ("Trappes", "78190", "Centre-Ville", 3, 5)
    assert (r["dpe"], r["agency_name"], r["reference"], r["property_type"]) == ("D", "AGENCE TEST", "T-100", "flat")
    assert r["published_at"] == "2026-11-03T14:49:00Z" and r["title"] == "Appartement 3 pièces - Trappes"
    assert r["photos"] == [fx.SL_IMG.format(fx.KEY1), fx.SL_IMG.format(fx.KEY2)] and r["thumbnail_url"] == r["photos"][0]
    assert d.extra == {"legacy_id": "280000001", "price_basis": "cc", "image_keys": [fx.KEY1, fx.KEY2], "advertiser_type": "pro"}
    assert "lat" not in r and "furnished" not in r                                  # the result list gives neither
    hc = drafts["26AAAAAAAAA2"]
    assert hc.shown is False and hc.record["rent_hc"] == 1200.0 and "rent_cc" not in hc.record
    assert hc.extra["description_is_truncated"] is True
    card = drafts["26AAAAAAAAA9"]
    assert (card.basis, card.shown, card.record["property_type"]) == ("html", True, "house")
    assert (card.record["rent_cc"], card.record["surface"], card.record["rooms"], card.record["bedrooms"]) == (1863.0, 85.0, 5, 3)
    assert (card.record["city"], card.record["postal_code"]) == ("Chatou", "78400") and "address" not in card.record
    assert card.record["photos"] == [fx.SL_IMG.format(fx.KEY2), fx.SL_IMG.format(fx.KEY3)]      # size parameters removed
    assert card.facts["land_m2"] == 300 and card.extra["price_basis"] == "assumed_cc"
    assert card.extra["description_is_truncated"] is True and card.record["agency_name"] == "AGENCE TEST"
    share = drafts["26AAAAAAAAA8"]
    assert "property_type" not in share.record and share.record["floor"] == 3 and share.record["title"] == "Colocation à louer"
    blob = json.dumps([[x.record, x.item, x.facts, x.extra] for x in drafts.values()], ensure_ascii=False)
    assert "SHOULD-NEVER-BE-COPIED" not in blob and "0100000000" not in blob


def test_seloger_ad_page_and_unreadable_captures():
    doc = fx.sl_search_doc(entries=[fx.sl_entry(description="Texte complet de l'annonce.")])
    doc["page_type"] = doc["capture"]["page_type"] = "ad"
    doc["url"] = "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/26AAAAAAAAA1?m=x"
    d, = cp.parse(doc)
    assert d.kind == "ad" and d.external_id == "26AAAAAAAAA1" and d.record["description"] == "Texte complet de l'annonce."
    assert "description_is_truncated" not in d.extra
    empty = fx.sl_search_doc()
    with pytest.raises(cp.ParseProblem):
        cp.parse(empty)
    with pytest.raises(cp.ParseProblem):
        cp.parse(fx.lbc_search_doc(ads=[], cards=[]))
    with pytest.raises(cp.ParseProblem):
        cp.parse({"site": "pap", "page_type": "ad", "capture": {}})
    assert cp.sl_id_from_url("https://www.seloger.com/annonces/locations/appartement/trappes-78/245000001.htm")[0] == "245000001"
    assert cp.lbc_id_from_url("https://www.leboncoin.fr/recherche?x=1") == (None, None)
    assert [cp._floor(x) for x in ("Étage 3/4", "RDC/3", "RDC", "1er étage", "11ème étage", "300 m² de terrain")] == [
        (3, 4), (0, 3), (0, None), (1, None), (11, None), (None, None)]


def test_seloger_real_ad_page_blob_maps_every_field_and_drops_contact_data():
    """Real structure: `__UFRN_FETCHER__` is empty on an ad page, the ad is `app_cldp.data.classified` of
    `__UFRN_LIFECYCLE_SERVERREQUEST__`."""
    d, = cp.parse(fx.sl_ad_doc())
    rec, facts, extra = d.record, d.facts, d.extra
    assert (d.kind, d.external_id, d.basis, d.shown) == ("ad", "26AAAAAAAAA1", "blob", True)
    assert rec["url"] == "https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/26AAAAAAAAA1"
    assert rec["title"] == "Appartement 3 pièces - Trappes" and rec["description"].endswith("Chauffage collectif.")
    assert (rec["rent_cc"], rec["rent_hc"], rec["charges"], rec["charges_known"]) == (1500.0, 1319.74, 180.26, True)
    assert extra["price_basis"] == "cc" and facts["charges_kind"] == "provision" and "rent_hc_basis" not in extra
    assert (facts["deposit"], facts["fees"], facts["fees_inventory"]) == (1319.74, 863.94, 199.0)
    assert rec["parking"] == "yes" and facts["parking_in_rent"] is True and "parking_rent" not in rec
    assert (facts["parking_kinds"], facts["parking_count"], facts["parking_closed"]) == (["2 Parkings", "Box de stationnement"], 3, True)
    assert (rec["surface"], rec["rooms"], rec["bedrooms"], rec["floor"], rec["floors_in_building"]) == (68.4, 3, 2, 3, 5)
    assert (rec["furnished"], rec["elevator"], rec["cellar"], rec["balcony"], rec["terrace"]) == (False, True, True, True, False)
    assert (facts["balcony_m2"], facts["balcony_count"], facts["cellar_m2"], facts["top_floor"]) == (9.5, 2, 4.0, True)
    assert (facts["bathroom_count"], facts["wc_count"], facts["wc_separate"], facts["living_room_m2"]) == (2, 2, True, 23.0)
    assert (rec["dpe"], rec["ges"], facts["dpe_value"], facts["ges_value"], facts["final_energy_kwh_m2"]) == ("D", "C", 183.0, 36.0, 1078.0)
    assert (facts["energy_cost_low"], facts["energy_cost_high"], facts["energy_cost_ref_year"], facts["energy_cost_ref_date"]) == (
        1120.0, 1560.0, 2021, "2021-01-01")
    assert facts["dpe_regime"] == "after_2021-07" and facts["condition"] == "Entretenu"
    assert (rec["year_built"], rec["heating"], rec["exposition"]) == (1998, "Chauffage individuel: Radiateur, Gaz", "sud, ouest")
    assert (rec["available_at"], rec["published_at"], facts["updated_at"]) == (
        "2026-12-05", "2026-11-03T14:49:00Z", "2026-11-11T02:21:14.989Z")
    assert (rec["city"], rec["postal_code"], rec["address"], facts["address_published"]) == ("Trappes", "78190", "Centre-Ville", True)
    # a pin the site calls street-level: the position, blurred within the assumed street precision
    assert (round(rec["lat"], 4), round(rec["lon"], 4), rec["geo_precision_m"]) == (48.7751, 1.9992, cp.SL_STREET_PRECISION_M)
    assert extra["geo_basis"] == "point/localisation_street"
    assert rec["photos"] == [fx.SL_AD_IMG.format(k) for k in (fx.KEY1, fx.KEY2, fx.KEY3)] and rec["thumbnail_url"] == rec["photos"][0]
    assert extra["image_keys"] == [fx.KEY1, fx.KEY2, fx.KEY3] and len(extra["floorplans"]) == 1 and "photos_partial" not in extra
    assert (rec["agency_name"], rec["reference"], rec["property_type"]) == ("AGENCE TEST", "T-100", "flat")
    assert (extra["advertiser_type"], extra["publisher_type"], extra["legacy_id"], extra["previous_price"]) == (
        "pro", "AGENCY", "280000001", 1580.0)
    # what the site detected itself in the text ("détectées par IA") is kept apart, never as a fact
    assert extra["site_ai_features"] == ["Cuisine ouverte"] and "kitchen" not in facts
    assert facts["rent_control"]["label"] == "Zone soumise à encadrement des loyers"
    assert d.item["location"]["geometry"]["type"] == "Point" and d.item["provider"]["agency"] == "AGENCE TEST"
    blob = json.dumps([d.record, d.item, d.facts, d.extra], ensure_ascii=False)
    assert "SHOULD-NEVER-BE-COPIED" not in blob and "0100000000" not in blob


def test_seloger_ad_page_price_basis_private_owner_and_district_outline():
    hc, = cp.parse(fx.sl_ad_doc(fx.sl_classified(variant="hc")))
    # "plus charges": the rent without charges; charges "sur justificatif" carry no period -> never added
    assert hc.record["rent_hc"] == 1331.92 and "rent_cc" not in hc.record and "charges" not in hc.record
    assert hc.extra["price_basis"] == "hc" and hc.facts["charges_on_proof"] == 214.0 and hc.facts["charges_kind"] == "sur justificatif"
    conflict = fx.sl_classified()
    conflict["sections"]["hardFacts"]["price"].update(chargesLabel="hc", additionalInformation="hors charges")
    c, = cp.parse(fx.sl_ad_doc(conflict))
    # headline "hors charges", cost table "Loyer charges comprises": the headline wins, nothing is computed
    assert (c.record["rent_hc"], c.extra["price_basis"]) == (1500.0, "hc") and "rent_cc" not in c.record
    assert c.extra["price_label_conflict"] == "headline hc, cost table cc"
    p, = cp.parse(fx.sl_ad_doc(fx.sl_classified(variant="private")))
    assert p.extra["advertiser_type"] == "private" and "agency_name" not in p.record and "Camille" not in json.dumps(p.item)
    assert (p.record["rent_cc"], p.extra["price_basis"]) == (1500.0, "cc") and "rent_hc" not in p.record and "charges" not in p.record
    # address not published: the outline of the district -> its centre, city-level (no precision), radius kept apart
    assert (p.record["lat"], p.record["lon"]) == (48.772, 1.995) and "geo_precision_m" not in p.record
    assert p.extra["geo_basis"] == "area/district" and 450 < p.extra["geo_radius_m"] < 550 and p.facts["address_published"] is False
    assert p.item["location"]["geometry"]["points"] == 5 and "coordinates" not in json.dumps(p.item["location"])
    # features: preview only on this page; "Parking" was detected by the site in the text -> not a fact
    assert (p.record["floor"], p.record["floors_in_building"], p.record["furnished"], p.record["cellar"]) == (0, 3, True, False)
    assert "parking" not in p.record and p.extra["site_ai_features"] == ["Parking"] and p.facts["garden_m2"] == 40.0
    assert "dpe" not in p.record and p.facts["dpe_note"].startswith("DPE vierge") and "deposit" not in p.facts
    # a district-level pin (several ads share it): position kept, no precision
    shared = fx.sl_classified()
    shared["legacyTracking"]["products"][0]["product_geolocation"] = "localisation_district"
    s, = cp.parse(fx.sl_ad_doc(shared))
    assert "geo_precision_m" not in s.record and s.extra["geo_basis"] == "point/localisation_district" and s.record["lat"]
    assert cp.sl_feature_facts(["803750003 Parkings", "Étage 1er / 4", "WC dans la salle de bains", "Pas d'ascenseur"]) == (
        {"parking": "yes", "floor": 1, "floors_in_building": 4, "elevator": False},
        {"parking_kinds": ["803750003 Parkings"], "wc_separate": False})
    assert [cp._floor(x) for x in ("Étage 3ème / 5", "Rez-de-chaussée / 3 étages", "2 étages", "Rez-de-chaussée")] == [
        (3, 5), (0, 3), (None, 2), (0, None)]


def test_seloger_ad_page_without_its_blob_is_read_from_the_page_and_non_ad_pages_are_clear_errors():
    full, = cp.parse(fx.sl_ad_doc())
    page, = cp.parse(fx.sl_ad_doc(blob=False))
    assert page.basis == "html" and page.external_id == "26AAAAAAAAA1"
    same = ("url", "title", "description", "rent_cc", "rent_hc", "charges", "surface", "rooms", "bedrooms", "floor",
            "floors_in_building", "city", "postal_code", "address", "lat", "lon", "year_built", "heating", "dpe", "ges",
            "agency_name", "reference", "property_type", "parking")
    assert {k: page.record.get(k) for k in same} == {k: full.record.get(k) for k in same}
    assert {k: page.facts.get(k) for k in ("deposit", "fees", "charges_kind", "energy_cost_low", "parking_in_rent")} == {
        k: full.facts.get(k) for k in ("deposit", "fees", "charges_kind", "energy_cost_low", "parking_in_rent")}
    # the preview does not mark what the site detected itself: no positive amenity is read from it; the pictures
    # are the few the browser had loaded; a pin without the site's qualification has no precision
    assert not {"elevator", "balcony", "cellar", "geo_precision_m"} & set(page.record)
    assert page.extra["features_preview_only"] is True and page.extra["photos_partial"] is True and len(page.record["photos"]) == 2
    assert page.extra["geo_basis"] == "point/unknown" and page.extra["price_basis"] == "cc"
    assert "26ZZZZZZZZZ9" not in json.dumps([page.record, page.facts, page.extra]) and "SHOULD-NEVER" not in json.dumps(page.item)
    # navigation inside the page: the blob still describes the ad first loaded -> the page itself is read
    stale = fx.sl_ad_doc(sid="26BBBBBBBBB2", html=fx.sl_ad_html(fx.sl_classified("26BBBBBBBBB2", variant="hc")), blob_fresh=False)
    s, = cp.parse(stale)
    assert (s.external_id, s.basis, s.record["rent_hc"], s.extra["price_basis"]) == ("26BBBBBBBBB2", "html", 1331.92, "hc")
    with pytest.raises(cp.ParseProblem, match="challenge or block page"):
        cp.parse(fx.sl_challenge_doc())
    with pytest.raises(cp.ParseProblem, match=r"not an ad page \(no classified data, no ad markup\)"):
        cp.parse(fx.sl_ad_doc(blob=False, html="<main><h1>Trouvez votre bien</h1></main>", title="SeLoger"))
    gone = fx.sl_ad_doc(blob=False, html="<main><p>x</p></main>", title="Annonce expirée", text="Cette annonce n'est plus disponible")
    with pytest.raises(cp.ParseProblem, match="seems gone"):                # SYNTHETIC wording: no real expired page captured
        cp.parse(gone)
    err = fx.sl_ad_doc(html="<main></main>")
    err["capture"]["json"][-1]["text"] = ('window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse('
                                          + json.dumps(json.dumps({"app_cldp": {"data": {"classified": None, "error": {"status": 410}}}})) + ");")
    with pytest.raises(cp.ParseProblem, match='site error={"status": 410}'):
        cp.parse(err)


# ---- ingestion ------------------------------------------------------------------------------------------------
def test_ingest_scope_marks_processed_and_is_idempotent(conn, cfg):
    put(cfg, fx.lbc_search_doc(
        ads=[fx.lbc_ad(9900000001), fx.lbc_ad(9900000002, city="Paris", zipcode="75011"),
             fx.lbc_ad(9900000003, price=2600)],
        cards=[fx.lbc_card(9900000001), fx.lbc_card(9900000002), fx.lbc_card(9900000003, price="2 600"),
               fx.lbc_card(9900000004, summary="Appartement · 2 pièces · 45m²")]))
    r = captures.run(conn, cfg)
    assert r["captures"] == 1 and r["drafts"] == 4 and not r["errors"]
    assert r["sites"]["leboncoin"] == {"captures": 1, "ad_pages": 0, "search_pages": 1, "drafts": 4, "ads": 4, "n_new": 1,
                                       "n_changed": 0, "n_same": 0, "n_out_of_scope": 3, "errors": 0, "n_missing": 0, "n_removed": 0}
    assert {x["source_id"]: x["reason"] for x in conn.execute("SELECT * FROM scope_skips")} == {
        "9900000002": "commune outside scope", "9900000003": "rent>2200", "9900000004": "rooms<3"}
    l = row(conn, "leboncoin", "9900000001")
    assert (l["city"], l["insee"], l["rent_cc"], l["status"]) == ("Trappes", "78621", 1500.0, "active")
    assert (l["first_seen_at"], l["last_seen_at"]) == ("2026-11-12T10:00:00Z", "2026-11-12T10:00:00Z")
    raw = json.loads(l["raw_json"])
    assert raw["search"]["list_id"] == 9900000001 and "detail" not in raw
    assert raw["capture"]["search"]["path"] == "leboncoin/2026-11-12/20261112T100000Z-aaaaaaaa.json"
    assert raw["capture"]["facts"]["energy_cost_low"] == 900 and "SHOULD-NEVER" not in l["raw_json"]
    run_row = r["runs"][0]
    assert (run_row["source"], run_row["status"], run_row["search_complete"], run_row["n_new"], run_row["n_out_of_scope"]) == (
        "leboncoin", "ok", 0, 1, 3)
    assert json.loads(run_row["notes"])["channel"] == "capture"
    assert dash(cfg, "SELECT COUNT(*) FROM captures WHERE processed_at IS NOT NULL") == [(1,)]
    log = dict(conn.execute("SELECT * FROM capture_log").fetchone())
    assert (log["parser_version"], log["n_drafts"], log["n_stored"], log["n_out_of_scope"], log["error"]) == (
        cp.PARSER_VERSION, 4, 1, 3, None)
    # features like any other listing; the stated energy range reaches the cost computation
    out = {x["source_id"]: x for x in load_listings(cfg=cfg) if x["source"] == "leboncoin"}
    one = out["9900000001"]
    assert one["features"]["location"]["basis"] == "exact" and one["energy_cost_detail"]["method"] == "annonce"
    assert one["energy_cost_detail"]["heating_collective"] is True and one["energy_cost_detail"]["heating_in_charges"] is True
    assert one["photos_origin"] == "remote" and len(one["photos"]) == 3
    assert export_slim(cfg=cfg)["count"] == 1
    # nothing pending: no run row, nothing touched; a full reprocess changes nothing either
    before = (n(conn, "listing_history"), n(conn, "runs"), l["updated_at"])
    assert captures.run(conn, cfg)["captures"] == 0 and n(conn, "runs") == before[1]
    r2 = captures.run(conn, cfg, reprocess=True)
    assert r2["captures"] == 1 and r2["sites"]["leboncoin"]["n_new"] == 0 and r2["touched"] == []
    assert r2["sites"]["leboncoin"]["n_out_of_scope"] == 3
    l2 = row(conn, "leboncoin", "9900000001")
    assert n(conn, "listing_history") == before[0] and n(conn, "listings") == 1
    assert (l2["updated_at"], l2["last_seen_at"], l2["first_seen_at"]) == (before[2], l["last_seen_at"], l["first_seen_at"])


def test_a_better_parser_version_processes_everything_again(conn, cfg, monkeypatch):
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad()], cards=[fx.lbc_card(9900000001)]))
    captures.run(conn, cfg)
    assert captures.pending(conn, cfg) == []
    monkeypatch.setattr(cp, "PARSER_VERSION", cp.PARSER_VERSION + 1)
    assert [r["id"] for r in captures.pending(conn, cfg)] == ["20261112T100000Z-aaaaaaaa"]
    captures.run(conn, cfg)
    assert conn.execute("SELECT parser_version FROM capture_log").fetchone()[0] == cp.PARSER_VERSION and n(conn, "listings") == 1


def test_superseded_captures_are_skipped(conn, cfg):
    put(cfg, fx.lbc_search_doc(ads=None, cards=[fx.lbc_card(9900000001, price="1 600")]))
    put(cfg, fx.lbc_search_doc(ads=None, cards=[fx.lbc_card(9900000001, price="1 500")],
                               cid="20261112T100030Z-abababab", received="2026-11-12T10:00:30Z"))
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.execute("ALTER TABLE captures ADD COLUMN superseded_by TEXT")
    db.execute("UPDATE captures SET superseded_by='20261112T100030Z-abababab' WHERE id='20261112T100000Z-aaaaaaaa'")
    db.commit()
    db.close()
    r = captures.run(conn, cfg)
    assert r["captures"] == 1 and row(conn, "leboncoin", "9900000001")["rent_cc"] == 1500.0
    assert n(conn, "listing_history", "field='rent_cc'") == 1


def test_unreadable_capture_is_reported_and_stays_unprocessed(conn, cfg):
    put(cfg, fx.sl_search_doc())                                                    # nothing in it
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry()], cards=[fx.sl_card("26AAAAAAAAA1")],
                              cid="20261112T093000Z-dddddddd", received="2026-11-12T09:30:00Z"))
    r = captures.run(conn, cfg)
    assert r["captures"] == 2 and len(r["errors"]) == 1 and "no classified" in r["errors"][0]
    assert r["sites"]["seloger"]["n_new"] == 1 and r["runs"][0]["status"] == "ok" and r["runs"][0]["error"]
    assert dash(cfg, "SELECT id FROM captures WHERE processed_at IS NULL") == [("20261112T090000Z-cccccccc",)]
    assert captures.run(conn, cfg)["captures"] == 0                                 # not retried until the parser changes
    assert captures.status(conn, cfg)["errors"][0]["capture_id"] == "20261112T090000Z-cccccccc"


def test_ad_page_overrides_search_and_a_newer_search_only_moves_the_rent(conn, cfg):
    put(cfg, fx.lbc_search_doc(ads=None, cards=[fx.lbc_card(9900000001, tags=("Parking",))]))        # 10:00, card only
    captures.run(conn, cfg)
    l = row(conn, "leboncoin", "9900000001")
    assert l["description"] is None and l["lat"] is None and l["title"] == "Appartement 3 pièces 70 m²"
    assert json.loads(l["photos"]) == [fx.LBC_IMG.format("c99000000010", "image"), fx.LBC_IMG.format("c99000000011", "image")]
    ad = fx.lbc_ad(body="Texte complet.", subject="T3 lumineux centre-ville")
    put(cfg, fx.lbc_ad_doc(ad))                                                                      # 11:00, ad page
    r = captures.run(conn, cfg)
    assert r["sites"]["leboncoin"]["ad_pages"] == 1 and r["sites"]["leboncoin"]["n_changed"] == 1
    l = row(conn, "leboncoin", "9900000001")
    assert (l["description"], l["title"], l["rent_hc"], l["lat"]) == ("Texte complet.", "T3 lumineux centre-ville", 1350.0, 48.7751)
    assert len(json.loads(l["photos"])) == 3 and l["detail_fetched_at"] == "2026-11-12T11:00:00Z"
    assert (l["first_seen_at"], l["last_seen_at"]) == ("2026-11-12T10:00:00Z", "2026-11-12T11:00:00Z")
    raw = json.loads(l["raw_json"])
    assert raw["detail"]["subject"] == "T3 lumineux centre-ville" and raw["search"]["id"] == "9900000001"
    # 12:00: a result card again, with a lower rent: the rent follows, everything else stays the ad page's
    put(cfg, fx.lbc_search_doc(ads=None, cards=[fx.lbc_card(9900000001, price="1 440", drop=True)],
                               cid="20261112T120000Z-eeeeeeee", received="2026-11-12T12:00:00Z"))
    captures.run(conn, cfg)
    l = row(conn, "leboncoin", "9900000001")
    assert (l["rent_cc"], l["rent_hc"], l["charges"]) == (1440.0, 1290.0, 150.0)
    assert (l["description"], l["title"], l["last_seen_at"]) == ("Texte complet.", "T3 lumineux centre-ville", "2026-11-12T12:00:00Z")
    assert len(json.loads(l["photos"])) == 3
    hist = [(h["field"], h["old_value"], h["new_value"]) for h in conn.execute(
        "SELECT * FROM listing_history WHERE field='rent_cc' ORDER BY id")]
    assert hist == [("rent_cc", None, "1500.0"), ("rent_cc", "1500.0", "1440.0")]
    # an OLDER capture processed afterwards (08:00) changes no known field and no date forward
    put(cfg, fx.lbc_search_doc(ads=None, cards=[fx.lbc_card(9900000001, price="1 600")],
                               cid="20261112T080000Z-ffffffff", received="2026-11-12T08:00:00Z"))
    captures.run(conn, cfg)
    l = row(conn, "leboncoin", "9900000001")
    assert (l["rent_cc"], l["first_seen_at"], l["last_seen_at"]) == (1440.0, "2026-11-12T08:00:00Z", "2026-11-12T12:00:00Z")


def test_seloger_ad_page_completes_a_card_listing_and_corrects_an_assumed_price_basis(conn, cfg):
    put(cfg, fx.sl_search_doc(cards=[fx.sl_card("26AAAAAAAAA1", price="1 332")]))                    # 09:00, card only
    captures.run(conn, cfg)
    l = row(conn, "seloger", "26AAAAAAAAA1")
    assert (l["rent_cc"], l["rent_hc"], l["detail_fetched_at"], l["lat"]) == (1332.0, None, None, None)
    assert json.loads(l["raw_json"])["capture"]["extra"]["price_basis"] == "assumed_cc"
    put(cfg, fx.sl_ad_doc(fx.sl_classified(variant="hc")))                                           # 12:00, its ad page
    r = captures.run(conn, cfg)
    assert not r["errors"] and r["sites"]["seloger"]["ad_pages"] == 1 and r["sites"]["seloger"]["n_changed"] == 1
    l = row(conn, "seloger", "26AAAAAAAAA1")
    # the card's price was ASSUMED with charges; the ad page says "plus charges": the amount moves to rent_hc
    assert (l["rent_cc"], l["rent_hc"], l["charges"]) == (None, 1331.92, None)
    assert l["detail_fetched_at"] == "2026-11-12T12:00:00Z" and l["description"].endswith("Chauffage collectif.")
    assert (l["lat"], l["geo_precision_m"], l["dpe"], l["ges"], l["furnished"]) == (48.775123, 250.0, "D", "C", 0)
    raw = json.loads(l["raw_json"])
    assert raw["capture"]["extra"]["price_basis"] == "hc" and raw["capture"]["extra"]["price_basis_was"] == "assumed_cc"
    assert raw["detail"]["id"] == "26AAAAAAAAA1" and raw["capture"]["ad"]["basis"] == "blob" and "SHOULD-NEVER" not in l["raw_json"]
    assert [(h["old_value"], h["new_value"]) for h in conn.execute(
        "SELECT * FROM listing_history WHERE field='rent_cc' ORDER BY id")] == [(None, "1332.0"), ("1332.0", None)]
    one = {x["source_id"]: x for x in load_listings(cfg=cfg)}["26AAAAAAAAA1"]
    assert one["features"]["location"]["basis"] == "blurred" and one["features"]["price"]["basis"] == "rent_hc"
    e = one["energy_cost_detail"]
    assert (e["method"], e["heating_collective"], e["heating_energy"]) == ("annonce", False, "gaz")
    assert export_slim(cfg=cfg)["count"] == 1
    # 13:00: the result card again with another amount: same headline price, still without charges
    put(cfg, fx.sl_search_doc(cards=[fx.sl_card("26AAAAAAAAA1", price="1 300")], cid="20261112T130000Z-abababab",
                              received="2026-11-12T13:00:00Z"))
    captures.run(conn, cfg)
    l = row(conn, "seloger", "26AAAAAAAAA1")
    assert (l["rent_cc"], l["rent_hc"], l["last_seen_at"]) == (None, 1300.0, "2026-11-12T13:00:00Z")
    # a result page whose blob says "plus charges" after a card that assumed "with charges": one field, not both
    put(cfg, fx.sl_search_doc(cards=[fx.sl_card("26AAAAAAAAA7", price="1 800")], cid="20261112T093000Z-cdcdcdcd",
                              received="2026-11-12T09:30:00Z"))
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry("26AAAAAAAAA7", price=1800, label=("+ch", "plus charges"))],
                              cards=[fx.sl_card("26AAAAAAAAA7", price="1 800")], cid="20261112T094000Z-dcdcdcdc",
                              received="2026-11-12T09:40:00Z"))
    captures.run(conn, cfg)
    l7 = row(conn, "seloger", "26AAAAAAAAA7")
    assert (l7["rent_cc"], l7["rent_hc"]) == (None, 1800.0)
    assert "rent_cc" not in json.loads(l7["raw_json"])["capture"]["search"]["record"]
    # reprocessing everything changes nothing
    before = n(conn, "listing_history")
    r = captures.run(conn, cfg, reprocess=True)
    assert not r["errors"] and n(conn, "listing_history") == before and row(conn, "seloger", "26AAAAAAAAA1")["rent_hc"] == 1300.0
    # a challenge page at an ad address: reported, the capture stays unprocessed, the listing untouched
    put(cfg, fx.sl_challenge_doc())
    r = captures.run(conn, cfg)
    assert len(r["errors"]) == 1 and "challenge or block page" in r["errors"][0]
    assert dash(cfg, "SELECT processed_at FROM captures WHERE id='20261112T121000Z-eeeeeeee'") == [(None,)]


def test_search_capture_refreshes_last_seen_only_for_displayed_ads_and_never_removes(conn, cfg):
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry(), fx.sl_entry("26AAAAAAAAA2", keys=(fx.KEY3,))],
                              cards=[fx.sl_card("26AAAAAAAAA1"), fx.sl_card("26AAAAAAAAA2", keys=(fx.KEY3,))]))
    captures.run(conn, cfg)
    # next page of the same tab: the blob is unchanged (stale), the page shows another ad and A1 again
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry(), fx.sl_entry("26AAAAAAAAA2", keys=(fx.KEY3,))],
                              cards=[fx.sl_card("26AAAAAAAAA1"), fx.sl_card("26AAAAAAAAA3", keys=(fx.KEY2,))],
                              cid="20261112T091000Z-99999999", received="2026-11-12T09:10:00Z"))
    r = captures.run(conn, cfg)
    assert r["sites"]["seloger"]["n_new"] == 1
    a1, a2, a3 = (row(conn, "seloger", f"26AAAAAAAAA{i}") for i in (1, 2, 3))
    assert a1["last_seen_at"] == "2026-11-12T09:10:00Z"                  # displayed again: still online
    assert a2["last_seen_at"] == "2026-11-12T09:00:00Z"                  # only in the stale blob: no evidence
    assert a3["first_seen_at"] == "2026-11-12T09:10:00Z"
    assert {x["status"] for x in (a1, a2, a3)} == {"active"} and a2["missing_since"] is None and a2["miss_count"] == 0
    assert json.loads(a1["raw_json"])["capture"]["search"]["capture_id"] == "20261112T091000Z-99999999"
    assert json.loads(a2["raw_json"])["capture"]["search"]["capture_id"] == "20261112T090000Z-cccccccc"
    assert a1["surface"] == 68.42                                         # the card's rounded value did not replace it
    assert json.loads(a1["raw_json"])["search"]["rawData"]["offererMarketingKey"] == "T-100"         # blob object kept


def test_capture_completes_a_listing_created_by_an_alert_email(conn, cfg):
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('leboncoin', '2026-11-11T08:00:00Z')").lastrowid
    lid, _ = upsert_listing(conn, run_id, "2026-11-11T08:00:00Z", "leboncoin", "9900000001",
                            {"url": "https://www.leboncoin.fr/ad/locations/9900000001", "title": "Appartement 3 pièces",
                             "rent_cc": 1550.0, "city": "Trappes", "postal_code": "78190"},
                            {"mail": {"mail_ids": [3], "draft": {}}})
    # SeLoger: the e-mail gave no ad address, only a picture -> placeholder id
    pid, _ = upsert_listing(conn, run_id, "2026-11-11T08:00:00Z", "seloger", f"img-{fx.KEY2}",
                            {"url": "https://click.by.seloger.com/?qs=opaque", "rent_cc": 1500.0, "city": "Trappes",
                             "postal_code": "78190", "thumbnail_url": fx.SL_IMG.format(fx.KEY2)},
                            {"mail": {"mail_ids": [4], "draft": {}}})
    conn.commit()
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad()], cards=[fx.lbc_card(9900000001)]))
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry()], cards=[fx.sl_card("26AAAAAAAAA1")]))
    r = captures.run(conn, cfg)
    assert r["sites"]["leboncoin"]["n_changed"] == 1 and r["sites"]["seloger"]["n_changed"] == 1 and n(conn, "listings") == 2
    l = row(conn, "leboncoin", "9900000001")
    assert l["id"] == lid and (l["rent_cc"], l["surface"], l["first_seen_at"], l["last_seen_at"]) == (
        1500.0, 70.0, "2026-11-11T08:00:00Z", "2026-11-12T10:00:00Z")
    raw = json.loads(l["raw_json"])
    assert raw["mail"]["mail_ids"] == [3] and raw["capture"]["search"]["basis"] == "blob+html"
    s = row(conn, "seloger", "26AAAAAAAAA1")
    assert s["id"] == pid and s["url"].endswith("/26AAAAAAAAA1") and s["first_seen_at"] == "2026-11-11T08:00:00Z"
    assert row(conn, "seloger", f"img-{fx.KEY2}") is None and s["rent_cc"] == 1450.0
    # and the other way round: a later e-mail about that picture names the captured ad, and only moves its rent
    assert mail.resolve_placeholder(conn, "seloger", f"img-{fx.KEY1}") == "26AAAAAAAAA1"
    assert mail.resolve_placeholder(conn, "seloger", "img-00000000-0000-4000-8000-000000000000").startswith("img-")


def test_collect_runs_the_captures_step_and_survives_its_failure(conn, cfg, monkeypatch):
    cfg.raw["collect"]["sources"] = ["captures"]
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad()], cards=[fx.lbc_card(9900000001)]))
    assert collect(cfg, None) == 0 and n(conn, "listings", "source='leboncoin'") == 1
    assert collect(cfg, "captures") == 0                                  # nothing waiting is not a failure
    monkeypatch.setattr(captures, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    cfg.raw["collect"]["sources"] = ["captures", "mail"]
    monkeypatch.setattr(mail, "open_mailbox", lambda cfg: (_ for _ in ()).throw(mail.MailError("no mailbox in tests")))
    assert collect(cfg, None) in (0, 1)                                   # no exception reaches the caller


# ---- pictures: block-list, uploaded files ---------------------------------------------------------------------
@pytest.mark.parametrize("url, is_blocked", [
    ("https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb.jpg?rule=ad-image", True),
    ("https://www.leboncoin.fr/x.png", True), ("https://v.seloger.com/s/width/800/visuels/1.jpg", True),
    ("https://cdnihddipa.cloudimg.io/a/b/c/d/x.jpg?ci_seal=1", True), ("https://image.by.seloger.com/x.png", True),
    ("https://cdn.pap.fr/photos/x.jpg", True), ("https://www.pap.fr/x.jpg", True), ("http://IMG.LEBONCOIN.FR./x.jpg", True),
    ("https://evil.example/leboncoin.fr/x.jpg", False), ("https://cutjhqvjma.cloudimg.io/v7/x.jpg", False),
    ("https://file.bienici.com/photo/x.jpg", False), ("https://pap.fr.example.org/x.jpg", False),
    ("https://notpap.fr/x.jpg", False), ("not a url", True), ("", True)])
def test_host_block_list(url, is_blocked):
    assert photosrc.blocked(url) is is_blocked
    assert photohash.blocked(url) is is_blocked                           # one list for enrich and the fingerprints


class Session:
    def __init__(self):
        self.asked = []

    def get(self, url, **kw):
        self.asked.append(url)

        class R:
            status_code = 200

            def iter_content(self, n):
                yield picture(3)

            def close(self):
                pass
        return R()


def test_photo_cache_never_requests_a_blocked_host(cfg):
    s = Session()
    quoted = {"id": 501, "source": "jinka", "photos": ["https://cdn.pap.fr/a.jpg", "https://img.example/ok.jpg",
                                                       "https://img.leboncoin.fr/b.jpg", "https://cdnihddipa.cloudimg.io/c.jpg"]}
    files = enrich.cache_photos(cfg, quoted, session=s, sleep=lambda x: None)
    assert s.asked == ["https://img.example/ok.jpg"] and [f.name for f in files] == ["photo_2.jpg"]
    manifest = json.loads((files[0].parent / "manifest.json").read_text())
    assert list(manifest) == ["https://img.example/ok.jpg"]              # the blocked ones are not even recorded
    # a listing of a capture source is never downloaded, whatever host its pictures are on
    for source in ("leboncoin", "seloger", "pap"):
        l = {"id": 502, "source": source, "source_id": "x1", "photos": ["https://img.example/other.jpg", fx.LBC_IMG.format("p1", "image")]}
        assert enrich.cache_photos(cfg, l, session=s, sleep=lambda x: None) == []
    assert s.asked == ["https://img.example/ok.jpg"]
    assert not (Path(cfg.raw["enrich"]["photo_dir"]) / "502").exists()


def test_enrich_runs_on_capture_listings_without_any_download(conn, cfg, monkeypatch):
    import requests
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    put(cfg, fx.lbc_ad_doc(fx.lbc_ad(body="Bel appartement refait à neuf, parquet. Séjour lumineux, cuisine séparée, deux chambres au calme.")))
    captures.run(conn, cfg)
    seen = {}

    def call(cfg_, prompt, workdir, mode="full"):
        seen["prompt"] = prompt
        import test_enrich
        return enrich.CallResult(structured=test_enrich.good_answer(), tools_used=["StructuredOutput"])
    r = enrich.run(conn, cfg, call=call)
    assert r == {"selected": 1, "ok": 1, "failed": 0, "stopped": None}
    assert "No photo is available" in seen["prompt"] and "Bel appartement refait" in seen["prompt"]
    assert conn.execute("SELECT photos_given FROM enrichments").fetchone()[0] == 0


def test_uploaded_pictures_feed_read_layer_fingerprints_and_reenrichment(conn, cfg):
    put(cfg, fx.lbc_ad_doc(fx.lbc_ad(body="Bel appartement de trois pièces, séjour lumineux, cuisine séparée et deux chambres au calme.")))
    put(cfg, fx.lbc_ad_doc(fx.lbc_ad(9900000002, body="Autre appartement, autre immeuble, autre texte : quatre pièces en rez-de-jardin avec garage et cave."),
                           cid="20261112T111000Z-12121212", received="2026-11-12T11:10:00Z"))
    r = captures.run(conn, cfg)
    assert r["photos"] == {"with_photos": 0, "to_fingerprint": [], "to_enrich": []}
    a, b = row(conn, "leboncoin", "9900000001"), row(conn, "leboncoin", "9900000002")
    import test_enrich
    calls = []

    def call(cfg_, prompt, workdir, mode="full"):
        calls.append(prompt)
        return enrich.CallResult(structured=test_enrich.good_answer(), tools_used=["StructuredOutput"])
    assert enrich.run(conn, cfg, call=call)["ok"] == 2 and enrich.run(conn, cfg, call=call)["selected"] == 0
    stats = photohash.hash_pending(conn, cfg, fetch=True, cache=lambda *a, **k: (_ for _ in ()).throw(AssertionError("download")),
                                   sleep=lambda s: None)
    assert stats["hashed"] == 0 and stats["fetched_listings"] == 0 and photohash.pending(conn, 6, cfg) == []
    one = {x["source_id"]: x for x in load_listings(cfg=cfg)}["9900000001"]
    assert one["photos_origin"] == "remote" and one["photos"][0].startswith("https://img.leboncoin.fr/")

    # the owner's browser uploads the pictures of A (2 gallery pictures + a thumbnail, plus junk entries)
    folder = upload(cfg, "leboncoin", "9900000001", seeds=(1, 2))
    index = json.loads((folder / "index.json").read_text())
    index += [{"url": "x", "file": "../../../etc/passwd", "order": 0, "kind": "gallery"},
              {"url": "x", "file": "missing.jpg", "order": 1, "kind": "gallery"},
              {"url": "t", "file": index[0]["file"], "order": 9, "kind": "thumb"}]
    (folder / "index.json").write_text(json.dumps(index))
    local = photosrc.local_photos(cfg, "leboncoin", "9900000001")
    assert [p["file"] for p in local] == [f"{1:016x}.jpg", f"{2:016x}.jpg"]
    assert photosrc.local_photos(cfg, "leboncoin", "../9900000001") == [] and photosrc.local_photos(cfg, "bienici", "9900000001") == []
    rels = [f"api/capture/photo/leboncoin/9900000001/{1:016x}.jpg", f"api/capture/photo/leboncoin/9900000001/{2:016x}.jpg"]
    # read layer: local pictures first, the sites' URLs kept apart
    one = {x["source_id"]: x for x in load_listings(cfg=cfg)}["9900000001"]
    assert one["photos"] == rels and one["photos_origin"] == "captured" and len(one["photos_remote"]) == 3
    slim = {x["source_id"]: x for x in export_slim(cfg=cfg)["listings"]}["9900000001"]
    assert slim["photos"] == rels and slim["photo_count"] == 2 and "photos_remote" not in slim
    assert load_listings(cfg.db_path)[0]["photos_origin"] in ("remote", "captured")        # without a config: no error
    # the captures step notices: fingerprints to refresh, listing to enrich again
    r = captures.run(conn, cfg)
    assert r["photos"] == {"with_photos": 1, "to_fingerprint": [a["id"]], "to_enrich": [a["id"]]}
    stats = photohash.hash_pending(conn, cfg, fetch=False)
    assert stats["hashed"] == 2
    assert [tuple(x) for x in conn.execute("SELECT idx, url, phash IS NOT NULL FROM photo_hashes WHERE listing_id=? ORDER BY idx",
                                           (a["id"],))] == [(0, rels[0], 1), (1, rels[1], 1)]
    assert captures.run(conn, cfg)["photos"]["to_fingerprint"] == [] and photohash.pending(conn, 6, cfg) == []
    # enrich: only A again, with copies of the uploaded files inside its own folder (the CLI reads nowhere else)
    calls.clear()
    todo = enrich.select_listings(conn, cfg)
    assert [l["id"] for l in todo] == [a["id"]]
    assert enrich.run(conn, cfg, call=call)["ok"] == 1
    work = Path(cfg.raw["enrich"]["photo_dir"]) / str(a["id"])
    assert sorted(p.name for p in work.glob("captured_*")) == ["captured_1.jpg", "captured_2.jpg"]
    assert f"photo 1: {work / 'captured_1.jpg'}" in calls[0] and "No photo is available" not in calls[0]
    assert conn.execute("SELECT photos_given FROM enrichments WHERE listing_id=?", (a["id"],)).fetchone()[0] == 2
    assert enrich.select_listings(conn, cfg) == [] and captures.run(conn, cfg)["photos"]["to_enrich"] == []
    assert b["id"] not in [l["id"] for l in todo]
    # a changed remote URL list alone (another result card) never re-enriches a capture listing
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps([fx.LBC_IMG.format("zz", "image")]), b["id"]))
    conn.commit()
    assert enrich.select_listings(conn, cfg) == []


# ---- SeLoger alert e-mails (structure of the real ones; invented ads) --------------------------------------------
def sl_mail(blocks, real_urls=""):
    body = "".join(
        f'<table><tr><th><table><tr><td Background="{fx.SL_IMG.format(key)}&h=370&w=500">'
        f'<a href="https://click.by.seloger.com/?qs=TOKEN{i}" name="adimage{sfx}"><img src="https://image.by.seloger.com/lib/x.png"></a>'
        f'</td></tr></table></th><th><table>'
        f'<tr><td><a href="https://click.by.seloger.com/?qs=TOKEN{i}" name="adprice{sfx}"><span><strong>{price} €/mois </strong></span>'
        f'<span>{label}</span></a>{extra}</td></tr>'
        f'<tr><td><a href="https://click.by.seloger.com/?qs=TOKEN{i}" name="adtype{sfx}"><strong>{kind}</strong></a></td></tr>'
        f'<tr><td><a href="https://click.by.seloger.com/?qs=TOKEN{i}" name="adcriteria{sfx}">{crit}</a></td></tr>'
        f'<tr><td><a href="https://click.by.seloger.com/?qs=TOKEN{i}" name="adlocation{sfx}"> {loc} </a></td></tr>'
        f'<tr><td><span><a href="https://click.by.seloger.com/?qs=BTN{i}" name="adbutton{sfx}">Voir l\'annonce</a></span></td></tr>'
        f'</table></th></tr></table>'
        for i, (sfx, key, price, label, extra, kind, crit, loc) in enumerate(blocks))
    html = (f'<html><body><a href="https://click.by.seloger.com/?qs=LOGO" name="logo"><img src="https://image.by.seloger.com/l.png"></a>'
            f'{body}{real_urls}<a href="https://click.by.seloger.com/?qs=UNSUB" name="footer_unsubscribe">x</a></body></html>')
    m = email.message.EmailMessage(policy=email.policy.default)
    m["From"] = "SeLoger <annonces@alertes.seloger.com>"
    m["Subject"] = "2 nouvelles annonces : test"
    m["Date"] = "Thu, 12 Nov 2026 13:08:17 +0000"
    m.set_content("texte")
    m.add_alternative(html, subtype="html")
    return email.message_from_bytes(m.as_bytes(), policy=email.policy.default)


def test_seloger_alert_emails_real_structure():
    msg = sl_mail([("1_2", fx.KEY1, "1 450", "charges comprises", "", "Appartement À Louer", "4 pièces &middot; 77,08 m²",
                    "Centre-Ville, Trappes (78190)"),
                   ("2_2", fx.KEY2, "1 332", "charges comprises", "", "APARTMENT", "3 pièces &middot; 2 chambres &middot; 66 m²",
                    "Chatou (78400)")])
    assert mail.classify_message(msg) == "seloger_alert"
    a, b = mail.parse("seloger_alert", msg)
    assert (a.external_id, a.url) == (f"img-{fx.KEY1}", "https://click.by.seloger.com/?qs=BTN0")
    assert (a.price, a.price_basis, a.surface, a.rooms, a.city, a.postal_code, a.district, a.property_type) == (
        1450.0, "cc", 77.08, 4, "Trappes", "78190", "Centre-Ville", "flat")
    assert a.thumbnail == fx.SL_IMG.format(fx.KEY1) and a.title == "Appartement À Louer"
    assert (b.rooms, b.bedrooms, b.surface, b.city, b.district, b.title, b.property_type) == (3, 2, 66.0, "Chatou", None, None, "flat")
    assert a.record()["rent_cc"] == 1450.0 and a.record()["address"] == "Centre-Ville"
    # price drop: one block without suffix... the ad's own address only in an Outlook conditional comment
    real = ('<!--[if mso]><v:rect href="https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/'
            '26AAAAAAAAA1?utm_source=crm&amp;utm_term=1_1"></v:rect><![endif]-->')
    drop = sl_mail([("1_1", fx.KEY3, "2 000", "", '<span><a href="https://click.by.seloger.com/?qs=P" name="adpricechange1_1">'
                     '<s>2 100 €</s> &#8600;&nbsp;5%</a></span>', "PRESQUE UNE MAISON....", "5 pièces &middot; 106 m²",
                     "Centre, Trappes (78190)")], real)
    d, = mail.parse("seloger_alert", drop)
    assert d.external_id == "26AAAAAAAAA1" and d.url.endswith("/trappes-78190/26AAAAAAAAA1") and "utm" not in d.url
    assert (d.price, d.price_basis, d.property_type, d.rooms) == (2000.0, None, None, 5)       # 2 100 is the old price
    # a message of the site without ad block keeps the generic behaviour
    plain = sl_mail([])
    assert mail.parse("seloger_alert", plain) == []


def test_seloger_alert_is_stored_under_a_placeholder_then_adopted_by_a_capture(conn, cfg, tmp_path):
    from test_mail import FakeMailbox
    msg = sl_mail([("1_1", fx.KEY2, "1 500", "charges comprises", "", "Appartement À Louer", "3 pièces &middot; 68 m²",
                    "Centre-Ville, Trappes (78190)")])
    box = FakeMailbox({"INBOX": (1, {1: msg.as_bytes()}), "Spam": (1, {})})
    r = mail.poll(conn, cfg, mailbox=box, now_fn=lambda: "2026-11-11T08:00:00Z")
    assert r["listings"]["seloger"]["n_new"] == 1
    l = row(conn, "seloger", f"img-{fx.KEY2}")
    assert l["url"].startswith("https://click.by.seloger.com/") and l["rent_cc"] == 1500.0 and l["photos"] in (None, "[]")
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry()], cards=[fx.sl_card("26AAAAAAAAA1")]))
    captures.run(conn, cfg)
    assert n(conn, "listings") == 1
    s = row(conn, "seloger", "26AAAAAAAAA1")
    assert s["id"] == l["id"] and s["first_seen_at"] == "2026-11-11T08:00:00Z" and "click.by" not in s["url"]
    # reparse of the mailbox: the same picture now names the captured ad; nothing is duplicated, its text is kept
    mail.poll(conn, cfg, reparse=True, now_fn=lambda: "2026-11-12T15:00:00Z")
    assert n(conn, "listings") == 1 and row(conn, "seloger", "26AAAAAAAAA1")["description"].startswith("Réf. T-100")
    assert row(conn, "seloger", "26AAAAAAAAA1")["url"].endswith("/26AAAAAAAAA1")


def digest_mail():
    raw = (Path(__file__).parent / "fixtures" / "mail" / "seloger_digest.eml").read_bytes()
    return raw, email.message_from_bytes(raw, policy=email.policy.default)


KEY4 = "11111111-2222-4333-8444-555555555554"


def test_seloger_digest_alert_one_draft_per_block():
    """Digest "N annonces correspondant à votre recherche": the anchor names end with `&ssa_id=<saved search>`."""
    _, msg = digest_mail()
    assert mail.classify_message(msg) == "seloger_alert"
    res = mail.parse_report("seloger_alert", msg)
    assert res.problem is None and len(res.drafts) == 4
    a, b, c, d = res.drafts
    assert [x.external_id for x in res.drafts] == [f"img-{fx.KEY1}", f"img-{fx.KEY3}", f"img-{KEY4}",
                                                   "img-11111111-2222-4333-8444-555555555555"]
    assert a.url == "https://click.by.seloger.com/?qs=SYNTHETICBTN1" and a.thumbnail == fx.SL_IMG.format(fx.KEY1)
    assert (a.price, a.price_basis, a.surface, a.rooms, a.bedrooms, a.city, a.postal_code, a.district, a.agency) == (
        1450.0, "cc", 68.4, 3, None, "Trappes", "78190", "Centre-Ville", None)
    assert a.title == "Trappes centre / 3 pièces balcon 68m2" and a.property_type is None
    # "plus charges": the rent without charges
    assert (b.price, b.price_basis, b.district, b.city, b.property_type) == (1332.0, "hc", None, "Trappes", "flat")
    assert b.record()["rent_hc"] == 1332.0 and "rent_cc" not in b.record()
    assert (c.city, c.postal_code, c.surface, c.rooms) == ("Chatou", "78400", 78.38, 4)
    assert (d.property_type, d.city, d.district, d.price) == ("house", "Le Vésinet", "Le Parc", 2100.0)
    # a block the parser cannot see is said, not silently lost
    html, text = mail.bodies(msg)
    cut = email.message.EmailMessage(policy=email.policy.default)
    cut["From"], cut["Subject"] = msg["From"], msg["Subject"]
    cut.set_content(text)
    cut.add_alternative(html.replace("adprice3_4", "xxprice3_4").replace("adlocation3_4", "xxlocation3_4"), subtype="html")
    res = mail.parse_report("seloger_alert", email.message_from_bytes(cut.as_bytes(), policy=email.policy.default))
    assert len(res.drafts) == 3 and res.problem == "3 ad block(s) found, 4 announced"


def test_seloger_partner_alert_names_the_agency():
    msg = sl_mail([("", fx.KEY1, "1 450", "charges comprises", "", "Appartement À Louer", "3 pièces &middot; 68 m²",
                    "Trappes (78190)")])
    msg.replace_header("Subject", "AGENCE TEST vous adresse ses dernières exclusivités")
    d, = mail.parse("seloger_alert", msg)
    assert d.agency == "AGENCE TEST" and d.record()["agency_name"] == "AGENCE TEST"


def test_seloger_digest_merges_with_captured_ads_and_placeholders_are_adopted(conn, cfg):
    from test_mail import FakeMailbox
    # two of the four ads were already captured in the browser (their galleries hold the e-mail's pictures)
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry(), fx.sl_entry("26AAAAAAAAA2", price=1332, keys=(fx.KEY3,))],
                              cards=[fx.sl_card("26AAAAAAAAA1"), fx.sl_card("26AAAAAAAAA2", price="1 332", keys=(fx.KEY3,))]))
    captures.run(conn, cfg)
    assert n(conn, "listings") == 2
    before = row(conn, "seloger", "26AAAAAAAAA2")
    raw, _ = digest_mail()
    r = mail.poll(conn, cfg, mailbox=FakeMailbox({"INBOX": (1, {1: raw}), "Spam": (1, {})}),
                  now_fn=lambda: "2026-11-12T15:00:00Z")
    assert r["listings"]["seloger"]["n_new"] == 2 and r["unparsed_alerts"] == {}
    assert n(conn, "listings") == 4 and n(conn, "listings", "source_id LIKE 'img-%'") == 2
    assert conn.execute("SELECT n_listings, n_stored, error FROM mail_messages").fetchone()[:] == (4, 4, None)
    assert mail.mail_status(conn)["unparsed_alerts_total"] == 0
    for key in (fx.KEY1, fx.KEY3):                      # no second row for an ad known from a capture
        assert row(conn, "seloger", f"img-{key}") is None
    a = row(conn, "seloger", "26AAAAAAAAA1")
    assert a["url"].endswith("/26AAAAAAAAA1") and a["description"].startswith("Réf. T-100") and len(json.loads(a["photos"])) == 2
    assert json.loads(a["raw_json"])["mail"]["mail_ids"] == [1]
    # the e-mail's "plus charges" rent is not written beside the rent the capture gave
    b = row(conn, "seloger", "26AAAAAAAAA2")
    assert (b["rent_cc"], b["rent_hc"]) == (before["rent_cc"], before["rent_hc"])
    p = row(conn, "seloger", f"img-{KEY4}")
    assert p["url"] == "https://click.by.seloger.com/?qs=SYNTHETICBTN3" and (p["rent_cc"], p["city"]) == (1600.0, "Chatou")
    assert p["thumbnail_url"] == fx.SL_IMG.format(KEY4) and p["photos"] in (None, "[]")
    # later the owner's browser shows that ad: the e-mail's row takes its id and address
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry("26AAAAAAAAA3", price=1600, city="Chatou", zipcode="78400", keys=(KEY4,))],
                              cards=[fx.sl_card("26AAAAAAAAA3", price="1 600", keys=(KEY4,), address="Gare, Chatou (78400)")],
                              cid="20261112T160000Z-dddddddd", received="2026-11-12T16:00:00Z"))
    captures.run(conn, cfg)
    s = row(conn, "seloger", "26AAAAAAAAA3")
    assert n(conn, "listings") == 4 and row(conn, "seloger", f"img-{KEY4}") is None
    assert s["id"] == p["id"] and s["first_seen_at"] == p["first_seen_at"] and s["url"].endswith("/26AAAAAAAAA3")
    # and a reparse of the mailbox duplicates nothing
    mail.poll(conn, cfg, reparse=True, now_fn=lambda: "2026-11-12T17:00:00Z")
    assert n(conn, "listings") == 4 and n(conn, "listings", "source_id LIKE 'img-%'") == 1


# ---- 2026-11-13: uploaded gallery files that are not pictures of the ad (SeLoger, extension before 0.4.0) -------------
FOREIGN = ["99999999-0000-4000-8000-%012d" % i for i in range(4)]      # picture keys of OTHER ads (similar-ads carousel)


def sl_upload(cfg, sid, urls, kinds=None):
    """Uploaded files of a SeLoger ad whose index names these original addresses (one distinct picture each)."""
    folder = Path(cfg.raw["captures"]["dir"]) / "photos" / "seloger" / sid
    folder.mkdir(parents=True, exist_ok=True)
    index = []
    for i, url in enumerate(urls):
        name = f"{i + 1:016x}.jpg"
        (folder / name).write_bytes(picture(100 + i))
        index.append({"url": url, "file": name, "order": i, "kind": (kinds or {}).get(i, "gallery"), "width": 320, "height": 240,
                      "bytes": 1, "received_at": "2026-11-12T12:30:00Z"})
    (folder / "index.json").write_text(json.dumps(index))
    return folder


def test_foreign_gallery_uploads_never_count_as_the_ads_pictures(conn, cfg):
    sid = "26AAAAAAAAA1"
    put(cfg, fx.sl_ad_doc())                                 # the ad page: its own gallery is KEY1..KEY3 (mms.seloger.com)
    captures.run(conn, cfg)
    l = row(conn, "seloger", sid)
    own = json.loads(l["photos"])
    assert photosrc.own_keys("seloger", l["photos"]) == {fx.KEY1, fx.KEY2, fx.KEY3} == photosrc.own_keys("seloger", own)
    assert photosrc.own_keys("leboncoin", l["photos"]) is None and photosrc.own_keys("seloger", "[]") is None
    assert photosrc.own_keys("seloger", "not json") is None and photosrc.own_keys("seloger", None) is None
    # what the old extension uploaded: 3 pictures of other ads as "gallery", plus the result-card thumbnail of the ad
    folder = sl_upload(cfg, sid, [fx.SL_IMG.format(k) for k in FOREIGN[:3]] + [fx.SL_IMG.format(fx.KEY1) + "&w=626&h=470"], kinds={3: "thumb"})
    assert len(photosrc.local_photos(cfg, "seloger", sid)) == 3                       # without the ad's keys: nothing can be told apart
    guarded = photosrc.local_photos(cfg, "seloger", sid, photos=l["photos"])
    assert [(p["kind"], p["file"]) for p in guarded] == [("thumb", f"{4:016x}.jpg")]    # ... with them: only its own thumbnail is left
    thumb_rel = f"api/capture/photo/seloger/{sid}/{4:016x}.jpg"
    # read layer, enrichment input, fingerprints: none of them sees the foreign files
    one = {x["source_id"]: x for x in load_listings(cfg=cfg)}[sid]
    assert one["photos"] == [thumb_rel] and one["photos_origin"] == "captured" and one["photos_remote"] == own
    full = dict(l, photos=own)
    assert enrich.local_names(cfg, full) == [f"{4:016x}.jpg"]
    work = Path(cfg.raw["enrich"]["photo_dir"]) / str(l["id"])
    assert [p.name for p in enrich.cache_photos(cfg, {**full, "id": l["id"]})] == ["captured_1.jpg"]
    assert (work / "captured_1.jpg").read_bytes() == (folder / f"{4:016x}.jpg").read_bytes()
    assert captures.photo_state(conn, cfg)["to_fingerprint"] == [l["id"]]
    photohash.hash_pending(conn, cfg, fetch=False)
    assert [r[0] for r in conn.execute("SELECT url FROM photo_hashes WHERE listing_id=?", (l["id"],))] == [thumb_rel]
    from appart import dupreview
    var = Path(cfg.raw["captures"]["dir"]).parent
    if (var / "captures").resolve() == Path(cfg.raw["captures"]["dir"]).resolve():
        assert [p["rel"] for p in dupreview.local_photos(var, "seloger", sid, l["id"], photos=own)] == [thumb_rel]

    # an ad with ONLY foreign uploads has no captured picture at all: the site's own addresses are shown again
    (folder / "index.json").write_text(json.dumps(json.loads((folder / "index.json").read_text())[:3]))
    one = {x["source_id"]: x for x in load_listings(cfg=cfg)}[sid]
    assert one["photos"] == own and one["photos_origin"] == "remote"
    assert enrich.local_names(cfg, full) == [] and enrich.cache_photos(cfg, {**full, "id": l["id"]}) == []
    assert not list(work.glob("captured_*"))                                            # the stale copy given to the model is gone
    assert [x["id"] for x in photohash.pending(conn, 6, cfg)] == [l["id"]]
    photohash.hash_pending(conn, cfg, fetch=False)
    assert photohash.pending(conn, 6, cfg) == []
    assert conn.execute("SELECT COUNT(*) FROM photo_hashes WHERE listing_id=? AND phash IS NOT NULL", (l["id"],)).fetchone()[0] == 0
    # the ad's own gallery, once uploaded by the new extension (same keys, mms.seloger.com), is its gallery — in order
    sl_upload(cfg, sid, [fx.SL_IMG.format(FOREIGN[0]), fx.SL_AD_IMG.format(fx.KEY2), fx.SL_AD_IMG.format(fx.KEY1)])
    assert [p["file"] for p in photosrc.local_photos(cfg, "seloger", sid, photos=l["photos"])] == [f"{2:016x}.jpg", f"{3:016x}.jpg"]


def test_clean_photos_is_a_dry_run_first_then_moves_the_foreign_files_aside(conn, cfg, capsys):
    put(cfg, fx.sl_ad_doc())
    put(cfg, fx.sl_search_doc(entries=[fx.sl_entry("26AAAAAAAAA2")], cards=[fx.sl_card("26AAAAAAAAA2")],
                              cid="20261112T090500Z-cccccccd", received="2026-11-12T09:05:00Z"))
    put(cfg, fx.lbc_ad_doc(fx.lbc_ad()))
    captures.run(conn, cfg)
    a = row(conn, "seloger", "26AAAAAAAAA1")
    fa = sl_upload(cfg, "26AAAAAAAAA1", [fx.SL_IMG.format(FOREIGN[0]), fx.SL_AD_IMG.format(fx.KEY2), fx.SL_IMG.format(FOREIGN[1]),
                                         fx.SL_IMG.format(fx.KEY1) + "&w=626&h=470"], kinds={3: "thumb"})
    fb = sl_upload(cfg, "26AAAAAAAAA2", [fx.SL_IMG.format(FOREIGN[2]), fx.SL_IMG.format(FOREIGN[3])])     # known from a result card only
    fc = sl_upload(cfg, "26ZZZZZZZZZ9", [fx.SL_IMG.format(FOREIGN[2])])                                  # no such listing
    fl = upload(cfg, "leboncoin", "9900000001")                                                        # leboncoin, the ad's own p1, p2: kept
    before = {f: sorted(p.name for p in f.iterdir()) for f in (fa, fb, fc, fl)}
    b_keys = photosrc.own_keys("seloger", row(conn, "seloger", "26AAAAAAAAA2")["photos"])
    dry = captures.clean_photos(conn, cfg)
    assert {f: sorted(p.name for p in f.iterdir()) for f in before} == before, "a dry run changes nothing"
    assert dry["applied"] is False and dry["ads"] == 4 and dry["no_listing"] == 1
    assert dry["rejected"] == 2 + (2 if b_keys else 0) and a["id"] in dry["listing_ids"]
    busy = captures.clean_photos(conn, cfg, apply=True)                                 # the dashboard wrote these folders just now
    assert busy["busy"] > 0 and busy["ads_changed"] == 0 and busy["rejected"] == 0 and {f: sorted(p.name for p in f.iterdir()) for f in before} == before
    import os
    for f in before:
        os.utime(f / "index.json", (1_700_000_000, 1_700_000_000))
    done = captures.clean_photos(conn, cfg, apply=True, now_fn=lambda: "2026-11-13T00:00:00Z")
    assert {k: v for k, v in done.items() if k != "applied"} == {k: v for k, v in dry.items() if k != "applied"} and done["applied"] is True
    assert sorted(p.name for p in fa.iterdir()) == [f"{2:016x}.jpg", f"{4:016x}.jpg", "index.json", "rejected"]
    assert sorted(p.name for p in (fa / "rejected").iterdir()) == [f"{1:016x}.jpg", f"{3:016x}.jpg", "index.json"]
    kept = json.loads((fa / "index.json").read_text())
    assert [(it["file"], it["kind"]) for it in kept] == [(f"{2:016x}.jpg", "gallery"), (f"{4:016x}.jpg", "thumb")]
    rej = json.loads((fa / "rejected" / "index.json").read_text())
    assert [(it["file"], it["rejected_at"]) for it in rej] == [(f"{1:016x}.jpg", "2026-11-13T00:00:00Z"), (f"{3:016x}.jpg", "2026-11-13T00:00:00Z")]
    assert all(FOREIGN[i] in it["url"] and it["reason"] for i, it in zip((0, 1), rej))
    assert sorted(p.name for p in fc.iterdir()) == before[fc] and sorted(p.name for p in fl.iterdir()) == before[fl]
    assert (done["kept_gallery"], done["left_without_gallery"]) == (1 + 2, 1 if b_keys else 0)
    assert [p["file"] for p in photosrc.local_photos(cfg, "seloger", "26AAAAAAAAA1", photos=a["photos"])] == [f"{2:016x}.jpg"]
    os.utime(fa / "index.json", (1_700_000_000, 1_700_000_000))
    again = captures.clean_photos(conn, cfg, apply=True)
    assert again["rejected"] == 0 and again["ads_changed"] == 0                         # idempotent
    assert len(json.loads((fa / "rejected" / "index.json").read_text())) == 2


def test_leboncoin_ad_without_any_picture_never_gets_the_pictures_of_the_similar_ads(conn, cfg):
    """Seen on the real captures: an ad with no picture ("Recherche maison à louer") — the old extension uploaded the
    pictures of the similar ads shown under it. The ad's list is only trusted once its page is merged."""
    ad = fx.lbc_ad(9900000007)
    ad["images"] = {"nb_images": 0}
    put(cfg, fx.lbc_ad_doc(ad, cid="20261112T113000Z-bbbbbbb7", received="2026-11-12T11:30:00Z"))
    put(cfg, fx.lbc_search_doc(ads=[fx.lbc_ad(9900000008)], cards=[fx.lbc_card(9900000008)]))      # known from a result page only
    captures.run(conn, cfg)
    a, b = row(conn, "leboncoin", "9900000007"), row(conn, "leboncoin", "9900000008")
    assert json.loads(a["photos"] or "[]") == [] and a["detail_fetched_at"] and not b["detail_fetched_at"]
    assert photosrc.own_keys("leboncoin", a["photos"], ad_seen=True) == set() and photosrc.own_keys("leboncoin", b["photos"]) is None
    assert photosrc.own_keys("leboncoin", [fx.LBC_IMG.format("p1", "image"), "https://img.leboncoin.fr/api/v1/lbcpb1/images/82/2f/c7/"
                                           "822fc7ffaad48f6d3f03f0ade1a84f7feadefe31.jpg?rule=ad-large"], ad_seen=True) == {
        "p1", "822fc7ffaad48f6d3f03f0ade1a84f7feadefe31"}
    fa = upload(cfg, "leboncoin", "9900000007", seeds=(71, 72))
    fb = upload(cfg, "leboncoin", "9900000008", seeds=(81, 2))        # p81 is not in its card's list, but nothing is trusted yet
    by = {x["source_id"]: x for x in load_listings(cfg=cfg)}
    assert by["9900000007"]["photos"] == [] and by["9900000007"]["photos_origin"] is None
    assert len(by["9900000008"]["photos"]) == 2 and by["9900000008"]["photos_origin"] == "captured"
    assert enrich.local_names(cfg, dict(a)) == [] and len(enrich.local_names(cfg, dict(b))) == 2
    import os
    for f in (fa, fb):
        os.utime(f / "index.json", (1_700_000_000, 1_700_000_000))
    done = captures.clean_photos(conn, cfg, apply=True)
    assert (done["rejected"], done["ads_changed"], done["no_keys"], done["left_without_photo"]) == (2, 1, 1, 1)
    assert sorted(p.name for p in (fa / "rejected").iterdir()) == [f"{71:016x}.jpg", f"{72:016x}.jpg", "index.json"]
    assert not (fb / "rejected").exists()
