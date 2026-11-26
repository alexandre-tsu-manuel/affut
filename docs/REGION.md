# Construire les données de sa région

Affût calcule sur votre machine les temps de trajet, les gares proches, les lignes de transport et le contexte des
communes. Il lui faut pour cela des données de référence que **vous téléchargez vous-même** depuis des sources
publiques, sous leurs propres licences. Aucune de ces données n'est dans le dépôt, et aucune position d'annonce ni de
destination n'est envoyée à un service en ligne : les téléchargements sont des fichiers complets, sans paramètre.

## 1. Choisir la région

`[region] preset` dans `affut.toml` désigne un dossier de `regions/`. Un seul préréglage est fourni : `idf`
(Île-de-France, [`regions/idf/region.toml`](../regions/idf/region.toml)) : départements, extrait OpenStreetMap,
GTFS d'Île-de-France Mobilités, pôles de correspondance, réglages des sources in'li et CDC Habitat.

Pour une autre zone, deux possibilités :

- `preset = "custom"` et une section `[region.custom]` dans `affut.toml`, avec les mêmes clés que `region.toml` ;
- ou un nouveau dossier `regions/<id>/region.toml` (contribution bienvenue).

Clés d'une région (validées par `app/appart/region.py`) :

| Clé | Obligatoire | Rôle |
|---|---|---|
| `id`, `label` | oui | Identifiant (`[a-z0-9_-]`) et nom affiché. |
| `country` | oui | Code pays sur deux lettres. Le pack `fr` et les étapes `context` et `scope` supposent la France. |
| `departments` | oui | Codes des départements couverts. |
| `[[gtfs]]` | oui | Un bloc par réseau de transport : `id`, `url` (http(s), `file://` ou chemin local), `id_prefix`, `line_labels` (`idfm` ou `generic`), `dir`. |
| `[osm] extract_url` | pour le routage | Extrait OpenStreetMap au format `.osm.pbf` (par exemple un fichier régional de Geofabrik). |
| `timezone`, `packs` | non | Fuseau ; packs qui ont un sens ici. |
| `[journeys]` | non | `service_date` (`"auto"` : le prochain mardi sans jour férié du calendrier GTFS), `gtfs_dir`. |
| `[map]` | non | `center` `[lon, lat]`, `zoom`, `emphasis_lines`. |
| `[hubs.*]`, `[hubs_walk]`, `[hubs_fallback]`, `[features]` | non | Pôles de correspondance : seulement un repli des trajets porte à porte. |
| `[sources.inli]`, `[sources.cdchabitat]` | pour ces sources | Correspondance département vers l'adresse de recherche du site. |
| `[routing] rush_file` | non | Modèle d'heure de pointe calé sur votre zone (voir `routing/rush.toml`). |

```sh
cd app && uv run python -m appart region check      # valide la région choisie
```

Régions hors de France : hors du périmètre de la version 1. Une région `custom` avec son propre GTFS fonctionne pour
les trajets en transports, mais les étapes `context` et `scope` lisent des fichiers publics français.

## 2. Ce qu'il faut avant de construire

- La **zone de recherche** du foyer et, pour une zone en temps de trajet, sa **destination d'ancrage** (le lieu
  autour duquel la zone est tracée, en temps de voiture) : graine `[household]` d'`affut.toml` ou page Réglages.
  L'étape `scope` en a besoin.
- Pour le routage : le moteur Valhalla, dans son propre environnement (`routing/README.md`) :

  ```sh
  cd routing && uv venv .venv && uv pip install --python .venv/bin/python pyvalhalla
  ```

  Avec Docker : image construite avec `AFFUT_WITH_ROUTING=1` ([INSTALL.md](INSTALL.md)).
- De la place et de la mémoire : un extrait OpenStreetMap régional pèse des centaines de Mo, le graphe de routage
  davantage, et sa construction peut demander plusieurs Go de mémoire.

## 3. Construire

```sh
cd app && uv run python -m appart region build                 # toutes les étapes, dans l'ordre
cd app && uv run python -m appart region build --step gtfs     # une étape (répétable : --step a --step b)
```

Avec Docker :

```sh
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart region build
```

Les étapes, dans l'ordre où elles s'exécutent :

| Étape | Réseau | Ce qu'elle produit |
|---|---|---|
| `osm` | oui | Télécharge l'extrait `[osm] extract_url` dans `<routing_dir>/osm/`. |
| `graph` | non | Construit le graphe de routage Valhalla (`<routing_dir>/valhalla/tiles/`). |
| `gtfs` | oui (sauf fichiers locaux) | Télécharge et décompresse chaque `[[gtfs]]` sous `<data_dir>/raw/gtfs/`. |
| `stations` | non | `stations.json` : gares, lignes, fréquences, temps directs vers les pôles. |
| `lines` | oui pour `idfm` | `lines.geojson` : tracés des lignes pour la carte. |
| `context` | non | Sécurité, quartiers prioritaires, commerces, espaces verts, cadre de vie des communes (pack `fr`). |
| `scope` | oui (contours manquants) | Zone de temps de trajet autour de la destination d'ancrage, `communes_scope.json`, `communes_all.json`. |
| `transit` | non | Grille horaire d'un jour de service et profils des trajets porte à porte (`<data_dir>/transit/`). |

L'étape `context` lit des fichiers publics français qu'il faut avoir téléchargés une fois (INSEE, data.gouv.fr) :

```sh
cd app && uv run python -I ../data/build/build_context.py download --data-dir <data_dir> --region ../regions/idf/region.toml
```

Une étape qui échoue arrête la construction et affiche la fin de son journal ; relancez-la seule avec `--step` une
fois le problème réglé.

## 4. Mettre à jour

- Grilles horaires : les GTFS ont un calendrier limité (quelques semaines). Relancez `--step gtfs --step stations
  --step transit`, puis `python -m appart journeys` pour recalculer les trajets des annonces.
- Carte routière : `--step osm --step graph` quelques fois par an suffit.
- Zone ou destination changée dans la page Réglages : les recalculs passent par la commande `jobs` (tâche planifiée).

## 5. Licences des données que vous téléchargez

Vous téléchargez ces données vous-même et vous êtes tenu par leurs licences. Affût ne les redistribue pas.

| Données | Licence habituelle | Ce que cela implique pour vous |
|---|---|---|
| OpenStreetMap (routes, commerces, espaces verts) | Open Database License (ODbL) 1.0, © les contributeurs d'OpenStreetMap | Usage privé libre. Si vous **publiez** une base dérivée (graphe, fichiers construits), elle doit rester sous ODbL, avec l'attribution. Toute carte ou image montrée publiquement porte la mention « © OpenStreetMap contributors ». |
| GTFS d'Île-de-France Mobilités | ODbL au moment de l'écriture (vérifiez la page du jeu de données) | Mêmes obligations : attribution, partage à l'identique d'une base dérivée publiée. |
| Autres GTFS | Variable selon l'éditeur (ODbL, Licence Ouverte, CC BY…) | Lisez la licence du jeu de données avant de l'utiliser. |
| INSEE, data.gouv.fr, Base Adresse Nationale, geo.api.gouv.fr, statistiques de délinquance | Licence Ouverte / Open Licence 2.0 (Etalab) | Réutilisation libre avec mention de la source. |
| Tracés du réseau ferré d'Île-de-France | Licence Ouverte 2.0 | Idem. |

En pratique : gardez les fichiers construits sur votre serveur, ne les commitez pas (le `.gitignore` les exclut) et ne
les publiez pas sans respecter ces conditions. Les fonds de carte affichés dans la page viennent d'OpenFreeMap, avec
l'attribution OpenStreetMap requise. Détails : [`NOTICE`](../NOTICE), `data/README.md`, `data/poi_sources.md`,
`data/securite_sources.md`.
