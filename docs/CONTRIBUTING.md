# Contribuer

Merci de l'intérêt. Affût est un petit projet maintenu bénévolement ; les contributions ciblées (une source, une
région, une correction, un test) sont les plus faciles à accueillir. Pour un changement plus large, ouvrez d'abord
un ticket pour en discuter.

## Organisation du dépôt

| Dossier | Contenu |
|---|---|
| `app/` | Collecte, base des annonces, features, doublons, trajets, enrichissement (`python -m appart …`). |
| `web/` | Serveur FastAPI (`dash/`) et page sans framework (`static/`). |
| `extension/` | Extension Chrome (Manifest V3). |
| `data/build/`, `routing/` | Construction des données de région, moteur de routage. |
| `regions/`, `packs/` | Préréglages de région et règles propres à un pays. |
| `deploy/` | Docker, systemd, nginx, Caddy. |
| `docs/` | Documentation ; [ARCHITECTURE.md](ARCHITECTURE.md) décrit le modèle et les choix. |

## Lancer les tests

Prérequis : Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 20+.

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

Les tests ne font **aucune requête réseau** vers un site d'annonces : ils lisent des pages d'exemple dans
`app/tests/fixtures/`. L'intégration continue (`.github/workflows/tests.yml`) lance ces quatre suites.

Jeu de démonstration (annonces fictives, aucune donnée réelle) pour voir la page sans rien installer d'autre :
voir le [README](../README.md#essayer-sans-rien-configurer).

## Règles du projet

- **Aucun secret, aucune donnée personnelle** dans le dépôt : pas de vraie adresse, de vrai nom, de vrai employeur,
  de vraie annonce identifiable. Les exemples utilisent `example.org`, des noms génériques et des lieux publics.
  Une page d'exemple tirée d'un vrai site doit être anonymisée (noms, téléphones, références, photos).
- **Pas de requête vers un site d'annonces dans les tests**, ni dans l'intégration continue.
- **Texte dans la page** : tout texte venu d'une annonce, d'un membre ou du serveur est inséré avec `textContent` (ou
  `setAttribute`), jamais avec `innerHTML`.
- **Migrations additives** : on ajoute des tables ou des colonnes, on ne renomme ni ne supprime ; une installation
  existante doit démarrer sans intervention.
- **Configuration** : une nouvelle clé d'`affut.toml` va dans `app/appart/schema/affut.schema.json`, avec son rôle dans
  `scripts/config_reference.py` ; régénérez le tableau de [CONFIGURATION.md](CONFIGURATION.md)
  (`cd app && uv run python ../scripts/config_reference.py --write`). Un test vérifie qu'il est à jour.
- **Sobriété envers les sites** : une source respecte le client HTTP commun (`app/appart/http.py` : pause par hôte,
  arrêt sur page de vérification), et ne contourne aucune protection.

## Ajouter une source

1. Une classe dans `app/appart/sources/`, sur le modèle de `base.py`.
2. Des pages d'exemple anonymisées dans `app/tests/fixtures/` et les tests qui les lisent.
3. Une ligne dans [SOURCES.md](SOURCES.md) : ce que la source lit, ce qu'elle exige.
4. Vérifiez vous-même que les conditions du site permettent ce que fait la source ; dites-le dans la demande de fusion.

## Ajouter une région

Un dossier `regions/<id>/region.toml` (clés décrites dans [REGION.md](REGION.md)), testé avec
`python -m appart region check` puis une construction complète. Indiquez la licence de chaque jeu de données.

## Demandes de fusion

Petites et ciblées, avec les tests verts. Le texte de l'interface et la documentation sont en français. En proposant
une contribution, vous acceptez qu'elle soit publiée sous la licence MIT du projet.
