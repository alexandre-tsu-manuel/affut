"""Synthetic captures with the structure of the real ones (leboncoin `__NEXT_DATA__`, seloger `__UFRN_FETCHER__`,
result cards of both sites), reduced, with invented ads: no real advertiser, no account data."""
import json

LBC_IMG = "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc/{}.jpg?rule=ad-{}"
SL_IMG = "https://cdnihddipa.cloudimg.io/a/b/c/d/{}.jpg?ci_seal=0123456789abcdef"
KEY1 = "11111111-2222-4333-8444-555555555551"
KEY2 = "11111111-2222-4333-8444-555555555552"
KEY3 = "11111111-2222-4333-8444-555555555553"


def attr(key, value, label=None, values=None, values_label=None):
    a = {"key": key, "value": value, "values": values or [value], "value_label": label or value, "generic": True}
    if values_label:
        a["values_label"] = values_label
    return a


def lbc_ad(list_id=9900000001, price=1500, city="Trappes", zipcode="78190", owner="pro", body="", **over):
    ad = {
        "list_id": list_id, "first_publication_date": "2026-11-10 09:00:00", "index_date": "2026-11-11 10:00:00",
        "status": "active", "category_id": "10", "category_name": "Locations", "subject": "Appartement 3 pièces 70 m²",
        "body": body, "brand": "leboncoin", "ad_type": "offer",
        "url": f"https://www.leboncoin.fr/ad/locations/{list_id}", "price": [price], "price_cents": price * 100,
        "images": {"thumb_url": LBC_IMG.format("p1", "thumb"), "small_url": LBC_IMG.format("p1", "small"), "nb_images": 3,
                   "urls": [LBC_IMG.format("p1", "image"), LBC_IMG.format("p2", "image"), LBC_IMG.format("p3", "large")],
                   "classifications": [{"url": LBC_IMG.format("p3", "large"), "is_plan": True}]},
        "attributes": [
            attr("real_estate_type", "2", "Appartement"), attr("furnished", "2", "Non meublé"),
            attr("square", "70", "70 m²"), attr("rooms", "3"), attr("bedrooms", "2", "2 ch."),
            attr("nb_bathrooms", "1"), attr("energy_rate", "c", "C"), attr("ges", "d", "D"),
            attr("specificities", "", "Avec garage ou place de parking, Cave", ["with_garage_or_parking_spot", "cellar"]),
            attr("heating_type", "communal", "Collectif"), attr("heating_mode", "gas", "Gaz"),
            attr("floor_number", "2"), attr("nb_floors_building", "4"), attr("elevator", "1", "Oui"),
            attr("orientation", "south_west", "Sud-Ouest"),
            attr("outside_access", "", "Terrasse, Jardin", ["terrace", "garden"]),
            attr("nb_parkings", "1"), attr("building_year", "1998"), attr("available_date", "05/12/2026"),
            attr("monthly_charges", "150", "150 €"), attr("security_deposit", "1350", "1350 €"),
            attr("charges_included", "1", "Oui"), attr("rent_excluding_charges", "1350"),
            attr("annual_energy_budget_min", "900", "900 €"), attr("annual_energy_budget_max", "1250", "1250 €"),
            attr("real_estate_charges_details", "", "Eau chaude, Chauffage", ["hot_water", "heating"]),
            attr("custom_ref", "REF-4521"), attr("store_name", "AGENCE TEST"), attr("online_store_id", "777"),
            attr("profile_picture_url", "https://img.leboncoin.fr/api/v1/tenants/x/profile/pictures/zz"),
            attr("rating_score", "0.9"),
        ],
        "location": {"country_id": "FR", "region_id": "12", "region_name": "Ile-de-France", "department_id": zipcode[:2],
                     "city_label": f"{city} {zipcode}", "city": city, "zipcode": zipcode, "district": "Centre",
                     "lat": 48.7751, "lng": 1.9992, "source": "address", "provider": "here", "type": "streetNumber",
                     "origin_type": "streetNumber", "is_shape": False,
                     "feature": {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.9992, 48.7751]}}},
        "owner": {"store_id": "123456", "user_id": "aaaaaaaa-0000-4000-8000-000000000000", "type": owner,
                  "name": "AGENCE TEST" if owner == "pro" else "Camille D.", "no_salesmen": True, "siren": "000000000"},
        "options": {"has_option": False}, "has_phone": True,
    }
    if city == "Paris":
        ad["location"].update(lat=48.8589, lng=2.3783, source="city", type="city", is_shape=True)
    ad.update(over)
    return ad


def lbc_card(list_id, price="1 500", summary="Appartement · 3 pièces · 70m² · Étage 2/4", city="Trappes 78190 Centre",
             store="AGENCE TEST", tags=("Terrasse", "Parking"), dpe="C", n_img=2, closed=True, drop=False):
    imgs = "".join(f'<picture><source srcset="x 1x"><img alt="" src="{LBC_IMG.format(f"c{list_id}{i}", "image")}"></picture>'
                   for i in range(n_img))
    tag_html = "".join(f'<div aria-hidden="true"><span>{t}</span></div><p>{t}</p>' for t in tags)
    pro = (f'<a aria-label="Annonce proposée par {store}" href="/boutique/1/x.htm"><img alt="Logo du professionnel" '
           f'src="https://img.leboncoin.fr/api/v1/lbcpb1/images/zz?rule=bo-thumb"><p data-qa-id="pro-store-name">'
           f'<strong>{store}</strong></p><div data-spark-component="tag" aria-hidden="true">Pro</div>'
           f'<p>Vendeur professionnel.</p></a>') if store else ""
    html = (f'<article aria-label="Appartement, 3 pièces, 70 mètres carrés."><div data-qa-id="aditem_container">'
            f'<a class="absolute inset-0" aria-label="Voir l’annonce" href="/ad/locations/{list_id}?saved_id_view=00000000-0000">'
            f'<span title="Voir l’annonce"></span></a>{imgs}'
            f'<div><div aria-hidden="true"><span>{price}&nbsp;€</span></div><p>Prix: {price}&nbsp;€.'
            f'{". Baisse de prix" if drop else ""}</p>'
            f'<p aria-label="x">{summary}</p><img alt="Classe énergie {dpe}" src="/_next/static/media/{dpe}.svg">'
            f'{tag_html}<p aria-hidden="true">{city}</p><p>Située à {city}.</p></div>{pro}</div>')
    return html + ("</article>" if closed else "")


def lbc_search_doc(ads=(), cards=(), cid="20261112T100000Z-aaaaaaaa", received="2026-11-12T10:00:00Z", page="/recherche",
                   url="https://www.leboncoin.fr/recherche?category=10&locations=r_12&page=2", **cap_over):
    nd = {"props": {"pageProps": {
        "searchData": {"total": 900, "max_pages": 27, "ads": list(ads or []), "ads_widget": [],
                       "pivot": "{}", "referrer_id": "00000000-0000-4000-8000-000000000000"},
        "search": {"limit": 35}, "experimentContext": {"userId": "SHOULD-NEVER-BE-COPIED"}}},
        "page": page, "query": {}}
    cap = {"v": 1, "url": url, "site": "leboncoin", "page_type": "search", "next_page": page, "meta": {},
           "json": [{"kind": "next_data", "id": "__NEXT_DATA__", "type": "application/json",
                     "text": json.dumps(nd, ensure_ascii=False), "chars": 1, "truncated": False}] if ads is not None else [],
           "html": '<main id="mainContent">' + "".join(cards) + "</main>", "html_truncated": False, "text": "", "images": []}
    cap.update(cap_over)
    return {"id": cid, "received_at": received, "site": "leboncoin", "page_type": "search", "url": url,
            "external_id": None, "profile": "p2", "login": "SHOULD-NEVER-BE-COPIED", "known": False, "capture": cap}


def lbc_ad_doc(ad, cid="20261112T110000Z-bbbbbbbb", received="2026-11-12T11:00:00Z"):
    nd = {"props": {"pageProps": {"ad": ad, "user": {"email": "SHOULD-NEVER-BE-COPIED"}}}, "page": "/ad/[category]/[id]"}
    url = f"https://www.leboncoin.fr/ad/locations/{ad['list_id']}"
    cap = {"v": 1, "url": url, "site": "leboncoin", "page_type": "ad", "meta": {},
           "json": [{"kind": "next_data", "id": "__NEXT_DATA__", "text": json.dumps(nd, ensure_ascii=False)}],
           "html": "<main></main>", "text": "", "images": []}
    return {"id": cid, "received_at": received, "site": "leboncoin", "page_type": "ad", "url": url,
            "external_id": str(ad["list_id"]), "capture": cap}


def sl_entry(sid="26AAAAAAAAA1", price=1450, city="Trappes", zipcode="78190", keys=(KEY1, KEY2), label=("cc", "charges comprises"),
             description="Réf. T-100 - Bel appartement traversant avec séjour, deux chambres, cuisine séparée et cave.", **over):
    e = {
        "brand": "seloger", "id": sid, "status": "Published",
        "metadata": {"id": sid, "legacyId": "280000001", "creationDate": "2026-11-03T14:49:00Z",
                     "updateDate": "2026-11-11T02:21:14.989Z"},
        "location": {"address": {"country": "France", "city": city, "zipCode": zipcode, "district": "Centre-Ville"},
                     "isAddressPublished": False, "transport": {"closestLines": []}},
        "hardFacts": {"title": "Appartement à louer", "shortTitle": "Appartement",
                      "facts": [{"type": "numberOfRooms", "value": "3 pièces", "splitValue": "3"},
                                {"type": "numberOfBedrooms", "value": "2 chambres", "splitValue": "2"},
                                {"type": "livingSpace", "value": "68,4 m²", "splitValue": "68,4"},
                                {"type": "numberOfFloors", "value": "Étage 3/5", "splitValue": "3"}],
                      "keyfacts": ["3 pièces", "2 chambres", "68,4 m²", "Étage 3/5"],
                      "price": {"additionalInformation": label[1], "value": f"{price} €", "formatted": f"{price} €/mois",
                                "chargesLabel": label[0]}},
        "gallery": {"images": [{"key": k, "url": SL_IMG.format(k), "classification": {"name": "LIVING_ROOM"}} for k in keys]},
        "tracking": {"client_id": "SHOULD-NEVER-BE-COPIED"}, "legacyTracking": {"client_id": "SHOULD-NEVER-BE-COPIED"},
        "provider": {"intermediaryCard": {"title": "AGENCE TEST", "subtitle": "Proposé par une agence immobilière"},
                     "contactCard": {"title": "Mme SHOULD-NEVER-BE-COPIED"}, "isPrivateOwner": False,
                     "publisherType": "AGENCY", "address": "1 RUE SHOULD-NEVER-BE-COPIED", "phoneNumbers": ["0100000000"]},
        "cardProvider": {"title": "Mme SHOULD-NEVER-BE-COPIED"}, "energyClass": "D",
        "mainDescription": {"headline": "Appartement 3 pièces - Trappes", "description": description},
        "type": "PROFESSIONAL",
        "url": f"https://www.seloger.com/annonce/location/ile-de-france/essonne-91/{city.lower()}-{zipcode}/{sid}",
        "rawData": {"distributionType": "RENT", "propertyType": "APARTMENT", "price": price, "offererMarketingKey": "T-100",
                    "surface": {"main": 68.42, "plot": None}, "nbroom": 3, "nbbedroom": 2},
        "tags": {"isExclusive": False, "isNew": True},
    }
    e.update(over)
    return e


def sl_card(sid, price="1 450", facts=("3 pièces", "2 chambres", "68,4 m²", "Étage 3/5"), address="Centre-Ville, Trappes (78190)",
            agency="AGENCE TEST", keys=(KEY1,), kind="Appartement à louer",
            description="Bel appartement traversant avec séjour, deux chambres ..."):
    imgs = "".join(f'<div role="group"><img src="{SL_IMG.format(k)}&amp;w=626&amp;h=470"></div>' for k in keys)
    kf = "<div>·</div>".join(f"<div>{f}</div>" for f in facts)
    return (f'<div id="classified-card-{sid}" data-testid="serp-core-classified-card-testid"><div data-testid="classified-card-mfe-{sid}">'
            f'<a href="https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/{sid}?serp_view=list&amp;search=x#ln=y" '
            f'title="t" data-testid="card-mfe-covering-link-testid"></a>'
            f'<div data-testid="cardmfe-picture-box-test-id">{imgs}</div>'
            f'<div data-testid="cardmfe-description-box-text-test-id"><div><div><div aria-label="{price.replace(" ", "")} €" '
            f'data-testid="cardmfe-price-testid">{price}&nbsp;€ </div></div></div>'
            f'<div><div>{kind}</div><div data-testid="cardmfe-keyfacts-testid">{kf}</div></div>'
            f'<div><div><div data-testid="cardmfe-description-box-address">{address}</div></div></div></div>'
            f'<div data-testid="cardmfe-bottom-test-id"><div data-testid="cardmfe-description-text-test-id"><div><hr></div>'
            f'<div>{description}</div></div><div data-testid="cardmfe-card-bottom-strip-test-id"><div><span>Exclusivité</span>'
            f'<span>{agency}</span></div></div></div></div></div>')


def sl_state_text(entries, name="__UFRN_FETCHER__"):
    data = {"data": {"classified-serp-data": {"page": 1, "totalCount": 2000, "renderedAt": "2026-11-12T09:00:00.000Z",
                                              "classifieds": [e["id"] for e in entries],
                                              "classifiedsData": {e["id"]: e for e in entries}}}, "errors": []}
    return f'window["{name}"]=JSON.parse({json.dumps(json.dumps(data, ensure_ascii=False))});'


def sl_search_doc(entries=(), cards=(), cid="20261112T090000Z-cccccccc", received="2026-11-12T09:00:00Z",
                  url="https://www.seloger.com/classified-search?distributionTypes=Rent&page=2", **cap_over):
    blobs = [{"kind": "state", "id": "__UFRN_LIFECYCLE_SERVERREQUEST__",
              "text": 'window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse("{\\"app_serp\\":{\\"data\\":{\\"userId\\":\\"SHOULD-NEVER-BE-COPIED\\"}}}");'}]
    if entries:
        blobs.append({"kind": "state", "id": "__UFRN_FETCHER__", "text": sl_state_text(list(entries))})
    cap = {"v": 1, "url": url, "site": "seloger", "page_type": "search", "meta": {}, "json": blobs,
           "html": "<div>" + "".join(cards) + "</div>", "text": "", "images": []}
    cap.update(cap_over)
    return {"id": cid, "received_at": received, "site": "seloger", "page_type": "search", "url": url,
            "external_id": None, "capture": cap}


# ---- SeLoger ad page: structure of the 215 real ad pages of 2026-11-12, reduced, invented ad ----------------------
SL_AD_IMG = "https://mms.seloger.com/a/b/c/d/{}.jpg?ci_seal=0123456789abcdef"


def _sl_price_line(label, value, aria=None, alt=None, **more):
    v = {"main": {"value": value}}
    if aria:
        v["main"]["ariaLabel"] = aria
    if alt:
        v["alt"] = {"value": alt, "ariaLabel": alt}
    return {"key": "00000000-0000-4000-8000-00000000000f", "label": {"main": label}, "value": v, **more}


def sl_classified(sid="26AAAAAAAAA1", variant="agency", keys=(KEY1, KEY2, KEY3), city="Trappes", zipcode="78190",
                  description="Appartement traversant au 3ème étage avec ascenseur : séjour, deux chambres, cuisine "
                              "séparée, salle de bains, WC séparé. Cave et parking en sous-sol.\r\nChauffage collectif.",
                  **over):
    """`app_cldp.data.classified` of an ad page. Variants (the ones found in the real pages):
    agency  rent with charges, split given ("dont Loyer hors charges / Provisions"), parking included, street pin,
            DPE after 2021 with values and a stated energy bill, full feature list with one "ai" feature;
    hc      headline "plus charges", cost table "Loyer hors charges" with charges "sur justificatif" (no period);
    private private owner, address not published (district outline), features preview only, blank DPE, no split."""
    private, hc = variant == "private", variant == "hc"
    price = 1332 if hc else 1500
    if hc:
        primary = {"main": {"price": _sl_price_line("Loyer hors charges", "1 331,92 €/mois", "1331.92 €", "16,53 €/m²",
                                                    highlighted=True),
                            "message": {"value": "Les charges sont à rembourser tous les ans par le locataire sur justificatifs.",
                                        "type": "INFO"}},
                   "details": [{"label": "dont", "prices": [_sl_price_line(
                       "Les charges sont à rembourser tous les ans par le locataire sur justificatif.", "214 €", "214 €")]}]}
    elif private:
        primary = {"main": {"price": _sl_price_line("Loyer charges comprises", "1 500 €/mois", "1500 €", highlighted=True)}}
    else:
        primary = {"main": {"price": _sl_price_line("Loyer charges comprises", "1 500 €/mois", "1500 €", highlighted=True)},
                   "richDivider": {"label": "Zone soumise à encadrement des loyers",
                                   "value": "Le loyer de référence majoré (loyer de base à ne pas dépasser) est de 19,30 €."},
                   "details": [{"label": "dont", "prices": [
                       _sl_price_line("Loyer hors charges", "1 319,74 €/mois", "1319.74 €", "19,29 €/m²"),
                       _sl_price_line("Provisions pour charges avec régularisation annuelle", "180,26 €/mois", "180.26 €"),
                       _sl_price_line("Prix du parking", "inclus dans le loyer")]}]}
    secondary = [] if private else [
        {"main": {"price": _sl_price_line("Honoraires TTC à la charge du locataire", "863,94 €", "863.94 €", highlighted=True)},
         "details": [{"label": "dont", "prices": [_sl_price_line("réalisation état des lieux", "199 €", "199 €")]}]},
        {"main": {"price": _sl_price_line("Estimation de la facture énergétique", "entre 1120 et 1560 €/an", highlighted=True)}}]
    secondary.append({"label": "Dépôt de garantie", "text": {"value": "non communiqué"}} if private else
                     {"details": [{"prices": [_sl_price_line("Dépôt de garantie", "1 319,74 €", "1319.74 €", highlighted=True)]}]})
    if private:
        geometry = {"type": "MultiPolygon", "coordinates": [[[[1.990, 48.769], [2.000, 48.769], [2.000, 48.775],
                                                              [1.990, 48.775], [1.990, 48.769]]]]}
        certificates = [{"key": "k", "scales": [{"key": "k", "name": "Diagnostic de Performance Énergétique (DPE)",
                                                 "alternateText": "DPE vierge - aucune donnée énergétique n'est disponible pour ce type de bien."}]}]
        features = {"preview": [{"icon": "floors", "value": "Rez-de-chaussée / 3 étages"}, {"icon": "furnished", "value": "Meublé"},
                                {"icon": "parking-lots", "value": "Parking", "enrichment": "ai"},
                                {"icon": "cellar", "value": "Pas de cave"}, {"icon": "garden", "value": "Jardin (Total 40 m²)"}],
                    "details": None}
    else:
        geometry = {"type": "Point", "coordinates": [1.999234567891234, 48.77512345678912]}
        certificates = [{"key": "k", "features": [
            {"type": "minMaxEstimation", "label": "Estimation de la facture énergétique", "value": "entre 1120 et 1560 €/an"},
            {"type": "nameOfCertificate", "label": "Diagnostic réalisé", "value": "Après le 1er juillet 2021"},
            {"type": "estimationDescription", "label": "estimationDescription",
             "value": "Montant estimé des dépenses annuelles d'énergie pour un usage standard : entre 1120 et 1560 € par an. "
                      "Prix moyens des énergies indexés au 01/01/2021 (abonnement compris)."}],
            "scales": [
                {"key": "k", "efficiencyClass": {"index": 3, "rating": "D"}, "type": "FR_ENERGY_AFTER_2021",
                 "name": "Diagnostic de performance énergétique (DPE)", "segments": [{"label": "A", "value": ""}],
                 "values": [{"value": "183 kWh/m².an", "label": "Consommation (énergie primaire)"},
                            {"value": "1 078 kWh/m².an", "label": "Énergie finale"},
                            {"value": "36 kg CO₂/m².an", "label": "Émissions"}]},
                {"key": "k", "efficiencyClass": {"index": 2, "rating": "C"}, "type": "FR_GHG_AFTER_2021",
                 "name": "Indice d'émission de gaz à effet de serre (GES)",
                 "values": [{"value": "36 kg CO₂/m².an", "label": "Émissions"}]}]}]
        features = {"preview": [{"icon": "floors", "value": "Étage 3ème / 5"}, {"icon": "elevator", "value": "Ascenseur"}],
                    "details": {"categories": [
                        {"title": "Informations générales", "elements": [
                            {"icon": "furnished", "value": "Non meublé"}, {"icon": "floors", "value": "Dernier étage, Étage 3ème / 5"},
                            {"icon": "availability", "value": "Disponible à partir du 05/12/2026"},
                            {"icon": "Orientation", "value": "Exposition: sud, ouest"}]},
                        {"title": "Accessibilité", "elements": [{"icon": "elevator", "value": "Ascenseur"}]},
                        {"title": "Intérieur", "elements": [
                            {"icon": "kitchen", "value": "Cuisine ouverte", "enrichment": "ai"},
                            {"icon": "bathroom-amenities", "value": "1 Salle de bain; 1 Salle de douche"},
                            {"icon": "toilet-amenities", "value": "2 WCs séparées"},
                            {"icon": "livingRoom", "value": "Salon (total 23 m²)"}, {"icon": "bedroom", "value": "2 Chambres"},
                            {"icon": "cellar", "value": "Cave (Total 4 m²)"}]},
                        {"title": "Extérieur", "elements": [
                            {"icon": "balcony", "value": "2 Balcons (Total 9,5 m²)"}, {"icon": "terrace", "value": "Pas de terrasse"},
                            {"icon": "parking-lots", "value": "2 Parkings, Box de stationnement"}]},
                        {"title": "Sécurité et services", "elements": [{"icon": "intercom", "value": "Interphone"}]}]}}
    hard_facts = [{"type": "numberOfRooms", "value": "3 pièces", "splitValue": "3", "label": "pièces"},
                  {"type": "numberOfBedrooms", "value": "2 chambres", "splitValue": "2", "label": "chambres"},
                  {"type": "livingSpace", "value": "68,4 m²", "splitValue": "68,4", "label": "m²"},
                  {"type": "numberOfFloors", "value": "RDC/3" if private else "3ème Étage", "splitValue": "3", "label": "étage"}]
    label = ("+ch", "plus charges") if hc else ("cc", "charges comprises")
    images = [{"key": k, "url": SL_AD_IMG.format(k), "classification": {"name": "LIVING_ROOM", "version": "v"}} for k in keys]
    cl = {
        "brand": "seloger", "id": sid,
        "metadata": {"legacyId": "280000001", "creationDate": "2026-11-03T14:49:00Z", "updateDate": "2026-11-11T02:21:14.989Z",
                     "status": {"status": True}, "isNewBuildProject": False},
        "domains": {"medias": {"images": [{"id": k, "key": k + "-0", "url": SL_AD_IMG.format(k), "description": "Séjour"} for k in keys],
                               "floorplans": [] if private else [{"id": "p", "url": SL_AD_IMG.format("99999999-2222-4333-8444-555555555559"),
                                                                 "description": "Plan"}],
                               "videos": [], "virtualTours": []}},
        "sections": {
            "location": {"address": {"country": "FRA", "city": city, "zipCode": zipcode, "district": "Centre-Ville"},
                         "isAddressPublished": not private, "geometry": geometry,
                         "transport": {"closestLines": [{"type": "BUS", "lines": [{"name": "12", "color": "#00814f"}]}]},
                         "schools": {"publicSchools": [{"name": "Collège SHOULD-NEVER-BE-COPIED", "type": "MIDDLE"}]}},
            "description": {"description": description, "texts": [{"text": description}], "headline": "Appartement 3 pièces - Trappes"},
            "mainDescription": {"headline": "Appartement 3 pièces - Trappes", "description": description},
            "hardFacts": {"title": "Appartement à louer", "shortTitle": "Appartement",
                          "keyfacts": [f["value"] for f in hard_facts], "facts": hard_facts,
                          "price": {"value": f"{price:,} €".replace(",", " "), "formatted": f"{price} €/mois",
                                    "additionalInformation": label[1], "addition": {"value": label[0], "priceLabelDesc": label[1]},
                                    "financialLink": {"href": "https://example.invalid/SHOULD-NEVER-BE-COPIED"},
                                    "ariaLabel": f"{price} €", "chargesLabel": label[0],
                                    "history": None if private else {"diffPercentage": 5, "previousPrice": "1 580 €"}}},
            "energy": {"features": [] if private else [
                {"type": "yearOfConstruction", "label": "Année de construction", "value": "1998"},
                {"type": "state", "label": "État", "value": "Entretenu"},
                {"type": "heatingSystem", "label": "Type de chauffage", "value": "Chauffage individuel: Radiateur"},
                {"type": "energySource", "label": "Sources d'énergie", "value": "Gaz"}],
                "certificates": certificates, "hasScales": True},
            "key": {"keys": [{"label": "Identifiant", "value": sid}] + ([] if private else [{"label": "Référence annonce", "value": "T-100"}])},
            "price": {"base": {"main": _sl_price_line("Loyer charges comprises", "1 500 €/mois", "1500 €"), "type": "RENT"},
                      **({} if private else {"additional": [{"label": "Dépôt de garantie", "text": "1319,74"}]}),
                      "components": [{"key": "k", "type": "PRIMARY", "units": [primary]},
                                     {"key": "k", "type": "SECONDARY", "units": secondary}], "layout": "DEFAULT"},
            "features": features, "gallery": {"images": images},
            "priceComparison": {"legalText": "SHOULD-NEVER-BE-COPIED"}, "mortgage": {"id": "280000001"},
        },
        "contactSections": {
            "agencyId": "SHOULD-NEVER-BE-COPIED", "static": {"phoneNumbers": ["0100000000"]},
            "contactCard": {"title": "Camille SHOULD-NEVER-BE-COPIED" if private else "AGENCE TEST", "phoneNumbers": ["0100000000"]},
            "provider": {"intermediaryCard": {"title": "" if private else "AGENCE TEST",
                                              "subtitle": "" if private else "Proposé par une agence immobilière"},
                         "contactCard": {"title": "Mme SHOULD-NEVER-BE-COPIED", "subtitle": "Votre contact"},
                         "website": "http://SHOULD-NEVER-BE-COPIED.invalid/", "isPrivateOwner": private,
                         "agencyLegalInformations": ["<b>Siège:</b> 1 RUE SHOULD-NEVER-BE-COPIED"],
                         "publisherType": None if private else "AGENCY", "address": "78190 SHOULD-NEVER-BE-COPIED",
                         "phoneNumbers": ["0100000000"]}},
        "tracking": {"av_client_type": "pro", "client_id": "SHOULD-NEVER-BE-COPIED"},
        "legacyTracking": {"products": [{"client_id": "SHOULD-NEVER-BE-COPIED",
                                         "product_geolocation": "localisation_city" if private else "localisation_street"}]},
        "advertising": {"slots_config": ["SHOULD-NEVER-BE-COPIED"]}, "seo": {"breadcrumb": "SHOULD-NEVER-BE-COPIED"},
        "defaultBackToSearch": "distributionTypes=Rent&SHOULD-NEVER-BE-COPIED=1",
        "tags": {"isExclusive": True, "has3DVisit": False, "hasBrokerageFee": False, "isNew": False},
        "rawData": {"distributionType": "RENT", "propertyType": "APARTMENT", "propertyTypeLabel": "Appartement",
                    "geoIdHierarchy": [{"id": "AD08FR00000", "typeKey": "AD08"}]},
        "aiEnrichments": [{"icon": "kitchen", "value": "Cuisine ouverte", "rawValue": "hasOpenKitchen"}],
        "correlationId": "SHOULD-NEVER-BE-COPIED",
    }
    cl.update(over)
    return cl


def sl_ad_html(cl):
    """The page markup of that ad, reduced to the `data-testid="cdp-…"` sections the fallback reads."""
    sec = cl["sections"]
    hp = sec["hardFacts"]["price"]
    rows = []
    for comp in sec["price"]["components"]:
        for unit in comp["units"]:
            lines = [unit["main"]["price"]] if unit.get("main") else []
            for d in unit.get("details", []):
                rows.append(f'<div>{d["label"]}</div>' if d.get("label") else "")
                lines += d["prices"]
            for p in lines:
                main = p["value"]["main"]
                amount = (f'<span>{main["ariaLabel"]}</span><span aria-hidden="true">{main["value"]}</span>'
                          if main.get("ariaLabel") else f'<span>{main["value"]}</span>')
                alt = f'<div aria-label="x">{p["value"]["alt"]["value"]}</div>' if p["value"].get("alt") else ""
                rows.append(f'<div><div><div>{p["label"]["main"]}</div></div><div>{amount}{alt}</div></div>')
    feats = "".join(f'<li><div><span></span><span>{e["value"]}</span></div></li>' for e in sec["features"]["preview"])
    energy = "".join(f'<li><div><span></span><div><span>{f["label"]}</span><span>{f["value"]}</span></div></div></li>'
                     for f in sec["energy"]["features"])
    scales = "".join(
        f'<div><h3>{s["name"]}</h3><div data-testid="cdp-preview-scale"><div aria-hidden="true" data-testid=""></div>'
        f'<div aria-hidden="false" data-testid="cdp-preview-scale-highlighted">{s["efficiencyClass"]["rating"]}</div></div></div>'
        for c in sec["energy"]["certificates"] for s in c["scales"] if s.get("efficiencyClass"))
    addr = sec["location"]["address"]
    imgs = "".join(f'<div role="group"><img src="{i["url"]}"></div>' for i in sec["gallery"]["images"][:2])
    agency = cl["contactSections"]["provider"]["intermediaryCard"]["title"]
    keys = "".join(f'<div><b>{k["label"]} : </b>{k["value"]}</div>' for k in sec["key"]["keys"])
    hidden = "" if sec["location"]["isAddressPublished"] else "<p>L'adresse exacte n'est pas communiquée pour des raisons de confidentialité.</p>"
    return (
        f'<main data-testid="aviv.CDP.main"><div data-testid="media-preview-slider">{imgs}</div>'
        f'<h1 data-testid="cdp-seo-wrapper"><span data-testid="cdp-hardfacts-title">{sec["hardFacts"]["title"]}</span>'
        f'<div><span>{hp["ariaLabel"]}</span><span aria-hidden="true">{hp["value"]}<span>/mois</span></span>'
        f'<div><span>{hp["additionalInformation"]}</span></div></div>'
        f'<div data-testid="cdp-hardfacts-keyfacts"><div>{"&nbsp;&nbsp;<wbr>•&nbsp;&nbsp;".join(sec["hardFacts"]["keyfacts"])}</div></div></h1>'
        f'<h2 data-testid="cdp-main-description-title">{sec["description"]["headline"]}</h2>'
        f'<div data-testid="cdp-main-description-expandable-text">{sec["description"]["description"]}</div>'
        f'<section data-testid="cdp-features"><h2 data-testid="cdp-features-title">Caractéristiques</h2>'
        f'<ul class="css-x FeaturesPreview">{feats}</ul><button><span>Voir les 15 caractéristiques</span></button></section>'
        f'<section data-testid="cdp-energy"><div data-testid="cdp-energy-certificate-preview">{scales}</div>'
        f'<ul data-testid="cdp-energy-features">{energy}</ul></section>'
        f'<section data-testid="cdp-price"><h2>Détails des coûts</h2>{"".join(rows)}</section>'
        f'<section data-testid="cdp-location"><h2 data-testid="cdp-location-title">Quartier</h2>'
        f'<div data-testid="cdp-location-address"><div>{addr["district"]}, <span>{addr["city"]} ({addr["zipCode"]})</span></div></div>{hidden}</section>'
        + (f'<div data-testid="aviv.CDP.Contacting.ProviderSection"><div data-testid="aviv.CDP.Contacting.ProviderSection.IntermediaryCard">'
           f'<span data-testid="aviv.CDP.Contacting.ProviderSection.IntermediaryCard.Title.Link"><a href="#">{agency}</a></span></div>'
           f'<p>Mme SHOULD-NEVER-BE-COPIED</p></div>' if agency else
           '<div data-testid="aviv.CDP.Contacting.ProviderSection"><span>Camille</span><span>Propriétaire particulier</span></div>')
        + f'<section data-testid="cdp-classified-keys"><div>{keys}</div><button><span>Signaler cette annonce</span></button></section>'
        f'<section data-testid="cdp-similar-listings">{sl_card("26ZZZZZZZZZ9", price="999")}</section></main>')


def sl_ad_doc(cl=None, sid=None, cid="20261112T120000Z-dddddddd", received="2026-11-12T12:00:00Z", blob=True, html=None,
              **cap_over):
    """An ad-page capture: `__UFRN_FETCHER__` empty (as on every real ad page), the ad in
    `__UFRN_LIFECYCLE_SERVERREQUEST__` (`blob` False: that blob is absent), the page markup in `html`."""
    cl = cl or sl_classified()
    sid = sid or cl["id"]
    url = f"https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/{sid}"
    state = {"app_cldp": {"data": {"classified": cl, "error": None}}}
    blobs = [{"kind": "ld_json", "id": None, "type": "application/ld+json", "text": json.dumps(
                 {"@context": "https://schema.org", "@type": "RealEstateListing", "datePosted": "2026-11-03T14:49:00.000Z",
                  "itemOffered": {"@type": "APARTMENT", "numberOfRooms": "3"}})},
             {"kind": "state", "id": "__UFRN_FETCHER__", "text": 'window["__UFRN_FETCHER__"]=JSON.parse("{\\"data\\":{},\\"errors\\":{}}");'}]
    if blob:
        blobs.append({"kind": "state", "id": "__UFRN_LIFECYCLE_SERVERREQUEST__",
                      "text": f'window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse({json.dumps(json.dumps(state, ensure_ascii=False))});'})
    geo = cl["sections"]["location"]["geometry"]
    feature = json.dumps({"geometry": geo, "type": "Feature", "properties": {"marker-color": "#e30513"}}, separators=(",", ":"))
    from urllib.parse import quote
    cap = {"v": 1, "url": url, "site": "seloger", "page_type": "ad", "external_id": sid, "nav": "load", "blob_fresh": True,
           "title": "Appartement à louer T3/F3 68.4 m² 1500 € Centre-Ville Trappes (78190)", "meta": {}, "json": blobs,
           "html": sl_ad_html(cl) if html is None else html, "text": "",
           "images": [i["url"] for i in cl["sections"]["gallery"]["images"][:2]]
           + [f"https://api.mapbox.com/styles/v1/mapbox/streets-v12/static/geojson({quote(feature)})/1.99,48.769,13/600x300"]}
    cap.update(cap_over)
    return {"id": cid, "received_at": received, "site": "seloger", "page_type": "ad", "url": url,
            "external_id": sid, "profile": "p2", "login": "SHOULD-NEVER-BE-COPIED", "known": True, "capture": cap}


def sl_challenge_doc(sid="26AAAAAAAAA1", cid="20261112T121000Z-eeeeeeee", received="2026-11-12T12:10:00Z"):
    """An ad address that answered with a challenge page (SYNTHETIC: none was captured; the extension stops before)."""
    url = f"https://www.seloger.com/annonce/location/ile-de-france/essonne-91/trappes-78190/{sid}"
    cap = {"v": 1, "url": url, "site": "seloger", "page_type": "ad", "title": "seloger.com", "meta": {}, "json": [],
           "html": "<div><p>Vérification en cours</p></div>", "text": "Vérification en cours\nFaites glisser vers la droite",
           "images": []}
    return {"id": cid, "received_at": received, "site": "seloger", "page_type": "ad", "url": url, "external_id": sid, "capture": cap}


# ---- pap.fr: REDUCED and ANONYMISED copy of the first real search capture (2026-11-17, extension 0.5.0) ------------
# Structure, class names, line order and number formats are the real ones; ad ids, picture hashes and description
# texts are invented, the tracking attributes keep their keys only. Communes are public place names.
PAP_REAL_SLUG = "location-appartement-maison-vide-rhone-69-g101g102g103-a-partir-du-2-pieces-entre-800-et-1500-euros-entre-40-et-80-m2"
PAP_REAL_SEARCH = "https://www.pap.fr/annonce/" + PAP_REAL_SLUG
PAP_REAL_BATCH = ('{"piano":{"page":"annonces\\/location\\/liste\\/69\\/rhone-69\\/some-typebien","page_chapter1":"annonces\\/location",'
                  '"page_chapter2":"liste","page_chapter3":"69\\/rhone-69","annonces_total":64,"annonces_page":10},"page":%d}')
PAP_REAL_ADS = [     # (id digits, slug, price, place line, tags, DPE class letter or None, badge or None, n pictures, excerpt)
    (460000101, "appartement-poissy-78300", "1.850 €", "Poissy (78300)", ("4 pièces", "3 chambres", "90 m²"), "b", None, 3,
     "Duplex récent de 90 m² avec jardin et parking.\n\nDisponible début décembre – idéal pour une famille !\n\nSéjour traversant, livré en 2020,..."),
    (460000102, "appartement-la-celle-saint-cloud", "1.810 €", "La Celle-Saint-Cloud", ("4 pièces", "2 chambres", "88 m²"), "d",
     "Visite virtuelle", 4,
     "Appartement 4 pièces de 88 m² avec deux jardins, parking et piscine\nDans une résidence calme avec gardien, découvrez ce bel..."),
    (190000103, "appartement-poissy", "1.810 €", "Poissy", ("3 pièces", "2 chambres", "80 m²"), None, None, 2,
     "Plein centre, 5 mn du RER A et 20 mn de La Défense.\nAppartement 80 m2 au 2ème étage avec ascenseur.\nGrande entrée, 2 grandes chambres, dressing fermé,..."),
    (460000104, "appartement-argenteuil-95100", "1.200 €", "Argenteuil (95100)", ("3 pièces", "2 chambres", "77 m²"), "d", "À la une", 2,
     "Appartement de 77 m² entièrement rénové, au 9ᵉ étage d'une résidence avec gardien.\nDès l'entrée, vous serez..."),
]


def pap_real_img(n: int, i: int) -> str:
    key = f"{n:09d}{i:02d}".ljust(32, "0")[:32].replace("9", "a")
    return f"https://cdn.pap.fr/photos/pap/{key[:2]}/{key[2:4]}/{key}/{key[0]}-p2.webp"


def _pap_real_item(ad) -> str:
    n, slug, price, place, tags, dpe, badge, n_pics, text = ad
    href = f"/annonces/{slug}-r{n}"
    piano = ("data-piano-sp-click='{\"onsitead_type\":\"Self promotion\",\"onsitead_campaign\":\"pap\",\"onsitead_format\":\"recherche\\/liste\","
             "\"product_id\":\"%d\",\"badge_annonce\":\"\"}'" % n)
    wrap = '<div class="item-thumb-visite-virtuelle">' if badge == "Visite virtuelle" else "<div>"
    pics = [pap_real_img(n, i) for i in range(n_pics)]

    def owl(u, cls):
        return f'<div class="owl-item{cls}">{wrap}\n<img alt="{place}" src="{u}"/>\n</div></div>'
    # the carousel's clones come FIRST in the DOM (copies of the last pictures), then the gallery in its order
    stage = "".join(owl(u, " cloned") for u in pics[-2:]) + owl(pics[0], " active") + "".join(owl(u, "") for u in pics[1:]) \
        + "".join(owl(u, " cloned") for u in pics[:2])
    return (f'<div class="col-1-3"><div class="search-list-item-alt" {piano}>\n'
            '<div class="owl-carousel owl-loaded owl-drag" data-owl-carousel=\'{"items":1, "loop":true, "nav":true}\'>\n'
            f'<div class="owl-stage-outer"><div class="owl-stage"><a class="item-thumb-link" {piano} href="{href}"></a>{stage}</div></div>'
            '<div class="owl-nav"><button class="owl-prev" role="presentation" type="button"><span aria-label="Previous">‹</span></button>'
            '<button class="owl-next" role="presentation" type="button"><span aria-label="Next">›</span></button></div></div>\n'
            + (f'<div class="item-thumb-tags"><span class="item-thumb-tag">{badge}</span></div>\n' if badge else "")
            + '<a class="btn-add-favorite tooltip tooltipstered" data-annonce=\'{"id":%d,"active":false,"notifier_annonceur":true}\' '
              'href="#dialog-enregistrer-email">\n<span class="icon icon-heart"></span>\n</a>\n' % n
            + (f'<div class="item-thumb-dpe item-thumb-dpe-{dpe}"></div>\n' if dpe else "")
            + f'<div class="item-body">\n<a class="item-title" {piano} href="{href}" name="{n}">\n<div class="item-price-container">\n'
              f'<span class="item-price">\n\t\t\t\t\t{price.replace(" ", chr(160))}\t\t\t\t\t</span>\n</div>\n'
              f'<span class="h1">\n\t\t\t\t\t{place}\t\t\t\t\t</span>\n<ul class="item-tags">\n'
            + "".join(f"<li>{t.replace(' ', chr(160))}</li>\n" for t in tags)
            + '</ul>\n</a>\n<p class="item-description" data-gaq=\'{"category":"LISTE LOCATION","action":"Consulter","label":"Resume Description"}\'>\n'
              f'\t\t\t{text}\t\t\t</p>\n</div>\n</div></div>')


def pap_real_card(ad, **more) -> dict:
    """The compact card the extension sends for this ad (`capture.cards[]`): its text lines, its pictures in DOM
    order (clones first)."""
    n, slug, price, place, tags, _dpe, badge, n_pics, text = ad
    pics = [pap_real_img(n, i) for i in range(n_pics)]
    lines = ["‹›"] + ([badge] if badge else []) + [price, place, *tags] + [x for x in text.split("\n") if x.strip()]
    return {"id": f"r{n}", "href": f"https://www.pap.fr/annonces/{slug}-r{n}", "text": "\n".join(lines),
            "images": pics[-2:] + pics[:-2], **more}


def pap_real_html(batches=None) -> str:
    """The result list of the page: one `div.page-item` per batch ({page number: [ads]}; default: the one real batch,
    with the two cards that are no ad of the site, and the first ad repeated "À la une" like on the real page)."""
    batches = batches or {1: PAP_REAL_ADS}
    out = []
    for page, ads in batches.items():
        raw = page if isinstance(page, str) else PAP_REAL_BATCH % page
        items = [_pap_real_item(a) for a in ads]
        if page == 1:
            items.insert(2, '<div class="col-1-3"><div class="search-list-item-alt">\n<a class="item-title" '
                            'href="/outils/atelier/detail?origine=liste-location&amp;slug=signer-contrat-location"><span class="h1">Signer un contrat de location</span>'
                            '<span class="h1">Le jeudi 19 novembre 2026 à 18h00</span></a></div></div>')
            items.insert(4, '<div class="col-1-3"><div class="search-list-item-alt">\n<a class="item-title" '
                            'href="https://partner.example.invalid/annonces/location-villeneuve-la-garenne-92390-appartement-r25954?origine=annonce-pap">'
                            '<div class="item-price-container"><span class="item-price">1.236 €</span></div><span class="h1">Appartement Villeneuve-la-Garenne (92390)</span></a>'
                            '<p class="item-description">Texte inventé d\'une annonce partenaire de 3 pièces de 61 m²...</p></div></div>')
            first = ads[0]
            items.append(_pap_real_item(first[:6] + ("À la une",) + first[7:]))
        out.append(f"<div class=\"row row-large-gutters page-item\" data-infinite-scroll='{raw}'>\n" + "\n".join(items) + "\n</div>")
    return ('<div class="wrapper"><h1>Location appartement, maison location vide Rhône</h1><a>Charger la page précédente</a>\n'
            + "\n".join(out) + '\n<a>Charger la page suivante</a></div>')


def pap_real_search_doc(cid="20261117T110237Z-0a0a0a0a", received="2026-11-17T11:02:37Z", url=PAP_REAL_SEARCH, ads=None, html=None,
                        cards="auto", card_more=None, **cap):
    """The stored capture file: the real one's keys (extension 0.5.0, `pagination: scroll`), reduced to 4 ads."""
    ads = PAP_REAL_ADS if ads is None else ads
    base = {"v": 1, "url": url, "canonical": "https://www.pap.fr/annonce/locations-appartement-rhone-69-g101",
            "title": "Location appartement, maison location vide Rhône - 69 2 pièces et plus de 800 à 1.500 euros de 40 à 80 m² | Particulier à Particulier - PAP",
            "site": "pap", "page_type": "search", "nav": "load", "blob_fresh": True, "ld_types": ["BreadcrumbList"],
            "meta": {"og:url": url, "og:site_name": "PAP - Particulier à Particulier"}, "json": [], "root": "body", "text": "",
            "images": [], "html": pap_real_html() if html is None else html,
            "cards": [pap_real_card(a, **((card_more or {}).get(a[0]) or {})) for a in ads] if cards == "auto" else cards,
            "pagination": "scroll", "scroll": {"end": "quiet", "steps": 7, "cards": len(ads)}, "seq": 0,
            "page_type_basis": "url", "extension_version": "0.5.0", "config_version": 1, "rules_validated": False}
    base.update(cap)
    return {"id": cid, "received_at": received, "site": "pap", "page_type": "search", "url": url, "external_id": None,
            "profile": "p2", "known": False, "capture": base}


# ---- pap.fr AD page: reduced, ANONYMISED copy of the real captures of 2026-11-17 (extension 0.5.1, 21 ad pages) ----
# Structure, class names, attribute names and wording are the real ones; every id, hash, text, street, amount and
# phone number is invented. Variants seen: the loaded carousel (`.owl-item` wrappers) / the carousel BEFORE the page's
# scripts ran (bare links, dialogs still in the page: the only capture holding the map point) / `.no-carousel` (one
# picture); "Voir l'adresse du bien…" / "Voir la commune…"; "Annonce exclusive" (no publication date); flat-share.
PAP_AD_FORM_NOISE = ("Votre prénom\nVeuillez indiquer votre prénom.\nVotre e-mail\nVotre téléphone\nVeuillez saisir votre numéro de "
                     "téléphone.\nEnvoi en cours...\nMessage envoyé avec succès !")


def pap_real_ad_doc(n=461000001, slug="appartement-trappes-78190", kind="Appartement", h1_place="Trappes (78190)",
                    h2_place="Trappes (78190)", city="Trappes", commune_code="78190", price=1450, charges=150, deposit=1300,
                    rooms=3, bedrooms=2, surface=64, street="Rue des Tilleuls", n_photos=3, dpe="D", ges="B",
                    furnished="Non", props=(("Balcon / Terrasse", "Oui"), ("Ascenseur", "Oui")), carousel="loaded",
                    map_text="Voir l'adresse du bien sur une carte", map_point=None, published="16 novembre 2026",
                    exclusive=False, phone="01 00 00 00 00", tags=None, text="Appartement traversant au calme.\nSéjour, deux "
                    "chambres, cave.\n\nLoyer 1300 € + 150 € de charges.", ref="G61/0001", similar=False,
                    cid="20261117T114923Z-0b0b0b0b", received="2026-11-17T11:49:23Z", **cap_over) -> dict:
    url = f"https://www.pap.fr/annonces/{slug}-r{n}"
    money = lambda v: f"{v:,}".replace(",", ".") + "&nbsp;€"
    label = "Chambre dans une colocation" if kind == "Colocation" else f"Location {'meublée ' if furnished == 'Oui' else ''}{kind.lower()} {rooms}&nbsp;pièces"
    name = f"{label} {surface}&nbsp;m² {h1_place}"
    imgs = [pap_real_img(n, i).replace("-p2.webp", "-p1.jpg") for i in range(n_photos)]     # the ad page's variant
    tags = tags or ([f"{rooms} pièces", f"{bedrooms} chambres", f"{surface}&nbsp;m²"] if kind != "Colocation"
                    else ["Chambre en colocation", f"{rooms} pièces", f"{surface}&nbsp;m²"])
    product = {"@context": "https://schema.org", "@type": "Product", "name": name, "description": text, "image": imgs,
               "sku": f"location-{n}",
               "offers": {"@type": "Offer", "url": url, "priceCurrency": "EUR", "price": str(price),
                          "availability": "https://schema.org/InStock", "seller": {"@type": "Person", "name": "Particulier"},
                          "priceSpecification": {"@type": "UnitPriceSpecification", "price": str(price), "priceCurrency": "EUR",
                                                 "billingDuration": "P1M"}, "rentalFrequency": "monthly"},
               "additionalProperty": [{"@type": "PropertyValue", "name": "Surface", "value": f"{surface:.2f}", "unitCode": "MTK"},
                                      {"@type": "PropertyValue", "name": "Nombre de pièces", "value": rooms},
                                      {"@type": "PropertyValue", "name": "Type de bien", "value": kind},
                                      {"@type": "PropertyValue", "name": "Meublé", "value": furnished}]
               + [{"@type": "PropertyValue", "name": k, "value": v} for k, v in props],
               "address": {"@type": "PostalAddress", "streetAddress": street, "addressLocality": city,
                           "postalCode": commune_code, "addressCountry": "FR"}}
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Accueil", "item": "https://www.pap.fr/"},
        {"@type": "ListItem", "position": 2, "name": name.replace("&nbsp;", "\u00a0")}]}
    link = lambda u, lazy: f'<a href="{u}" data-fancybox="galerie">\n<img src="{u}" alt="Location {kind}"{lazy}>\n</a>'
    if carousel == "none":
        gallery = f'<div class="no-carousel">{link(imgs[0], "")}</div>' if imgs else ""
    else:
        items = [link(u, ' loading="lazy"' if i else "") for i, u in enumerate(imgs)]
        if carousel == "loaded":
            inner = '<div class="owl-stage-outer"><div class="owl-stage">' + "".join(
                f'<div class="owl-item{"" if i else " active"}">{x}</div>' for i, x in enumerate(items)) + "</div></div>"
            cls = "owl-carousel owl-loaded owl-drag"
        else:
            inner, cls = "\n".join(items), "owl-carousel"
        gallery = (f'<div class="{cls}" data-slider-id="owl_thumbs_1" data-owl-carousel="{{&quot;items&quot;:1}}">{inner}</div>'
                   '<div class="owl-thumbs sm-hidden" data-slider-id="owl_thumbs_1">'
                   + "".join(f'<a class="owl-thumb-item"><img src="{u}" alt="Location"></a>' for u in imgs) + "</div>")
    energy = "".join(
        f'<div class="col-1-2"><div class="{cls}"><div class="item-title">{title}<span class="tooltip"></span></div><ul>'
        + "".join(f'<li{" class=\"active\"" if x == letter else ""}>{x}</li>' for x in "ABCDEFG") + "</ul></div></div>"
        for cls, title, letter in (("energy-indice", "Classe énergie", dpe), ("ges-indice", "GES", ges)) if letter)
    fin = (f'<div class="col-1-3"><b>Loyer charges comprises</b><br>{money(price)} / mois</div>'
           + (f'<div class="col-1-3"><b>Dont charges</b><br>{money(charges)} / mois</div>' if charges is not None else "")
           + (f'<div class="col-1-3"><b>Dépôt de garantie</b><br>{money(deposit)}</div>' if deposit is not None else ""))
    tel = (f'<div class="btn-telephone sm-hidden margin-bottom-40"><p class="h4 tel-wrapper">Appeler le propriétaire : '
           f'<span class="txt-indigo">{phone}</span></p></div>') if phone else ""
    dialog = (f'<div id="dialog_carte" class="dialog-box-content" title="Plan de situation du bien" data-dialog-box="{{&quot;width&quot;:650}}">'
              f'<div id="carte_mappy" class="thunderforest map-annonce-adresse" data-thunderforest="{{&quot;center&quot;:[&quot;{map_point[0]}&quot;,'
              f'&quot;{map_point[1]}&quot;],&quot;zoom&quot;:15}}"></div></div>') if map_point else ""
    # NOT part of the real page (no "similar ads" block exists on it): only to check that such pictures are never read
    other = ('<div class="annonces-similaires"><a href="/annonces/appartement-ailleurs-r499999999"><img src="'
             + pap_real_img(499999999, 0) + '"></a></div>') if similar else ""
    html = f'''
<div class="sidebar-layout margin-top-header details-annonce-container"><div class="wrapper">
<div class="main-content details-item padding-top-30">
{'<div class="annonce-exclusive-text"><div class="badge-top-soft bg-purple-soft"><strong class="txt-purple">Annonce exclusive</strong></div></div>' if exclusive else ''}
<div class="details-item"><div class="item-title-container">
<h1 class="item-title no-margin-bottom">
			{name}			<span class="item-price ">
			{money(price)}			</span>
</h1>
<a href="#dialog-enregistrer-email" id="favorite-top" class="btn-add-favorite tooltip" data-annonce="{{&quot;id&quot;:&quot;{n}&quot;,&quot;active&quot;:false}}"><span class="icon icon-heart"></span></a>
</div>
<p class="item-date">
		Réf. : {ref}
				{' / Publié le  ' + published if published else ''}
</p></div>
{gallery}
<div class="item-description margin-bottom-30">
<h2 class="margin-bottom-8">{h2_place}</h2>
<ul class="item-tags margin-bottom-20">{''.join(f"<li><strong>{t}</strong></li>" for t in tags)}</ul>
<a href="#dialog_carte" class="btn btn-outline margin-bottom-20 dialog-box-handler-carte"><span class="icon icon-locate"></span> {map_text}</a>
<div class="margin-bottom-30"><p>{text.replace(chr(10), "<br>" + chr(10))}</p><p></p></div>
<ul class="item-transports"><li><span class="label">Gare Inventée</span> <span class="icon rer-a"></span></li></ul>
<hr>
<p class="h4 font-weight-normal txt-grey-4">Conditions financières</p>
<div class="row">{fin}</div>
<hr>
<div class="row">{energy}</div>
<hr>
</div>
{tel}
<div class="row"><div class="col-1-4 sm-hidden"><a href="/recherche/detail/fiche-visite?id={n}" target="_blank" class="btn btn-outline">Imprimer la fiche de visite</a></div></div>
<ol class="breadcrumb"><li><a href="/">Accueil</a></li><li><a href="/annonce/locations">Location</a></li><li>{name}</li></ol>
</div>
<div class="sidebar"><div class="bg-grey-1 padding-20 contact-proprietaire-box"><p class="h4">Contacter le propriétaire</p></div></div>
</div></div>
{dialog}{other}'''
    plain = name.replace("&nbsp;", " ")
    lines = ["Contacter le propriétaire", plain, money(price).replace("&nbsp;", " "), f"Réf. : {ref}"] \
        + ([f"/ Publié le {published}"] if published else []) + [h2_place] + [t.replace("&nbsp;", " ") for t in tags] \
        + [map_text, text, "Conditions financières", "Loyer charges comprises", f"{money(price)} / mois".replace("&nbsp;", " ")] \
        + (["Dont charges", f"{money(charges)} / mois".replace("&nbsp;", " ")] if charges is not None else []) \
        + (["Classe énergie", "A", "B", "C", "D", "E", "F", "G"] if dpe else []) \
        + ([f"Appeler le propriétaire : {phone}"] if phone else []) + [PAP_AD_FORM_NOISE]
    cap = {"v": 1, "url": url, "canonical": None, "title": f"{plain} - {surface} m² - {price} € | Particulier à Particulier - PAP",
           "lang": "fr-FR", "site": "pap", "page_type": "ad", "external_id": f"r{n}", "nav": "load", "blob_fresh": True,
           "ld_types": ["Product", "BreadcrumbList"],
           "meta": {"description": f"Annonce immobilière : {plain}. PAP.FR : le 1er site immobilier des particuliers.",
                    "og:title": f"{plain} avec PAP.fr",
                    "og:description": "PAP.fr : le site immobilier de particulier à particulier.",
                    "og:url": url, "og:site_name": "PAP - Particulier à Particulier", **({"og:image": imgs[0]} if imgs else {})},
           "json": [{"kind": "ld_json", "id": None, "type": "application/ld+json", "text": "\n" + json.dumps(product, ensure_ascii=False)},
                    {"kind": "ld_json", "id": None, "type": "application/ld+json", "text": json.dumps(crumbs)}],
           "root": "body", "text": "\n".join(lines), "text_truncated": False, "images": list(imgs), "html": html,
           "html_truncated": False, "page_type_basis": "url", "extension_version": "0.5.1", "config_version": 3,
           "rules_validated": False}
    cap.update(cap_over)
    return {"id": cid, "received_at": received, "site": "pap", "page_type": "ad", "url": url, "external_id": f"r{n}",
            "profile": "p2", "login": "user", "known": True, "seq": 0, "supersedes": None, "capture": cap}
