# Procédure d'installation pour Claude Code

Ce document s'adresse à **Claude Code**, lancé dans le dossier du dépôt sur le serveur de l'utilisateur, à qui
celui-ci a demandé : « Installe Affût en suivant docs/INSTALL-AVEC-CLAUDE.md ». Suis les étapes dans l'ordre. Chaque
étape se termine par une **vérification** : ne passe pas à la suivante tant qu'elle n'est pas satisfaite. Réfère-toi
à [INSTALL.md](INSTALL.md) pour le détail des commandes, à [CONFIGURATION.md](CONFIGURATION.md) pour les clés, à
[SSO.md](SSO.md) pour les fournisseurs.

## Règles de sécurité (à respecter pendant toute la procédure)

1. **N'affiche jamais un secret** (secret client SSO, jeton, mot de passe IMAP, clé d'API, contenu de `secret.key`
   ou `service.token`) : ni dans tes réponses, ni dans une commande dont la sortie te revient. Ne le relis pas après
   l'avoir écrit. Pour vérifier sa présence, utilise `appart config show`, qui les masque.
2. **Ne commite jamais** `affut.toml`, un fichier d'environnement ni un secret. N'ajoute rien à git pendant
   l'installation. Avant de terminer, `git status --short` ne doit montrer aucun de ces fichiers.
3. **Les secrets, l'utilisateur les saisit lui-même** dans le fichier d'environnement, avec son éditeur. Ne les lui
   demande pas dans la conversation. S'il en colle un quand même, écris-le dans le fichier sans le répéter et
   conseille-lui de le renouveler chez le fournisseur.
4. **Demande une confirmation explicite avant toute commande root** (`sudo`, écriture dans `/etc`, `/opt`,
   `/var/lib`, `systemctl`, installation de paquets) **et avant toute installation de service** (unités systemd,
   `docker compose up`). Montre la commande exacte, explique son effet en une phrase, attends le « oui ».
5. **Ne lance aucune collecte automatisée** (`appart collect`, activation d'une source dans `[sources] enabled`,
   minuterie de collecte) sur un site tant que l'utilisateur n'a pas confirmé avoir le droit de l'utiliser
   ([SOURCES.md](SOURCES.md), [DISCLAIMER.md](../DISCLAIMER.md)). Sans confirmation, laisse
   `enabled = ["captures"]`.
6. **N'active jamais pour lui le parcours automatique de l'extension** (déclaration des sites dans Réglages, case de
   l'extension). Explique-lui qu'il existe et que c'est à lui de le faire, s'il a l'autorisation du site.
7. N'envoie aucune donnée de l'utilisateur (adresses, lieux de travail) à un service en ligne sans son accord. Pour
   les positions des destinations, demande-lui les coordonnées (clic droit sur une carte en ligne, « copier les
   coordonnées »).
8. N'écris pas de données personnelles dans un fichier suivi par git.
9. **Ne lance jamais `appart criteria eval`, `appart criteria` (sans action) ni `appart criteria test` sur un critère
   lu par le modèle sans avoir annoncé le nombre d'appels au modèle** et obtenu l'accord de l'utilisateur.
   `appart criteria eval --id <id> --dry-run` le donne sans rien appeler ; `appart criteria test` fait un appel par
   tranche de 5 annonces (un seul avec l'échantillon par défaut). Un critère `model` créé **actif** est évalué par la
   tâche `jobs` dans les 5 minutes : crée-le avec `--off` tant que le coût n'est pas accepté (section « Décrire vos
   propres critères »).
10. **En achat, la règle 5 s'applique à l'identique** : la collecte des ventes sur Bien'ici est une collecte
    automatisée comme une autre.
11. **Ne propose jamais un taux d'emprunt** : demande celui que sa banque lui a annoncé. Sans taux saisi, Affût n'en
    suppose aucun.

## Étape 1. Questions, dans cet ordre

Pose les questions une par une ou par petits groupes, en langage courant. Note les réponses ; n'écris encore rien.

1. **Méthode** : Docker (Docker Engine et Compose présents ?) ou systemd directement. Vérifie toi-même :
   `docker compose version`, `uv --version`, `python3 --version` (3.12 ou plus).
2. **Domaine** : l'adresse publique (`https://…/`), avec ou sans préfixe de chemin. Vérifie que le nom résout vers ce
   serveur : `getent hosts <nom>` et l'adresse publique du serveur.
3. **Reverse proxy** : nginx ou Caddy, déjà installé ou non ; certificat https existant ou à obtenir.
4. **Fournisseur SSO** : Google, Microsoft, GitHub, GitLab, Apple (non testé) ou OIDC auto-hébergé. Une clé
   (`google`, `sso`…). Pour OIDC : l'issuer.
5. **Zone de recherche** : région (seul préréglage fourni : `idf`), puis la zone : temps de voiture autour d'une
   destination, départements, communes, ou rayon.
6. **Destinations** : pour chacune, un nom, des coordonnées, le mode (`drive`, `transit`, `bike`), son rôle (compte
   dans la note, coupure seulement, ou simple information).
7. **Louer ou acheter ?** Une seule nature par installation (pas « les deux »). Graine : `[household.search]
   kind = "rent"` ou `"buy"` ; après le premier démarrage : `appart household set search.kind '"buy"'`. En achat,
   dis-lui tout de suite ce qui ne marche pas encore (liste « location seulement » de
   [PERSONNALISER.md](PERSONNALISER.md#location-ou-achat)) : une seule source, Bien'ici, dont la lecture des ventes
   n'est pas validée ; ni alertes e-mail, ni Jinka, ni pages capturées par l'extension.
8. **Budget**, selon la réponse précédente :
   - location : loyer maximal, surface et pièces minimales (graine `[household.budget] rent_max`, `surface_min`,
     `rooms_min` ; après : `appart household set budget.rent_max 1600`), meublé accepté, colocation acceptée
     (`[household.search] furnished`, `shared` ; après : `appart household set search.furnished true`) ;
   - achat : prix maximal honoraires inclus, surface et pièces minimales (`[household.budget] price_max`,
     `surface_min`, `rooms_min` ; après : `appart household set budget.price_max 350000`) ; puis l'apport, **le taux
     annoncé par sa banque** (règle 11), la durée, et s'il les connaît l'assurance et les frais de notaire
     (`[household.finance] down_payment`, `rate_pct`, `years`, `insurance_pct`, `notary_pct`, `notary_pct_new` ;
     après : `appart household set finance '{"down_payment": 60000, "rate_pct": 3.6, "years": 25,
     "insurance_pct": 0.3, "notary_pct": 7.5, "notary_pct_new": 2.5}'`). Hors de la page Réglages, rien ne complète
     les valeurs absentes : sans `years`, le coût par mois n'est pas calculé ; sans `insurance_pct` ou `notary_pct`,
     ces parts comptent 0. Les valeurs 25 ans, 0,3 %, 7,5 % (ancien) et 2,5 % (neuf) sont les hypothèses que la page
     affiche : présente-les comme telles. Sans taux, ne mets pas de `rate_pct` (ou `null`) : le critère de coût note
     alors sur le prix.
9. **Ses propres critères, en phrases** (« un extérieur pour le chat », « pas de rez-de-chaussée »). Graine
   `[[household.custom_criteria]]` avant le premier démarrage ; après : `appart criteria add "…" --phrase "…"` puis
   `appart criteria test <id>`. Suis la conduite de la section « Décrire vos propres critères » de ce document.
10. **Sources** : lesquelles, et pour chacune la confirmation qu'il a le droit de l'utiliser (règle 5). Mail : une
    boîte dédiée et son serveur IMAP. Jinka : son compte. En achat, seule `bienici` collecte : les autres sources de
    `[sources] enabled` sont sautées (`config check` le signale sans échouer).
11. **Enrichissement par modèle** : oui (clé d'API Anthropic, coût à sa charge) ou non (`[enrich] enabled = false`).
    Sans lui, un critère personnalisé lu par le modèle reste « non évalué » et ne compte pas dans les notes.
12. **Routage local** (temps en voiture et à vélo réels) : oui (plusieurs Go de mémoire pour construire le graphe) ou
    non.

**Vérification** : récapitule toutes les réponses en une liste et fais-la valider.

## Étape 2. Ce qui reste à faire à la main par l'utilisateur

Dis-le-lui maintenant, pour qu'il le fasse en parallèle :

- créer l'application chez le fournisseur SSO, avec l'URL de retour exacte `<public_url>auth/callback/<clé>`
  (donne-lui la valeur calculée et le pas à pas de [SSO.md](SSO.md)) ;
- faire pointer le DNS du domaine vers le serveur ;
- saisir lui-même les secrets dans le fichier d'environnement (étape 4) ;
- approuver les commandes root et l'installation des services.

## Étape 3. Écrire `affut.toml`

Emplacement : `deploy/affut.toml` (Docker) ou `/etc/affut/affut.toml` (systemd, commande root : règle 4). Pars de
`affut.example.toml`. Remplis :

- `[server]` : `public_url` (avec `/` final), `trusted_proxies` (`["172.30.57.1"]` avec le `compose.yaml` fourni et un
  proxy sur l'hôte ; `["127.0.0.1"]` sans Docker).
- `[paths]` : relatifs avec Docker ; absolus sous `/var/lib/affut/` sans Docker.
- `[auth.providers.<clé>]` : `preset`, `client_id` (l'utilisateur te le donne : ce n'est pas un secret), et les clés
  propres au fournisseur.
- `[region] preset`, `[sources] enabled` (règle 5), `[enrich]`, `[routing] enabled`.
- `[household]` : la graine (nom, location ou achat, zone, budget, financement, critères, critères personnalisés,
  destinations), au format de [PERSONNALISER.md](PERSONNALISER.md). Les identifiants de destination suivent le motif
  `d_` puis 8 caractères parmi `a-h j k m n p-z 2-9` (par exemple `d_bureau23`). `config check` vérifie la forme de
  chaque `[[household.custom_criteria]]` (champs, longueurs, au plus 8 actifs) mais pas le contenu de son `spec` :
  après le premier démarrage, essaie chaque critère sans modèle avec `appart criteria test <id>` (aucun appel au
  modèle pour ces méthodes). N'y écris pas `uses_photos = true` : la relecture des photos n'existe pas dans cette
  version.

**Vérification** :

```sh
cd app && uv run python -m appart --config <chemin de affut.toml> config check
```

doit afficher `ok: …`. Corrige chaque erreur signalée (elle donne le chemin de la clé) et recommence.

## Étape 4. Le fichier des secrets

Copie `deploy/affut.env.example` vers `deploy/affut.env` (Docker) ou `/etc/affut/affut.env` (systemd, root), puis
`chmod 600` (ou `640`, groupe `affut`). Demande à l'utilisateur d'ouvrir le fichier dans son éditeur et d'y saisir
lui-même `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET` et les autres secrets utiles. N'affiche pas le fichier.

**Vérification** : `appart config show` (avec les variables du fichier chargées, ou dans le conteneur) indique
`"défini"` pour chaque secret attendu. Vérifie aussi `stat -c %a` : `600` ou `640`.

## Étape 5. Installer et démarrer

Suis [INSTALL.md](INSTALL.md) §3 (Docker) ou §4 (systemd). Chaque commande root ou de service : règle 4.

- Docker : `docker compose -f deploy/compose.yaml up -d --build` (avec `AFFUT_WITH_ROUTING=1` si routage local).
- systemd : utilisateur `affut`, `uv sync` des deux projets, dossiers, `affut-web.service`.
- Reverse proxy : adapte `deploy/nginx/affut.conf` ou `deploy/caddy/Caddyfile` (nom, préfixe, certificats), puis
  `nginx -t` ou `caddy validate` avant de recharger.

**Vérification** :

```sh
curl -fsS http://127.0.0.1:8767/healthz                                           # {"ok":true}
curl -sS -o /dev/null -w '%{http_code}\n' https://<domaine>/<préfixe>auth/login   # 200, en https
```

N'utilise pas `curl -I` : le serveur répond 405 à une requête `HEAD`. Un code 503 sur `auth/login` veut dire
qu'aucun fournisseur n'est déclaré dans `[auth.providers]`.

## Étape 6. Amorçage du propriétaire

Retrouve la ligne d'amorçage dans le journal (`docker compose -f deploy/compose.yaml logs web | grep auth/bootstrap`
ou `journalctl -u affut-web.service | grep auth/bootstrap`). Elle n'est écrite qu'une fois, au premier démarrage où
un fournisseur est déclaré ; un redémarrage n'en écrit pas d'autre tant qu'elle est valable (24 h). Ce lien est un
secret à usage unique : ne le recopie pas dans ta réponse, dis à l'utilisateur la commande qui l'affiche et laisse-le
l'ouvrir lui-même. S'il est perdu ou expiré, la commande `bootstrap-token` de [INSTALL.md](INSTALL.md) §6
(`… entrypoint.sh dash auth bootstrap-token` sous Docker, `python -m dash.auth bootstrap-token` sous systemd)
révoque l'ancien lien et imprime le nouveau : même règle, c'est l'utilisateur qui la lance et lit le résultat
(règle 4 pour la commande root). Sur une installation migrée, la page d'amorçage propose de reprendre un membre
existant (`p1`, `p2`) : l'utilisateur choisit.

**Vérification** : l'utilisateur confirme qu'il est connecté et voit la page ; la page Réglages s'ouvre.

## Étape 7. Données de la région

Suis [REGION.md](REGION.md). Préviens de la durée et des téléchargements (plusieurs centaines de Mo), puis lance
`appart region check`, le téléchargement des fichiers publics de l'étape `context`, et `appart region build`. Si le
routage local n'est pas installé, lance les étapes sans `osm` ni `graph`.

**Vérification** : `appart region check` sans erreur ; `stations.json`, `lines.geojson` et `communes_scope.json`
présents dans `data_dir` ; la carte de la page affiche les lignes.

## Étape 8. Tâches planifiées

- Docker : le service `scheduler` tourne déjà. Si l'utilisateur n'a confirmé aucune source collectée (règle 5),
  retire `collect=…` de `AFFUT_SCHEDULE` dans `compose.yaml` ou confirme que `[sources] enabled` ne contient que
  `captures`.
- systemd : active `affut-jobs.timer` ; `affut-collect.timer` seulement après la confirmation de la règle 5 ;
  `affut-enrich.timer`, `affut-duel-reasons.timer`, `affut-answer-notes.timer` seulement si l'enrichissement est
  activé ; `affut-criteria.timer` (critères personnalisés, toutes les heures) dès que le foyer a un critère
  personnalisé : ses méthodes sans modèle tournent même enrichissement désactivé, et sa part modèle est plafonnée à
  `[advanced.criteria] per_run_cap` appels par passage (20). Chaque activation : règle 4.
- Docker : le planning par défaut contient déjà `criteria=1h`. Avant de laisser tourner un critère lu par le modèle,
  règle 9.

**Vérification** : `systemctl list-timers 'affut-*'` ou `docker compose -f deploy/compose.yaml logs scheduler` ;
`appart status` après le premier passage.

## Décrire vos propres critères

Un critère personnalisé est une phrase du foyer, vérifiée sur chaque annonce (définition, méthodes et limites :
[PERSONNALISER.md](PERSONNALISER.md#décrire-vos-propres-critères-en-langage-courant)). Avant le premier démarrage,
écris-le dans la graine `[[household.custom_criteria]]` ; après, utilise les commandes `appart criteria …`, ou guide
le propriétaire dans la page Réglages (bloc « Vos critères » de la section « Critères »).

Lancer une commande `appart` après le démarrage : sous Docker,
`docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart criteria list` ; sous
systemd, `sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml /opt/affut/app/.venv/bin/python -m appart criteria
list` (règle 4). Ci-dessous, `appart …` désigne l'une ou l'autre forme.

Pour chaque phrase, dans cet ordre :

1. **Un critère fourni existe-t-il ?** `appart criteria list` liste les critères fournis, actifs ou non. Si l'un
   correspond (« un extérieur sûr pour le chat » : `pets`), active-le (`appart criteria enable pets`, ou
   `[household.criteria] enabled` dans la graine) et ne crée rien.
2. **Sinon, une méthode sans modèle ?** Dans cet ordre de préférence :
   - une donnée de l'annonce ou de sa fiche (`--method field`), parmi la liste fermée `FIELD_PATHS` de
     `app/appart/customcrit.py` : « pas de rez-de-chaussée » = `--spec '{"path": "floor", "op": ">=", "value": 1}'` ;
     « DPE C ou mieux » = `--spec '{"path": "dpe", "op": "<=", "value": "C"}'` ; « cuisine fermée » =
     `--spec '{"path": "sheet.kitchen_layout", "op": "==", "value": "closed"}'` (les chemins `sheet.*` et `home.*`
     n'existent que pour une annonce déjà enrichie). Valeur absente : inconnu ;
   - un mot-clé (`--method keyword`) : `--spec '{"any": ["sans vis-à-vis"], "none": ["vis-à-vis proche"]}'`.
     Trouvé : oui (ou non pour `none`) ; non trouvé : inconnu, sauf `"absent": "no"`. Une annonce sans description
     n'est pas évaluée ; aucune négation comprise au-delà de la liste `none` ;
   - une distance à pied à un lieu (`--method poi`) :
     `--spec '{"category": "bakery", "max_walk_min": 10}'`. Catégories : `supermarket`, `superette`, `organic`,
     `pharmacy`, `bakery`, `restaurant`, `fast_food`, `market`, `culture`, `sport`, `pool`, `pitch`, `park`,
     `station`. C'est une estimation à vol d'oiseau, pas un trajet calculé ; une position floue donne souvent
     « inconnu ». Demande les données `context` de la région (étape 7).

   Dis à l'utilisateur ce que la méthode ne sait pas. **Pour une école**, dis que la distance n'est pas disponible
   dans cette version (aucune école dans les données ; la commande la refuse) : seule la méthode `model` peut lire ce
   que l'annonce écrit (« écoles à proximité »), pas une carte.
3. **Sinon, `--method model`**, si l'enrichissement est activé. Reformule la phrase avec l'utilisateur, à
   l'affirmative et vérifiable sur une annonce (« Le logement n'a pas de vis-à-vis proche »), 200 caractères au plus.
   Crée-le désactivé : `appart criteria add "Pas de vis-à-vis" --phrase "Le logement n'a pas de vis-à-vis proche"
   --off` (options : `--answer tri|scale`, `--polarity good|bad`, `--cut`, `--weight`, `--group`). Sans
   enrichissement, il peut être enregistré mais reste « non évalué » et ne compte pas dans les notes : dis-le.
   N'utilise pas `--photos` : refusé, « non disponible dans cette version ».
4. **Annonce le coût avant tout appel** (règle 9) et attends l'accord : `appart criteria eval --id <id> --dry-run`
   donne le nombre d'annonces à lire par le modèle et les appels du prochain passage, plafonnés à
   `[advanced.criteria] per_run_cap` (20) ; le total est d'un appel par tranche de 5 de ces annonces (600 annonces :
   120 appels, soit 6 passages horaires). `appart criteria test <id>` en fait un. Pour un critère `model` écrit dans
   la graine, annonce ce même ordre de grandeur : il sera évalué par la tâche planifiée `criteria` dès que des
   annonces seront enrichies.
5. **Montre les 5 résultats** de `appart criteria test <id>` (réponse et preuve citée pour chaque annonce) ; si les
   preuves sont à côté, corrige la phrase (`appart criteria set <id> --phrase "…"`) et réessaie, coût annoncé.
   Quand le résultat convient : `appart criteria enable <id>`. L'activation crée un job `criteria-eval` que la tâche
   `jobs` exécute dans les 5 minutes (20 appels au plus) ; la tâche planifiée `criteria` évalue ensuite le reste du
   stock, 20 appels par heure au plus.

Au plus 8 critères personnalisés actifs. Libellé, sens, coupure, poids et rubrique se changent sans aucun appel
(`appart criteria set`) ; changer la phrase, la méthode, `--spec` ou `--answer` d'un critère actif relance son
évaluation complète (pour la méthode `model` : règle 9, coût annoncé d'abord). `appart criteria remove <id>` archive un critère (son identifiant n'est jamais réutilisé). N'invente pas de clé de
configuration.

## Étape 9. Vérification finale

Coche chaque point devant l'utilisateur :

- [ ] `appart config check` : `ok`.
- [ ] Connexion par le SSO réussie ; une connexion d'un compte non invité aboutit à la page « pas invité ».
- [ ] `git status --short` ne montre ni `affut.toml`, ni fichier d'environnement, ni secret.
- [ ] Fichier des secrets en `600` ou `640`.
- [ ] Le serveur web n'écoute que sur `127.0.0.1` (`ss -ltn | grep 8767`).
- [ ] Reverse proxy en https, redirection depuis http.
- [ ] Données de région construites ; carte et trajets visibles.
- [ ] Tâches planifiées actives, collecte seulement pour les sources confirmées.
- [ ] `appart household show` : la nature (location ou achat), le budget et, en achat, le financement lus en base.
- [ ] `appart criteria status` : chaque critère personnalisé a son taux d'évaluation (« N annonces évaluées sur M »).
- [ ] Dans la page Réglages, section « Louer ou acheter » : la nature choisie et, en achat, les sources marquées
      « location seulement dans cette version » et Bien'ici « vente : non validée ».
- [ ] Parcours automatique de l'extension **non** activé par toi.

Termine par un résumé : ce qui est installé, où sont les fichiers, ce qui reste à l'utilisateur (inviter les membres,
installer l'extension : [EXTENSION.md](EXTENSION.md), sauvegardes : [INSTALL.md](INSTALL.md) §8).
