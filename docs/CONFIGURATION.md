# Configuration

La configuration d'Affût a deux niveaux :

- **Le déploiement** : le fichier `affut.toml` et des variables d'environnement. La personne qui installe les
  écrit ; ce document les décrit.
- **Le foyer** : membres, destinations, zone, budget, critères. Ils vivent dans la base `dashboard.db` et se modifient
  dans la page Réglages (le propriétaire seulement). Voir [PERSONNALISER.md](PERSONNALISER.md).

Les paramètres des algorithmes (`app/appart/defaults.toml`), le préréglage de région (`regions/<id>/region.toml`) et
les packs de pays (`packs/<id>/pack.toml`) sont fusionnés sous `affut.toml`, dans cet ordre. Le détail du modèle est
dans [ARCHITECTURE.md](ARCHITECTURE.md) §5.

## Où est lu `affut.toml`

Dans l'ordre : le chemin de `AFFUT_CONFIG`, puis `./affut.toml` (dossier courant), puis `/etc/affut/affut.toml`. Les
commandes de `app/` acceptent aussi `--config <chemin>`. Les chemins relatifs du fichier partent du dossier du
fichier.

Le fichier est validé par `app/appart/schema/affut.schema.json` : **une clé inconnue est une erreur**. Des règles
croisées sont vérifiées en plus : `public_url` en https hors `localhost`, `issuer` obligatoire avec le préréglage
`oidc`, `team_id` et `key_id` avec `apple`, `tenant` réservé à `microsoft`, `model` obligatoire avec
`backend = "api"`, table `[sources.mail]` obligatoire si la source `mail` est active, sections `[advanced.*]` connues,
graine `[household]` valide, préréglage de région et packs existants.

```sh
cd app && uv run python -m appart config check      # « ok: <fichier> », ou une ligne par erreur avec son chemin
cd app && uv run python -m appart config show       # configuration résolue en JSON, secrets masqués
```

Une installation qui a encore un ancien `app/config.toml` le voit lu avec un avertissement ;
`python -m appart migrate-config --from config.toml --out ../affut.toml` écrit l'équivalent au nouveau format.

## Référence des clés

Le tableau ci-dessous est généré depuis le schéma et les valeurs par défaut du code
(`cd app && uv run python ../scripts/config_reference.py --write`) ; un test vérifie qu'il est à jour.
`—` : pas de valeur par défaut. `<clé>` : nom choisi par vous.

<!-- début du tableau généré par scripts/config_reference.py -->

| Clé | Type | Défaut | Contraintes | Rôle |
|---|---|---|---|---|
| `schema` | entier | `1` | vaut `1` | Version du schéma du fichier. |
| **`[server]`** | table |  |  | Serveur web. |
| `server.public_url` | URL | `"http://localhost:8767/"` | http(s) | URL vue par le navigateur, préfixe compris (`https://h/affut/`). Https obligatoire hors `localhost`. Seule source des URL absolues (retour SSO, invitations, amorçage). |
| `server.host` | texte | `"127.0.0.1"` |  | Adresse d'écoute (installation sans Docker). |
| `server.port` | entier | `8767` | ≥ 1, ≤ 65535 | Port d'écoute. |
| `server.trusted_proxies` | liste | `["127.0.0.1"]` |  | Adresses des reverse proxys dont les en-têtes `X-Forwarded-*` sont crus. |
| `server.internal_url` | URL | `"http://127.0.0.1:<port>"` | http(s) | URL par laquelle les commandes de `app/` appellent le serveur. |
| **`[paths]`** | table |  |  | Chemins. Relatifs : par rapport au dossier d'`affut.toml`. |
| `paths.var_dir` | chemin | `"./var"` |  | Bases, journaux, cache, captures, photos, courrier, sauvegardes, `secret.key`, `service.token`. |
| `paths.data_dir` | chemin | `"./data"` |  | Données de référence construites pour la région. |
| `paths.routing_dir` | chemin | `"./routing/data"` |  | Graphe de routage et zones de temps de trajet. |
| `paths.db` | chemin | `<var_dir>/appart.db` |  | Base des annonces (reconstructible). |
| `paths.dashboard_db` | chemin | `<var_dir>/dashboard.db` |  | Base du foyer : membres, sessions, réglages, notes (non reconstructible). |
| `paths.captures_dir` | chemin | `<var_dir>/captures` |  | Pages envoyées par l'extension. |
| `paths.photos_dir` | chemin | `<var_dir>/photos` |  | Photos des annonces. |
| `paths.mail_dir` | chemin | `<var_dir>/mail` |  | Courriels d'alerte relevés. |
| `paths.log_dir` | chemin | `<var_dir>/log` |  | Journaux des commandes. |
| `paths.cache_dir` | chemin | `<var_dir>/cache` |  | Cache. |
| `paths.backup_dir` | chemin | `<var_dir>/backup` |  | Sauvegardes faites par les migrations. |
| `paths.capture_config` | chemin | `<var_dir>/capture_config.json` |  | Configuration de capture de l'extension. |
| `paths.lock_file` | chemin | `<var_dir>/collect.lock` |  | Verrou de `collect`. |
| `paths.criteria_dir` | chemin | `criteria/` next to `affut.toml` |  | Criteria written on the server (`<slug>/criterion.toml`), read by the scheduled tasks only. Default: `criteria/` next to `affut.toml`. |
| **`[auth]`** | table |  |  | Sessions et invitations. |
| `auth.session_days` | entier | `30` | ≥ 1, ≤ 365 | Durée maximale d'une session. |
| `auth.session_idle_days` | entier | `14` | ≥ 1, ≤ 365 | Durée maximale sans activité. |
| `auth.bootstrap_ttl_hours` | entier | `24` | ≥ 1, ≤ 720 | Validité du lien d'amorçage du propriétaire. |
| `auth.invitation_ttl_hours` | entier | `72` | ≥ 1, ≤ 720 | Validité par défaut d'une invitation. |
| **`[auth.providers]`** | table |  | noms : `^[a-z][a-z0-9_]{0,23}$`, au moins 1 entrée | Fournisseurs SSO, un par sous-table. Au moins un si la table est présente. |
| **`[auth.providers.<clé>]`** | table | — | exige `preset`, `client_id` | `<clé>` figure dans l'URL de retour `<public_url>auth/callback/<clé>`. |
| `auth.providers.<clé>.preset` | texte | — | `"google"` \| `"microsoft"` \| `"apple"` \| `"gitlab"` \| `"github"` \| `"oidc"` | Préréglage du fournisseur. |
| `auth.providers.<clé>.client_id` | texte | — |  | Identifiant client. Le secret vient de `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET`. |
| `auth.providers.<clé>.label` | texte | nom du préréglage | 40 caractères au plus | Texte du bouton de connexion. |
| `auth.providers.<clé>.issuer` | URL | selon le préréglage | http(s) | Émetteur OIDC (découverte par `<issuer>/.well-known/openid-configuration`). Obligatoire avec `oidc`. |
| `auth.providers.<clé>.scopes` | liste | `["openid", "email", "profile"]` ; GitHub : `["read:user", "user:email"]` | au moins 1 | Scopes demandés. |
| `auth.providers.<clé>.tenant` | texte | `"common"` |  | Microsoft seulement : `common`, `consumers`, `organizations` ou un identifiant de locataire. |
| `auth.providers.<clé>.base_url` | URL | `"https://gitlab.com"` | http(s) | GitLab auto-hébergé. |
| `auth.providers.<clé>.team_id` | texte | — |  | Apple seulement (obligatoire). |
| `auth.providers.<clé>.key_id` | texte | — |  | Apple seulement (obligatoire). |
| `auth.providers.<clé>.private_key_file` | chemin | — |  | Apple : fichier `.p8`. Ou `AFFUT_AUTH_<CLÉ>_PRIVATE_KEY`. |
| `auth.providers.<clé>.trust_email` | booléen | `false` |  | Tient l'adresse pour vérifiée sans `email_verified`. |
| `auth.providers.<clé>.allow_http_issuer` | booléen | `false` |  | Accepte un émetteur en http, vers `localhost` seulement. |
| **`[auth.legacy_basic]`** | table |  |  | Transition depuis une installation protégée par mot de passe nginx. |
| `auth.legacy_basic.enabled` | booléen | `false` |  | Accepte l'accès basique vérifié par le proxy, sur `api/capture` seulement. |
| **`[auth.legacy_basic.logins]`** | table |  |  | Identifiant basique vers identifiant de membre. |
| `auth.legacy_basic.logins.<clé>` | texte | — | `p1`, `p2` ou `m_…` | Identifiant de membre (`p1`, `p2` ou `m_…`). |
| **`[region]`** | table |  |  | Région de recherche. |
| `region.preset` | texte | `"idf"` | `^[a-z][a-z0-9_-]{0,31}$` | Dossier de `regions/`, ou `custom`. |
| `region.packs` | liste | `["fr"]` | éléments : `^[a-z]{2}$`, sans doublon | Packs de pays actifs (`packs/<id>/`). |
| `region.timezone` | texte | celui du préréglage |  | Fuseau horaire. |
| **`[region.custom]`** | table | — |  | Description de la région quand `preset = "custom"` (mêmes clés que `region.toml`). |
| **`[sources]`** | table |  |  | Sources d'annonces. |
| `sources.enabled` | liste | `["bienici"]` | parmi `"bienici"`, `"inli"`, `"cdchabitat"`, `"jinka"`, `"mail"`, `"captures"`, sans doublon | Sources lancées par `collect`. |
| **`[sources.jinka]`** | table | — |  | Source Jinka. Jeton : `AFFUT_JINKA_TOKEN`. |
| `sources.jinka.token_file` | chemin | — |  | Ancien fichier `KEY=valeur` du jeton (accepté, avec un avertissement). |
| `sources.jinka.api` | URL | `"https://api.jinka.fr/apiv2"` | http(s) | URL de l'API. |
| `sources.jinka.recheck_hours` | nombre | `12` | ≥ 0 | Délai avant de redemander si une annonce sortie de la liste est en ligne. |
| `sources.jinka.assumed_geo_precision_m` | nombre | `300` | ≥ 0 | Précision supposée des coordonnées. |
| **`[sources.mail]`** | table | — | exige `host` | Boîte des alertes. Identifiants : `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`. |
| `sources.mail.host` | texte | — |  | Serveur IMAP (IMAPS). |
| `sources.mail.port` | entier | `993` | ≥ 1, ≤ 65535 | Port IMAPS. |
| `sources.mail.tls_hostname` | texte | — |  | Nom attendu dans le certificat, s'il diffère de `host`. |
| `sources.mail.authserv_id` | texte | — |  | Identifiant du serveur dans `Authentication-Results` (contrôle de l'expéditeur). |
| `sources.mail.folders` | liste | `["INBOX"]` | au moins 1 | Dossiers relevés. |
| `sources.mail.sites` | liste | — | parmi `"leboncoin"`, `"seloger"`, `"pap"` | Sites dont les alertes sont lues. |
| `sources.mail.env_file` | chemin | — |  | Ancien fichier `KEY=valeur` des identifiants (accepté, avec un avertissement). |
| **`[enrich]`** | table |  |  | Complément des fiches par un modèle d'IA. |
| `enrich.enabled` | booléen | `false` |  | Faux : aucune commande n'appelle le modèle. |
| `enrich.backend` | texte | `"cli"` | `"cli"` \| `"api"` \| `"openai"` \| `"openai_compatible"` | `cli` : binaire `claude` sans interface. `api` : API Anthropic avec `ANTHROPIC_API_KEY`. `openai` (ou `openai_compatible`) : tout serveur compatible OpenAI (chat completions), y compris un serveur local Ollama, vLLM ou LM Studio. |
| `enrich.model` | texte | `"sonnet"` avec `cli` |  | Modèle. Obligatoire avec `api` et `openai` (identifiant complet). |
| `enrich.base_url` | texte | `"https://api.openai.com/v1"` |  | Adresse du serveur du backend `openai` ; la requête part vers `<base_url>/chat/completions`. |
| `enrich.api_key_env` | texte | `"OPENAI_API_KEY"` | `^[A-Z_][A-Z0-9_]*$` | Nom de la variable d'environnement qui contient la clé du backend `openai`. Sans clé, aucun en-tête `Authorization` (serveur local) ; obligatoire avec l'adresse par défaut. |
| `enrich.claude_bin` | texte | `"claude"` |  | Binaire du backend `cli`, cherché dans le `PATH`. |
| `enrich.per_run_cap` | entier | `20` | ≥ 0 | Annonces par passage. |
| `enrich.timeout_seconds` | entier | `300` | ≥ 1 | Délai d'un appel. |
| `enrich.max_photos` | entier | `6` | ≥ 0, ≤ 40 | Photos envoyées par annonce. |
| **`[routing]`** | table |  |  | Moteur de routage local. |
| `routing.enabled` | booléen | `true` |  | Faux : estimation à vol d'oiseau. |
| **`[journeys]`** | table |  |  | Trajets en transports en commun. |
| `journeys.enabled` | booléen | `true` |  | Faux : pas de trajet porte à porte. |
| **`[household]`** | table | — |  | Graine du foyer : copiée en base au premier démarrage, ignorée ensuite. |
| **`[advanced]`** | table | — | noms : `^[a-z][a-z0-9_]*$` | Surcharges des paramètres d'algorithme. |
| **`[advanced.criteria]`** | table | — |  | Critères personnalisés décrits en une phrase (`python -m appart criteria`). |
| `advanced.criteria.max_active` | entier | `8` | ≥ 0, ≤ 50 | Critères personnalisés actifs par foyer (archivés et inactifs non comptés). |
| `advanced.criteria.batch_size` | entier | `5` | ≥ 1, ≤ 20 | Annonces par appel au modèle (`1` : une annonce par appel). |
| `advanced.criteria.per_run_cap` | entier | `20` | ≥ 0 | Appels au modèle par passage de `python -m appart criteria`. |
| `advanced.criteria.timeout_seconds` | entier | `180` | ≥ 1 | Délai d'un appel. |
| `advanced.criteria.min_confidence` | nombre | `0.4` | ≥ 0, ≤ 1 | Sous ce seuil de confiance, la réponse compte comme inconnue. |
| `advanced.criteria.tests_per_day` | entier | `20` | ≥ 0 | Essais par jour depuis la page Réglages (un appel chacun). |
| `advanced.criteria.test_sample` | entier | `5` | ≥ 1, ≤ 20 | Annonces d'un essai. |
| `advanced.criteria.max_description_chars` | entier | `6000` | ≥ 100 | Caractères de description envoyés par annonce. |
| `advanced.criteria.model` | texte | `"sonnet"` |  | Modèle du backend `cli` ; avec `api`, c'est `enrich.model`. |
| `advanced.criteria.photo_per_run_cap` | entier | `10` | ≥ 0 | Model calls `photos` and `plan` per run. |
| `advanced.criteria.calls_per_day` | entier | `150` | ≥ 0 | Every model call of the household's criteria in one day. |
| `advanced.criteria.max_photos` | entier | `4` | ≥ 1, ≤ 20 | Photos per `photos` call, at most. |
| `advanced.criteria.max_model` | entier | `8` | ≥ 0, ≤ 50 | Active criteria with a question read by a model (former name `max_active`). |
| `advanced.criteria.max_total` | entier | `30` | ≥ 0, ≤ 200 | Active criteria of the household, every origin. |
| `advanced.criteria.module_seconds` | entier | `120` | ≥ 1 | Total run time of the local criterion modules per run. |
| **`[advanced.<clé>]`** | table | — |  | Section de `app/appart/defaults.toml`, de la région ou d'un pack. |

<!-- fin du tableau généré -->

### Préréglages des fournisseurs SSO

| `preset` | Valeurs fournies |
|---|---|
| `google` | issuer `https://accounts.google.com` |
| `microsoft` | issuer `https://login.microsoftonline.com/{tenant}/v2.0`, `tenant = "common"` |
| `apple` | issuer `https://appleid.apple.com`, réponse en `form_post` ; exige `team_id`, `key_id` |
| `gitlab` | issuer = `base_url` (`https://gitlab.com` par défaut) |
| `github` | pas d'OIDC : API GitHub, scopes `read:user`, `user:email` |
| `oidc` | rien : `issuer` obligatoire |

Pas à pas chez chaque fournisseur : [SSO.md](SSO.md).

### La graine `[household]`

Facultative. Copiée dans `dashboard.db` au **premier** démarrage, puis ignorée : la page Réglages fait foi. Même forme
que les réglages du foyer (`app/appart/schema/household.schema.json`, [ARCHITECTURE.md](ARCHITECTURE.md) §5.3), plus
une liste `[[household.destinations]]` et une liste `[[household.custom_criteria]]` (critères personnalisés,
[PERSONNALISER.md](PERSONNALISER.md)). Exemple commenté à la fin de [`affut.example.toml`](../affut.example.toml).

### `[advanced.<section>]`

Surcharge une section des paramètres d'algorithme, clé par clé. Les sections admises sont celles de
`app/appart/defaults.toml` (`dedup`, `http`, `collect`, `removal`, `routing`, `transit`, `journeys`, `context`…), de
la région et des packs actifs. Exemple : `[advanced.http] delay_seconds = 3` espace davantage les requêtes vers un
même site. À réserver aux cas où vous savez ce que la clé change.

## Variables d'environnement

Ordre de priorité : variable, puis `affut.toml`, puis défaut. Les secrets ne se mettent **que** dans l'environnement
(fichier `deploy/affut.env` avec Docker, `/etc/affut/affut.env` avec systemd, mode 0600 ou 0640).

| Variable | Rôle | Ancien nom accepté (avec avertissement) |
|---|---|---|
| `AFFUT_CONFIG` | Chemin de `affut.toml`. | |
| `AFFUT_SECRET_KEY` | Clé de signature des cookies, 32 octets au moins. Absente : `<var_dir>/secret.key` créé au premier démarrage (0600). | |
| `AFFUT_SERVICE_TOKEN` | Jeton des tâches planifiées (`afs_…`). Absent : `<var_dir>/service.token` (0600), créé par le serveur et lu par les commandes. | |
| `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET` | Secret client du fournisseur `<clé>`. | |
| `AFFUT_AUTH_<CLÉ>_PRIVATE_KEY` | Clé privée Apple (contenu PEM), à la place de `private_key_file`. | |
| `AFFUT_LEGACY_PROXY_SECRET` | Secret partagé avec nginx pour le mode de transition `[auth.legacy_basic]`. | |
| `AFFUT_JINKA_TOKEN` | Jeton du compte Jinka. | `JINKA_TOKEN` dans le fichier `token_file` |
| `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD` | Boîte des alertes. | `IMAP_USER`, `IMAP_PASSWORD` dans `env_file` |
| `ANTHROPIC_API_KEY` | Enrichissement avec `backend = "api"`. | |
| `AFFUT_DB` | `paths.db` | `APPART_DB` |
| `AFFUT_DASHBOARD_DB` | `paths.dashboard_db` | `APPART_DASHBOARD_DB` |
| `AFFUT_DATA_DIR` | `paths.data_dir` (fichiers de référence de la région : `stations.json`, `lines.geojson`, `rent_caps.json` local…) | `APPART_DATA_DIR` |
| `AFFUT_ROUTING_DIR` | `paths.routing_dir` | `APPART_GEO_DIR` |
| `AFFUT_CAPTURES_DIR` | `paths.captures_dir` | `APPART_CAPTURES_DIR` |
| `AFFUT_CAPTURE_CONFIG` | `paths.capture_config` | `APPART_CAPTURE_CONFIG` |
| `APPART_DEDUP_FORCE` | Tests seulement. | |

Propres au déploiement Docker (`deploy/compose.yaml`, `deploy/entrypoint.sh`, `deploy/scheduler.py`) :

| Variable | Rôle |
|---|---|
| `AFFUT_SCHEDULE` | Planning du service `scheduler` : `commande=intervalle` séparés par des espaces (`s`, `m`, `h`, `d`). Défaut : `jobs=5m collect=3h enrich=1h duel-reasons=6h answer-notes=6h criteria=1h`. |
| `AFFUT_SCHEDULE_TIME_LIMIT` | Durée maximale d'une commande planifiée, en secondes (défaut 21600). |
| `AFFUT_LISTEN_HOST` | Adresse d'écoute dans le conteneur (défaut `0.0.0.0`). |
| `AFFUT_WITH_ROUTING` | `1` au moment du build : inclut le moteur de routage dans l'image. |
