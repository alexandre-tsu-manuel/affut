# Affût : architecture de la version auto-hébergée (v1)

Ce document fixe les contrats entre les lots de travail qui transforment l'outil personnel en application
auto-hébergeable. Il fait foi : un lot qui a besoin de s'en écarter modifie d'abord ce document, puis le code.

Les chemins sont relatifs à la racine du dépôt (`app/`, `web/`, `extension/`, `routing/`, `data/build/`). Les noms
internes des paquets Python (`appart`, `dash`) ne changent pas en v1.

Sommaire : 1. Vue d'ensemble · 2. Modèle de données · 3. Authentification · 4. API membres et foyer ·
5. Configuration · 6. Destinations · 7. Critères · 8. Lots · 9. Sécurité · 10. Hors périmètre · Questions ouvertes.

---

## 1. Vue d'ensemble

Une installation d'Affût sert **un foyer** de 1 à N membres. Elle se compose de trois programmes et de deux bases
SQLite :

| Élément | Rôle | État |
|---|---|---|
| `app/` (paquet `appart`) | Collecte, dédoublonnage, features, enrichissement. Lancé par cron ou minuterie, jamais par le web. | `var/appart.db` : annonces et données calculées, reconstructible. |
| `web/` (paquet `dash`) | Serveur FastAPI (un seul processus) et page JS. Authentifie, sert les annonces, stocke tout ce que les personnes saisissent. | `var/dashboard.db` : membres, sessions, réglages du foyer, formules, statuts, notes, captures. Non reconstructible. |
| `extension/` | Extension Chrome MV3 : copie vers le serveur les pages que le membre consulte. | `chrome.storage.local` : URL du serveur, jeton d'API. |

Règles d'ensemble :

- **Deux niveaux de configuration.** Le *déploiement* (chemins, URL publique, fournisseurs SSO, sources, modèle) vit
  dans un fichier `affut.toml` et des variables d'environnement, lus par `app/` et `web/`. Le *foyer* (membres,
  destinations, zone, budget, critères) vit dans `dashboard.db` et se modifie dans la page Réglages.
- **L'identité vient du serveur.** Une session (cookie) ou un jeton d'API désigne un membre. Aucune route ne lit plus
  l'auteur dans le corps de la requête.
- **Le web ne lance aucun calcul lourd.** Un changement de réglage qui demande un recalcul écrit une ligne dans la table
  `jobs` ; la commande `python -m appart jobs` (cron) l'exécute.
- **Le score reste calculé dans la page**, une formule par membre, sans moyenne. Le serveur fournit les données, les
  seuils par défaut et la liste des critères actifs.
- **Les identifiants existants ne changent pas** : clés d'annonce `source:source_id`, membres `p1` / `p2`, chemins
  `api/capture/*`, liens courts `a/{code}`, URL relatives sous un préfixe.

### Glossaire

| Terme | Sens dans ce document |
|---|---|
| Foyer | Le groupe de personnes qui cherche un logement ensemble. Un seul par installation. |
| Membre | Une personne du foyer. Identifiant stable (`p1`, `p2`, ou `m_` suivi de 10 caractères). |
| Rôle | `owner` (propriétaire), `member` (membre), `viewer` (visiteur, lecture seule). |
| Identité | Un compte chez un fournisseur SSO, rattaché à un membre : couple (fournisseur, `sub`). |
| Acteur | Ce qui fait une requête : un membre (session ou jeton), le service (crons), ou l'accès basique de transition. |
| Destination | Un lieu où le foyer se rend régulièrement, avec un mode de transport. Remplace le lieu de travail et Châtelet. |
| Destination principale | Pour un mode donné, la première destination active dans l'ordre d'affichage. |
| Critère | Une composante du score ou un filtre, déclarée dans le registre (§7). |
| Préréglage de région | Fichiers qui décrivent une zone : départements, extrait OSM, sources GTFS, pôles. Fourni : `idf`. |
| Pack | Ensemble optionnel de données et de règles propres à un pays. Fourni : `fr` (DPE, plafonds de loyer, dispositifs). |
| Graine | Section `[household]` de `affut.toml`, copiée en base au premier démarrage, ignorée ensuite. |

---

## 2. Modèle de données

### 2.1 Nouvelles tables de `dashboard.db`

Tout le DDL ci-dessous vit dans un nouveau module `web/dash/schema.py` (lot S), appelé par `userdb.connect`. Les dates
sont en UTC, format `YYYY-MM-DDTHH:MM:SSZ`, comme dans les tables existantes.

Il n'y a **pas de table `users`** : avec un seul foyer, une personne est un membre. La table `identities` porte les
comptes SSO, à raison de un ou plusieurs par membre.

```sql
CREATE TABLE IF NOT EXISTS members (
    id           TEXT PRIMARY KEY,   -- 'p1' | 'p2' (installation migrée) | 'm_' + 10 car. de userdb.CODE_ALPHABET
    display_name TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    color        INTEGER NOT NULL,   -- rang 0..7 dans la palette des membres (p1 = 0, p2 = 1)
    email        TEXT,               -- dernière adresse vue à la connexion ; affichage seulement, jamais une clé
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    disabled_at  TEXT                -- NULL = actif. Un membre n'est jamais supprimé : ses écrits gardent leur auteur
);

CREATE TABLE IF NOT EXISTS identities (
    provider      TEXT NOT NULL,     -- clé de [auth.providers.<clé>] dans affut.toml
    subject       TEXT NOT NULL,     -- claim `sub` (GitHub : id numérique du compte, en texte)
    issuer        TEXT NOT NULL,     -- claim `iss` vu au rattachement ; une connexion avec un autre `iss` est refusée
    member_id     TEXT NOT NULL REFERENCES members(id),
    email         TEXT,
    email_verified INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_login_at TEXT,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS identities_member ON identities(member_id);

CREATE TABLE IF NOT EXISTS invitations (
    id          TEXT PRIMARY KEY,    -- 'inv_' + 8 car. ; public (liste, révocation)
    token_hash  TEXT NOT NULL UNIQUE,-- sha256 hexadécimal du jeton ; le jeton lui-même n'est jamais stocké
    role        TEXT NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    email       TEXT,                -- restriction optionnelle, en minuscules
    member_id   TEXT REFERENCES members(id),  -- non NULL : rattache l'identité à ce membre existant au lieu d'en créer un
    created_by  TEXT NOT NULL,       -- id de membre, ou 'bootstrap'
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    used_by     TEXT,                -- membre créé ou rattaché
    revoked_at  TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id_hash      TEXT PRIMARY KEY,   -- sha256 hexadécimal de l'identifiant de session
    public_id    TEXT NOT NULL UNIQUE, -- 'ses_' + 8 car. ; pour lister et révoquer
    member_id    TEXT NOT NULL REFERENCES members(id),
    provider     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,      -- réécrit au plus une fois toutes les 5 minutes
    expires_at   TEXT NOT NULL,      -- limite absolue
    user_agent   TEXT
);
CREATE INDEX IF NOT EXISTS sessions_member ON sessions(member_id);

CREATE TABLE IF NOT EXISTS api_tokens (
    id           TEXT PRIMARY KEY,   -- 'tok_' + 8 car. ; public
    token_hash   TEXT NOT NULL UNIQUE,
    prefix       TEXT NOT NULL,      -- 12 premiers caractères du jeton, pour le reconnaître dans la liste
    member_id    TEXT NOT NULL REFERENCES members(id),
    label        TEXT NOT NULL,
    scopes       TEXT NOT NULL,      -- JSON : ["capture"]
    created_at   TEXT NOT NULL,
    last_used_at TEXT,               -- réécrit au plus une fois par minute
    expires_at   TEXT,
    revoked_at   TEXT
);
CREATE INDEX IF NOT EXISTS api_tokens_member ON api_tokens(member_id);

CREATE TABLE IF NOT EXISTS household_settings (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    data       TEXT NOT NULL,        -- JSON, schéma du §5.3
    revision   INTEGER NOT NULL,     -- +1 à chaque écriture (réglages OU destinations) ; sert d'ETag
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL         -- id de membre, 'seed' ou 'migration'
);

CREATE TABLE IF NOT EXISTS destinations (
    id            TEXT PRIMARY KEY,  -- 'drive' | 'paris' (installation migrée) | 'd_' + 8 car. ; jamais réutilisé
    label         TEXT NOT NULL,
    lat           REAL NOT NULL,
    lon           REAL NOT NULL,
    address       TEXT,              -- texte libre, affichage seulement
    mode          TEXT NOT NULL CHECK (mode IN ('drive', 'transit', 'bike')),
    members       TEXT NOT NULL DEFAULT '[]',  -- JSON : ids des membres qui font ce trajet ; [] = tout le foyer
    max_minutes   INTEGER,           -- temps maximal ; NULL = pas de limite
    role          TEXT NOT NULL CHECK (role IN ('score', 'cut', 'info')),
    transit_stops TEXT,              -- JSON, mode transit : ids GTFS des arrêts d'arrivée ; NULL = arrêts ferrés à moins de 400 m
    position      INTEGER NOT NULL,
    geo_rev       INTEGER NOT NULL DEFAULT 1,  -- +1 quand lat, lon, mode ou transit_stops changent
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    archived_at   TEXT               -- suppression = archivage
);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,      -- dest-features | transit-profile | scope-build | region-build
    payload      TEXT NOT NULL,      -- JSON
    dedup_key    TEXT NOT NULL,      -- kind + cible
    state        TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'done', 'failed')),
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    error        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_pending ON jobs(dedup_key) WHERE state = 'pending';
```

Identifiants :

- Membre : `^(p[12]|m_[a-hjkmnp-z2-9]{10})$`. Noms réservés, jamais attribués à un membre : `claude`, `service`,
  `cli`, `bootstrap`, `seed`, `migration`, `unknown`.
- Destination : `^(drive|paris|d_[a-hjkmnp-z2-9]{8})$`. L'identifiant d'une destination est aussi sa clé dans les
  formules (§6.4), d'où les deux noms hérités `drive` et `paris`.
- Tous les identifiants aléatoires sont tirés avec `secrets`.

### 2.2 Tables existantes de `dashboard.db`

Aucune colonne n'est renommée ni supprimée. La colonne `profile` garde son nom partout ; sa valeur est un identifiant
de membre.

| Table | Changement |
|---|---|
| `profiles` | Gelée. Copiée une fois vers `members`, plus jamais lue ni écrite par le nouveau code. Conservée pour un retour arrière. |
| `formulas`, `favourites`, `answers`, `duels`, `answer_notes` | Aucun changement de schéma. `profile` = membre propriétaire de la ligne. |
| `status_history`, `notes`, `contact_ratings` | Aucun changement de schéma. `profile` = membre auteur, `NULL` = auteur inconnu (lignes anciennes). |
| `listing_state`, `short_codes`, `meta` | Inchangées. |
| `settings` (clé `scoring`) | Inchangée et conservée. Sert encore de point de départ aux formules de `p1` / `p2`. Un nouveau membre ne la copie pas. |
| `captures` | Colonnes ajoutées : `member_id TEXT`, `token_id TEXT`. `profile` et `login` restent. |
| `capture_walks`, `capture_gone`, `capture_walk_start` | Colonne ajoutée : `member_id TEXT`. `login` reste (rempli seulement en mode de transition). |

Les colonnes ajoutées passent par la liste `capture.MIGRATIONS` existante (ajout seul, idempotent).

Le code remplace la constante `userdb.PROFILES` par deux fonctions :

```python
def member_ids(path: Path, scoring: bool = False) -> tuple[str, ...]   # actifs ; scoring=True : sans les visiteurs
def get_members(path: Path) -> list[dict]                              # lignes complètes, triées par created_at, id
```

`get_formulas`, `get_answers` et `stored_formulas` itèrent sur `member_ids(path, scoring=True)`.

### 2.3 `appart.db`

```sql
CREATE TABLE IF NOT EXISTS features_dest (
    listing_id     INTEGER NOT NULL REFERENCES listings(id),
    destination_id TEXT NOT NULL,
    geo_rev        INTEGER NOT NULL,   -- destinations.geo_rev au moment du calcul
    mode           TEXT NOT NULL,
    computed_at    TEXT NOT NULL,
    data           TEXT NOT NULL,      -- JSON, forme du §6.2
    PRIMARY KEY (listing_id, destination_id)
);
CREATE INDEX IF NOT EXISTS features_dest_dest ON features_dest(destination_id);

CREATE TABLE IF NOT EXISTS journey_cache2 (
    destination_id TEXT NOT NULL,
    loc_key        TEXT NOT NULL,      -- comme journey_cache.loc_key
    version        TEXT NOT NULL,      -- horaires + paramètres + geo_rev de la destination
    computed_at    TEXT NOT NULL,
    data           TEXT NOT NULL,
    PRIMARY KEY (destination_id, loc_key)
);
```

- `journey_cache` est copiée une fois vers `journey_cache2` avec `destination_id = 'paris'`, puis n'est plus lue.
- `dup_decisions.decided_by` : pas de changement de schéma. Valeurs : identifiant de membre, `claude` ou `cli`.
- `features.data` garde ses clés `workplace` et `door_to_door` (§6.5).

### 2.4 Migration de l'installation actuelle

Chaque étape est gardée par un drapeau dans `meta`, sur le modèle de `profiles_v1`. Une étape rejouée ne fait rien.

| Drapeau | Base | Étape |
|---|---|---|
| `backup_v1` | dashboard | Avant toute autre étape : copie de `dashboard.db` vers `<var>/backup/dashboard-<date>.db` par l'API de sauvegarde SQLite. Si la copie échoue, la migration s'arrête. |
| `members_v1` | dashboard | `INSERT OR IGNORE INTO members` depuis `profiles` : même `id`, `display_name = COALESCE(name, id)`, `role = 'member'`, `color` 0 pour `p1` et 1 pour `p2`. Base sans `profiles` (installation neuve) : rien. |
| `household_v1` | dashboard | Si `household_settings` est vide : écrit la graine `[household]` de `affut.toml` (réglages et destinations), `updated_by = 'seed'`. Sans graine : les valeurs par défaut du §5.3, aucune destination, `setup.done = false`. |
| `capture_members_v1` | dashboard | `UPDATE captures SET member_id = profile WHERE member_id IS NULL AND profile IN (SELECT id FROM members)`. Pour `capture_walks`, `capture_gone`, `capture_walk_start` : `member_id` déduit de `login` par la table `[auth.legacy_basic.logins]`, sinon `NULL`. |
| `features_dest_v1` | appart | Pour chaque annonce : `features.data.workplace` devient la ligne `features_dest` de `drive`, `features.data.door_to_door` celle de `paris`, `geo_rev = 1`. |
| `journey_cache_v2` | appart | Copie de `journey_cache` vers `journey_cache2`. |

La graine de l'installation actuelle est produite par `python -m appart migrate-config --from app/config.toml`
(lot S), qui lit l'ancien `config.toml` et `data/workplace.json` et écrit un `affut.toml` complet. Elle contient :

- la destination `drive` : point de `workplace.json`, `mode = "drive"`, `members = ["p1"]`, `max_minutes = 45`,
  `role = "score"`, libellé du champ `commune` ;
- la destination `paris` : `mode = "transit"`, `transit_stops = ["IDFM:474151", "IDFM:71264"]`, `label = "Châtelet"`,
  `members = []`, `role = "score"`, point = barycentre de ces arrêts ;
- les seuils actuels par usage (§5.3), tous les critères optionnels actifs, le centre de carte et les deux lignes
  mises en avant.

Avec cette graine, les formules stockées de `p1` et `p2` restent valides sans réécriture : leurs clés `drive` et
`paris` sont les identifiants des deux destinations.

**État du navigateur.** Les clés `appart.visit.<id>`, `appart.view.<id>`, `appart.compare.<id>` restent valables telles
quelles pour `p1` et `p2` (préfixe `appart.` inchangé en v1). `appart.profile` n'est plus lue : le membre courant vient
de `GET api/me`. Au premier chargement authentifié, la page supprime `appart.profile` et `appart.switchNote`. Les
valeurs stockées dans une vue sont converties à la lecture par `sanitizeView` : filtre de favoris `other` devient
`member:<id>` s'il y a exactement deux membres qui notent, sinon `any` ; `both` devient `all`.

**Ordre de bascule sur l'installation actuelle** (à dérouler par le propriétaire, chaque étape est réversible) :

1. Répétition sur une copie des deux bases : lancer deux fois les migrations, vérifier les comptes de lignes et les
   scores (test `test_migration_real_copy`, §8).
2. Écrire `affut.toml` avec un fournisseur SSO, `public_url = "https://<hôte>/appart/"` et
   `[auth.legacy_basic] enabled = true`, `logins = { alice = "p1", bruno = "p2" }` (les identifiants basiques réels du fichier htpasswd).
3. Définir `AFFUT_SERVICE_TOKEN` dans l'environnement du serveur et des crons, puis déployer le nouveau code.
4. nginx : retirer `auth_basic` de `location /appart/`, le garder sur `location /appart/api/capture` avec l'en-tête
   secret du §3.7.
5. Ouvrir le lien d'amorçage des journaux, se connecter, choisir « Je suis Bruno (p2) » : `p2` devient propriétaire.
6. Inviter l'autre personne avec une invitation rattachée à `p1`.
7. Chaque personne crée un jeton d'API et installe l'extension 0.6.0.
8. Quand la page Réglages n'affiche plus d'accès basique récent : `enabled = false`, retirer le bloc nginx.

---

## 3. Contrat d'authentification

Module `web/dash/auth.py` (lot A). Dépendances ajoutées à `web/pyproject.toml` : `authlib` (découverte OIDC,
validation des jetons, JWT du secret Apple) et `httpx` (appels sortants). Signature des cookies : `hmac` de la
bibliothèque standard.

### 3.1 Routes

Toutes sont relatives au préfixe. Aucune n'exige de session, sauf mention.

| Méthode et chemin | Effet |
|---|---|
| `GET auth/login` | Page de connexion : un bouton par fournisseur configuré. Paramètre `next` optionnel. |
| `GET auth/providers` | `{"providers": [{"id": "google", "label": "Google"}], "bootstrap_pending": false}`. |
| `GET auth/login/{provider}` | Crée `state`, `nonce` et le vérificateur PKCE, pose le cookie transitoire, redirige (302) vers le fournisseur. Paramètre `next`. |
| `GET auth/callback/{provider}` | Retour du fournisseur. Valide, ouvre la session, redirige vers `next`. |
| `POST auth/callback/{provider}` | Même traitement pour les fournisseurs en `response_mode=form_post` (Apple). Exempté du contrôle d'origine ; protégé par `state`. |
| `POST auth/logout` | Session requise. Supprime la ligne `sessions`, efface le cookie. Réponse 204. Avec `?all=1` : toutes les sessions du membre. |
| `GET auth/invite` | Page statique. Son script lit le jeton dans le fragment (`#t=…`) et appelle la route suivante. |
| `POST auth/invite/accept` | Corps `{"token": "afi_…", "member_id": "p2"}` (`member_id` seulement pour l'amorçage). Vérifie le jeton sans le consommer, le range dans le cookie transitoire. Réponse : `{"ok": true, "role": "member", "email_restricted": false, "claimable": [], "providers": [...]}`. |
| `GET auth/bootstrap` | Même page que `auth/invite`, avec le choix « Qui êtes-vous ? » quand `claimable` n'est pas vide. |
| `GET healthz` | `{"ok": true}`, sans authentification (politique `public`), et rien d'autre : ni version, ni chemin, ni état de la configuration. Pour Docker (`healthcheck` de `deploy/compose.yaml`) et la supervision. |

L'URL de retour à déclarer chez le fournisseur est `<public_url>auth/callback/<clé du fournisseur>`.

Déroulé du retour (`auth/callback`), dans cet ordre :

1. Le cookie transitoire existe, sa signature est valide, il n'a pas expiré, son `provider` est celui du chemin.
2. Le paramètre `state` est égal à celui du cookie (comparaison à temps constant). Le cookie est effacé.
3. Échange du code avec le vérificateur PKCE. OIDC : validation de l'`id_token` (signature, `iss`, `aud`, `exp`,
   `nonce`). GitHub : appel de `/user` puis de `/user/emails`.
4. Recherche de l'identité `(provider, sub)`.
   - Trouvée, membre actif, même `issuer` : connexion.
   - Absente, invitation valide dans le cookie : consommation atomique
     (`UPDATE invitations SET used_at = ?, used_by = ? WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL
     AND expires_at > ?`, une ligne modifiée exigée), puis création du membre ou rattachement à `invitations.member_id`,
     puis création de l'identité. Le tout dans une seule transaction.
   - Sinon : page 403 « Ce compte n'est pas invité dans ce foyer ». Aucun compte n'est créé sans invitation.
5. Création de la session, pose du cookie, redirection 303 vers `next` validé (§9.1), par défaut `./`.

Une invitation restreinte à une adresse exige que le fournisseur donne cette adresse **et** la déclare vérifiée :

| Fournisseur | Adresse tenue pour vérifiée quand |
|---|---|
| Google, GitLab, OIDC générique | claim `email_verified` vrai (booléen `true` ou chaîne `"true"`, casse ignorée ; toute autre valeur : non vérifiée). Option `trust_email = true` pour un fournisseur auto-hébergé qui ne l'émet pas. |
| Microsoft | claim `xms_edov` vrai, ou compte personnel (`tid` = `9188040d-6c67-4c5b-b112-36a304b66dad`). Sinon non vérifiée. |
| Apple | claim `email_verified` vrai (booléen ou chaîne `"true"`, comme ci-dessus). |
| GitHub | entrée `primary` et `verified` de `/user/emails`. |

### 3.2 Amorçage

Au démarrage, si aucun membre actif de rôle `owner` n'a d'identité et qu'aucune invitation d'amorçage non expirée
n'existe, le serveur crée une invitation (`role = 'owner'`, `created_by = 'bootstrap'`, durée
`auth.bootstrap_ttl_hours`) et écrit une fois dans le journal :

```
Affût : aucun propriétaire. Ouvrez <public_url>auth/bootstrap#t=afi_… (valable 24 h, usage unique)
```

La commande `python -m dash.auth bootstrap-token` révoque les invitations d'amorçage en cours et en imprime une
nouvelle. C'est aussi la procédure de secours quand le propriétaire a perdu son accès.

`claimable` liste les membres actifs sans identité (`p1`, `p2` après migration). Le premier connecté choisit l'un
d'eux, ou « nouveau membre » ; le membre choisi reçoit le rôle `owner`.

### 3.3 Cookies

| | Session | Transitoire |
|---|---|---|
| Nom | `affut_session` (`__Secure-affut_session` quand `public_url` est en https) | `affut_oidc` |
| Valeur | `v1.<sid>.<mac>` : `sid` = 32 octets aléatoires en base64url, `mac` = HMAC-SHA256(clé, `"session|" + sid`) | `v1.<json en base64url>.<mac>` |
| Contenu | rien d'autre : le membre et son rôle sont lus en base à chaque requête | `{p, s, n, v, x, i, m, t}` : fournisseur, state, nonce, vérificateur PKCE, next, hash d'invitation, membre réclamé, expiration |
| `Path` | chemin de `public_url` (`/appart/`) | `<chemin>auth/` |
| Attributs | `HttpOnly`, `Secure` si https, `SameSite=Lax` | `HttpOnly`, `Secure` si https, `SameSite=Lax` ; `SameSite=None` pour un fournisseur en `form_post` |
| Durée | `auth.session_days` (30) ; inactivité : `auth.session_idle_days` (14) | 10 minutes |

La clé de signature vient de `AFFUT_SECRET_KEY` (32 octets au moins). Sans cette variable, le serveur crée
`<var>/secret.key` (mode 0600) au premier démarrage et le relit ensuite. Si ce fichier, ou `<var>/service.token`
(§3.7), est lisible par d'autres que son propriétaire (mode plus large que 0600), le démarrage écrit un avertissement
qui donne la commande `chmod 600` ; il ne refuse pas de démarrer (`Deploy.loose_secret_files`).

### 3.4 Dépendances FastAPI

Toute route déclare l'une de ces dépendances. Aucune route ne lit le cookie ou l'en-tête elle-même.

```python
ROLE_RANK = {"viewer": 0, "member": 1, "owner": 2}

@dataclass(frozen=True)
class Actor:
    kind: str                 # "member" | "service" | "legacy"
    via: str                  # "session" | "token" | "service" | "basic"
    member_id: str | None     # None pour le service, et pour un accès basique sans correspondance
    role: str | None          # rôle du membre ; None pour le service
    scopes: frozenset[str]    # jeton : ses scopes ; session : {"*"} ; service : {"service"} ; basique : {"capture"}
    token_id: str | None
    login: str | None         # identifiant basique, mode de transition seulement

def current_actor(request: Request) -> Actor        # 401 si rien de valide
def current_member(request: Request) -> Actor       # 401 ; 403 si l'acteur n'est pas un membre actif
def optional_actor(request: Request) -> Actor | None
def require_role(role: str)                         # require_role("member") accepte member et owner
def require_scope(scope: str)                       # "capture" | "service" ; une session a tous les scopes de son rôle
def require_self_or_owner(member_id: str, actor: Actor) -> None   # 403 sinon
```

Usage :

```python
@app.put("/api/favourite")
def put_favourite(f: FavIn, me: Actor = Depends(require_role("member"))):
    return userdb.set_favourite(path, me.member_id, f.source, f.source_id, f.on)
```

Ordre de résolution de `current_actor` : en-tête `Authorization: Bearer`, puis cookie de session, puis accès basique
de transition. Une requête qui porte un jeton invalide reçoit 401 même si elle porte aussi un cookie valide.

Réponses d'erreur, toujours en JSON pour `api/*` :

| Cas | Code | Corps |
|---|---|---|
| Pas d'acteur | 401 | `{"detail": "auth_required", "login": "auth/login"}` |
| Rôle ou scope insuffisant | 403 | `{"detail": "forbidden", "need": "owner"}` |
| Origine refusée (§3.6) | 403 | `{"detail": "bad_origin"}` |
| `profile` du corps différent du membre courant | 403 | `{"detail": "profile_mismatch"}` |

**Le champ `profile` des corps de requête.** Il reste accepté par les modèles (une page ou une extension ancienne ne
doit pas recevoir 422) mais n'est plus une source d'identité. Session ou jeton : ignoré s'il est absent ou égal au
membre courant, 403 s'il diffère. Accès basique de transition : voir §3.7. Dans les **réponses**, la clé `profile`
garde son nom et contient un identifiant de membre.

**Politique par route.** `auth.py` exporte `POLICY: dict[tuple[str, str], str]` (méthode, chemin) vers une politique.
Le test `test_every_route_has_policy` échoue si une route de l'application n'y figure pas.

| Politique | Qui passe | Routes |
|---|---|---|
| `public` | tout le monde | `auth/*`, `healthz`, `static/*`, `GET /`, `GET marque/`, `GET ext`, `GET ext/` |
| `viewer` | tout membre | Tous les `GET api/*` non listés ailleurs : `listings`, `listing`, `search`, `market`, `reference`, `bus-lines`, `geo/{kind}`, `state`, `status-history`, `contact`, `formula`, `answers`, `answer-notes`, `duels`, `profiles`, `me`, `household`, `household/members`, `dups/*`, `capture/photo/…` ; `GET a/{code}` |
| `member` | `member`, `owner` | `PUT api/state`, `PUT api/favourite`, `PUT api/contact/rating`, `POST api/notes`, `POST api/dups/decisions`, `POST api/dups/separate`, `PUT` et `DELETE api/dups/decisions/{id}` |
| `self` | `member`, `owner`, sur ses propres lignes | `PUT api/formula`, `PUT api/answers`, `POST api/duels`, `PUT api/duels/{id}/reason`, `DELETE api/duels/{id}`, `POST api/answer-notes`, `PUT api/answer-notes/{id}/decisions`, `DELETE api/answer-notes/{id}`, `api/me/tokens*` |
| `author` | l'auteur de la ligne, ou `owner` | `DELETE api/notes/{id}`, `PUT api/profiles/{id}` (renommage) |
| `owner` | `owner` | `PUT api/settings`, `api/household/settings`, `api/household/destinations*`, `api/household/invitations*`, `PATCH api/household/members/{id}`, `api/household/tokens*`, `api/household/jobs` |
| `service` | jeton de service, ou `owner` | `GET api/duel-reasons`, `PUT api/duels/{id}/mapping`, `PUT api/answer-notes/{id}/result` |
| `capture` | session `member` ou plus, jeton de scope `capture`, accès basique | `POST api/capture`, `capture/event`, `capture/walk`, `capture/walk-start`, `capture/gone`, `capture/photos/known`, `capture/photo` |
| `capture-read` | toute session, jeton de scope `capture`, accès basique | `GET api/capture/status`, `capture/todo`, `capture/walks`, `capture/config` |

Le jeton de service passe aussi la politique `viewer` de `GET api/answer-notes` (la commande `answer-notes` et la page
lisent la même route). `PUT api/formula?profile=X` : `X` absent ou égal au membre courant, sinon 403. `GET /` sert
toujours `index.html` ; c'est le script de la page qui, sur un 401 de `api/me`, redirige vers
`auth/login?next=<fragment courant>`.

### 3.5 Préfixe d'URL

- Le serveur reste monté à la racine ; le reverse proxy retire le préfixe. Toutes les URL émises par la page et toutes
  les redirections internes restent relatives.
- Les URL absolues (URL de retour OIDC, liens d'invitation, lien d'amorçage) sont construites **uniquement** à partir
  de `server.public_url`. Ni `Host`, ni `X-Forwarded-*`, ni `X-Forwarded-Prefix` n'entrent dans une URL.
- L'adresse du client ne sert qu'aux journaux et à la limitation de débit. Elle est calculée par le serveur lui-même
  (`auth.client_addr`) : `X-Forwarded-For` n'est lu que si la connexion vient d'une adresse ou d'un réseau de
  `server.trusted_proxies`, en remontant la liste depuis la droite jusqu'au premier saut qui n'est pas un proxy de
  confiance ; une valeur mal formée arrête la lecture (l'adresse du proxy est gardée). Un client direct qui forge
  l'en-tête garde son adresse de connexion. Les lanceurs (`deploy/entrypoint.sh`, `deploy/systemd/affut-web.service`)
  démarrent uvicorn avec `--no-proxy-headers` pour que cette lecture soit la seule.
- Le test `web/tests/prefixed.py` existant est étendu : connexion complète sous `/appart/` avec un faux fournisseur.

### 3.6 Requêtes modifiantes

Un middleware (`auth.OriginGuard`) s'applique aux méthodes `POST`, `PUT`, `PATCH`, `DELETE` :

- authentifiées par `Authorization: Bearer` : pas de contrôle (aucun identifiant ambiant) ;
- sinon : l'en-tête `Origin` doit être présent et égal à l'origine de `public_url`. Si `Sec-Fetch-Site` est présent, il
  doit valoir `same-origin`. Sans `Origin`, repli sur `Referer` (même origine et chemin sous le préfixe). Sinon 403 ;
- exemptions : `POST auth/callback/{provider}` seulement.

Aucune route `GET` ne modifie d'état visible (les copies de formule faites à la lecture sont idempotentes).

### 3.7 Jetons d'API, service, transition

**Jeton de membre** (extension).

- Format : `afm_` suivi de 43 caractères base64url (32 octets aléatoires). En-tête :
  `Authorization: Bearer afm_…`. Jamais dans une URL.
- Stockage : `sha256` du jeton complet. Le jeton est affiché une seule fois, à la création.
- Scope unique en v1 : `capture`. Il ouvre les routes de politique `capture`, plus `GET api/me` et
  `GET api/household/members`. Rien d'autre.
- L'acteur est le membre du jeton. Le champ `profile` d'une capture est ignoré ; `captures.member_id` et
  `captures.token_id` sont remplis par le serveur, et `captures.profile` reçoit le même identifiant de membre.
- Un jeton d'un membre désactivé ou passé visiteur est refusé.

**Jeton de service** (tâches planifiées).

- Valeur lue dans `AFFUT_SERVICE_TOKEN`. Sans cette variable, le serveur crée `<var>/service.token` (mode 0600) et les
  commandes de `app/` le lisent au même endroit. Accès par `deploy.get().service_token()`.
- Format : `afs_` suivi de 43 caractères. Comparaison par `hmac.compare_digest`. Pas de ligne en base.
- Acteur `kind = "service"`, scope `service`. `duelreasons.Dashboard` et `answernotes.Dashboard` envoient l'en-tête
  et appellent `deploy.get().internal_url` (par défaut `http://127.0.0.1:<port>`).
- L'exemption « localhost sans authentification » disparaît. Une commande qui reçoit 401 l'écrit au niveau
  `WARNING` au lieu de se taire.

**Accès basique de transition** (extension 0.5.3). Désactivé par défaut.

- Activé par `[auth.legacy_basic] enabled = true`. Le serveur écrit un avertissement au démarrage.
- Le serveur ne vérifie aucun mot de passe : nginx le fait. Pour distinguer un en-tête `Authorization: Basic` vérifié
  d'un en-tête forgé, nginx ajoute un en-tête secret **dans le seul bloc protégé** :

  ```nginx
  location /appart/api/capture {
      auth_basic "Affût"; auth_basic_user_file /etc/nginx/appart.htpasswd;
      proxy_set_header X-Affut-Legacy-Secret "<valeur de AFFUT_LEGACY_PROXY_SECRET>";
      proxy_pass http://127.0.0.1:8767/api/capture;
  }
  location /appart/ {
      proxy_set_header X-Affut-Legacy-Secret "";
      proxy_pass http://127.0.0.1:8767/;
  }
  ```

- Conditions cumulées : mode activé, secret égal (temps constant), chemin sous `api/capture`, en-tête `Basic` présent.
- Acteur : `kind = "legacy"`, scope `capture`, `login` = identifiant basique, `member_id` =
  `[auth.legacy_basic.logins][login]`, à défaut le `profile` du corps s'il désigne un membre actif, à défaut `None`.
- `GET api/capture/status` garde sa clé `login`. Chaque usage met à jour `meta('legacy_basic_last_used')`, affichée
  dans la page Réglages.

---

## 4. Contrat d'API membres et foyer

Routes en lecture et gestion des membres : `web/dash/members_api.py` (lot A). Écriture des réglages :
`web/dash/settings_api.py` (lot G). Toutes les réponses sont du JSON UTF-8. Les exemples montrent toutes les clés.

### 4.1 `GET api/me`

Politique `viewer` ; jeton de scope `capture` accepté.

```json
{
  "member": { "id": "p2", "name": "Bruno", "role": "owner", "color": 1, "scoring": true },
  "via": "session",
  "provider": "google",
  "email": "bruno@example.org",
  "capabilities": { "write": true, "score": true, "settings": true, "invite": true },
  "token": null
}
```

- `via` : `session` | `token` | `basic`. Avec un jeton : `provider` et `email` valent `null`,
  `token = {"id": "tok_k3f9zq2m", "label": "Chrome du portable", "scopes": ["capture"]}`.
- `capabilities` : `write` = rôle `member` ou plus ; `score` = a une formule (pas visiteur) ; `settings` et `invite` =
  `owner`. La page lit ces drapeaux et jamais le rôle.
- 401 quand il n'y a pas d'acteur (§3.4).

### 4.2 `GET api/household`

Politique `viewer`. Tout ce que la page doit savoir du foyer, en un appel, au chargement.

```json
{
  "revision": 12,
  "name": "Notre foyer",
  "members": [
    { "id": "p1", "name": "Alice", "role": "member", "color": 0, "scoring": true, "active": true },
    { "id": "p2", "name": "Bruno", "role": "owner", "color": 1, "scoring": true, "active": true }
  ],
  "destinations": [
    { "id": "drive", "label": "Travail", "lat": 48.9, "lon": 2.1, "mode": "drive", "members": ["p1"],
      "max_minutes": 45, "role": "score", "position": 0, "geo_rev": 1, "state": "ready" },
    { "id": "paris", "label": "Châtelet", "lat": 48.8, "lon": 2.3, "mode": "transit", "members": [],
      "max_minutes": null, "role": "score", "position": 1, "geo_rev": 1, "state": "ready" }
  ],
  "thresholds": { "rent_max": 2000, "surface_min": 65, "rooms_min": 3, "ppm_min": 9, "furnished": false,
                  "estimate_margin_min": 5 },
  "criteria": [
    { "id": "cost", "label": "Coût total", "group": "Prix", "kind": "base", "enabled": true,
      "available": true, "weight": 17 }
  ],
  "default_weights": { "drive": 17, "paris": 18, "cost": 17 },
  "region": { "id": "idf", "label": "Île-de-France", "timezone": "Europe/Paris", "packs": ["fr"],
              "map": { "center": [2.2, 48.94], "zoom": 11, "emphasis_lines": ["RER A", "Transilien J"] } },
  "services": { "enrich": false, "routing": true, "journeys": true },
  "setup": { "done": true, "missing": [] }
}
```

- `members` : tous les membres, désactivés compris (`active: false`), pour afficher les auteurs anciens.
- `destinations` : les destinations non archivées, triées par `position`. `state` : `ready` | `pending` (un job est en
  attente ou en cours pour ce `geo_rev`) | `failed`.
- `thresholds` : les seuils d'usage `display` (§5.3). La page en tire les coupures par défaut d'une formule.
- `criteria` : le registre résolu (§7), critères de destination compris. `available: false` quand une donnée requise
  manque (enrichissement désactivé, pack absent).
- `setup.missing` : parmi `destination`, `zone`, `budget`. Non vide : la page ouvre l'assistant pour un propriétaire
  et affiche « installation en cours » aux autres.
- En-tête `ETag: "<revision>"`. La page relit cette route quand une réponse d'écriture porte une autre révision.

Routes héritées, gardées une version pour les pages en cache : `GET api/profiles` répond
`{"profiles": [{"id", "name"}], "login": <login basique ou null>, "suggested": <membre courant>}` ;
`PUT api/profiles/{id}` renomme (politique `author`).

### 4.3 Membres

| Route | Politique | Réponse |
|---|---|---|
| `GET api/household/members` | `viewer`, scope `capture` | `{"members": [...], "me": "p2"}` |
| `PATCH api/household/members/{id}` | voir ci-dessous | le membre modifié |

Forme d'un membre dans `GET api/household/members` :

```json
{ "id": "p1", "name": "Alice", "role": "member", "color": 0, "scoring": true, "active": true,
  "email": "alice@example.org", "identities": [{ "provider": "google", "email": "alice@example.org",
  "last_login_at": "2026-11-25T08:12:00Z" }], "claimed": true, "last_seen_at": "2026-11-25T20:01:00Z" }
```

Les clés `email`, `identities`, `last_seen_at` ne sont présentes que pour un propriétaire, ou pour le membre lui-même.
Avec un jeton de scope `capture` : seulement `id`, `name`, `color`, `active`.

`PATCH` accepte `{"name"?, "color"?, "role"?, "disabled"?}`. Un membre peut changer son propre `name` et `color`.
`role` et `disabled` exigent `owner`. Refus 409 `{"detail": "last_owner"}` si le changement laisse le foyer sans
propriétaire actif. Désactiver un membre supprime ses sessions et révoque ses jetons dans la même transaction. Il n'y
a pas de `DELETE`.

### 4.4 Invitations

| Route | Politique | Corps | Réponse |
|---|---|---|---|
| `GET api/household/invitations` | `owner` | | `{"invitations": [...]}` |
| `POST api/household/invitations` | `owner` | `{"role": "member", "email": null, "member_id": null, "expires_in_hours": 72}` | 201, ci-dessous |
| `DELETE api/household/invitations/{id}` | `owner` | | `{"revoked": "inv_8k2m4p7q"}` |

```json
{
  "invitation": { "id": "inv_8k2m4p7q", "role": "member", "email": null, "member_id": null,
                  "created_by": "p2", "created_at": "2026-11-25T20:00:00Z", "expires_at": "2026-11-28T20:00:00Z",
                  "used_at": null, "used_by": null, "revoked_at": null, "state": "pending" },
  "url": "https://example.org/appart/auth/invite#t=afi_Zk3…"
}
```

- `url` n'est présente que dans la réponse de création. `state` : `pending` | `used` | `expired` | `revoked`.
- `role` : `member` ou `viewer`. Le rôle `owner` ne s'obtient que par l'amorçage ou par `PATCH` d'un membre.
- `expires_in_hours` : de 1 à 720, par défaut `auth.invitation_ttl_hours`.
- `member_id` : un membre actif sans identité. Sert à rattacher la deuxième personne d'une installation migrée.
- Jeton d'invitation : `afi_` suivi de 43 caractères base64url.

### 4.5 Jetons d'API

| Route | Politique | Corps | Réponse |
|---|---|---|---|
| `GET api/me/tokens` | `self` | | `{"tokens": [...]}` |
| `POST api/me/tokens` | `self` (rôle `member` ou plus) | `{"label": "Chrome du portable", "expires_in_days": null}` | 201, ci-dessous |
| `DELETE api/me/tokens/{id}` | `self` | | `{"revoked": "tok_k3f9zq2m"}` |
| `GET api/household/tokens` | `owner` | | `{"tokens": [...]}` de tous les membres |
| `DELETE api/household/tokens/{id}` | `owner` | | `{"revoked": "tok_…"}` |

```json
{
  "token": { "id": "tok_k3f9zq2m", "member_id": "p2", "label": "Chrome du portable", "prefix": "afm_Zk3f9qA1",
             "scopes": ["capture"], "created_at": "2026-11-25T20:00:00Z", "last_used_at": null,
             "expires_at": null, "revoked_at": null },
  "secret": "afm_Zk3f9qA1…"
}
```

`secret` n'est présent que dans la réponse de création. Ces routes refusent un acteur authentifié par jeton (403) :
on ne crée pas un jeton avec un jeton.

### 4.6 Ce que consomme l'extension

`GET api/capture/status` garde sa forme et gagne deux clés :

```json
{ "ok": true, "service": "affut", "api": 2, "login": null,
  "member": { "id": "p2", "name": "Bruno", "color": 1 }, "max_bytes": 3000000, "sites": ["..."] }
```

`api: 2` signale un serveur qui accepte les jetons. `member` vaut `null` pour un accès basique sans correspondance.
Les chemins et les corps de `api/capture/*` ne changent pas.

### 4.7 Réglages (écriture, lot G)

| Route | Politique | Notes |
|---|---|---|
| `GET api/household/settings` | `owner` | `{"settings": {...}, "revision": 12, "updated_at", "updated_by"}` |
| `PUT api/household/settings` | `owner` | En-tête `If-Match: "12"` obligatoire. Corps : l'objet complet du §5.3. |
| `POST api/household/destinations` | `owner` | Corps : une destination sans `id`, `geo_rev`, `state`. |
| `PUT api/household/destinations/{id}` | `owner` | Corps complet. |
| `DELETE api/household/destinations/{id}` | `owner` | Archive. |
| `GET api/household/jobs` | `owner` | `{"jobs": [{"id", "kind", "payload", "state", "requested_by", "requested_at", "started_at", "finished_at", "error"}]}`, les 50 derniers. |
| `GET api/household/status` | `owner` | Ce que la page montre en lecture seule : `sources` (`enabled`, `known`, `key`), `capture_sites`, `services` (avec la clé d'`affut.toml`), `region` (validité du calendrier GTFS, date du `timetable.npz`, dates des fichiers de référence), comptes de `jobs` par état, `legacy_basic` (`enabled`, `last_used`). |
| `GET api/household/places?q=` | `owner` | Recherche de lieu **hors ligne** : communes (centroïde) et gares des fichiers de la région (`communes_all.json`, `stations.json`), au plus 12 `{"kind", "label", "detail", "insee", "lat", "lon"}`. Aucun service en ligne n'est appelé. |

Réponses d'écriture : `{"settings" | "destination": {...}, "revision": 13, "jobs": [{"id": 41, "kind":
"dest-features"}]}`. Les trois routes d'écriture des destinations exigent aussi `If-Match`. Erreurs : 428
`{"detail": "if_match_required"}` sans l'en-tête ; 409 `{"detail": "stale", "revision": 13}` s'il ne correspond plus ; 422
`{"detail": "invalid", "errors": [{"path": "budget.rent_max", "message": "doit être un entier positif"}]}`.
Les chemins d'une destination sont ceux de son corps (`lat`, `members.0`). Le corps d'une destination peut porter
`position` (la déplace) ; `id`, `geo_rev`, `state` renvoyés tels quels par la page sont ignorés. Une seule révision pour
tout le foyer : chaque écriture (réglages ou destination) l'augmente de 1. Archiver la destination qui délimite la zone
(`search.zone.kind = "isochrone"`) : 409 `{"detail": "zone_anchor", "message"}`. Destination archivée ou inconnue : 404.

---

## 5. Configuration

### 5.1 Couches

| Couche | Fichier | Qui la modifie |
|---|---|---|
| 1. Paramètres d'algorithme | `app/appart/defaults.toml` (l'ancien `app/config.toml` sans ce qui suit) | les développeurs |
| 2. Préréglage de région | `regions/<id>/region.toml` | les développeurs, ou l'utilisateur pour une région `custom` |
| 3. Packs | `packs/<id>/pack.toml` et ses données | les développeurs |
| 4. Déploiement | `affut.toml` + variables d'environnement | la personne qui installe |
| 5. Foyer | `dashboard.db` (`household_settings`, `destinations`) | le propriétaire, dans la page |

Les couches 1 à 4 sont fusionnées en profondeur, dans cet ordre, par `appart.config.load_config()`. L'objet rendu
garde `Config.raw` avec les **mêmes sections qu'aujourd'hui** (`dedup`, `transit`, `journeys`, `energy`,
`surface_eff`…; `surface_eff` removed in lot K (see ARCHITECTURE-K §12.1)) : le code qui lit `cfg.raw["dedup"]` ne change pas. Une section d'`affut.toml` nommée
`[advanced.<section>]` surcharge la section de même nom des couches 1 à 3.

`affut.toml` est cherché dans : `AFFUT_CONFIG`, puis `./affut.toml`, puis `/etc/affut/affut.toml`. Il est validé par
`app/appart/schema/affut.schema.json` (JSON Schema, paquet `jsonschema` déjà présent) ; une clé inconnue est une
erreur. `python -m appart config check` affiche les erreurs avec leur chemin ; `python -m appart config show` affiche
la configuration résolue, secrets masqués. Le serveur web refuse de démarrer sur une configuration invalide.

API Python (module `app/appart/deploy.py`, lot S), utilisée par `app/` et par `web/` :

```python
class ConfigError(Exception): errors: list[dict]          # [{"path": "auth.providers.google.client_id", "message": "..."}]

@dataclass(frozen=True)
class Deploy:
    raw: dict
    public_url: str            # se termine par "/"
    prefix: str                # chemin de public_url, ex. "/appart/"
    origin: str                # schéma + hôte + port de public_url
    internal_url: str
    def path(self, name: str) -> Path      # db | dashboard_db | var_dir | data_dir | routing_dir | captures_dir |
                                           # photos_dir | mail_dir | log_dir | cache_dir | backup_dir | capture_config
    def secret(self, name: str) -> str | None   # variable d'environnement seulement
    def secret_key(self) -> bytes
    def service_token(self) -> str
    def provider(self, key: str) -> dict        # préréglage résolu + surcharge
    def pack_enabled(self, pack: str) -> bool

def load(path: str | Path | None = None, env: Mapping[str, str] | None = None) -> Deploy
def get() -> Deploy            # instance en cache du processus ; reset() pour les tests
```

`web/dash/adapter.py` remplace `ROOT`, `main_db_path()`, `dash_db_path()` et `geo_dir()` par des appels à
`deploy.get().path(...)`. Les quatre fonctions gardent leur nom.

### 5.2 Schéma de `affut.toml`

Chemins relatifs : par rapport au dossier du fichier. `—` = pas de valeur par défaut (obligatoire si la section est
utilisée).

| Clé | Type | Défaut | Rôle |
|---|---|---|---|
| `schema` | entier | `1` | Version du schéma. |
| **`[server]`** | | | |
| `public_url` | URL | `"http://localhost:8767/"` | URL vue par le navigateur, préfixe compris. Obligatoirement https hors `localhost`. |
| `host` | texte | `"127.0.0.1"` | Adresse d'écoute. |
| `port` | entier | `8767` | Port d'écoute. |
| `trusted_proxies` | liste de textes | `["127.0.0.1"]` | Proxys dont `X-Forwarded-For` est cru. |
| `internal_url` | URL | `"http://127.0.0.1:<port>"` | URL que les commandes de `app/` appellent. |
| **`[paths]`** | | | |
| `var_dir` | chemin | `"./var"` | Bases, journaux, cache, captures, photos, courrier, sauvegardes. |
| `data_dir` | chemin | `"./data"` | Données de référence construites pour la région. |
| `routing_dir` | chemin | `"./routing/data"` | Tuiles de routage et isochrones. |
| `db`, `dashboard_db`, `captures_dir`, `photos_dir`, `mail_dir`, `log_dir`, `cache_dir`, `backup_dir`, `capture_config` | chemin | sous `var_dir` | Surcharges une à une. |
| **`[auth]`** | | | |
| `session_days` | entier | `30` | Durée maximale d'une session. |
| `session_idle_days` | entier | `14` | Durée sans activité. |
| `bootstrap_ttl_hours` | entier | `24` | |
| `invitation_ttl_hours` | entier | `72` | Durée par défaut d'une invitation. |
| **`[auth.providers.<clé>]`** | | | `<clé>` : `[a-z][a-z0-9_]{0,23}`, figure dans l'URL de retour. Au moins un fournisseur. |
| `preset` | `google` \| `microsoft` \| `apple` \| `gitlab` \| `github` \| `oidc` | — | |
| `client_id` | texte | — | Le secret vient de `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET`. |
| `label` | texte | nom du préréglage | Texte du bouton. |
| `issuer` | URL https | selon préréglage ; — pour `oidc` | Découverte par `<issuer>/.well-known/openid-configuration`. |
| `scopes` | liste | `["openid", "email", "profile"]` | GitHub : `["read:user", "user:email"]`. |
| `tenant` | texte | `"common"` | Microsoft seulement. `common` accepte les comptes personnels. |
| `base_url` | URL https | `"https://gitlab.com"` | GitLab auto-hébergé. |
| `team_id`, `key_id`, `private_key_file` | texte, texte, chemin | — | Apple seulement. La clé peut venir de `AFFUT_AUTH_<CLÉ>_PRIVATE_KEY`. |
| `trust_email` | booléen | `false` | Tient l'adresse pour vérifiée même sans `email_verified`. |
| `allow_http_issuer` | booléen | `false` | Autorise un `issuer` en http, pour `localhost` seulement. |
| **`[auth.legacy_basic]`** | | | Transition (§3.7). |
| `enabled` | booléen | `false` | |
| `logins` | table texte vers id de membre | `{}` | |
| **`[region]`** | | | |
| `preset` | texte | `"idf"` | Dossier de `regions/`. `custom` : la section `[region.custom]` décrit la région. |
| `packs` | liste | `["fr"]` | |
| `timezone` | texte | celle du préréglage | |
| **`[region.custom]`** | | | Mêmes clés que `region.toml` (§6.6). |
| **`[sources]`** | | | |
| `enabled` | liste | `["bienici"]` | Parmi `bienici`, `inli`, `cdchabitat`, `jinka`, `mail`, `captures`. |
| **`[sources.jinka]`** | | | Jeton : `AFFUT_JINKA_TOKEN`. Les autres clés gardent leur nom actuel. |
| **`[sources.mail]`** | | | `host` (—), `port` (`993`), `tls_hostname`, `authserv_id`, `folders` (`["INBOX"]`), `sites`. Identifiants : `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`. |
| **`[enrich]`** | | | |
| `enabled` | booléen | `false` | |
| `backend` | `cli` \| `api` | `"cli"` | `cli` : binaire `claude` en mode sans interface. `api` : clé `ANTHROPIC_API_KEY`. |
| `model` | texte | `"sonnet"` pour `cli` ; — pour `api` | Avec `api` : identifiant complet du modèle, sans valeur par défaut. |
| `claude_bin` | chemin | `"claude"` | Cherché dans le `PATH`. |
| `per_run_cap`, `timeout_seconds`, `max_photos` | entiers | `20`, `300`, `6` | |
| **`[routing]`** `enabled` | booléen | `true` | Faux : estimation à vol d'oiseau. |
| **`[journeys]`** `enabled` | booléen | `true` | Faux : pas de trajet porte à porte. |
| **`[household]`** | table | absente | Graine : même forme que le §5.3, plus `[[household.destinations]]`. |
| **`[advanced.<section>]`** | table | absente | Surcharge d'une section de `defaults.toml`. |

Correspondance depuis l'actuel `app/config.toml` :

| Aujourd'hui | Devient |
|---|---|
| `[paths] db`, `log_dir`, `cache_dir`, `lock_file` | `[paths]` de `affut.toml` |
| `[paths] workplace` | destination `drive` du foyer ; `data/workplace.json` n'est plus lu qu'en repli (§6.5) |
| `[paths] stations`, `communes_all`, `communes` | noms de fichiers fixes sous `data_dir` |
| `[scope] exclude_departments` | foyer : `search.exclude_departments` |
| `[scope] rooms_min`, `surface_min`, `rent_max`, `drive_max_store_min` | foyer : `budget` + `margins.collect` (§5.3) |
| `[scope] furnished`, `shared` | foyer : `search.furnished`, `search.shared` |
| `[enrich] rent_max`, `rooms_min`, `surface_min` | foyer : `budget` + `margins.enrich` |
| `[enrich] model`, `claude_bin`, `timeout_seconds`, `per_run_cap`, `max_photos` | `[enrich]` de `affut.toml` |
| `[collect] sources` | `[sources] enabled` |
| `[sources.jinka] token_file` | `AFFUT_JINKA_TOKEN` (`token_file` encore accepté, avec un avertissement) |
| `[mail] …`, `env_file` | `[sources.mail]`, `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD` (`env_file` encore accepté) |
| `[features] hubs`, `[transit.hubs.*]`, `intra_hub_walk_min`, `hub_to_hub_fallback` | `regions/idf/region.toml` |
| `[sources.inli] departments`, `[sources.cdchabitat] departments` | `regions/idf/region.toml` |
| `[journeys] gtfs_dir`, `service_date` | `regions/idf/region.toml` |
| `[journeys] target_parents`, `target_label` | destination `paris` : `transit_stops`, `label` |
| `[journeys]` autres clés, `[transit]` autres clés | `defaults.toml` |
| `[transit] coverage_iso_file`, `coverage_iso_minutes` | dérivés de `search.zone` du foyer |
| `[energy*]` | `packs/fr/pack.toml` |
| `[surface_eff] needed_bedrooms` | critère `office` : 2 s'il est actif, 1 sinon (§7) ; les autres clés dans `defaults.toml`. Section and criterion removed in lot K (see ARCHITECTURE-K §12.1). |
| `[dashboard] url` | `server.internal_url` |
| `[captures] dir`, `dashboard_db` | `[paths]` |
| `[dedup]`, `[http]`, `[removal]`, `[recheck]`, `[context]`, `[duel_reasons]`, `[routing]` (hors `enabled`) | `defaults.toml`, inchangés |

Variables d'environnement. L'ordre de priorité est : variable, puis `affut.toml`, puis défaut.

| Variable | Rôle | Ancien nom, encore accepté avec un avertissement |
|---|---|---|
| `AFFUT_CONFIG` | Chemin de `affut.toml` | |
| `AFFUT_SECRET_KEY` | Clé de signature des cookies | |
| `AFFUT_SERVICE_TOKEN` | Jeton des tâches planifiées | |
| `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET` | Secret client du fournisseur `<clé>` | |
| `AFFUT_AUTH_<CLÉ>_PRIVATE_KEY` | Clé privée Apple (contenu PEM) | |
| `AFFUT_LEGACY_PROXY_SECRET` | Secret partagé avec nginx (§3.7) | |
| `AFFUT_JINKA_TOKEN` | Jeton Jinka | `JINKA_TOKEN` dans le fichier de `token_file` |
| `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD` | Boîte des alertes | `IMAP_USER`, `IMAP_PASSWORD` dans `env_file` |
| `ANTHROPIC_API_KEY` | Enrichissement, `backend = "api"` | |
| `AFFUT_DB` | `paths.db` | `APPART_DB` |
| `AFFUT_DASHBOARD_DB` | `paths.dashboard_db` | `APPART_DASHBOARD_DB` |
| `AFFUT_DATA_DIR` | `paths.data_dir` (lu aussi par `web/dash/adapter.py`) | `APPART_DATA_DIR` |
| `AFFUT_ROUTING_DIR` | `paths.routing_dir` | `APPART_GEO_DIR` |
| `AFFUT_CAPTURES_DIR` | `paths.captures_dir` | `APPART_CAPTURES_DIR` |
| `AFFUT_CAPTURE_CONFIG` | `paths.capture_config` | `APPART_CAPTURE_CONFIG` |
| `APPART_DEDUP_FORCE` | Tests seulement, inchangée | |

`LBC_USER` / `LBC_PASSWORD` ne sont lus par aucun code : ils ne sont pas repris.

### 5.3 Réglages du foyer (`household_settings.data`)

Validés par `app/appart/schema/household.schema.json`. Les valeurs montrées sont celles de la graine de l'installation
actuelle ; les défauts d'une installation neuve sont indiqués après.

```json
{
  "schema": 1,
  "name": "Notre foyer",
  "search": {
    "zone": { "kind": "isochrone", "destination": "drive", "minutes": 45 },
    "exclude_departments": ["75"],
    "furnished": false,
    "shared": false
  },
  "budget": { "rent_max": 2000, "surface_min": 65, "rooms_min": 3, "ppm_min": 9 },
  "margins": {
    "collect": { "rent_max": 200, "surface_min": -5, "max_minutes": 10 },
    "enrich": { "surface_min": -5 },
    "estimate_min": 5
  },
  "criteria": {
    "enabled": ["parking", "office", "pets", "rent_cap", "employer_reserved", "energy_cost"],
    "params": { "employer_reserved": { "eligible": false } }
  },
  "default_weights": { "drive": 17, "paris": 18, "cost": 17, "surface": 7, "layout": 6, "parking": 6, "summer": 7,
                       "outdoor": 3, "aesthetic": 4, "capped": 2, "safety": 7, "supermarket": 4, "pharmacy": 2 },
  "map": { "center": [2.2, 48.94], "zoom": 11, "emphasis_lines": ["RER A", "Transilien J"] },
  "prompt_context": "",
  "capture": { "autopilot_sites": [] },
  "setup": { "done": true, "done_at": "2026-11-25T20:00:00Z" }
}
```

> Note: the criteria `office`, `pets`, `layout`, `summer` and `aesthetic` in this example were removed in lot K (see
> ARCHITECTURE-K §12.1); stored keys such as `weights.layout` are ignored. Household tastes are now household
> criteria (`x_<slug>`, see [PERSONNALISER.md](PERSONNALISER.md)).

- `search.zone.kind` : `isochrone` (`destination`, `minutes`) | `departments` (`codes`) | `communes` (`insee`) |
  `radius` (`lat`, `lon`, `km`). Le fichier `communes_scope.json` en est dérivé par le job `scope-build`.
- `budget` : les critères du foyer, tels qu'il les énonce. Ce sont les coupures par défaut d'une formule.
- `margins` : écarts appliqués à `budget` selon l'usage. C'est ce qui remplace les six définitions divergentes.
- `criteria.enabled` : identifiants de critères optionnels actifs (§7). `params` : paramètres par critère.
- `default_weights` : poids d'une formule neuve. Une clé absente prend le poids du registre.
- `map` : `null` pour chaque clé = dérivé (centre = première destination, aucune ligne mise en avant).
- `prompt_context` : une phrase libre décrivant le foyer, insérée dans le prompt d'enrichissement. Vide par défaut.
- `capture.autopilot_sites` : sites pour lesquels le propriétaire a déclaré avoir l'autorisation (§8.2, extension).
  Vide partout, graine de l'installation actuelle comprise : aujourd'hui le parcours s'active dans la fenêtre de
  l'extension, sans réglage côté serveur, et la 0.5.3 ignore cette liste.

Défauts d'une installation neuve : `zone = null` et aucune destination (l'assistant les demande) ;
`exclude_departments = []` ; `budget = {"rent_max": null, "surface_min": null, "rooms_min": null, "ppm_min": 9}` ;
`margins.collect = {"rent_max": 0, "surface_min": 0, "max_minutes": 10}`, `margins.enrich = {}`, `estimate_min = 5` ;
`criteria.enabled = ["energy_cost"]` si le pack `fr` est actif, sinon `[]` ; `capture.autopilot_sites = []` ;
`setup.done = false`.

**Source unique des seuils.** Module `app/appart/household.py` (lot S) :

```python
def load(deploy: Deploy | None = None) -> Household      # lecture seule de dashboard.db ; graine si la table est vide
def thresholds(usage: str) -> dict                       # usage : "collect" | "enrich" | "display"
```

| Clé rendue | `collect` | `enrich` | `display` | Remplace |
|---|---|---|---|---|
| `rent_max` | 2200 | 2000 | 2000 | `[scope] rent_max`, `[enrich] rent_max`, `capture.CUTS`, `gallery.CUTS`, `scoring.js DEFAULTS.cuts.rent`, `questions.js:559` |
| `surface_min` | 60 | 60 | 65 | idem pour la surface |
| `rooms_min` | 3 | 3 | 3 | idem pour les pièces |
| `ppm_min` | absent | absent | 9 | `capture.CUTS`, `DEFAULTS.cuts.ppm` |
| `furnished`, `shared` | faux, faux | faux | faux | `[scope]` |
| `max_minutes` | `{"drive": 55}` | absent | `{"drive": 45}` | `[scope] drive_max_store_min`, `CUTS.drive_max` |
| `estimate_margin_min` | absent | absent | 5 | `CUTS.drive_margin` |

Règle : valeur = `budget[clé] + margins[usage][clé]`. Une clé `null` dans `budget` ne coupe rien, quel que soit
l'usage. `max_minutes` porte une entrée par destination ayant un `max_minutes`, augmentée de
`margins.collect.max_minutes` pour l'usage `collect`. Seule la destination d'ancrage de la zone écarte une annonce à
la collecte.

Après ce changement, une recherche de `2000`, `2200`, `65` ou `"rent_max"` écrits en dur dans `app/appart`,
`web/dash` et `web/static/js` (hors tests et hors `scoring.js DEFAULTS`, qui garde des valeurs de repli pour les tests
sans serveur) ne doit plus rien rendre : c'est un critère de fin du lot F.

---

## 6. Destinations et features par destination

### 6.1 Forme stockée et forme servie

Stockée : la table `destinations` (§2.1). Servie : `GET api/household`, clé `destinations` (§4.2). Lecture côté
`app/` : `household.load().destinations`, liste de dictionnaires aux mêmes clés, archivées exclues.

- `mode` : `drive` (voiture, heure de pointe du matin), `transit` (transports en commun, porte à porte), `bike` (vélo
  de bout en bout).
- `members` : qui fait le trajet. Sert au libellé (« Ton trajet » ou « Le trajet de Alice ») et jamais au calcul.
  Chaque membre pondère chaque destination comme il veut dans sa formule.
- `role` : `score` (un critère pondéré dans la formule de chaque membre, plus une coupure proposée) ; `cut` (une
  coupure seulement) ; `info` (temps affiché, ni critère ni coupure).
- `max_minutes` : coupure par défaut des formules neuves, et base de la marge de collecte.
- Limite : 6 destinations actives.

### 6.2 Feature par destination (`features_dest.data`)

Mode `drive` et mode `bike` :

```json
{ "minutes": 31.5, "minutes_min": 29.0, "minutes_max": 34.2, "method": "valhalla+road_class",
  "free_flow_min": 22.1, "road_km": 14.3, "back_minutes": 33.0, "snap_m": 12,
  "distance_km": 9.8, "distance_km_min": 9.5, "distance_km_max": 10.1 }
```

`method` : celle du moteur, ou `estimate` (vol d'oiseau). `free_flow_min` et `back_minutes` valent `null` en mode
`bike`.

Mode `transit` : l'objet actuel `door_to_door`, clé `target` retirée. Clés : `version`, `service_date`,
`access_method`, `walk_only`, `walk_no_bus`, `bike`, `headline`, `bus_near`, et `approx` quand la position est
approchée. Deux changements dans les trajets : `summary` ne se termine plus par le libellé de la cible, et la
dernière marche porte `"to": null, "to_dest": true`. Le libellé n'est plus jamais écrit dans une donnée calculée.

### 6.3 Forme envoyée à la page

`adapter.adapt` ajoute à chaque annonce une clé `dest`, table par identifiant de destination :

```json
"dest": {
  "drive": { "mode": "drive", "mid": 31.5, "lo": 29.0, "hi": 34.2, "estimate": true },
  "paris": { "mode": "transit", "door": { "offpeak": { "min": 38, "via": "6 min à pied, RER A Nanterre-Ville" },
             "peak": { "min": 36 } }, "complete": true },
  "d_k3f9zq2m": null
}
```

- `drive` et `bike` : `mid`, `lo`, `hi`, `estimate` (forme actuelle de `l.drive`, sans `method` ni `loc_basis` dans la
  liste).
- `transit` : `door` a exactement la forme actuelle de `l.paris.door` (`journey.js`). Dans le détail d'une annonce
  (`api/listing`), la destination porte en plus `journeys` (l'objet complet du §6.2).
- `null` : pas encore calculé. Une valeur inconnue ne coupe jamais une annonce.
- `"stale": true` est ajouté quand le `geo_rev` de la ligne est plus ancien que celui de la destination ; la page
  affiche alors « recalcul en cours » et ne note ni ne coupe sur cette valeur.
- La liste allégée (`adapter.lean_parts`) transporte `dest` ; `adapter.LEAN_VERSION` passe à la valeur suivante.

Alias gardés pendant toute la v1, pour que les modules de la page migrent un par un : `l.drive` = `l.dest[<destination
principale en mode drive>]` et `l.paris.door` = `l.dest[<destination principale en mode transit>].door`.

`GET api/reference` rend `"destinations": [{"id", "label", "lat", "lon", "mode"}]` et garde `"workplace"` (la
destination principale en voiture, forme actuelle) pour les pages en cache. `adapter.MAP_LINES` et `adapter.MAIN_HUB`
lisent le foyer (`map.emphasis_lines`) et le préréglage de région.

### 6.4 Destinations dans une formule

L'identifiant d'une destination de rôle `score` ou `cut` est une clé de la formule du membre :

| Clé de la formule | Contenu | Destination `score` | Destination `cut` |
|---|---|---|---|
| `weights[<id>]` | poids | oui | non |
| `cuts[<id>]` | `{on, max}` (et `margin` en voiture) | oui | oui |
| `settings[<id>]` | paramètres de la courbe | oui | non |

Paramètres par défaut selon le mode (`scoring.js`, `destDefaults(mode)`) : `drive` : `{plateau: 10, exponent: 2,
curve: null}` ; `transit` : `{full: 25, zero: 60, curve: null, period: "offpeak", wait: "average", bus_penalty: true,
unknown: 0.3}` ; `bike` : `{full: 10, zero: 40, curve: null}`.

Les clés `drive` et `paris` des formules existantes sont donc déjà au bon format. `mergeSettings` conserve les clés
`d_*` qu'il ne connaît pas (destination archivée) sans les noter.

Le modèle des pôles (`transit_hubs`, `paris.hubs`) reste calculé quand le préréglage de région déclare des pôles. Il
ne sert plus qu'en repli : pour une destination `transit` dont `door` est absent, et seulement pour `paris`.

### 6.5 Compatibilité avec les données existantes

- **Lecture.** `readlayer` construit `dest` depuis `features_dest`. Sans ligne pour `drive`, il la déduit de
  `features.data.workplace` ; sans ligne pour `paris`, de `features.data.door_to_door`. Correspondance des clés de
  `workplace` : `drive_min` vers `minutes`, `drive_min_min` vers `minutes_min`, `drive_min_max` vers `minutes_max`,
  `drive_method` vers `method`, `drive_free_flow_min` vers `free_flow_min`, `drive_road_km` vers `road_km`,
  `drive_back_min` vers `back_minutes`, `drive_snap_m` vers `snap_m` ; `distance_km*` inchangées.
- **Écriture.** `FeatureComputer` continue d'écrire `features.data.workplace` (destination principale en voiture) et
  `features.data.door_to_door` (destination principale en transports). Le code qui les lit (`gallery.eligible`,
  `collect`, `dedup`) ne change pas. Ces deux clés sont retirées en v2.
- **`target_label`.** Une donnée ancienne contient `"target": "Châtelet"` et des `summary` qui finissent par
  `" → Châtelet"`. L'adaptateur retire ce suffixe quand il est égal à `target`, et la page ajoute le libellé courant
  de la destination. Renommer une destination ne demande donc aucun recalcul.
- **`data/workplace.json`.** Lu seulement par `migrate-config` et, en repli, quand le foyer n'a aucune destination en
  voiture (installation non migrée) ; `collect` ne doit pas échouer pendant la bascule.
- **Fichiers construits.** `stations.json`, `communes.json`, `communes_scope.json`, `lines.geojson`,
  `iso_drive.geojson`, `transit/timetable.npz` gardent leur nom. `transit/profiles.npz` devient
  `transit/profiles/<id de destination>.npz` ; l'ancien fichier est lu comme celui de `paris` tant que le nouveau
  n'existe pas.

### 6.6 Invalidation et recalcul

| Changement d'une destination | `geo_rev` | Jobs créés | Effet immédiat |
|---|---|---|---|
| `label`, `members`, `max_minutes`, `role`, `position`, `address` | inchangé | aucun | La page relit `api/household`. |
| `lat`, `lon`, `mode`, `transit_stops` | +1 | `dest-features` ; `transit-profile` avant lui si le mode est `transit` ; `scope-build` si elle ancre la zone | Les lignes au `geo_rev` plus ancien sont servies avec `stale`. |
| Création | 1 | les mêmes | `dest[id] = null` jusqu'au calcul. |
| Archivage | inchangé | `dest-features` (purge) | Disparaît de `api/household` ; ses clés dans les formules sont ignorées. |
| Zone de recherche (`search.zone`) | | `scope-build` | Les annonces déjà stockées restent. |
| Nouveau GTFS ou nouvelle `service_date` | | `transit-profile` pour chaque destination `transit` | La chaîne `version` change : les caches sont recalculés. |

Exécution : `python -m appart jobs [--once]`, lancé par cron toutes les 5 minutes et au début de `collect`. Un job
passe `pending`, `running`, puis `done` ou `failed` avec `error`. Un job `running` depuis plus d'une heure est remis
`pending`.

- `dest-features {"destination_id"}` : supprime de `journey_cache2` les lignes de la destination dont `version`
  diffère, recalcule `features_dest` pour les annonces actives d'abord, par paquets ; supprime les lignes d'une
  destination archivée.
- `transit-profile {"destination_id"}` : `python -m appart transit-build --destination <id>`.
- `scope-build {}` : isochrone autour de la destination d'ancrage, puis `communes_scope.json`.
- `region-build {"steps": [...]}` : pipeline de données (ci-dessous). Jamais créé automatiquement : bouton de la page
  Réglages, ou ligne de commande.

Clés de version : `journey_cache2.version` = `<version des horaires>|<paramètres>|<geo_rev>`.

**Pipeline de région.** `python -m appart region build [--step osm|graph|gtfs|stations|lines|context|scope|transit]`
remplace les appels directs de `data/build/*.py`, `routing/build_graph.py`, `routing/isochrones.py` et
`app/scripts/build_scope.py`. Il lit `regions/<id>/region.toml` :

| Clé de `region.toml` | Contenu |
|---|---|
| `id`, `label`, `country`, `timezone` | |
| `departments` | Codes des départements couverts (remplace les listes `IDF`, `IDF_DEPS` et le BAN limité au 78). |
| `[osm] extract_url` | Extrait OSM (valeur actuelle de `routing/build_graph.py`). |
| `[[gtfs]] id, url, id_prefix, line_labels` | Sources GTFS. `line_labels` : `idfm` ou `generic` (libellé = `route_short_name`). |
| `[journeys] service_date` | `auto` = le prochain mardi sans jour férié dans le calendrier du GTFS. |
| `[map] center, zoom, emphasis_lines` | Valeurs par défaut de la carte. |
| `[hubs.*]`, `[hubs_walk]`, `[hubs_fallback]` | Pôles, optionnels (anciens `[transit.hubs.*]`). |
| `[sources.inli] departments`, `[sources.cdchabitat] region_slug, departments` | Paramètres régionaux des sources. |
| `[routing] rush_file` | Multiplicateurs d'heure de pointe ; absent = multiplicateur uniforme. |

`routing/drive.py` reçoit la destination en argument (`--dest lat,lon`, `--costing auto|bicycle`) au lieu de lire
`workplace.json`. Le pack `fr` regroupe `[energy*]`, la table des zones et le barème des plafonds
(`packs/fr/rent_caps.json` : barème par année et court exemple de zonage, données publiques ; les communes de la zone
de recherche s'ajoutent dans `<paths.data_dir>/rent_caps.json`, et l'ancien `regles_plafonds.md` d'une installation
existante y est encore lu pour ses zones), les enseignes et les
expressions régulières des dispositifs. En v1 le code du pack reste où il est (`textrules.py`, `employer.py`,
`plafonds.py`, `home.py`) et se désactive par `deploy.pack_enabled("fr")`.

---

## 7. Registre des critères

Fichier unique `app/appart/data/criteria.json` (lot S), lu par Python (`app/appart/criteria.py`), servi à la page
dans `GET api/household`, et lu directement par les tests Node. Une entrée :

```json
{ "id": "pets", "label": "Extérieur sûr pour un animal", "group": "Logement", "kind": "optional",
  "pack": null, "weight_key": null, "default_weight": 0, "parent": "outdoor",
  "cuts": [], "questions": ["outdoor_cats"], "likes": [],
  "requires": ["enrich"], "features": ["home.outdoor.cat_safe"], "prompt": "pets" }
```

> Note: the entry `pets` shown here was removed in lot K (see ARCHITECTURE-K §12.1); the fields of an entry are
> unchanged.

| Champ | Sens |
|---|---|
| `id` | Stable, `[a-z][a-z0-9_]*`, jamais préfixé par `d_`. |
| `label`, `group` | Texte affiché ; `group` parmi `Trajets`, `Logement`, `Prix`, `Quartier`. |
| `kind` | `base` (toujours actif) \| `optional` (activable dans les Réglages) \| `destination` (engendré, un par destination). |
| `pack` | Pack requis, ou `null`. Sans le pack, le critère n'est pas proposé. |
| `weight_key` | Clé dans `weights` de la formule, ou `null` pour un sous-critère. |
| `default_weight` | Poids d'une formule neuve, avant `default_weights` du foyer. |
| `parent` | Critère pondéré dont celui-ci est une partie (`pets` dans `outdoor`, `office` dans `layout`). |
| `cuts` | Clés de `cuts` de la formule qui lui appartiennent. |
| `questions`, `likes` | Identifiants des lignes de `questions.js` (`ROWS`, `ITEMS`, goûts) qui lui appartiennent. |
| `requires` | Services nécessaires : `enrich`, `routing`, `journeys`, `context`. Un service absent rend `available: false`. |
| `features` | Chemins des données lues, pour la documentation et le test de couverture. |
| `prompt` | Identifiant du fragment de prompt d'enrichissement (`enrich.py`), ou `null`. |

Fonctions :

```python
def registry() -> list[dict]                                  # le fichier, validé
def resolved(household, deploy) -> list[dict]                 # + critères de destination, + "enabled", "available", "weight"
def enabled(criterion_id: str, household=None) -> bool
```

Côté page (`scoring.js`) : `effective(settings, household)` rend la formule réellement appliquée. Pour un critère
inactif ou indisponible : son poids est retiré et les autres sont renormalisés, ses coupures sont coupées, la part du
sous-critère dans son parent est répartie sur les autres parts, ses questions sont masquées. La formule stockée n'est
jamais modifiée : réactiver le critère rend l'état antérieur.

Côté `app/` : un critère inactif retire son fragment du prompt d'enrichissement ; les règles de texte peu coûteuses
restent calculées.

| Critère | `kind` | Pack | Rattache |
|---|---|---|---|
| `cost` | base | | `weights.cost` ; coupures `rent`, `ppm` |
| `surface` | base | | `weights.surface` ; coupures `surface`, `rooms` |
| `furnished` | base | | coupure `furnished` |
| `layout` | base | | `weights.layout` (chambre, séjour, WC) ; coupure `wc` |
| `summer` | base | | `weights.summer` |
| `outdoor` | base | | `weights.outdoor` (balcon, terrasse, jardin) ; coupure `outdoor` |
| `aesthetic` | base | | `weights.aesthetic` |
| `floors` | base | | goûts `ground_floor`, `top_floor`, `high_floor` et leurs coupures ; goûts `cellar`, `tiles` |
| `safety` | base | | `weights.safety` ; service `context` |
| `supermarket`, `pharmacy` | base | | poids du même nom ; coupure `supermarket` ; service `context` |
| `<id de destination>` | destination | | `weights`, `cuts`, `settings` de la destination (§6.4) |
| `parking` | optional | | `weights.parking` ; coupure `parking` ; ligne `p_parking` |
| `office` | optional | | part `layout.office` ; coupure `office` ; ligne `layout_office` ; `needed_bedrooms` = 2 |
| `pets` | optional | | part `outdoor.cat_safe` ; question `outdoor_cats` ; fragment de prompt |
| `energy_cost` | optional | `fr` | part énergie de `cost` (DPE, tarifs). Inactif : coût = loyer + charges. |
| `rent_cap` | optional | `fr` | `weights.capped` ; `plafonds.py` ; ligne `capped` |
| `employer_reserved` | optional | `fr` | coupures `employer`, `employer_probable` ; `employer.py` ; paramètre `eligible` |

> Note: `layout`, `summer`, `aesthetic`, `office` and `pets` were removed in lot K, and the floor like `tiles` with
> them (see ARCHITECTURE-K §12.1); the registry has 12 entries, `supermarket` and `pharmacy` became `optional`, and
> `safety` requires the `fr` pack.

`employer_reserved.eligible = true` laisse l'étiquette affichée et coupe les deux coupures. `CRITERIA` de
`web/dash/app.py` (liste figée pour `duel-reasons`) est remplacée par les `weight_key` du registre résolu.

Tests du contrat : `web/tests/criteria.test.js` vérifie que chaque `weight_key`, coupure, question et goût du registre
existe dans `scoring.js` et `questions.js`, et qu'aucun de ceux de ces deux fichiers n'est orphelin.
`web/tests/scoring.test.js` gagne un test de non-régression : avec la graine de l'installation actuelle, `effective()`
rend les mêmes notes que la version d'avant sur le jeu d'annonces de test.

---

## 8. Lots

Tous les lots travaillent dans le nouveau dépôt, après la copie du code par le lot E. L'installation en service
n'est pas touchée avant la bascule du §2.4.

### 8.1 Ordre

```
E (copie du code)  →  S  →  A, C, D, F en parallèle  →  B  →  G  →  répétition de migration
```

- **S est nouveau, court et bloquant.** Il pose les modules que plusieurs lots appellent : sans lui, A, C et F
  écriraient chacun leur lecture de configuration.
- D se développe contre le contrat du §4 avec un faux serveur ; son test de bout en bout attend A.
- B attend A (API réelle) et S (`household.js`). Il peut tourner en même temps que la fin de F : aucun fichier commun.
- G attend A, C, F, et le point d'entrée posé par B.

### 8.2 Fichiers par lot

Un fichier a un seul lot propriétaire. Un lot qui a besoin d'un changement dans le fichier d'un autre le demande par
le contrat de ce document, pas par une modification.

| Lot | Fichiers |
|---|---|
| **S. Socle** | Nouveaux : `app/appart/deploy.py`, `app/appart/household.py`, `app/appart/criteria.py`, `app/appart/data/criteria.json`, `app/appart/schema/{affut,household}.schema.json`, `app/appart/defaults.toml`, `regions/idf/region.toml`, `packs/fr/pack.toml`, `affut.example.toml`, `web/dash/schema.py`, `web/dash/settings_api.py` (routeur vide), `web/static/js/household.js`. Modifiés : `app/appart/config.py` (couches), `app/config.toml` (supprimé), `web/dash/adapter.py` (les quatre fonctions de chemin seulement), `app/appart/cli.py` (commandes `config`, `migrate-config`). Tests : `app/tests/test_deploy.py`, `test_household.py`, `test_criteria.py`, `web/tests/household.test.js`. |
| **A. Authentification et comptes** | Nouveaux : `web/dash/auth.py`, `web/dash/oidc.py`, `web/dash/members_api.py`, `web/static/auth/*` (pages de connexion, d'invitation, d'amorçage, d'erreur), `web/tests/authkit.py`, `web/tests/test_auth.py`, `test_members_api.py`, `test_migration.py`. Modifiés : `web/dash/app.py`, `userdb.py`, `notes.py`, `dups.py`, `capture.py` (en entier), `web/pyproject.toml`, `web/tests/test_api.py`, `web/tests/prefixed.py`. |
| **B. Page multi-membres** | `web/static/index.html`, `web/static/js/{store,app,menu,ui,duo,duoview,compare,compareview,panel,contact,statuslog,ratingview,cards,filters,filtersview,questionsview,dupreview}.js`, `web/static/css/*`, tests Node correspondants, `web/tests/browser_check*.py` (connexion par `authkit`). |
| **C. Destinations, région, données** | `app/appart/features/{compute,commute,journeys,stations,gtfsroute,transit,context}.py`, `app/appart/{db,readlayer,collect,store,cli}.py` (après S pour `cli.py`), `app/appart/sources/*`, nouveau `app/appart/jobs.py`, nouveau `app/appart/region.py`, `app/scripts/build_scope.py`, `data/build/*`, `routing/*`, `web/dash/adapter.py` (après S), `web/dash/plafonds.py`, `web/dash/market.py`, `packs/fr/*` (données), tests `app/tests/test_{features,journeys,transit,routing_hook,context}.py`, nouveaux `app/tests/test_destinations.py`, `test_jobs.py`, `test_region.py`, `test_migration.py`. |
| **D. Extension** | `extension/**`, `web/static/ext/*`, `web/dash/capture_config.py` et son fichier JSON. |
| **E. Emballage** (en cours) | Racine du dépôt, `deploy/`, `docs/`, `Dockerfile`, `compose.yaml`, `web/affut.service`, `app/tests/fixtures/*`, `web/tests/fixture.py`, `brand/`. |
| **F. Critères, textes, prompts** | `web/static/js/{scoring,questions,gloss,mapview,raillines,journey,journeyview,market,charts}.js`, `app/appart/{enrich,duelreasons,answernotes}.py`, nouveau `app/appart/llm.py`, `app/appart/features/{gallery,home,textrules,employer,photokind,look}.py`, tests correspondants, nouveau `web/tests/criteria.test.js`. |
| **G. Réglages** | `web/dash/settings_api.py` (après S), nouveaux `web/static/js/settingsview.js`, `setupview.js`, `web/static/css/settings.css`, `web/tests/test_settings_api.py`, `web/tests/browser_check_settings.py`. |

**Les deux conflits signalés par l'audit, tranchés.**

1. `web/static/js/questions.js` va au lot **F** seul (l'audit proposait B). Le fichier est presque entièrement fait
   de critères et de textes, que le registre pilote ; la part « conducteur » se réduit à un contexte que B fournit.
   Contrat : `questionsview.js` (B) appelle les libellés avec `c = { me, dest }` où `dest(id)` rend
   `{ id, label, mode, mine, who }` : `mine` vrai quand le membre courant fait ce trajet, `who` = les prénoms des
   membres concernés (« Alice », « Alice et Bruno ») ou `null` pour tout le foyer. La constante `DRIVER` disparaît.
2. `web/dash/capture.py` va au lot **A** seul, en entier. A y remplace `CUTS` par
   `household.thresholds("display")`, fonction livrée par S. F n'ouvre pas ce fichier.

**Autres points de contact, fixés ici.**

- `web/dash/app.py` (A) inclut `members_api.router` et `settings_api.router`. Le second existe dès S, vide.
- `web/static/js/household.js` (S) est le seul accès de la page au foyer. Fonctions exportées : `setMe`,
  `setHousehold`, `me`, `can(cap)`, `members({scoring})`, `others()`, `memberName(id)`, `memberColor(id)`,
  `destinations()`, `dest(id)`, `destLabel(id)`, `primaryDest(mode)`, `scoredDests()`, `thresholds()`, `criteria()`,
  `criterionOn(id)`, `region()`. `memberName(null)` rend « Auteur inconnu ». B charge les deux réponses dans
  `store.js` ; F ne fait que lire.
- Page Réglages : B ajoute au menu l'entrée « Réglages » (visible si `can('settings')`) qui fait
  `import('./settingsview.js')` puis appelle `mount(root, { household, me, reload })`. Assistant : si
  `setup.done` est faux et `can('settings')`, `app.js` fait de même avec `./setupview.js`. G écrit ces deux fichiers.
- Couleurs : B définit `--member-0` à `--member-7` et les classes `.m0` à `.m7` ; `.p1` et `.p2` disparaissent du CSS.
- Appels internes : F écrit dans `duelreasons.py` et `answernotes.py` l'en-tête `Authorization: Bearer` avec
  `deploy.get().service_token()` et l'URL `deploy.get().internal_url`.
- Infobulles du glossaire (`gloss.js`, F) : habillage des termes en une seule passe sur le texte brut, une seule
  expression régulière, termes les plus longs d'abord, tout ce qui est inséré est échappé, le résultat n'est jamais
  reparcouru. Test avec un glossaire dont les définitions citent d'autres termes : aucune valeur d'attribut ne
  contient `<`, aucune balise de terme dans une autre.
- Extension (D) : `host_permissions` ne garde que les hôtes d'images des sites ; l'origine du serveur est demandée par
  `chrome.permissions.request` à l'enregistrement de l'URL. Stockage : `server`, `token`. Les clés `user`, `password`
  et `profile` sont effacées à la mise à jour. `DEFAULT_SERVER` disparaît. Version 0.6.0. Parcours automatique :
  `GET api/capture/config` gagne, par site, `autopilot.allowed` (vrai si le site est dans `capture.autopilot_sites`
  du foyer). La 0.6.0 n'active le parcours d'un site que si `allowed` est vrai **et** si le membre a coché, dans les
  options de cette extension, la déclaration pour ce site ; sans les deux, le bouton du parcours est inactif et dit
  pourquoi. La déclaration est envoyée à `api/capture/event` (`kind = "autopilot-consent"`,
  `{site, on, text_version}`). La 0.5.3 ignore `allowed` et garde son comportement jusqu'à son remplacement.

### 8.3 Critères de fin

Commandes communes : `cd app && uv run pytest` ; `cd web && uv run pytest && node --test tests/` ;
`cd extension && node --test tests/`. Aucun test ne fait de requête réseau ni ne lit de chemin absolu. Un lot est
fini quand ces commandes passent en entier **et** que ses tests propres existent et passent.

| Lot | Tests à faire passer |
|---|---|
| S | `test_deploy.py` : fichier valide chargé ; clé inconnue, `public_url` en http hors localhost, fournisseur sans `client_id` : `ConfigError` avec le bon `path` ; priorité variable > fichier > défaut ; anciens noms `APPART_*` acceptés. `test_household.py` : `thresholds("collect" / "enrich" / "display")` rendent exactement le tableau du §5.3 avec la graine actuelle ; base vide : graine ; `budget` à `null` : aucune coupure. `test_criteria.py` : registre valide, identifiants uniques, `resolved()` ajoute un critère par destination. `migrate-config` sur l'actuel `config.toml` produit un fichier que `config check` accepte. La suite existante de `app/` passe sans `app/config.toml`. |
| A | `test_auth.py`, avec un faux fournisseur OIDC en mémoire : connexion complète ; `state` faux, `nonce` faux, `iss` faux, cookie transitoire absent : refus ; amorçage (premier connecté propriétaire, réclamation de `p2`) ; invitation à usage unique (deux acceptations simultanées : une seule réussit), expirée, révoquée, restreinte à une adresse non vérifiée ; compte non invité : 403 ; session expirée, inactive, membre désactivé : 401 ; `next` hostile : redirection vers `./` ; `POST` sans `Origin` ou d'une autre origine : 403 ; jeton valide, révoqué, expiré, hors scope ; jeton de service sur ses quatre routes et refusé ailleurs ; accès basique accepté avec le secret et refusé sans, refusé hors `api/capture`. `test_every_route_has_policy`. `test_viewer_cannot_write` : chaque route non `GET` rend 403 à un visiteur. `test_profile_from_session` : un `profile` différent dans le corps rend 403. `test_migration.py` : base au schéma d'avant ; migrations lancées deux fois ; membres `p1`, `p2` ; comptes de `formulas`, `favourites`, `status_history`, `notes`, `answers` inchangés ; sauvegarde présente. `prefixed.py` : connexion sous `/appart/`, cookie `Path=/appart/`. |
| B | Tests Node avec 1, 2 et 4 membres : `duo.test.js`, `compare.test.js`, `filters.test.js` (filtre d'auteur dynamique, conversion des vues stockées), `statuslog.test.js`, `contact.test.js`. `grep -nE "'p1'\|'p2'\|otherProfile\|DRIVER" web/static/js` ne rend rien hors tests. `browser_check.py` : visiteur (aucun contrôle d'écriture affiché), membre seul (aucune vue « l'autre »), quatre membres ; 401 en cours de session ramène à la connexion. |
| C | `test_destinations.py` : deux destinations en voiture et une en transports donnent trois lignes `features_dest` par annonce ; lecture d'une base sans `features_dest` (repli sur `workplace` et `door_to_door`) ; `summary` ancien nettoyé de son libellé. `test_jobs.py` : changement de point, `geo_rev` + 1, job `pending`, `stale` servi, puis valeur neuve ; un seul job en attente par clé ; job bloqué relancé. `test_region.py` : préréglage `idf` valide ; région `custom` avec un GTFS de test hors Île-de-France. `grep -rnE "Châtelet\|IDFM:4741\|workplace\.json" app/appart web/dash routing data/build` ne rend rien hors `regions/idf/`, le repli du §6.5 et les tests ; la même recherche avec les motifs de lieu de l'audit (commune, adresse et code INSEE du premier foyer, gardés hors dépôt) ne rend rien du tout. `app/tests/test_migration.py` : `features_dest_v1` et `journey_cache_v2` idempotents, comptes de `features` inchangés. |
| D | `core.test.js`, `config.test.js` sans le domaine d'origine ; nouveau `net.test.js` : en-tête `Bearer`, aucun `Basic`, anciennes clés effacées, 401 expliqué (« Jeton refusé ») ; parcours automatique inactif sans déclaration, et inactif si le serveur le sert inactif. `manifest.json` ne contient aucun hôte de serveur. Bout en bout (`tests/e2e`) contre le serveur du lot A avec un jeton. Le serveur accepte encore une capture au format 0.5.3 en mode de transition. |
| F | `criteria.test.js` (§7). `scoring.test.js` : non-régression des notes avec la graine actuelle ; critère inactif : poids renormalisés, coupure inopérante, formule stockée intacte ; destination ajoutée : critère présent. `test_enrich.py` : prompt sans « couple », sans « cat », fragments selon les critères actifs ; `enrich.enabled = false` : aucune commande n'appelle le modèle ; `backend = "api"` sans `model` : erreur de configuration. Recherche de seuils en dur du §5.3 : rien. Test du glossaire (§8.2). `test_duelreasons.py`, `test_answernotes.py` : en-tête de service envoyé, 401 journalisé. |
| G | `test_settings_api.py` : `PUT` sans `If-Match` : 428 ; révision périmée : 409 ; objet invalide : 422 avec `path` ; non propriétaire : 403 ; changement de point : job créé et `geo_rev` + 1 ; changement de libellé : aucun job. `browser_check_settings.py` : assistant sur une base vide jusqu'à `setup.done` ; modification d'un seuil visible dans `api/household`. |
| Intégration | `test_migration_real_copy` (marqué, lancé à la main sur une copie des deux bases réelles) : migrations deux fois, comptes de lignes, et note de chaque annonce identique avant et après pour `p1` et `p2`. |

---

## 9. Sécurité

Modèle : le serveur est joignable depuis Internet derrière un reverse proxy en https. L'attaquant n'a pas de compte,
ou a un compte visiteur. La personne qui installe et le propriétaire sont de confiance.

| # | Menace | Parade retenue |
|---|---|---|
| 1 | **Redirection ouverte** par `next` après la connexion. | `next` est une référence relative : 512 caractères au plus, ne commence ni par `/` ni par `\`, ne contient ni `://`, ni `\`, ni caractère de contrôle ; résolue contre `public_url`, le résultat doit commencer par `public_url`. Sinon `./`. Les autres redirections sont des constantes relatives. |
| 2 | **Fixation ou vol de session.** | Identifiant créé après le retour du fournisseur, jamais accepté du client. Cookie `HttpOnly`, `Secure`, `SameSite=Lax`, limité au préfixe. Seul le hash est en base. Expiration absolue et d'inactivité. Rôle et état du membre relus en base à chaque requête. Désactivation d'un membre : ses sessions sont supprimées. |
| 3 | **CSRF** sur les écritures. | `SameSite=Lax`, contrôle de `Origin` (§3.6), aucun `GET` modifiant. Les jetons `Bearer` ne sont pas des identifiants ambiants : l'extension envoie `credentials: 'omit'`. |
| 4 | **CSRF de connexion** et interception du code. | `state` lié au cookie transitoire signé, PKCE (S256) pour tous les fournisseurs qui l'acceptent, `nonce` vérifié dans l'`id_token`. |
| 5 | **Invitation devinable, rejouée ou fuitée.** | 256 bits aléatoires ; seul le hash est stocké ; consommation atomique à usage unique ; expiration ; révocation ; restriction optionnelle à une adresse vérifiée. Le jeton voyage dans le fragment d'URL : absent des journaux du proxy et de l'en-tête `Referer`. `Referrer-Policy: no-referrer` sur `auth/*`. Limite de 10 essais par minute et par adresse sur `auth/invite/accept`. |
| 6 | **Jetons d'API en clair.** | Hash seul en base, affichage unique, préfixe pour les reconnaître, révocation, date de dernier usage, scope `capture` seulement. Jamais dans une URL. L'en-tête `Authorization` est masqué dans les journaux. Le jeton de service est en variable d'environnement ou en fichier 0600. Côté navigateur, le jeton remplace un mot de passe nginx qui ouvrait tout : un vol ne donne que l'envoi de captures. |
| 7 | **SSRF par l'`issuer`.** | L'`issuer` ne vient que d'`affut.toml` : ni la page Réglages, ni une requête, ni la base ne peuvent le fixer. https obligatoire (sauf `allow_http_issuer` vers `localhost`). Le document de découverte doit déclarer le même `issuer` et des points d'accès en https. Aucune redirection suivie ; délai de 5 s ; réponse limitée à 1 Mo ; clés (`jwks`) en cache 1 h, rechargées au plus une fois par minute sur un `kid` inconnu. |
| 8 | **Liens courts `a/{code}` énumérables** (environ 30 bits, dérivés de la clé d'annonce). | Le lien ne donne aucun accès : sans session il redirige vers la connexion avec `next=a/<code>`, que le code existe ou non, donc sans révéler son existence. Le code est validé (alphanumérique, 16 caractères au plus) avant d'entrer dans `next`. La page 404 n'est servie qu'à un membre connecté. |
| 9 | **Prise de compte par l'adresse e-mail** (fournisseur qui laisse saisir une adresse non vérifiée). | L'identité est le triplet (fournisseur, `iss`, `sub`), jamais l'adresse. L'adresse ne sert qu'à la restriction d'invitation, et seulement si elle est vérifiée (§3.1). Aucun rattachement automatique par adresse. |
| 10 | **Injection d'en-tête `Host` ou `X-Forwarded-*`.** | Toute URL absolue vient de `public_url`. Les en-têtes de proxy ne servent qu'à l'adresse du client, et seulement depuis `trusted_proxies` (lus par le serveur, uvicorn lancé avec `--no-proxy-headers`, §3.5 ; test `test_rate_limits_count_each_client_behind_the_same_proxy`). |
| 11 | **Élévation de privilège dans l'API.** | Politique déclarée pour chaque route et testée (`test_every_route_has_policy`, `test_viewer_cannot_write`). L'auteur d'une écriture vient de l'acteur. Garde du dernier propriétaire. Gestion des jetons interdite à un acteur authentifié par jeton. |
| 12 | **Mode de transition basique.** | Désactivé par défaut ; exige le secret du proxy ; limité à `api/capture` ; avertissement au démarrage ; date du dernier usage affichée pour savoir quand le couper. |
| 13 | **Force brute et saturation.** | Limite en mémoire par adresse sur `auth/*` et sur les échecs de jeton (20 par minute). Les exemples nginx et Caddy ajoutent une limite de débit. Tailles de corps déjà bornées (captures 3 Mo). |
| 14 | **XSS** (noms de membres, notes, textes d'annonces, glossaire). | Cookie de session `HttpOnly`. En-têtes sur toutes les réponses HTML : `Content-Security-Policy` (`default-src 'self'` ; scripts : `'self'` et l'hôte de MapLibre ; styles et polices : `'self'` et Google Fonts ; images : `'self' data: https:` ; connexions : `'self'` et l'hôte des tuiles ; `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`. Règle du glossaire du §8.2. Les pages capturées sont stockées en JSON et jamais servies en HTML. |
| 15 | **Secrets dans le dépôt ou les journaux.** | Secrets en variables d'environnement seulement ; `config show` les masque ; `.gitignore` couvre `var/`, `affut.toml`, `*.env`, `secret.key`, `service.token`. Le lien d'amorçage est écrit une fois, expire, et ne sert qu'une fois. |
| 16 | **Texte d'annonce hostile envoyé au modèle.** | Le modèle n'a aucun outil ; sa réponse est validée contre un schéma et rejetée sinon (comportement actuel, conservé pour le backend `api`). **Exception, backend `cli` avec photos** (enrichissement, type de photo) : la CLI `claude -p` ne reçoit une image que par son outil `Read` ; c'est le seul outil donné (`--tools Read`), autorisé seulement sous le dossier des photos de l'annonce en cours (`<photos>/<id>`, ou un dossier temporaire ne contenant que l'image pour le type de photo), qui est aussi le dossier de travail (`--allowedTools Read(/<dossier>/**)`, `--restricted`, `--permission-prompts none`) ; un dossier absent, relatif ou racine est refusé avant l'appel (`llm.read_scope`). Écriture, shell, réseau, sous-agents et recherche sur le disque sont refusés explicitement (`--disallowedTools`, `llm.CLI_DENIED_TOOLS`), avec ou sans photos. Test : `test_cli_read_tool_is_confined_to_the_photo_folder`. |

---

## 10. Hors périmètre de la v1

- Plusieurs foyers sur une installation ; offre hébergée ; facturation.
- Mot de passe local, second facteur propre à Affût, SAML, SCIM, authentification déléguée au proxy par en-tête de
  confiance. Le second facteur est celui du fournisseur SSO.
- Interface dans une autre langue que le français ; régions hors de France ; packs d'autres pays.
- Déplacement du code du pack `fr` dans un paquet séparé (v1 : données isolées, code désactivable).
- Publication de l'extension sur le Chrome Web Store ; autres navigateurs ; appairage de l'extension sans copier un
  jeton.
- Partage public d'une annonce : un lien court exige une session.
- Secrets de sources par membre : boîte d'alertes et jeton Jinka sont ceux du foyer, fixés au déploiement.
- Suppression définitive d'un membre et export de ses données : v1 = désactivation.
- Moyenne ou fusion de scores entre membres.
- Lancement de calculs depuis le processus web ; plusieurs processus web ; autre base que SQLite.
- Renommage des paquets Python (`appart`, `dash`) et du préfixe `appart.` du stockage du navigateur.
- Notifications par e-mail ou push.
- Retrait des clés `workplace` et `door_to_door` de `features.data`, de la table `profiles` et de `journey_cache` :
  conservées en v1, retirées en v2.

---

## Questions ouvertes

Aucune ne bloque les lots : chacune a une valeur retenue par défaut dans ce document.

| # | Question | Recommandation (retenue par défaut) |
|---|---|---|
| 1 | Avec quelle formule un visiteur voit-il les notes, puisqu'il n'en a pas ? | Il choisit un membre dans un sélecteur « Voir avec la formule de… », par défaut le propriétaire. Lecture seule. |
| 2 | Un visiteur lit-il les notes, les statuts et leurs auteurs ? | Oui, tout en lecture. Un invité à qui l'on veut cacher les notes n'est pas un cas de la v1. |
| 3 | Qui peut supprimer la note d'un autre membre ? | Son auteur et le propriétaire. Aujourd'hui : n'importe qui. |
| 4 | Peut-il y avoir plusieurs propriétaires ? | Oui, au moins un. Évite de perdre l'accès si un compte SSO disparaît. |
| 5 | Le parcours automatique demande-t-il deux déclarations (propriétaire dans les Réglages, puis chaque membre dans son extension) ou une seule ? | Les deux. Conséquence sur l'installation actuelle : après le passage à la 0.6.0, le parcours reste arrêté tant que le propriétaire n'a pas déclaré chaque site dans les Réglages et dans son extension. |
| 6 | Que publie le préréglage `idf` pour l'heure de pointe ? `routing/rush.toml` est calé sur les environs du lieu de travail du premier foyer. | Publier un multiplicateur uniforme. Le fichier calé reste une surcharge locale de l'installation actuelle, hors dépôt. |
| 7 | Le préréglage Apple peut-il être livré sans avoir été essayé (il exige un compte développeur payant) ? | Le livrer marqué « non testé » dans la documentation, couvert par les seuls tests avec faux fournisseur. |
| 8 | Durées de session : 30 jours au plus, 14 jours sans activité. | Garder ces valeurs ; elles sont réglables dans `affut.toml`. |
| 9 | Licence du code (relève du lot E, mais conditionne la publication). | AGPL-3.0-or-later si le but est d'empêcher une offre hébergée fermée ; MIT sinon. |
