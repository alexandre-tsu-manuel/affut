#!/usr/bin/env python3
"""Reference datasets for the criteria: safety, pleasant town, supermarket and pharmacy proximity.

Run from anywhere (always with -I), normally through `python -m appart region build --step context`:
    .venv/bin/python -I build_context.py CMD --data-dir DIR --region REGION(.toml|.json) [--osm-dir DIR] [--scope-file F]
CMD:
    download    # bulk public files -> <data-dir>/raw (no private data is sent)
    osm         # one pass over the local OSM extract -> <data-dir>/raw/osm_cache/features.pkl
    securite    # securite_communes.json
    qpv         # qpv.geojson
    poi         # poi.geojson, poi_commerces.geojson, poi_bpe.geojson,
                # espaces_verts.geojson, rues_pietonnes.geojson, berges.geojson
    villes      # villes_cadre_de_vie.json (needs poi + securite outputs)
    all         # osm (if cache missing) + everything else, no download

French public datasets (pack fr): the region's `departments` select the rows; the reference region of the safety
ratios is the INSEE region of those departments.
Inputs: <data-dir>/raw/securite, raw/bpe, raw/filosofi, raw/qpv, raw/communes (contours), the OSM extract under
--osm-dir (default <routing_dir>/osm), and <data-dir>/communes_scope.json (read-only).
Nothing here reads the workplace or any listing. No online API is queried for points of interest.
Documentation: ../securite_sources.md and ../poi_sources.md.
"""
import warnings; warnings.simplefilter('ignore', DeprecationWarning)
import sys, os, json, math, pickle, glob, re, datetime, tempfile, unicodedata, zipfile, urllib.request
from collections import defaultdict, Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent          # set by configure()
RAW = DATA / "raw"
SCOPE_FILE = DATA / "communes_scope.json"
OSM_DIR = DATA.parent / "routing" / "data" / "osm"
OSM_CACHE = RAW / "osm_cache" / "features.pkl"
DEPS: tuple = ()                                       # departments of the region
REGION_CODE = None                                     # INSEE code of their region (int)
REGION_LABEL = ""
# INSEE region -> departments (regions of 2016)
INSEE_REGIONS = {
    11: "75 77 78 91 92 93 94 95", 24: "18 28 36 37 41 45", 27: "21 25 39 58 70 71 89 90", 28: "14 27 50 61 76",
    32: "02 59 60 62 80", 44: "08 10 51 52 54 55 57 67 68 88", 52: "44 49 53 72 85", 53: "22 29 35 56",
    75: "16 17 19 23 24 33 40 47 64 79 86 87", 76: "09 11 12 30 31 32 34 46 48 65 66 81 82",
    84: "01 03 07 15 26 38 42 43 63 69 73 74", 93: "04 05 06 13 83 84", 94: "2A 2B",
    1: "971", 2: "972", 3: "973", 4: "974", 6: "976",
}
TODAY = datetime.date.today().isoformat()
BUFFER_M = 1500.0

SSMSI_BASE = ("https://static.data.gouv.fr/resources/bases-statistiques-communale-departementale-et-regionale-de-la-"
              "delinquance-enregistree-par-la-police-et-la-gendarmerie-nationales/")
DOWNLOADS = {
    "securite/donnee-comm-data.gouv-parquet-2025-geographie2026-produit-le2026-06-25.parquet":
        SSMSI_BASE + "20260709-120017/donnee-comm-data.gouv-parquet-2025-geographie2026-produit-le2026-06-25.parquet",
    "securite/donnee-dep-data.gouv-2025-geographie2026-produit-le2026-06-25.csv":
        SSMSI_BASE + "20260709-120038/donnee-dep-data.gouv-2025-geographie2026-produit-le2026-06-25.csv",
    "securite/donnee-reg-data.gouv-2025-geographie2026-produit-le2026-06-25.csv":
        SSMSI_BASE + "20260709-120055/donnee-reg-data.gouv-2025-geographie2026-produit-le2026-06-25.csv",
    "securite/info-complements-data.gouv-2025-geographie2026-produit-le2026-06-25.xlsx":
        SSMSI_BASE + "20260709-115833/info-complements-data.gouv-2025-geographie2026-produit-le2026-06-25.xlsx",
    "securite/fichier-metadonnees-data-gouv-geographie-delinquance-juillet2026.pdf":
        SSMSI_BASE + "20260709-120136/fichier-metadonnees-data-gouv-geographie-delinquance-juillet2026.pdf",
    "bpe/BPE25.parquet": "https://www.insee.fr/fr/statistiques/fichier/8217525/BPE25.parquet",
    "bpe/TYPEQU_2025.csv": "https://www.insee.fr/fr/metadonnees/source/fichier/TYPEQU_2025.csv",
    "filosofi/base-cc-filosofi-2021-geo2025_csv.zip":
        "https://www.insee.fr/fr/statistiques/fichier/7756729/base-cc-filosofi-2021-geo2025_csv.zip",
    "securite/ssmsi-series-chronologiques.csv": "https://www.data.gouv.fr/api/1/datasets/r/631cff69-f0da-4890-b4fc-97aeada1476f",
    "qpv/qpv-2024-geojson.zip": "https://static.data.gouv.fr/resources/quartiers-prioritaires-de-la-politique-de-la-"
                                "ville-qpv/20260115-204323/qpv-2024-geojson.zip",
}
SEC_FILES = {"SEC_COM": "donnee-comm-data.gouv-parquet-2025-geographie2026-produit-le2026-06-25.parquet",
             "SEC_DEP": "donnee-dep-data.gouv-2025-geographie2026-produit-le2026-06-25.csv",
             "SEC_REG": "donnee-reg-data.gouv-2025-geographie2026-produit-le2026-06-25.csv",
             "SEC_COMPL": "info-complements-data.gouv-2025-geographie2026-produit-le2026-06-25.xlsx"}
SEC_COM = SEC_DEP = SEC_REG = SEC_COMPL = None


def configure(data_dir, departments, label="", osm_dir=None, scope_file=None):
    """Directories and departments of the region (module globals, read by every command)."""
    global DATA, RAW, SCOPE_FILE, OSM_DIR, OSM_CACHE, DEPS, REGION_CODE, REGION_LABEL
    DATA = Path(data_dir).resolve()
    RAW = DATA / "raw"
    SCOPE_FILE = Path(scope_file) if scope_file else DATA / "communes_scope.json"
    OSM_DIR = Path(osm_dir) if osm_dir else DATA.parent / "routing" / "data" / "osm"
    OSM_CACHE = RAW / "osm_cache" / "features.pkl"
    DEPS = tuple(str(d) for d in departments)
    codes = {r for r, deps in INSEE_REGIONS.items() for d in DEPS if d in deps.split()}
    if len(codes) != 1:
        raise SystemExit(f"departments {DEPS} are not inside one INSEE region ({sorted(codes)})")
    REGION_CODE = codes.pop()
    REGION_LABEL = label or f"région {REGION_CODE:02d}"
    for k, name in SEC_FILES.items():
        globals()[k] = RAW / "securite" / name


# ---------------------------------------------------------------- helpers
def write_json(path, obj, compact=False):
    """Atomic write: temp file in the same directory, then rename."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    print(f"wrote {path}  {path.stat().st_size / 1024:.0f} kB")


def load_scope():
    return json.load(open(SCOPE_FILE, encoding="utf-8"))["communes"]


def load_contours():
    """insee -> shapely geometry (WGS84) for every commune of the departements on disk."""
    from shapely.geometry import shape
    out = {}
    for f in sorted(glob.glob(str(RAW / "communes" / "communes-*.geojson"))):
        for ft in json.load(open(f, encoding="utf-8"))["features"]:
            out[ft["properties"]["code"]] = shape(ft["geometry"])
    return out


_TR = None


def to_l93(geom):
    """WGS84 -> Lambert-93 (metres)."""
    global _TR
    from shapely.ops import transform
    if _TR is None:
        from pyproj import Transformer
        _TR = (Transformer.from_crs(4326, 2154, always_xy=True), Transformer.from_crs(2154, 4326, always_xy=True))
    return transform(_TR[0].transform, geom)


def to_wgs(geom):
    from shapely.ops import transform
    to_l93_init()
    return transform(_TR[1].transform, geom)


def to_l93_init():
    from shapely.geometry import Point
    if _TR is None:
        to_l93(Point(2.2, 48.9))


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def percentile_rank(values):
    """values: dict key -> number. Returns key -> (rank, percentile); rank 1 = lowest value (ties share the best
    rank); percentile = share (0-100) of the other ranked communes with a strictly lower value."""
    keys = list(values)
    srt = sorted(values.values())
    import bisect
    n = len(keys)
    out = {}
    for k in keys:
        lower = bisect.bisect_left(srt, values[k])
        out[k] = (lower + 1, round(100.0 * lower / (n - 1), 1) if n > 1 else 0.0)
    return out


# ---------------------------------------------------------------- download
def cmd_download():
    for rel, url in DOWNLOADS.items():
        dest = RAW / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and dest.stat().st_size > 0:
            print("have", rel)
            continue
        print("get ", url)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) data-fetch"})
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
        os.replace(tmp, dest)
    for rel in ("filosofi/base-cc-filosofi-2021-geo2025_csv.zip", "qpv/qpv-2024-geojson.zip"):
        zipfile.ZipFile(RAW / rel).extractall((RAW / rel).parent)


# ---------------------------------------------------------------- OSM extraction (single pass, cached)
AMENITY = {"pharmacy", "restaurant", "cafe", "bar", "pub", "fast_food", "marketplace", "cinema", "theatre", "library",
           "doctors", "clinic", "hospital", "arts_centre", "ice_cream"}
LEISURE = {"park", "garden", "nature_reserve", "sports_centre", "swimming_pool", "water_park", "pitch", "stadium",
           "fitness_centre", "sports_hall"}
LANDUSE = {"forest", "recreation_ground", "village_green"}
NATURAL = {"wood", "water"}
WATERWAY_LINE = {"river", "canal"}
HIGHWAY_WALK = {"pedestrian", "footway", "path", "cycleway", "track", "living_street"}
KEEP_TAGS = ("name", "brand", "operator", "shop", "amenity", "leisure", "landuse", "natural", "water", "waterway",
             "highway", "healthcare", "access", "sport", "organic", "garden:type", "area", "foot", "tourism",
             "cuisine", "covered", "building", "ref:FR:FINESS", "ref:FR:SIRET", "disused:shop", "opening_hours",
             "tunnel", "bridge", "indoor", "level")


def osm_wanted(tags):
    if "shop" in tags:
        return True
    if tags.get("amenity") in AMENITY or tags.get("leisure") in LEISURE:
        return True
    if tags.get("landuse") in LANDUSE or tags.get("natural") in NATURAL:
        return True
    if tags.get("healthcare") in ("doctor", "centre", "clinic") or tags.get("tourism") == "museum":
        return True
    return False


def cmd_osm():
    import osmium
    from shapely import wkb as swkb
    pbf = sorted(glob.glob(str(OSM_DIR / "*.osm.pbf")))[0]
    contours = load_contours()
    from shapely.ops import unary_union
    scope_l93 = unary_union([to_l93(contours[c["insee"]]) for c in load_scope()]).buffer(BUFFER_M)
    minx, miny, maxx, maxy = to_wgs(scope_l93.buffer(200)).bounds
    fab = osmium.geom.WKBFactory()
    feats = []
    n_err = 0
    fp = (osmium.FileProcessor(pbf).with_locations().with_areas()
          .with_filter(osmium.filter.EmptyTagFilter())
          .with_filter(osmium.filter.KeyFilter("shop", "amenity", "leisure", "landuse", "natural", "waterway",
                                               "highway", "healthcare", "tourism")))
    for o in fp:
        try:
            if o.is_node():
                if not (minx <= o.location.lon <= maxx and miny <= o.location.lat <= maxy):
                    continue
                tags = {t.k: t.v for t in o.tags}
                if not osm_wanted(tags):
                    continue
                feats.append(("n%d" % o.id, {k: tags[k] for k in KEEP_TAGS if k in tags},
                              "point", (o.location.lon, o.location.lat)))
            elif o.is_way():
                tags = o.tags
                hw, ww = tags.get("highway"), tags.get("waterway")
                if not ((hw in HIGHWAY_WALK) or (ww in WATERWAY_LINE)):
                    continue  # every other way is taken as an area (closed ways) below
                n0 = o.nodes[0]
                if not n0.location.valid() or not (minx <= n0.lon <= maxx and miny <= n0.lat <= maxy):
                    n1 = o.nodes[-1]
                    if not n1.location.valid() or not (minx <= n1.lon <= maxx and miny <= n1.lat <= maxy):
                        continue
                tags = {t.k: t.v for t in tags}
                feats.append(("w%d" % o.id, {k: tags[k] for k in KEEP_TAGS if k in tags},
                              "line", swkb.loads(fab.create_linestring(o), hex=True)))
            elif o.is_area():
                tags = {t.k: t.v for t in o.tags}
                river_poly = tags.get("waterway") == "riverbank"
                if not (osm_wanted(tags) or river_poly):
                    continue
                g = swkb.loads(fab.create_multipolygon(o), hex=True)
                b = g.bounds
                if b[2] < minx or b[0] > maxx or b[3] < miny or b[1] > maxy:
                    continue
                oid = ("w%d" if o.from_way() else "r%d") % o.orig_id()
                feats.append((oid, {k: tags[k] for k in KEEP_TAGS if k in tags}, "area", g))
        except Exception as e:  # invalid geometry / missing node locations at the extract border
            n_err += 1
    OSM_CACHE.parent.mkdir(parents=True, exist_ok=True)
    meta = {"pbf": os.path.basename(pbf), "pbf_mtime": datetime.date.fromtimestamp(os.path.getmtime(pbf)).isoformat(),
            "bbox": [minx, miny, maxx, maxy], "errors": n_err, "extracted": TODAY}
    tmp = str(OSM_CACHE) + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump({"meta": meta, "features": feats}, f, protocol=4)
    os.replace(tmp, OSM_CACHE)
    print(meta, len(feats), Counter(k for _, _, k, _ in feats))



# ---------------------------------------------------------------- 1. safety
SEC_IND = {  # key -> (SSMSI label, unit of the rate denominator)
    "violences_sexuelles": "Violences sexuelles",
    "violences_physiques_hors_famille": "Violences physiques hors cadre familial",
    "violences_physiques_intrafamiliales": "Violences physiques intrafamiliales",
    "vols_avec_armes": "Vols avec armes",
    "vols_violents_sans_arme": "Vols violents sans arme",
    "vols_sans_violence_personnes": "Vols sans violence contre des personnes",
    "cambriolages_logement": "Cambriolages de logement",
    "vols_de_vehicule": "Vols de véhicule",
    "vols_dans_vehicules": "Vols dans les véhicules",
    "vols_accessoires_vehicules": "Vols d'accessoires sur véhicules",
    "destructions_degradations": "Destructions et dégradations volontaires",
    "usage_stupefiants": "Usage de stupéfiants",
    "usage_stupefiants_afd": "Usage de stupéfiants (AFD)",
    "trafic_stupefiants": "Trafic de stupéfiants",
    "escroqueries": "Escroqueries et fraudes aux moyens de paiement",
}
COMPOSITES = {
    "violence_personnes": {"violences_sexuelles": 0.35, "violences_physiques_hors_famille": 0.35,
                           "vols_violents_sans_arme": 0.20, "vols_avec_armes": 0.10},
    "atteintes_biens": {"cambriolages_logement": 0.40, "vols_de_vehicule": 0.15, "vols_dans_vehicules": 0.15,
                        "vols_accessoires_vehicules": 0.10, "destructions_degradations": 0.20},
}
SEC_YEARS = (2023, 2024, 2025)


def r4(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 4)


def cmd_securite():
    import pandas as pd
    scope = load_scope()
    codes = [c["insee"] for c in scope]
    lab2key = {v: k for k, v in SEC_IND.items()}
    d = pd.read_parquet(SEC_COM)
    code_col = d.columns[0]
    d = d[d[code_col].isin(codes) & d.annee.isin(SEC_YEARS)].copy()
    d["key"] = d.indicateur.astype(str).map(lab2key)
    assert d.key.notna().all(), "unknown indicator label in the SSMSI file"
    reg = pd.read_csv(SEC_REG, sep=";", decimal=",", encoding="utf-8-sig")
    reg = reg[(reg.Code_region == REGION_CODE) & reg.annee.isin(SEC_YEARS)]
    dep = pd.read_csv(SEC_DEP, sep=";", decimal=",", encoding="utf-8-sig", dtype={"Code_departement": str})
    dep = dep[dep.Code_departement.isin(DEPS) & dep.annee.isin(SEC_YEARS)]
    compl = pd.read_excel(SEC_COMPL, dtype=str)
    compl["CODGEO"] = compl.CODGEO.str.zfill(5)
    zone = dict(zip(compl.CODGEO, compl.zone_competence))
    last = max(SEC_YEARS)

    def ref_block(df):
        out = {}
        for lab, g in df.groupby("indicateur"):
            k = lab2key.get(str(lab))
            if not k:
                continue
            by = {int(r.annee): float(r.taux_pour_mille) for r in g.itertuples()}
            out[k] = {"taux_%d" % last: r4(by.get(last)), "taux_moy3": r4(sum(by[y] for y in SEC_YEARS) / 3),
                      "taux_par_annee": {str(y): r4(by[y]) for y in SEC_YEARS}}
        return out

    ref_idf = ref_block(reg)
    ref_dep = {dp: ref_block(dep[dep.Code_departement == dp]) for dp in DEPS}

    communes = {}
    rows = {(r[0], r.key, int(r.annee)): r for r in d[[code_col, "key", "annee", "nombre", "taux_pour_mille",
                                                         "est_diffuse", "insee_pop", "insee_pop_millesime",
                                                         "insee_log", "insee_log_millesime", "complement_info_nombre",
                                                         "complement_info_taux"]].itertuples(index=False)}
    for c in scope:
        code = c["insee"]
        any_row = rows[(code, "violences_sexuelles", last)]
        ent = {"nom": c["name"], "departement": c["department"], "population": int(any_row.insee_pop),
               "population_millesime": int(any_row.insee_pop_millesime), "logements": int(any_row.insee_log),
               "logements_millesime": int(any_row.insee_log_millesime),
               "zone_competence": zone.get(code), "indicateurs": {}, "composites": {}}
        for k in SEC_IND:
            yr = {}
            est_vals, pub_vals, pub_n = [], [], []
            for y in SEC_YEARS:
                r = rows[(code, k, y)]
                diff = r.est_diffuse == "diff"
                yr[str(y)] = {"diffuse": diff, "nombre": (int(r.nombre) if diff else None),
                              "taux": r4(r.taux_pour_mille) if diff else None,
                              "repli_taux_dep_non_diffuses": None if diff else r4(r.complement_info_taux),
                              "repli_nombre_dep_non_diffuses": None if diff else r4(r.complement_info_nombre)}
                if diff:
                    pub_vals.append(float(r.taux_pour_mille)); pub_n.append(float(r.nombre))
                    est_vals.append(float(r.taux_pour_mille))
                else:
                    est_vals.append(float(r.complement_info_taux))
            full = len(pub_vals) == len(SEC_YEARS)
            lastr = yr[str(last)]
            idf = ref_idf[k]
            est3 = sum(est_vals) / len(est_vals)
            ent["indicateurs"][k] = {
                "diffuse_%d" % last: lastr["diffuse"], "nombre_%d" % last: lastr["nombre"],
                "taux_%d" % last: lastr["taux"],
                "annees_diffusees": len(pub_vals),
                "nombre_moy3": r4(sum(pub_n) / 3) if full else None,
                "taux_moy3": r4(sum(pub_vals) / 3) if full else None,
                "taux_moy3_estime": r4(est3), "estime": not full,
                "ratio_idf_moy3": r4(sum(pub_vals) / 3 / idf["taux_moy3"]) if full else None,
                "ratio_idf_moy3_estime": r4(est3 / idf["taux_moy3"]),
                "ratio_idf_%d" % last: r4(lastr["taux"] / idf["taux_%d" % last]) if lastr["diffuse"] else None,
                "rang": None, "percentile": None, "rang_%d" % last: None, "percentile_%d" % last: None,
                "par_annee": yr}
        communes[code] = ent

    # ranks / percentiles among the communes of the scope with a published value
    n_ranked = {}
    for k in SEC_IND:
        for field, rk, pk in (("taux_moy3", "rang", "percentile"),
                              ("taux_%d" % last, "rang_%d" % last, "percentile_%d" % last)):
            vals = {c: e["indicateurs"][k][field] for c, e in communes.items() if e["indicateurs"][k][field] is not None}
            for c, (rank, pct) in percentile_rank(vals).items():
                communes[c]["indicateurs"][k][rk] = rank
                communes[c]["indicateurs"][k][pk] = pct
            n_ranked[k + ("" if field == "taux_moy3" else "_%d" % last)] = len(vals)

    # composites: weighted mean of (commune rate / Ile-de-France rate), 3-year average, 1.0 = regional level
    for name, weights in COMPOSITES.items():
        vals = {}
        for c, e in communes.items():
            idx = sum(w * e["indicateurs"][k]["ratio_idf_moy3_estime"] for k, w in weights.items())
            w_est = sum(w for k, w in weights.items() if e["indicateurs"][k]["estime"])
            somme = sum(e["indicateurs"][k]["taux_moy3_estime"] for k in weights)
            last_ok = all(e["indicateurs"][k]["diffuse_%d" % last] for k in weights if k != "vols_avec_armes")
            e["composites"][name] = {
                "indice": r4(idx), "poids_estime": round(w_est, 2),
                "composantes_estimees": [k for k in weights if e["indicateurs"][k]["estime"]],
                "fiable": w_est <= 0.2 + 1e-9,
                "somme_taux_moy3": r4(somme),
                "detail": {k: {"poids": w, "ratio_idf": e["indicateurs"][k]["ratio_idf_moy3_estime"],
                               "contribution": r4(w * e["indicateurs"][k]["ratio_idf_moy3_estime"])}
                           for k, w in weights.items()},
                "rang": None, "percentile": None, "quintile": None,
                "rang_parmi_fiables": None, "percentile_parmi_fiables": None}
            vals[c] = idx
        for c, (rank, pct) in percentile_rank(vals).items():
            communes[c]["composites"][name].update(rang=rank, percentile=pct, quintile=min(5, int(pct // 20) + 1))
        ok = {c: v for c, v in vals.items() if communes[c]["composites"][name]["fiable"]}
        for c, (rank, pct) in percentile_rank(ok).items():
            communes[c]["composites"][name].update(rang_parmi_fiables=rank, percentile_parmi_fiables=pct)
        n_ranked[name] = len(vals); n_ranked[name + "_fiables"] = len(ok)

    # scope distribution per indicator (published 3-year averages only)
    ref_scope = {}
    for k in SEC_IND:
        v = sorted(e["indicateurs"][k]["taux_moy3"] for e in communes.values() if e["indicateurs"][k]["taux_moy3"] is not None)
        q = lambda p: r4(v[min(len(v) - 1, int(round(p * (len(v) - 1))))]) if v else None
        ref_scope[k] = {"n_publies": len(v), "q1": q(.25), "mediane": q(.5), "q3": q(.75), "min": q(0), "max": q(1)}

    meta = {
        "generated": TODAY, "script": "build/build_context.py securite",
        "source": {
            "name": "SSMSI (ministère de l'Intérieur) - Bases statistiques communale, départementale et régionale de la "
                    "délinquance enregistrée par la police et la gendarmerie nationales",
            "edition": "juillet 2026 (fichiers produits le 2026-06-25, géographie communale au 1er janvier 2026)",
            "url": "https://www.data.gouv.fr/datasets/bases-statistiques-communale-departementale-et-regionale-de-la-delinquance-enregistree-par-la-police-et-la-gendarmerie-nationales",
            "licence": "Licence Ouverte 2.0", "files": [SEC_COM.name, SEC_DEP.name, SEC_REG.name, SEC_COMPL.name],
            "downloaded": datetime.date.fromtimestamp(SEC_COM.stat().st_mtime).isoformat()},
        "annees": list(SEC_YEARS), "derniere_annee": last, "communes": len(communes),
        "indicateurs": {k: {"libelle_ssmsi": v,
                            "denominateur": "1000 logements" if k == "cambriolages_logement" else "1000 habitants"}
                        for k, v in SEC_IND.items()},
        "n_classes": n_ranked,
        "composites": {
            "formule": "indice = somme des poids x (taux_moy3_estime de la commune / taux_moy3 de la région %s) ; "
                       "1.0 = niveau moyen de la région sur %d-%d" % (REGION_LABEL, SEC_YEARS[0], last),
            "poids": COMPOSITES,
            "exclus": "violences_physiques_intrafamiliales (pas une mesure de sécurité de rue), vols sans violence, "
                      "stupéfiants (mesure l'activité des services), escroqueries (lieu de résidence de la victime)",
            "fiable": "vrai si le poids des composantes estimées (non diffusées au moins une des 3 années) est <= 0.2"},
        "definitions": {
            "diffuse_AAAA": "est_diffuse == 'diff' dans la base (la commune a plus de 5 faits 3 années de suite, ou 0 fait)",
            "nombre_AAAA / taux_AAAA": "colonnes nombre / taux_pour_mille de la base, null si non diffusé",
            "taux_moy3": "moyenne simple des taux des 3 années, null si une année au moins n'est pas diffusée",
            "nombre_moy3": "moyenne des nombres de faits des 3 années (même condition)",
            "taux_moy3_estime": "comme taux_moy3 mais chaque année non diffusée est remplacée par complement_info_taux "
                                "(taux moyen des communes non diffusées du même département, même année, même indicateur : "
                                "c'est le repli documenté par le SSMSI, pas une valeur propre à la commune)",
            "estime": "vrai si au moins une des 3 années est un repli",
            "annees_diffusees": "nombre d'années diffusées parmi les 3",
            "ratio_idf_*": "taux de la commune / taux de la région %s (base régionale, même édition)" % REGION_LABEL,
            "rang / percentile": "parmi les communes du périmètre dont taux_moy3 est publié (n dans n_classes) ; rang 1 = "
                                 "taux le plus bas ; percentile = part (0-100) des autres communes classées ayant un taux "
                                 "strictement plus bas",
            "par_annee": "lignes sources : diffuse, nombre, taux, et les deux colonnes de repli de la base",
            "composites.*.rang/percentile/quintile": "parmi toutes les communes du périmètre (valeurs estimées comprises) ; "
                                                     "quintile 1 = cinquième le plus bas",
            "composites.*.rang_parmi_fiables": "même chose, restreint aux communes où fiable est vrai",
            "composites.*.somme_taux_moy3": "somme brute des taux_moy3_estime des composantes (unités de compte "
                                            "hétérogènes, donnée pour la traçabilité seulement)",
            "zone_competence": "ZPN police nationale, ZGN gendarmerie (fichier complémentaire SSMSI)",
            "population / logements": "insee_pop / insee_log de la base pour la dernière année (millésimes indiqués)"},
        "limites": "voir securite_sources.md",
    }
    out = {"meta": meta,
           "reference": {"ile_de_france": ref_idf, "departements": ref_dep, "perimetre": ref_scope},
           "communes": communes}
    out["contexte_femmes_transports"] = contexte_series()
    write_json(DATA / "securite_communes.json", out, compact=True)


def contexte_series():
    """Regional / national context only (no communal grain exists): SSMSI 'base des séries chronologiques'."""
    import csv
    path = RAW / "securite" / "ssmsi-series-chronologiques.csv"
    if not path.exists():
        return None
    sel = {}
    with open(path, encoding="latin-1") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r["Periodicite"] != "Annuelle" or r["Statistique"] != "Nombre":
                continue
            z, ind, sous, dec = r["Zone_geographique"], r["Indicateur"], r["Sous_indicateur"], r["Declinaison"]
            key = None
            if z in ("France", REGION_LABEL) and sous in ("Réseaux de transports en commun", "Ensemble des lieux hors transport en commun")                     and ind in ("Violences sexuelles", "Violences physiques", "Vols et tentatives de vols avec violence")                     and dec == "Non Renseigné":
                key = "%s|%s|%s" % (ind, "transports_en_commun" if sous.startswith("Réseaux") else "hors_transports", z)
            elif ind == "Outrages sexistes" and z == "France":
                key = "Outrages sexistes|tous lieux|France"
            elif ind == "Violences sexuelles" and z == "France" and dec in ("Hors cadre familial", "Intrafamiliales"):
                key = "Violences sexuelles|%s|France" % dec
            if key:
                try:
                    sel.setdefault(key + "|" + r["Unite_de_compte"], {})[r["Unite_temps"]] = float(r["Valeurs"].replace(",", "."))
                except ValueError:
                    pass
    return {"note": "CONTEXTE, non utilisable pour noter une commune : séries annuelles France et région seulement "
                    "(nombre de victimes enregistrées). Clé = indicateur|lieu ou déclinaison|zone|unité de compte.",
            "source": "SSMSI, base des séries chronologiques (data.gouv.fr), fichier ssmsi-series-chronologiques.csv, "
                      "téléchargé le " + datetime.date.fromtimestamp(path.stat().st_mtime).isoformat(),
            "url": "https://www.data.gouv.fr/datasets/service-statistique-ministeriel-de-la-securite-interieure-base-des-series-chronologiques",
            "series": {k: dict(sorted(v.items())) for k, v in sorted(sel.items())}}


# ---------------------------------------------------------------- QPV
def cmd_qpv():
    from shapely.geometry import shape, mapping
    from shapely.ops import unary_union
    contours = load_contours()
    scope = load_scope()
    scope_l93 = unary_union([to_l93(contours[c["insee"]]) for c in scope]).buffer(BUFFER_M)
    src = RAW / "qpv" / "GEOJSON" / "QP2024_France_hexagonale_LB93.geojson"
    g = json.load(open(src, encoding="utf-8"))
    feats = []
    for ft in g["features"]:
        if ft["properties"].get("insee_dep") not in DEPS:
            continue
        geom = shape(ft["geometry"])
        if not geom.intersects(scope_l93):
            continue
        simp = geom.simplify(3.0)
        w = to_wgs(simp)
        p = ft["properties"]
        feats.append({"type": "Feature",
                      "properties": {"code_qp": p["code_qp"], "nom": p["lib_qp"], "insee_com": p["insee_com"],
                                     "communes": p["lib_com"], "departement": p["insee_dep"],
                                     "surface_ha": round(geom.area / 1e4, 1)},
                      "geometry": json.loads(json.dumps(mapping(w), default=float),
                                             parse_float=lambda x: round(float(x), 6))})
    out = {"type": "FeatureCollection",
           "meta": {"generated": TODAY, "script": "build/build_context.py qpv",
                    "source": "ANCT - Quartiers prioritaires de la politique de la ville (QPV) 2024, périmètres "
                              "(décret n° 2023-1314 du 28 décembre 2023), fichier QP2024_France_hexagonale_LB93.geojson",
                    "url": "https://www.data.gouv.fr/datasets/quartiers-prioritaires-de-la-politique-de-la-ville-qpv",
                    "licence": "Licence Ouverte", "count": len(feats),
                    "note": "Périmètre socio-économique (concentration de bas revenus). CE N'EST PAS une mesure de "
                            "délinquance. À n'afficher que comme contexte facultatif.",
                    "emprise": "QPV des départements de la région qui touchent les communes du périmètre + 1,5 km ; géométrie "
                               "simplifiée à 3 m, WGS84"},
           "features": feats}
    write_json(DATA / "qpv.geojson", out, compact=True)


# ---------------------------------------------------------------- 2. points of interest (OSM + BPE)
HYPER = ("carrefour", "auchan", "e leclerc", "centre commercial e leclerc", "leclerc", "geant casino", "geant",
         "hyper u", "cora", "intermarche hyper", "casino hyperfrais", "carrefour hypermarche", "auchan hypermarche")
PROXI = ("carrefour city", "carrefour express", "carrefour contact", "carrefour montagne", "carrefour bio", "franprix",
         "monop", "g20", "diagonal", "diago", "coccinelle express", "coccimarket", "cocci market", "coccimarket city",
         "u express", "utile", "intermarche express", "e leclerc express", "casino shop", "petit casino",
         "le petit casino", "vival", "spar", "proxi", "8 a huit", "sitis", "sitis market", "le marche d a cote",
         "my auchan", "auchan pieton", "rapid market", "votre marche", "panier sympa", "auchan piéton")
BIO = ("naturalia", "biocoop", "la vie claire", "bio c bon", "natureo", "les comptoirs de la bio", "so bio",
       "marcel fils", "l eau vive", "satoriz", "les nouveaux robinson", "le grand panier bio", "bio c  bon")
FUEL = ("totalenergies", "total", "esso", "bp", "shell", "avia", "total access", "esso express")
NOT_FOOD = ("normal", "wefix", "action", "primaprix")
WALK_NO = ("private", "no")
BPE_TYPES = {"B104": ("supermarche", "hypermarche"), "B105": ("supermarche", "supermarche"),
             "B201": ("superette_epicerie", "superette"), "B202": ("superette_epicerie", "epicerie"),
             "B205": ("surgeles", None), "B207": ("boulangerie", None), "D307": ("pharmacie", None),
             "D265": ("medecin", "generaliste"), "F101": ("piscine", None), "F303": ("cinema", None),
             "F307": ("bibliotheque", None), "F315": ("theatre", "arts_du_spectacle")}


def classify(tags, kind, area_m2):
    """-> (cat, sub) or None. One category per object; the order of the tests is the priority."""
    shop, am, le = tags.get("shop"), tags.get("amenity"), tags.get("leisure")
    hc = tags.get("healthcare")
    b = norm(tags.get("brand") or tags.get("name"))
    nm = norm(tags.get("name"))
    access = tags.get("access")
    if shop:
        shop0 = shop.split(";")[0]
        if shop0 in ("vacant", "no"):
            return None
        if shop0 == "frozen_food" or b == "picard" or b.startswith("picard "):
            return ("surgeles", None)
        is_bio = (any(b == x or b.startswith(x + " ") for x in BIO) or any(nm.startswith(x) for x in BIO)
                  or (tags.get("organic") == "only" and shop0 in ("supermarket", "convenience", "health_food", "organic")))
        if is_bio and shop0 in ("supermarket", "convenience", "health_food", "organic", "greengrocer", "yes"):
            return ("bio", None)
        if shop0 == "supermarket":
            if b in NOT_FOOD:
                return ("commerce_autre", "variety_store")
            if "drive" in b or "drive" in nm:
                return ("supermarche", "drive")
            if any(b == x or b.startswith(x + " ") for x in PROXI) or any(nm.startswith(x) for x in PROXI):
                return ("supermarche", "proximite")
            hyper_brand = b in HYPER or nm in HYPER
            if (hyper_brand and not (area_m2 and area_m2 < 2500)) or (area_m2 and area_m2 >= 6000):
                return ("supermarche", "hypermarche")
            return ("supermarche", "supermarche")
        if shop0 == "convenience":
            if b in FUEL or shop != "convenience":
                return ("commerce_autre", "station_service_boutique")
            return ("superette_epicerie", None)
        if shop0 == "bakery":
            return ("boulangerie", "boulangerie")
        if shop0 == "pastry":
            return ("boulangerie", "patisserie")
        return ("commerce_autre", shop0)
    if am == "pharmacy":
        return ("pharmacie", None)
    if am == "restaurant":
        return ("restaurant", None)
    if am == "fast_food":
        return ("restauration_rapide", None)
    if am in ("cafe", "ice_cream"):
        return ("cafe", "glacier" if am == "ice_cream" else None)
    if am in ("bar", "pub"):
        return ("bar", None)
    if am == "marketplace":
        return ("marche", "couvert" if tags.get("building") or tags.get("covered") == "yes" else None)
    if am == "cinema":
        return ("cinema", None)
    if am == "theatre":
        return ("theatre", None)
    if am == "library":
        return None if access in WALK_NO else ("bibliotheque", None)
    if am == "arts_centre":
        return ("centre_culturel", None)
    if tags.get("tourism") == "museum":
        return ("musee", None)
    if am == "doctors" or hc == "doctor":
        return ("medecin", None)
    if am == "clinic" or hc in ("centre", "clinic"):
        return ("centre_medical", None)
    if am == "hospital":
        return ("hopital", None)
    sport = tags.get("sport", "")
    if le in ("sports_centre", "water_park") and ("swimming" in sport or le == "water_park") and access not in WALK_NO:
        return ("piscine", "centre_aquatique")
    if le == "swimming_pool":
        # private garden pools are massively mapped: keep only named pools that are not private
        if tags.get("name") and access not in ("private", "no"):
            return ("piscine", "bassin")
        return None
    if le in ("sports_centre", "stadium", "sports_hall"):
        return None if access in WALK_NO else ("sport", le)
    if le == "fitness_centre":
        return ("sport", "fitness_centre")
    if le == "pitch":
        return None if access in WALK_NO else ("terrain_sport", sport.split(";")[0] or None)
    if le == "park":
        if access in WALK_NO or (kind == "area" and area_m2 < 2000) or (kind == "point" and not tags.get("name")):
            return None
        return ("parc", None)
    if le == "garden":
        if access in WALK_NO or tags.get("garden:type") in ("residential", "private") or kind != "area" \
                or area_m2 < 2000 or not (tags.get("name") or access in ("yes", "permissive")):
            return None
        return ("jardin", None)
    if tags.get("landuse") == "forest" or tags.get("natural") == "wood":
        if kind != "area" or area_m2 < 10000 or access in WALK_NO:
            return None
        return ("foret", None)
    return None


def dedupe(items, radius):
    """items: list of dicts with x,y (L93), name, kind. Same category only. Two objects are the same POI when they are
    closer than `radius` and have the same normalised name or one of them has no name. Keeps named > area > point."""
    items = sorted(items, key=lambda p: (0 if p["name"] else 1, 0 if p["kind"] == "area" else 1, p["osm"]))
    grid = defaultdict(list)
    kept = []
    for p in items:
        gx, gy = int(p["x"] // radius), int(p["y"] // radius)
        dup = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in grid[(gx + dx, gy + dy)]:
                    if (p["x"] - q["x"]) ** 2 + (p["y"] - q["y"]) ** 2 <= radius * radius and \
                            (not p["name"] or not q["name"] or norm(p["name"]) == norm(q["name"])):
                        dup = True
                        if not q.get("area_m2") and p.get("area_m2"):
                            q["area_m2"] = p["area_m2"]
                        q.setdefault("osm_doublons", []).append(p["osm"])
                        break
                if dup:
                    break
            if dup:
                break
        if not dup:
            kept.append(p)
            grid[(gx, gy)].append(p)
    return kept


def rcoords(geom, nd=5):
    from shapely.geometry import mapping
    return json.loads(json.dumps(mapping(geom)), parse_float=lambda x: round(float(x), nd))


class CommuneLocator:
    def __init__(self, contours):
        from shapely import STRtree
        self.codes = list(contours)
        self.geoms = [to_l93(contours[c]) for c in self.codes]
        self.tree = STRtree(self.geoms)

    def locate(self, pt):
        for i in self.tree.query(pt, predicate="intersects"):
            return self.codes[int(i)]
        return None


def load_bpe(scope_buf):
    """BPE 2025 equipments of the selected types inside the buffered scope -> list of dicts (L93 coordinates)."""
    import pyarrow.parquet as pq, pyarrow.compute as pc
    from shapely.geometry import Point
    from shapely import prepared
    cols = ["TYPEQU", "NOMRS", "DEPCOM", "DEP", "LAMBERT_X", "LAMBERT_Y", "LONGITUDE", "LATITUDE", "QUALITE_XY"]
    t = pq.read_table(RAW / "bpe" / "BPE25.parquet", columns=cols,
                      filters=[("DEP", "in", list(DEPS)), ("TYPEQU", "in", list(BPE_TYPES))])
    prep = prepared.prep(scope_buf)
    out = []
    for r in t.to_pylist():
        if r["LAMBERT_X"] is None or r["LAMBERT_Y"] is None:
            out.append(dict(r, x=None, y=None, inside=None))
            continue
        out.append(dict(r, x=r["LAMBERT_X"], y=r["LAMBERT_Y"], inside=prep.contains(Point(r["LAMBERT_X"], r["LAMBERT_Y"]))))
    return out


def cmd_poi():
    import warnings; warnings.simplefilter("ignore", DeprecationWarning)
    from shapely.geometry import Point, mapping
    from shapely.ops import unary_union
    from shapely import prepared, STRtree
    import shapely
    cache = pickle.load(open(OSM_CACHE, "rb"))
    contours = load_contours()
    scope = load_scope()
    scope_codes = {c["insee"] for c in scope}
    scope_buf = unary_union([to_l93(contours[c]) for c in scope_codes]).buffer(BUFFER_M)
    prep = prepared.prep(scope_buf)
    loc = CommuneLocator(contours)
    to_l93_init()
    fwd = _TR[0].transform

    pois = defaultdict(list)       # cat -> items
    greens, waters, walk, rivers_l, ped = [], [], [], [], []
    for oid, tags, kind, g in cache["features"]:
        if kind == "point":
            x, y = fwd(g[0], g[1])
            pt = Point(x, y)
            if not prep.contains(pt):
                continue
            c = classify(tags, kind, None)
            if c:
                pois[c[0]].append({"osm": oid, "cat": c[0], "sub": c[1], "name": tags.get("name"),
                                   "brand": tags.get("brand"), "x": x, "y": y, "kind": kind})
        elif kind == "area":
            gl = to_l93(g)
            if not gl.is_valid:
                gl = gl.buffer(0)
            if gl.is_empty or not prep.intersects(gl):
                continue
            a = gl.area
            if tags.get("natural") == "water" or tags.get("waterway") == "riverbank":
                if tags.get("water") not in ("wastewater", "basin", "reflecting_pool", "fountain", "ditch", "drain") \
                        and (tags.get("water") in ("river", "canal", "lake") or tags.get("waterway") == "riverbank"
                             or a >= 20000) and tags.get("tunnel") is None:
                    waters.append({"osm": oid, "name": tags.get("name"), "water": tags.get("water") or "riverbank",
                                   "geom": gl, "area_m2": a})
                continue
            c = classify(tags, kind, a)
            if not c:
                continue
            rp = gl.representative_point() if c[0] in ("parc", "jardin", "foret") else gl.centroid
            if not gl.contains(rp):
                rp = gl.representative_point()
            if not prep.contains(rp):
                continue
            it = {"osm": oid, "cat": c[0], "sub": c[1], "name": tags.get("name"), "brand": tags.get("brand"),
                  "x": rp.x, "y": rp.y, "kind": kind, "area_m2": round(a)}
            pois[c[0]].append(it)
            if c[0] in ("parc", "jardin", "foret"):
                greens.append(dict(it, geom=gl))
        else:  # line
            hw = tags.get("highway")
            if tags.get("waterway") in WATERWAY_LINE:
                if tags.get("tunnel") is None and (tags.get("waterway") == "river" or tags.get("name")):
                    gl = to_l93(g)
                    if prep.intersects(gl):
                        rivers_l.append({"osm": oid, "name": tags.get("name"), "waterway": tags["waterway"], "geom": gl})
                continue
            if tags.get("access") in WALK_NO or tags.get("foot") in ("no", "private") or tags.get("tunnel") \
                    or tags.get("indoor") == "yes":
                continue
            gl = to_l93(g)
            if not prep.intersects(gl):
                continue
            if hw == "pedestrian":
                ped.append({"osm": oid, "name": tags.get("name"), "geom": gl})
            if hw in ("pedestrian", "footway", "path", "cycleway", "track"):
                walk.append({"osm": oid, "name": tags.get("name"), "highway": hw, "geom": gl})

    radius = {"supermarche": 40.0, "pharmacie": 25.0, "parc": 0.5, "jardin": 0.5, "foret": 0.5, "terrain_sport": 2.0}
    counts_raw = {k: len(v) for k, v in pois.items()}
    for cat in list(pois):
        pois[cat] = dedupe(pois[cat], radius.get(cat, 25.0))
    # a bio / frozen shop tagged both as supermarket node and separate object stays in its own class (classes are exclusive)
    # pools: a named basin inside an aquatic centre already kept -> drop the basin (150 m)
    centres = [p for p in pois["piscine"] if p["sub"] == "centre_aquatique"]
    pois["piscine"] = centres + [p for p in pois["piscine"] if p["sub"] == "bassin" and not any(
        (p["x"] - q["x"]) ** 2 + (p["y"] - q["y"]) ** 2 < 150 ** 2 for q in centres)]
    pois["piscine"] = dedupe([dict(p, name=None, _n=p["name"]) for p in pois["piscine"]], 120.0)
    for p in pois["piscine"]:
        p["name"] = p.pop("_n")

    inv = _TR[1].transform

    def feature(p):
        lon, lat = inv(p["x"], p["y"])
        pr = {"cat": p["cat"], "sub": p["sub"], "name": p["name"], "brand": p.get("brand"), "osm": p["osm"],
              "insee": loc.locate(Point(p["x"], p["y"]))}
        if p.get("area_m2"):
            pr["area_m2"] = p["area_m2"]
        return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                "properties": {k: v for k, v in pr.items() if v is not None or k in ("name", "sub", "insee")}}

    main_feats, shop_feats = [], []
    for cat in sorted(pois):
        for p in pois[cat]:
            (shop_feats if cat == "commerce_autre" else main_feats).append(feature(p))
    counts = dict(Counter(f["properties"]["cat"] for f in main_feats))
    counts_sub = Counter((f["properties"]["cat"], f["properties"]["sub"]) for f in main_feats if f["properties"]["sub"])
    in_scope = Counter(f["properties"]["cat"] for f in main_feats if f["properties"]["insee"] in scope_codes)

    # ---- BPE second source + completeness check
    bpe = load_bpe(scope_buf)
    bpe_in = [b for b in bpe if b["inside"]]
    bpe_feats = []
    for b in bpe_in:
        cat, sub = BPE_TYPES[b["TYPEQU"]]
        lon, lat = inv(b["x"], b["y"])
        bpe_feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                          "properties": {"cat": cat, "sub": sub, "typequ": b["TYPEQU"], "name": b["NOMRS"],
                                         "insee": b["DEPCOM"], "qualite_xy": b["QUALITE_XY"]}})

    # pharmacies known to the BPE (FINESS) with no OSM pharmacy within 100 m: added, flagged src = "bpe"
    ph_tree = STRtree([Point(p["x"], p["y"]) for p in pois["pharmacie"]])
    n_bpe_only = 0
    for b in bpe_in:
        if b["TYPEQU"] == "D307" and b["QUALITE_XY"] in ("A", "B") and not len(
                ph_tree.query(Point(b["x"], b["y"]).buffer(100.0), predicate="intersects")):
            lon, lat = inv(b["x"], b["y"])
            main_feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                               "properties": {"cat": "pharmacie", "sub": "bpe_seul", "name": b["NOMRS"], "src": "bpe",
                                              "insee": b["DEPCOM"]}})
            n_bpe_only += 1
    counts["pharmacie_bpe_seul"] = n_bpe_only

    def match_rate(bpe_types, osm_cats, dist, good_only=True):
        """share of BPE points (well geolocated) with an OSM point of the given categories within dist metres,
        and share of OSM points with a BPE point within dist."""
        bp = [b for b in bpe_in if b["TYPEQU"] in bpe_types and (not good_only or b["QUALITE_XY"] in ("A", "B"))]
        op = [p for c in osm_cats for p in pois[c] if c != "supermarche" or p["sub"] != "drive"]
        if not bp or not op:
            return None
        to = STRtree([Point(p["x"], p["y"]) for p in op]); tb = STRtree([Point(b["x"], b["y"]) for b in bp])
        hit_b = sum(1 for b in bp if len(to.query(Point(b["x"], b["y"]).buffer(dist), predicate="intersects")))
        hit_o = sum(1 for p in op if len(tb.query(Point(p["x"], p["y"]).buffer(dist), predicate="intersects")))
        return {"bpe_n": len(bp), "bpe_retrouves_dans_osm": hit_b, "part_bpe_retrouvee": round(hit_b / len(bp), 3),
                "osm_n": len(op), "osm_retrouves_dans_bpe": hit_o, "part_osm_retrouvee": round(hit_o / len(op), 3),
                "distance_m": dist}

    qual = Counter(b["QUALITE_XY"] for b in bpe_in)
    controle = {
        "qualite_xy_bpe": dict(qual),
        "pharmacie": match_rate({"D307"}, ["pharmacie"], 100),
        "supermarche_hyper (BPE B104+B105 vs OSM supermarche+bio)": match_rate({"B104", "B105"}, ["supermarche", "bio"], 150),
        "alimentaire_tous (BPE B104+B105+B201+B202 vs OSM supermarche+superette_epicerie+bio)":
            match_rate({"B104", "B105", "B201", "B202"}, ["supermarche", "superette_epicerie", "bio"], 100),
        "boulangerie": match_rate({"B207"}, ["boulangerie"], 100),
        "medecin (BPE D265 vs OSM medecin+centre_medical)": match_rate({"D265"}, ["medecin", "centre_medical"], 100),
        "cinema": match_rate({"F303"}, ["cinema"], 200),
        "bibliotheque": match_rate({"F307"}, ["bibliotheque"], 200),
    }
    # per commune counts (scope communes)
    par_commune = {}
    osm_by = defaultdict(Counter)
    for f in main_feats:
        pr = f["properties"]
        if pr.get("src") == "bpe":
            continue
        key = pr["cat"] + ("_" + pr["sub"] if pr["cat"] == "supermarche" and pr["sub"] else "")
        osm_by[pr["insee"]][key] += 1
    bpe_by = defaultdict(Counter)
    for b in bpe:
        bpe_by[b["DEPCOM"]][b["TYPEQU"]] += 1
    for code in scope_codes:
        o, b = osm_by[code], bpe_by[code]
        par_commune[code] = {
            "osm": {"pharmacie": o["pharmacie"], "hypermarche": o["supermarche_hypermarche"],
                    "supermarche": o["supermarche_supermarche"], "proximite": o["supermarche_proximite"],
                    "drive": o["supermarche_drive"], "superette_epicerie": o["superette_epicerie"], "bio": o["bio"],
                    "surgeles": o["surgeles"], "boulangerie": o["boulangerie"], "medecin": o["medecin"],
                    "centre_medical": o["centre_medical"]},
            "bpe": {"pharmacie_D307": b["D307"], "hypermarche_B104": b["B104"], "supermarche_B105": b["B105"],
                    "superette_B201": b["B201"], "epicerie_B202": b["B202"], "surgeles_B205": b["B205"],
                    "boulangerie_B207": b["B207"], "medecin_generaliste_D265": b["D265"], "bassin_natation_F101": b["F101"],
                    "cinema_F303": b["F303"], "bibliotheque_F307": b["F307"], "arts_du_spectacle_F315": b["F315"]}}
    tot = lambda src, k: sum(v[src][k] for v in par_commune.values())
    controle["totaux_perimetre"] = {
        "pharmacie": {"osm": tot("osm", "pharmacie"), "bpe": tot("bpe", "pharmacie_D307")},
        "hyper+supermarche": {"osm_hyper+super+proximite": tot("osm", "hypermarche") + tot("osm", "supermarche") + tot("osm", "proximite"),
                              "osm_hyper+super": tot("osm", "hypermarche") + tot("osm", "supermarche"),
                              "bpe_B104+B105": tot("bpe", "hypermarche_B104") + tot("bpe", "supermarche_B105")},
        "alimentaire_general": {"osm_supermarche+superette_epicerie+bio": tot("osm", "hypermarche") + tot("osm", "supermarche") + tot("osm", "proximite") + tot("osm", "superette_epicerie") + tot("osm", "bio"),
                                "bpe_B104+B105+B201+B202": sum(tot("bpe", k) for k in ("hypermarche_B104", "supermarche_B105", "superette_B201", "epicerie_B202"))},
        "boulangerie": {"osm": tot("osm", "boulangerie"), "bpe": tot("bpe", "boulangerie_B207")},
        "medecin": {"osm_medecin+centre_medical": tot("osm", "medecin") + tot("osm", "centre_medical"), "bpe_generalistes_D265": tot("bpe", "medecin_generaliste_D265")}}

    src_osm = {"name": "OpenStreetMap, extrait régional", "file": cache["meta"]["pbf"],
               "file_date": cache["meta"]["pbf_mtime"], "licence": "ODbL 1.0 (© les contributeurs d'OpenStreetMap)"}
    emprise = "communes du périmètre (communes_scope.json) + tampon de 1,5 km"
    props = {"src": "absent = OpenStreetMap ; 'bpe' = pharmacie de la BPE 2025 sans pharmacie OSM à moins de 100 m (sub = bpe_seul, pas d'identifiant osm)", "cat": "catégorie (voir categories)", "sub": "sous-classe ou null", "name": "tag name", "brand": "tag brand",
             "osm": "identifiant OSM : n = node, w = way, r = relation", "area_m2": "surface du polygone OSM (emprise au sol "
             "pour un commerce, surface pour un espace vert), absente pour un point",
             "insee": "commune contenant le point (contours geo.api.gouv.fr), null hors des départements chargés (Paris)"}
    cats = {
        "supermarche": "shop=supermarket ; sub = hypermarche (enseigne d'hyper ou emprise >= 6000 m2, et pas < 2500 m2) / "
                       "supermarche / proximite (enseignes de petit format : Carrefour City, Franprix, G20, Monop', U Express...) / "
                       "drive (retrait seulement, à exclure d'un critère à pied)",
        "superette_epicerie": "shop=convenience (classe inférieure ; hors boutiques de station-service)",
        "bio": "enseignes bio (Naturalia, Biocoop, La Vie Claire, Bio c' Bon, NaturéO...) ou organic=only sur un supermarché / une supérette",
        "surgeles": "shop=frozen_food (Picard, Thiriet...)",
        "pharmacie": "amenity=pharmacy", "boulangerie": "shop=bakery (sub boulangerie) et shop=pastry (sub patisserie)",
        "restaurant": "amenity=restaurant", "restauration_rapide": "amenity=fast_food", "cafe": "amenity=cafe, ice_cream (sub glacier)",
        "bar": "amenity=bar, pub", "marche": "amenity=marketplace (sub couvert si bâtiment ou covered=yes)",
        "cinema": "amenity=cinema", "theatre": "amenity=theatre", "bibliotheque": "amenity=library (non privée)",
        "centre_culturel": "amenity=arts_centre", "musee": "tourism=museum",
        "parc": "leisure=park, non privé, >= 2000 m2 (point = point intérieur du polygone, area_m2)",
        "jardin": "leisure=garden nommé ou d'accès public, non résidentiel, >= 2000 m2",
        "foret": "landuse=forest ou natural=wood >= 1 ha, non privé (le point est un point intérieur : pour la distance à "
                 "une forêt utiliser espaces_verts.geojson)",
        "sport": "leisure=sports_centre, stadium, sports_hall (non privés), fitness_centre ; sub = valeur du tag",
        "terrain_sport": "leisure=pitch non privé ; sub = sport",
        "piscine": "leisure=sports_centre/water_park avec sport=swimming (sub centre_aquatique) ou leisure=swimming_pool nommé et "
                   "non privé (sub bassin) ; un par site (120 m)",
        "medecin": "amenity=doctors ou healthcare=doctor", "centre_medical": "amenity=clinic, healthcare=centre/clinic",
        "hopital": "amenity=hospital"}
    dedup = ("même catégorie, distance < 25 m (40 m pour supermarche) et même nom normalisé ou l'un des deux sans nom : "
             "on garde l'objet nommé, sinon le polygone ; les nodes, ways et relations (multipolygones) sont lus, "
             "centroïde pour les surfaces")
    write_json(DATA / "poi.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi", "source": src_osm, "emprise": emprise,
                 "properties": props, "categories": cats, "deduplication": dedup,
                 "counts": dict(sorted(counts.items())), "counts_dans_communes_du_perimetre": dict(sorted(in_scope.items())),
                 "counts_sub": {"%s/%s" % k: v for k, v in sorted(counts_sub.items()) if k[0] in
                                ("supermarche", "boulangerie", "piscine", "sport", "marche", "cafe")},
                 "counts_avant_deduplication": dict(sorted((k, v) for k, v in counts_raw.items() if k != "commerce_autre")),
                 "controle_bpe": controle},
        "features": main_feats}, compact=True)
    write_json(DATA / "poi_commerces.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi", "source": src_osm, "emprise": emprise,
                 "note": "tous les autres shop=* (hors vacant) ; cat = commerce_autre, sub = valeur du tag shop. Sert à la "
                         "densité commerçante (centre-ville) avec les catégories alimentaires et de restauration de poi.geojson.",
                 "count": len(shop_feats)},
        "features": shop_feats}, compact=True)
    write_json(DATA / "poi_bpe.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi",
                 "source": {"name": "Insee, Base permanente des équipements (BPE) 2025, fichier détail géolocalisé BPE25.parquet",
                            "url": "https://www.insee.fr/fr/statistiques/8217525", "licence": "Licence Ouverte 2.0"},
                 "emprise": emprise, "types": {k: "%s%s" % (v[0], "/" + v[1] if v[1] else "") for k, v in BPE_TYPES.items()},
                 "properties": {"typequ": "code TYPEQU de la BPE", "name": "NOMRS (raison sociale, souvent vide)",
                                "insee": "DEPCOM", "qualite_xy": "QUALITE_XY de la BPE (qualité de la géolocalisation)"},
                 "counts": dict(Counter(f["properties"]["cat"] for f in bpe_feats)),
                 "note": "seconde source indépendante (Sirene/FINESS/RPPS...). Pharmacies et médecins généralistes : plus "
                         "complète qu'OSM. Coordonnées à l'adresse, qualité variable (qualite_xy)."},
        "features": bpe_feats}, compact=True)
    write_json(DATA / "raw" / "osm_cache" / "poi_par_commune.json", par_commune, compact=True)

    # ---- green polygons (>= 1 ha), pedestrian streets, riverside walks
    gfeats = []
    for g in greens:
        if g["area_m2"] < 10000:
            continue
        geom = g["geom"].intersection(scope_buf) if not prep.contains(g["geom"]) else g["geom"]
        geom = geom.simplify(8.0)
        if geom.is_empty:
            continue
        gfeats.append({"type": "Feature", "properties": {"cat": g["cat"], "name": g["name"], "osm": g["osm"],
                                                         "area_m2": g["area_m2"]},
                       "geometry": rcoords(to_wgs(geom))})
    write_json(DATA / "espaces_verts.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi", "source": src_osm, "emprise": emprise,
                 "note": "polygones des parcs, jardins publics et forêts/bois >= 1 ha (mêmes règles que poi.geojson), "
                         "simplifiés à 8 m, coupés à l'emprise ; area_m2 = surface complète avant coupe. Les polygones "
                         "peuvent se recouvrir (un parc dans une forêt).", "count": len(gfeats)},
        "features": gfeats}, compact=True)

    pfeats = [{"type": "Feature", "properties": {"name": p["name"], "osm": p["osm"], "length_m": round(p["geom"].length),
                                                 "insee": loc.locate(p["geom"].interpolate(0.5, normalized=True))},
               "geometry": rcoords(to_wgs(p["geom"].simplify(1.0)))} for p in ped]
    write_json(DATA / "rues_pietonnes.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi", "source": src_osm, "emprise": emprise,
                 "note": "highway=pedestrian (lignes ; hors accès privé, tunnels, intérieur) ; insee = commune du milieu du tronçon",
                 "count": len(pfeats), "longueur_totale_km": round(sum(f["properties"]["length_m"] for f in pfeats) / 1000, 1)},
        "features": pfeats}, compact=True)

    # riverside: walkable ways within 30 m of large water (river / canal / lake polygons or any water body >= 2 ha)
    wtree = STRtree([w["geom"] for w in waters])
    bfeats = []
    for wk in walk:
        idx = wtree.query(wk["geom"], predicate="dwithin", distance=30.0)
        if not len(idx):
            continue
        best = None
        for i in idx:
            w = waters[int(i)]
            part = wk["geom"].intersection(w["geom"].buffer(30.0))
            if part.length >= 20 and (best is None or part.length > best[0].length):
                best = (part, w)
        if best is None:
            continue
        part, w = best
        mid = part.interpolate(0.5, normalized=True) if part.geom_type == "LineString" else part.representative_point()
        bfeats.append({"type": "Feature",
                       "properties": {"osm": wk["osm"], "highway": wk["highway"], "name": wk["name"],
                                      "eau": w["name"], "eau_type": w["water"], "eau_osm": w["osm"],
                                      "length_m": round(part.length), "insee": loc.locate(mid)},
                       "geometry": rcoords(to_wgs(part.simplify(2.0)))})
    write_json(DATA / "berges.geojson", {
        "type": "FeatureCollection",
        "meta": {"generated": TODAY, "script": "build/build_context.py poi", "source": src_osm, "emprise": emprise,
                 "note": "tronçons de cheminements (highway=footway, path, pedestrian, cycleway, track ; hors privé, tunnel) "
                         "situés à moins de 30 m d'une grande surface en eau : polygones natural=water avec water=river, "
                         "canal ou lake, ou tout plan d'eau >= 2 ha (hors bassins techniques). Approximation de "
                         "« promenade au bord de l'eau » ; un pont piéton ou un trottoir de quai compte aussi.",
                 "count": len(bfeats), "longueur_totale_km": round(sum(f["properties"]["length_m"] for f in bfeats) / 1000, 1)},
        "features": bfeats}, compact=True)
    # geometry cache for the town step
    with open(RAW / "osm_cache" / "layers.pkl", "wb") as f:
        pickle.dump({"greens": greens, "waters": waters, "rivers_l": rivers_l}, f, protocol=4)
    print("POI counts", dict(sorted(counts.items())))
    print("commerces autres", len(shop_feats), "| BPE", dict(Counter(f["properties"]["cat"] for f in bpe_feats)))
    print(json.dumps(controle, ensure_ascii=False, indent=1))

# ---------------------------------------------------------------- 3. town-level indicators
CENTRE_CATS = ("commerce_autre", "supermarche", "superette_epicerie", "bio", "surgeles", "boulangerie", "pharmacie",
               "restaurant", "cafe", "bar", "restauration_rapide", "marche", "cinema", "theatre")
CENTRE_R = 300.0
BIG_RIVERS = {"seine": "Seine", "oise": "Oise", "marne": "Marne"}


def cmd_villes():
    import csv
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from shapely import STRtree
    scope = load_scope()
    contours = load_contours()
    sec = json.load(open(DATA / "securite_communes.json", encoding="utf-8"))["communes"]
    poi = json.load(open(DATA / "poi.geojson", encoding="utf-8"))
    com = json.load(open(DATA / "poi_commerces.geojson", encoding="utf-8"))
    bpe_pc = json.load(open(RAW / "osm_cache" / "poi_par_commune.json", encoding="utf-8"))
    layers = pickle.load(open(RAW / "osm_cache" / "layers.pkl", "rb"))
    ped = json.load(open(DATA / "rues_pietonnes.geojson", encoding="utf-8"))
    berges = json.load(open(DATA / "berges.geojson", encoding="utf-8"))
    to_l93_init()
    fwd, inv = _TR[0].transform, _TR[1].transform

    # Filosofi 2021
    filo = defaultdict(dict)
    with open(RAW / "filosofi" / "DS_FILOSOFI_CC_data.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r["GEO_OBJECT"] == "COM" and r["FILOSOFI_MEASURE"] in ("MED_SL", "PR_MD60") and r["OBS_VALUE"] != "":
                filo[r["GEO"]][r["FILOSOFI_MEASURE"]] = float(r["OBS_VALUE"])

    by_com = defaultdict(Counter)
    pts = []     # (x, y, cat) for the centre search
    for f in poi["features"] + com["features"]:
        pr = f["properties"]
        if pr.get("src") == "bpe":
            by_com[pr["insee"]]["pharmacie_bpe_seul"] += 1
            continue
        key = pr["cat"]
        by_com[pr["insee"]][key] += 1
        if pr["cat"] == "supermarche":
            by_com[pr["insee"]]["supermarche_" + (pr["sub"] or "")] += 1
        if pr["cat"] == "marche" and pr["sub"] == "couvert":
            by_com[pr["insee"]]["marche_couvert"] += 1
        if pr["cat"] in CENTRE_CATS and not (pr["cat"] == "supermarche" and pr["sub"] == "drive"):
            x, y = fwd(*f["geometry"]["coordinates"])
            pts.append((x, y, pr["cat"], pr["insee"]))
    tree = STRtree([Point(p[0], p[1]) for p in pts])
    ped_len, berge_len, berge_eau = Counter(), Counter(), defaultdict(Counter)
    for f in ped["features"]:
        ped_len[f["properties"]["insee"]] += f["properties"]["length_m"]
    for f in berges["features"]:
        berge_len[f["properties"]["insee"]] += f["properties"]["length_m"]
        if f["properties"]["eau"]:
            berge_eau[f["properties"]["insee"]][f["properties"]["eau"]] += f["properties"]["length_m"]
    gtree = STRtree([g["geom"] for g in layers["greens"]])
    wtree = STRtree([w["geom"] for w in layers["waters"]])
    rtree = STRtree([r["geom"] for r in layers["rivers_l"]])

    out = {}
    for c in scope:
        code = c["insee"]
        geom = to_l93(contours[code])
        if not geom.is_valid:
            geom = geom.buffer(0)
        area = geom.area
        pop = sec[code]["population"]
        n = by_com[code]
        # densest 300 m disc centred on a shop of the commune
        best = (0, None)
        for i, p in enumerate(pts):
            if p[3] != code:
                continue
            idx = tree.query(Point(p[0], p[1]).buffer(CENTRE_R), predicate="intersects")
            if len(idx) > best[0]:
                best = (len(idx), (p[0], p[1], idx))
        centre = None
        if best[1]:
            x, y, idx = best[1]
            cc = Counter(pts[int(i)][2] for i in idx)
            lon, lat = inv(x, y)
            centre = {"lat": round(lat, 6), "lon": round(lon, 6), "commerces_300m": best[0],
                      "restaurants_cafes_bars_300m": cc["restaurant"] + cc["cafe"] + cc["bar"],
                      "boulangeries_300m": cc["boulangerie"], "restauration_rapide_300m": cc["restauration_rapide"]}

        def clip_area(tree_, items, pred=lambda it: True):
            parts = [items[int(i)]["geom"] for i in tree_.query(geom, predicate="intersects") if pred(items[int(i)])]
            if not parts:
                return 0.0, None
            u = unary_union(parts).intersection(geom)
            return u.area, u
        a_green, u_green = clip_area(gtree, layers["greens"])
        a_parks, _ = clip_area(gtree, layers["greens"], lambda it: it["cat"] in ("parc", "jardin"))
        a_forest, _ = clip_area(gtree, layers["greens"], lambda it: it["cat"] == "foret")
        a_water, u_water = clip_area(wtree, layers["waters"])
        a_gw = unary_union([u for u in (u_green, u_water) if u is not None]).area if (u_green is not None or u_water is not None) else 0.0
        rivers = set()
        for i in rtree.query(geom, predicate="intersects"):
            nm = norm(layers["rivers_l"][int(i)]["name"])
            for k, v in BIG_RIVERS.items():
                if k in nm.split():
                    rivers.add(v)
        for i in wtree.query(geom, predicate="intersects"):
            nm = norm(layers["waters"][int(i)]["name"])
            for k, v in BIG_RIVERS.items():
                if k in nm.split():
                    rivers.add(v)
        rcb = n["restaurant"] + n["cafe"] + n["bar"]
        cult = n["cinema"] + n["theatre"] + n["bibliotheque"] + n["centre_culturel"] + n["musee"]
        per1000 = lambda v: round(1000.0 * v / pop, 2) if pop else None
        b = bpe_pc[code]["bpe"]
        fl = filo.get(code, {})
        out[code] = {
            "nom": c["name"], "departement": c["department"],
            "population": pop, "surface_km2": round(area / 1e6, 2), "densite_hab_km2": round(pop / (area / 1e6)) if area else None,
            "restaurants": n["restaurant"], "cafes": n["cafe"], "bars": n["bar"], "restauration_rapide": n["restauration_rapide"],
            "boulangeries": n["boulangerie"], "boulangeries_bpe": b["boulangerie_B207"],
            "cinemas": n["cinema"], "cinemas_bpe": b["cinema_F303"], "theatres": n["theatre"],
            "bibliotheques": n["bibliotheque"], "bibliotheques_bpe": b["bibliotheque_F307"],
            "centres_culturels": n["centre_culturel"], "musees": n["musee"],
            "marches": n["marche"], "marches_couverts": n["marche_couvert"],
            "piscines": n["piscine"], "bassins_natation_bpe": b["bassin_natation_F101"],
            "equipements_sportifs": n["sport"], "terrains_sport": n["terrain_sport"],
            "pharmacies": n["pharmacie"], "pharmacies_bpe": b["pharmacie_D307"],
            "hypermarches": n["supermarche_hypermarche"], "supermarches": n["supermarche_supermarche"],
            "supermarches_proximite": n["supermarche_proximite"], "superettes_epiceries": n["superette_epicerie"],
            "magasins_bio": n["bio"], "surgeles": n["surgeles"],
            "hyper_supermarches_bpe": b["hypermarche_B104"] + b["supermarche_B105"],
            "medecins_osm": n["medecin"] + n["centre_medical"], "medecins_generalistes_bpe": b["medecin_generaliste_D265"],
            "commerces_total": sum(n[k] for k in CENTRE_CATS),
            "restaurants_cafes_bars_pour_1000": per1000(rcb), "boulangeries_pour_1000": per1000(n["boulangerie"]),
            "lieux_culturels_pour_1000": per1000(cult), "medecins_generalistes_bpe_pour_1000": per1000(b["medecin_generaliste_D265"]),
            "pharmacies_bpe_pour_1000": per1000(b["pharmacie_D307"]),
            "centre": centre,
            "rues_pietonnes_m": ped_len[code],
            "part_espaces_verts": round(a_green / area, 4), "part_parcs_jardins": round(a_parks / area, 4),
            "part_forets_bois": round(a_forest / area, 4), "part_eau": round(a_water / area, 4),
            "part_vert_ou_eau": round(a_gw / area, 4),
            "parcs_jardins_m2_par_hab": round(a_parks / pop, 1) if pop else None,
            "grandes_rivieres": sorted(rivers), "bord_eau": bool(rivers) or berge_len[code] >= 500,
            "berges_cheminements_m": berge_len[code],
            "plans_eau_principaux": [k for k, _ in berge_eau[code].most_common(3)],
            "a_marche": n["marche"] > 0, "a_cinema": (n["cinema"] + b["cinema_F303"]) > 0,
            "a_piscine": (n["piscine"] + b["bassin_natation_F101"]) > 0,
            "a_bibliotheque": (n["bibliotheque"] + b["bibliotheque_F307"]) > 0, "a_theatre": n["theatre"] > 0,
            "niveau_de_vie_median_2021": fl.get("MED_SL"), "taux_pauvrete_2021": fl.get("PR_MD60"),
            "bruit": None, "air": None,
        }
    # optional composite: mean of 4 scope percentiles (0-100, higher = more of it)
    def pct(field):
        vals = {k: field(v) for k, v in out.items()}
        return {k: p for k, (r, p) in percentile_rank(vals).items()}
    p1 = pct(lambda v: (v["centre"] or {}).get("commerces_300m", 0))
    p2 = pct(lambda v: (v["centre"] or {}).get("restaurants_cafes_bars_300m", 0))
    p3 = pct(lambda v: v["part_vert_ou_eau"])
    p4 = pct(lambda v: sum(v[k] for k in ("a_marche", "a_cinema", "a_piscine", "a_bibliotheque", "a_theatre", "bord_eau")))
    for k, v in out.items():
        v["indice_optionnel"] = {"valeur": round((p1[k] + p2[k] + p3[k] + p4[k]) / 4, 1),
                                 "pct_commerces_centre": p1[k], "pct_restaurants_cafes_bars_centre": p2[k],
                                 "pct_vert_ou_eau": p3[k], "pct_equipements": p4[k]}
    osm_src = poi["meta"]["source"]
    meta = {
        "generated": TODAY, "script": "build/build_context.py villes", "communes": len(out),
        "sources": {
            "osm": osm_src,
            "bpe": "Insee, Base permanente des équipements 2025 (https://www.insee.fr/fr/statistiques/8217525), comptes par commune (DEPCOM)",
            "population": "population municipale Insee millésime %s, reprise de la base SSMSI (colonne insee_pop)" % sec[scope[0]["insee"]]["population_millesime"],
            "contours": "geo.api.gouv.fr (fichiers raw/communes), surface calculée en Lambert-93",
            "filosofi": "Insee, Filosofi 2021, base-cc-filosofi-2021-geo2025 (https://www.insee.fr/fr/statistiques/7756729) ; dernier millésime communal diffusé à la date du build",
        },
        "definitions": {
            "restaurants, cafes, bars, boulangeries, ...": "nombre d'objets OSM de la catégorie (poi.geojson) situés dans la commune",
            "*_bpe": "même notion comptée dans la BPE 2025 (source indépendante ; définitions non identiques, voir poi_sources.md)",
            "commerces_total": "tous commerces OSM (shop=*) + restauration + pharmacies + marchés + cinémas/théâtres dans la commune",
            "*_pour_1000": "pour 1000 habitants ; instable dans les très petites communes",
            "lieux_culturels_pour_1000": "cinémas + théâtres + bibliothèques + centres culturels + musées (OSM)",
            "centre": "disque de 300 m centré sur le commerce de la commune qui a le plus de commerces autour de lui (voisins de "
                      "toutes communes comptés) : lat/lon de ce commerce, nombre de commerces, de restaurants+cafés+bars, de boulangeries. "
                      "C'est le « centre commerçant » mesuré, pas forcément la mairie. null si aucun commerce OSM.",
            "rues_pietonnes_m": "longueur des highway=pedestrian dont le milieu est dans la commune",
            "part_espaces_verts": "surface (union, sans double compte) des parcs, jardins publics et forêts/bois OSM retenus, coupée à la commune / surface de la commune",
            "part_parcs_jardins / part_forets_bois / part_eau": "mêmes calculs par type ; eau = rivières, canaux, lacs et plans d'eau >= 2 ha",
            "part_vert_ou_eau": "union des deux",
            "parcs_jardins_m2_par_hab": "surface des parcs et jardins publics de la commune / population",
            "grandes_rivieres": "Seine, Oise, Marne si un tronçon ou une surface en eau portant ce nom touche la commune",
            "berges_cheminements_m": "longueur des cheminements à moins de 30 m d'une grande surface en eau (berges.geojson) dans la commune",
            "bord_eau": "vrai si grandes_rivieres non vide ou berges_cheminements_m >= 500",
            "a_marche / a_cinema / a_piscine / a_bibliotheque / a_theatre": "présence dans la commune (OSM, ou BPE pour cinéma, piscine, bibliothèque)",
            "niveau_de_vie_median_2021 / taux_pauvrete_2021": "Filosofi MED_SL (euros par unité de consommation et par an) et PR_MD60 (%), null si secret statistique ; CONTEXTE seulement",
            "bruit / air": "null : pas d'indicateur communal simple en open data (voir poi_sources.md)",
            "indice_optionnel": "FACULTATIF. Moyenne simple de 4 percentiles calculés dans le périmètre (0 = plus bas, 100 = plus haut) : "
                                "commerces dans le centre (300 m), restaurants+cafés+bars dans le centre, part vert ou eau, nombre "
                                "d'équipements présents parmi marché, cinéma, piscine, bibliothèque, théâtre, bord d'eau. Aucun poids caché ; "
                                "les 4 composantes sont données. Ne mesure pas le « charme »."},
    }
    write_json(DATA / "villes_cadre_de_vie.json", {"meta": meta, "communes": out})


if __name__ == "__main__":
    import argparse
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import load_region
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="all", choices=["download", "osm", "securite", "qpv", "poi", "villes", "all"])
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--region", required=True)
    ap.add_argument("--osm-dir")
    ap.add_argument("--scope-file")
    a = ap.parse_args()
    region = load_region(a.region)
    configure(a.data_dir, region.get("departments", []), region.get("label", ""), a.osm_dir, a.scope_file)
    cmd = a.cmd
    steps = {"download": cmd_download, "osm": cmd_osm, "securite": cmd_securite, "qpv": cmd_qpv,
             "poi": cmd_poi, "villes": cmd_villes}
    if cmd == "all":
        if not OSM_CACHE.exists():
            cmd_osm()
        for s in ("securite", "qpv", "poi", "villes"):
            steps[s]()
    else:
        steps[cmd]()
