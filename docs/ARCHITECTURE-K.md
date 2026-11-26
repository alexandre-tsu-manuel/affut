## 12. Lot K : critères écrits par l'installateur, configuration d'abord

Décision du propriétaire (26/11/2026) : tout ce qui relève des goûts du premier foyer (esthétique, agencement) sort
du produit. Le produit pose les principes (analyse du texte par un modèle, jugement sur les photos, lecture de plans,
proximité de lieux, champs structurés) ; chaque installateur y écrit ses propres critères, avec la session Claude Code
qu'il a sur son serveur. L'installation commence par une étape de configuration : URL de l'instance, connexion, boîte
mail des alertes, puis « quels critères comptent pour vous ? ».

Sommaire : 12.1 Tri : noyau, pack, à retirer (K1) · 12.2 Cadre des critères de l'installateur (K2) · 12.3 La
configuration d'abord (K3) · 12.4 Plan de réalisation et migration (K4) · Questions ouvertes du lot K.

**État du dépôt constaté le 26/11/2026 (branche `main`, commit `9202374`), à la lecture du code, sans rien lancer.**
Les lots B, G et H sont fusionnés. Quatre constats qui comptent pour la suite :

- **Le test `test_migration_real_copy` du §8.3 n'existe pas** dans le dépôt (aucune occurrence dans `app/tests` ni
  `web/tests`). La seule non-régression des notes est `web/tests/scoring.test.js:462`, sur un corpus synthétique
  (`scoring_corpus.mjs`) et l'instantané `web/tests/data/scoring-v5.json`.
- **`AFFUT_IMAP_USER` et `AFFUT_IMAP_PASSWORD` ne sont lus par aucun code.** Ils sont documentés (§5.2,
  `docs/CONFIGURATION.md:100`, `deploy/affut.env.example`) et listés dans `deploy.SECRET_VARS` (`deploy.py:57`),
  mais `mail.open_mailbox` (`mail.py:893-902`) ne lit que le fichier `env_file` (`IMAP_USER`, `IMAP_PASSWORD`), dont
  le défaut est `../.secrets/imap.env` (`mail.py:881`). Une installation qui suit la documentation ne peut donc pas
  relever sa boîte. À corriger dans le sous-lot KC (§12.4).
- La relecture des photos par critère (`uses_photos`, tranche C5 du lot H) est refusée par le code
  (`customcrit.py:51`, `:357`). Le lot K la livre sous la forme de l'analyseur `photos`.
- Il n'y a pas de dossier `examples/`.

---

### 12.1 Tri : noyau, pack, à retirer (K1)

**La règle de tri.** Reste dans le produit ce qui est un **fait** que l'annonce, la source ou une donnée publique
donne (un nombre, une présence, une surface, une distance, une date), et la note qu'on en tire par une courbe que
chaque membre règle. Sort du produit tout ce qui est un **jugement** (« grand », « joli », « tient un lit double »,
« sûr pour un chat », « frais l'été ») ou une donnée demandée au modèle pour une seule règle de ce type. Un fait garde
sa place comme donnée brute même quand le critère qui le notait est retiré.

#### A. Noyau (18 éléments, restent)

| # | Élément | Où | Remarque |
|---|---|---|---|
| 1 | Coût `cost`, coupures `rent`, `ppm`, `price`, `price_m2` | `data/criteria.json:4` ; `scoring.js:19`, `:24`, `:37`, `:58`, `:352-360`, `:590-599` | La part énergie est du pack `fr` (B1). |
| 2 | Surface `surface`, coupures `surface`, `rooms` | `criteria.json:8` ; `scoring.js:20-21`, `:433-434` | Lit désormais la surface **annoncée** (C6). Libellé « Surface ». |
| 3 | Pièces et chambres (donnée) | colonnes `rooms`, `bedrooms` ; `textrules.room_hints` (`textrules.py:287`) ; fiche `bedrooms` (`enrich.py:71`), `home.bedroom_count`, `bedrooms_m2` (`:122`) | |
| 4 | Non meublé `furnished` | `criteria.json:12` ; `textrules.py:221` ; `scoring.js:22`, `:435` | Location seulement. |
| 5 | Trajets vers les destinations | `criteria.py:109` ; `scoring.js:540-584` | |
| 6 | Extérieur présent `outdoor` (balcon, terrasse, jardin, m²) | `criteria.json:24` ; `home.py:582-601` ; `scoring.js:369-381`, `:626-634`, coupure `:467` | Sans `cat_safe` (C7). |
| 7 | Étage `floors` : rez-de-chaussée, dernier étage, étage élevé, cave | `criteria.json:32` ; `scoring.js:418-424` | Sans `tiles` (C2). |
| 8 | Parking `parking` | `criteria.json:49` ; `textrules.py:77` ; `enrich.py:260` ; `scoring.js:71`, `:612-613` | Optionnel, comme aujourd'hui. |
| 9 | Lieux à pied `supermarket`, `pharmacy` | `criteria.json:41`, `:45` ; `features/context.py` ; `scoring.js:79-80`, `:670-680` | Passent de `base` à `optional` (question ouverte 3). |
| 10 | Faits de confort (donnée) : climatisation, dernier étage, traversant, exposition, volets | `features/compute.py:169-185` ; `textrules.py:113-190` | Affichés, filtrables, lisibles par un critère. Plus de note composite (C8). |
| 11 | Faits d'agencement (donnée) : surface de la chambre principale et du séjour, cuisine ouverte, WC séparés, nombre de WC et de salles de bain | `home.py:566`, `:570-572`, `:575-578` | Affichés, lisibles par un critère. Plus de note (C4). |
| 12 | Date de publication, statut, historique des prix | `db.py:56-60` (`HISTORY_FIELDS`), `readlayer.py`, `web/dash/market.py` | |
| 13 | Doublons et galerie fusionnée | `features/dedup.py`, `gallery.py`, `photohash.py`, `cropmatch.py` | |
| 14 | Nature de l'annonce : offre ou demande, chambre en colocation | `features/adkind.py` ; `textrules.py:257`, `:409` ; `enrich.py:110-113` ; `scoring.js:731` | |
| 15 | Type de photo et lecture des plans | `features/photokind.py:16`, `:140-167` ; `gallery.py:63-66`, `:165` | Base de l'analyseur `plan`. |
| 16 | Regroupement des lots d'un programme neuf (identité seulement) | `features/programme.py:113` | La note commune sort (C3). |
| 17 | Critères personnalisés du lot H | `customcrit.py` | Deviennent le mécanisme unique (§12.2). |
| 18 | Fiche générique : résumé, questions de visite, signaux d'alerte, notes sur les photos | `enrich.py:164-171` | |

#### B. Pack optionnel ou préréglage de région (8 éléments)

| # | Élément | Où | État |
|---|---|---|---|
| 1 | Coût de l'énergie `energy_cost`, DPE, GES, mention légale des dépenses | `criteria.json:61` ; `home.py:43-66`, `:324` ; `packs/fr/pack.toml` | Isolé par le registre (`pack: "fr"`). |
| 2 | Loyer plafonné `rent_cap` | `criteria.json:65` ; `textrules.py:192-208` ; `web/dash/plafonds.py` ; `enrich.py:92`, `:265` ; `scoring.js:75`, `:328-333`, `:636-641` | Isolé. |
| 3 | Logement réservé par l'employeur `employer_reserved` | `criteria.json:69` ; `textrules.py:444-546` ; `features/employer.py` ; `enrich.py:116-117`, `:267-275` ; `scoring.js:28`, `:742-755` | Isolé. |
| 4 | Sécurité `safety` (chiffres communaux du ministère de l'Intérieur) | `criteria.json:37` ; `context.py:109`, `:262` ; `data/build/build_context.py:277` | **À isoler** : le registre dit `pack: null`, il faut `"fr"`. |
| 5 | Nature d'une vente (viager, nue-propriété, vendu loué) | `features/buyrules.py` ; `scoring.js:481-487` | Droit français : `pack: "fr"` de fait. À marquer. |
| 6 | Contexte communal (périmètres QPV, équipements de la commune) | `context.py:288`, `:370-374` | Données françaises. À marquer `fr`. |
| 7 | Glossaire du pack et de l'achat | `gloss.js:44-62` | Isolé (`PACK_GLOSSARY`, `BUY_GLOSSARY`). |
| 8 | Pôles de transport d'Île-de-France dans la formule par défaut | `scoring.js:55`, `:492` | **À isoler** dans `regions/idf` (hors lot K, signalé). |

#### C. Goûts du premier foyer, à retirer (8 éléments)

| # | Élément | Ce qui disparaît (fichier:ligne) | Donnée brute qui reste | Exemple dans `examples/criteria/` |
|---|---|---|---|---|
| 1 | **Esthétique** `aesthetic` | `criteria.json:28-31`. `features/look.py` en entier (règle année / état / DPE `:118-176`, plafond `:65`, `attach` `:191`). `enrich.py` : schéma `AESTHETIC` `:146-152`, consigne `_AESTHETIC_RULE` `:230-252`, appel `look` `:371-386`, `apply_look` `:805-816`, `store_look` `:952`. `scoring.js:40` (poids), `:76`, `:416`, `:642-660`. `questions.js:133`, `:168-170`, `:195-197`. `panel.js:44-46`, `cards.js:147`, `:743`, `compare.js:298`, `store.js:281-295`, `questionsview.js:549`. `adapter.py:652-665`, `:755-756`, `:760`. `readlayer.py:142-146`, `:603-605`. `duelreasons.py:47`. `docs/PERSONNALISER.md:272-277`. | Année de construction, période du bâtiment, mention « rénové » ou « neuf » dans le texte (`look.recency` `:104-115`, déplacé dans `textrules.py`), DPE. | `interieur_soigne/` : analyseur `photos`, réponse `scale`. |
| 2 | **Sol « bois » et carrelage** | `look.py:17-18`, `:43-62`, `:77-101`. `enrich.py:89` (`floor_type`), consigne `_FLOOR_RULE` `:219-228`. `customcrit.py:70` (`sheet.floor_type`), `:963`. `scoring.js:61` et `:418` (goût `tiles`), `:422`. `questions.js:307`. `panel.js:227`. `cards.js:146`, `:586`, `:702-704`. `compare.js:68`, `:233-234`. `adapter.py:663-665`, `:758`. | Aucune dans la fiche générique. Les fiches déjà écrites gardent leur champ (rien n'est effacé). | `sol_des_pieces/` : analyseur `photos`, réponse `enum` (parquet, carrelage…), note par valeur réglée par membre. |
| 3 | **Note commune d'un programme** | `programme.py:174-305` (`aggregate`, `pool_floor`, `room_floors`), `:367-383` (`apply`). `readlayer.py:428-430`, `:668`. `enrich.py:1040-1047`. `scoring.js:646`. | `programme: {id, lots}` par annonce (regroupement, A16). | Fonction `consolidate` montrée dans `interieur_soigne/`. |
| 4 | **Agencement** `layout` : chambre « où tient un lit double », placard, « grand séjour », WC séparés | `criteria.json:16-19`. `scoring.js:31` (coupure `wc`), `:70`, `:237-254`, `:383-413`, `:469`, `:605-610`. `home.py:16-17`, `:567-569`, `:573-574`. `enrich.py:73-74` et `:296` (`living_room` « sizeable »), `:123`, `:125`, consignes `:335-342`. `questions.js:162-167`, `:191-194`. `filters.js:130`, `:138-141`. `cards.js:136-140`, `:694-695`. `compare.js:102`, `:220-229`, `:446-451`. `panel.js:31-35`, `:85`. `duo.js:70`. `adapter.py:298-305`, `:929-944`, `:1071`. `store.js:501`, `:589-594`. `app.js:390`, `:653-663`. `duelreasons.py:42`. | A11 : surfaces des pièces quand l'annonce ou le plan les donne, cuisine ouverte, WC séparés, nombres. | `wc_separes/` (`field`, `tri`), `grand_sejour/` (`field`, `number`, courbe), `chambre_principale/` (`field`, `number`). |
| 5 | **Pièce bureau** `office` | `criteria.json:53-56`. `enrich.py:72`, `:258-259`. `home.py:562-564`. `config.py:211` (`needed_bedrooms`). `scoring.js:32`, `:184`, `:395-396`, `:406`, `:470-471`. `textrules.py:279`, `:309-311`. `adapter.py:707`, `:759`. `filters.js:142`. `settingsview.js:21`. | Nombre de chambres. | `piece_bureau/` : module, champs et analyseur `text` (§12.2.4). |
| 6 | **Surface « utile »** dégradée | `home.py:505-556`. `defaults.toml:207-218`. `customcrit.py:67`. `scoring.js:62-63`, `:362-365`, `:600-604`. `questions.js:97`, `:129`, `:187`. `filters.js:113-114`, `:259-260`, `:273`. `cards.js:66-67`, `:686-691`. `compare.js:173`, `:186-187`. `panel.js:28`. `adapter.py:692`. `readlayer.py:195-196`. | Surface annoncée ; entrée, cave, loggia et leurs m² quand ils sont écrits (`enrich.py:119-121`). | `surface_ponderee/` : module, réponse `number` en m², coefficients dans `[params]`. |
| 7 | **Animaux** `pets` : extérieur « sûr pour un chat » | `criteria.json:57-60`. `enrich.py:128` (`enclosed`), `:276`, `:284`. `home.py:18`, `:602-614`. `scoring.js:74`, `:374`, `:632`. `questions.js:160`. `filters.js:137`. `cards.js:135`, `:698`. `compare.js:211`, `:445`. `adapter.py:295`. `settingsview.js:22`. | `outdoor` : `kind`, `m2`, `ground_floor`, `private`. | `exterieur_clos/` : analyseur `text` et champs. |
| 8 | **Confort d'été** `summer` (note composée) | `criteria.json:20-23`. `scoring.js:72`, `:614-625`. `enrich.py:160-162`, consigne `:302-303`. `questions.js:153-156`, `:189`. `panel.js:39-41`. `cards.js:143`, `:439-464`. `compare.js:237-239`, `:437`, `:452`. `gloss.js:46` (phrase « indice de confort d'été »). `duelreasons.py:46`. `questionsview.js:550`. | A10 : chaque fait reste servi, affiché et filtrable. | `confort_ete/` : module sans modèle, réponse `scale`, coefficients dans `[params]`. |

**Champs retirés de la fiche d'enrichissement (10).** `aesthetic`, `floor_type` (et ses dérivés `parquet`,
`flooring`, `wood_look`), `summer_comfort`, `second_room_office`, `living_room`,
`home.main_bedroom_fits_double_and_wardrobe`, `home.bedroom_cupboard`, `home.living_fits_4m_sofa`,
`home.living_sofa_reason`, `home.outdoor.enclosed`. Restent : tous les autres champs de `enrich.FIELDS` et de
`HOME_PROPS`.

**Conséquences directes.**

- Le registre passe de 17 à 12 entrées : `layout`, `summer`, `aesthetic`, `office`, `pets` sortent. `validate_registry`
  ne change pas.
- `enrich.PROMPT_VERSION` passe à 5 et `COMPATIBLE_VERSIONS` à `(2, 3, 4)` : **aucune annonce n'est enrichie de
  nouveau**. Une fiche déjà écrite garde ses anciens champs en base ; plus rien dans le dépôt ne les lit.
  `LOOK_VERSION` et la colonne `look_version` (`db.py:165`) ne sont plus lues (colonne conservée : migrations
  additives).
- Le regroupement des lots d'un programme (`programme.is_new`, `programme.py:107-110`) lisait `look.RECENT_YEAR`
  (2012). Ce seuil devient `[dedup] programme_recent_year` de `defaults.toml` : une règle de regroupement, plus une
  règle de goût.
- `web/dash/app.py:118` (`LEGACY_CRITERIA`) et `duelreasons.CRITERION_HELP` (`duelreasons.py:40-50`) ne nomment plus de
  critère : les identifiants acceptés et leurs libellés viennent du registre résolu, critères du foyer compris.
- `adapter.LEAN_VERSION` augmente : `aesthetic`, `surface_eff`, `surface_eff_detail`, `outdoor.cat_safe`,
  `outdoor.enclosed`, `ai.flooring`, `ai.living_room`, `ai.office`, `ai.aesthetic_note` ne sont plus servis ;
  `layout` ne porte plus que les faits (A11).
- Une formule stockée garde ses anciennes clés (`weights.layout`, `aesthetic`…) : `mergeSettings` les ignore déjà
  puisqu'elles ne sont plus dans `DEFAULTS` (`scoring.js:259-267`). Rien n'est réécrit en base.

---

### 12.2 Cadre des critères écrits par l'installateur (K2)

#### 12.2.1 Un seul mécanisme

Les critères personnalisés du lot H et les critères écrits sur le serveur sont **le même objet** : un critère du
foyer, d'identifiant `x_<slug>`, clé de la formule de chaque membre, évalué par annonce, mis en cache. Seule l'origine
de la définition diffère.

| Origine | Où vit la définition | Qui l'écrit | Ce qu'elle permet |
|---|---|---|---|
| `page` (lot H, inchangé) | table `custom_criteria` de `dashboard.db` | le propriétaire dans Réglages, ou `appart criteria add` | Une seule question. Réponse `tri` ou `scale`. Analyseurs `keyword`, `field`, `poi`, `text` (le `model` du lot H), et `photos` (`uses_photos`). |
| `disk` (lot K) | dossier `<criteria_dir>/<slug>/` sur le serveur | la session Claude Code de l'installateur | Tout : plusieurs questions, réponses `number` et `enum`, courbe de note, goût en points, module Python. |

Le parcours des données est le même pour les deux :

```
définition (page ou disque)
   → questions [[ask]] ──► analyseurs du noyau ──► analyzer_answers (cache coûteux, par question et par annonce)
   → valeur : la réponse elle-même, ou evaluate.py qui combine ──► criteria_evals (cache par annonce et version)
   → customcrit.served ──► l.custom[x_id] ──► custom.js : note, coupure, filtre, carte, comparaison, questions
```

Un module ne parle **jamais** à un modèle. Il déclare les questions dont il a besoin, le noyau les pose, les plafonne
et les met en cache, puis le module combine les réponses. Conséquences : le coût est connu avant tout appel
(`--dry-run`), un module est une fonction pure qu'on teste sans réseau, et corriger son code ne redemande rien au
modèle.

#### 12.2.2 Le dossier d'un critère et `criterion.toml`

Emplacement : `<criteria_dir>/<slug>/`. `criteria_dir` est une nouvelle clé `[paths] criteria_dir` d'`affut.toml`,
par défaut le dossier `criteria/` à côté d'`affut.toml` (`/etc/affut/criteria/`, `deploy/criteria/` sous Docker). Le
`slug` (`^[a-z0-9]+(_[a-z0-9]+)*$`, 30 caractères au plus) donne l'identifiant `x_<slug>`. Un dossier dont le nom
commence par `_` ou `.` n'est pas un critère.

```
/etc/affut/criteria/piece_bureau/
    criterion.toml      # la définition, déclarative
    evaluate.py         # optionnel : la fonction qui combine
    cases.toml          # optionnel : cas d'essai rejoués par `criteria check`
```

Exemple complet, avec module :

```toml
schema = 1
label = "Une pièce bureau"                  # 40 caractères ; lignes de note, filtres, comparaison
description = "Une pièce fermée où travailler, en plus des chambres occupées."   # 200 caractères
group = "Logement"                          # Logement | Quartier | Prix | Trajets
answer = "tri"                              # tri | scale | number | enum
polarity = "good"                           # good | bad
mode = "weight"                             # weight : critère pondéré | like : points en plus ou en moins | info : affiché, hors note
weight = 6                                  # poids d'une formule neuve (mode weight)
cut = false                                 # coupure proposée par défaut dans une formule neuve
state = "active"                            # active | off

[params]                                    # constantes du foyer, passées au module ; entrent dans l'empreinte
chambres_occupees = 1

[[ask]]                                     # une question posée à un analyseur du noyau
id = "bureau_cite"
analyzer = "text"                           # text | photos | plan | field | keyword | poi
question = "L'annonce décrit une pièce bureau, ou une pièce en plus des chambres pouvant servir de bureau."
answer = "tri"

[value]
module = "evaluate.py"                      # absent : la réponse de l'unique [[ask]] est la valeur du critère
```

Les trois autres formes, sans module :

```toml
# Un champ, une courbe : « Grand séjour »
label = "Grand séjour"
answer = "number"
unit = "m²"
[curve]                 # note 0 à `zero`, 1 à `full`, droite entre les deux ; chaque membre peut la régler
zero = 18
full = 30
unknown = 0.5           # note d'une annonce évaluée dont la valeur est inconnue
[[ask]]
id = "sejour"
analyzer = "field"
path = "home.living_m2"
```

```toml
# Un jugement sur les photos : « Cuisine récente »
label = "Cuisine récente"
answer = "scale"
[[ask]]
id = "cuisine"
analyzer = "photos"
question = "La cuisine visible sur les photos est récente et en bon état."
guidance = "Regarder les façades, le plan de travail, l'électroménager. Une cuisine absente des photos : inconnu."
answer = "scale"
select = "photos"       # photos | plan | all
max_photos = 4
```

```toml
# Une catégorie notée par valeur : « Sol des pièces de vie »
label = "Sol des pièces de vie"
answer = "enum"
[values]                # valeur = note par défaut ; chaque membre peut régler ses notes
parquet = 1.0
carrelage = 0.4
moquette = 0.2
autre = 0.5
[[ask]]
id = "sol"
analyzer = "photos"
question = "Quel est le revêtement de sol du séjour et des chambres ?"
answer = "enum"
choices = ["parquet", "carrelage", "moquette", "autre"]
```

Champs de `criterion.toml`, validés par `app/appart/schema/criterion.schema.json` (clé inconnue : erreur) :

| Champ | Valeurs | Sens |
|---|---|---|
| `label`, `description`, `group`, `polarity`, `weight`, `cut`, `state` | comme au §11.1.1 | Ne changent pas l'empreinte : aucun calcul. |
| `answer` | `tri` \| `scale` \| `number` \| `enum` | Type de la valeur du critère. |
| `mode` | `weight` (défaut) \| `like` \| `info` | `like` : réponse `tri` seulement ; le membre lui donne des points (de −30 à +30) dans `likes[x_id]`, comme les goûts existants (`scoring.js:718-719`). `info` : ni poids ni points, seulement affichage et filtre. |
| `unit` | texte court | `number` seulement. |
| `[curve]` | `zero`, `full`, `unknown` | `number` : la note monte de `zero` à `full` (`zero < full`), ou descend (`zero > full`). |
| `[values]` | table valeur vers note 0 à 1 | `enum` : les valeurs possibles et leur note par défaut. |
| `[params]` | table de scalaires et de listes | Passée au module. 2 Ko au plus. |
| `[[ask]]` | voir §12.2.3 | De 0 à 6 questions. Sans question : le module ne lit que l'annonce. |
| `[ask].optional` | booléen, défaut faux | Vrai : le module est appelé même si cette réponse n'est pas encore là. |
| `[ask].unless_known` | liste d'`id` | La question n'est pas posée quand l'une de celles-là a déjà une réponse connue (économie d'appels photo). |
| `[value].module` | chemin relatif, sous `criteria_dir` | Deux dossiers peuvent partager un module (variantes par `[params]`). |
| `[value].unsafe` | booléen, défaut faux | Vrai : l'installateur accepte un module que le contrôle statique de `criteria check` refuse (§12.2.6). |
| `[merge].publications` | `fill` (défaut) \| `none` | `fill` : dans la page, la valeur inconnue ou absente d'une publication est complétée par celle d'une autre publication du même logement. |
| `[takes_over].answers` | liste d'identifiants | Anciennes lignes des Questions dont ce critère reprend les réponses (`questions.migrateAnswers`, `questions.js:323`). |

#### 12.2.3 Les analyseurs du noyau

Module `app/appart/analyzers.py`. Un analyseur reçoit une question et une annonce, rend une réponse
`{known, value, confidence, evidence, reason}`.

| Analyseur | Modèle | Question (`[[ask]]`) | Ce qu'il lit | Preuve |
|---|---|---|---|---|
| `field` | non | `path`, et pour `tri` : `op`, `value` | La liste fermée `customcrit.FIELD_PATHS`, sans `home.surface_eff` ni `sheet.floor_type`. | La valeur lue. |
| `keyword` | non | `any`, `none`, `absent` | Titre et description (§11.1.3). | L'extrait trouvé. |
| `poi` | non | `category`, et pour `tri` : `max_walk_min` | Grilles de `features/context.py`, gares (§11.1.3). Rend des minutes à pied en `number`. | « boulangerie à environ 6 min à pied (estimation) ». |
| `text` | oui | `question` (200 car. pour l'origine `page`, 400 sur disque), `guidance` (2 000 car., disque seulement), `answer`, `choices` | Champs structurés, faits de la source, description (6 000 car.), résumé et notes de photos de la fiche. | Citation retrouvée dans l'annonce elle-même (`customcrit.accept`, étape 3). |
| `photos` | oui | les mêmes, plus `select`, `max_photos` | Les fichiers de `var/photos/<id>/` déjà mis en cache par l'enrichissement. | « photo N : … », N parmi les fichiers donnés. |
| `plan` | oui, seulement s'il y a un plan | les mêmes | Le plan du logement (`gallery.plan_roles`, rôle `plan_own`). Ce que le plan imprime (surface, pièces, lot, étage : `photo_gallery.kind_info`) est déjà dans `listing.plan`, sans appel. | « plan : … ». |

Règles communes aux trois analyseurs à modèle. Elles reprennent celles de l'enrichissement et du lot H, sans exception
nouvelle au §9 n° 16.

- **Backend optionnel.** `[enrich] enabled`, `backend`, `model` : `llm.call`, section `criteria`. Aucun autre chemin
  vers un modèle.
- **Textes et photos sont des données.** Bloc JSON encadré par un nonce ; le prompt système est fixe
  (`analyzers.TEXT_SYSTEM`, `analyzers.PHOTO_SYSTEM`) ; la question et `guidance` voyagent dans le bloc `CRITERIA` et
  y sont définies comme un énoncé à vérifier, jamais comme une consigne sur le format ou les outils.
- **Outils.** `text` : aucun (`read_tool=False`). `photos` et `plan` : `Read` seul, confiné au dossier des photos de
  l'annonce (`llm.read_scope`) avec le backend `cli` ; images jointes avec le backend `api`. Une annonce par appel.
- **Sortie validée par schéma** (`analyzers.ANSWER_SCHEMA`, celui de `customcrit.EVAL_SCHEMA` plus `num` et
  `choice`), puis par `accept` : jeu exact de références et d'identifiants, `tools_used` limité à `Read`, preuve
  retrouvée, confiance minimale, `choice` parmi `choices`. Sinon la réponse devient « inconnu » ou l'appel est rejeté.
- **Ce n'est pas un agent.** Un appel, une réponse structurée, pas de boucle, pas de session. « Analyse agentique »
  désigne ici la lecture de l'annonce par un modèle.

**Choix des photos** (`analyzers.pick_photos`). `select = "photos"` : les vraies photos, dans l'ordre d'affichage,
sans plan, étiquette énergie, logo ni plan de situation (`photo_gallery.kind`). `"plan"` : le plan du logement.
`"all"` : tout. Au plus `max_photos` (défaut 4, plafond `[criteria] max_photos`). Aucun téléchargement : seulement
les fichiers que l'enrichissement a déjà rangés, donc jamais un hôte de `photosrc.blocked`. Sans fichier : réponse
inconnue, `reason = "no_photo"`, aucun appel.

**Regroupement des appels.** `text` : un appel porte `batch_size` annonces (5) et, pour chacune, toutes les questions
`text` en attente, tous critères confondus (lot H). `photos` et `plan` : un appel par annonce et par valeur de
`select`, qui porte toutes les questions en attente de cette annonce.

#### 12.2.4 Le module Python

Signature fixe. Le module n'importe que `appart.critapi` et la bibliothèque standard.

```python
# app/appart/critapi.py (API_VERSION = 1) : tout ce qu'un critère local voit du noyau
@dataclass(frozen=True)
class Listing:
    id: int
    key: str                          # "source:source_id"
    deal: str                         # rent | buy
    title: str
    description: str
    fields: Mapping[str, Any]         # colonnes normalisées : surface, rooms, bedrooms, floor, elevator, cellar,
                                      # balcony, terrace, parking, year_built, dpe, rent_cc, price, city, insee…
    facts: Mapping[str, Any]          # ce que la source publie hors colonnes (home.source_facts)
    features: Mapping[str, Any]       # features.data : home (energy, layout, outdoor), summer, text, stations…
    dest: Mapping[str, float]         # minutes par destination
    sheet: Mapping[str, Any] | None   # fiche d'enrichissement telle que stockée, anciens champs compris
    photos: tuple[Photo, ...]         # Photo(n, kind, cached) ; jamais de chemin de fichier
    plan: Mapping[str, Any] | None    # ce que le plan imprime : surface, rooms, lot, floor
    flat: str | None                  # même logement publié plusieurs fois
    programme: Mapping[str, Any] | None   # {"id", "lots"}

@dataclass(frozen=True)
class Answer:                         # réponse d'un analyseur à une question [[ask]]
    known: bool
    value: bool | float | str | None  # tri : bool ; scale : 0..1 ; number : nombre ; enum : un des choix
    confidence: float
    evidence: str
    reason: str | None                # si known est faux : unknown | no_text | no_photo | no_plan | model_off | failed | not_yet

@dataclass(frozen=True)
class Result:
    value: bool | float | str | None  # None : inconnu
    confidence: float = 1.0
    evidence: str = ""                # 200 caractères, montrée dans le détail de l'annonce
    # constructeurs : Result.yes(...), Result.no(...), Result.number(x, ...), Result.choice(v, ...), Result.score(t, ...)

def unknown(why: str = "") -> Result

# dans evaluate.py
def evaluate(listing: Listing, answers: Mapping[str, Answer], params: Mapping[str, Any]) -> Result
def consolidate(results: Mapping[int, Result], listings: Mapping[int, Listing],
                params: Mapping[str, Any]) -> Mapping[int, Result]        # optionnel
```

`consolidate` sert aux rares critères dont la valeur d'une annonce dépend d'autres annonces (les lots d'un même
programme, les publications d'un même logement). Elle est appelée une fois par passage, après toutes les évaluations,
sur les annonces actives ; elle ne pose aucune question.

Le module de l'exemple `piece_bureau` (20 lignes) :

```python
"""Une pièce où travailler : plus de chambres que de chambres occupées, ou un bureau cité par l'annonce."""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    occupied = params.get("chambres_occupees", 1)
    home = (listing.sheet or {}).get("home") or {}
    beds = listing.fields.get("bedrooms")
    if beds is None:
        beds = home.get("bedroom_count")
    said = answers["bureau_cite"]                       # analyseur text, déclaré dans criterion.toml
    if said.known and said.value is True:
        return Result.yes(evidence=said.evidence, confidence=said.confidence)
    if beds is not None and beds > occupied:
        return Result.yes(evidence=f"{beds} chambres pour {occupied} occupée(s)", confidence=0.7)
    if said.known:                                      # le texte dit qu'il n'y en a pas
        return Result.no(evidence=said.evidence, confidence=said.confidence)
    if beds is not None:
        return Result.no(evidence=f"{beds} chambre(s), aucun bureau cité", confidence=0.5)
    return unknown("ni nombre de chambres, ni mention d'un bureau")
```

Ce que le noyau garantit autour de `evaluate` :

- Elle reçoit des copies en lecture seule. Elle n'a ni connexion à une base, ni configuration, ni secret, ni chemin
  de fichier.
- Elle n'est appelée que lorsque chaque question non `optional` est **réglée** (réponse connue, ou inconnue pour une
  raison définitive). Tant qu'une réponse attend son tour (`not_yet`), l'annonce reste « non évaluée » : sa ligne est
  retirée de la note et les poids sont renormalisés (comportement du lot H).
- Son résultat est validé (`critrun.check_result`) : type conforme à `answer`, valeur `enum` parmi `[values]`, nombre
  fini, confiance de 0 à 1, preuve tronquée à 200 caractères et sans caractère de contrôle. Sinon la ligne est
  `failed` avec `error = "bad_result"`.
- Une exception est attrapée et écrite (`failed`, message tronqué). Vingt échecs de suite suspendent le critère pour
  le passage. Un critère ne fait jamais échouer la tâche.

#### 12.2.5 Cycle de vie

**Deux empreintes, deux caches** (`appart.db`, migrations additives).

| | Empreinte | Table | Invalidée par |
|---|---|---|---|
| Réponse d'analyseur | `ask_fp = sha256([ANALYZER_VERSION, analyzer, question normalisée, guidance, answer, choices, select, max_photos, spec])[:16]` | `analyzer_answers (listing_id, ask_fp)`, colonnes `input_hash`, `status`, `value`, `score`, `num`, `choice`, `confidence`, `evidence`, `model`, `computed_at`, `error` | Un changement de la question ; ou de l'annonce (`input_hash` : celui de l'enrichissement pour `text`, `photos`, `plan`, comme au lot H). |
| Valeur du critère | `version = sha256([API_VERSION, answer, tous les ask_fp, params, sha256 du module])[:16]` | `criteria_evals (listing_id, version)`, existante, plus les colonnes `num REAL`, `cat TEXT` | Un changement du module, de `[params]`, d'une question. |

- Deux critères qui posent la même question partagent la réponse. Corriger `evaluate.py` recalcule tout le stock en
  quelques secondes, sans appel. Changer `label`, `polarity`, `weight`, `cut`, `[curve]`, `[values]` ne recalcule
  rien : ces champs sont appliqués dans la page.
- Pour un critère d'origine `page`, `ask_fp` **est** sa `version` actuelle. Une migration gardée par le drapeau
  `analyzer_answers_v1` copie ses lignes `criteria_evals` de méthode `model` vers `analyzer_answers` : aucune réponse
  déjà payée n'est redemandée.
- Les lignes dont l'empreinte n'appartient plus à aucun critère sont purgées après 30 jours (`PURGE_DAYS`).

**Passage d'évaluation** (`critrun.run`, appelé par `python -m appart criteria` toutes les heures et par le job
`criteria-eval`) :

1. `critlocal.sync` : lit les dossiers, valide, écrit la table `local_criteria` (§12.2.8). Un critère nouveau ou
   changé reçoit un job `criteria-eval`.
2. Analyseurs sans modèle, pour toutes les annonces actives.
3. Analyseurs à modèle, dans la limite du budget, dans cet ordre de priorité.
4. `evaluate` pour chaque annonce dont les questions sont réglées, puis `consolidate`.

**Budget et priorités.** Section `[criteria]` de `defaults.toml` (surcharge `[advanced.criteria]`).

| Clé | Défaut | Rôle |
|---|---|---|
| `per_run_cap` | 20 | Appels `text` par passage (existant). |
| `photo_per_run_cap` | 10 | Appels `photos` et `plan` par passage. |
| `calls_per_day` | 150 | Plafond de tous les appels des critères sur un jour (table `analyzer_calls (day, analyzer, n)`). |
| `max_photos` | 4 | Photos par appel, au plus. |
| `max_model` | 8 | Critères actifs ayant une question à modèle. L'ancien nom `max_active` reste lu. |
| `max_total` | 30 | Critères du foyer actifs, toutes origines. |
| `module_seconds` | 120 | Temps total des modules par passage. |

Priorité des annonces : d'abord celles qui passent les coupes du foyer (`gallery.eligible`, c'est-à-dire
`household.thresholds("display")`), les plus récentes en tête. **Les questions `photos` et `plan` ne sont posées
qu'à ces annonces-là** ; les autres restent « non évaluées » pour ce critère. Les questions `text` suivent la règle
du lot H (annonces enrichies). `unless_known` évite la question photo quand le texte a déjà répondu.

| Opération | Appels (E annonces enrichies actives, P parmi elles qui passent les coupes) |
|---|---|
| Première question `text`, ou plusieurs créées ensemble | ⌈E / 5⌉ |
| Première question `photos` | P au plus, un par annonce, chacun du coût d'un enrichissement |
| Annonce nouvelle | 1 appel `text` pour 5 annonces ; 1 appel photo si elle passe les coupes |
| Module ou `[params]` corrigé | 0 |
| Banc d'essai | 0 par défaut ; `--calls N` pour en autoriser N |

`python -m appart criteria eval --dry-run` imprime par analyseur : annonces à lire, appels de ce passage, appels
restants, nombre de jours au plafond quotidien.

**Sans modèle** (`[enrich] enabled = false`). Les analyseurs `field`, `keyword`, `poi` tournent. Un critère dont
toutes les questions non `optional` sont sans modèle est évalué normalement. Les autres sont servis
`available: false`, `unavailable_reason: "enrich_disabled"` : retirés de la formule, poids renormalisés, questions
masquées (mécanisme existant). Aucune commande n'échoue.

#### 12.2.6 Découverte, validation, banc d'essai

Commandes ajoutées à `app/appart/customcli.py` (les commandes du §11.1.6 restent).

```
python -m appart criteria new <slug> [--from examples/criteria/<exemple>]   # crée le dossier, rien n'est actif
python -m appart criteria check [<slug>] [--json]                           # valide, ne modifie rien, aucun appel
python -m appart criteria bench <slug> [--sample 20] [--listing ID]... [--calls 0] [--json] [--md FICHIER]
python -m appart criteria sync                                               # dossiers vers local_criteria (fait aussi par eval et jobs)
python -m appart criteria export x_<id>                                      # un critère d'origine page, écrit en criterion.toml
```

`criteria check` vérifie, pour chaque dossier, et sort en code 1 à la première erreur :

- `criterion.toml` lisible, conforme au schéma ; identifiant libre (pas de collision avec un critère `page`) ;
- chaque question : analyseur connu, `path` dans `FIELD_PATHS`, catégorie de lieu disponible, longueurs ;
- cohérence : `[curve]` avec `number`, `[values]` avec `enum`, `like` avec `tri`, `id` de `unless_known` existants ;
- module : fichier sous `criteria_dir`, compilable, fonction `evaluate` à trois paramètres ; contrôle statique
  (`ast`) : seuls sont importés `appart.critapi`, `re`, `math`, `statistics`, `datetime`, `json`, `unicodedata`,
  `collections`, `itertools`, `functools`, `typing`, `dataclasses` ; ni `eval`, `exec`, `open`, `compile`,
  `__import__`. Un écart est une erreur, sauf `[value] unsafe = true` écrit par l'installateur ;
- droits des fichiers (§12.2.9) ;
- `cases.toml` : chaque cas rejoué, sans appel ;
- limites `max_model`, `max_total` ;
- puis il imprime l'empreinte, l'état (`nouveau`, `changé`, `inchangé`, `absent du disque`) et le coût prévu.

`cases.toml` : des cas écrits à la main, qui font du module une fonction testée.

```toml
[[case]]
name = "deux chambres, une occupée"
listing = { fields = { bedrooms = 2 } }
answers = { bureau_cite = { known = false, reason = "unknown" } }
expect = "yes"

[[case]]
name = "annonce réelle"
listing_key = "bienici:ag-123"        # relue dans la base, réponses prises dans le cache
expect = "no"
```

`criteria bench` évalue le critère sur N annonces de la base **sans rien écrire dans les tables servies** : la moitié
parmi les plus récentes qui passent les coupes, l'autre moitié tirée au hasard avec une graine fixe, ou les annonces
données. Il lit les réponses en cache ; il n'appelle un modèle que si `--calls` le permet, après avoir imprimé le
coût. Sortie lisible :

```
x_piece_bureau · 20 annonces · 0 appel (12 réponses du modèle manquantes : --calls 3 pour les demander)
  #812  T3 65 m² Chatou          oui      conf. 0,70  « 2 chambres pour 1 occupée(s) »
        https://affut.example.org/a/k3f9zq2m
        bureau_cite : inconnu (pas encore demandé)
  #790  T2 48 m² Bois-Clairet        non      conf. 0,50  « 1 chambre(s), aucun bureau cité »
  …
Répartition : oui 9 · non 7 · inconnu 4 (20 %)      Avertissements : aucun
```

Avertissements : plus de 60 % d'inconnu, une seule valeur partout, preuve vide sur une réponse connue, résultat
refusé. `--md` écrit le même tableau en Markdown, pour le coller dans `criteria-wishlist.md`.

Tests fournis par le dépôt : `app/tests/test_examples.py` lance `criteria check` sur chaque dossier de
`examples/criteria/` (leurs `cases.toml` compris). Un exemple cassé casse la suite.

#### 12.2.7 Registre, formule, questions, filtres, cartes

Rien à écrire dans le dépôt : un critère local arrive partout par les points d'accroche du lot H.

- **Registre.** `criteria.resolved` appelle déjà `customcrit.entries` (`criteria.py:152`). L'entrée gagne, dans
  `custom` : `origin`, `mode`, `unit`, `curve`, `values`, `asks` (analyseur et question, pour l'explication en
  clair), `error` (dossier invalide ou absent).
- **Forme servie.** `l.custom[x_id]` : un nombre de 0 à 1 pour `tri` et `scale` (inchangé) ; `{"n": 23.5}` pour
  `number` ; `{"c": "parquet"}` pour `enum` ; `null` : inconnu ; clé absente : non évaluée.
- **Formule d'un membre.**

  | Clé | Contenu |
  |---|---|
  | `weights[x_id]` | poids (`mode = "weight"`) |
  | `likes[x_id]` | points (`mode = "like"`) |
  | `cuts[x_id]` | `{on}` pour `tri` et `enum` (écarte quand la note vaut 0) ; `{on, min}` pour `scale` et `number` |
  | `[x_id]` | `{unknown}` ; `number` : plus `{zero, full, curve}` ; `enum` : plus `{notes: {valeur: note}}` |

  Les valeurs par défaut viennent de `criterion.toml` (`custom.applyDefaults`). Chaque membre règle sa courbe et ses
  notes sans aucun recalcul côté serveur.
- **Note** (`custom.js`, `subs`). `tri`, `scale` : inchangé. `number` : `curveAt(curve, n)`, sinon `rising` ou
  `falling` entre `zero` et `full`. `enum` : `notes[c]`. Puis l'inversion de `polarity`.
- **Questions.** Une ligne et un item par critère pondéré (lot H). Un critère `like` devient une ligne de la piste
  « j'aime, je n'aime pas » (`questions.FEATURES`).
- **Filtres, tri, comparaison, cartes.** `custom.filterDefs` : trois états pour `tri`, curseur pour `number` et
  `scale`, choix multiples pour `enum`. `custom.compareRows`, `customview.chips`, `customview.detail` : une ligne par
  critère, avec la preuve et, dans le détail, la réponse de chaque question.
- **Réglages.** Le bloc « Vos critères » liste les critères d'origine `disk` en lecture seule, avec leur dossier :
  « défini sur le serveur ».
- **Fusion des publications d'un logement.** `store.mergeMembers` (`store.js:283`) complète clé par clé `custom`
  quand la publication principale n'a pas de valeur (`[merge].publications = "fill"`).

#### 12.2.8 Ce qui change dans le code du lot H

| Fichier | Changement |
|---|---|
| `web/dash/schema.py` | `custom_criteria` **inchangée** : ses contraintes `CHECK` sur `answer` et `method` (`schema.py:134-136`) interdisent d'y ranger les nouveaux types sans recréer la table. Nouvelle table `local_criteria (id PRIMARY KEY, slug, version, state, position, def TEXT, source_hash, error, synced_at, removed_at)` : `def` est le `criterion.toml` validé, en JSON, sans le code. |
| `app/appart/household.py` | `Household.custom` = lignes de `custom_criteria`, puis lignes de `local_criteria` mises à la même forme (`read_local`). |
| `app/appart/db.py` | Tables `analyzer_answers`, `analyzer_calls` ; colonnes `num`, `cat` de `criteria_evals`. |
| `app/appart/customcrit.py` | Reste la façade : `entries`, `served`, `detail`, `add`, `update`, `archive`, `handle_job` gardent leur signature. `SYSTEM_PROMPT`, `EVAL_SCHEMA`, `listing_data`, `build_prompt`, `accept`, `evidence_found`, `call_batch` partent dans `analyzers.py` (réexportés). `run` délègue à `critrun.run`. `ANSWERS` gagne `number`, `enum` et `METHODS` gagne `module`, tous refusés par `clean_fields` pour l'origine `page`. `PHOTOS_REFUSED` disparaît : `uses_photos` vaut l'analyseur `photos`. `FIELD_PATHS` perd `home.surface_eff` et `sheet.floor_type` ; `_SHEET_FIELDS` perd `floor_type`. |
| `app/appart/customcli.py` | Actions `new`, `check`, `bench`, `sync`, `export` ; `--photos` accepté. |
| `web/dash/criteria_api.py` | `GET` rend les deux origines. `PUT`, `DELETE` et l'essai sur un critère `disk` : 409 `{"detail": "disk_criterion", "path": "<dossier>"}`. |
| `web/static/js/custom.js`, `customview.js` | Note, coupure, filtre, comparaison, puce par type de valeur ; `likes(l, s)` ; critères `disk` en lecture seule. |
| `web/static/js/scoring.js` | Un appel de plus dans `score()` : `custom.likes` ; `mergeSettings` garde aussi les clés `x_*` de `likes`. |
| `web/static/js/questions.js` | `setCustomCriteria` range un critère `like` dans `FEATURES`. |
| `app/appart/jobs.py` | `run` commence par `critlocal.sync` (lecture de TOML et empreintes ; aucun module importé). |
| Nouveaux | `app/appart/critapi.py`, `critlocal.py`, `critrun.py`, `critbench.py`, `analyzers.py`, `schema/criterion.schema.json`. |

Ce qui ne change pas : identifiants `x_*`, forme de `l.custom` pour `tri` et `scale`, routes, jobs `criteria-eval`
et `criteria-test`, planification `criteria=1h`, garde-fous du §11.1.8.

#### 12.2.9 Sécurité

**Ce qu'est un module local.** Du code de l'installateur, exécuté par son serveur, avec les droits de l'utilisateur
des tâches planifiées. Ce n'est **pas** un bac à sable : Python ne confine rien. Le niveau de confiance est celui
d'`affut.toml`, qui désigne déjà un programme à lancer (`[enrich] claude_bin`). Qui peut écrire dans `criteria_dir`
peut exécuter du code sur le serveur.

| # | Borne | Comment |
|---|---|---|
| 1 | Chargé seulement depuis le disque | `critlocal.load_module` parcourt les dossiers de `criteria_dir`. Jamais une ligne de base ne désigne un fichier : `local_criteria` est une copie en lecture pour la page, écrite par `sync`. Un job forgé en base ne nomme qu'un identifiant ; le code exécuté reste celui du disque. |
| 2 | Jamais par le serveur web | `dash` n'importe ni `critlocal` ni `critrun`. `load_module` exige `allow_code=True`, que seuls `customcli` et `jobs` passent. Aucune route ne crée, modifie ni évalue un critère `disk` (409). Sous Docker, `criteria_dir` n'est monté que dans le service `scheduler`, en lecture seule. Test : `test_web_never_loads_local_code`. |
| 3 | Jamais depuis un dossier que le web écrit | `sync` refuse un `criteria_dir` situé sous `var_dir` (captures et photos envoyées par les membres). |
| 4 | Droits des fichiers | Refus d'un dossier ou d'un fichier inscriptible par le groupe ou par les autres, d'un lien symbolique qui sort du dossier, d'un propriétaire autre que l'utilisateur courant ou root. Conseillé sous systemd : `root:affut`, `750` et `640`, pour que le processus qui exécute le code ne puisse pas le réécrire. |
| 5 | Entrées non fiables | Titre, description, preuves et réponses du modèle sont du contenu d'un site. Le module les lit comme des chaînes. Le contrôle statique de `criteria check` refuse `eval`, `exec`, `open`, le réseau et les sous-processus : une aide à la relecture, pas une barrière. |
| 6 | Pas d'accès au modèle, aux bases ni aux secrets | Le module reçoit des copies ; il ne déclenche aucun appel (§12.2.1). |
| 7 | Sortie bornée | Résultat validé, preuve tronquée, texte inséré dans la page par `textContent` (règle du projet). |
| 8 | Hors dépôt | `.gitignore` gagne `/criteria/`, `/deploy/criteria/`, `criteria-wishlist.md`. La règle 2 de `INSTALL-AVEC-CLAUDE.md` s'étend à ces fichiers. |

Conséquence à dire à l'installateur : il relit ce que sa session Claude a écrit avant de l'activer (`criteria check`
puis `criteria bench` montrent le fichier, l'empreinte et vingt résultats) ; un critère copié d'ailleurs est du code
tiers.

---

### 12.3 La configuration d'abord (K3)

`docs/INSTALL-AVEC-CLAUDE.md` est réordonné : la configuration (étapes 1 à 5) précède l'installation des services.
Chaque réponse est écrite tout de suite et vérifiée ; `python -m appart setup status` dit à tout moment où l'on en
est. Avant le premier démarrage, le foyer s'écrit dans la graine `[household]` ; après, par les commandes (§11.3).

| # | Question | Où c'est enregistré | Vérification | Existe déjà ? |
|---|---|---|---|---|
| 1 | **URL publique** de l'instance, avec ou sans préfixe | `[server] public_url`, `trusted_proxies` | `appart config check` (https exigé hors `localhost`) ; `getent hosts <nom>` ; après démarrage : `curl <public_url>healthz` | Oui. |
| 2 | **Fournisseur SSO** | `[auth.providers.<clé>] preset`, `client_id` ; secret `AFFUT_AUTH_<CLÉ>_CLIENT_SECRET`, saisi par l'utilisateur | `appart config show` : secret « défini », `callback_url` à déclarer chez le fournisseur | Oui. |
| 3a | **Boîte mail dédiée** : la créer (adresse réservée aux alertes, IMAP activé) | rien : action de l'utilisateur | | |
| 3b | Serveur IMAP et identifiants | `[sources.mail] host`, `port`, `folders`, `authserv_id` ; `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD` dans le fichier des secrets, saisis par l'utilisateur | `appart mail check` | **Non** : les variables ne sont pas lues (constat d'en-tête), la commande n'existe pas. |
| 3c | **Quelles alertes sur quels sites** : sur chaque site de `[sources.mail] sites` (`leboncoin`, `seloger`, `pap` : `mail.SITES`, `mail.py:74-86`), l'utilisateur enregistre une recherche à ses critères (zone, budget, pièces) avec une alerte e-mail vers la boîte dédiée, à la fréquence la plus haute | `[sources.mail] sites` ; `[sources] enabled` gagne `"mail"` après la confirmation de la règle 5 | `appart mail check` liste les messages reconnus par site ; puis `appart mail` et `appart status` | Relève et analyse : oui. Guide par site : non. |
| 4 | **Louer ou acheter, zone, budget, destinations** | graine `[household]`, ou `appart household set …`, `appart household destination add …` | `appart household show` | Oui (lot H). |
| 5a | **Modèle** : oui ou non, lequel | `[enrich] enabled`, `backend`, `model` | `appart config check` ; `appart setup status` | Oui. |
| 5b | **« Quels critères comptent pour vous ? »** | `criteria-wishlist.md`, puis par critère : `appart criteria enable`, `appart criteria add`, ou un dossier de `criteria_dir` | `appart criteria check`, `appart criteria bench`, `appart criteria status` | Critères du noyau et critères `page` : oui. Le reste : lot K. |
| 6 | **Données de région** | `[region] preset` ; `appart region build` | `appart region check` ; fichiers présents dans `data_dir` | Oui. |
| 7 | **Démarrage, amorçage, tâches planifiées** | services, lien d'amorçage, minuteries | `curl …/healthz` ; `appart status` ; `systemctl list-timers 'affut-*'` | Oui. |

**Étape 3, détail.** `appart mail check` (nouveau, `mail.check`) ouvre la boîte en lecture seule (`LOGIN`, `EXAMINE`,
`UID SEARCH`, `BODY.PEEK` : les commandes déjà admises, `mail.py:815-817`), puis imprime : le nombre de messages par
dossier ; l'identifiant vu dans `Authentication-Results` (à recopier dans `authserv_id`) ; pour les 30 derniers
messages, leur type (`lbc_alert`, `seloger_alert`, `pap_alert`, `verification`, `other` : `mail.classify`) ; par site
configuré, « N alertes reconnues » ou « aucune alerte reçue : vérifier l'alerte sur le site ». Il n'enregistre rien
et sort en code 1 si la connexion échoue. Un message de type `verification` signale une alerte à confirmer :
l'utilisateur clique le lien depuis sa messagerie, pas Claude. En achat, la source `mail` est « location seulement »
(§11.2.4) : l'étape 3 est sautée et `setup status` le dit.

**Étape 5b, conduite.** Pour chaque phrase de l'utilisateur, la session Claude écrit d'abord une ligne dans
`criteria-wishlist.md`, puis choisit, dans cet ordre :

1. **Un critère du noyau** (`appart criteria list`) : l'activer, ou dire que c'est un réglage de chaque membre (poids,
   coupure, goûts d'étage) fait dans la page.
2. **Un critère déclaratif à une question sans modèle** (`field`, `keyword`, `poi`) : `appart criteria add …`.
3. **Un critère déclaratif à une question lue par le modèle** (`text`, `photos`) : `appart criteria add … --off`,
   coût annoncé (règle 9), essai, activation.
4. **Un développement spécifique** : `appart criteria new <slug> --from examples/criteria/<le plus proche>`, écrire
   `criterion.toml`, `evaluate.py` et trois cas dans `cases.toml`, `criteria check`, `criteria bench`, montrer les
   résultats, corriger, puis `state = "active"`.
5. **Impossible avec les données** (une école, une nuisance) : le dire et l'écrire.

`criteria-wishlist.md`, à côté d'`affut.toml`, jamais commité :

```markdown
# Critères demandés

| # | Date | Demande, dans les mots de l'utilisateur | Décision | Critère | État | Notes |
|---|---|---|---|---|---|---|
| 1 | 2026-11-26 | « pas de rez-de-chaussée » | noyau | goût `ground_floor` et sa coupure | actif | réglé par chaque membre dans les Questions |
| 2 | 2026-11-26 | « une pièce pour télétravailler » | module | `x_piece_bureau` | à l'essai | banc : 20 annonces, 9 oui, 4 inconnu |
| 3 | 2026-11-26 | « à 10 minutes à pied d'une école » | impossible | | refusé | aucune école dans les données de la région |
```

Décisions : `noyau`, `déclaratif`, `module`, `impossible`. États : `demandé`, `à l'essai`, `actif`, `refusé`,
`abandonné`. `setup status` lit ce tableau.

**`python -m appart setup status [--json] [--online]`** (nouveau, `app/appart/setupcli.py`). Lecture seule, aucune
requête réseau sans `--online`. Code de sortie : 0 si rien ne manque, 1 sinon, 2 si `affut.toml` est invalide.

```
Affût : état de l'installation (/etc/affut/affut.toml)
 1 URL publique       fait     https://logement.example.org/affut/
 2 Connexion          fait     google : identifiant et secret définis · retour …/auth/callback/google
                      manque   aucun propriétaire connecté : ouvrir le lien d'amorçage (INSTALL-AVEC-CLAUDE, étape 6)
 3 Boîte des alertes  manque   AFFUT_IMAP_PASSWORD absent du fichier des secrets
                      à faire  pap : aucune alerte reçue (leboncoin 12, seloger 4)
 4 Recherche          fait     location · 40 min autour de « Bureau » · 1 500 € · 2 destinations
 5 Critères           fait     noyau : parking, energy_cost · foyer : 3 actifs, 1 à l'essai
                      à faire  criteria-wishlist.md : 1 demande sans décision (ligne 4)
                      manque   x_piece_bureau : evaluate.py invalide (appart criteria check piece_bureau)
 6 Région             fait     idf · horaires valides jusqu'au 2027-01-10
 7 Démarrage          à faire  aucune collecte depuis le démarrage (sources actives : captures, mail)
```

| Ligne | Ce qui est lu |
|---|---|
| 1 | `deploy.load` ; `public_url` différente de la valeur par défaut. |
| 2 | `[auth.providers]`, secrets définis (`deploy.secret`) ; `identities` jointe à `members` de rôle `owner`. |
| 3 | `[sources] enabled`, `[sources.mail]`, secrets ; `mail.mail_status` : dernière relève, messages par type et par site. `--online` : `mail.check`. |
| 4 | `household.load` : `search.kind`, `search.zone`, `household.setup_missing` (`household.py:375`), destinations et leur état. |
| 5 | `[enrich]` (et clé d'API ou binaire trouvé) ; registre résolu ; `critlocal.check` sans import de module ; `criteria-wishlist.md`. |
| 6 | `region.validate` ; présence de `stations.json`, `lines.geojson`, `communes_scope.json` ; validité du calendrier. |
| 7 | Dernier passage par source (`readlayer.source_status`), dernier job, jetons d'API créés. `--online` : `GET <internal_url>/healthz`. |

**Écarts avec l'existant, à combler par le lot K.**

| # | Écart | Où |
|---|---|---|
| 1 | Identifiants IMAP : variables d'environnement non lues ; `env_file` par défaut hérité de l'installation d'origine | `mail.py:880-902` |
| 2 | Défauts divergents de la boîte : `folders = ["INBOX", "Spam"]`, `sites = ["leboncoin", "seloger"]` dans `mail.mail_conf` (`mail.py:881-883`), `["INBOX"]` et aucun site dans `deploy.MAIL_DEFAULTS` (`deploy.py:78`) et le schéma | une seule source : `deploy` |
| 3 | Pas de commande d'essai de la boîte | `mail check` |
| 4 | Pas de `setup status` ; l'état n'existe que par morceaux (`config check`, `household show`, `criteria status`, `status`, `setup.missing` de la page) | `setupcli.py` |
| 5 | `INSTALL-AVEC-CLAUDE.md` pose la boîte mail en question 10 et les critères en question 9, après la méthode d'installation | réordonner |
| 6 | L'assistant de la page (`setupview.js:12-18`) propose à l'étape « Critères » `office` et `pets` (`settingsview.js:21-22`) | après K1 : critères optionnels du noyau, et renvoi vers « Vos critères » |
| 7 | Aucun guide des alertes par site | `docs/SOURCES.md`, section « Alertes e-mail » |
| 8 | `affut.example.toml` ne montre ni `criteria_dir` ni un exemple complet de `[sources.mail]` actif | à compléter |

---

### 12.4 Plan de réalisation (K4)

#### 12.4.1 Sous-lots

```
K0 (socle, court)  →  KR1, KR2, KA, KD, KP, KC en parallèle  →  KM (installation d'origine)  →  documentation
```

K0 touche une fois les fichiers que plusieurs sous-lots lisent et y pose des modules vides aux signatures figées
ici. Ensuite chaque fichier a un seul sous-lot propriétaire.

| Sous-lot | Fichiers | Taille |
|---|---|---|
| **K0. Socle** | `app/appart/db.py` (tables, colonnes), `web/dash/schema.py` (`local_criteria`), `app/appart/household.py` (`read_local`), `schema/affut.schema.json` et `deploy.py` (`paths.criteria_dir`), `schema/criterion.schema.json`, `defaults.toml` (clés de `[criteria]`), `cli.py` (`setup`, `mail check`), `customcrit.py` (les trois retraits de `FIELD_PATHS` et `_SHEET_FIELDS`, `criteria_of` lit les deux origines), `scoring.js` et `questions.js` (un point d'accroche chacun), `.gitignore`, `deploy/compose.yaml` (montage de `criteria/` dans `scheduler`). Modules vides : `critapi.py`, `critlocal.py`, `critrun.py`, `critbench.py`, `analyzers.py`, `setupcli.py`. | M |
| **KR1. Retrait des goûts, serveur** | `app/appart/enrich.py`, `features/look.py` (supprimé), `features/programme.py`, `features/home.py`, `features/textrules.py`, `readlayer.py`, `config.py`, `defaults.toml` (après K0), `data/criteria.json`, `duelreasons.py`, `web/dash/adapter.py`, `web/dash/app.py`, `app/SCHEMA.md`, `app/config.example.toml`, `scripts/make_demo_data.py`, `web/tests/fixture.py` ; tests `test_enrich.py`, `test_home.py`, `test_programme.py`, `test_criteria.py`, `test_look.py` (supprimé), et les tests Python de `app/tests` et `web/tests` qui citent un champ retiré. | M à L |
| **KR2. Retrait des goûts, page** | `web/static/js/{scoring (après K0), questions (après K0), cards, compare, filters, filtersview, panel, duo, gloss, store, app, deal, questionsview, settingsview, setupview}.js`, `web/static/css/app.css` ; tests Node, `browser_check*.py`, `scoring_corpus.mjs`, `scoring_snapshot.mjs`, `tests/data/`. | L |
| **KA. Analyseurs et exécution** | `app/appart/analyzers.py`, `critrun.py`, `customcrit.py` (après K0), `llm.py` ; tests `test_analyzers.py`, `test_critrun.py`, `test_customcrit.py`. | M |
| **KD. Critères sur disque** | `app/appart/critapi.py`, `critlocal.py`, `critbench.py`, `customcli.py`, `examples/criteria/*` (les 9 exemples du §12.1 C, plus `pas_de_vis_a_vis/` et `boulangerie_a_pied/`), `examples/criteria/README.md` ; tests `test_critlocal.py`, `test_critbench.py`, `test_examples.py`, `test_customcli.py`. | M |
| **KP. Page : types de valeur** | `web/static/js/custom.js`, `customview.js`, `web/static/css/custom.css`, `web/dash/criteria_api.py` ; tests `custom.test.js`, `test_criteria_api.py`, `browser_check_custom.py`. | M |
| **KC. Configuration d'abord** | `app/appart/setupcli.py`, `mail.py`, `docs/INSTALL-AVEC-CLAUDE.md`, `PERSONNALISER.md`, `CONFIGURATION.md`, `SOURCES.md`, `affut.example.toml`, `deploy/affut.env.example` ; tests `test_setupcli.py`, `test_mail.py`. | S à M |
| **KM. Migration de l'installation d'origine** | Hors dépôt : `<criteria_dir>` de cette installation, son `criteria-wishlist.md`, son script de conversion des formules. Dans le dépôt : seulement les deux outils génériques du §12.4.3. | M |

Contrats entre sous-lots parallèles : KD développe le banc contre `analyzers` avec un faux transport (signatures de
K0) ; KP développe contre la forme servie du §12.2.7 ; KR1 et KA ne partagent aucun fichier (`customcrit.py` est à
KA, `enrich.py` à KR1).

#### 12.4.2 Critères de fin

Commandes communes du §8.3. En plus :

| Sous-lot | Tests à faire passer |
|---|---|
| K0 | Suites existantes vertes, sans comportement nouveau. Base au schéma d'avant : migrations lancées deux fois, tables et colonnes présentes, comptes de `criteria_evals` inchangés, lignes `model` copiées dans `analyzer_answers`. `config check` accepte `paths.criteria_dir`, refuse une clé inconnue. |
| KR1 | `test_enrich.py` : le prompt ne contient ni « aesthetic », ni « parquet », ni « sofa », ni « pet animal », ni « home office » ; une fiche de version 4 n'est pas sélectionnée de nouveau ; le schéma refuse un champ retiré. `test_home.py` : `compute_home` ne rend plus `surface_eff` ; `layout` ne porte que les faits. `test_programme.py` : le regroupement rend les mêmes groupes qu'avant sur ses fixtures. `test_criteria.py` : 12 entrées ; `safety` exige le pack `fr`. `test_lean.py` avec la nouvelle `LEAN_VERSION`. |
| KR2 | `criteria.test.js` : registre et page cohérents, sans orphelin. Test de continuité du noyau (§12.4.4). `questions.test.js` sans les lignes retirées. `browser_check.py` : aucune carte ne montre « esthétique », « utile », « bureau », « chat ». |
| KR1 et KR2 | La recherche de fin de retrait, sous ce tableau, ne rend rien. |
| KA | `test_analyzers.py`, faux transport : `text` par lots de 5, preuve absente ou tirée d'une autre annonce : inconnu ; `photos` : une annonce par appel, `Read` confiné au dossier des photos, preuve « photo 9 » pour 4 fichiers : inconnu, aucun fichier : aucun appel ; `plan` sans plan : aucun appel ; `choice` hors de `choices` : inconnu. `test_critrun.py` : deux critères, une même question : un seul appel ; module modifié : aucun appel, tout le stock recalculé ; plafonds par passage et par jour respectés ; photos posées seulement aux annonces dans les coupes ; `unless_known` ; `--dry-run` n'appelle rien ; modèle désactivé : critères sans modèle évalués, les autres indisponibles. |
| KD | `test_critlocal.py` : dossier valide chargé ; clé inconnue, analyseur inconnu, `path` hors liste, module sans `evaluate`, import interdit, fichier inscriptible par tous, lien symbolique sortant, dossier sous `var_dir` : refus avec le bon chemin ; empreinte stable quand le libellé change, différente quand le module ou `[params]` change ; `sync` idempotent ; dossier supprimé : critère marqué absent, plus servi. `test_critbench.py` : rien n'est écrit dans `criteria_evals` ; sans `--calls` aucun appel. Résultat mal typé ou exception du module : ligne `failed`, la tâche continue. `test_examples.py` : chaque exemple passe `criteria check`. |
| KP | `custom.test.js` : `number` avec courbe par défaut puis courbe du membre ; `enum` avec notes du membre ; `like` ajoute ses points sans toucher aux poids ; `info` hors note ; coupure seulement sur une valeur connue ; sans critère du foyer, notes identiques à l'instantané. `test_criteria_api.py` : `PUT`, `DELETE` et essai d'un critère `disk` : 409. `test_web_never_loads_local_code` : après `GET api/household` et `GET api/listings` avec un critère à module, aucun module `affut_local_*` dans `sys.modules`. Preuve hostile : aucune balise dans la page. |
| KC | `test_mail.py` : identifiants lus dans `AFFUT_IMAP_USER` et `AFFUT_IMAP_PASSWORD` ; `env_file` encore accepté avec un avertissement ; `mail check` n'envoie que `LOGIN`, `EXAMINE`, `UID SEARCH`, `UID FETCH BODY.PEEK`, `LOGOUT`, et n'écrit rien. `test_setupcli.py` : installation vide : sept lignes, code 1 ; installation complète : code 0 ; un secret n'apparaît jamais dans la sortie ; `--json` stable. Relecture : `INSTALL-AVEC-CLAUDE.md` suit l'ordre du §12.3 et chaque commande citée existe. |
| KM | §12.4.3. |

Recherche de fin de retrait (KR1 et KR2) :

```sh
grep -rnEi "aesthetic|esth[ée]tique|aes_parquet|wood_floor|floor_type|surface_eff|surfEff|m² utile|surface utile|cat_safe|catSafe|living_fits|sofaCut|migrateLayout|second_room_office|summer_comfort|no_cupboard|bedroom_min|RECENT_YEAR" \
    --exclude-dir=__pycache__ app web scripts docs | grep -v '^docs/ARCHITECTURE'
```

Aujourd'hui elle rend des lignes dans 55 fichiers ; après le retrait, aucune. Elle n'est pas lancée sur `examples/`.
Les mots « parquet » ou « canapé » restent permis là où ils sont le texte d'une annonce (fixtures, données de
démonstration).

#### 12.4.3 Migration de l'installation d'origine

Ses goûts continuent de fonctionner **chez elle**, comme critères locaux hors dépôt, sans nouvel appel au modèle pour
le stock : ses fiches gardent les anciens champs (`aesthetic`, `floor_type`, `home.living_m2`…) et ses modules les
lisent dans `listing.sheet`. Pour une annonce nouvelle, ses critères posent leurs propres questions `photos` et
`text`, avec ses anciennes consignes dans `guidance`.

| Ancien élément | Critère local de remplacement | Reproduction |
|---|---|---|
| `aesthetic` | `x_esthetique` : `scale`, module (note de la fiche, sinon règle année / état / DPE recopiée chez elle), `consolidate` pour la note commune d'un programme et pour la priorité entre publications (`store.js:281`) | poids repris tel quel |
| goût `tiles` | `x_carrelage` : `tri`, `mode = "like"` | `likes.tiles` devient `likes.x_carrelage` |
| `layout` | quatre critères : `x_chambre` (`enum`), `x_bureau` (`tri`), `x_sejour` (`number`, courbe), `x_wc_separes` (`tri`) | poids = `weights.layout` × part / somme des parts : la contribution totale est la même, à l'arrondi flottant près ; coupures `wc` et `office` reprises |
| surface « utile » | `x_surface_utile` : `number`, module (coefficients de son `[surface_eff]` dans `[params]`), courbe du membre | reçoit `weights.surface` ; le poids du critère `surface` du noyau passe à 0 ; ses coupures restent |
| `outdoor` avec `cat_safe` | `x_exterieur` : `enum` (`aucun`, `balcon`, `terrasse`, `jardin`, `jardin_sur`), notes du membre | reçoit `weights.outdoor` ; poids du noyau à 0 |
| `summer` | `x_confort_ete` : `scale`, module sans modèle | reçoit `weights.summer` |

Pièges connus de la reproduction exacte, et ce qui les couvre :

- **Paramètres propres à un membre à l'intérieur d'une note composée** (`summer.dpe.*`, `layout.bedroom_min`,
  `outdoor.cat_safe`). Une courbe (`number`) et des notes par valeur (`enum`) se règlent par membre ; les autres
  paramètres sont ceux du foyer (`[params]`). Si deux membres ont des valeurs différentes, le script de conversion
  crée une variante du critère par jeu de paramètres (même module, deux dossiers) et met le poids de chacun sur sa
  variante. Il imprime chaque cas.
- **Note neutre quand rien n'est connu de l'agencement** (`scoring.js:607-609`) : `x_chambre` rend « inconnu » quand
  les quatre points le sont.
- **Fusion entre publications d'un logement et note d'un programme** : `consolidate`.
- **Réponses des Questions** : `[takes_over].answers` reprend `layout_office`, `layout_wc`, `layout_living`…

Déroulé, sur une copie des deux bases :

1. Avec le code d'avant le lot K : `python web/tools/notes_export.py --out avant/` puis
   `node web/tools/notes.mjs snapshot avant/ --out notes-avant.json`.
2. Passer au code du lot K. Écrire les critères locaux, `criteria check`. Convertir les formules de chaque membre
   (script local ; sauvegarde de `dashboard.db` d'abord ; les anciennes clés restent dans le JSON stocké).
3. `python -m appart criteria eval` : aucun appel au modèle n'est attendu (`--dry-run` doit annoncer 0).
4. `notes_export.py` puis `notes.mjs snapshot` de nouveau, puis
   `node web/tools/notes.mjs diff notes-avant.json notes-apres.json --groups groupes.json`.

**Critère de fin de KM** : pour chaque membre et chaque logement de la copie, même état « écarté », même nombre de
coupures, et note sur 100 égale à 10⁻⁶ près ; pour chaque groupe de `groupes.json` (par exemple `layout` contre ses
quatre remplaçants), même contribution. Zéro écart. Un écart se corrige dans les critères locaux, pas en relâchant le
test. Ce test porte sur le stock figé : pour les annonces futures, les réponses du modèle varient d'un appel à
l'autre, comme aujourd'hui.

Les deux outils, génériques et sans aucun goût, restent dans le dépôt : `web/tools/notes_export.py` (écrit, sans
serveur, ce que la page reçoit : annonces par `adapter`, foyer, formules) et `web/tools/notes.mjs` (calcule les notes
par membre avec `scoring.js` et `store.js`, compare deux instantanés). Ils tiennent lieu du `test_migration_real_copy`
que le §8.3 annonçait et qui n'a jamais été écrit.

#### 12.4.4 Ce que devient le test de non-régression existant

`web/tests/scoring.test.js:462` compare aujourd'hui `effective()` à `tests/data/scoring-v5.json`, dont les lignes
comprennent `layout`, `summer` et `aesthetic`. Il ne peut pas survivre tel quel au retrait.

| Avant | Après |
|---|---|
| `scoring-v5.json` : toutes les lignes, corpus avec champs de goût | Archivé hors dépôt, avec le corpus complet, dans le dossier de l'installation d'origine. |
| Test « mêmes notes qu'avant » | **Test de continuité du noyau** : `scoring-v5-core.json`, tiré mécaniquement de l'instantané v5 (`scoring_core_extract.mjs`, lancé une fois), ne garde par annonce que la note des lignes conservées (destinations, `cost`, `parking`, `capped`, `safety`, `supermarket`, `pharmacy` ; `surface` pour les annonces sans surface dégradée ; `outdoor` hors extérieur « sûr »). Le test exige ces notes de ligne à l'identique. Il prouve que le retrait n'a touché à aucun critère gardé. |
| | **Nouvel instantané** `scoring-v6.json`, produit par `scoring_snapshot.mjs` après le retrait, sur le corpus débarrassé des champs de goût : la référence des refactorisations suivantes (notes totales, coupures, lignes). |
| Non-régression des notes réelles du premier foyer | Hors dépôt : §12.4.3, avec ses critères locaux chargés. |

`custom.test.js` garde son test « sans critère du foyer, notes identiques à l'instantané », sur v6.

---

### Questions ouvertes du lot K

Aucune ne bloque : chacune a une valeur retenue par défaut dans cette section.

| # | Question | Recommandation (retenue par défaut) |
|---|---|---|
| 1 | Les exemples de `examples/criteria/` reprennent des notions retirées (sol, séjour, bureau). Est-ce encore « des goûts dans le dépôt » ? | Non, tant qu'ils restent des exemples inactifs, écrits simplement, sans les coefficients ni les consignes du premier foyer (ceux-là vivent chez lui). La recherche de fin de lot ne porte pas sur `examples/`. |
| 2 | Le « confort d'été » est-il un jugement ? | Oui : c'est une somme de coefficients choisis (DPE pris comme indice de chaleur, dernier étage à −0,25). Les faits restent ; la note devient l'exemple `confort_ete/`. |
| 3 | `supermarket` et `pharmacy` restent-ils des critères du noyau, alors que l'analyseur `poi` sait les exprimer ? | Les garder dans le noyau, en `optional`, pour cette version : leurs courbes, leur coupure et leurs questions existent et sont testées. Les convertir en exemples `poi` plus tard. |
| 4 | Faut-il un critère « classe énergie » dans le noyau, maintenant que le DPE ne nourrit plus le confort d'été ? | Non. Le DPE reste une donnée, un filtre, un tri, et l'entrée du coût de l'énergie (pack `fr`). Un foyer qui veut le noter écrit un critère `field` sur `dpe` en une ligne. |
| 5 | Les valeurs par défaut de la formule (`cost` de 1 100 à 2 200 €, `surface` de 62 à 80 m², poids 17 / 18 / 17…, `scoring.js:40`, `:58`, `:63`) sont celles du premier foyer. | Les dériver du budget dans `defaultsFor(hh)` quand il est saisi (coût nul à `rent_max` × 1,1 ; surface nulle à `surface_min`), et prendre les poids du registre. Petit ajout à KR2 ; les formules stockées ne bougent pas. |
| 6 | Un critère `disk` peut-il être désactivé depuis la page ? | Non dans cette version : le fichier fait foi (`state`). La page le montre en lecture seule. À rouvrir si les propriétaires le demandent. |
| 7 | L'analyseur `text` exige-t-il toujours une annonce déjà enrichie ? | Oui, comme au lot H : même clé de cache (`enrichments.input_hash`), mêmes photos en cache. Le découpler de la fiche est possible plus tard sans changer le contrat des critères. |
| 8 | Faut-il isoler l'exécution des modules (sous-processus, utilisateur distinct) ? | Non : ce serait une fausse assurance pour du code que l'installateur écrit lui-même. Les bornes sont celles du §12.2.9. Le sous-processus viendra s'il faut un jour limiter le temps par annonce. |
| 9 | Reproduction exacte des notes du premier foyer quand deux membres ont des paramètres internes différents. | Une variante de critère par jeu de paramètres, créée par le script de conversion. Le foyer pourra les réunir ensuite ; les notes bougeront alors, par sa décision. |
| 10 | `consolidate` est-il un principe du produit ou une béquille pour l'installation d'origine ? | Un point d'extension rare, documenté comme tel. Il coûte une fonction optionnelle et évite de remettre une règle de programme dans le noyau. |
| 11 | Où ranger les critères locaux sous Docker, puisque `deploy/` est dans le dépôt cloné ? | `deploy/criteria/`, ignoré par git, monté en lecture seule dans `scheduler` seulement. Un installateur qui veut les versionner en fait son propre dépôt, ailleurs, et y pointe `paths.criteria_dir`. |
| 12 | Les préréglages de pôles d'Île-de-France restent dans `scoring.js`. | Hors lot K. À traiter avec le préréglage de région (B8). |
