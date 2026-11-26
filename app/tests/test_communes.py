"""Commune resolution and canonical city names, on variants taken from the real database."""
import pytest

from appart.cities import recompute, unresolved
from appart.communes import canonicalize, norm_name, tidy
from appart.features import dedup
from appart.readlayer import load_listings, source_status
from appart.store import upsert_listing

from conftest import record


@pytest.fixture(scope="module")
def resolver():
    from appart.config import load_config
    return load_config().commune_index


# (city as written by a source, postal code) -> (official name, INSEE)
REAL_VARIANTS = [
    ("GUYANCOURT", "78280", "Guyancourt", "78297"),
    ("Guyancourt", "78280", "Guyancourt", "78297"),
    ("Le Vesinet", "78110", "Le Vésinet", "78650"),
    ("Le Vésinet", "78110", "Le Vésinet", "78650"),
    ("ST GERMAIN EN LAYE", "78100", "Saint-Germain-en-Laye", "78551"),
    ("ASNIERES SUR SEINE", "92600", "Asnières-sur-Seine", "92004"),
    ("Asnieres-sur-Seine", "92600", "Asnières-sur-Seine", "92004"),
    ("LE BLANC MESNIL", "93150", "Le Blanc-Mesnil", "93007"),
    ("Le Blanc Mesnil", "93150", "Le Blanc-Mesnil", "93007"),
    ("Le Chesnay", "78150", "Le Chesnay-Rocquencourt", "78158"),
    ("Saint-Ouen", "93400", "Saint-Ouen-sur-Seine", "93070"),
    ("ST OUEN SUR SEINE", "93400", "Saint-Ouen-sur-Seine", "93070"),
    ("St-Denis", "93200", "Saint-Denis", "93066"),
    ("Saint-Ouen-l'Aumone", "95310", "Saint-Ouen-l'Aumône", "95572"),
    ("Garges-les-Gonesse", "95140", "Garges-lès-Gonesse", "95268"),
    ("Epinay-sur-Seine", "93800", "Épinay-sur-Seine", "93031"),
    ("Éragny", "95610", "Éragny-sur-Oise", "95218"),
    ("Meudon-la-forêt", "92360", "Meudon", "92048"),
    ("LES PAVILLONS SOUS BOIS", "93320", "Les Pavillons-sous-Bois", "93057"),
    ("DEUIL LA BARRE", "95170", "Deuil-la-Barre", "95197"),
    ("Herblay", "95220", "Herblay-sur-Seine", "95306"),                 # old name
    ("MAISONS LAFFITTE CEDEX", "78600", "Maisons-Laffitte", "78358"),
    ("Paris 13e", "75013", "Paris 13e Arrondissement", "75113"),        # arrondissement suffix
    ("PARIS 17EME ARRONDISSEMENT", "75017", "Paris 17e Arrondissement", "75117"),
    ("Paris", "75016", "Paris 16e Arrondissement", "75116"),
]


@pytest.mark.parametrize("raw,cp,name,insee", REAL_VARIANTS)
def test_real_variants_resolve_to_the_official_name(resolver, raw, cp, name, insee):
    c, how = resolver.resolve(raw, cp)
    assert c is not None and (c["name"], c["insee"]) == (name, insee) and how in ("postal_code+name", "name")
    rec = canonicalize(resolver, {"city": raw, "postal_code": cp})
    assert (rec["city"], rec["city_raw"], rec["insee"]) == (name, raw, insee)


def test_source_insee_comes_first(resolver):
    c, how = resolver.resolve("n'importe quoi", "99999", insee="78297")
    assert (c["name"], how) == ("Guyancourt", "insee")


def test_shared_postal_code_is_never_resolved_alone(resolver):
    shared = next(cp for cp, cs in resolver.by_cp.items() if len(cs) > 1 and cp.startswith("95"))
    assert resolver.resolve(None, shared) == (None, None)
    assert resolver.resolve("Lieu-dit inconnu", shared) == (None, None)
    one = resolver.by_cp[shared][0]
    assert resolver.resolve(one["name"].upper(), shared)[0]["insee"] == one["insee"]
    assert resolver.resolve(None, "78280")[1] == "postal_code"          # a single commune has 78280
    assert resolver.resolve("Saint-Denis", "97400") == (None, None)     # homonym of another departement


def test_exact_point_gives_the_commune(resolver):
    # an exact position a few hundred metres from the centre of Trappes (demo contours are synthetic cells)
    h, s = resolver.by_insee["78621"], resolver.by_insee["78297"]
    c, how = resolver.resolve("VILLE MAL ECRITE", "78190", lat=h["centroid_lat"] + 0.002, lon=h["centroid_lon"] - 0.002,
                              precision_m=0)
    assert (c["name"], how) == ("Trappes", "point")
    assert resolver.at(s["centroid_lat"] + 0.003, s["centroid_lon"] + 0.002)["name"] == "Guyancourt"
    assert resolver.at(43.3, 5.4) is None


def test_blurred_point_near_a_border_keeps_the_stated_city(resolver):
    guyancourt = resolver.by_insee["78297"]
    # a point that falls in Guyancourt while the ad says Trappes 78190
    lat, lon = guyancourt["centroid_lat"], guyancourt["centroid_lon"]
    assert resolver.resolve("TRAPPES", "78190", lat=lat, lon=lon, precision_m=300)[0]["name"] == "Trappes"
    # nothing usable stated: the blurred point decides, but a city-level position never does
    assert resolver.resolve("???", None, lat=lat, lon=lon, precision_m=300) == (guyancourt, "point")
    assert resolver.resolve("???", None, lat=lat, lon=lon, precision_m=None) == (None, None)
    assert resolver.resolve("???", None, lat=lat, lon=lon, precision_m=2000) == (None, None)


def test_scope_find_only_answers_for_scope_communes(resolver):
    assert resolver.find("ST GERMAIN EN LAYE", "78100")["name"] == "Saint-Germain-en-Laye"
    assert resolver.find("Paris 13e", "75013") is None and resolver.find("Melun", "77000") is None


@pytest.mark.parametrize("raw,shown", [
    ("LA VILLE DU BOIS", "La Ville du Bois"), ("saint-remy-les-chevreuse", "Saint-Remy-les-Chevreuse"),
    ("L'ISLE ADAM", "L'Isle Adam"), ("  VILLIERS   SUR  ORGE ", "Villiers sur Orge"), ("", None), (None, None),
])
def test_tidy(raw, shown):
    assert tidy(raw) == shown


def test_norm_name():
    assert norm_name("Saint-Germain-en-Laye") == norm_name("ST GERMAIN EN LAYE CEDEX") == "SAINT GERMAIN EN LAYE"
    assert norm_name("PARIS 13EME ARRONDISSEMENT") == norm_name("Paris 13e") == "PARIS 13"


def test_recompute_on_existing_rows_and_unresolved_report(conn, cfg):
    now = "2026-11-12T00:00:00Z"
    run = conn.execute("INSERT INTO runs(source, started_at) VALUES ('inli', ?)", (now,)).lastrowid
    a, _ = upsert_listing(conn, run, now, "inli", "a", record(city="ASNIERES SUR SEINE", postal_code="92600",
                                                              lat=None, lon=None, geo_precision_m=None))
    b, _ = upsert_listing(conn, run, now, "bienici", "b", record(city="Asnières-sur-Seine", postal_code="92600",
                                                                 lat=None, lon=None, geo_precision_m=None))
    c, _ = upsert_listing(conn, run, now, "jinka", "c", record(city="HAMEAU DE NULLE PART", postal_code="99999",
                                                               lat=None, lon=None, geo_precision_m=None))
    conn.commit()
    from appart.features.compute import compute_for
    compute_for(conn, cfg, None)
    r = recompute(conn, cfg)
    assert (r["rows"], r["distinct_before"], r["distinct_after"]) == (3, 3, 2)
    rows = {x["source_id"]: x for x in conn.execute("SELECT * FROM listings")}
    assert (rows["a"]["city"], rows["a"]["city_raw"], rows["a"]["insee"]) == (
        "Asnières-sur-Seine", "ASNIERES SUR SEINE", "92004")
    assert (rows["c"]["city"], rows["c"]["city_raw"], rows["c"]["insee"]) == (
        "Hameau de Nulle Part", "HAMEAU DE NULLE PART", None)
    assert [(u["source"], u["city_raw"], u["n"]) for u in unresolved(conn)] == [("jinka", "HAMEAU DE NULLE PART", 1)]
    assert recompute(conn, cfg)["changed"] == 0                         # idempotent: the raw string is kept
    listing = next(x for x in load_listings(cfg.db_path) if x["source_id"] == "a")
    assert listing["city"] == "Asnières-sur-Seine" and listing["city_raw"] == "ASNIERES SUR SEINE"
    assert {s["source"]: s["unresolved_cities"] for s in source_status(conn)} == {"bienici": 0, "inli": 0, "jinka": 1}


def test_recompute_does_not_touch_other_tables(conn, cfg):
    now = "2026-11-12T00:00:00Z"
    run = conn.execute("INSERT INTO runs(source, started_at) VALUES ('inli', ?)", (now,)).lastrowid
    a, _ = upsert_listing(conn, run, now, "inli", "a", record(city="TRAPPES"))
    conn.execute("INSERT INTO enrichments(listing_id, status, model, prompt_version, input_hash, created_at, data) "
                 "VALUES (?, 'ok', 'sonnet', 2, 'h', ?, '{}')", (a, now))
    conn.commit()
    hist = conn.execute("SELECT COUNT(*) FROM listing_history").fetchone()[0]
    recompute(conn, cfg)
    assert conn.execute("SELECT COUNT(*) FROM enrichments").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM listing_history").fetchone()[0] == hist


def test_duplicates_use_the_commune_rather_than_the_postal_code():
    base = {"surface": 70.0, "rooms": 3, "rent_cc": 1500.0, "rent_hc": None, "reference": "LOT-123456"}
    rows = [dict(base, id=1, source="bienici", postal_code="92600", insee="92004"),
            dict(base, id=2, source="inli", postal_code="92601", insee="92004"),        # same commune, other code
            dict(base, id=3, source="cdchabitat", postal_code="92600", insee="92025")]  # same code, other commune
    assert dedup.group(rows) == {1: "dup-1", 2: "dup-1", 3: None}
    # an unresolved row (no INSEE) still falls back on its postal code
    rows = [dict(base, id=1, source="bienici", postal_code="92600", insee="92004"),
            dict(base, id=4, source="jinka", postal_code="92600", insee=None),
            dict(base, id=5, source="inli", postal_code="78280", insee=None)]
    assert dedup.group(rows) == {1: "dup-1", 4: "dup-1", 5: None}
