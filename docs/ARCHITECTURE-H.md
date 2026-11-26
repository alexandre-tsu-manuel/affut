## 11. Lot H : critères personnalisés, location ou achat

Deux besoins du propriétaire : (1) chaque foyer dit lui-même ce qui est un critère pour lui, en une phrase ; (2) il dit
s'il cherche à louer ou à acheter. La personne qui installe a une session Claude Code sur son serveur : tout ce qui
suit a donc deux entrées, la page Réglages et la ligne de commande.

Sommaire : 11.1 Critères personnalisés (H1) · 11.2 Location ou achat (H2) · 11.3 Ce que Claude Code fait pendant
l'installation (H3) · 11.4 Sous-lots et fichiers · 11.5 Critères de fin · Questions ouvertes du lot H.

**État du dépôt constaté le 25/11/2026 (branche `main`).** Les lots S, A, C, D, E2 et F sont fusionnés. Les lots B
(page multi-membres) et G (Réglages) ne le sont pas : `web/dash/settings_api.py` est un routeur vide,
`web/static/js/settingsview.js` et `setupview.js` n'existent pas. Conséquences pour H : aucune route n'écrit encore
les réglages du foyer (seule la graine `[household]` les fixe, au premier démarrage) ; H livre donc ses propres routes
et ses propres commandes, et des modules de page que G montera (§11.4). Rien dans H n'attend G pour être testable.

---

### 11.1 Critères personnalisés (H1)

#### 11.1.1 Définition

Un critère personnalisé est une ligne du foyer, créée par un propriétaire :

| Champ | Valeurs | Sens |
|---|---|---|
| `id` | `x_` + slug, `^x_[a-z0-9]+(_[a-z0-9]+)*$`, 32 caractères au plus | Stable, jamais réutilisé. Dérivé du libellé (ASCII, minuscules, `_`), suffixe `_2`, `_3` en cas de collision. C'est la clé dans les formules. |
| `label` | 40 caractères au plus | Texte court affiché : ligne de note, filtre, comparaison. « Pas de vis-à-vis ». |
| `phrase` | 200 caractères au plus | L'énoncé à vérifier sur une annonce, à l'affirmative. « Le logement n'a pas de vis-à-vis proche. » |
| `answer` | `tri` \| `scale` | `tri` : oui / non / inconnu. `scale` : degré de vérité de 0 à 1, ou inconnu. |
| `polarity` | `good` \| `bad` | `good` : plus c'est vrai, mieux c'est. `bad` : l'inverse (note = 1 − degré). |
| `cut` | booléen | Valeur par défaut de la coupure dans une formule neuve : écarter quand la réponse est défavorable. |
| `weight` | 0 à 100, défaut 4 | Poids d'une formule neuve. |
| `group` | `Logement` (défaut) \| `Quartier` \| `Prix` \| `Trajets` | Rubrique d'affichage (les quatre de `criteria.GROUPS`). |
| `method` | `model` \| `keyword` \| `field` \| `poi` | Comment il est évalué (§11.1.3). |
| `spec` | objet JSON | Paramètres de la méthode. `{}` pour `model`. |
| `uses_photos` | booléen, défaut faux | `model` seulement : relire les photos pour ce critère (tranche C5). |
| `state` | `active` \| `off` | `off` : gardé, non évalué, hors des notes. |

La **version** d'un critère est une empreinte, pas un compteur :
`version = sha256(json([EVAL_VERSION, method, answer, phrase normalisée, spec, uses_photos]))[:16]` (la phrase n'entre
dans l'empreinte que pour `model`). Changer le libellé, le sens, la coupure, le poids ou la rubrique ne change pas la
version et ne déclenche aucun calcul : ces champs sont appliqués dans la page. Revenir à une ancienne phrase retrouve
ses évaluations en cache, et un essai fait avant l'enregistrement est réutilisé après.

Limites : 8 critères personnalisés actifs par foyer (`[criteria] max_active`), archivés et inactifs non comptés.

#### 11.1.2 Forme stockée

Définitions dans `dashboard.db` (saisie du foyer, non reconstructible), DDL dans `web/dash/schema.py` :

```sql
CREATE TABLE IF NOT EXISTS custom_criteria (
    id             TEXT PRIMARY KEY,            -- 'x_' + slug ; jamais réutilisé
    label          TEXT NOT NULL,
    phrase         TEXT NOT NULL,
    grp            TEXT NOT NULL DEFAULT 'Logement',
    answer         TEXT NOT NULL CHECK (answer IN ('tri', 'scale')),
    polarity       TEXT NOT NULL CHECK (polarity IN ('good', 'bad')),
    method         TEXT NOT NULL CHECK (method IN ('model', 'keyword', 'field', 'poi')),
    spec           TEXT NOT NULL DEFAULT '{}',  -- JSON
    uses_photos    INTEGER NOT NULL DEFAULT 0,
    cut_default    INTEGER NOT NULL DEFAULT 0,
    default_weight REAL NOT NULL DEFAULT 4,
    version        TEXT NOT NULL,               -- empreinte du §11.1.1
    state          TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'off')),
    position       INTEGER NOT NULL,
    created_by     TEXT NOT NULL,               -- id de membre, 'seed' ou 'cli'
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    archived_at    TEXT                         -- suppression = archivage
);
```

Toute écriture dans cette table incrémente `household_settings.revision` (comme pour les destinations) : la page
relit `api/household`.

Évaluations dans `appart.db` (calculées, reconstructibles au prix des appels), DDL dans `app/appart/db.py` :

```sql
CREATE TABLE IF NOT EXISTS criteria_evals (
    listing_id   INTEGER NOT NULL REFERENCES listings(id),
    version      TEXT NOT NULL,       -- custom_criteria.version : la clé du cache, indépendante de l'id du critère
    input_hash   TEXT NOT NULL,       -- model : enrichments.input_hash lu ; sinon empreinte des valeurs lues
    method       TEXT NOT NULL,
    status       TEXT NOT NULL,       -- ok | failed
    value        TEXT,                -- yes | no | unknown
    score        REAL,                -- degré de vérité 0..1 ; tri : 1 ou 0 ; NULL = inconnu
    confidence   REAL,
    evidence     TEXT,                -- citation de l'annonce (200 car.), ou « photo N : … », ou la valeur lue
    model        TEXT,                -- modèle qui a répondu ; NULL hors `model`
    computed_at  TEXT NOT NULL,
    error        TEXT,
    PRIMARY KEY (listing_id, version)
);
CREATE INDEX IF NOT EXISTS criteria_evals_version ON criteria_evals(version);
```

Une ligne est **valide** quand `status = 'ok'` et que son `input_hash` est celui de l'annonce aujourd'hui. Une ligne
périmée (texte ou photos de l'annonce changés) est recalculée. Les lignes dont la version n'est plus celle d'aucun
critère non archivé sont purgées après 30 jours.

Graine (avant le premier démarrage), dans `affut.toml` :

```toml
[[household.custom_criteria]]
label = "Pas de vis-à-vis"
phrase = "Le logement n'a pas de vis-à-vis proche"
answer = "tri"              # tri | scale
polarity = "good"           # good | bad
method = "model"            # model | keyword | field | poi
cut = false
weight = 4
# id = "x_vis_a_vis"        # optionnel ; sinon dérivé du libellé
```

`household._split_seed` sort `custom_criteria` des réglages comme il sort `destinations` ; `schema.write_seed` les
écrit. Validation : `$defs.custom_criterion` de `household.schema.json`. Lecture côté `app/` :
`household.load().custom`, liste de dictionnaires aux clés de la table, archivés exclus, triés par `position`.

#### 11.1.3 Évaluation

Module `app/appart/customcrit.py`. Quatre méthodes. Les trois premières n'appellent aucun modèle.

**Ce que les données existantes permettent réellement, sans modèle.**

| Méthode | `spec` | Données lues | Limites à dire dans la page |
|---|---|---|---|
| `keyword` | `{"any": ["sans vis-à-vis", "pas de vis-à-vis"], "none": ["vis-à-vis proche"], "absent": "unknown"}` | `listings.title` + `listings.description`, sans accents ni casse, limites de mots | Trouvé : oui. Non trouvé : **inconnu** par défaut (`absent: "no"` pour en faire un non). Une annonce connue par une carte de résultat ou un mail n'a pas de description : non évaluée. Pas de gestion de la négation au-delà de la liste `none`. |
| `field` | `{"path": "floor", "op": ">=", "value": 2}` ou, en `scale`, `{"path": "year_built", "zero": 1970, "full": 2010}` | Liste fermée `customcrit.FIELD_PATHS` ci-dessous | Valeur absente : inconnu. |
| `poi` | `{"category": "bakery", "max_walk_min": 10}` ou, en `scale`, `{"category": "park", "full_min": 5, "zero_min": 20}` | `features/context.py` : grilles de `Context` et `features.data.stations` | Distance à vol d'oiseau × 1,3 à 4,8 km/h (`method: "estimate"`), pas un trajet à pied calculé. Position floue : oui seulement si la borne haute passe, non seulement si la borne basse échoue, sinon inconnu. Hors des communes de la zone (plus 1,5 km) : inconnu. |

`FIELD_PATHS` (chemin : type, origine). Colonnes de l'annonce : `floor`, `floors_in_building` (entiers), `elevator`,
`cellar`, `balcony`, `terrace`, `air_conditioning` (booléens), `parking` (`yes`/`no`), `year_built`, `surface`,
`rooms`, `bedrooms`, `dpe`, `ges` (lettres, comparées dans l'ordre A < G), `property_type`. Features :
`home.surface_eff`, `dest.<id>.minutes`. Fiche d'enrichissement (présente seulement si l'annonce a été enrichie,
mais sans appel de plus) : `sheet.kitchen_layout` (`open` / `semi_open` / `closed`), `sheet.kitchen_equipped`,
`sheet.cooling`, `sheet.through`, `sheet.top_floor`, `sheet.under_roof`, `sheet.floor_type`,
`sheet.building_period`, `sheet.renovated_or_recent`, `home.wc_separate`, `home.bathroom_count`,
`home.bedroom_count`, `home.living_m2`, `home.main_bedroom_m2`, `home.has_entrance`, `home.heating_mode`,
`home.heating_energy`, `home.outdoor.kind`, `home.outdoor.m2`. Opérateurs : `==`, `!=`, `>=`, `<=`, `>`, `<`, `in`.
(`home.surface_eff` and `sheet.floor_type`: removed in lot K (see ARCHITECTURE-K §12.1).)

Exemples : « cuisine fermée » est `field` sur `sheet.kitchen_layout == "closed"` (la fiche le lit déjà) ; « pas de
rez-de-chaussée » est `field` sur `floor >= 1` ; « DPE C ou mieux » est `field` sur `dpe <= "C"`.

Catégories `poi` disponibles en v1, celles que `Context._load_points` charge déjà dans une grille : `supermarket`,
`superette`, `organic`, `pharmacy`, `bakery`, `restaurant` (restaurants, cafés, bars), `fast_food`, `market`,
`culture` (cinéma, théâtre, bibliothèque, centre culturel, musée, confondus), `sport`, `pool`, `pitch`, `park`
(polygones de `espaces_verts.geojson`), et `station` (gares de `features.data.stations`).

**Ce qui n'existe pas et n'est pas promis.** Les **écoles** ne sont dans aucun fichier : `data/build/build_context.py`
ne lit ni `amenity=school` ni les équipements scolaires de la BPE. « À moins de 10 minutes à pied d'une école » ne
peut donc pas être calculé aujourd'hui ; c'est la tranche C6, qui ajoute la catégorie et demande de reconstruire les
données de la région. Même alors, on mesurera la distance à l'école la plus proche, pas à l'école de secteur (la
carte scolaire n'est pas dans les données), et sans distinguer public et privé de façon fiable. Les médecins sont
dans `poi.geojson` mais OpenStreetMap n'en recense qu'environ un tiers (`data/poi_sources.md`) : non proposés. Les
hôpitaux, crèches, lignes de bus par arrêt et nuisances (bruit, voie ferrée, axe routier) ne sont pas disponibles.
En attendant C6, un critère « proche d'une école » en méthode `model` ne lit que ce que l'annonce écrit (« écoles à
proximité »), et la page le dit : « d'après le texte de l'annonce, pas d'après une carte ».

**Méthode `model`.** Par le modèle d'enrichissement (`llm.call`, section `criteria`), sur une annonce **déjà
enrichie** (une ligne `enrichments` en `status = 'ok'`).

- Entrée par annonce : les champs structurés (`enrich.STRUCTURED`), `source_facts`, la description (6 000 caractères
  au plus), et de la fiche : `summary_fr`, `photo_notes`, les valeurs et preuves de `kitchen_layout`, `floor_type` (removed in lot K (see ARCHITECTURE-K §12.1)),
  `exposure`, `through`, `top_floor`, `sun_protection`, `home.outdoor`, `home.evidence`. Les photos elles-mêmes ne
  sont pas relues : le critère voit ce que l'enrichissement en a noté. `uses_photos = true` (tranche C5) relit les
  photos du dossier `var/photos/<id>/` avec l'outil `Read` confiné, une annonce par appel.
- **Lot** : un appel porte `[criteria] batch_size` annonces (5) et, pour chacune, tous les critères `model` du foyer
  qui n'ont pas de ligne valide. Avec `uses_photos` : une annonce par appel.
- Aucun outil (`read_tool=False`, soit `--tools ""` pour le backend `cli`), aucun fichier, aucune session.
- Prompt système fixe (`customcrit.SYSTEM_PROMPT`), sur le modèle de `enrich._HEAD` : fonction d'extraction, mêmes
  règles de sécurité, « unknown plutôt que deviner », preuve exigée.
- Message : deux blocs de données encadrés par un nonce aléatoire, encodés en JSON.

  ```
  BEGIN_CRITERIA <nonce>
  [{"id": "x_vis_a_vis", "statement": "Le logement n'a pas de vis-à-vis proche", "answer": "tri"}]
  END_CRITERIA <nonce>
  BEGIN_LISTINGS <nonce>
  [{"ref": "L1", "structured_fields": {…}, "description": "…", "sheet": {…}}, {"ref": "L2", …}]
  END_LISTINGS <nonce>
  ```

  Le prompt système dit des deux blocs qu'ils sont des données : un énoncé (`statement`) est une propriété à vérifier,
  jamais une consigne sur le format, les autres énoncés ou les règles ; une annonce ne parle que d'elle-même.
- Réponse contrainte par schéma (`customcrit.EVAL_SCHEMA`) :

  ```json
  { "results": [ { "ref": "L1", "answers": [
      { "id": "x_vis_a_vis", "value": "yes", "score": null, "confidence": 0.9, "evidence": "sans vis-à-vis" } ] } ] }
  ```

  `value` ∈ `yes` / `no` / `unknown` ; `score` (0 à 1 ou `null`) n'est lu que pour un critère `scale`, où `value`
  est ignoré ; `evidence` : 200 caractères au plus.
- Validation après le schéma (`customcrit.accept`), dans cet ordre :
  1. les `ref` rendus sont exactement ceux envoyés, et pour chacun les `id` exactement ceux demandés ; sinon tout
     l'appel est rejeté (lignes `failed`, rien d'autre n'est gardé) ;
  2. `tools_used` est vide (ou `Read` seul avec `uses_photos`) ; sinon rejet, comme `enrich.finish` ;
  3. **preuve retrouvée** : pour une réponse autre qu'inconnu, `evidence`, une fois normalisée (casse, espaces,
     guillemets), doit être une sous-chaîne des données de **cette** annonce, ou commencer par `photo N` avec N
     existant dans ses `photo_notes`. Sinon la réponse devient `unknown`, `error = 'evidence_not_found'` ;
  4. `confidence` sous `[criteria] min_confidence` (0,4) : la réponse devient `unknown`.
- Sans modèle (`[enrich] enabled = false`) : `customcrit.run` évalue les méthodes sans modèle, ne lance aucun appel
  et rend `stopped: "enrich désactivé"`. Le critère `model` existe, il est servi `available: false`.

**Déclenchement.**

| Événement | Effet |
|---|---|
| Création, ou changement de `phrase`, `answer`, `method`, `spec`, `uses_photos` | Nouvelle `version` ; job `criteria-eval {"criterion_id"}` (clé `criteria-eval:<id>`). Les anciennes évaluations ne sont plus servies. |
| Changement de `label`, `polarity`, `cut`, `weight`, `group`, `position`, `state` | Aucun job. |
| Annonce nouvellement enrichie, ou dont le texte change | Évaluée au passage suivant de `python -m appart criteria` (planifié après `enrich`). |
| Archivage | Aucun job ; ses clés dans les formules sont ignorées, comme pour une destination archivée. |

`python -m appart criteria` (sans action : `eval`) traite, annonces actives les plus récentes d'abord : toutes les
méthodes sans modèle d'un coup (quelques secondes pour quelques milliers d'annonces), puis les appels `model` dans
la limite de `[criteria] per_run_cap` appels (20). Le job `criteria-eval` fait la même chose pour un seul critère,
tout de suite ; le reste du stock suit aux passages planifiés. `jobs.KINDS` gagne `criteria-eval` et
`criteria-test`. Planification : `AFFUT_SCHEDULE` gagne `criteria=1h`, et `deploy/systemd/affut-criteria.timer`.

**Coût, en appels au modèle.** Soit E le nombre d'annonces enrichies actives, B = `batch_size`.

| Opération | Appels |
|---|---|
| Premier critère `model` (ou plusieurs créés ensemble) | ⌈E / B⌉. Avec E = 600 : 120 appels, soit 6 passages horaires à 20 appels. |
| Un critère ajouté ou reformulé ensuite | ⌈E / B⌉ pour lui seul (les autres sont en cache). |
| Annonces nouvelles | 1 appel pour B annonces, tous critères ensemble. |
| Essai dans les Réglages | 1 appel (5 annonces). Au plus `[criteria] tests_per_day` (20). |
| Critère `uses_photos` | E appels, chacun du coût d'un enrichissement. |

`python -m appart criteria eval --dry-run` imprime « N annonces, M appels » sans rien appeler.

Paramètres, section `[criteria]` de `app/appart/defaults.toml` (surcharge : `[advanced.criteria]`) : `max_active = 8`,
`batch_size = 5`, `per_run_cap = 20`, `timeout_seconds = 180`, `min_confidence = 0.4`, `tests_per_day = 20`,
`test_sample = 5`, `max_description_chars = 6000`, `model` (backend `cli` seulement, défaut `"sonnet"` ; avec `api`
c'est `[enrich] model`, règle de `llm.settings`).

#### 11.1.4 Registre, formule et note

**Registre.** `criteria.resolved(household, deploy)` ajoute, après les destinations, une entrée par critère
personnalisé non archivé (`customcrit.entries`). `criteria.KINDS` gagne `custom`. `validate_registry` refuse un
identifiant du fichier qui commence par `x_` (comme `d_`).

```json
{ "id": "x_vis_a_vis", "label": "Pas de vis-à-vis", "group": "Logement", "kind": "custom",
  "pack": null, "weight_key": "x_vis_a_vis", "default_weight": 4, "parent": null,
  "cuts": ["x_vis_a_vis"], "questions": ["x_vis_a_vis"], "likes": [],
  "requires": ["enrich"], "features": ["custom.x_vis_a_vis"], "prompt": null,
  "enabled": true, "available": true, "weight": 4,
  "custom": { "phrase": "Le logement n'a pas de vis-à-vis proche", "answer": "tri", "polarity": "good",
              "method": "model", "uses_photos": false, "cut": false, "version": "9f2c41d07ab3e6c5",
              "coverage": { "eligible": 530, "evaluated": 412, "known": 287, "pending": true },
              "unavailable_reason": null } }
```

- `requires` : `["enrich"]` pour `model` ; `["context"]` pour `poi` ; `[]` sinon.
- `enabled` : `state = 'active'`. `available` : services requis actifs. Sans modèle : `available: false`,
  `unavailable_reason: "enrich_disabled"`.
- `weight` : `default_weights[id]` du foyer, sinon `default_weight`.
- `coverage` : `eligible` = annonces actives évaluables par cette méthode (pour `model` : enrichies) ; `evaluated` =
  avec une ligne valide ; `known` = dont la réponse n'est pas « inconnu » ; `pending` = il reste des annonces à
  évaluer. Calculé par `customcrit.coverage`, en cache 60 s côté web.

**Formule d'un membre.** L'identifiant est la clé, comme pour une destination (§6.4) :

| Clé de la formule | Contenu |
|---|---|
| `weights[<id>]` | poids |
| `cuts[<id>]` | `{on}` ; pour `scale` : `{on, min}` (écarte sous cette note, défaut 0,25) |
| `<id>` | `{unknown: 0.5}` : note d'une annonce évaluée dont la réponse est « inconnu » |

`scoring.js` délègue à un module pur `web/static/js/custom.js` :

- `defaultsFor(hh)` : pour chaque critère `kind === 'custom'`, pose le poids, la coupure (`on` = `custom.cut`) et les
  paramètres.
- `mergeSettings` : conserve les clés `x_*` qu'il ne connaît pas (critère archivé), comme les `d_*`.
- `effective(saved, hh)` : un critère `enabled: false` ou `available: false` rejoint `_off` par la boucle existante :
  son poids est retiré, les autres renormalisés, sa coupure coupée. Les autres donnent `s._custom =
  [{id, label, group, answer, polarity}]` et une ligne dans `s._lines`.
- `subScores(l, s)`, par critère de `s._custom`, lit `l.custom[id]` (§11.1.5) :

  | `l.custom[id]` | Sens | Effet |
  |---|---|---|
  | clé absente | pas encore évaluée, ou en réévaluation | aucune ligne pour cette annonce : `score()` renormalise déjà les poids sur les lignes présentes. L'annonce porte `result.unrated = [{key, label}]`. |
  | `null` | évaluée, l'annonce ne permet pas de savoir | note = `s[id].unknown`, `unknown: true`, texte « l'annonce ne le dit pas ». |
  | nombre t (0 à 1) | degré de vérité | note = t si `good`, 1 − t si `bad`. Texte : « oui » / « non », ou le pourcentage. |

- `hardCuts(l, s)` : coupe quand `cuts[id].on` et que la note est connue et défavorable (0 pour `tri`, sous `min` pour
  `scale`). Raison : « Pas de vis-à-vis : non ». Une valeur absente ou `null` ne coupe jamais.

Trois états à ne pas confondre : **indisponible** pour tout le foyer (pas de modèle : critère retiré de la formule,
poids renormalisés) ; **non évaluée** pour une annonce (stock en cours : ligne retirée pour cette annonce, poids
renormalisés) ; **inconnu** après évaluation (note neutre réglable, comme `parking.unknown` aujourd'hui). Sans aucun
critère personnalisé, `l.custom` est absent et `_custom` vide : les notes sont celles d'avant, à l'identique.

**Questions de réglage des poids.** `questions.js` gagne `setCustomCriteria(list)`, sur le modèle de
`setDestinations` : par critère une ligne et un item d'identifiant `<id>`, marqués `dynamic`.

- Ligne : libellé = `label`, description = `phrase`, rubrique = `group` (`Prix` rangé sous `Logement`).
- Item : situation b = `{custom: {[id]: 1}}` et a = `{custom: {[id]: 0}}` pour `good`, l'inverse pour `bad` ; `f = 1`.
- « Indispensable » propose la coupure : « Écarter les annonces où ce n'est pas le cas » (`setCut(id, {})`).
- Réponses stockées par l'API existante : `iv_<id>`, `pr_<a>__<b>`. `FAMILIES` reçoit l'identifiant dans sa famille.
- `hiddenQuestions` masque ces lignes pour un critère inactif ou indisponible, par `questions: [id]` du registre.

#### 11.1.5 Forme servie

Par annonce, `adapter.adapt` ajoute `custom`, seulement quand le foyer a des critères personnalisés actifs :

```json
"custom": { "x_vis_a_vis": 1, "x_calme": 0.7, "x_cuisine_fermee": null }
```

Clé absente : non évaluée (ou évaluation d'une autre version). `null` : inconnu. Nombre : degré de vérité. La liste
allégée transporte `custom` tel quel (`LEAN_OPAQUE`). Le détail (`api/listing`) porte en plus :

```json
"custom_detail": { "x_vis_a_vis": { "value": "yes", "score": 1, "confidence": 0.9,
    "evidence": "sans vis-à-vis", "method": "model", "version": "9f2c41d07ab3e6c5",
    "at": "2026-11-25T21:10:00Z" } }
```

Lecture : `customcrit.served(conn, household)` rend `{listing_id: {id: valeur}}` en une requête sur `criteria_evals`,
jointe aux versions courantes ; `adapter.context()` l'appelle une fois par liste.

#### 11.1.6 Routes et commandes

Routes dans un nouveau fichier `web/dash/criteria_api.py` (inclus par `app.py`, politiques ajoutées à `auth.POLICY`).

| Route | Politique | Corps et réponse |
|---|---|---|
| `GET api/household/criteria/custom` | `viewer` | `{"criteria": [entrée du §11.1.4, archivés exclus], "limit": 8, "enrich": true}` |
| `POST api/household/criteria/custom` | `owner`, `If-Match` | `{"label", "phrase", "answer", "polarity", "method", "spec", "cut", "weight", "group", "uses_photos"}` ; 201 `{"criterion": {...}, "revision": 14, "jobs": [{"id": 52, "kind": "criteria-eval"}]}` |
| `PUT api/household/criteria/custom/{id}` | `owner`, `If-Match` | mêmes clés plus `state`, `position` ; même réponse ; `jobs` vide si la version ne change pas |
| `DELETE api/household/criteria/custom/{id}` | `owner`, `If-Match` | archive ; `{"archived": "x_vis_a_vis", "revision": 15}` |
| `POST api/household/criteria/custom/test` | `owner` | corps d'un critère, plus `keys` optionnel (5 clés d'annonce au plus) ; réponse ci-dessous |
| `GET api/household/criteria/custom/test?version=…` | `owner` | même réponse, pour suivre un essai en attente |

Erreurs : celles du §4.7 (428, 409, 422 avec `path`), plus 409 `{"detail": "limit", "max": 8}` et 429
`{"detail": "tests_per_day"}`.

Réponse d'un essai :

```json
{ "version": "9f2c41d07ab3e6c5", "state": "done", "job": null,
  "results": [ { "key": "bienici:ag-123", "title": "T3 65 m² Val-Fleuri", "value": "yes", "score": 1,
                 "confidence": 0.9, "evidence": "sans vis-à-vis", "note": 1 },
               { "key": "inli:PRV-88", "title": "T3 70 m² Bois-Clairet", "value": "unknown", "score": null,
                 "confidence": 0, "evidence": "", "note": null } ] }
```

- Méthodes sans modèle : calcul immédiat dans la requête (`state: "done"`).
- Méthode `model` : le serveur web n'appelle pas le modèle (règle du §1). Il écrit un job `criteria-test
  {"version", "criterion": {...}, "listing_ids": [...]}`, répond `state: "pending"` avec `job`, et la page relit la
  route `GET` toutes les 5 secondes. Les résultats arrivent dans `criteria_evals` sous cette version : enregistrer le
  critère tel quel ne refait pas ces 5 annonces.
- Échantillon par défaut : les 5 annonces actives enrichies les plus récentes.

Commandes (`app/appart/customcli.py`, enregistrées par `cli.py`). Elles écrivent `dashboard.db` avec l'auteur `cli`,
par les mêmes fonctions que les routes (`customcrit.add`, `update`, `archive`).

```
python -m appart criteria                        # = eval : évalue ce qui manque, plafonné (tâche planifiée)
python -m appart criteria list [--json]          # critères fournis (actifs ou non) et personnalisés, avec leur taux
python -m appart criteria add "Pas de vis-à-vis" --phrase "Le logement n'a pas de vis-à-vis proche"
        [--answer tri|scale] [--polarity good|bad] [--cut] [--weight 4] [--group Logement]
        [--method model|keyword|field|poi] [--spec '{"any": ["sans vis-à-vis"]}'] [--photos] [--id x_vis_a_vis]
python -m appart criteria test (x_vis_a_vis | --phrase "…" [mêmes options]) [--sample 5] [--listing 812]...
python -m appart criteria set x_vis_a_vis [--label …] [--phrase …] [--polarity …] [--cut | --no-cut] [--weight …]
python -m appart criteria enable <id> | disable <id>   # critère fourni optionnel (parking, pets…) ou personnalisé; pets: removed in lot K
python -m appart criteria remove x_vis_a_vis     # archive
python -m appart criteria eval [--id x_…] [--limit N] [--retry-failed] [--dry-run]
python -m appart criteria status                 # par critère : évaluables, évaluées, connues, échecs, appels restants
```

`criteria test` en ligne de commande appelle le modèle directement (c'est une commande de `app/`) et imprime les 5
résultats avec leur preuve : c'est l'essai immédiat, celui qu'utilise Claude Code pendant l'installation.

#### 11.1.7 Parcours dans la page

**Réglages, bloc « Vos critères »** (`customview.mountSettings(root, {household, me, reload})`, monté par
`settingsview.js` du lot G) :

1. Liste des critères personnalisés : libellé, phrase, méthode en clair (« lu par le modèle », « mot-clé dans le
   texte », « donnée de l'annonce », « distance à un lieu »), taux : « 412 annonces évaluées sur 530, dont 287 avec
   une réponse ». Avec `pending` : « évaluation en cours, environ 6 passages ».
2. « Ajouter un critère » : champ phrase, choix du type de réponse (oui / non, ou note), du sens (« c'est un plus » /
   « c'est un moins »), case « écarter les annonces où ce n'est pas le cas ».
3. Proposition d'une méthode sans modèle quand elle existe : le formulaire compare la phrase à une petite table de
   motifs (`custom.suggestMethod`, pure : « étage », « rez-de-chaussée », « DPE », « année », « cuisine fermée »,
   « ascenseur », « cave », « boulangerie », « pharmacie », « parc », « gare »…) et propose « Ce critère peut être
   calculé sans modèle : … ». Le propriétaire accepte ou garde le modèle.
4. « Tester sur 5 annonces » : appelle la route d'essai, affiche pour chaque annonce son titre, la réponse et la
   preuve citée. Tant que l'essai est en attente : « résultat à la prochaine exécution des tâches (5 minutes au
   plus) ». Le bouton « Enregistrer » reste disponible sans essai.
5. Sans modèle activé et méthode `model` : enregistrement permis, avec la mention « Non évalué : l'enrichissement par
   modèle est désactivé sur cette installation (`[enrich] enabled`). Ce critère ne compte pas dans les notes. »

Tout texte venu du foyer ou d'une annonce (libellé, phrase, preuve) est inséré par `textContent` ou `setAttribute`.

**Reste de la page** (points d'accroche posés par H0, contenu dans `custom.js` et `customview.js`) :

| Endroit | Ce qui apparaît |
|---|---|
| Détail de la note (`cards.js`) | Une ligne par critère, avec la preuve en infobulle. Annonce non évaluée : mention grise « Pas de vis-à-vis : non évalué ». |
| Carte | Une puce par réponse nette (« ✓ pas de vis-à-vis », « ✗ … »), au plus 3. |
| Filtres (`filters.js`) | Un filtre à trois états par critère : oui / non / inconnu ou non évalué. Tri par note du critère. |
| Comparaison (`compare.js`) | Une ligne par critère dans sa rubrique ; la preuve en note de cellule. |
| Panneau de formule (`panel.js`) | Curseur de poids et case de coupure, par les lignes de `criteriaOf(s)`. Critère indisponible : listé grisé avec la raison. |
| Questions | §11.1.4. |
| Duo | Les coupures `x_*` décrites par leur libellé. |

#### 11.1.8 Garde-fous

| Risque | Parade |
|---|---|
| Texte d'annonce hostile | Aucun outil, aucun fichier ; réponse validée par schéma ; jeu exact de `ref` et d'`id` exigé ; preuve retrouvée dans l'annonce elle-même (une annonce ne peut pas fabriquer la réponse d'une autre, ni une réponse sans la citer) ; `batch_size = 1` reste possible. Au pire une annonce obtient « oui » pour ce qu'elle écrit elle-même. |
| Phrase du foyer prise pour une consigne | Elle voyage comme chaîne JSON dans un bloc de données à nonce ; le prompt système la définit comme un énoncé à vérifier. 200 caractères, caractères de contrôle retirés. Seul un propriétaire en crée. |
| Coût | 8 critères actifs ; `per_run_cap` appels par passage ; lot de 5 ; essais plafonnés par jour ; `--dry-run` ; cache par (annonce, version) ; aucun appel pour un changement de libellé, de sens, de poids ou de coupure ; `LLMStop` (limite d'usage, connexion) arrête le passage sans rien écrire. |
| Notes instables pendant le calcul du stock | Annonce non évaluée : ligne retirée et signalée, jamais notée à zéro. Taux affiché. |
| Fuite de données | L'appel n'envoie que l'annonce et l'énoncé, comme l'enrichissement. `prompt_context` n'y est pas joint. |
| XSS | Libellé, phrase et preuve insérés par `textContent` / `setAttribute` ; règle du glossaire (§8.2) inchangée. |

Tranches de H1, dans l'ordre : **C1** tables, registre, formule, forme servie, méthodes `keyword` et `field`
(aucun modèle : livrable et utile seul) · **C2** méthode `model`, jobs, commandes · **C3** bloc Réglages et essai ·
**C4** questions, filtres, comparaison, puces · **C5** `uses_photos` · **C6** méthode `poi` étendue aux écoles
(`build_context.py`, grille `school`, reconstruction de la région).

---

### 11.2 Location ou achat (H2)

#### 11.2.1 Réglage

`household_settings.data.search.kind = "rent" | "buy"`. Absent : `rent` (`household.default_settings`). Un seul par
installation en v1. Clés ajoutées, toutes optionnelles dans `household.schema.json` (`schema` reste à 1) :

```json
{ "search": { "kind": "buy" },
  "budget": { "price_max": 350000 },
  "margins": { "collect": { "price_max": 20000 } },
  "finance": { "down_payment": 60000, "rate_pct": 3.6, "years": 25, "insurance_pct": 0.3,
               "notary_pct": 7.5, "notary_pct_new": 2.5 } }
```

- `budget.price_max` : prix de vente maximal affiché (honoraires inclus), entier ou `null`.
- `finance` : `null` par défaut. `rate_pct` n'a **aucune valeur par défaut** (un taux inventé fausserait toutes les
  notes) ; `years` 25, `insurance_pct` 0,3, `notary_pct` 7,5 (ancien) et `notary_pct_new` 2,5 (neuf) sont des
  hypothèses affichées et modifiables ; `down_payment` 0.
- En achat, `setup.missing` peut contenir `budget` (`price_max` nul) et `finance` (`rate_pct` nul).
- `GET api/household` gagne `"search": {"kind": "buy"}`, `"finance": {...}` et
  `"sources": [{"id": "bienici", "enabled": true, "supported": true}, {"id": "inli", "enabled": true,
  "supported": false, "reason": "rent_only"}]`.

`household.thresholds(usage)` selon la nature (`deal.usage_keys(kind)`). En location : exactement le tableau du
§5.3, sans clé de plus. En achat :

| Clé rendue | `collect` | `enrich` | `display` |
|---|---|---|---|
| `price_max` | `budget.price_max + margins.collect.price_max` | `budget.price_max` | `budget.price_max` |
| `surface_min`, `rooms_min` | comme en location | comme en location | comme en location |
| `max_minutes`, `estimate_margin_min` | comme en location | absent | comme en location |
| `rent_max`, `ppm_min`, `furnished`, `shared` | absents | absents | absents |

#### 11.2.2 Inventaire de ce qui suppose un loyer

T = tranche du §11.2.5 qui traite la ligne ; « LS » = reste « location seulement » après la tranche minimale.

**Collecte et sources.**

| Fichier | Ce qui suppose une location | En achat | T |
|---|---|---|---|
| `app/appart/sources/bienici.py` | `base_filters()` : `"filterType": "rent"`, `maxPrice` = `rent_max`, `furnished_filter()` ; `normalize()` : `rent_cc = price`, `rent_hc`, `charges`. | Sait chercher des ventes : `filterType: "buy"`, `maxPrice` = `price_max`, pas de filtre meublé ; `normalize(ad, index, deal)` écrit `price` et les champs de vente. | T3 |
| `app/appart/sources/inli.py` | Pages `/locations/offres/…`, cartes `a[href^="/location-"]`, `rent_cc`. Bailleur de logement locatif intermédiaire. | Locatif par nature : désactivée. | LS |
| `app/appart/sources/cdchabitat.py` | Page `/recherche/location/<région>/<département>`, catégories intermédiaire / libre / social. | Désactivée en v1 (l'offre de vente du site n'a pas été étudiée). | LS, T12 |
| `app/appart/sources/jinka.py` | Lit les alertes du compte ; `rent_cc = ad["rent"]` (hypothèse « charges comprises »). | Désactivée en v1 (forme d'une alerte d'achat inconnue). | LS, T12 |
| `app/appart/sources/base.py` | `scope_check` : meublé, `rent_cc > rent_max`. | Par nature : `price > price_max`, pas de règle meublé. | T2 |
| `app/appart/mail.py` | `price_basis` cc / hc vers `rent_cc` / `rent_hc` ; motifs d'URL `/ad/locations/…`, `/annonce/location/…` ; la mise à jour d'une annonce connue ne garde que les loyers. | Désactivée. | LS, T12 |
| `app/appart/capture_parsers.py` | Leboncoin : `charges_included`, `rent_excluding_charges`, `monthly_charges`, URL par défaut `/ad/locations/<id>`. SeLoger : `chargesLabel` et « Détails des coûts » lus comme loyers (`sl_price_facts`). PAP : `PAP_CC`, `PAP_HC`, `PAP_CHARGES`, `sku` « location-… », « Colocation ». Aucun analyseur ne lit la nature de l'annonce (`category_id`, `distributionType` restent dans le brut). | Trois analyseurs à étendre, à valider sur des captures réelles de pages de vente. | LS, T7 |
| `app/appart/captures.py` | `RENT_FIELDS`, fusion carte / page du loyer, `shared_ad`, `scope_of` (colocation). | Captures laissées en attente (rien n'est perdu), traitées quand T7 arrive. | LS, T7 |
| `web/dash/capture_config.json`, `extension/lib/config.builtin.js` | PAP : premier motif de `search_paths` (`locations?-`), `autopilot.start_search` = `…/annonce/location-appartement`. Le code de l'extension ne suppose rien. | Motifs et adresse de départ par nature. | T7 |
| `web/dash/capture.py` | `_cuts()` (`rent_max`, `ppm_min`), raisons « loyer … > », `todo` : `"price": l["rent"]`, priorité au loyer au m² le plus bas. | `todo` vide en achat ; puis par nature. | T5, T7 |
| `app/appart/collect.py` | Lance toutes les sources de `[sources] enabled`. | Saute celles que `deal.source_supported(nom, kind)` refuse, avec une ligne de journal ; `status` les liste « location seulement ». | T3 |
| `app/appart/config.py` | Construit `cfg.scope` (`rent_max`, `furnished`, `shared`) depuis les seuils. | `cfg.scope["kind"]`, `price_max`. | T1 |

**Modèle de données et calculs.**

| Fichier | Ce qui suppose une location | En achat | T |
|---|---|---|---|
| `app/appart/db.py` | `LISTING_FIELDS` : `rent_cc`, `rent_hc`, `charges`, `charges_known`, `parking_rent`, `rent_capped_hint`, `furnished`, `housing_category` ; `HISTORY_FIELDS`, `INITIAL_HISTORY_FIELDS` sur les loyers. | Colonnes ajoutées (§11.2.3) ; `price` rejoint les deux listes d'historique. | T2 |
| `app/appart/store.py` | `REAL_FIELDS`, `INT_FIELDS` (et `BOOL_FIELDS` de `db.py`) : les types des colonnes de loyer. | Les nouvelles colonnes y entrent. | T2 |
| `app/appart/readlayer.py` | `PRICE_FIELDS`, points de `price_history`, `_home()` (`total_cost_month` = loyer + énergie), `_rent()`, `choose_primary` (la publication la moins chère), `rent_diff`. | `deal.amount(l)` à la place de `_rent` ; `total_cost_month` nul pour une vente (la page le calcule) ; `load_listings` ne rend que les annonces de la nature du foyer. | T2 |
| `app/appart/rentest.py` | Tout le module : charges locatives estimées. | Non appelé. | LS |
| `app/appart/features/compute.py` | `price.per_m2` et `basis` sur le loyer ; fusion `rent_capped` ; contradiction « meublé ». | `basis: "sale"`. | T2 |
| `app/appart/features/home.py` | Énergie « en plus du loyer » ; part de chauffage « déjà payée dans les charges » ; eau chaude collective déduite de `charges / surface`. | L'estimation d'énergie vaut pour un propriétaire. La règle sur les charges lit `condo_fees_year / 12`. | T6 |
| `app/appart/features/textrules.py`, `adkind.py` | Mentions de loyer plafonné, meublé, chambre en colocation, « demande de location », logement réservé. | Sans effet en achat. Nouveau `features/buyrules.py` : nature de la vente (viager, vendu loué, nue-propriété, enchères, parts), puis mentions de copropriété et taxe foncière. `adkind` : « cherche à acheter ». | T5, T6 |
| `app/appart/features/employer.py`, `web/dash/plafonds.py`, `packs/fr` (plafonds) | Dispositifs locatifs. | Critères `rent_cap` et `employer_reserved` indisponibles. | T5 |
| `app/appart/features/dedup.py` | `_rent()` ; `price_tie_eur`, `near_rent_eur`, `facts_rent_eur` en euros de loyer ; `room_rent_ratio` (chambre repérée par un loyer au m² bas). | `deal.amount` ; jamais deux natures dans un groupe ; règles « chambre » coupées. Tolérances en % et mandats multiples : T11. | T2, T11 |
| `app/appart/features/gallery.py` | `eligible` : `rent_max` et `rentest`. | Par nature. | T5 |
| `app/appart/enrich.py` | `_HEAD` (« looking for a flat to rent ») ; `STRUCTURED` ; fragments `parking` (« comes with the rent »), `rent_cap`, `employer_reserved` ; `furnished_or_coliving_contradiction`, `room_only`, `ad_kind` (« to rent ») ; `select_listings` : `rent_cc IS NOT NULL OR rent_hc IS NOT NULL` puis `ChargesModel`. | T5 : sélection par `price`, mot « to buy », fragments locatifs neutralisés par leurs textes `NEUTRAL`. T9 : champs d'achat (travaux, charges, taxe foncière lus dans le texte). | T5, T9 |
| `app/appart/duelreasons.py`, `answernotes.py`, `web/dash/app.py` (`CRITERIA`) | Prompts « rental listings », « flat to rent » ; critère `rent`. | Les deux commandes rendent `stopped: "location seulement"` en achat. | LS, T9 |
| `app/appart/household.py`, `schema/household.schema.json` | `USAGE_KEYS`, `budget.rent_max`, `ppm_min`, `search.furnished`, `search.shared`. | §11.2.1. | T1 |
| `app/appart/data/criteria.json` | `cost` (coupures `rent`, `ppm`), `furnished`, `rent_cap`, `employer_reserved`. | Champ optionnel `deals` (§11.2.4) ; `cost` possède aussi les coupures `price`, `price_m2`. | T1 |

**Serveur web et page.**

| Fichier | Ce qui suppose une location | T |
|---|---|---|
| `web/dash/adapter.py` | `adapt()` : `rent`, `rent_basis`, `rent_hc`, `rent_cc_estimate`, `charges_estimate`, `total_cost_month`, `parking_rent`, `capped`, `cap`, `price_history` en loyers ; `SLIM_KEYS` ; `surely_cut` (coupure `rent`) ; recherche serveur. | T2 |
| `web/dash/market.py`, `web/static/js/market.js` | Calcul générique (dates). `PUBLISHED_MAX_DAYS = 180` est une règle de location. Dans la page : tranches « moins de 1 200 € » … et « Tranche de loyer », « mise en location ». | T4 (répartition par tranche retirée en achat), T10 |
| `web/dash/dups.py`, `app/appart/dupreview.py` | `SIDE_KEYS`, `REVIEW_FIELDS` : `rent`, `rent_cc`, `total_cost_month`. | T2 |
| `web/static/js/scoring.js` | `DEFAULTS.cuts.rent / ppm / furnished / employer*`, `DEFAULTS.cost` (1 100 à 2 200 €), `capHint`, `rentCCOf`, `rentOf`, `costOf`, textes de `hardCuts` et de `subScores.cost`, critère `capped`, `roomOnlyFlag`, `WANTED_BADGE`. | T4 |
| `web/static/js/cards.js` | Bloc prix (« loyer CC », « hors charges », « charges estimées »), `capText`, puces (logement intermédiaire, chambre en colocation, meublé, charges), lignes « Loyer », « Meublé », table « Coût par mois », « Historique du loyer ». | T4 |
| `web/static/js/compare.js` | Lignes `rent_cc`, `rent_hc`, `charges`, `ppm` (« Loyer au m² utile »), `capped`, `furnished`. | T4 |
| `web/static/js/filters.js` | Bornes `cost` 800 à 3 000, `rent` 600 à 2 500, `ppm` 10 à 40 €/m² ; filtre « Loyer plafonné » ; tri « Loyer CC ». | T4 |
| `web/static/js/search.js`, `index.html` | Un nombre = un loyer exact (`rent`, `rent_cc`, `rent_hc`) ; « loyer = 1 450 € » ; texte du champ « Ville, loyer, réf. … ». | T4 |
| `web/static/js/panel.js`, `duo.js`, `gloss.js` | Aides et libellés de coupures (« Loyer CC maximum », « Exclure les meublés », « Loyer au m² minimum ») ; termes CC, HC, LLI, Pinel. | T4 |
| `web/static/js/store.js`, `dupreview.js`, `mapview.js`, `mapcluster.js` | Écart de loyer entre publications ; « Même loyer », « Loyers différents » ; bulle « … par mois » ; « appartements ». | T4 |
| `web/static/js/questions.js` | `CURVES.cost` (choix de 1 100 à 2 000 €), `BASE {rent: 1500}`, lignes `capped` et `p_parking` (« incluse dans le loyer »), scénarios de prix (`PRICE_MIN = 1100`, bornés par `cuts.rent.max`). | T8 |
| `docs/PERSONNALISER.md`, `INSTALL-AVEC-CLAUDE.md`, `CONFIGURATION.md` | Sections marquées « à vérifier après lot H ». | §11.3 |

Point faible existant, valable aussi en location : rien n'empêche une page de **vente** capturée par l'extension
d'être lue comme un loyer de 350 000 € ; seule la coupure `rent_max` l'écarte, et pas quand elle est nulle. T7 lit la
nature de l'annonce et écarte celle qui n'est pas celle du foyer (`scope_skips.reason = 'deal:buy'`).

#### 11.2.3 Modèle de prix neutre

Colonnes ajoutées à `listings` par `db.LISTING_FIELDS` (migration additive existante, `db.migrate`) :

```sql
deal              TEXT,     -- 'rent' | 'buy' ; NULL = 'rent' (toutes les lignes d'avant)
price             REAL,     -- vente : prix affiché, honoraires inclus. NULL pour une location
price_kind        TEXT,     -- 'sale' ; NULL pour une location
price_excl_fees   REAL,     -- prix hors honoraires, quand l'annonce le donne
fees_pct          REAL,     -- honoraires en % du prix hors honoraires
fees_payer        TEXT,     -- 'buyer' | 'seller'
condo_fees_year   REAL,     -- charges de copropriété annuelles
property_tax_year REAL,     -- taxe foncière annuelle
condo_lots        INTEGER,  -- nombre de lots de la copropriété
condo_procedure   INTEGER,  -- 1 : procédure en cours déclarée
new_build         INTEGER   -- 1 : neuf ou VEFA (frais d'acquisition réduits)
```

- Les colonnes de loyer ne sont ni renommées ni réutilisées : un prix de vente n'entre jamais dans `rent_cc`.
- **Une ligne de location n'est pas réécrite.** Pour elle, `price` et `price_kind` sont dérivés à la lecture :
  `deal.amount(l)` rend `rent_cc`, sinon `rent_hc + charges`, sinon `rent_hc` ; `deal.price_kind(l)` rend
  `rent_cc` ou `rent_hc`. Le code neutre (dédoublonnage, publication principale, recherche) ne lit que ces deux
  fonctions.
- `sources/bienici.normalize(ad, index, deal="rent")` rend pour une location le **même enregistrement
  qu'aujourd'hui, clé pour clé** : `search_sig` ne bouge pas, aucune annonce n'est vue « changée ».
- Nature de la vente, table calculée comme `ad_kinds` :

  ```sql
  CREATE TABLE IF NOT EXISTS sale_kinds (
      listing_id INTEGER PRIMARY KEY REFERENCES listings(id),
      kind       TEXT NOT NULL,   -- standard | viager | occupied | bare_ownership | auction | share
      reason     TEXT,            -- la phrase de l'annonce, citée
      decided_at TEXT NOT NULL
  );
  ```

API Python, module `app/appart/deal.py` :

```python
KINDS = ("rent", "buy")
SOURCES = {"rent": ("bienici", "inli", "cdchabitat", "jinka", "mail", "captures"), "buy": ("bienici",)}
def kind(household=None) -> str                 # settings.search.kind ; "rent" par défaut
def of(listing) -> str                          # listings.deal ; NULL = "rent"
def amount(listing) -> float | None             # vente : price ; location : loyer charges comprises, sinon hors charges
def price_kind(listing) -> str | None           # "sale" | "rent_cc" | "rent_hc"
def usage_keys(kind: str) -> dict               # ce que household.thresholds rend par usage
def source_supported(name: str, kind: str) -> bool
def monthly_payment(capital: float, rate_pct: float, years: int) -> float
```

**Forme servie.** Une annonce de location garde exactement sa forme actuelle (aucune clé de plus : la liste allégée
ne change pas). Une annonce de vente porte en plus :

```json
{ "deal": "buy", "price": 349000, "price_kind": "sale", "price_m2": 4653,
  "fees": { "payer": "seller", "pct": null, "price_excl": null },
  "condo_fees_year": 1800, "property_tax_year": null, "condo": { "lots": 24, "procedure": false },
  "new_build": false, "sale_kind": "standard", "sale_kind_reason": null,
  "energy_cost_month": 96,
  "price_history": [ { "at": "2026-10-02T08:00:00Z", "price": 359000 },
                     { "at": "2026-11-20T08:00:00Z", "price": 349000 } ] }
```

et ses clés de loyer (`rent`, `rent_basis`, `rent_cc`, `rent_hc`, `charges`, `total_cost_month`, `capped`, `cap`)
valent `null`.

**Un seul critère de coût, comparable : le coût mensuel estimé.** Calculé dans la page (`deal.js`, `buyCost`),
puisque ses paramètres sont des réglages du foyer : changer le taux ne demande aucun recalcul côté serveur.

```
frais       = price × (new_build ? notary_pct_new : notary_pct) / 100
capital     = max(0, price + frais − down_payment)
mensualité  = capital × r / (1 − (1 + r)^−n)      avec r = rate_pct / 1200, n = years × 12 ; capital / n si r = 0
assurance   = capital × insurance_pct / 1200
coût        = mensualité + assurance + condo_fees_year / 12 + property_tax_year / 12 + energy_cost_month
```

Vecteur de test : prix 349 000, `notary_pct` 7,5, apport 60 000, 3,6 % sur 25 ans, assurance 0,3 % : frais 26 175,
capital 315 175, mensualité 1 594,79, assurance 78,79 ; avec 1 800 € de charges par an et 96 € d'énergie par mois,
taxe foncière inconnue : 1 919,59 € par mois, `complete: false`, `missing: ["property_tax"]`.

`buyCost(l, finance, s)` rend `{total, price, fees, capital, loan, insurance, condo, tax, energy, complete,
missing}`. Une part inconnue compte pour 0 et figure dans `missing` (comme l'énergie inconnue aujourd'hui) ;
`finance` absent ou `rate_pct` nul : `total: null`, critère « inconnu ». `costOf(l, s)` rend ce résultat pour une
vente et le calcul actuel, inchangé, pour une location. Avec le critère `energy_cost` inactif : sans la part énergie.

Formule d'un membre en achat (`effective(saved, hh)` quand `hh.search.kind === 'buy'`) :

| Clé | Rôle |
|---|---|
| `cuts.price` `{on, max}` | Coupure sur le prix affiché ; défaut `thresholds.price_max`. Remplace `cuts.rent`. |
| `cuts.price_m2` `{on: false, max}` | Coupure optionnelle sur le prix au m². |
| `cuts.sale_kind` `{on: true}` | Écarte viager, vendu loué, nue-propriété, enchères, parts. |
| `cost_buy` `{full, zero, curve}` | Courbe du critère `cost`, en € par mois. Défaut : `zero` = coût mensuel de `price_max`, `full` = la moitié. Rangée à part de `cost` : la formule de location reste intacte. |
| `cuts.rent`, `ppm`, `furnished`, `employer`, `employer_probable` | Coupées ; jamais modifiées dans la formule stockée. |

Prix au m² : `price / surface`, servi (`price_m2`), affiché sur la carte, filtrable et triable, ligne de
comparaison. Il n'entre pas dans la note en v1 (comparer à une médiane de commune : T10).

Affichage : le prix de vente est le chiffre principal de la carte ; dessous, « ≈ 1 920 € par mois » et ses parts
(« mensualité 1 595 € · assurance 79 € · charges 150 € · énergie 96 € · taxe foncière inconnue »). Tous les textes
qui diffèrent selon la nature viennent d'une seule table, `deal.WORDS[kind]`.

#### 11.2.4 Ce qui est désactivé en achat

Le registre gagne un champ optionnel `deals` (défaut : les deux). `criteria.resolved` rend `available: false` et
`unavailable_reason: "rent_only"` hors de sa liste : `effective()` retire alors poids, coupures et questions par le
mécanisme existant.

| Élément | En achat |
|---|---|
| Critères `rent_cap`, `employer_reserved`, `furnished` | `deals: ["rent"]` : indisponibles. |
| Réglages `search.furnished`, `search.shared`, `budget.ppm_min`, `budget.rent_max` | Ignorés ; masqués dans les Réglages. |
| Filtres « meublé », « loyer plafonné », puces « chambre en colocation ? », « meublé ? », « charges ? » | Absents. |
| `rentest` (charges estimées) | Non appelé. |
| Sources `inli`, `cdchabitat`, `jinka`, `mail`, `captures` | Sautées par `collect`, signalées par `status`, `api/household.sources` et la page (« location seulement dans cette version »). `config check` avertit sans échouer. |
| `duel-reasons`, `answer-notes` | Arrêt propre (`stopped: "location seulement"`). |
| Scénarios de prix des Questions, répartition du marché par tranche de loyer | Masqués. |
| Critère `energy_cost`, destinations, surface, agencement, été, extérieur, esthétique, quartier, critères personnalisés | Inchangés. (Layout, summer and aesthetic: removed in lot K (see ARCHITECTURE-K §12.1).) |

#### 11.2.5 Tranches, de la plus rentable à la moins rentable

| T | Contenu | Fichiers | Taille | Critère de fin testable |
|---|---|---|---|---|
| **T1** | Réglage et seuils par nature. Réalisée par H0 (ses fichiers sont ceux du socle), sauf `deal.py` et `config.py`. | `household.schema.json`, `household.py`, `criteria.json`, `criteria.py`, `members_api.py` (H0) ; `deal.py`, `config.py` (H2) | S | `test_household.py` : en location les trois usages rendent le tableau du §5.3 à l'identique ; en achat le tableau du §11.2.1 ; `price_max` nul ne coupe rien. `resolved()` en achat : `rent_cap`, `employer_reserved`, `furnished` indisponibles. |
| **T2** | Modèle de prix neutre (colonnes et listes d'historique de `db.py` : posées par H0). | `store.py`, `readlayer.py`, `sources/base.py`, `features/dedup.py`, `features/compute.py`, `adapter.py`, `dups.py`, `dupreview.py` | M | Une vente écrite puis relue garde `price` et son historique. `test_migration.py` : une base de location migrée a les mêmes lignes, colonnes ajoutées nulles. `test_lean.py` et `lean.test.js` inchangés. `load_listings` ne rend que la nature du foyer. Deux natures jamais dans un groupe de doublons. |
| **T3** | Bien'ici en vente. | `sources/bienici.py`, `collect.py`, `cli.py` (`status`), `tests/fixtures/bienici_search_buy.json` | S à M | `test_parsers.py` : sur la fixture de vente, `deal = 'buy'`, `price`, `condo_fees_year`, `fees_payer` lus ; sur la fixture de location, enregistrement et `search_sig` identiques à avant. `collect` en achat ne lance que `bienici`. |
| **T4** | Coût mensuel et libellés. | `deal.js`, `scoring.js`, `cards.js`, `compare.js`, `filters.js`, `search.js`, `panel.js`, `duo.js`, `gloss.js`, `store.js`, `dupreview.js`, `mapview.js`, `mapcluster.js`, `market.js`, `index.html` | M | `deal.test.js` : vecteur du §11.2.3 à 1 € près ; taux nul ; `finance` absent. `scoring.test.js` : instantané de location inchangé ; en achat, coupure `price`, coût mensuel noté, `rent` et `ppm` inopérants. Recherche de « loyer », « locat », « meubl » dans `web/static/js` hors `deal.js` et `gloss.js` : uniquement dans des branches de location. `browser_check.py` en achat : aucune carte ne montre « loyer ». |
| **T5** | Désactivations propres et garde-fou. | `features/buyrules.py` (nature de la vente), `features/adkind.py`, `features/gallery.py`, `enrich.py` (sélection, en-tête), `duelreasons.py`, `answernotes.py`, `web/dash/capture.py`, `captures.py` (attente) | S | `test_buyrules.py` : viager, « vendu loué », nue-propriété, enchères reconnus et cités ; une vente ordinaire : `standard`. `test_enrich.py` : en achat la sélection prend les ventes sous `price_max`, le prompt dit « to buy » et ne contient ni « rent cap » ni « Action Logement ». En achat, `captures` ne traite ni ne supprime aucune capture. |
| T6 | Mentions légales de copropriété et taxe foncière lues dans le texte ; médiane des charges au m² par commune, signalée estimée. | `features/buyrules.py`, `features/home.py`, `readlayer.py` | M | Phrases types (« Copropriété de 24 lots », « charges annuelles : 1 800 € », « taxe foncière 1 250 € », « pas de procédure en cours ») lues ; un montant mensuel n'est pas pris pour un annuel. |
| T7 | Captures en vente : Leboncoin, SeLoger, PAP ; nature de l'annonce lue, annonce d'une autre nature écartée. | `capture_parsers.py`, `captures.py`, `capture_config.json`, `config.builtin.js`, `web/dash/capture.py` | L | Par site : analyseur validé sur au moins 10 captures réelles de pages de vente (recherche et annonce), fixtures anonymisées. En location, une page de vente est écartée avec `deal:buy`. |
| T8 | Questions en achat. | `questions.js`, `questionsview.js` | M | Choix de la courbe de coût dérivés du budget ; scénarios en € par mois ; `questions.test.js` dans les deux natures. |
| T9 | Enrichissement et prompts en achat. | `enrich.py`, `duelreasons.py`, `answernotes.py`, `web/dash/app.py` | M | Fragments d'achat (travaux à prévoir, état, charges et taxe citées) ; champs optionnels de `home` sans nouvelle `HOME_VERSION`. |
| T10 | Marché en achat. | `market.py`, `market.js`, `charts.js` | M | Tranches de prix, prix au m² médian par commune, baisses de prix ; durée maximale d'une date de publication réglée par nature. |
| T11 | Doublons en achat. | `features/dedup.py`, `defaults.toml` | M | Tolérances en % ; un bien confié à plusieurs agences à des prix différents est regroupé par ses photos ; publication principale = la moins chère. |
| T12 | Jinka, alertes par mail, CDC Habitat en vente. | `sources/jinka.py`, `mail.py`, `sources/cdchabitat.py` | M chacun | Chacun validé sur des données réelles de vente. |
| T13 | Location **et** achat dans une installation. | voir §11.2.6 | L | |

**Tranche minimale honnête, livrable en une nuit de travail d'agents : T1 à T5.** Elle donne : le réglage, des
libellés justes, un prix de vente stocké à part des loyers, un coût mensuel estimé comparable et noté, **une** source
en vente (Bien'ici), un garde-fou contre les viagers et les biens vendus occupés, et tout le reste désactivé avec un
message. Elle ne donne pas une deuxième source : les analyseurs de pages capturées demandent des pages de vente
réelles que les agents n'ont pas, et la règle du projet est de ne déclarer un analyseur valide que sur données
réelles.

Restent marqués **« location seulement »** après cette tranche : les sources `inli`, `cdchabitat`, `jinka`, `mail`
et `captures` (Leboncoin, SeLoger, PAP) ; l'estimation des charges ; les critères loyer plafonné et logement
réservé ; les scénarios de prix des Questions ; la répartition du marché par tranche de prix ; `duel-reasons` et
`answer-notes`. Restent **approximatifs** et signalés : la taxe foncière (lue seulement quand la source la donne,
sinon « inconnue ») ; les frais d'acquisition (un pourcentage) ; le dédoublonnage (tolérances pensées pour des
loyers).

Réserve sur T3 : les noms des champs d'une annonce de vente Bien'ici (`price`, `pricePerSquareMeter`,
`annualCondominiumFees`, `condominiumPartsQuantity`, `isInCondominium`, `isCondominiumInProcedure`,
`agencyFeePercentage`, `feesChargedTo`, `priceWithoutFees`, `newProperty`, `adType`) sont des hypothèses, à
confirmer sur une réponse réelle. Aucun agent ne fait de requête vers un site d'annonces : la fixture vient d'une
réponse enregistrée par le propriétaire (question ouverte 10). Le code lit chaque champ par `.get` et garde l'objet
brut : un nom faux donne une valeur inconnue, pas une erreur.

#### 11.2.6 Compatibilité, et ce que coûterait « les deux »

Une installation en location ne change en rien :

- `search.kind` absent vaut `rent` ; `thresholds()` rend le même dictionnaire, clé pour clé ;
- aucune ligne de `listings` n'est réécrite ; les colonnes ajoutées restent nulles ; `deal` nul vaut `rent` ;
- `normalize` rend le même enregistrement, donc le même `search_sig` ;
- une annonce de location est servie avec les mêmes clés ; la liste allégée ne change pas ;
- `effective()` en location ne lit ni `cost_buy` ni `cuts.price` ; les clés ajoutées à `DEFAULTS.cuts` sont coupées ;
- preuve : instantané des notes (`scoring_snapshot.mjs`) et `test_migration_real_copy` inchangés.

Changer la nature d'une installation qui a déjà des annonces : rien n'est supprimé. Les annonces de l'autre nature
ne sont plus servies ni collectées ; les formules gardent leurs clés de location ; le budget et le financement sont
à saisir. La page Réglages demande une confirmation qui le dit.

**« Les deux » (T13), hors v1.** Coût estimé : L, deux à trois nuits. Il faudrait : deux budgets et deux jeux de
seuils (`thresholds(usage, deal)`) ; chaque source lancée deux fois (requêtes doublées) ; une formule par membre et
par nature (`formulas` a une ligne par membre : colonne `deal` à ajouter), et de même pour les réponses aux
Questions ; un sélecteur de nature dans la page, avec filtres, tri, comparaison, carte et marché par nature ; le
dédoublonnage qui sépare un même bien proposé à la vente et à la location (mêmes photos) ; les captures triées par
nature. Le modèle de ce lot ne ferme pas la porte : `listings.deal` est par annonce, `deal.amount` est neutre,
`cost_buy` est rangé à part de `cost`.

---

### 11.3 Ce que Claude Code fait pendant l'installation (H3)

Deux moments, deux moyens. **Avant le premier démarrage**, Claude écrit la graine `[household]` de `affut.toml`
(étape 3 de `docs/INSTALL-AVEC-CLAUDE.md`). **Après**, la graine est ignorée : il passe par les commandes
ci-dessous, ou guide le propriétaire dans la page Réglages. Commande générique des réglages
(`app/appart/householdcli.py`) :

```
python -m appart household show [--json]                    # réglages, destinations, critères, révision
python -m appart household set <chemin> <valeur JSON>       # ex. : household set budget.rent_max 1600
python -m appart household destination add --label Bureau --lat 48.8566 --lon 2.3522 --mode transit
        [--role score|cut|info] [--max-minutes 40] [--members p1,p2]
python -m appart household destination archive <id>
```

`household set` relit la ligne, pose la valeur au chemin donné, valide l'objet entier par `household.schema.json`,
écrit avec `revision + 1` et `updated_by = 'cli'`, et crée les jobs du §6.6 (zone : `scope-build` ; destination :
`jobs.plan_destination_change`). Une valeur invalide est refusée avec le chemin fautif, rien n'est écrit.

| # | Question à poser | Graine (avant le premier démarrage) | Commande (après) |
|---|---|---|---|
| 1 | Louer ou acheter ? | `[household.search] kind = "rent"` ou `"buy"` | `household set search.kind '"buy"'` |
| 2a | Location : loyer maximal, surface et pièces minimales | `[household.budget] rent_max`, `surface_min`, `rooms_min` | `household set budget.rent_max 1600` |
| 2b | Location : meublé accepté ? colocation ? | `[household.search] furnished`, `shared` | `household set search.furnished true` |
| 2c | Achat : prix maximal, surface et pièces minimales | `[household.budget] price_max`, `surface_min`, `rooms_min` | `household set budget.price_max 350000` |
| 2d | Achat : apport, taux annoncé par la banque, durée | `[household.finance] down_payment`, `rate_pct`, `years` (et, s'il les connaît, `insurance_pct`, `notary_pct`) | `household set finance '{"down_payment": 60000, "rate_pct": 3.6, "years": 25}'` |
| 3 | Zone de recherche | `[household.search] zone = {…}`, `exclude_departments` (formes : `PERSONNALISER.md`) | `household set search.zone '{"kind": "departments", "codes": ["78", "92"]}'` |
| 4 | Destinations : nom, coordonnées, mode, rôle | `[[household.destinations]]` | `household destination add …` |
| 5 | Critères fournis à activer | `[household.criteria] enabled = ["parking", "pets"]` | `criteria enable parking`, `criteria disable office` (`pets` and `office`: removed in lot K (see ARCHITECTURE-K §12.1)) |
| 6 | Paramètre d'un critère fourni | `[household.criteria.params.employer_reserved] eligible = true` | `household set criteria.params.employer_reserved '{"eligible": true}'` |
| 7 | Ce qui compte le plus (poids de départ) | `[household.default_weights] parking = 0` | `household set default_weights.parking 0` |
| 8 | Ses propres critères, en phrases | `[[household.custom_criteria]]` (§11.1.2) | `criteria add "…" --phrase "…"` puis `criteria test x_…` |
| 9 | Une phrase libre sur le foyer | `[household] prompt_context = "…"` | `household set prompt_context '"…"'` |
| 10 | Enrichissement par modèle | `[enrich] enabled`, `backend`, `model` de `affut.toml` (déploiement, pas le foyer) | modifier `affut.toml`, `config check`, redémarrer |

Conduite pour les critères en phrases (question 8), dans cet ordre :

1. Rapprocher la phrase d'un critère fourni (`python -m appart criteria list`). S'il existe : l'activer, ne rien créer.
2. Sinon, chercher une méthode sans modèle : une donnée de `FIELD_PATHS` (`--method field`), un mot-clé (`--method
   keyword`), une catégorie de lieux disponible (`--method poi`). Dire ce que la méthode ne sait pas (§11.1.3) ; pour
   une école, dire que la distance n'est pas disponible dans cette version.
3. Sinon, `--method model`, si l'enrichissement est activé. Reformuler la phrase avec l'utilisateur, à l'affirmative
   et vérifiable sur une annonce.
4. Annoncer le coût avant tout appel : `criteria eval --dry-run` donne le nombre d'appels ; `criteria test` en fait
   un. Attendre l'accord.
5. Montrer les 5 résultats de `criteria test` et leurs preuves ; corriger la phrase si elles sont à côté.

Vérifications : `household show` (valeurs lues en base), `criteria status` (taux d'évaluation), et dans la page le
sélecteur de nature et la liste des sources « location seulement ».

Règles à ajouter aux règles de sécurité de `INSTALL-AVEC-CLAUDE.md` : ne jamais lancer `criteria eval` ou `criteria
test` sans avoir annoncé le nombre d'appels au modèle ; en achat, la règle 5 (aucune collecte sans confirmation du
droit d'usage) s'applique à l'identique ; ne pas proposer un taux d'emprunt, le demander.

Mises à jour de la documentation, sans invention : `INSTALL-AVEC-CLAUDE.md` étape 1, questions 7 à 9 remplacées par
les lignes 1, 2 et 8 du tableau ; section « Décrire vos propres critères » remplacée par la conduite ci-dessus.
`PERSONNALISER.md` : sections « Location ou achat » (§11.2.1, §11.2.4, liste « location seulement ») et « Décrire
vos propres critères » (§11.1.1, §11.1.3, graine et commandes). `CONFIGURATION.md` : `[advanced.criteria]`.

---

### 11.4 Sous-lots et fichiers

```
H0 (socle, un agent, court)  →  H1 et H2 en parallèle  →  documentation (§11.3)
```

Les fichiers existants dont H1 et H2 ont tous deux besoin sont touchés **une fois, par H0**, qui y pose des points
d'accroche vers des modules neufs livrés vides. Ensuite H1 n'écrit que ses modules neufs et H2 garde les fichiers
existants : aucun fichier commun.

**H0. Socle** (taille M).

| Fichier | Ce que H0 y fait |
|---|---|
| `app/appart/schema/household.schema.json` | `search.kind`, `budget.price_max`, `margins.*.price_max`, `finance`, `$defs.custom_criterion` (optionnels). |
| `app/appart/household.py` | `default_settings` ; `_split_seed` et `seed` (critères personnalisés) ; `Household.custom`, `Household.kind` ; `thresholds` délègue à `deal.usage_keys`. |
| `app/appart/criteria.py`, `data/criteria.json` | `KINDS` + `custom` ; champs optionnels `deals` et `custom` ; `resolved` ajoute `customcrit.entries(...)` et tient compte de la nature ; refus des `x_` dans le fichier. |
| `app/appart/db.py` | Colonnes du §11.2.3 dans `LISTING_FIELDS` ; `price` dans `HISTORY_FIELDS` et `INITIAL_HISTORY_FIELDS` ; DDL `criteria_evals` et `sale_kinds`. |
| `web/dash/schema.py` | DDL `custom_criteria` ; `write_seed` écrit les critères de la graine. |
| `app/appart/jobs.py` | `KINDS` + `criteria-eval`, `criteria-test` ; `_handle` délègue à `customcrit.handle_job` ; `dedup_key`. |
| `app/appart/cli.py` | Commandes `criteria` (vers `customcli.main`) et `household` (vers `householdcli.main`). |
| `app/appart/householdcli.py` (nouveau, complet) | `household show`, `set`, `destination add`, `destination archive`. |
| `app/appart/defaults.toml` | Section `[criteria]`. |
| `web/dash/app.py`, `web/dash/auth.py` | Inclusion de `criteria_api.router` ; six lignes de `POLICY`. |
| `web/dash/members_api.py` | `get_household` : `search`, `finance`, `sources`. |
| `web/dash/adapter.py` | `context()` appelle `customcrit.served` ; `adapt()` pose `custom` ; `LEAN_OPAQUE` + `custom`. |
| `web/static/js/household.js` | `kind()`, `finance()`, `customCriteria()`, `sources()`. |
| `web/static/js/scoring.js` | Imports de `custom.js` et `deal.js` ; appels dans `defaultsFor`, `mergeSettings`, `effective`, `subScores`, `hardCuts`, `score` (`unrated`). |
| `web/static/js/cards.js`, `compare.js`, `filters.js`, `panel.js`, `questions.js`, `duo.js` | Un appel chacun : `customview.chips` et `customview.detail` ; `custom.compareRows` ; `custom.filterDefs` ; `custom.cutDefs` ; `setCustomCriteria` ; `custom.cutText`. |
| Modules livrés vides, signatures fixées ici | `app/appart/customcrit.py`, `customcli.py`, `deal.py`, `web/dash/criteria_api.py`, `web/static/js/custom.js`, `customview.js`, `deal.js`. |

Signatures des modules de page que H0 fige :

```js
// custom.js (pur, H1)
export function customOf(hh)                    // [{id, label, group, answer, polarity, cut, weight, enabled, available, …}]
export function applyDefaults(d, hh)            // defaultsFor
export const keepKey = k => k.startsWith('x_')  // mergeSettings
export function applyEffective(s, hh, off)      // pose s._custom et ses lignes
export function subs(l, s, r)                   // subScores
export function cuts(l, s, cuts, flags)         // hardCuts
export function unrated(l, s)                   // score() : [{key, label}]
export function filterDefs(hh)  export function compareRows(hh)  export function cutDefs(hh)
export function cutText(id, hh)  export function questionDefs(hh)  export function suggestMethod(phrase)
// customview.js (DOM, H1)
export function chips(l, result)  export function detail(l, result)
export function mountSettings(root, { household, me, reload })
// deal.js (pur, H2)
export const kindOf = hh => …                   // 'rent' | 'buy'
export function monthlyPayment(capital, ratePct, years)
export function buyCost(l, finance, s)
export const WORDS = { rent: {…}, buy: {…} }
```

**H1. Critères personnalisés.** Fichiers, tous neufs ou propres à H1 : `app/appart/customcrit.py`,
`app/appart/customcli.py`, `web/dash/criteria_api.py`, `web/static/js/custom.js`, `web/static/js/customview.js`,
`web/static/css/custom.css`, `deploy/scheduler.py` (planning par défaut), `deploy/compose.yaml`,
`deploy/systemd/affut-criteria.timer`, tests `app/tests/test_customcrit.py`, `web/tests/test_criteria_api.py`,
`web/tests/custom.test.js`, `web/tests/browser_check_custom.py`. Pour C6 seulement : `data/build/build_context.py`,
`app/appart/features/context.py`.

**H2. Location ou achat.** `app/appart/deal.py`, `config.py`, `collect.py`, `store.py`, `readlayer.py`, `cli.py`
(commande `status` seulement, après H0),
`sources/*.py`, `features/{dedup,compute,gallery,adkind,home}.py`, nouveau `features/buyrules.py`, `enrich.py`,
`duelreasons.py`, `answernotes.py`, `captures.py`, `web/dash/{adapter,capture,dups,market}.py` (après H0 pour
`adapter.py`), `app/appart/dupreview.py`, `web/static/js/{deal,scoring,cards,compare,filters,search,panel,duo,gloss,
store,dupreview,mapview,mapcluster,market,questions}.js` (après H0), `web/static/index.html`, nouveau
`web/static/js/dealview.js` (`mountSettings` : choix de la nature, budget, financement), tests
`app/tests/test_deal.py`, `test_buyrules.py`, `web/tests/deal.test.js`, fixture `bienici_search_buy.json`.

**Fichiers de la page, récapitulés.**

| Fichier | H0 | H1 | H2 |
|---|---|---|---|
| `scoring.js` | points d'accroche | | coût, coupures et textes par nature |
| `custom.js`, `customview.js`, `custom.css` | vides | contenu | |
| `deal.js`, `dealview.js` | `deal.js` vide | | contenu |
| `household.js` | accesseurs | | |
| `cards.js`, `compare.js`, `filters.js`, `panel.js`, `duo.js` | un appel | | prix, libellés |
| `questions.js` | `setCustomCriteria` | | T8 |
| `search.js`, `gloss.js`, `store.js`, `dupreview.js`, `mapview.js`, `mapcluster.js`, `market.js`, `index.html` | | | libellés, prix |
| `settingsview.js`, `setupview.js` (lot G) | | | |

Contrat avec le lot G : `settingsview.js` appelle `import('./customview.js').then(m => m.mountSettings(el, ctx))`
dans son bloc « Critères » et `import('./dealview.js').then(m => m.mountSettings(el, ctx))` en tête de son bloc
« Recherche » ; `setupview.js` pose la question « Louer ou acheter ? » en premier et écrit `search.kind`. Tant que G
n'est pas fusionné, les commandes du §11.3 sont le seul moyen d'écrire ; `browser_check_custom.py` monte
`mountSettings` dans une page de test.

### 11.5 Critères de fin

Commandes communes du §8.3. En plus :

| Sous-lot | Tests à faire passer |
|---|---|
| H0 | Suites existantes inchangées et vertes (aucun comportement nouveau : modules vides). `test_household.py` : graine avec `custom_criteria` et `search.kind` acceptée, clé inconnue refusée. `household set` : valeur valide écrite avec `revision + 1`, valeur invalide refusée sans écriture, changement de zone : job `scope-build`. `test_every_route_has_policy`. |
| H1 | `test_customcrit.py` : identifiant dérivé et collision ; version stable quand le libellé change, différente quand la phrase change ; `keyword`, `field` et `poi` sur des annonces de test, valeur absente : inconnu ; appel `model` avec un faux transport : lot de 5, `ref` manquant : appel rejeté, preuve absente de l'annonce : inconnu, preuve tirée d'une autre annonce du lot : inconnu, usage d'un outil : rejet ; `enrich.enabled = false` : aucun appel, méthodes sans modèle calculées ; cache : second passage sans appel ; texte d'annonce changé : réévaluée ; `per_run_cap` respecté ; `--dry-run` n'appelle rien. `test_criteria_api.py` : création par un propriétaire (201, job), par un membre (403), neuvième critère (409), essai sans modèle immédiat, essai `model` en attente puis servi après le job. `custom.test.js` : sans critère, notes identiques à l'instantané ; clé absente : ligne retirée, poids renormalisés, `unrated` rempli ; `null` : note neutre ; `bad` : note inversée ; coupure seulement sur une réponse connue ; critère indisponible : retiré par `effective`, formule stockée intacte. `browser_check_custom.py` : ajout, essai, enregistrement, taux affiché, mention « non évalué » sans modèle, aucune balise dans une preuve hostile. |
| H2 | Colonne « critère de fin » du §11.2.5, tranches T1 à T5 (la part de T1 posée par H0 est vérifiée avec H0). Et le test de compatibilité : avec `search.kind` absent, instantané des notes, `test_lean.py`, `test_parsers.py` (Bien'ici location) et `test_migration.py` identiques à avant le lot. |

---

### Questions ouvertes du lot H

Aucune ne bloque : chacune a une valeur retenue par défaut dans cette section.

| # | Question | Recommandation (retenue par défaut) |
|---|---|---|
| 1 | Annonce évaluée dont la réponse est « inconnu » : note neutre, ou poids retiré comme pour une annonce non évaluée ? Le code actuel donne une note neutre à une donnée manquante (`parking.unknown`) et ne renormalise que pour un critère coupé. | Note neutre réglable (0,5), cohérente avec les critères existants. Le retrait du poids est réservé à « pas encore évaluée » et à « critère indisponible ». |
| 2 | L'essai sur 5 annonces depuis la page attend le passage des tâches (5 minutes au plus), parce que le serveur web n'appelle pas le modèle. Acceptable ? | Oui, et passer la tâche `jobs` à 1 minute (elle ne fait rien quand la file est vide). Ne pas ouvrir d'exception à la règle du §1. L'essai immédiat existe en ligne de commande. |
| 3 | Les critères relisent-ils les photos ? | Non par défaut : texte et notes de la fiche, coût d'un appel pour 5 annonces. `uses_photos` par critère en tranche C5, avec son coût affiché (un appel par annonce). |
| 4 | Lot de 5 annonces par appel, ou une seule ? | 5, avec la preuve retrouvée dans l'annonce comme garde. Si des réponses croisées apparaissent : `[advanced.criteria] batch_size = 1`. |
| 5 | Qui crée un critère personnalisé ? | Le propriétaire. Chaque membre règle son poids et sa coupure dans sa formule. |
| 6 | Coût mensuel à l'achat : la mensualité entière, ou seulement les intérêts et les charges (le capital remboursé est une épargne) ? | La mensualité entière : c'est ce qui sort du compte, comparable à un budget. Le détail affiche la part d'intérêts. Un réglage `finance.cost_basis` peut venir plus tard. |
| 7 | Taux d'emprunt par défaut ? | Aucun. Tant qu'il n'est pas saisi, le coût est « inconnu » et l'assistant le demande (`setup.missing: ["finance"]`). |
| 8 | Taxe foncière absente de la plupart des annonces : l'estimer ? | Non en v1 : aucune donnée fiable dans le dépôt. Comptée pour 0, signalée « inconnue », coût marqué incomplet. T6 la lit quand le texte la donne. |
| 9 | Bascule d'une installation de location vers l'achat. | Permise, avec confirmation. Rien n'est supprimé ; les annonces de l'autre nature ne sont plus servies ; formules de location conservées (`cost_buy` à part). |
| 10 | La fixture Bien'ici de vente demande une réponse réelle du site, que les agents ne vont pas chercher. | Le propriétaire enregistre une réponse de recherche (un seul appel, à la main), anonymisée ensuite. Sans elle, T3 est livrée marquée « non validée » et la source reste désactivée en achat : la tranche minimale n'a alors aucune source. |
| 11 | Écoles dans les lieux (`poi`). | Oui, en C6, avec la réserve écrite dans la page : école la plus proche, pas l'école de secteur. |
| 12 | Location et achat à la fois. | Hors v1 (T13, environ deux à trois nuits). Le modèle ne l'empêche pas. |
| 13 | Le lot G n'est pas fusionné : où vit l'interface de H ? | H livre ses modules de page (`customview.js`, `dealview.js`) et ses commandes ; G les monte (contrat du §11.4). L'installation avec Claude Code fonctionne sans G. |
| 14 | Une deuxième source en achat dès la tranche minimale ? | Non : cela demande des pages de vente capturées par le propriétaire (10 par site). T7 suit dès qu'elles existent ; Leboncoin d'abord. |
