# Adapter Affût à votre recherche

Les réglages du foyer (zone, destinations, budget, critères) vivent dans la base `dashboard.db`. Le propriétaire les
modifie dans la page **Réglages**. Au tout premier démarrage, ils peuvent aussi venir de la graine `[household]` de
`affut.toml` ([CONFIGURATION.md](CONFIGURATION.md)) ; ensuite la page Réglages fait foi et la graine est ignorée.

Vous pouvez tout régler seul dans la page. Vous pouvez aussi demander à Claude Code, lancé dans le dossier du dépôt
sur le serveur, de vous guider : décrivez votre recherche en langage courant, il vous dit quoi régler et où, et
peut écrire la graine `[household]` d'une nouvelle installation (voir [INSTALL-AVEC-CLAUDE.md](INSTALL-AVEC-CLAUDE.md)).
Exemples de demandes :

- « Nous cherchons un 3 pièces à moins de 45 minutes en transports de nos deux bureaux, 1 600 € maximum. »
- « Le parking ne compte pas pour nous, mais un extérieur sûr pour notre chat, si. »
- « Élargis la zone aux Yvelines et retire la Seine-Saint-Denis. »

## Destinations

Les lieux où vous allez souvent : travail, école, famille. Chacun a un nom, une position, un mode (`drive` voiture,
`transit` transports en commun, `bike` vélo) et, au besoin, les membres concernés. Chaque destination devient un
critère de trajet : le temps calculé pour chaque annonce compte dans sa note.

Graine équivalente :

```toml
[[household.destinations]]
id = "d_bureau23"
label = "Bureau"
lat = 48.8566
lon = 2.3522
mode = "transit"
members = []
role = "score"          # score : critère pondéré ; cut : coupure seulement ; info : temps affiché seulement
```

Changer une destination déclenche le recalcul des trajets par la tâche `jobs`.

## Zone de recherche

Quatre formes (`[household.search] zone`) :

| Forme | Exemple | Sens |
|---|---|---|
| Temps de trajet | `{ kind = "isochrone", destination = "d_bureau23", minutes = 40 }` | Les communes à moins de 40 minutes **en voiture** de la destination (isochrone routier). |
| Départements | `{ kind = "departments", codes = ["78", "92"] }` | Tous les départements listés. |
| Communes | `{ kind = "communes", insee = ["78621", "78297"] }` | Une liste de codes INSEE. |
| Rayon | `{ kind = "radius", lat = 48.80, lon = 2.13, km = 15 }` | Un cercle autour d'un point. |

`exclude_departments` retire des départements de la zone. Une zone trop large multiplie les requêtes de collecte et
les annonces à trier : commencez serré. Un changement de zone met en file les recalculs nécessaires, faits par la tâche `jobs`.

## Budget et surface

`[household.budget]` : `rent_max` (loyer maximal), `surface_min`, `rooms_min`, `ppm_min` (loyer au
m² en dessous duquel une annonce n'est sans doute pas un logement entier : 9 €/m² par défaut). Les annonces un peu au-dessus restent collectées (marges de
`[household.margins]`) : une baisse de loyer peut les faire entrer.

`[household.search]` : `furnished` (accepter les meublés), `shared` (accepter les colocations).

## Location ou achat

Le réglage `search.kind` dit si le foyer cherche **à louer** (`"rent"`, la valeur par défaut) ou **à acheter**
(`"buy"`). Une seule nature par installation : pas de recherche « location et achat » à la fois. Dans la page
Réglages : section « Louer ou acheter ». En ligne de commande, après le premier démarrage :

```sh
cd app && uv run python -m appart household set search.kind '"buy"'
cd app && uv run python -m appart household set budget.price_max 350000
cd app && uv run python -m appart household set finance '{"down_payment": 60000, "rate_pct": 3.6, "years": 25, "insurance_pct": 0.3, "notary_pct": 7.5, "notary_pct_new": 2.5}'
cd app && uv run python -m appart household show
```

Graine équivalente, avant le premier démarrage :

```toml
[household.search]
kind = "buy"

[household.budget]
price_max = 350000      # prix de vente maximal affiché, honoraires inclus
surface_min = 50
rooms_min = 3

[household.margins.collect]
price_max = 20000       # les annonces jusqu'à 370 000 € restent collectées : une baisse de prix peut les faire entrer

[household.finance]
down_payment = 60000    # apport
rate_pct = 3.6          # taux annoncé par votre banque : aucun taux par défaut
years = 25
insurance_pct = 0.3
notary_pct = 7.5        # frais d'acquisition dans l'ancien, en % du prix
notary_pct_new = 2.5    # dans le neuf
```

**Le prix et sa note.** Le critère de coût d'une vente est un **coût mensuel estimé** : mensualité du prêt (prix plus
frais d'acquisition, moins l'apport) + assurance + charges de copropriété + taxe foncière si l'annonce la donne +
énergie estimée. Sans taux d'emprunt saisi (`finance.rate_pct`), Affût n'en suppose aucun : le critère note sur le
**prix** et le dit (« noté sur le prix : taux d'emprunt non saisi »). La taxe foncière est rarement connue : elle
compte alors 0 et le coût est signalé incomplet. La page Réglages propose 25 ans, 0,3 % d'assurance, 7,5 % de frais
dans l'ancien et 2,5 % dans le neuf quand un champ reste vide ; en ligne de commande ou dans la graine, rien n'est
complété : sans `years`, le coût par mois n'est pas calculé, et une assurance ou des frais absents comptent 0.

**Nature de la vente.** La coupure `sale_kind`, active par défaut, écarte le viager, la nue-propriété, les ventes aux
enchères, les ventes de parts et les biens vendus loués (occupés), d'après le texte de l'annonce.

**Sources en achat.** Seule **Bien'ici** collecte des ventes, et sa lecture des ventes n'est **pas validée** : les
noms des champs d'une annonce de vente sont supposés. Un avertissement est écrit au journal à chaque collecte,
`status` et la page Réglages affichent « vente : non validée ». La procédure de validation est dans
[SOURCES.md](SOURCES.md) (« Bien'ici en vente »).

**Location seulement dans cette version.** En achat, ces fonctions sont sautées ou s'arrêtent proprement avec un
message :

- les sources `inli`, `cdchabitat`, `jinka`, `mail` et `captures` (Leboncoin, SeLoger, PAP) : `collect` les saute,
  `config check` et `status` les signalent ; les pages capturées attendent, intactes, et rien n'est supprimé ;
- les commandes `duel-reasons` et `answer-notes` (`stopped: "location seulement"`) ;
- l'estimation des charges locatives ;
- les critères loyer plafonné (`rent_cap`), logement réservé (`employer_reserved`) et non meublé (`furnished`) ;
  les réglages `rent_max`, `ppm_min`, `furnished` et `shared` sont ignorés ;
- les scénarios de prix des Questions et la répartition du marché par tranche de prix.

Restent **approximatifs** : les frais d'acquisition (un pourcentage du prix), la taxe foncière (connue seulement
quand l'annonce la donne) et le dédoublonnage (ses tolérances ont été pensées pour des loyers). Les trajets, le
quartier, la surface, l'agencement, l'extérieur, le coût de l'énergie et les critères personnalisés fonctionnent
comme en location.

Changer de nature sur une installation qui a déjà des annonces ne supprime rien : les annonces de l'autre nature ne
sont plus collectées ni affichées, et le budget de la nouvelle nature est à saisir. La page Réglages demande une
confirmation.

## Activer ou désactiver des critères

Chaque annonce reçoit une note par critère ; la note globale les pondère. Dans la page Réglages, vous activez les
critères facultatifs et vous réglez le poids de chacun.

- Toujours présents : coût total, surface, non meublé, agencement, confort d'été, extérieur, esthétique, étage et
  équipements, sécurité, supermarché, pharmacie, et un critère par destination.
- Facultatifs (`[household.criteria] enabled`) : `parking`, `office` (une pièce bureau), `pets` (extérieur sûr pour
  un animal), `energy_cost` (coût de l'énergie), `rent_cap` (loyer plafonné), `employer_reserved` (logement réservé
  par l'employeur).

Certains critères dépendent d'un service : les critères de quartier demandent les données `context` de la région,
`pets` demande l'enrichissement par modèle (`[enrich] enabled = true`). La page indique un critère indisponible.

La liste complète, avec ce que chaque critère regarde, est dans `app/appart/data/criteria.json`.

## Décrire vos propres critères en langage courant

Un **critère personnalisé** est une phrase du foyer, vérifiée sur chaque annonce, qui devient un critère comme les
autres : une note pondérée et, au besoin, une coupure. Seul un propriétaire en crée. Dans la page Réglages : bloc
« Vos critères » de la section « Critères », avec un essai sur 5 annonces avant d'enregistrer.

Ce qui le définit :

| Champ | Valeurs | Sens |
|---|---|---|
| libellé | 40 caractères au plus | Texte court affiché (« Pas de vis-à-vis »). Donne l'identifiant `x_…` (`x_pas_de_vis_a_vis`), jamais réutilisé. |
| phrase | 200 caractères au plus | L'énoncé à vérifier, à l'affirmative (« Le logement n'a pas de vis-à-vis proche »). |
| `answer` | `tri` (défaut) \| `scale` | Oui / non / inconnu, ou un degré de 0 à 1. |
| `polarity` | `good` (défaut) \| `bad` | C'est un plus, ou un moins. |
| `cut` | vrai \| faux | Écarter les annonces où la réponse est défavorable. |
| `weight` | 0 à 100, défaut 4 | Poids de départ dans les formules. |
| `group` | `Logement` (défaut), `Quartier`, `Prix`, `Trajets` | Rubrique d'affichage. |
| `method` | `model` (défaut), `keyword`, `field`, `poi` | Comment il est évalué (ci-dessous). |
| `spec` | objet | Les paramètres de la méthode ; `{}` pour `model`. |

Au plus **8 critères personnalisés actifs** (`[advanced.criteria] max_active`) ; les critères désactivés ou retirés
ne comptent pas. Changer le libellé, le sens, la coupure, le poids ou la rubrique ne refait aucun calcul ; changer la
phrase, la méthode, `spec` ou `answer` refait l'évaluation.

### Méthodes et leurs limites

Trois méthodes n'appellent aucun modèle :

| Méthode | `spec` | Ce qu'elle lit | Limites |
|---|---|---|---|
| `field` | `{"path": "floor", "op": ">=", "value": 1}` ; en `scale` : `{"path": "year_built", "zero": 1970, "full": 2010}` | Une donnée de l'annonce ou de sa fiche, dans la liste fermée `FIELD_PATHS` de `app/appart/customcrit.py` | Valeur absente : inconnu. |
| `keyword` | `{"any": ["sans vis-à-vis"], "none": ["vis-à-vis proche"], "absent": "unknown"}` | Titre et description, sans accents ni casse, mots entiers | Trouvé : oui (non pour `none`) ; non trouvé : inconnu (`"absent": "no"` en fait un non). Une annonce sans description n'est pas évaluée. Aucune négation comprise au-delà de la liste `none`. |
| `poi` | `{"category": "bakery", "max_walk_min": 10}` ; en `scale` : `{"category": "park", "full_min": 5, "zero_min": 20}` | Les lieux des données `context` de la région | Distance à vol d'oiseau convertie en minutes de marche, pas un trajet calculé. Position de l'annonce floue : inconnu quand la réponse dépend de la position exacte. |

Chemins de `field` : `floor`, `floors_in_building`, `elevator`, `cellar`, `balcony`, `terrace`, `air_conditioning`,
`parking`, `year_built`, `surface`, `rooms`, `bedrooms`, `dpe`, `ges` (lettres comparées de A à G),
`property_type`, `home.surface_eff`, `dest.<id>.minutes` (temps vers une destination) ; et, pour une annonce déjà
enrichie seulement, `sheet.kitchen_layout` (`open`, `semi_open`, `closed`), `sheet.kitchen_equipped`,
`sheet.cooling`, `sheet.through`, `sheet.top_floor`, `sheet.under_roof`, `sheet.floor_type`,
`sheet.building_period`, `sheet.renovated_or_recent`, `home.wc_separate`, `home.bathroom_count`,
`home.bedroom_count`, `home.living_m2`, `home.main_bedroom_m2`, `home.has_entrance`, `home.heating_mode`,
`home.heating_energy`, `home.outdoor.kind`, `home.outdoor.m2`. Opérateurs : `==`, `!=`, `>=`, `<=`, `>`, `<`, `in`.
Exemples : « pas de rez-de-chaussée » = `floor >= 1` ; « DPE C ou mieux » = `dpe <= "C"` ; « cuisine fermée » =
`sheet.kitchen_layout == "closed"`.

Catégories de `poi` : `supermarket`, `superette`, `organic` (magasin bio), `pharmacy`, `bakery`, `restaurant`
(restaurants, cafés, bars), `fast_food`, `market`, `culture` (cinéma, théâtre, bibliothèque, musée, confondus),
`sport`, `pool`, `pitch` (terrain de sport), `park` (espaces verts), `station` (gares).

**Pas d'écoles.** Aucune école n'est dans les données de la région : la distance à une école est refusée dans cette
version. Un critère « proche d'une école » en méthode `model` ne lit que ce que l'annonce écrit (« écoles à
proximité »), pas une carte. Médecins, crèches, hôpitaux et nuisances (bruit, voie ferrée) ne sont pas disponibles
non plus.

La méthode **`model`** fait lire la phrase par le modèle d'enrichissement, sur les annonces déjà enrichies, par lots
de 5 annonces par appel. Le modèle doit citer sa preuve, qui doit se retrouver dans l'annonce elle-même ; sinon, ou
avec une confiance trop basse, la réponse devient « inconnu ». Il lit le texte de l'annonce et ce que
l'enrichissement a noté des photos, pas les photos elles-mêmes : la relecture des photos par critère
(`uses_photos`, `--photos`) est refusée, « non disponible dans cette version ». Sans modèle activé
(`[enrich] enabled = false`), un critère `model` peut être enregistré mais reste « non évalué » et ne compte pas dans
les notes.

Coût de la méthode `model` : un appel par tranche de 5 annonces enrichies pour un critère neuf (600 annonces :
120 appels), puis un appel par tranche de 5 annonces nouvelles, tous critères ensemble. Chaque passage de la tâche
`criteria` fait au plus 20 appels (`[advanced.criteria] per_run_cap`) ; un essai en fait un. Pour une annonce pas encore
évaluée, le critère est laissé hors de sa note, jamais compté zéro.

### Graine

Avant le premier démarrage, dans `affut.toml` :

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

[[household.custom_criteria]]
label = "Pas de rez-de-chaussée"
phrase = "Le logement n'est pas au rez-de-chaussée"
method = "field"
spec = { path = "floor", op = ">=", value = 1 }
cut = true

[[household.custom_criteria]]
label = "Boulangerie proche"
phrase = "Une boulangerie à moins de 10 minutes à pied"
method = "poi"
spec = { category = "bakery", max_walk_min = 10 }
```

`config check` vérifie les champs mais pas le contenu de `spec` : essayez chaque critère après le premier démarrage
(`criteria test <id>`).

### Commandes

Depuis `app/` (`uv run python -m appart …`), après le premier démarrage :

```sh
python -m appart criteria list                     # critères fournis (actifs ou non) et personnalisés, avec leur taux
python -m appart criteria add "Pas de vis-à-vis" --phrase "Le logement n'a pas de vis-à-vis proche" --off
        # options : --answer tri|scale --polarity good|bad --cut --weight 4 --group Logement
        #           --method model|keyword|field|poi --spec '{…}' --id x_… ; --off : créé désactivé
python -m appart criteria eval --id x_pas_de_vis_a_vis --dry-run   # annonces et appels prévus, sans rien appeler
python -m appart criteria test x_pas_de_vis_a_vis  # 5 annonces, réponse et preuve ; méthode model : un appel
python -m appart criteria test --phrase "…" --method keyword --spec '{"any": ["…"]}'   # essai avant de créer
python -m appart criteria enable x_pas_de_vis_a_vis   # ou disable ; vaut aussi pour un critère fourni (parking…)
python -m appart criteria set x_pas_de_vis_a_vis --weight 6 --cut   # --label, --phrase, --polarity, --no-cut…
python -m appart criteria remove x_pas_de_vis_a_vis   # archive ; l'identifiant n'est jamais réutilisé
python -m appart criteria status                   # par critère : évaluables, évaluées, connues, échecs, appels restants
python -m appart criteria                          # = criteria eval : la tâche planifiée (toutes les heures)
```

Un critère actif créé, activé ou reformulé est évalué tout de suite par la tâche `jobs` (dans les 5 minutes, 20
appels au plus) ; la tâche `criteria` évalue ensuite le reste. Créer un critère `model` avec `--off`, mesurer le coût
avec `criteria eval --dry-run`, l'essayer, puis l'activer évite les appels inattendus.

Le réglage `prompt_context` (une phrase libre sur le foyer, 1 000 caractères au plus) reste transmis au modèle
d'enrichissement comme contexte ; il ne crée pas de note à part.

## Goûts du premier foyer encore dans le code

L'estimation d'esthétique sans photo (`app/appart/features/look.py`, fonction `rule_estimate`) favorise un logement
récent (construit en 2012 ou après, `RECENT_YEAR`) et un sol parquet, stratifié ou imitation bois. Ce sont les goûts
du foyer pour lequel Affût a été écrit ; ils ne sont pas encore réglables. Modifiez ces constantes si vos goûts
diffèrent.
