# Affût

Affût est un outil auto-hébergé pour chercher un logement à louer (ou, avec des limites, à acheter) à plusieurs. Il
rassemble les annonces qu'un foyer reçoit ou consulte (alertes e-mail, quelques sites, pages copiées par une extension Chrome), garde leur historique
(baisses de loyer, retraits), repère le même logement publié plusieurs fois, calcule sur votre serveur les temps de
trajet vers vos destinations et des informations de quartier, et présente le tout dans une page web privée, partagée
entre les membres du foyer, où chaque annonce reçoit une note que chacun règle à sa façon.

> **État : en cours de généralisation.** Affût a été écrit pour la recherche d'un foyer dans l'ouest de
> l'Île-de-France, et ce dépôt en est la première version publique. Le code tourne et ses tests passent, mais seule
> l'Île-de-France a un préréglage de région, les sources visent des sites français, et certains choix du premier
> foyer restent dans le code (voir « Limites connues »). Ce README ne promet rien de plus que ce qui est dans le dépôt.

Lisez [DISCLAIMER.md](DISCLAIMER.md) avant tout usage : vous êtes seul responsable du respect des conditions
d'utilisation de chaque site et du droit applicable.

## Ce que fait Affût

- **Collecte** depuis les sources que vous activez : alertes e-mail (Leboncoin, SeLoger, PAP) relevées sur une boîte
  dédiée, pages publiques de quelques sites, votre compte Jinka, et les pages que vous ouvrez vous-même dans Chrome
  ([SOURCES.md](docs/SOURCES.md)).
- **Historique** de chaque annonce : loyer, retrait, réapparition.
- **Doublons** : regroupe les publications d'un même logement ; une page de revue pour les cas douteux.
- **Trajets** calculés localement vers vos destinations : transports en commun porte à porte (grilles GTFS), voiture
  et vélo (Valhalla, facultatif). Aucune adresse n'est envoyée à un service de cartographie.
- **Quartier** : gares proches, commerces, espaces verts, données publiques de sécurité, plafonds de loyer.
- **Notes** par critère, pondérées par chaque membre ; comparaison en duel, notes et questions partagées.
- **Critères personnalisés** : le foyer décrit en une phrase ce qui compte pour lui (« pas de rez-de-chaussée »,
  « une boulangerie à moins de 10 minutes à pied »), jusqu'à 8 critères actifs. Évalués sans modèle quand une donnée
  de l'annonce, un mot-clé ou un lieu des données de la région suffit ; sinon lus par le modèle d'enrichissement, qui
  doit citer sa preuve dans l'annonce ([PERSONNALISER.md](docs/PERSONNALISER.md)).
- **Location ou achat**, un choix par installation. En achat : prix de vente stocké à part des loyers, coût mensuel
  estimé (prêt, assurance, charges de copropriété, énergie) à partir du taux que vous saisissez, viagers et biens
  vendus occupés écartés.
- **Enrichissement facultatif** par un modèle de langage (Claude), qui lit le texte et les photos des annonces pour
  compléter la fiche. Désactivé par défaut.
- **Connexion par SSO** (Google, Microsoft, GitHub, GitLab, Apple non testé, OIDC auto-hébergé), sans mot de passe,
  sur invitation ; rôles propriétaire, membre et lecture seule.

## Installer avec Claude Code (voie recommandée)

Claude Code, l'outil en ligne de commande d'Anthropic, peut faire l'installation avec vous, sur le
serveur, en suivant une procédure écrite pour lui : [docs/INSTALL-AVEC-CLAUDE.md](docs/INSTALL-AVEC-CLAUDE.md). Il
pose les questions, écrit la configuration, lance et vérifie chaque étape, et vous demande votre accord avant toute
commande root.

1. Réunissez les prérequis : un VPS Linux, un nom de domaine, un compte chez un fournisseur SSO (Google, Microsoft,
   GitHub, GitLab ou votre propre serveur OIDC), et Claude Code installé et connecté sur le serveur.
2. Clonez le dépôt sur le serveur : `git clone <adresse du dépôt> affut && cd affut`.
3. Lancez `claude` dans ce dossier.
4. Dites-lui : « Installe Affût en suivant docs/INSTALL-AVEC-CLAUDE.md ».
5. Répondez à ses questions : le domaine, le fournisseur SSO, la zone de recherche, vos destinations, location ou
   achat, le budget, et vos propres critères en langage courant.
6. Faites vous-même ce qui reste manuel : créer l'application de connexion chez le fournisseur SSO (Claude vous donne
   l'URL de retour exacte), faire pointer le DNS vers le serveur, saisir les secrets dans le fichier prévu, et
   approuver l'installation des services en root.

Claude Code n'affiche ni ne commite aucun secret, ne lance aucune collecte sur un site sans votre confirmation que
vous en avez le droit, et n'active jamais pour vous le parcours automatique de l'extension.

## Installer à la main

L'installation manuelle reste documentée pas à pas : [docs/INSTALL.md](docs/INSTALL.md) (Docker avec
`deploy/compose.yaml`, ou systemd avec les unités de `deploy/systemd/` ; exemples nginx et Caddy dans `deploy/`).

## Documentation

| Document | Contenu |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | Installation manuelle, premier propriétaire, tâches planifiées, sauvegarde. |
| [INSTALL-AVEC-CLAUDE.md](docs/INSTALL-AVEC-CLAUDE.md) | La procédure que suit Claude Code. |
| [SSO.md](docs/SSO.md) | Créer l'application de connexion chez chaque fournisseur. |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Toutes les clés d'`affut.toml` et les variables d'environnement. |
| [PERSONNALISER.md](docs/PERSONNALISER.md) | Zone, destinations, budget, location ou achat, critères, critères personnalisés. |
| [REGION.md](docs/REGION.md) | Construire les données de sa région ; licences ODbL et Licence Ouverte. |
| [SOURCES.md](docs/SOURCES.md) | Les sources d'annonces et leurs conditions. |
| [EXTENSION.md](docs/EXTENSION.md) | L'extension Chrome. |
| [SECURITY.md](docs/SECURITY.md) | Signaler une faille ; modèle de menace. |
| [CONTRIBUTING.md](docs/CONTRIBUTING.md) | Tests et règles du projet. |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Modèle de données et choix techniques. |

## Essayer sans rien configurer

Un jeu de démonstration : quelques centaines d'annonces **fictives**, produites par la vraie chaîne de traitement sur
14 jours simulés (baisses de loyer, retraits, historique). Prérequis : Python 3.12+ et
[uv](https://docs.astral.sh/uv/).

```sh
cd app && uv run python ../scripts/make_demo_data.py --out ../demo

cd ../web
AFFUT_DB=../demo/var/appart.db \
AFFUT_DASHBOARD_DB=../demo/var/dashboard.db \
AFFUT_DATA_DIR=../demo/data AFFUT_ROUTING_DIR=../demo/data \
AFFUT_AUTH_MODE=none \
uv run uvicorn dash.app:app --host 127.0.0.1 --port 8767
```

Puis ouvrez <http://localhost:8767/>, exactement cette adresse : c'est la `public_url` par défaut, et le serveur
refuse les modifications venues d'une autre origine (`127.0.0.1` compris). `AFFUT_AUTH_MODE=none` est le mode démo :
aucune connexion, chaque visiteur est le propriétaire du foyer. Le serveur ne l'accepte que si `public_url` et
`server.host` désignent la machine locale ; sans cette variable, la page demande de déclarer un fournisseur SSO.
Options du générateur : `--listings N`, `--seed N`, `--out DIR` ; la même graine donne le même jeu. Les liens et
photos des annonces pointent vers le domaine réservé `example.invalid` et ne se chargent pas. Les contours, chiffres
de sécurité et points d'intérêt de la démo sont aléatoires et ne disent rien des lieux réels dont ils portent le nom.

## Tests

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

Aucun accès réseau, aucune donnée réelle. Les vérifications dans un navigateur (`web/tests/browser_check*.py`,
Chromium de Playwright) ne font pas partie de ces suites.

## Limites connues

- Un seul préréglage de région (Île-de-France) ; les étapes de contexte et de zone lisent des données publiques
  françaises.
- L'estimation d'esthétique sans photo reflète les goûts du premier foyer (logement récent, sol façon bois) et n'est
  pas réglable ([PERSONNALISER.md](docs/PERSONNALISER.md)).
- Le préréglage Apple n'a pas été testé avec un vrai compte.
- L'extension n'est pas publiée sur le Chrome Web Store : elle se charge en mode développeur.
- Pensé pour un foyer par installation, pas pour un service ouvert à des inconnus.
- **L'achat est partiel.** Une seule source collecte des ventes, Bien'ici, et sa lecture des ventes n'est pas validée
  sur de vraies réponses du site (noms de champs supposés, [SOURCES.md](docs/SOURCES.md)). Les alertes e-mail, Jinka,
  les autres sites et les pages capturées par l'extension ne servent qu'en location ; de même l'estimation des
  charges, les critères loyer plafonné et logement réservé, les scénarios de prix des Questions, la répartition du
  marché par tranche, et la lecture des textes libres par le modèle (`duel-reasons`, `answer-notes`). Sans taux
  d'emprunt saisi, le coût est noté sur le prix ; la taxe foncière, rarement connue, compte 0 ; les frais
  d'acquisition sont un pourcentage ; le dédoublonnage reste réglé pour des loyers. Pas de recherche « location et
  achat » dans une même installation.
- **Critères personnalisés** : pas de distance à une école (aucune école dans les données), pas de relecture des
  photos par critère ; sans enrichissement par modèle, un critère « lu par le modèle » n'est pas évalué.
- La collecte automatisée peut être interdite par les conditions d'un site : vérifiez avant d'activer une source.

## Licence

MIT, voir [LICENSE](LICENSE). Données et logiciels tiers : [NOTICE](NOTICE). Avertissement :
[DISCLAIMER.md](DISCLAIMER.md).

---

## In English (short)

Affût is a self-hosted tool for a household looking for a flat to rent (buying is partly supported: one listing
source, not yet validated). It gathers listings from e-mail alerts, a
few French listing sites and pages captured by a Chrome extension, tracks their history, merges duplicates, computes
travel times locally (GTFS, optional Valhalla), and shows everything in a private web page shared by the household
members, who sign in with SSO. Only an Île-de-France region preset exists so far, and the interface and documentation
are in French.

- Recommended install: run Claude Code on your server, in the cloned repository, and ask it to « Installe Affût en
  suivant docs/INSTALL-AVEC-CLAUDE.md ». Manual install: [docs/INSTALL.md](docs/INSTALL.md).
- Demo and tests: see the commands above; no network or real data needed.
- Read [DISCLAIMER.md](DISCLAIMER.md): you alone are responsible for respecting each site's terms of use.
- Licence: MIT ([LICENSE](LICENSE)); third-party data: [NOTICE](NOTICE).
