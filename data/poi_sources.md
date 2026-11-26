# Commerces, pharmacies et cadre de vie : sources, méthode et limites

Rédigé le 12/11/2026. Fichiers décrits : `poi.geojson`, `poi_commerces.geojson`, `poi_bpe.geojson`, `espaces_verts.geojson`, `rues_pietonnes.geojson`, `berges.geojson`, `villes_cadre_de_vie.json`.

## Commandes

```
cd data/build
.venv/bin/python -I build_context.py download   # fichiers publics en bloc vers ../raw (rien de privé n'est envoyé)
.venv/bin/python -I build_context.py osm        # une lecture de l'extrait OSM local -> ../raw/osm_cache/features.pkl (1 min)
.venv/bin/python -I build_context.py all        # securite, qpv, poi, villes (1 min) ; relance osm si le cache manque
.venv/bin/python -I build_context.py poi        # ou une étape seule : securite | qpv | poi | villes
```

Paquets ajoutés au virtualenv (sans toucher à `build.py`) : `osmium`, `pyproj`, `openpyxl`, `pypdf`. Aucune API en ligne n'est interrogée pour les points d'intérêt ; ni le lieu de travail ni les annonces ne sont lus par le script.

Emprise de tous les fichiers : les 268 communes de `communes_scope.json` plus un tampon de 1,5 km.

## 1. Sources

| Source | Édition | Licence | Usage |
|---|---|---|---|
| OpenStreetMap, extrait Geofabrik `ile-de-france-latest.osm.pbf` (déjà sur disque, `routing/data/osm/`) | fichier du 12/11/2026 | ODbL 1.0, mention « © les contributeurs d'OpenStreetMap » obligatoire | Tous les points, polygones et lignes |
| Insee, Base permanente des équipements (BPE) 2025, fichier détail géolocalisé `BPE25.parquet`, https://www.insee.fr/fr/statistiques/8217525 | 2025 | Licence Ouverte 2.0 | Contrôle d'exhaustivité, seconde source (`poi_bpe.geojson`), pharmacies manquantes |
| Insee, Filosofi 2021, `base-cc-filosofi-2021-geo2025`, https://www.insee.fr/fr/statistiques/7756729 | revenus 2021, dernier millésime communal trouvé sur le site de l'Insee le 12/11/2026 | Licence Ouverte 2.0 | Niveau de vie médian, taux de pauvreté (contexte) |
| Population municipale 2023 (Insee), reprise de la base SSMSI | 2023 | Licence Ouverte 2.0 | Dénominateurs |
| Contours communaux geo.api.gouv.fr (`raw/communes`, déjà sur disque) | - | Licence Ouverte | Rattachement à la commune, surfaces |

## 2. `poi.geojson` : catégories et règles

Nodes, ways fermés et relations multipolygones sont lus ; une surface donne un point (centroïde, ou point intérieur pour les espaces verts) et sa surface `area_m2`. Propriétés : `cat`, `sub`, `name`, `brand`, `osm` (n/w/r + identifiant), `insee`, `area_m2`, `src` (absent = OSM).

| `cat` | Règle OSM | Nombre dans l'emprise | dont dans les communes du périmètre |
|---|---|---|---|
| `supermarche` | `shop=supermarket` ; `sub` = `hypermarche` (85), `supermarche` (606), `proximite` (325), `drive` (15) | 1 031 | 759 |
| `superette_epicerie` | `shop=convenience`, hors boutiques de station-service (classe inférieure) | 2 580 | 1 663 |
| `bio` | enseignes bio (Naturalia, Biocoop, La Vie Claire, Bio c' Bon, NaturéO...) ou `organic=only` | 262 | 175 |
| `surgeles` | `shop=frozen_food` (Picard, Thiriet) | 227 | 157 |
| `pharmacie` | `amenity=pharmacy` ; + 238 points `sub=bpe_seul`, `src=bpe` (voir contrôle) | 1 724 (+238) | 1 228 |
| `boulangerie` | `shop=bakery` (2 462), `shop=pastry` (`sub=patisserie`, 177) | 2 639 | 1 842 |
| `restaurant` / `restauration_rapide` / `cafe` / `bar` | `amenity=restaurant` / `fast_food` / `cafe`, `ice_cream` / `bar`, `pub` | 7 396 / 3 200 / 1 476 / 1 302 | 4 680 / 2 219 / 896 / 835 |
| `marche` | `amenity=marketplace` (`sub=couvert` si bâtiment : 96) | 294 | 213 |
| `cinema` / `theatre` / `bibliotheque` / `centre_culturel` / `musee` | `amenity=cinema` / `theatre` / `library` / `arts_centre`, `tourism=museum` | 134 / 278 / 407 / 265 / 153 | 103 / 184 / 313 / 196 / 114 |
| `parc` / `jardin` / `foret` | `leisure=park` ≥ 2 000 m² non privé / `leisure=garden` public ≥ 2 000 m² / `landuse=forest`, `natural=wood` ≥ 1 ha | 1 710 / 119 / 2 338 | 1 333 / 85 / 1 847 |
| `sport` | `leisure=sports_centre`, `stadium`, `sports_hall`, `fitness_centre` | 2 067 | 1 603 |
| `terrain_sport` | `leisure=pitch` non privé | 8 161 | 6 333 |
| `piscine` | centre sportif ou parc aquatique avec `sport=swimming`, ou bassin nommé non privé ; un point par site | 177 | 138 |
| `medecin` / `centre_medical` / `hopital` | `amenity=doctors`, `healthcare=doctor` / `amenity=clinic`, `healthcare=centre` / `amenity=hospital` | 946 / 277 / 198 | 687 / 194 / 149 |

Classe de taille des supermarchés (heuristique, à défaut de surface de vente dans OSM) :
- `hypermarche` : enseigne d'hypermarché (Carrefour, Auchan, E.Leclerc, Géant, Hyper U, Cora) sauf si le bâtiment cartographié fait moins de 2 500 m², ou bâtiment de 6 000 m² et plus ;
- `proximite` : enseignes de petit format (Carrefour City/Express/Contact, Franprix, G20, Monop', U Express, Intermarché Express, Coccinelle Express, Spar, Vival, Proxi...) ;
- `drive` : point de retrait, à exclure d'un critère « à pied » ;
- `supermarche` : le reste (Lidl, Aldi, Monoprix, Intermarché, Auchan Supermarché, Carrefour Market, Super U, Grand Frais, supermarchés indépendants).

Dédoublonnage : dans une même catégorie, deux objets à moins de 25 m (40 m pour les supermarchés) portant le même nom, ou dont l'un n'a pas de nom, sont le même lieu (cas courant : un node et le bâtiment). On garde l'objet nommé, sinon le polygone.

Fichiers associés :
- `poi_commerces.geojson` : les 22 798 autres commerces (`shop=*` hors locaux vacants), `sub` = valeur du tag. Sert à la densité commerçante.
- `espaces_verts.geojson` : 3 004 polygones (parcs, jardins publics, forêts ≥ 1 ha), simplifiés à 8 m. À utiliser pour la distance à une forêt ou un grand parc : le point de `poi.geojson` peut être loin de la lisière.
- `rues_pietonnes.geojson` : 5 714 tronçons `highway=pedestrian`, 646 km.
- `berges.geojson` : 3 618 tronçons de cheminements (sentier, voie piétonne, piste cyclable, chemin) à moins de 30 m d'une rivière, d'un canal, d'un lac ou d'un plan d'eau de 2 ha et plus ; 555 km. Approximation de « promenade au bord de l'eau » : un trottoir de quai routier ou un pont comptent aussi.
- `poi_bpe.geojson` : équipements BPE 2025 dans l'emprise (hyper et supermarchés, supérettes, épiceries, surgelés, boulangeries, pharmacies, médecins généralistes, bassins de natation, cinémas, bibliothèques, arts du spectacle), avec la qualité de géolocalisation.

## 3. Contrôle d'exhaustivité OSM contre BPE 2025

Dans l'emprise, part des équipements BPE (géolocalisation bonne ou acceptable) qui ont un objet OSM de la même famille à proximité, et inversement :

| Famille | BPE | retrouvés dans OSM | OSM | retrouvés dans BPE | rayon |
|---|---|---|---|---|---|
| Pharmacies (D307, source FINESS) | 1 846 | 87 % | 1 724 | 93 % | 100 m |
| Hyper et supermarchés (B104 + B105) contre OSM supermarché + bio | 1 349 | 62 % | 1 278 | 65 % | 150 m |
| Alimentaire général (B104, B105, B201, B202) contre OSM supermarché + supérette + bio | 5 781 | 72 % | 3 858 | 87 % | 100 m |
| Boulangeries (B207) | 4 155 | 70 % | 2 639 | 89 % | 100 m |
| Médecins généralistes (D265) contre OSM médecin + centre médical | 4 938 | 36 % | 1 223 | 59 % | 100 m |
| Cinémas (F303) | 146 | 81 % | 134 | 90 % | 200 m |
| Bibliothèques (F307) | 407 | 74 % | 407 | 75 % | 200 m |

Comptes par commune (OSM / BPE) :

| Commune | Pharmacies | Hyper + super OSM (hors proximité) / proximité / BPE B104+B105 | Supérettes-épiceries OSM / BPE B201+B202 | Boulangeries |
|---|---|---|---|---|
| Maisons-Laffitte | 5 / 5 | 1 / 0 / 2 | 2 / 8 | 7 / 15 |
| Chatou | 7 / 7 | 1 / 0 / 5 | 10 / 14 | 10 / 17 |
| Argenteuil | 20 / 27 | 10 / 2 / 13 | 17 / 77 | 22 / 78 |
| Poissy | 11 / 10 | 7 / 3 / 6 | 12 / 16 | 17 / 26 |

Lecture, vérifiée à la main sur une commune de l'échantillon :
- **Pharmacies** : OSM en manque environ une sur dix (Argenteuil 20 contre 27). Les pharmacies BPE sans pharmacie OSM à moins de 100 m sont donc **ajoutées** dans `poi.geojson` (`sub=bpe_seul`, `src=bpe`, 238 points). Réserve : 80 de ces 238 points ont une pharmacie OSM entre 100 et 250 m ; une partie sont la même pharmacie géocodée à l'adresse avec un décalage. Pour un critère « pharmacie la plus proche », le doublon ne fausse presque rien ; pour un comptage, ne compter que les points sans `src`.
- **Supermarchés** : les deux sources se trompent, dans des sens différents. La BPE vient du répertoire Sirene : dans la commune vérifiée à la main, sur 6 « hyper ou supermarchés », 2 sont des sociétés sans rapport avec un magasin (code d'activité erroné) et les noms sont des raisons sociales. OSM a les enseignes exactes et les horaires, mais il lui manque quelques magasins et les deux sources ne classent pas pareil (un supermarché de 400 à 2 500 m² pour la BPE peut être un « proximité » ou une « supérette » dans OSM). **OSM reste la source du critère supermarché** ; la BPE n'est pas fusionnée. Écart attendu : quelques magasins manquants par grande commune.
- **Boulangeries** : la BPE en compte beaucoup plus (3 199 contre 1 842 dans le périmètre), parce qu'elle inclut les pâtisseries, les terminaux de cuisson et des établissements Sirene mal codés ou fermés ; OSM en manque aussi une partie en banlieue. Le vrai nombre est entre les deux. Les deux comptes sont donnés par commune.
- **Médecins** : OSM est clairement incomplet (un tiers des généralistes de la BPE). Pour ce critère, utiliser `poi_bpe.geojson` (`cat=medecin`, source RPPS) et `medecins_generalistes_bpe` par commune.
- **Marchés, parcs, restaurants, cafés, bars** : pas de source indépendante testée. OSM est en général bon sur ces objets en petite couronne, moins dans les petites communes du Val-d'Oise et des Yvelines rurales. Les jours de marché ne sont presque jamais renseignés.

## 4. `villes_cadre_de_vie.json` : indicateurs par commune

Définition de chaque champ dans `meta.definitions`. Indicateurs retenus :

- **Taille** : `population` (2023), `surface_km2`, `densite_hab_km2`.
- **Animation** : nombres de restaurants, cafés, bars, restauration rapide, boulangeries, cinémas, théâtres, bibliothèques, centres culturels, musées, marchés, piscines, équipements sportifs ; `restaurants_cafes_bars_pour_1000`, `boulangeries_pour_1000`, `lieux_culturels_pour_1000`.
- **Centre-ville** (`centre`) : le disque de 300 m autour du commerce de la commune qui a le plus de commerces autour de lui. Donne sa position et le nombre de commerces, de restaurants + cafés + bars et de boulangeries dedans. C'est une mesure du « centre commerçant » ; il peut s'agir d'un centre commercial et non du centre historique (à contrôler à l'œil pour les villes qui comptent).
- **Rues piétonnes** : `rues_pietonnes_m`.
- **Nature** : `part_espaces_verts`, `part_parcs_jardins`, `part_forets_bois`, `part_eau`, `part_vert_ou_eau` (parts de la surface communale, sans double compte), `parcs_jardins_m2_par_hab`.
- **Eau** : `grandes_rivieres` (Seine, Oise, Marne), `berges_cheminements_m`, `bord_eau`.
- **Présence** : `a_marche`, `a_cinema`, `a_piscine`, `a_bibliotheque`, `a_theatre`.
- **Services** : pharmacies, supermarchés par classe, médecins (OSM et BPE).
- **Contexte social, à ne pas noter** : `niveau_de_vie_median_2021`, `taux_pauvrete_2021` (Filosofi ; null pour 2 communes sous secret statistique).
- **`indice_optionnel`** : facultatif. Moyenne simple de 4 percentiles dans le périmètre (commerces dans le centre, restaurants + cafés + bars dans le centre, part vert ou eau, nombre d'équipements présents parmi marché, cinéma, piscine, bibliothèque, théâtre, bord d'eau). Les 4 composantes sont données ; aucun autre calcul.

### Bruit et qualité de l'air : `bruit` et `air` restent null

Recherche du 12/11/2026 :
- **Bruitparif** : pas d'indicateur communal simple en open data (ni sur data.gouv.fr ni sur data.iledefrance.fr) ; seulement la carte en ligne carto.bruitparif.fr.
- **Cartes de bruit stratégiques** (DRIEAT, par département, Licence Ouverte 2.0, par exemple https://www.data.gouv.fr/datasets/lot-de-donnees-relatives-aux-cartes-de-bruit-strategiques-des-hauts-de-seine) : couches de courbes de bruit. Elles seraient plus utiles à l'échelle de l'annonce (niveau sonore à l'adresse) qu'en moyenne communale ; non traitées ici.
- **Airparif** (https://data-airparif-asso.opendata.arcgis.com/, ODbL) : mesures horaires par station, émissions par intercommunalité, cartes annuelles de concentration ; pas de tableau annuel par commune trouvé (recherche non exhaustive).
- **Scores de multi-exposition environnementale par commune** (Institut Paris Region / ORS, https://data.iledefrance.fr/explore/dataset/scores-multiexposition-environnementale-communes/, Licence Ouverte 2.0) : existe et se télécharge, mais c'est un composite air + bruit + autres nuisances bâti sur la population 2016. Non repris, faute d'indicateur simple à lire.

### Limites

- Les comptes OSM dépendent de l'activité des contributeurs : une commune bien cartographiée paraît plus animée. Les ratios pour 1000 habitants sont instables sous 2 000 habitants. 17 communes n'ont aucun commerce dans OSM (`centre` null).
- Espaces verts : les bois privés non signalés comme tels sont comptés ; les terres agricoles ne le sont pas. Un « parc » OSM peut être un lotissement boisé : le parc de Maisons-Laffitte, quartier résidentiel, donne à la commune 62 % d'espaces verts et 185 m² de parc par habitant. La couche officielle d'occupation du sol (MOS de l'Institut Paris Region) serait une alternative ; non utilisée.
- `a_piscine` : OSM ou BPE ; une piscine fermée pour travaux reste comptée.
- « Ville sympa » reste un jugement : ces indicateurs décrivent l'offre, pas l'ambiance, la propreté ni l'architecture.

### Références citées sans reprise de données

Classements propriétaires, cités pour mémoire seulement (aucune donnée reprise) : palmarès « Villes et villages où il fait bon vivre » (association du même nom), notes d'habitants de ville-ideale.fr, notes de quartiers de bien-dans-ma-ville.fr.

## 5. Vérifié / supposé

- Vérifié : lecture des nodes, ways et relations (55 000 surfaces) ; 3 objets en erreur de géométrie en bordure d'extrait ; comparaison manuelle OSM / BPE des supermarchés et pharmacies d'une commune de l'échantillon ; cohérence des comptes des 12 communes de contrôle.
- Supposé : classes de taille des supermarchés par enseigne ; seuils de surface (2 000 m², 1 ha, 2 ha) ; rayon de 300 m du centre ; tampon de 30 m pour les berges.
- Non vérifié : que les 238 pharmacies ajoutées depuis la BPE sont toutes ouvertes (la BPE 2025 décrit la situation au 1er janvier 2025).
