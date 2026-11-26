# Installer Affût

Ce document décrit l'installation à la main. La voie recommandée est de faire l'installation avec Claude Code sur le
serveur, qui suit [INSTALL-AVEC-CLAUDE.md](INSTALL-AVEC-CLAUDE.md) et vous pose les questions dans l'ordre ; les étapes
ci-dessous restent valables et vous servent à vérifier ce qui a été fait.

Une installation sert **un foyer** (une à quelques personnes qui cherchent ensemble). Elle comprend un serveur web,
des commandes lancées à intervalles réguliers (collecte, tâches, enrichissement), deux bases SQLite et les données de
référence de votre région.

Sommaire : prérequis · installation avec Docker · installation sans Docker · première connexion · tâches planifiées ·
mise à jour et sauvegarde · dépannage.

## 1. Prérequis

- Un serveur Linux joignable depuis Internet (un petit VPS suffit pour le serveur web ; la construction des données
  de région demande plus de mémoire et de disque, voir [REGION.md](REGION.md)).
- Un nom de domaine (ou un sous-domaine) qui pointe vers ce serveur, et un certificat https. Caddy l'obtient seul ;
  avec nginx, utilisez par exemple certbot. Affût refuse une `public_url` en http hors `localhost`.
- Un compte chez au moins un fournisseur d'identité (Google, Microsoft, GitHub, GitLab, ou un serveur OIDC à vous),
  pour y créer l'application de connexion : [SSO.md](SSO.md). Affût n'a pas de mot de passe local.
- Avec Docker : Docker Engine et le greffon Compose 2.24 ou plus récent.
- Sans Docker : Python 3.12 ou plus récent, [uv](https://docs.astral.sh/uv/), systemd, nginx ou Caddy.
- Facultatif : Node.js 20 ou plus récent pour lancer les tests JavaScript.

## 2. Configuration commune

Deux fichiers, quelle que soit la méthode :

| Fichier | Contenu | Modèle |
|---|---|---|
| `affut.toml` | Le déploiement : URL publique, fournisseurs SSO, région, sources, chemins. Aucun secret. | [`affut.example.toml`](../affut.example.toml) |
| fichier d'environnement | Les secrets : secrets clients SSO, jetons, mots de passe. Mode 0600. | [`deploy/affut.env.example`](../deploy/affut.env.example) |

Toutes les clés sont décrites dans [CONFIGURATION.md](CONFIGURATION.md). Le minimum à changer dans la copie de
`affut.example.toml` :

1. `[server] public_url` : l'adresse que vous taperez dans le navigateur, avec le `/` final
   (`https://affut.example.org/`, ou `https://example.org/affut/` derrière un préfixe).
2. `[server] trusted_proxies` : l'adresse du reverse proxy vu par Affût (`127.0.0.1` sans Docker ; `172.30.57.1`
   avec le `compose.yaml` fourni et un proxy installé sur l'hôte).
3. `[auth.providers.<clé>]` : au moins un fournisseur, avec son `client_id` ([SSO.md](SSO.md)). Son secret va dans le
   fichier d'environnement : `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET`.
4. `[sources] enabled` : les sources que vous avez le droit d'utiliser ([SOURCES.md](SOURCES.md)). Commencez par
   `["captures"]` ou une liste vide si vous hésitez.
5. Facultatif : la section `[household]` (graine du foyer : zone, budget, destinations), copiée en base au premier
   démarrage. Sans elle, le propriétaire renseigne ces réglages dans la page Réglages.

Vérifiez le fichier avant de démarrer quoi que ce soit :

```sh
cd app && uv run python -m appart --config ../affut.toml config check   # « ok: … » ou la liste des erreurs
cd app && uv run python -m appart --config ../affut.toml config show    # configuration résolue, secrets masqués
```

Le serveur web refuse de démarrer sur une configuration invalide.

## 3. Installation avec Docker

Les fichiers sont dans [`deploy/`](../deploy) : `Dockerfile` (image multi-étapes, utilisateur non root `affut`,
dépendances installées par uv depuis les `uv.lock`), `compose.yaml` (service `web` et service `scheduler`),
`entrypoint.sh`, `scheduler.py`.

```sh
git clone <adresse du dépôt> affut && cd affut
cp affut.example.toml deploy/affut.toml          # puis éditez-le (section 2)
cp deploy/affut.env.example deploy/affut.env     # puis remplissez les secrets
chmod 600 deploy/affut.env
docker compose -f deploy/compose.yaml run --rm --no-deps web appart config check
docker compose -f deploy/compose.yaml up -d --build
```

`deploy/affut.toml` et `deploy/affut.env` sont ignorés par git. Dans le conteneur, `affut.toml` est monté en
`/srv/affut/affut.toml` : les chemins relatifs de l'exemple (`./var`, `./data`, `./routing/data`) tombent dans les
trois volumes nommés `affut-var`, `affut-data` et `affut-routing`. Gardez-les relatifs.

Ce que fait `compose.yaml` :

- `web` écoute sur `127.0.0.1:8767` de l'hôte seulement. Mettez un reverse proxy en https devant
  ([section 5](#5-reverse-proxy)).
- `scheduler` partage le réseau de `web` : les commandes joignent le serveur à `http://127.0.0.1:8767` (la valeur par
  défaut de `server.internal_url`) avec le jeton de service. Il lance les commandes périodiques une à une selon
  `AFFUT_SCHEDULE` (par défaut `jobs=5m collect=3h enrich=1h duel-reasons=6h answer-notes=6h criteria=1h`) et garde
  l'heure du dernier lancement dans `var/scheduler.json`.
- Les conteneurs tournent en lecture seule, sans privilège, avec `restart: unless-stopped`.

Le moteur de routage local (Valhalla, plusieurs centaines de Mo) n'est pas dans l'image par défaut. Pour l'inclure :

```sh
AFFUT_WITH_ROUTING=1 docker compose -f deploy/compose.yaml build
```

Sans lui, les temps en voiture et à vélo sont des estimations à vol d'oiseau (`[routing] enabled = false`).

Lancer une commande à la main :

```sh
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart status
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart region build
```

L'enrichissement par l'outil en ligne de commande `claude` (`[enrich] backend = "cli"`) n'est pas disponible dans
l'image : utilisez `backend = "api"` avec `ANTHROPIC_API_KEY`, ou laissez `[enrich] enabled = false`.

## 4. Installation sans Docker (systemd)

Les unités d'exemple sont dans [`deploy/systemd/`](../deploy/systemd). Elles supposent le code dans `/opt/affut`,
un utilisateur système `affut`, la configuration dans `/etc/affut/` et les données dans `/var/lib/affut/`.

```sh
sudo useradd --system --home-dir /var/lib/affut --shell /usr/sbin/nologin affut
sudo git clone <adresse du dépôt> /opt/affut
cd /opt/affut
sudo uv sync --project app --frozen --no-dev --group build
sudo uv sync --project web --frozen --no-dev
sudo python3 extension/build.py                  # le .zip de l'extension servi par la page ext/
sudo install -d -o affut -g affut -m 0750 /var/lib/affut /var/lib/affut/var /var/lib/affut/data /var/lib/affut/routing
sudo install -d -m 0755 /etc/affut
sudo cp affut.example.toml /etc/affut/affut.toml
sudo install -m 0640 -g affut deploy/affut.env.example /etc/affut/affut.env
```

Dans `/etc/affut/affut.toml`, donnez des chemins **absolus** (un chemin relatif part du dossier du fichier, ici
`/etc/affut`, qui n'est pas inscriptible par le service) :

```toml
[paths]
var_dir = "/var/lib/affut/var"
data_dir = "/var/lib/affut/data"
routing_dir = "/var/lib/affut/routing"
```

Le serveur web et les commandes lisent les fichiers de référence de la région dans `paths.data_dir`. Le barème des
plafonds de loyer est livré avec le code (pack `fr`, `packs/fr/rent_caps.json`) ; ajoutez les communes de votre zone
et leur zone Pinel dans `<data_dir>/rent_caps.json` (voir [CONFIGURATION.md](CONFIGURATION.md)).

Puis vérifiez et installez les services (commandes root : relisez-les avant) :

```sh
sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml /opt/affut/app/.venv/bin/python -m appart --config /etc/affut/affut.toml config check
sudo cp deploy/systemd/affut-web.service deploy/systemd/affut@.service deploy/systemd/affut-*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now affut-web.service
sudo systemctl enable --now affut-jobs.timer affut-collect.timer
# facultatif, seulement avec [enrich] enabled = true :
sudo systemctl enable --now affut-enrich.timer affut-duel-reasons.timer affut-answer-notes.timer
# critères personnalisés (les méthodes sans modèle tournent même avec [enrich] enabled = false) :
sudo systemctl enable --now affut-criteria.timer
```

`affut@.service` lance une commande de `app/` (`affut@collect.service` lance `python -m appart collect`). Si vous
changez `[server] port`, reportez-le sur la ligne `ExecStart` de `affut-web.service`. `trusted_proxies` n'a pas à y
être répété : uvicorn est lancé avec `--no-proxy-headers` et c'est le serveur qui lit `X-Forwarded-For`, seulement
quand la connexion vient d'une adresse de cette liste.

Moteur de routage (facultatif) : voir [REGION.md](REGION.md) et `routing/README.md`.

## 5. Reverse proxy

- nginx : [`deploy/nginx/affut.conf`](../deploy/nginx/affut.conf). Deux variantes : à la racine d'un nom
  (`https://affut.example.org/`) ou sous un préfixe (`https://example.org/affut/`). Limite de débit sur `auth/`,
  en-têtes `X-Forwarded-*`, taille des requêtes portée à 4 Mo pour les captures.
- Caddy : [`deploy/caddy/Caddyfile`](../deploy/caddy/Caddyfile). Certificat automatique. La limite de débit demande un
  module tiers (indiqué dans le fichier) ; le serveur limite lui-même les essais sur `auth/*`.

Dans les deux cas, le serveur reste monté à la racine et le proxy retire le préfixe. Les URL absolues (retour SSO,
liens d'invitation) viennent uniquement de `public_url` : la valeur de `public_url` et l'adresse réelle doivent
correspondre exactement, préfixe compris.

## 6. Première connexion : amorçage du propriétaire

Au premier démarrage, s'il n'existe aucun propriétaire ayant déjà ouvert une session par SSO et qu'au moins un
fournisseur est déclaré dans `[auth.providers]`, le serveur écrit **une fois** dans son journal un lien d'amorçage,
valable 24 heures (`[auth] bootstrap_ttl_hours`) et à usage unique. Tant que ce lien reste valable, un redémarrage
n'en écrit pas d'autre ; s'il a expiré sans servir, le démarrage suivant en écrit un nouveau :

```
Affût : aucun propriétaire. Ouvrez https://affut.example.org/auth/bootstrap#t=afi_… (valable 24 h, usage unique)
```

Pour le retrouver :

```sh
docker compose -f deploy/compose.yaml logs web | grep auth/bootstrap     # Docker
journalctl -u affut-web.service | grep auth/bootstrap                     # systemd
```

Ouvrez ce lien, choisissez votre fournisseur et connectez-vous : vous devenez propriétaire du foyer. Sur une
installation migrée, la page propose aussi de reprendre un membre existant qui n'a pas encore de compte (`p1`,
`p2`) au lieu d'en créer un nouveau. Ensuite :

1. Page Réglages : nom du foyer, destinations, zone de recherche, budget, critères (si vous n'avez pas mis de graine
   `[household]`).
2. Invitez les autres membres (Réglages, Membres : un lien d'invitation par personne, à usage unique, valable 72 h
   par défaut, `[auth] invitation_ttl_hours`). Rôles : `member` (écrit), `viewer` (lecture seule). Une invitation
   peut être réservée à une adresse e-mail : elle ne vaut alors que si le fournisseur déclare cette adresse
   vérifiée.
3. Construisez les données de la région : [REGION.md](REGION.md).
4. Pour l'extension, chaque membre de rôle `member` ou propriétaire crée son jeton d'API (un `viewer` n'en a pas) :
   [EXTENSION.md](EXTENSION.md).

Lien perdu ou expiré, ou propriétaire qui a perdu son accès : la commande suivante révoque les liens d'amorçage en
cours et en imprime un nouveau (elle s'arrête en erreur si aucun fournisseur n'est déclaré).

```sh
docker compose -f deploy/compose.yaml exec web /opt/affut/deploy/entrypoint.sh dash auth bootstrap-token   # Docker
sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml sh -c 'cd /opt/affut/web && .venv/bin/python -m dash.auth bootstrap-token'
```

## 7. Tâches planifiées

| Commande | Rythme proposé | Rôle |
|---|---|---|
| `jobs` | 5 min | Recalculs demandés par un changement de réglage (zone, destination). |
| `collect` | 3 h | Collecte des sources de `[sources] enabled`, historique, retraits, features, doublons. |
| `enrich` | 1 h | Complément des fiches par un modèle ; ne fait rien tant que `[enrich] enabled = false`. |
| `duel-reasons`, `answer-notes` | 6 h | Lecture par le modèle des textes libres saisis dans la page ; idem. En achat : arrêt propre, « location seulement ». |
| `criteria` | 1 h | Critères personnalisés ([PERSONNALISER.md](PERSONNALISER.md)) : méthodes sans modèle, puis au plus `[advanced.criteria] per_run_cap` appels au modèle (20) ; la part modèle ne fait rien tant que `[enrich] enabled = false`. |

Docker : service `scheduler` (variable `AFFUT_SCHEDULE`). systemd : les minuteries `affut-*.timer`. Un rythme de
collecte plus serré multiplie les requêtes vers les sites : restez sobre ([SOURCES.md](SOURCES.md)).

## 8. Mise à jour et sauvegarde

À sauvegarder : `var/dashboard.db` (membres, réglages, notes, statuts : **non reconstructible**), `affut.toml`, le
fichier de secrets, `var/captures/`. `var/appart.db` et les données de région se reconstruisent.

Copie cohérente d'une base SQLite en service :

```sh
sqlite3 /var/lib/affut/var/dashboard.db ".backup '/sauvegardes/dashboard-$(date +%F).db'"
```

Mise à jour : `git pull`, puis `docker compose -f deploy/compose.yaml up -d --build`, ou sans Docker
`uv sync` des deux projets et `systemctl restart affut-web.service`. Les migrations de base sont additives et se font
au démarrage.

## 9. Dépannage

| Symptôme | Piste |
|---|---|
| Le serveur ne démarre pas | `appart config check` : chaque erreur donne le chemin de la clé fautive. |
| « redirect_uri mismatch » chez le fournisseur | L'URL de retour déclarée doit être exactement `<public_url>auth/callback/<clé>` ([SSO.md](SSO.md)). |
| Connexion refusée, page 403 « pas invité » | Aucun compte n'est créé sans invitation : passez par le lien d'amorçage ou d'invitation. |
| Requêtes modifiantes refusées (`bad_origin`) | `public_url` ne correspond pas à l'adresse du navigateur (schéma, nom, port, préfixe). |
| Les tâches reçoivent 401 | Le jeton de service diffère entre le web et les commandes : même `AFFUT_SERVICE_TOKEN`, ou même `var_dir`. |
| Carte vide, pas de temps de trajet | Données de région absentes : [REGION.md](REGION.md). |
