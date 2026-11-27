# Fitting Affût to your search

Affût ships no taste of its own. It reads facts (price, surface, rooms, floor, outdoor space, travel times, nearby
shops, what the listing says) and turns them into a score with a formula that each member sets. Anything that is a
judgement ("a nice interior", "a big living room", "a room to work in") is a criterion the household declares itself,
in the page or as a folder on the server.

Three levels, from the lightest to the most powerful:

| Level | Who | Where | What it can do |
|---|---|---|---|
| 1. The formula | every member | the page (Questions, formula panel) | Weights, cuts, likes and curves of the criteria that exist. |
| 2. Criteria created in the page | an owner | Réglages (settings), block « Vos critères » (your criteria) | One question per criterion, answer yes / no or a degree. |
| 3. Criteria written on the server | the installer | folders in `criteria_dir` | Several questions, numbers, categories, a Python module, test cases. |

The household settings (zone, destinations, budget, criteria) live in the database `dashboard.db`. An owner changes
them in the **Réglages** (settings) page. On the very first start they may also come from the seed `[household]` of `affut.toml`
([CONFIGURATION.md](CONFIGURATION.md)); after that the Réglages page is authoritative and the seed is ignored.

The easiest way is to **talk to your assistant** (next section): describe your search in plain words, in the page,
and the agent running on your server sets it and writes your own criteria. You can also set everything yourself in
the page, or talk to the same agent in a terminal on the server. Example requests:

- "We are looking for a 3-room flat at most 45 minutes by public transport from both our workplaces, 1,600 € max."
- "Parking does not matter to us, but no ground floor."
- "Widen the zone to department 91 and drop department 94."
- "I play the piano: I want a room where it does not bother anyone."

## Talk to your assistant

The panel "Talk to your assistant" (« Parlez à votre assistant » in the French page; first-run screen, account menu,
and a block of the Settings page) is a conversation
between the household's **owner** and a coding agent that runs **on your server**. Affût itself calls no model for it:
the agent is yours, with its own login and its own cost. Tested with Claude Code; any agent that can read files and
run shell commands will do.

1. Turn it on: the button "Turn the conversation on" of the panel, the Assistant block of the Settings page, or
   `[assistant] enabled = true` in `affut.toml`. Only an owner sees it. On a new installation the first-run screen
   opens on this panel by itself.
2. On the server, in the repository folder, start your coding agent and tell it **Follow prompts/assistant.md**
   (with Claude Code: `claude "Follow prompts/assistant.md"`). The panel shows "Assistant connected" (« Assistant
   connecté »).
3. Write in the panel. The agent greets you, asks what you look for, and for each wish chooses a setting, a built-in
   criterion, a criterion created like those of the page, or a small criterion folder (section 3). It tries each one on
   a few real listings and shows you the verdicts before turning it on, keeps `criteria-wishlist.md` next to
   `affut.toml`, says what it cannot evaluate and what it would cost in model calls, and asks before any command as
   root, any model call and anything irreversible.

Your messages wait in a queue while no agent is connected; the stop button withdraws one. The agent stops by itself
after an hour without a message (start it again when you want to talk). `appart assistant status` and `setup status`
(step 5) show whether it is on and connected; `appart assistant history` prints the conversation.

**Spawned mode (optional).** Instead of keeping a terminal open, the server can start the agent for each message:
set `[assistant] command`, the command line of your agent in non-interactive mode, which reads the brief and the
message on its standard input and prints its answer; then run `appart assistant serve` as a service
(`deploy/systemd/affut-assistant.service`). Placeholders: `{prompt_file}`, `{repo}`, `{criteria_dir}`. Examples, to
check against your agent's version (`--help`):

```toml
[assistant]
enabled = true
# Claude Code, headless: flags checked with `claude --help` (2026-11-26); not run against a real model by the tests
command = "claude -p --output-format text --permission-mode acceptEdits --allowedTools 'Bash(python -m appart:*)' Read Edit Write --max-budget-usd 1"
# another agent CLI that reads its task on standard input (untested): command = "codex exec -"
timeout_seconds = 900
pass_env = ["ANTHROPIC_API_KEY"]      # only what the agent itself needs; the server's secrets are not passed on
```

The command runs with the rights of the service user (`affut`): it can read and write what that user can. `serve`
refuses to start when `public_url` is not https or the sign-in is the localhost demo (unless `allow_insecure =
true`), and as root. Under Docker the image ships no agent: use the attached mode, with the agent on the host running
`appart` through `docker compose -f deploy/compose.yaml exec -T scheduler /opt/affut/deploy/entrypoint.sh appart …`
and writing its criteria in `deploy/criteria/`. Details: [ARCHITECTURE.md](ARCHITECTURE.md) §14,
[SECURITY.md](SECURITY.md).

## Destinations

The places you go to often: work, school, family. Each has a name, a position, a mode (`drive`, `transit` for public
transport, `bike`) and, if needed, the members it concerns. Each destination becomes a travel criterion: the time
computed for each listing counts in its score.

Equivalent seed:

```toml
[[household.destinations]]
id = "d_work23"
label = "Work"
lat = 48.8566
lon = 2.3522
mode = "transit"
members = []
role = "score"          # score: weighted criterion; cut: cut only; info: time shown only
```

Changing a destination queues the recomputation of travel times, done by the `jobs` task.

## Search zone

Four shapes (`[household.search] zone`):

| Shape | Example | Meaning |
|---|---|---|
| Travel time | `{ kind = "isochrone", destination = "d_work23", minutes = 40 }` | The towns less than 40 minutes **by car** from the destination (road isochrone). |
| Departments | `{ kind = "departments", codes = ["91", "94"] }` | Every listed department. |
| Towns | `{ kind = "communes", insee = ["91228", "94068"] }` | A list of INSEE codes. |
| Radius | `{ kind = "radius", lat = 48.70, lon = 2.40, km = 15 }` | A circle around a point. |

`exclude_departments` removes departments from the zone. A zone that is too wide multiplies collection requests and
listings to sort: start narrow. A zone change queues the needed recomputations, done by the `jobs` task.

## Budget and surface

`[household.budget]`: `rent_max` (maximum rent), `surface_min`, `rooms_min`, `ppm_min` (rent per m² under which a
listing is probably not a whole home: 9 €/m² by default). Listings slightly above stay collected (margins of
`[household.margins]`): a rent cut can bring them in.

`[household.search]`: `furnished` (accept furnished homes), `shared` (accept flat shares).

## Renting or buying

The setting `search.kind` says whether the household is looking **to rent** (`"rent"`, the default) or **to buy**
(`"buy"`). One kind per installation: no "rent and buy" search at once. In the Réglages page: section « Louer ou
acheter » (rent or buy). On the command line, after the first start:

```sh
cd app && uv run python -m appart household set search.kind '"buy"'
cd app && uv run python -m appart household set budget.price_max 350000
cd app && uv run python -m appart household set finance '{"down_payment": 60000, "rate_pct": 3.6, "years": 25, "insurance_pct": 0.3, "notary_pct": 7.5, "notary_pct_new": 2.5}'
cd app && uv run python -m appart household show
```

Equivalent seed, before the first start:

```toml
[household.search]
kind = "buy"

[household.budget]
price_max = 350000      # maximum sale price shown, fees included
surface_min = 50
rooms_min = 3

[household.margins.collect]
price_max = 20000       # listings up to 370,000 € stay collected: a price cut can bring them in

[household.finance]
down_payment = 60000
rate_pct = 3.6          # rate quoted by your bank: no default rate
years = 25
insurance_pct = 0.3
notary_pct = 7.5        # purchase costs for an existing home, in % of the price
notary_pct_new = 2.5    # for a new build
```

**The price and its score.** The cost criterion of a sale is an **estimated monthly cost**: loan payment (price plus
purchase costs, minus the down payment) + insurance + building charges + property tax if the listing gives it +
estimated energy. Without a loan rate (`finance.rate_pct`), Affût assumes none: the criterion scores on the **price**
and says so (« noté sur le prix : taux d'emprunt non saisi », scored on the price: no loan rate entered). The property tax is rarely known: it then counts 0 and
the cost is flagged incomplete. The Réglages page proposes 25 years, 0.3 % insurance, 7.5 % costs for an existing
home and 2.5 % for a new build when a field is left empty; on the command line or in the seed nothing is filled in:
without `years`, the monthly cost is not computed, and missing insurance or costs count 0.

**Kind of sale.** The cut `sale_kind`, on by default, drops life annuity sales (viager), bare ownership, auctions,
sales of shares and homes sold with a tenant, from the text of the listing.

**Sources when buying.** `bienici`, `jinka`, `mail` (Leboncoin, SeLoger and PAP alerts) and `captures` collect
sales, and their reading of sales is **not validated**: what tells a sale from a rental and the field names of a sale
listing are assumed. A warning is logged at each collection, and `status` and the Réglages page show « vente : non
validée » (sale: not validated). The validation procedures are in [SOURCES.md](SOURCES.md#renting-or-buying).

**Renting only in this version.** When buying, these functions are skipped or stop cleanly with a message:

- the sources `inli` and `cdchabitat` (social landlords): `collect` skips them, `config check` and `status` report
  them, and nothing is deleted;
- the commands `duel-reasons` and `answer-notes` (`stopped: "location seulement"`, rent only);
- the estimate of rental charges;
- the criteria capped rent (`rent_cap`), employer-reserved home (`employer_reserved`) and unfurnished (`furnished`);
  the settings `rent_max`, `ppm_min`, `furnished` and `shared` are ignored;
- the price scenarios of the Questions and the market split by price band.

**Approximate** when buying: purchase costs (a percentage of the price), property tax (known only when the listing
gives it) and duplicate detection (its tolerances were designed for rents). Travel times, neighbourhood, surface,
floor, outdoor space, energy cost and the household's criteria work as for renting.

Switching kind on an installation that already has listings deletes nothing: listings of the other kind are no
longer collected or shown, and the budget of the new kind must be entered. The Réglages page asks for confirmation.

## 1. The formula: weights, cuts and likes, per member

Each listing gets a score per criterion; the overall score weights them. Every member has their own **formula**, set
in the page (the Questions and the formula panel), without any recomputation on the server:

| Part | What it does |
|---|---|
| `weights` | The weight of each weighted criterion, destinations and household criteria (`x_…`) included. |
| `cuts` | Drop a listing when a criterion fails (rent above the budget, surface too small, ground floor, a household criterion answered "no"…). |
| `likes` | Points added or removed (−30 to +30) for a fact or a household criterion in mode `like`: ground floor, top floor, high floor, cellar… |
| curves and notes | For a household criterion with a number: the value where the score is 0 and where it is 1; with categories: the score of each value; the score of an unknown value. |

The core criteria are facts. Always present: total cost, surface, unfurnished (renting), outdoor space (balcony,
terrace, garden, m²), floor and equipment, `safety`, `supermarket` and `pharmacy` on foot, and one criterion per
destination. Optional (`[household.criteria] enabled`, or `criteria enable <id>`): `parking`, `energy_cost` (energy
cost), `rent_cap` (capped rent), `employer_reserved` (employer-reserved home). `safety`, `energy_cost`, `rent_cap` and
`employer_reserved` need the `fr` pack. Some criteria depend on a service: the
neighbourhood ones need the `context` data of the region. The page shows a criterion that is unavailable. The full
list, with what each criterion reads, is in `app/appart/data/criteria.json`.

Facts that no core criterion scores are still shown, filterable and readable by a household criterion: rooms and
bedrooms, the surface of the main bedroom and of the living room when the listing or the plan gives them, open
kitchen, separate WC, number of WC and bathrooms, air conditioning, top floor, dual aspect, orientation, shutters,
year of construction, energy rating.

## 2. Criteria created in the page

A **criterion created in the page** is a sentence of the household, checked on each listing, that becomes a criterion
like the others: a weighted score and, if wanted, a cut. Only an owner creates one. In the Réglages page: block
« Vos critères » (your criteria) of the section « Critères » (criteria), with a trial on 5 listings before saving.

What defines it:

| Field | Values | Meaning |
|---|---|---|
| label | 40 characters at most | Short text shown ("No overlooking neighbour"). Gives the id `x_…` (`x_no_overlooking`), never reused. |
| sentence | 200 characters at most | The statement to check, in the affirmative ("The home is not overlooked by a close building"). |
| `answer` | `tri` (default) \| `scale` | Yes / no / unknown, or a degree from 0 to 1. |
| `polarity` | `good` (default) \| `bad` | It is a plus, or a minus. |
| `cut` | true \| false | Drop listings where the answer is unfavourable. |
| `weight` | 0 to 100, default 4 | Starting weight in the formulas. |
| `group` | `Logement` (default), `Quartier`, `Prix`, `Trajets` | Display section (home, neighbourhood, price, travel); the values are the French section names of the page. |
| `method` | `model` (default), `keyword`, `field`, `poi` | How it is evaluated (below). |
| `spec` | object | The parameters of the method; `{}` for `model`. |

Changing the label, polarity, cut, weight or group recomputes nothing; changing the sentence, the method, `spec` or
`answer` re-evaluates the criterion. Limits: `[advanced.criteria] max_model` active criteria with a question read by
a model (8; the former name `max_active` is still read) and `max_total` active household criteria of every origin
(30). Off or archived criteria do not count.

### Methods and their limits

Three methods call no model:

| Method | `spec` | What it reads | Limits |
|---|---|---|---|
| `field` | `{"path": "floor", "op": ">=", "value": 1}`; as `scale`: `{"path": "year_built", "zero": 1970, "full": 2010}` | One value of the listing or its sheet, from the closed list `FIELD_PATHS` of `app/appart/customcrit.py` | Missing value: unknown. |
| `keyword` | `{"any": ["sans vis-à-vis"], "none": ["vis-à-vis proche"], "absent": "unknown"}` | Title and description, without accents or case, whole words | Found: yes (no for `none`); not found: unknown (`"absent": "no"` makes it a no). A listing without a description is not evaluated. No negation understood beyond the `none` list. |
| `poi` | `{"category": "bakery", "max_walk_min": 10}`; as `scale`: `{"category": "park", "full_min": 5, "zero_min": 20}` | The places of the region's `context` data | Straight-line distance converted to walking minutes, not a computed route. Blurred listing position: unknown when the answer depends on the exact position. |

`field` paths: `floor`, `floors_in_building`, `elevator`, `cellar`, `balcony`, `terrace`, `air_conditioning`,
`parking`, `year_built`, `surface`, `rooms`, `bedrooms`, `dpe`, `ges` (letters compared from A to G),
`property_type`, `dest.<id>.minutes` (time to a destination); and, for an enriched listing only,
`sheet.kitchen_layout` (`open`, `semi_open`, `closed`), `sheet.kitchen_equipped`, `sheet.cooling`, `sheet.through`,
`sheet.top_floor`, `sheet.under_roof`, `sheet.building_period`, `sheet.renovated_or_recent`, `home.wc_separate`,
`home.bathroom_count`, `home.bedroom_count`, `home.living_m2`, `home.main_bedroom_m2`, `home.has_entrance`,
`home.heating_mode`, `home.heating_energy`, `home.outdoor.kind`, `home.outdoor.m2`. Operators: `==`, `!=`, `>=`,
`<=`, `>`, `<`, `in`. Examples: "no ground floor" = `floor >= 1`; "energy rating C or better" = `dpe <= "C"`;
"closed kitchen" = `sheet.kitchen_layout == "closed"`.

`poi` categories: `supermarket`, `superette`, `organic` (organic shop), `pharmacy`, `bakery`, `restaurant`
(restaurants, cafés, bars), `fast_food`, `market`, `culture` (cinema, theatre, library, museum, together), `sport`,
`pool`, `pitch` (sports ground), `park` (green spaces), `station` (railway stations).

**No schools.** No school is in the region data: distance to a school is refused in this version. A "close to a
school" criterion with the `model` method only reads what the listing writes ("schools nearby"), not a map. Doctors,
nurseries, hospitals and nuisances (noise, railway) are not available either.

The **`model`** method has the sentence read by the model (the `text` analyzer below), on enriched listings, 5
listings per call. The model must quote its evidence, which must be found in the listing itself; otherwise, or with
too low a confidence, the answer becomes "unknown". It reads the text of the listing and what the enrichment noted
about the photos. With `--photos` on the command line, the criterion reads the photos themselves instead (the
`photos` analyzer: one call per listing, asked only of listings that pass the household's cuts). Without a model
(`[enrich] enabled = false`), a `model` criterion can be saved but stays "not evaluated" and does not count in the
scores.

Cost of the `model` method: one call per 5 enriched listings for a new criterion (600 listings: 120 calls), then one
call per 5 new listings, all criteria together. Each run of the `criteria` task makes at most 20 such calls
(`[advanced.criteria] per_run_cap`); a trial makes one. For a listing not yet evaluated, the criterion is left out of
its score, never counted as zero.

### Seed

Before the first start, in `affut.toml`:

```toml
[[household.custom_criteria]]
label = "No overlooking"
phrase = "The home is not overlooked by a close building"
answer = "tri"              # tri | scale
polarity = "good"           # good | bad
method = "model"            # model | keyword | field | poi
cut = false
weight = 4
# id = "x_no_overlooking"   # optional; otherwise derived from the label

[[household.custom_criteria]]
label = "No ground floor"
phrase = "The home is not on the ground floor"
method = "field"
spec = { path = "floor", op = ">=", value = 1 }
cut = true

[[household.custom_criteria]]
label = "Bakery nearby"
phrase = "A bakery less than 10 minutes on foot"
method = "poi"
spec = { category = "bakery", max_walk_min = 10 }
```

`config check` checks the fields but not the content of `spec`: try each criterion after the first start
(`criteria test <id>`).

### Commands

From `app/` (`uv run python -m appart …`), after the first start:

```sh
python -m appart criteria list                     # core criteria (on or off) and household criteria, with their rate
python -m appart criteria add "No overlooking" --phrase "The home is not overlooked by a close building" --off
        # options: --answer tri|scale --polarity good|bad --cut --weight 4 --group Logement
        #          --method model|keyword|field|poi --spec '{…}' --photos --id x_… ; --off: created off
python -m appart criteria eval --id x_no_overlooking --dry-run   # listings and calls planned, nothing called
python -m appart criteria test x_no_overlooking    # 5 listings, answer and evidence; method model: one call
python -m appart criteria test --phrase "…" --method keyword --spec '{"any": ["…"]}'   # trial before creating
python -m appart criteria enable x_no_overlooking  # or disable; also for an optional core criterion (parking…)
python -m appart criteria set x_no_overlooking --weight 6 --cut   # --label, --phrase, --polarity, --no-cut…
python -m appart criteria remove x_no_overlooking  # archive; the id is never reused
python -m appart criteria status                   # per criterion: evaluable, evaluated, known, failures, calls left
python -m appart criteria export x_no_overlooking  # the same criterion written as a criterion.toml (level 3)
python -m appart criteria                          # = criteria eval: the scheduled task (every hour)
```

An active criterion created, enabled or reworded is evaluated at once by the `jobs` task (within 5 minutes, 20 calls
at most); the `criteria` task then evaluates the rest. Creating a `model` criterion with `--off`, measuring the cost
with `criteria eval --dry-run`, trying it, then enabling it avoids unexpected calls.

The setting `prompt_context` (a free sentence about the household, 1,000 characters at most) is still passed to the
enrichment model as context; it creates no score of its own.

## 3. Criteria written on the server

When one sentence is not enough (several questions, a number with a curve, a category scored by value, a rule that
combines facts), the installer writes the criterion as a folder on the server. It is the same object as a criterion
created in the page: an id `x_<slug>`, a key of every member's formula, evaluated per listing and cached. Only the
origin differs: `page` for the criteria above, `disk` for these. In the Réglages page, block « Vos critères », a
`disk` criterion is listed read-only with its folder, marked « défini sur le serveur » (defined on the server): the file is authoritative, and
the page cannot change, archive or try it.

### The folder of a criterion

```
<criteria_dir>/<slug>/
    criterion.toml      # the definition, declarative
    evaluate.py         # optional: the function that combines the answers
    cases.toml          # optional: test cases replayed by `criteria check`
```

`criteria_dir` is `[paths] criteria_dir` of `affut.toml` (variable `AFFUT_CRITERIA_DIR`), by default the folder
`criteria/` next to `affut.toml`: `/etc/affut/criteria/` with systemd, `deploy/criteria/` with Docker. The `slug`
(`^[a-z0-9]+(_[a-z0-9]+)*$`, 30 characters at most) gives the id `x_<slug>`. A folder whose name starts with `_` or
`.` is not a criterion.

A complete example, with a module:

```toml
schema = 1
label = "A room to work in"                 # 40 characters; score lines, filters, comparison
description = "A closed room to work in, besides the occupied bedrooms."   # 200 characters
group = "Logement"                          # Logement | Quartier | Prix | Trajets
answer = "tri"                              # tri | scale | number | enum
polarity = "good"                           # good | bad
mode = "weight"                             # weight: weighted | like: points up or down | info: shown, not scored
weight = 6                                  # weight in a new formula (mode weight)
cut = false                                 # cut proposed by default in a new formula
state = "active"                            # active | off

[params]                                    # household constants (not per member), passed to the module; fingerprinted
occupied_bedrooms = 1

[[ask]]                                     # one question asked to a core analyzer
id = "study_said"
analyzer = "text"                           # text | photos | plan | field | keyword | poi
question = "The listing describes a study, or a room besides the bedrooms that can serve as one."
answer = "tri"

[value]
module = "evaluate.py"                      # absent: the answer of the single [[ask]] is the value
```

Three more shapes, without a module:

```toml
# One field, one curve: "Large living room"
label = "Large living room"
answer = "number"
unit = "m²"
[curve]                 # score 0 at `zero`, 1 at `full`, a straight line between; each member can change it
zero = 18
full = 30
unknown = 0.5           # score of an evaluated listing whose value is unknown
[[ask]]
id = "living"
analyzer = "field"
path = "home.living_m2"
```

```toml
# A judgement on the photos: "Recent kitchen"
label = "Recent kitchen"
answer = "scale"
[[ask]]
id = "kitchen"
analyzer = "photos"
question = "The kitchen seen in the photos is recent and in good condition."
guidance = "Look at the fronts, the worktop, the appliances. A kitchen absent from the photos: unknown."
answer = "scale"
select = "photos"       # photos | plan | all
max_photos = 4
```

```toml
# A category scored by value: "View from the living room"
label = "View from the living room"
answer = "enum"
[values]                # value = default score; each member can change their scores
open_view = 1.0
garden = 0.8
courtyard = 0.4
street = 0.5
[[ask]]
id = "view"
analyzer = "photos"
question = "What does the main window of the living room look out on?"
answer = "enum"
choices = ["open_view", "garden", "courtyard", "street"]
```

The scores in these examples are placeholders: each household writes its own.

### Fields of `criterion.toml`

Validated by `app/appart/schema/criterion.schema.json`; an unknown key is an error.

| Field | Values | Meaning |
|---|---|---|
| `label`, `description`, `group`, `polarity`, `weight`, `cut`, `state` | as for a page criterion; `state` is `active` or `off` | Do not change the fingerprint: nothing is recomputed. |
| `answer` | `tri` \| `scale` \| `number` \| `enum` | Type of the value: yes / no, a degree 0 to 1, a number, one of several values. |
| `mode` | `weight` (default) \| `like` \| `info` | `like`: `tri` only; each member gives it points (−30 to +30) in `likes[x_id]`, like the floor likes. `info`: neither weight nor points, only display and filter. |
| `unit` | short text | `number` only. |
| `[curve]` | `zero`, `full`, `unknown` | `number`: the score rises from `zero` to `full` (`zero < full`), or falls (`zero > full`). |
| `[values]` | table value to score 0 to 1 | `enum`: the possible values and their default score. |
| `[params]` | table of scalars and lists | Passed to the module. 2 KB at most. One value for the whole household, not per member: what each member chooses goes through their formula (weight, cut, points, curve or value scores). |
| `[[ask]]` | see the analyzers below | 0 to 6 questions. With none, the module reads only the listing. |
| `[ask].optional` | boolean, default false | True: the module is called even if this answer is not there yet. |
| `[ask].unless_known` | list of `id` | The question is not asked when one of those already has a known answer (saves photo calls). |
| `[value].module` | relative path, under `criteria_dir` | Two folders may share a module (variants through `[params]`). |
| `[value].unsafe` | boolean, default false | True: the installer accepts a module that the static check of `criteria check` refuses (see [SECURITY.md](SECURITY.md)). |
| `[merge].publications` | `fill` (default) \| `none` | `fill`: in the page, an unknown or missing value of one publication is filled from another publication of the same home. |
| `[takes_over]` | `line` = `layout` \| `summer` \| `aesthetic` \| `surface` \| `outdoor`; `cut` = `office` \| `wc` \| `sofa`; `like` = `tiles` | Read by `python -m appart migrate-formulas` only ([MIGRATING.md](MIGRATING.md)): the criterion receives what each member's former formula gave that retired line, cut or like. `line` needs `mode = "weight"`, `like` needs `mode = "like"`, `cut` needs `cut = true`. One criterion per key. Not part of the fingerprint. |
| `[takes_over].answers` | list of ids | Deprecated and ignored: still accepted so that an existing file stays valid, `criteria check` warns. |

### The six core analyzers

An analyzer receives a question and a listing and returns an answer `{known, value, confidence, evidence, reason}`.
A criterion never talks to a model itself: it declares its questions, the core asks them, caps them and caches the
answers.

| Analyzer | Model | Question (`[[ask]]`) | What it reads | Evidence |
|---|---|---|---|---|
| `field` | no | `path`, and for `tri`: `op`, `value` | The closed list `FIELD_PATHS` (above). | The value read. |
| `keyword` | no | `any`, `none`, `absent` | Title and description. | The excerpt found. |
| `poi` | no | `category`, and for `tri`: `max_walk_min` | The places of the region data, stations. Returns walking minutes as a `number`. | "bakery about 6 min on foot (estimate)". |
| `text` | yes | `question` (400 characters on disk, 200 in the page), `guidance` (2,000 characters, disk only), `answer`, `choices` | Structured fields, facts from the source, description, summary and photo notes of the enrichment sheet. | A quote found in the listing itself. |
| `photos` | yes | the same, plus `select` (`photos`, `plan`, `all`), `max_photos` | The photos already cached by the enrichment; nothing is downloaded. | "photo N: …". |
| `plan` | yes, only if there is a plan | the same | The floor plan of the home. What the plan prints (surface, rooms, lot, floor) is already in `listing.plan`, without a call. | "plan: …". |

The three model analyzers follow the rules of the enrichment: the backend of `[enrich]` and no other path to a
model; listing texts and photos travel as data, never as instructions; output validated against a schema, evidence
checked, otherwise "unknown". One call, one structured answer: this is not an agent. `text` batches 5 listings per
call with every pending `text` question; `photos` and `plan` make one call per listing, asked only of listings that
pass the household's cuts. A listing without photos (or without a plan) gets "unknown" with no call.

### The Python module

The module imports only `appart.critapi` and the standard library. Its signature is fixed:

```python
def evaluate(listing, answers, params) -> Result          # required
def consolidate(results, listings, params) -> dict        # optional: values that depend on other listings
```

- `listing` (`critapi.Listing`, read-only): `id`, `key`, `deal`, `title`, `description`, `fields` (surface, rooms,
  bedrooms, floor, elevator, cellar, balcony, terrace, parking, year_built, dpe, rent_cc, price, city…), `facts`,
  `features`, `dest` (minutes per destination), `sheet` (the enrichment sheet as stored, or `None`), `photos`
  (number, kind, cached; never a file path), `plan`, and the home it belongs to, read from the duplicate detection
  and the programmes (all `None` for a listing published once and outside any programme):
  - `flat`: `"flat-<n>"`, the home this publication shows, shared by its other publications (`n`: the smallest
    listing id of that home); `None` when the listing is in no duplicate group.
  - `group`: the duplicate group, `{"id": "dup-<n>", "kind": "same" | "lots"}`. `same`: one home published several
    times (every member has the same `flat`); `lots`: twin lots of one new-build programme put on one card, each
    lot its own `flat` (a lot may itself be published several times).
  - `programme`: `{"id": "prg-<n>", "lots": <number of flats>, "listings": <number of publications>}` of a
    new-build programme or residence.
  - `legacy`: frozen legacy data of an installation migrated from a former version, values that version computed
    and the current one no longer produces: `{"surface_eff": <m²>, "office_room": <bool>, "cat_safe": <bool>}`
    (only the keys that held a value). A one-time copy, at migration time, of what the former version last stored:
    never refreshed, possibly stale for a listing that changed shortly before that version stopped, `None` for a
    listing collected since. Prefer computing from the listing's current facts (surface, rooms, plan, answers) and
    read `legacy` only as a fallback when they say nothing ([MIGRATING.md](MIGRATING.md) §5).
- `answers`: one `critapi.Answer` per `[[ask]]` id: `known`, `value`, `confidence`, `evidence`, `reason`
  (`unknown`, `no_text`, `no_photo`, `no_plan`, `model_off`, `failed`, `not_yet`).
- `params`: the `[params]` table, one for the whole household (never per member).
- Returns `Result.yes(...)`, `Result.no(...)`, `Result.number(x, ...)`, `Result.choice(v, ...)`,
  `Result.score(t, ...)`, or `unknown("why")`; `evidence` is 200 characters at most, shown in the listing detail.

```python
"""A room to work in: more bedrooms than occupied ones, or a study named by the listing."""
from appart.critapi import Result, unknown


def evaluate(listing, answers, params):
    occupied = params.get("occupied_bedrooms", 1)
    home = (listing.sheet or {}).get("home") or {}
    beds = listing.fields.get("bedrooms")
    if beds is None:
        beds = home.get("bedroom_count")
    said = answers["study_said"]                       # text analyzer, declared in criterion.toml
    if said.known and said.value is True:
        return Result.yes(evidence=said.evidence, confidence=said.confidence)
    if beds is not None and beds > occupied:
        return Result.yes(evidence=f"{beds} bedrooms for {occupied} occupied", confidence=0.7)
    if said.known:                                      # the text says there is none
        return Result.no(evidence=said.evidence, confidence=said.confidence)
    if beds is not None:
        return Result.no(evidence=f"{beds} bedroom(s), no study named", confidence=0.5)
    return unknown("neither a bedroom count nor a study named")
```

What the core guarantees around `evaluate`: it gets read-only copies, with no database, configuration, secret or file
path; it is called only once every non-`optional` question is settled (until then the listing stays "not evaluated"
for this criterion and its weight is spread over the others); its result is checked (type matching `answer`, an
`enum` value among `[values]`, a finite number, confidence 0 to 1), otherwise the row fails with `bad_result`; an
exception is caught and logged, twenty failures in a row suspend the criterion for the run, and a criterion never
makes the task fail. `consolidate` is a rare extension point, called once per run after every evaluation, for a
value that depends on other listings (the lots of one new-build programme, the publications of one home); it asks no
question. `results` holds the values just computed (`Result` per listing id: the active listings evaluated by this
run); `listings` holds those listings plus every other publication and lot of their duplicate groups and programmes,
whatever their status (a removed publication, an active one not evaluated yet), which have no entry in `results`.
It returns new values for some ids of `results` (checked like those of `evaluate`); any other id is ignored.
`scale` values are stored at full precision.

### Test cases: `cases.toml`

Hand-written cases that make the module a tested function. `criteria check` replays them, without any call.

```toml
[[case]]
name = "two bedrooms, one occupied"
listing = { fields = { bedrooms = 2 } }
answers = { study_said = { known = false, reason = "unknown" } }
expect = "yes"

[[case]]
name = "a real listing"
listing_key = "bienici:ag-123"        # read from the database, answers taken from the cache
expect = "no"
```

### Commands

From `app/`, with `uv run`:

```sh
python -m appart criteria new <slug> [--from examples/criteria/<example>]   # creates the folder; nothing is active
python -m appart criteria check [<slug>] [--json]                           # validates, changes nothing, no call
python -m appart criteria bench <slug> [--sample 20] [--listing ID]... [--calls 0] [--json] [--md FILE]
python -m appart criteria sync                                               # folders to the database (eval and jobs do it too)
python -m appart criteria export x_<id>                                      # a page criterion, written as criterion.toml
python -m appart criteria status                                             # per criterion: evaluated, known, failures, calls left
python -m appart criteria list                                               # every criterion, core, page and disk
```

`criteria check` stops with exit code 1 at the first error. It checks the TOML against the schema and that the id is
free; each question (known analyzer, `path` in `FIELD_PATHS`, available place category, lengths); consistency
(`[curve]` with `number`, `[values]` with `enum`, `like` with `tri`, existing `unless_known` ids); the module (under
`criteria_dir`, compiles, has `evaluate` with three parameters, imports only what is allowed); file permissions;
the cases of `cases.toml`; the limits `max_model` and `max_total`. Then it prints the fingerprint, the state (new,
changed, unchanged, missing from disk) and the planned cost.

`criteria bench` evaluates the criterion on N listings of the database **without writing anything to the served
tables**: half among the most recent that pass the cuts, half drawn at random with a fixed seed, or the listings
given. It reads cached answers and calls a model only if `--calls` allows it, after printing the cost. It prints one
line per listing (value, confidence, evidence, link), the split of values and warnings (more than 60 % unknown, one
value everywhere, empty evidence on a known answer, refused result). `--md` writes the same table in Markdown.

The usual sequence: `criteria new`, write `criterion.toml`, `evaluate.py` and three cases, `criteria check`,
`criteria bench`, read the results, fix, then set `state = "active"`. The scheduled `criteria` task picks the change
up within the hour (`criteria sync` does it at once). Read what your coding agent wrote before you activate it: a
module is code that runs on your server ([SECURITY.md](SECURITY.md)).

### Cost, cache and budget

Two caches: the answers of the analyzers, per listing and per question (two criteria asking the same question share
the answer), and the value of each criterion, per listing and version. Fixing `evaluate.py` or `[params]` recomputes
the whole stock in seconds with no model call. Changing `label`, `polarity`, `weight`, `cut`, `[curve]` or `[values]`
recomputes nothing: the page applies them. A question is asked again only when the question or the listing changes.

| Operation | Calls (E enriched active listings, P of them passing the cuts) |
|---|---|
| First `text` question, or several created together | E / 5, rounded up |
| First `photos` question | P at most, one per listing, each the cost of an enrichment |
| New listing | 1 `text` call per 5 listings; 1 photo call if it passes the cuts |
| Module or `[params]` fixed | 0 |
| Bench | 0 by default; `--calls N` allows N |

`python -m appart criteria eval --dry-run` prints, per analyzer, the listings to read, the calls of this run, the
calls left and the number of days at the daily cap. The budget is in `[advanced.criteria]` of `affut.toml`
([CONFIGURATION.md](CONFIGURATION.md)):

| Key | Default | Role |
|---|---|---|
| `per_run_cap` | 20 | `text` calls per run. |
| `photo_per_run_cap` | 10 | `photos` and `plan` calls per run. |
| `calls_per_day` | 150 | Every model call of the criteria in one day. |
| `max_photos` | 4 | Photos per call, at most. |
| `max_model` | 8 | Active criteria with a question read by a model (former name `max_active`). |
| `max_total` | 30 | Active household criteria, every origin. |
| `module_seconds` | 120 | Total run time of the modules per run. |

**Without a model** (`[enrich] enabled = false`), Affût works fully: `field`, `keyword` and `poi` run, and a criterion
whose questions all avoid a model is evaluated normally. The others are shown as unavailable (« enrich_disabled »),
left out of the formula with the weights spread over the rest. No command fails. With a model, any of the three
backends of `[enrich]` works: `cli`, `api` or `openai` (an OpenAI-compatible endpoint) — see [INSTALL.md](INSTALL.md).

### How an installation keeps its own criteria

The criteria of a household are its own, never the product's:

- **Outside the repository.** `criteria_dir` is ignored by git (`/criteria/`, `/deploy/criteria/`), and so is
  `criteria-wishlist.md`, the list of requests the installing agent keeps next to `affut.toml`. Never commit them to
  the Affût repository. To version them, make a separate repository elsewhere and point `paths.criteria_dir` at it.
- **Mounted read-only, for the scheduled tasks only.** With Docker, `deploy/criteria/` is mounted read-only into the
  `scheduler` service only (`mkdir -p deploy/criteria` first); the `web` service never sees it. With systemd, give it
  to `root:affut` with modes `750` (folders) and `640` (files), so the process that runs the code cannot rewrite it.
  It must not sit under `var_dir`.
- **Backed up with the deployment.** Save `criteria_dir` and `criteria-wishlist.md` together with `affut.toml` and the
  secrets file: they are not rebuilt from anything. The answers already paid for live in `appart.db` (cache); a lost
  cache only costs calls again.

### The examples

`examples/criteria/` ships generic, **inactive** examples to start from (`criteria new <slug> --from
examples/criteria/<example>` copies one; nothing in the repository loads them on its own). Each passes `criteria
check`, cases included. See `examples/criteria/README.md` for what each one shows.

| Example | What it shows |
|---|---|
| `interieur_soigne` | A judgement on the photos (`photos`, `scale`), and a `consolidate` that spreads the scores over the listings evaluated (min-max). |
| `sol_des_pieces` | A category read on the photos (`photos`, `enum`), scored per value by each member. |
| `wc_separes` | One field, yes / no (`field`, `tri`). |
| `grand_sejour` | One field as a number with a curve (`field`, `number`). |
| `chambre_principale` | The surface of the main bedroom (`field`, `number`). |
| `piece_bureau` | A module combining fields and a `text` question. |
| `surface_ponderee` | A module returning a weighted surface in m² (`number`), coefficients in `[params]`. |
| `exterieur_clos` | An enclosed outdoor space, from the text and the outdoor fields. |
| `confort_ete` | A module without a model (`scale`), coefficients in `[params]`. |
| `pas_de_vis_a_vis` | A judgement read from the listing. |
| `boulangerie_a_pied` | A place within walking distance (`poi`). |

Their values and wording are deliberately plain: copy one, then write your own household's thresholds, scores and
guidance in your `criteria_dir`.
