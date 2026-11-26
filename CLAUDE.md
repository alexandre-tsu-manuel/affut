# Affût

Outil auto-hébergé pour qu'un foyer suive le marché des logements de sa région : collecte d'annonces, doublons,
temps de trajet calculés localement, notes par critère, page web partagée entre les membres (connexion SSO).

## Où sont les choses

- `app/` : collecte, base des annonces, features, doublons, trajets, enrichissement (`python -m appart …`).
- `web/` : serveur FastAPI (`web/dash/`) et page sans framework (`web/static/`).
- `extension/` : extension Chrome (Manifest V3) qui envoie les pages capturées au serveur.
- `data/build/`, `routing/`, `regions/`, `packs/` : données de région, routage, préréglages.
- `deploy/` : Docker, systemd, nginx, Caddy. `docs/` : documentation ; le modèle et les choix sont dans
  `docs/ARCHITECTURE.md`.

## Tests

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

## Règles du projet

- Aucun secret ni donnée personnelle dans le dépôt (exemples : `example.org`, « Alice », « Bruno »).
- Aucune requête vers un site d'annonces dans les tests : pages d'exemple anonymisées dans `app/tests/fixtures/`.
- Texte inséré dans la page avec `textContent` (ou `setAttribute`), jamais `innerHTML`.
- Migrations de base additives seulement.
- Nouvelle clé d'`affut.toml` : schéma `app/appart/schema/affut.schema.json`, rôle dans
  `scripts/config_reference.py`, puis `cd app && uv run python ../scripts/config_reference.py --write`.

## Installer, personnaliser

- Installation guidée : suivre `docs/INSTALL-AVEC-CLAUDE.md`, règles de sécurité comprises.
- Adapter la recherche d'un foyer : `docs/PERSONNALISER.md`.
