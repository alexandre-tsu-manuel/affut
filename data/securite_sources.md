# Sécurité : sources, méthode et limites

Rédigé le 12/11/2026. Fichiers décrits : `securite_communes.json`, `qpv.geojson`.
Régénération : `cd data/build && .venv/bin/python -I build_context.py securite` (et `qpv`). Téléchargements : `... build_context.py download`.

## 1. Source principale : la base communale du SSMSI

- **Quoi** : « Bases statistiques communale, départementale et régionale de la délinquance enregistrée par la police et la gendarmerie nationales », Service statistique ministériel de la sécurité intérieure (SSMSI, ministère de l'Intérieur).
- **Où** : https://www.data.gouv.fr/datasets/bases-statistiques-communale-departementale-et-regionale-de-la-delinquance-enregistree-par-la-police-et-la-gendarmerie-nationales
- **Édition utilisée** : juillet 2026 (mise en ligne le 09/07/2026, fichiers produits le 25/06/2026), données 2016 à 2025, géographie communale au 1er janvier 2026. Licence Ouverte 2.0. Téléchargée le 12/11/2026 dans `raw/securite/` (base communale parquet, bases départementale et régionale CSV, fichier complémentaire xlsx, documentation PDF).
- **Ce que la base compte** : les faits enregistrés par la police et la gendarmerie, rattachés à la commune **où ils ont été commis** (sauf les escroqueries, comptées au lieu de résidence de la victime). Taux pour 1000 habitants (population municipale 2023), ou pour 1000 logements pour les cambriolages (logements 2022).
- Les 268 communes du périmètre sont toutes présentes dans la base.

### Indicateurs repris (15, tous ceux de l'échelon communal)

| Clé du JSON | Libellé SSMSI | Unité de compte |
|---|---|---|
| `violences_sexuelles` | Violences sexuelles | victime |
| `violences_physiques_hors_famille` | Violences physiques hors cadre familial | victime |
| `violences_physiques_intrafamiliales` | Violences physiques intrafamiliales | victime |
| `vols_avec_armes` | Vols avec armes | infraction |
| `vols_violents_sans_arme` | Vols violents sans arme | infraction |
| `vols_sans_violence_personnes` | Vols sans violence contre des personnes | victime entendue |
| `cambriolages_logement` | Cambriolages de logement | infraction, pour 1000 logements |
| `vols_de_vehicule`, `vols_dans_vehicules`, `vols_accessoires_vehicules` | Vols de / dans / d'accessoires sur véhicules | véhicule |
| `destructions_degradations` | Destructions et dégradations volontaires | infraction |
| `usage_stupefiants`, `usage_stupefiants_afd`, `trafic_stupefiants` | Usage (dont amendes forfaitaires), trafic | mis en cause |
| `escroqueries` | Escroqueries et fraudes aux moyens de paiement | victime (lieu de résidence) |

**Changement de nom à connaître** : l'indicateur « coups et blessures volontaires sur personne de 15 ans ou plus » n'existe plus depuis l'édition de juillet 2025. Il est remplacé par « violences physiques intrafamiliales » et « violences physiques hors cadre familial » (toutes victimes, mineurs compris). C'est ce second indicateur qui sert de mesure des agressions hors du foyer.

Les homicides et tentatives d'homicide n'existent qu'aux échelons départemental et régional : ils ne sont pas repris.

### Valeurs non diffusées

Règle du SSMSI (documentation, p. 6) : une valeur communale n'est diffusée (`est_diffuse = diff`) que si la commune a enregistré plus de 5 faits pendant 3 années successives (ou aucun fait 3 années de suite). Sinon (`ndiff`) le nombre et le taux sont vides, et la base donne à la place la **moyenne des communes non diffusées du même département** pour l'indicateur et l'année (`complement_info_nombre`, `complement_info_taux`).

Traitement dans le JSON :
- `taux_AAAA`, `nombre_AAAA`, `taux_moy3` restent **null** quand la valeur n'est pas diffusée, avec `diffuse_2025: false` et `annees_diffusees` (0 à 3).
- `taux_moy3_estime` remplace chaque année non diffusée par `complement_info_taux`. C'est le seul repli documenté par le SSMSI et c'est celui qui est utilisé. Ce n'est pas une valeur propre à la commune : toutes les communes non diffusées d'un département reçoivent la même. `estime: true` le signale.
- `par_annee` garde les lignes sources (diffusé ou non, nombre, taux, et les deux colonnes de repli).

Communes du périmètre avec une moyenne 2023-2025 entièrement publiée : violences sexuelles 164 sur 268, violences physiques hors famille 176, vols violents sans arme 166, vols avec armes 87, cambriolages 192, vols de véhicule 188, dégradations 210. Les vols avec armes sont non diffusés dans la majorité des communes, y compris des villes de 50 000 habitants (peu de faits).

### Ce qui est calculé par commune

Pour chaque indicateur : taux 2025, moyenne 2023-2025, rang et percentile **parmi les communes du périmètre dont la moyenne est publiée** (rang 1 = taux le plus bas ; percentile = part des autres communes classées ayant un taux plus bas), rapport au taux de la région Île-de-France (base régionale, même édition). Le bloc `reference` donne les taux de l'Île-de-France, de chaque département francilien et la distribution dans le périmètre (quartiles).

Taux moyens 2023-2025 de l'Île-de-France utilisés comme base (pour 1000) : violences sexuelles 1,76 ; violences physiques hors famille 3,32 ; vols violents sans arme 1,54 ; vols avec armes 0,14 ; cambriolages 6,55 (pour 1000 logements) ; vols de véhicule 2,56 ; vols dans les véhicules 4,23 ; vols d'accessoires 1,81 ; dégradations 8,24.

### Les deux composites

Formule commune : `indice = Σ poids × (taux_moy3_estime de la commune / taux_moy3 de l'Île-de-France)`. Un indice de 1,0 correspond au niveau moyen de la région (Paris inclus) sur 2023-2025 ; 0,5 = moitié moins. Le détail de chaque contribution est dans `composites.<nom>.detail`.

| Composite | Composantes et poids |
|---|---|
| `violence_personnes` | violences sexuelles 0,35 ; violences physiques hors cadre familial 0,35 ; vols violents sans arme 0,20 ; vols avec armes 0,10 |
| `atteintes_biens` | cambriolages de logement 0,40 ; vols de véhicule 0,15 ; vols dans les véhicules 0,15 ; vols d'accessoires 0,10 ; destructions et dégradations 0,20 |

Choix des poids : c'est un jugement, pas une mesure. Les deux violences contre les personnes pèsent autant l'une que l'autre et ensemble 70 % ; les vols avec armes pèsent peu parce qu'ils sont rares et presque toujours estimés.

Exclus des composites : violences intrafamiliales (elles ne disent rien de la rue ni du quartier), vols sans violence (pickpockets, très liés aux gares et centres commerciaux), stupéfiants (comptent les personnes mises en cause, donc l'activité des services), escroqueries (comptées au domicile de la victime, souvent en ligne).

Fiabilité : `poids_estime` donne la part du poids portée par des composantes estimées ; `fiable` est vrai si elle est ≤ 0,2 (119 communes pour `violence_personnes`, 167 pour `atteintes_biens`). `percentile` est calculé sur les 268 communes, `percentile_parmi_fiables` seulement entre communes fiables. Les deux diffèrent beaucoup (pour une commune de l'échantillon : 64 sur l'ensemble, 33 parmi les fiables), parce que les petites communes estimées se regroupent en bas du classement. Pour comparer des villes entre elles, utiliser l'indice lui-même ou `percentile_parmi_fiables`.

## 2. Limites à dire à l'utilisateur

1. **Délinquance enregistrée, pas délinquance subie.** Le chiffre dépend du dépôt de plainte et de l'activité des services. Selon la documentation du SSMSI (p. 5, enquêtes Cadre de vie et sécurité 2011-2018), 12 % seulement des victimes de violences sexuelles hors ménage portent plainte, contre 74 % pour les cambriolages. Un taux de violences sexuelles plus élevé peut traduire plus de signalements (commissariat accessible, accueil spécialisé), pas plus d'agressions.
2. **L'indicateur communal « violences sexuelles » mélange tout** : faits dans la famille et hors famille, victimes femmes, hommes et mineurs, faits anciens déclarés tard. La base ne donne ni le sexe de la victime ni le lieu (rue, transport, domicile). Au niveau national, 34 541 victimes intrafamiliales contre 87 903 hors cadre familial en 2024 (base des séries chronologiques du SSMSI), soit 28 % d'intrafamilial. Ce n'est donc pas une mesure des agressions de rue contre les femmes ; les violences physiques hors cadre familial et les vols violents sans arme en sont plus proches.
3. **Le taux est rapporté aux habitants, pas aux personnes présentes.** Les communes avec une grande gare, un centre commercial ou un quartier de bureaux (Puteaux et Courbevoie pour La Défense, Saint-Denis, Roissy, les arrondissements de Paris) ont des taux gonflés par les visiteurs. La moyenne régionale de référence inclut Paris, ce qui la tire vers le haut pour les vols.
4. **Rien sous la commune.** Aucune différence entre quartiers ou rues n'est visible. Une grande commune moyenne peut avoir des quartiers très différents.
5. **Petites communes** : quelques faits de plus ou de moins déplacent fortement le taux ; beaucoup de valeurs y sont non diffusées et remplacées par une moyenne départementale.
6. **Violences intrafamiliales** : données dans le JSON, à ne pas afficher comme mesure du quartier.
7. Environ 1 % des faits sans commune connue sont répartis par tirage par le SSMSI (documentation, p. 10).

### Présentation conseillée dans l'outil

- Afficher des **classes relatives à la zone** (par exemple 5 niveaux à partir de `quintile` ou de l'indice : nettement sous la moyenne régionale, sous, proche, au-dessus, nettement au-dessus), pas un score à la décimale.
- Montrer à côté les 3 ou 4 taux qui composent l'indice, avec « x fois la moyenne Île-de-France ».
- Quand `fiable` est faux : afficher « peu de faits enregistrés, valeur en partie estimée » plutôt qu'un rang.
- Garder la moyenne sur 3 ans comme valeur principale ; l'année 2025 seule en information.
- Ne jamais appeler l'indice « risque d'agression pour une femme » : libellé honnête = « violences contre les personnes enregistrées dans la commune ».

## 3. Ce qui existe de spécifique aux violences faites aux femmes dans l'espace public et les transports

Conclusion : **rien d'utilisable pour noter une commune ou un quartier**. Tout ce qui porte sur les femmes, les transports ou le harcèlement s'arrête à la France, à l'Île-de-France ou au mieux au département. Les séries régionales ouvertes sont reprises dans `securite_communes.json` sous `contexte_femmes_transports` (contexte seulement).

Recherche faite le 12/11/2026. Le site interieur.gouv.fr refuse les lectures automatiques : les pages Interstats ont été lues via des copies archivées quand il en existait. « Vérifié » = page ou fichier ouvert ; « non vérifié » = connu par un extrait de moteur de recherche ou cité par une autre source.

| Source | Ce qu'elle mesure | Maille | Année | Licence / accès | Utilisable pour la note ? |
|---|---|---|---|---|---|
| SSMSI, base communale (ci-dessus) | Victimes de violences sexuelles enregistrées, sans distinction de sexe, de lieu ni de cadre familial | Commune | 2016-2025 | Licence Ouverte 2.0 | **Oui**, seule mesure communale ; limites ci-dessus |
| SSMSI, base départementale (même jeu) | Mêmes indicateurs + homicides. Violences sexuelles 2025 pour 1000 hab. : 78 : 1,42 ; 92 : 1,47 ; 95 : 1,68 ; 93 : 2,01 ; 75 : 3,00 (vérifié) | Département | 2016-2025 | Licence Ouverte 2.0 | Référence seulement (`reference.departements`) |
| SSMSI, base des séries chronologiques, https://www.data.gouv.fr/datasets/service-statistique-ministeriel-de-la-securite-interieure-base-des-series-chronologiques | Victimes de violences sexuelles, de violences physiques et de vols violents **dans les transports en commun** ; violences sexuelles intrafamiliales / hors famille ; outrages sexistes | France et Île-de-France seulement (France seule pour les deux dernières) | 2016-2025 (outrages 2018-2023) | Licence Ouverte 2.0, CSV | Contexte. Île-de-France : 1 478 victimes de violences sexuelles enregistrées dans les transports en 2025 (1 382 en 2022), sur 3 509 en France |
| SSMSI, Interstats Info rapide n° 63, « Infractions pour outrage sexiste et sexuel enregistrées en 2025 », 16/04/2026, https://www.interieur.gouv.fr/Interstats/Actualites/Infractions-pour-outrage-sexiste-et-sexuel-enregistrees-en-2025-hausse-de-17-sur-un-an (vérifié via archive) | Outrages sexistes et sexuels (contravention depuis 2018, délit pour les cas aggravés depuis avril 2023) : 3 900 infractions en 2025, 90 % de victimes femmes et 14 % dans les transports en commun (périmètre police nationale) | France, quelques taux par agglomération | 2025 | Publication ; pas de jeu de données communal ni départemental sur data.gouv.fr | Non : volumes minuscules, reflètent surtout la verbalisation |
| SSMSI, Info rapide annuelle sur la délinquance dans les transports en commun (n° 67 pour 2025) | Vols et violences enregistrés dans les réseaux de transport | France, Île-de-France | 2025 | Page non consultable ce jour (non vérifié) ; chiffres ouverts = séries ci-dessus | Contexte. Aucune donnée par ligne ni par gare |
| SSMSI, enquête « Vécu et ressenti en matière de sécurité » (VRS), https://www.interieur.gouv.fr/Interstats/L-enquete-Vecu-et-ressenti-en-matiere-de-securite-VRS (vérifié via archive) | Enquête de victimation annuelle depuis 2022, environ 200 000 répondants : victimations déclarées, sentiment d'insécurité, renoncement à sortir seul, par sexe | France, régions, quelques cartes départementales dans l'atlas départemental ; pas de commune | Collecte 2025 publiée le 29/10/2026 | Tableaux joints aux publications ; pas de jeu sur data.gouv.fr ; licence non précisée | Contexte. Ordres de grandeur rapportés par la presse spécialisée (non vérifiés sur le PDF du SSMSI) : 26 % des femmes se sentent en insécurité dans leur quartier, 43 % des personnes dans les transports |
| Institut Paris Region, « Victimation et sentiment d'insécurité en Île-de-France », 12e enquête (2023), premiers résultats, janvier 2024 (PDF ouvert sur une copie tierce) | Enquête téléphonique bisannuelle depuis 2001, 9 048 Franciliens : peur dans les transports, par mode | Île-de-France ; environ 900 à 1 200 répondants par département | 2023 (pas d'édition 2025 trouvée) | Publication ; pas d'open data | Contexte. Peur déclarée par mode : RER 29,9 %, métro 29,2 %, train 19,0 %, bus 15,0 %, tramway 14,2 %. 30,7 % des agressions sexuelles déclarées ont lieu dans les transports ou les gares. Le détail par sexe et par département est dans des notes antérieures (Note rapide n° 780 de 2018 et n° 964 de 2022), non ouvertes |
| Île-de-France Mobilités, SNCF, RATP (portails open data) | Recherche de jeux sur la sûreté, le harcèlement, la vidéoprotection, le 3117, l'arrêt à la demande | - | - | IDFM et RATP : rien. SNCF : trois jeux nationaux datés de 2017 (indicateurs mensuels de sûreté, caméras, effectifs), sans maille gare | Non |
| Observatoire national de la délinquance dans les transports (ONDT) | Statut actuel et publications | - | - | Non vérifié ; rien d'ouvert trouvé | Non |
| Délinquance infra-communale (IRIS, quartier, faits géolocalisés) | - | - | - | Aucun jeu officiel ouvert en France. Le SSMSI publie des études sur les quartiers prioritaires (Info rapide n° 29 et n° 46) sans base téléchargeable. Un jeu « classement des quartiers IRIS » déposé par un particulier sur data.gouv.fr n'a pas de méthode documentée | Non (le jeu tiers est à éviter) |
| Enquêtes nationales : Virage (INED, 2015), Genese (SSMSI, 2021), consultation du HCE de 2015 (« 100 % des utilisatrices ») | Violences subies par les femmes, dont espace public | France | 2015-2021 | Publications. Non rouvertes ce jour. Le chiffre du HCE vient d'une consultation non représentative | Non |

Usage possible, à décider par le propriétaire : la peur déclarée par mode (enquête de l'Institut Paris Region) pourrait nourrir une remarque du type « trajet en RER de nuit » sur une annonce. Ce serait un jugement, pas un risque local mesuré.

## 4. Quartiers prioritaires de la politique de la ville : `qpv.geojson`

- **Source** : Agence nationale de la cohésion des territoires (ANCT), périmètres des QPV 2024 (décret du 28/12/2023), https://www.data.gouv.fr/datasets/quartiers-prioritaires-de-la-politique-de-la-ville-qpv, fichier `QP2024_France_hexagonale_LB93.geojson` (version du 15/01/2026), Licence Ouverte.
- **Contenu** : 176 quartiers d'Île-de-France qui touchent le périmètre + 1,5 km (dont quelques-uns à Paris, en bordure). Propriétés : `code_qp`, `nom`, `insee_com`, `communes`, `departement`, `surface_ha`. Géométrie simplifiée à 3 m, WGS84.
- **Ce que c'est** : un zonage défini par la concentration de ménages à bas revenus. **Ce n'est pas une mesure de délinquance.** À n'afficher que comme contexte facultatif, jamais dans la note de sécurité.

## 5. Vérifié / supposé

- Vérifié : lecture de la documentation PDF du SSMSI (règles de diffusion, repli, changement d'indicateur) ; présence des 268 communes ; libellés des 15 indicateurs ; cohérence des taux régionaux avec la base régionale ; séries régionales des transports relues dans le fichier.
- Supposé : la moyenne simple des 3 taux annuels (et non le total des faits rapporté à la population) ; les poids des composites ; le seuil de 0,2 pour `fiable`.
- Non vérifié : les publications marquées comme telles dans le tableau.
