"""Safety, QPV context, shop proximity, neighbourhood and town life."""
import json

import pytest

from appart.features.compute import FeatureComputer, compute_for
from appart.features.context import BAND_LABELS, COMMUNE_COMPONENTS, QUARTIER_COMPONENTS, Context, get_context, pct_rank
from appart.features.geo import haversine_km, km_to_line, km_to_polygon
from appart.store import upsert_listing

from conftest import record


@pytest.fixture(scope="module")
def cx():
    from appart.config import load_config
    return get_context(load_config())


# ---- synthetic reference directory: full control over the geometry ----------------
LAT, LON = 48.9400, 2.2000
M = 1 / 111_000.0                     # one metre of latitude, in degrees


def pt(cat, dlat_m, name, sub=None, **extra):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [LON, LAT + dlat_m * M]},
            "properties": {"cat": cat, "sub": sub, "name": name, **extra}}


@pytest.fixture
def small(cfg, tmp_path):
    d = tmp_path / "ref"
    d.mkdir()
    square = [[LON - 0.002, LAT + 1000 * M], [LON + 0.002, LAT + 1000 * M], [LON + 0.002, LAT + 1200 * M],
              [LON - 0.002, LAT + 1200 * M], [LON - 0.002, LAT + 1000 * M]]          # 1000 m to 1200 m north
    (d / "poi.geojson").write_text(json.dumps({"features": [
        pt("supermarche", 400, "Grand Super", "supermarche"), pt("supermarche", 100, "Petit City", "proximite"),
        pt("supermarche", 50, "Retrait Drive", "drive"), pt("superette_epicerie", 900, "Épicerie"),
        pt("bio", 700, "Biocoop"),
        pt("pharmacie", 500, "Pharmacie OSM"),
        pt("pharmacie", 350, "SELARL DOUBLON", "bpe_seul", src="bpe"),       # 150 m from the OSM one: same shop
        pt("pharmacie", 2000, "PHARMACIE BPE ISOLEE", "bpe_seul", src="bpe"),
        pt("boulangerie", 200, "Boulangerie A"), pt("boulangerie", 500, "Boulangerie B"),
        pt("restaurant", 250, "R"), pt("cafe", 260, "C"), pt("bar", 800, "B"), pt("restauration_rapide", 100, "K"),
        pt("marche", 300, "Marché"), pt("cinema", 550, "Ciné"), pt("sport", 100, "Gymnase"), pt("piscine", 580, "P"),
    ]}))
    (d / "poi_bpe.geojson").write_text(json.dumps({"features": [
        pt("supermarche", 420, "GRAND SUPER SAS", "supermarche"),          # 20 m from the OSM supermarket: known
        pt("supermarche", 120, "CITY DISTRIBUTION", "supermarche"),        # 20 m from an OSM small-format shop
        pt("supermarche", -250, "SUD DISTRIBUTION", "supermarche"),     # nothing in OSM around: added
        pt("superette_epicerie", -100, "EPICERIE X", "superette"),         # not a supermarket: ignored
    ]}))
    (d / "poi_commerces.geojson").write_text(json.dumps({"features": [pt("commerce_autre", 150, "X")]}))
    (d / "qpv.geojson").write_text(json.dumps({"features": [{"type": "Feature", "properties": {
        "code_qp": "QN0", "nom": "Quartier test"}, "geometry": {"type": "Polygon", "coordinates": [square]}}]}))
    (d / "espaces_verts.geojson").write_text(json.dumps({"features": [{"type": "Feature", "properties": {
        "cat": "parc", "name": "Parc test", "area_m2": 88000},
        "geometry": {"type": "Polygon", "coordinates": [square]}}]}))
    line = lambda dm: {"type": "LineString", "coordinates": [[LON - 0.001, LAT + dm * M], [LON + 0.001, LAT + dm * M]]}
    (d / "rues_pietonnes.geojson").write_text(json.dumps({"features": [
        {"type": "Feature", "properties": {"length_m": 146}, "geometry": line(300)}]}))
    (d / "berges.geojson").write_text(json.dumps({"features": [
        {"type": "Feature", "properties": {"length_m": 146}, "geometry": line(450)}]}))
    ref = (cfg.base / cfg.raw.get("context", {}).get("dir", "../data")).resolve()      # demo reference files
    (d / "securite_communes.json").write_text((ref / "securite_communes.json").read_text())
    (d / "villes_cadre_de_vie.json").write_text((ref / "villes_cadre_de_vie.json").read_text())
    return Context(cfg, d)


def test_nearest_shops_by_class_with_blur_ranges(small):
    s = small.shops_of(LAT, LON, 0)
    s["supermarket"] = s["supermarket_osm"]                               # the BPE merge has its own test
    assert (s["supermarket"]["name"], s["supermarket"]["class"]) == ("Grand Super", "supermarche")    # not the drive
    assert s["supermarket"]["distance_km"] == pytest.approx(0.4, abs=0.005)
    assert s["supermarket"]["walk_min"] == pytest.approx(0.4 * 1.3 / 4.8 * 60, abs=0.1)
    assert s["supermarket"]["walk_min_min"] == s["supermarket"]["walk_min_max"] == s["supermarket"]["walk_min"]
    assert s["supermarket"]["method"] == "estimate"
    assert (s["superette"]["name"], s["superette"]["class"]) == ("Petit City", "supermarché de proximité")
    assert s["organic"]["name"] == "Biocoop" and s["supermarkets_within_10min"] == 1
    b = small.shops_of(LAT, LON, 300)
    b["supermarket"] = b["supermarket_osm"]
    assert b["supermarket"]["distance_km_min"] == pytest.approx(0.1, abs=0.005)
    assert b["supermarket"]["distance_km_max"] == pytest.approx(0.7, abs=0.005)
    assert b["supermarket"]["walk_min_min"] < b["supermarket"]["walk_min"] < b["supermarket"]["walk_min_max"]
    big = small.shops_of(LAT, LON, 900)                                   # blur larger than the distance
    big["supermarket"] = big["supermarket_osm"]
    assert big["supermarket"]["distance_km_min"] == 0 and big["supermarket"]["walk_min_min"] == 0
    city = small.shops_of(LAT, LON, None)
    city["supermarket"] = city["supermarket_osm"]
    assert city["supermarket"]["walk_min"] and city["supermarket"]["walk_min_min"] is None


def test_bpe_pharmacy_near_an_osm_one_is_dropped(small):
    assert small.pharmacies_dropped == 1
    names = {item["name"] for _, item in small.grids["pharmacy"].within(LAT, LON, 5)}
    assert names == {"Pharmacie OSM", "PHARMACIE BPE ISOLEE"}
    p = small.shops_of(LAT, LON, 0)["pharmacy"]
    assert (p["name"], p["source"]) == ("Pharmacie OSM", "osm") and p["distance_km"] == pytest.approx(0.5, abs=0.005)
    far = small.shops_of(LAT + 1900 * M, LON, 0)["pharmacy"]
    assert (far["name"], far["source"]) == ("PHARMACIE BPE ISOLEE", "bpe")


@pytest.mark.parametrize("dlat_m,precision,value", [
    (1100, 0, "inside"), (800, 0, "near"), (500, 0, "no"),                # 0 m, 200 m and 500 m from the perimeter
    (1100, 30, "inside"),                                                 # 100 m inside each edge: certain
    (800, 50, "near"), (980, 50, "possibly"), (650, 100, "possibly"), (300, 100, "no"),
])
def test_qpv_inside_near_possibly_no(small, dlat_m, precision, value):
    q = small.qpv_of(LAT + dlat_m * M, LON, precision)
    assert q["value"] == value
    if value != "no" or q["nearest"]:
        assert q["nearest"] == {"code": "QN0", "name": "Quartier test"}
        assert q["distance_m_min"] <= q["distance_m"] <= q["distance_m_max"]


def test_qpv_unknown_for_city_level_positions(small):
    assert small.qpv_of(LAT + 1100 * M, LON, None)["value"] == "unknown"


def test_neighbourhood_counts_at_10_and_5_minutes(small):
    n = small.neighbourhood_of(LAT, LON, 0)                               # 10 min = 615 m, 5 min = 308 m
    assert n["within_10min"] == {"bakeries": 2, "restaurants_cafes_bars": 2, "fast_food": 1, "shops": 1, "market": 1,
                                 "cultural_venues": 1, "parks_gardens": 0, "sports_facilities": 2,
                                 "sports_pitches": 0, "pedestrian_streets_m": 146, "riverside_path": 1}
    assert n["within_5min"]["bakeries"] == 1 and n["within_5min"]["riverside_path"] == 0
    assert n["within_5min"]["sports_facilities"] == 1 and n["within_5min"]["market"] == 1
    park = n["nearest_park"]
    assert (park["name"], park["area_m2"]) == ("Parc test", 88000) and park["distance_km"] == pytest.approx(1.0, abs=0.01)
    assert n["vie_quartier"] is None                                      # no reference yet
    small.quartier_reference = {k: [0, 1, 2, 3] for k in QUARTIER_COMPONENTS}
    n = small.rank_quartier(n)
    assert n["vie_quartier_ranks"]["bakeries"] == 0.625 and n["vie_quartier_ranks"]["parks_gardens"] == 0.125
    assert n["vie_quartier"] == pytest.approx(sum(n["vie_quartier_ranks"].values()) / len(QUARTIER_COMPONENTS), abs=0.001)


def test_pct_rank():
    assert pct_rank([1, 2, 2, 3], 2) == 0.5 and pct_rank([1, 2, 3], 0) == 0 and pct_rank([1, 2, 3], 9) == 1
    assert pct_rank([], 1) is None and pct_rank([1], None) is None


def test_geometry_helpers():
    sq = [[[2.0, 48.0], [2.01, 48.0], [2.01, 48.01], [2.0, 48.01], [2.0, 48.0]]]
    assert km_to_polygon(48.005, 2.005, sq) == 0
    assert km_to_polygon(48.02, 2.005, sq) == pytest.approx(haversine_km(48.02, 2.005, 48.01, 2.005), rel=0.01)
    assert km_to_line(48.0, 2.02, [[2.0, 48.0], [2.01, 48.0]]) == pytest.approx(haversine_km(48, 2.02, 48, 2.01), rel=0.01)


# ---- real reference data ---------------------------------------------------------------
def test_safety_of_a_published_commune(cx):
    # demo data (scripts/make_demo_data.py): fictional values, read back through safety_of
    insee = next(i for i, c in sorted(cx.safety.items()) if i in cx.scope and c["composites"]["violence_personnes"]["fiable"]
                 and c["indicateurs"]["violences_sexuelles"]["taux_moy3"] is not None
                 and c["indicateurs"]["vols_avec_armes"]["taux_moy3"] is None)
    raw = cx.safety[insee]
    s = cx.safety_of(insee)
    v, rv = s["composites"]["violence_personnes"], raw["composites"]["violence_personnes"]
    assert v["index"] == rv["indice"] and v["reliable"] is True
    assert v["band"] == cx.band("violence_personnes", rv["indice"]) and v["band_label"] == BAND_LABELS[v["band"]]
    assert v["percentile_among_reliable"] == rv["percentile_parmi_fiables"]
    assert s["composites"]["atteintes_biens"]["band"] == cx.band("atteintes_biens", raw["composites"]["atteintes_biens"]["indice"])
    sx, rx = s["rates"]["violences_sexuelles"], raw["indicateurs"]["violences_sexuelles"]
    assert sx["rate_3y"] == rx["taux_moy3"] and sx["estimated"] is False
    assert sx["percentile_scope"] == rx["percentile"] and sx["ratio_idf"] == rx["ratio_idf_moy3"]
    assert s["rates"]["vols_avec_armes"]["estimated"] is True             # unpublished: departmental fallback
    assert s["rates"]["vols_avec_armes"]["percentile_scope"] is None and s["rates"]["vols_avec_armes"]["rate_3y"] > 0


def test_commune_with_unpublished_crime_values(cx):
    insee = next(i for i, c in cx.safety.items() if i in cx.scope
                 and c["indicateurs"]["violences_sexuelles"]["taux_moy3"] is None
                 and not c["composites"]["violence_personnes"]["fiable"])
    s = cx.safety_of(insee)
    sx = s["rates"]["violences_sexuelles"]
    assert sx["estimated"] is True and sx["rate_3y"] is not None and sx["percentile_scope"] is None
    v = s["composites"]["violence_personnes"]
    assert v["reliable"] is False and v["estimated_weight"] > 0.2 and v["band"] in (1, 2, 3, 4, 5)
    assert cx.safety_of("99999") is None and cx.safety_of(None) is None


def test_bands_are_quintiles_of_the_reliable_scope_communes(cx):
    cuts = cx.cuts["violence_personnes"]
    assert len(cuts) == 4 and cuts == sorted(cuts)
    reliable = [c["composites"]["violence_personnes"]["indice"] for i, c in cx.safety.items()
                if i in cx.scope and c["composites"]["violence_personnes"]["fiable"]]
    share = [sum(1 for x in reliable if cx.band("violence_personnes", x) == b) / len(reliable) for b in range(1, 6)]
    assert all(0.17 <= s <= 0.23 for s in share)
    assert cx.band("violence_personnes", 0.0) == 1 and cx.band("violence_personnes", 9.9) == 5
    assert cx.band("violence_personnes", None) is None


def test_town_indicators_and_vie_commune(cx):
    insee = next(i for i, t in sorted(cx.towns.items()) if i in cx.scope and t["a_marche"])
    raw = cx.towns[insee]
    t = cx.town_of(insee)
    assert t["commune"] == raw["nom"] and t["a_marche"] is True
    assert t["equipements_presents"] == sum(1 for k in ("a_marche", "a_cinema", "a_piscine", "a_bibliotheque",
                                                        "a_theatre", "bord_eau") if raw[k])
    assert set(t["vie_commune_ranks"]) == set(COMMUNE_COMPONENTS)
    assert t["vie_commune"] == pytest.approx(sum(t["vie_commune_ranks"].values()) / 6, abs=0.001)
    assert 0 <= t["vie_commune"] <= 1 and t["centre"]["commerces_300m"] == raw["centre"]["commerces_300m"]
    assert cx.town_of("99999") is None


def _centre(insee):
    from appart.config import load_config
    c = next(c for c in load_config().communes if c["insee"] == insee)
    return c["centroid_lat"], c["centroid_lon"]


def test_reference_data_near_a_commune_centre(cx):
    lat, lon = _centre("78297")                                           # demo points of interest surround each centre
    s = cx.shops_of(lat, lon, 0)
    assert s["pharmacy"]["walk_min"] < 10 and s["supermarket"]["name"]
    n = cx.neighbourhood_of(lat, lon, 0)
    assert n["within_10min"]["shops"] >= 10 and n["within_10min"]["bakeries"] >= 2


def test_full_recompute_stores_the_reference_and_ranks_every_listing(conn, cfg):
    now = "2026-11-12T00:00:00Z"
    lat, lon = _centre("78297")
    run = conn.execute("INSERT INTO runs(source, started_at) VALUES ('bienici', ?)", (now,)).lastrowid
    a, _ = upsert_listing(conn, run, now, "bienici", "a", record(lat=lat, lon=lon, insee="78297"))
    b, _ = upsert_listing(conn, run, now, "inli", "b", record(lat=lat + 0.02, lon=lon - 0.005, insee="78297",
                                                               geo_precision_m=300.0, rent_cc=1900.0))
    conn.commit()
    assert compute_for(conn, cfg, None) == 2
    ref = json.loads(conn.execute("SELECT value FROM meta WHERE key='vie_quartier_reference'").fetchone()[0])
    assert ref["n"] == 2 and set(ref["values"]) == set(QUARTIER_COMPONENTS)
    data = {r["listing_id"]: json.loads(r["data"]) for r in conn.execute("SELECT * FROM features")}
    assert data[a]["neighbourhood"]["vie_quartier"] > data[b]["neighbourhood"]["vie_quartier"]
    cx = get_context(cfg)
    assert data[a]["safety"]["composites"]["violence_personnes"]["band"] == cx.band(
        "violence_personnes", cx.safety["78297"]["composites"]["violence_personnes"]["indice"])
    assert data[a]["qpv_context"]["value"] in ("inside", "near", "no", "possibly")
    assert data[b]["shops"]["pharmacy"]["walk_min_min"] < data[b]["shops"]["pharmacy"]["walk_min_max"]
    # a later partial recompute ranks against the stored reference
    before = data[a]["neighbourhood"]["vie_quartier"]
    compute_for(conn, cfg, [a])
    again = json.loads(conn.execute("SELECT data FROM features WHERE listing_id=?", (a,)).fetchone()[0])
    assert again["neighbourhood"]["vie_quartier"] == before


def test_listing_without_position_keeps_commune_level_blocks(cfg):
    f = FeatureComputer(cfg).compute({"lat": None, "lon": None, "insee": None, "city": None, "postal_code": None})
    assert f["safety"] is None and f["shops"] is None and f["qpv_context"] is None and f["town"] is None


def test_bpe_supermarket_fills_an_osm_gap_and_is_flagged(small):
    assert small.supermarkets_bpe_added == 1                               # the two already in OSM are not added
    s = small.shops_of(LAT, LON, 0)
    assert (s["supermarket"]["name"], s["supermarket"]["source"]) == ("SUD DISTRIBUTION", "bpe")
    assert s["supermarket"]["to_verify"] is True and s["supermarket"]["confidence"] == "low"
    assert s["supermarket"]["distance_km"] == pytest.approx(0.25, abs=0.005)
    assert (s["supermarket_osm"]["name"], s["supermarket_osm"]["source"]) == ("Grand Super", "osm")
    assert s["supermarkets_within_10min"] == 1 and s["supermarkets_bpe_only_within_10min"] == 1
    north = small.shops_of(LAT + 300 * M, LON, 0)                          # closer to the OSM one
    assert north["supermarket"]["source"] == "osm" and north["supermarket"]["to_verify"] is False
