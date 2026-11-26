# Shops, pharmacies and living environment: sources, method and limits

Written on 12/11/2026. Files described: `poi.geojson`, `poi_commerces.geojson`, `poi_bpe.geojson`, `espaces_verts.geojson`, `rues_pietonnes.geojson`, `berges.geojson`, `villes_cadre_de_vie.json`.

## Commands

```
cd data/build
.venv/bin/python -I build_context.py download   # bulk public files to ../raw (nothing private is sent)
.venv/bin/python -I build_context.py osm        # one pass over the local OSM extract -> ../raw/osm_cache/features.pkl (1 min)
.venv/bin/python -I build_context.py all        # securite, qpv, poi, villes (1 min); reruns osm if the cache is missing
.venv/bin/python -I build_context.py poi        # or a single step: securite | qpv | poi | villes
```

Packages added to the virtualenv (without touching `build.py`): `osmium`, `pyproj`, `openpyxl`, `pypdf`. No online API is queried for the points of interest; the script reads neither the workplace nor the listings.

Extent of every file: the 268 communes of `communes_scope.json` plus a 1.5 km buffer.

## 1. Sources

| Source | Edition | Licence | Use |
|---|---|---|---|
| OpenStreetMap, Geofabrik extract `ile-de-france-latest.osm.pbf` (already on disk, `routing/data/osm/`) | file of 12/11/2026 | ODbL 1.0, attribution "© OpenStreetMap contributors" required | All points, polygons and lines |
| Insee, Base permanente des équipements (BPE, permanent facilities database) 2025, geolocated detail file `BPE25.parquet`, https://www.insee.fr/fr/statistiques/8217525 | 2025 | Licence Ouverte 2.0 | Completeness check, second source (`poi_bpe.geojson`), missing pharmacies |
| Insee, Filosofi 2021, `base-cc-filosofi-2021-geo2025`, https://www.insee.fr/fr/statistiques/7756729 | 2021 incomes, latest commune-level edition found on the Insee site on 12/11/2026 | Licence Ouverte 2.0 | Median standard of living, poverty rate (context) |
| Municipal population 2023 (Insee), taken from the SSMSI database | 2023 | Licence Ouverte 2.0 | Denominators |
| Commune boundaries from geo.api.gouv.fr (`raw/communes`, already on disk) | - | Licence Ouverte | Assignment to a commune, areas |

## 2. `poi.geojson`: categories and rules

Nodes, closed ways and multipolygon relations are read; an area gives a point (centroid, or an interior point for green spaces) and its area `area_m2`. Properties: `cat`, `sub`, `name`, `brand`, `osm` (n/w/r + identifier), `insee`, `area_m2`, `src` (absent = OSM).

| `cat` | OSM rule | Count in the extent | of which in the communes of the scope |
|---|---|---|---|
| `supermarche` | `shop=supermarket`; `sub` = `hypermarche` (85), `supermarche` (606), `proximite` (325), `drive` (15) | 1 031 | 759 |
| `superette_epicerie` | `shop=convenience`, excluding petrol-station shops (lower class) | 2 580 | 1 663 |
| `bio` | organic chains (Naturalia, Biocoop, La Vie Claire, Bio c' Bon, NaturéO...) or `organic=only` | 262 | 175 |
| `surgeles` | `shop=frozen_food` (Picard, Thiriet) | 227 | 157 |
| `pharmacie` | `amenity=pharmacy`; + 238 points `sub=bpe_seul`, `src=bpe` (see the check) | 1 724 (+238) | 1 228 |
| `boulangerie` | `shop=bakery` (2 462), `shop=pastry` (`sub=patisserie`, 177) | 2 639 | 1 842 |
| `restaurant` / `restauration_rapide` / `cafe` / `bar` | `amenity=restaurant` / `fast_food` / `cafe`, `ice_cream` / `bar`, `pub` | 7 396 / 3 200 / 1 476 / 1 302 | 4 680 / 2 219 / 896 / 835 |
| `marche` | `amenity=marketplace` (`sub=couvert` if a building: 96) | 294 | 213 |
| `cinema` / `theatre` / `bibliotheque` / `centre_culturel` / `musee` | `amenity=cinema` / `theatre` / `library` / `arts_centre`, `tourism=museum` | 134 / 278 / 407 / 265 / 153 | 103 / 184 / 313 / 196 / 114 |
| `parc` / `jardin` / `foret` | `leisure=park` ≥ 2 000 m² not private / public `leisure=garden` ≥ 2 000 m² / `landuse=forest`, `natural=wood` ≥ 1 ha | 1 710 / 119 / 2 338 | 1 333 / 85 / 1 847 |
| `sport` | `leisure=sports_centre`, `stadium`, `sports_hall`, `fitness_centre` | 2 067 | 1 603 |
| `terrain_sport` | `leisure=pitch` not private | 8 161 | 6 333 |
| `piscine` | sports centre or water park with `sport=swimming`, or named non-private pool; one point per site | 177 | 138 |
| `medecin` / `centre_medical` / `hopital` | `amenity=doctors`, `healthcare=doctor` / `amenity=clinic`, `healthcare=centre` / `amenity=hospital` | 946 / 277 / 198 | 687 / 194 / 149 |

Size class of supermarkets (heuristic, since OSM lacks the sales area):
- `hypermarche`: hypermarket chain (Carrefour, Auchan, E.Leclerc, Géant, Hyper U, Cora) unless the mapped building is under 2 500 m², or any building of 6 000 m² or more;
- `proximite`: small-format chains (Carrefour City/Express/Contact, Franprix, G20, Monop', U Express, Intermarché Express, Coccinelle Express, Spar, Vival, Proxi...);
- `drive`: pick-up point, to be excluded from a "on foot" criterion;
- `supermarche`: the rest (Lidl, Aldi, Monoprix, Intermarché, Auchan Supermarché, Carrefour Market, Super U, Grand Frais, independent supermarkets).

Deduplication: within one category, two objects less than 25 m apart (40 m for supermarkets) that carry the same name, or one of which has no name, are the same place (common case: a node and the building). The named object is kept, otherwise the polygon.

Related files:
- `poi_commerces.geojson`: the 22 798 other shops (`shop=*` excluding vacant premises), `sub` = value of the tag. Used for shop density.
- `espaces_verts.geojson`: 3 004 polygons (parks, public gardens, forests ≥ 1 ha), simplified to 8 m. Use it for the distance to a forest or a large park: the point in `poi.geojson` can be far from the edge.
- `rues_pietonnes.geojson`: 5 714 `highway=pedestrian` segments, 646 km.
- `berges.geojson`: 3 618 path segments (footpath, pedestrian street, cycle path, track) less than 30 m from a river, a canal, a lake or a body of water of 2 ha or more; 555 km. An approximation of "a walk by the water": a pavement along a riverside road or a bridge also counts.
- `poi_bpe.geojson`: BPE 2025 facilities in the extent (hypermarkets and supermarkets, mini-markets, grocers, frozen food, bakeries, pharmacies, general practitioners, swimming pools, cinemas, libraries, performing arts), with the geolocation quality.

## 3. OSM completeness check against BPE 2025

Within the extent, share of BPE facilities (good or acceptable geolocation) that have an OSM object of the same family nearby, and the reverse:

| Family | BPE | found in OSM | OSM | found in BPE | radius |
|---|---|---|---|---|---|
| Pharmacies (D307, FINESS source) | 1 846 | 87 % | 1 724 | 93 % | 100 m |
| Hypermarkets and supermarkets (B104 + B105) against OSM supermarket + organic | 1 349 | 62 % | 1 278 | 65 % | 150 m |
| General food (B104, B105, B201, B202) against OSM supermarket + mini-market + organic | 5 781 | 72 % | 3 858 | 87 % | 100 m |
| Bakeries (B207) | 4 155 | 70 % | 2 639 | 89 % | 100 m |
| General practitioners (D265) against OSM doctor + medical centre | 4 938 | 36 % | 1 223 | 59 % | 100 m |
| Cinemas (F303) | 146 | 81 % | 134 | 90 % | 200 m |
| Libraries (F307) | 407 | 74 % | 407 | 75 % | 200 m |

Counts per commune (OSM / BPE):

| Commune | Pharmacies | Hyper + super OSM (excluding small format) / small format / BPE B104+B105 | Mini-markets and grocers OSM / BPE B201+B202 | Bakeries |
|---|---|---|---|---|
| Maisons-Laffitte | 5 / 5 | 1 / 0 / 2 | 2 / 8 | 7 / 15 |
| Chatou | 7 / 7 | 1 / 0 / 5 | 10 / 14 | 10 / 17 |
| Argenteuil | 20 / 27 | 10 / 2 / 13 | 17 / 77 | 22 / 78 |
| Poissy | 11 / 10 | 7 / 3 / 6 | 12 / 16 | 17 / 26 |

Reading, checked by hand on one commune of the sample:
- **Pharmacies**: OSM misses about one in ten (Argenteuil 20 against 27). BPE pharmacies with no OSM pharmacy within 100 m are therefore **added** to `poi.geojson` (`sub=bpe_seul`, `src=bpe`, 238 points). Caveat: 80 of these 238 points have an OSM pharmacy between 100 and 250 m away; some of them are the same pharmacy geocoded at its address with an offset. For a "nearest pharmacy" criterion the duplicate distorts almost nothing; for a count, count only the points without `src`.
- **Supermarkets**: both sources are wrong, in different directions. The BPE comes from the Sirene business register: in the commune checked by hand, out of 6 "hypermarkets or supermarkets", 2 are companies unrelated to a shop (wrong activity code) and the names are company names. OSM has the exact chain names and the opening hours, but it misses a few shops, and the two sources do not classify alike (a 400 to 2 500 m² supermarket for the BPE can be a "small format" or a "mini-market" in OSM). **OSM remains the source of the supermarket criterion**; the BPE is not merged. Expected gap: a few missing shops per large commune.
- **Bakeries**: the BPE counts many more (3 199 against 1 842 within the scope), because it includes pastry shops, bake-off points and miscoded or closed Sirene establishments; OSM also misses some in the suburbs. The true number lies in between. Both counts are given per commune.
- **Doctors**: OSM is clearly incomplete (a third of the BPE's general practitioners). For this criterion, use `poi_bpe.geojson` (`cat=medecin`, RPPS source) and `medecins_generalistes_bpe` per commune.
- **Markets, parks, restaurants, cafés, bars**: no independent source tested. OSM is generally good on these objects in the inner suburbs, less so in the small communes of the Val-d'Oise and rural Yvelines. Market days are almost never recorded.

## 4. `villes_cadre_de_vie.json`: indicators per commune

Each field is defined in `meta.definitions`. Indicators kept:

- **Size**: `population` (2023), `surface_km2`, `densite_hab_km2`.
- **Liveliness**: numbers of restaurants, cafés, bars, fast-food outlets, bakeries, cinemas, theatres, libraries, cultural centres, museums, markets, swimming pools, sports facilities; `restaurants_cafes_bars_pour_1000`, `boulangeries_pour_1000`, `lieux_culturels_pour_1000`.
- **Town centre** (`centre`): the 300 m disc around the commune's shop that has the most shops around it. Gives its position and the number of shops, of restaurants + cafés + bars and of bakeries inside it. It measures the "shopping centre" of the town; it may be a shopping mall rather than the historic centre (check by eye for the towns that matter).
- **Pedestrian streets**: `rues_pietonnes_m`.
- **Nature**: `part_espaces_verts`, `part_parcs_jardins`, `part_forets_bois`, `part_eau`, `part_vert_ou_eau` (shares of the commune's area, without double counting), `parcs_jardins_m2_par_hab`.
- **Water**: `grandes_rivieres` (Seine, Oise, Marne), `berges_cheminements_m`, `bord_eau`.
- **Presence**: `a_marche`, `a_cinema`, `a_piscine`, `a_bibliotheque`, `a_theatre`.
- **Services**: pharmacies, supermarkets by class, doctors (OSM and BPE).
- **Social context, not to be scored**: `niveau_de_vie_median_2021`, `taux_pauvrete_2021` (Filosofi; null for 2 communes under statistical confidentiality).
- **`indice_optionnel`**: optional. Plain mean of 4 percentiles within the scope (shops in the centre, restaurants + cafés + bars in the centre, green or water share, number of facilities present among market, cinema, swimming pool, library, theatre, waterside). The 4 components are given; no other computation.

### Noise and air quality: `bruit` and `air` stay null

Search of 12/11/2026:
- **Bruitparif**: no simple commune-level indicator in open data (neither on data.gouv.fr nor on data.iledefrance.fr); only the online map carto.bruitparif.fr.
- **Strategic noise maps** (DRIEAT, per département, Licence Ouverte 2.0, for example https://www.data.gouv.fr/datasets/lot-de-donnees-relatives-aux-cartes-de-bruit-strategiques-des-hauts-de-seine): layers of noise contours. They would be more useful at the scale of a listing (noise level at the address) than as a commune average; not processed here.
- **Airparif** (https://data-airparif-asso.opendata.arcgis.com/, ODbL): hourly measurements per station, emissions per intercommunality, annual concentration maps; no annual table per commune found (search not exhaustive).
- **Environmental multi-exposure scores per commune** (Institut Paris Region / ORS, https://data.iledefrance.fr/explore/dataset/scores-multiexposition-environnementale-communes/, Licence Ouverte 2.0): exists and can be downloaded, but it is a composite of air + noise + other nuisances built on the 2016 population. Not used, for lack of a simple indicator to read.

### Limits

- OSM counts depend on contributor activity: a well-mapped commune looks livelier. The ratios per 1000 inhabitants are unstable below 2 000 inhabitants. 17 communes have no shop in OSM (`centre` null).
- Green spaces: private woods not tagged as such are counted; farmland is not. An OSM "park" can be a wooded housing estate: the park of Maisons-Laffitte, a residential district, gives the commune 62 % green space and 185 m² of park per inhabitant. The official land-use layer (MOS of the Institut Paris Region) would be an alternative; not used.
- `a_piscine`: OSM or BPE; a pool closed for works is still counted.
- "A pleasant town" remains a judgement: these indicators describe what is on offer, not the atmosphere, the cleanliness or the architecture.

### References cited without using their data

Proprietary rankings, cited for the record only (no data used): the "Villes et villages où il fait bon vivre" ranking (association of the same name), residents' ratings on ville-ideale.fr, neighbourhood ratings on bien-dans-ma-ville.fr.

## 5. Checked / assumed

- Checked: reading of nodes, ways and relations (55 000 areas); 3 objects with geometry errors at the edge of the extract; manual OSM / BPE comparison of the supermarkets and pharmacies of one commune of the sample; consistency of the counts of the 12 control communes.
- Assumed: supermarket size classes by chain; area thresholds (2 000 m², 1 ha, 2 ha); 300 m radius of the centre; 30 m buffer for the riverbanks.
- Not checked: that the 238 pharmacies added from the BPE are all open (BPE 2025 describes the situation on 1 January 2025).
