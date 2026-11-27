# Installing Affût with a coding agent

This document is written for **your coding agent**: the AI coding assistant you run in the cloned repository, on
your own server, and to which you say: "Install Affût by following docs/INSTALL-WITH-AN-AGENT.md". Any agent that
can read files, run shell commands and ask you questions can follow it; it is tested with Claude Code. Below, "you"
is the agent and "the user" is the person installing Affût.

The user's **first step once they are signed in** is to talk to their assistant in the page: you, in this same
session (see the last section, "After the installation: hand over to the conversation in the page"). Plan to offer it
as soon as step 7b is verified.

Follow the steps in order. **Configuration comes first** (steps 1 to 5): for each question, write the answer at once
where it belongs and verify it before asking the next one. The services come after (steps 6 and 7). At any time,

```sh
cd app && uv run python -m appart --config <path of affut.toml> setup status
```

tells where the installation stands: seven numbered lines, one per step, each with rows `done`, `missing` or
`to do` (exit code 0 when nothing is missing, 1 otherwise, 2 when `affut.toml` is invalid). It reads only, and
sends no network request unless `--online` is given (it then tests the mailbox and the server's `healthz`).
`--json` gives the same content for a program. Example:

```
Affût: installation status (/etc/affut/affut.toml)
 1 Public URL      done     https://homes.example.org/affut/
 2 Sign-in         done     google: client id and secret set · callback https://homes.example.org/affut/auth/callback/google
                   missing  no owner signed in yet: open the bootstrap link (docs/INSTALL-WITH-AN-AGENT.md, step 6)
 3 Alert mailbox   missing  AFFUT_IMAP_PASSWORD is not set (secrets file)
 4 Search          done     rent · 40 min around "Office" · rent max 1500 · 2 destinations
 5 Criteria        done     model: off · core: energy_cost · local: 3 active, 1 off
                   to do    criteria-wishlist.md: 1 request without a decision (#4)
 6 Region          done     idf · timetable valid until 2027-01-10
 7 Start           to do    no collection run yet (enabled sources: captures, mail)
```

Details of the commands: [INSTALL.md](INSTALL.md); every key: [CONFIGURATION.md](CONFIGURATION.md); SSO providers:
[SSO.md](SSO.md); the household's settings and criteria: [CUSTOMIZE.md](CUSTOMIZE.md).

## Security rules (for the whole procedure)

1. **Never display a secret** (SSO client secret, token, IMAP password, API key, content of `secret.key` or
   `service.token`, bootstrap link): not in your answers, not in a command whose output comes back to you. Never
   read the secrets file. To check that a secret is present, use `appart config show` or `appart setup status`,
   which mask them (a mailbox login may appear masked, as `a***@example.org`).
2. **Never commit** `affut.toml`, a secrets or environment file, a secret, **the installation's own criteria
   (`criteria_dir`) or `criteria-wishlist.md`**. Add nothing to git during the installation. Before finishing,
   `git status --short` must show none of these files (`.gitignore` already lists them; do not change it).
3. **The user types the secrets**, in the secrets file, with their own editor. Do not ask for them in the
   conversation. If the user pastes one anyway, do not repeat it, write it nowhere yourself, and advise them to renew
   it at the provider and type the new one in the file.
4. **Ask for explicit confirmation before any root command** (`sudo`, writes in `/etc`, `/opt`, `/var/lib`,
   `systemctl`, package installation) **and before installing any service** (systemd units, `docker compose up`).
   Show the exact command, explain its effect in one sentence, wait for "yes".
5. **Start no automated collection** (`appart collect`, a source added to `[sources] enabled`, a collect timer) on a
   site until the user has confirmed they are allowed to use it ([SOURCES.md](SOURCES.md),
   [DISCLAIMER.md](../DISCLAIMER.md)). Without that confirmation, keep `enabled = ["captures"]`. In buy mode this rule
   applies identically: collecting sales on Bien'ici is an automated collection like any other.
6. **Never turn on the extension's automatic walk** for the user (sites declared in the Réglages (settings) page, the extension's
   checkbox). Explain that it exists and that it is theirs to turn on, if the site allows it.
7. **Never click, open or fetch a link of an e-mail** (alert verification, account confirmation, magic link). A
   `verification` message seen by `mail check` is confirmed by the user, from their own mail client.
8. Send no data of the user (addresses, work places) to an online service without their agreement. For the position
   of a destination, ask the user for its coordinates (right click on an online map, "copy coordinates").
9. Write no personal data in a file tracked by git.
10. **Announce the number of model calls before any command that spends them**, and wait for the user's agreement:
    `appart criteria eval`, `appart criteria` (no action), `appart criteria test` on a criterion read by a model,
    `appart criteria bench --calls N`. `appart criteria eval --id <id> --dry-run` gives the count without calling
    anything; `appart criteria test` makes one call per batch of 5 listings (one with the default sample). A criterion
    read by a model that is created **active** is evaluated by the `jobs` task within 5 minutes: create it off
    (`--off`, or `state = "off"`) until its cost is accepted.
11. **Read a local criterion before activating it, and make the user read it.** A criterion module (`evaluate.py`)
    is code run by the server with the rights of the scheduled tasks; it is not sandboxed. Show the user the files
    you wrote, `criteria check` and `criteria bench` results, then activate. A criterion copied from elsewhere is
    third-party code: read it in full first.
12. **Never suggest a loan rate**: ask for the one the user's bank announced. Without a rate, Affût assumes none.

## Before you start

Ask the user, then check yourself:

- **Install method**: Docker (Docker Engine and Compose present?) or systemd directly. Check: `docker compose
  version`, `uv --version`, `python3 --version` (3.12 or later).
- **Reverse proxy**: nginx or Caddy, installed or not; existing https certificate or one to obtain.
- **Where `affut.toml` lives**: `deploy/affut.toml` (Docker) or `/etc/affut/affut.toml` (systemd, root: rule 4).
  Start from `affut.example.toml`, whose sections follow the steps below. The secrets file goes next to it:
  `deploy/affut.env` (Docker) or `/etc/affut/affut.env` (systemd), copied from `deploy/affut.env.example`, mode
  `600` (or `640`, group `affut`).

Tell the user now what they will do by hand, in parallel: create the SSO application at the provider, point the DNS
name at the server, create a mailbox dedicated to the alerts, type the secrets in the secrets file, approve root
commands and services.

After each step below, run `appart config check` (it must print `ok: …`; an error gives the path of the key) and
`appart setup status` (the line of the step must have no `missing` row, or only the ones the step leaves for later).
Before the services exist, `appart …` means `cd app && uv run python -m appart --config <path of affut.toml> …`.

## Step 1. Public URL

Ask for the public address of the instance (`https://…/`), with or without a path prefix. Write `[server]
public_url` (with the final `/`) and `trusted_proxies` (`["172.30.57.1"]` with the supplied `compose.yaml` and a proxy
on the host; `["127.0.0.1"]` without Docker). `[paths]`: relative with Docker; absolute under `/var/lib/affut/`
without Docker.

**Verify**: `appart config check` (https is required outside `localhost`); `getent hosts <name>` resolves to this
server's public address; `setup status` line 1 `done`. After the start (step 7): `curl -fsS <public_url>healthz`.

## Step 2. Sign-in provider (SSO)

Google, Microsoft, GitHub, GitLab, Apple (untested) or a self-hosted OIDC server. Choose a key (`google`, `sso`…).
Write `[auth.providers.<key>]`: `preset`, `client_id` (the user gives it: it is not a secret) and the provider's own
keys (OIDC: `issuer`). Give the user the exact callback URL to declare at the provider,
`<public_url>auth/callback/<key>`, and the walkthrough of [SSO.md](SSO.md). The user types
`AFFUT_AUTH_<KEY>_CLIENT_SECRET` in the secrets file (rule 3).

**Verify**: `appart config show` shows the secret as set (masked) and the `callback_url`; `setup status` line 2:
the provider row is `done` (the "no owner signed in yet" row stays `missing` until step 7).

## Step 3. Alert mailbox

Leboncoin, SeLoger and PAP block automated access from a server; Affût reads instead the alert e-mails their saved
searches send. The step is the same in rent and in buy mode: when buying, the `mail` source reads the sale alerts,
with rules not validated yet ([SOURCES.md](SOURCES.md#sale-mode-of-the-mail-alerts-captures-and-jinka-not-validated));
`setup status` line 3 then adds a `todo` row that says so.

- **3a. The dedicated mailbox.** The user creates an address reserved for the alerts, with IMAP enabled (an app
  password when the provider offers one). Nothing to write.
- **3b. Server and credentials.** Write `[sources.mail]` `host`, `port` (993), `folders` (default `["INBOX"]`; add
  the spam folder if alerts land there), `sites` (default `["leboncoin", "seloger", "pap"]`). The user types
  `AFFUT_IMAP_USER` and `AFFUT_IMAP_PASSWORD` in the secrets file (rule 3). The old `env_file` key is still read, with
  a deprecation warning: do not add it to a new installation. Then test the mailbox; it needs the variables in the
  environment of the command. Before the services exist, the simplest is that the user runs it in their own shell:

  ```sh
  set -a; . deploy/affut.env; set +a        # or /etc/affut/affut.env (root to read it: rule 4)
  cd app && uv run python -m appart --config <path of affut.toml> mail check
  ```

  If you run it yourself, run exactly that form (it loads the file without printing it; the output of `mail check`
  never contains a secret) and never `cat`, `grep` or `echo` the file. After the start, run it in the container or as
  the `affut` user (step 7). `mail check` opens the mailbox read-only (`LOGIN`, `EXAMINE`, `UID SEARCH`,
  `UID FETCH … BODY.PEEK[]`, `LOGOUT`), stores nothing, exits 1 when the connection fails, and prints the messages
  per folder, the server id seen in `Authentication-Results`, the type of the last 30 messages and, per configured
  site, "N alerts recognised" or "no alert received: check the alert on the site". Copy the id it prints into
  `[sources.mail] authserv_id`.
- **3c. Which alerts on which sites.** On each site of `sites`, the user saves a search with their criteria (zone,
  budget, rooms) and an e-mail alert to the dedicated mailbox, at the highest frequency offered (see
  [SOURCES.md](SOURCES.md#email-alerts), "Email alerts"). A site often sends a confirmation e-mail first: `mail check` shows it
  as `verification`; **the user confirms it from their own mail client** (rule 7). When the alerts arrive and the
  user has confirmed rule 5, add `"mail"` to `[sources] enabled`.

**Verify**: `mail check` exits 0 and lists alerts for each site of `sites`; `setup status` line 3 has no `missing`
row. After the start: `appart mail`, then `appart status`.

## Step 4. Rent or buy, zone, budget, destinations

Before the first start, write the `[household]` seed of `affut.toml` (format: [CUSTOMIZE.md](CUSTOMIZE.md));
after it, the seed is ignored and you use the commands `appart household show`, `appart household set <path> <JSON
value>`, `appart household destination add …`, or guide the owner in the Réglages page.

1. **Rent or buy?** One kind per installation (not "both"). Seed `[household.search] kind = "rent"` or `"buy"`;
   after: `appart household set search.kind '"buy"'`. In buy mode, say at once what does not work yet (the
   "rent only" list of [CUSTOMIZE.md](CUSTOMIZE.md#renting-or-buying)): `inli` and `cdchabitat` are rent only;
   Bien'ici, Jinka, the e-mail alerts and the captured pages read sales from assumed rules, not validated yet
   ([SOURCES.md](SOURCES.md#renting-or-buying)); `setup status` reminds it on the mailbox line (step 3).
2. **Budget**:
   - rent: maximum rent, minimum surface and rooms (`[household.budget] rent_max`, `surface_min`, `rooms_min`; after:
     `appart household set budget.rent_max 1600`), furnished accepted, flat share accepted (`[household.search]
     furnished`, `shared`; after: `appart household set search.furnished true`);
   - buy: maximum price fees included, minimum surface and rooms (`[household.budget] price_max`, `surface_min`,
     `rooms_min`; after: `appart household set budget.price_max 350000`); then the down payment, **the rate announced
     by their bank** (rule 12), the duration, and if known the insurance and the notary fees (`[household.finance]
     down_payment`, `rate_pct`, `years`, `insurance_pct`, `notary_pct`, `notary_pct_new`; after: `appart household
     set finance '{"down_payment": 60000, "rate_pct": 3.6, "years": 25, "insurance_pct": 0.3, "notary_pct": 7.5,
     "notary_pct_new": 2.5}'`). Outside the Réglages page nothing fills in missing values: without `years` the
     monthly cost is not computed; without `insurance_pct` or `notary_pct` those parts count 0. The values 25 years,
     0.3 %, 7.5 % (existing) and 2.5 % (new) are the assumptions the page shows: present them as such. Without a
     rate, write no `rate_pct` (or `null`): the cost criterion then scores on the price.
3. **Zone**: region (only preset supplied: `idf`, written in `[region] preset`), then the zone: driving time around a
   destination, departments, communes or radius (`[household.search] zone`, `exclude_departments`; after:
   `appart household set search.zone '{"kind": "departments", "codes": ["91", "94"]}'`).
4. **Destinations**: for each, a name, coordinates (rule 8), the mode (`drive`, `transit`, `bike`) and its role
   (counts in the score, cut only, or information). Seed `[[household.destinations]]`, ids `d_` then 8 characters
   among `a-h j k m n p-z 2-9` (e.g. `d_office23`); after: `appart household destination add --label Office --lat
   48.8566 --lon 2.3522 --mode transit --role score --max-minutes 40`.

**Verify**: `appart config check` (it checks the seed); after the first start, `appart household show` (values read
from the database); `setup status` line 4 `done`.

## Step 5. Model and criteria

### 5a. A model, or not

Ask whether listings should be read by a model, and which one. It is optional: without it, Affût works on facts and
on the criteria that need no model; criteria read by a model stay "not evaluated" and do not count in the scores.
Write `[enrich] enabled`, `backend`, `model`:

- `backend = "cli"`: the Claude Code CLI installed on the server (`claude_bin`), with its own login;
- `backend = "api"`: the Anthropic API, `model` required (full model id), key `ANTHROPIC_API_KEY`;
- `backend = "openai"`: any OpenAI-compatible endpoint, a local server included: `base_url`, `model`, and the key in
  the variable named by `api_key_env` (default `OPENAI_API_KEY`).

The user types the key in the secrets file (rule 3); its cost is theirs.

**Verify**: `appart config check`; `setup status` line 5 shows the model (and no `missing` row about its key or
binary).

### 5b. "Which criteria matter to you?"

If the services already run and the owner is signed in, prefer to ask this question **in the page's conversation**
(section "After the installation" below): the owner answers in the page, you see real listings with them.

Ask the question in plain words and let the user list what matters ("no ground floor", "a room to work from home",
"10 minutes' walk from a school"). For **each** sentence, first write a row in `criteria-wishlist.md`, next to
`affut.toml` (never committed, rule 2), then choose, in this order:

1. **A core criterion** (`appart criteria list` lists them, on or off): turn it on (`appart criteria enable
   parking`, or `[household.criteria] enabled` in the seed), or explain that it is a setting each member makes in the
   page (weight, cut, floor preferences) and create nothing.
2. **A declarative criterion with one question and no model** (`field`, `keyword`, `poi`): `appart criteria add
   "<label>" --phrase "<statement>" --method field|keyword|poi --spec '<JSON>'`. Examples: "no ground floor" =
   `--method field --spec '{"path": "floor", "op": ">=", "value": 1}'`; "energy class C or better" =
   `--spec '{"path": "dpe", "op": "<=", "value": "C"}'`; a keyword = `--method keyword --spec '{"any": ["sans
   vis-à-vis"], "none": ["vis-à-vis proche"]}'`; a walk to a place = `--method poi --spec '{"category": "bakery",
   "max_walk_min": 10}'` (categories: `supermarket`, `superette`, `organic`, `pharmacy`, `bakery`, `restaurant`,
   `fast_food`, `market`, `culture`, `sport`, `pool`, `pitch`, `park`, `station`; a straight-line estimate, which
   needs the region's `context` data of step 6). Say what the method cannot know (a missing value is "unknown"; no
   negation is understood beyond the `none` list). `appart criteria test <id>` tries it at no cost.
3. **A declarative criterion with one question read by a model** (`text`, `photos`), only with a model (5a).
   Rephrase the sentence with the user, affirmative and checkable on a listing ("The flat is not overlooked by a close
   building"), 200 characters at most. Create it off: `appart criteria add "Not overlooked" --phrase "The flat is not
   overlooked by a close building" --off` (options `--answer tri|scale`, `--polarity good|bad`, `--cut`, `--weight`, `--group`). Announce
   its cost (rule 10: `appart criteria eval --id <id> --dry-run`), try it (`appart criteria test <id>`, one call), show
   the 5 answers and their quoted evidence, correct the phrase if the evidence is off (`appart criteria set <id>
   --phrase "…"`, cost announced again), then `appart criteria enable <id>`.
4. **A specific development**, when a sentence needs several questions, a number or a category, a curve, or a
   combination: `appart criteria new <slug> --from examples/criteria/<closest example>`, then write in
   `<criteria_dir>/<slug>/` the `criterion.toml`, the `evaluate.py` and three cases in `cases.toml`
   ([CUSTOMIZE.md](CUSTOMIZE.md) and [ARCHITECTURE.md](ARCHITECTURE.md) §8.4 describe the format); run
   `appart criteria check <slug>` (validates, calls nothing) and `appart criteria bench <slug>` (20 listings, nothing
   written, no call without `--calls N`: rule 10); show the user the files and the results (rule 11), correct, and only
   then write `state = "active"` in `criterion.toml`. `appart criteria sync` (also run by the scheduled tasks) makes it
   reach the page.
5. **Impossible with the data** (a school, a noise): say so, and write it down in the wish list.

Then update the row: decision, criterion, state, notes. Format of `criteria-wishlist.md` (`setup status` reads this
table; it also accepts the French words of the contract):

```markdown
# Requested criteria

| # | Date | Request, in the user's words | Decision | Criterion | State | Notes |
|---|---|---|---|---|---|---|
| 1 | 2026-11-26 | "no ground floor" | core | taste `ground_floor` and its cut | active | set by each member in Questions |
| 2 | 2026-11-26 | "a room to work from home" | module | `x_home_office` | trial | bench: 20 listings, 9 yes, 4 unknown |
| 3 | 2026-11-26 | "10 minutes' walk from a school" | impossible | | refused | no school in the region's data |
```

Decisions: `core`, `declarative`, `module`, `impossible`. States: `requested`, `trial`, `active`, `refused`,
`abandoned`. At most 8 active criteria read by a model and 30 active criteria in all (`[advanced.criteria]
max_model`, `max_total`). Label, polarity, cut, weight and group change without any call (`appart criteria set`, or
the matching keys of `criterion.toml`); changing a question, the module or `[params]` re-evaluates the criterion (a
model question: rule 10 first). `appart criteria remove <id>` archives a page criterion (its id is never reused).
Invent no configuration key.

**Verify**: `appart criteria check` exits 0; `setup status` line 5 has no `missing` row and no request without a
decision; after the start, `appart criteria status` gives each criterion its evaluation rate.

## Step 6. Region data

Written in step 4 (`[region] preset`); built now, after the services of step 7 are installed or in the same session.
Follow [REGION.md](REGION.md). Warn about the duration and the downloads (several hundred MB), then run
`appart region check`, the download of the public files of the `context` step, and `appart region build`. Without
local routing, run the steps without `osm` and `graph`.

**Verify**: `appart region check` without error; `stations.json`, `lines.geojson` and `communes_scope.json` present
in `data_dir`; `setup status` line 6 `done` (it also shows until when the timetable is valid); after the start, the
map of the page shows the lines.

## Step 7. Start, bootstrap, scheduled tasks

### 7a. Install and start

Follow [INSTALL.md](INSTALL.md) §3 (Docker) or §4 (systemd). Each root or service command: rule 4.

- Docker: `docker compose -f deploy/compose.yaml up -d --build` (with `AFFUT_WITH_ROUTING=1` for local routing).
- systemd: user `affut`, `uv sync` of both projects, folders, `affut-web.service`.
- Reverse proxy: adapt `deploy/nginx/affut.conf` or `deploy/caddy/Caddyfile` (name, prefix, certificates), then
  `nginx -t` or `caddy validate` before reloading.

From now on, run an `appart` command as the installation does: under Docker,
`docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart setup status`; under
systemd, `sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml /opt/affut/app/.venv/bin/python -m appart setup
status` (rule 4). These forms have the secrets in their environment.

**Verify**:

```sh
curl -fsS http://127.0.0.1:8767/healthz                                           # {"ok":true}
curl -sS -o /dev/null -w '%{http_code}\n' https://<name>/<prefix>auth/login       # 200, over https
```

Do not use `curl -I`: the server answers 405 to a `HEAD` request. A 503 on `auth/login` means that no provider is
declared in `[auth.providers]`.

### 7b. Owner bootstrap

Find the bootstrap line in the log (`docker compose -f deploy/compose.yaml logs web | grep auth/bootstrap` or
`journalctl -u affut-web.service | grep auth/bootstrap`). It is written once, at the first start with a provider
declared; a restart writes no other while it is valid (24 h). The link is a single-use secret: do not copy it into
your answer; tell the user the command that shows it and let them open it. If it is lost or expired, the
`bootstrap-token` command of [INSTALL.md](INSTALL.md) §6 (`… entrypoint.sh dash auth bootstrap-token` under Docker,
`python -m dash.auth bootstrap-token` under systemd) revokes the old link and prints a new one: same rule, the user
runs it and reads it (rule 4 for the root command). On a migrated installation, the bootstrap page offers to take
over an existing member (`p1`, `p2`): the user chooses.

**Verify**: the user confirms they are signed in and see the page; the Settings page (« Réglages » in French) opens;
`setup status` line 2 has no `missing` row. On a household that is not set up yet, the page opens by itself on the
conversation (see the last section): that is the cue to hand over.

### 7c. Scheduled tasks

- Docker: the `scheduler` service already runs. Its default schedule contains `collect=3h` and `criteria=1h`: if the
  user confirmed no collected source (rule 5), remove `collect=…` from `AFFUT_SCHEDULE` in `compose.yaml` or confirm
  that `[sources] enabled` holds `captures` only. Before letting a criterion read by a model run: rule 10.
- systemd: enable `affut-jobs.timer`; `affut-collect.timer` only after the confirmation of rule 5;
  `affut-enrich.timer`, `affut-duel-reasons.timer`, `affut-answer-notes.timer` only if the model is enabled;
  `affut-criteria.timer` (hourly) as soon as the household has a criterion of its own: its methods without a model run
  even with the model off, and its model part is capped by `[advanced.criteria] per_run_cap` calls per run (20). Each
  activation: rule 4.

**Verify**: `systemctl list-timers 'affut-*'` or `docker compose -f deploy/compose.yaml logs scheduler`;
`appart status` after the first run; `appart setup status --online` (it also checks `healthz` and the mailbox).

## Final check

Tick each point in front of the user:

- [ ] `appart config check`: `ok`; `appart setup status`: exit 0, no `missing` row.
- [ ] Sign-in through the SSO works; a sign-in from an account not invited ends on the "not invited" page.
- [ ] `git status --short` shows no `affut.toml`, no secrets or environment file, no secret, no `criteria/` folder,
      no `criteria-wishlist.md`.
- [ ] Secrets file in mode `600` or `640`; you never displayed it.
- [ ] The web server listens on `127.0.0.1` only (`ss -ltn | grep 8767`).
- [ ] Reverse proxy over https, redirect from http.
- [ ] Region data built; map and travel times visible.
- [ ] Scheduled tasks active; collection only for the confirmed sources.
- [ ] Rent: `appart mail check` recognises alerts for each configured site; every verification e-mail was confirmed
      by the user.
- [ ] `appart household show`: the kind (rent or buy), the budget and, in buy mode, the financing, read from the
      database.
- [ ] `criteria-wishlist.md`: every request has a decision; `appart criteria status`: each criterion has its
      evaluation rate ("N listings evaluated out of M"); every local criterion was read by the user before activation.
- [ ] In the Réglages page, "Louer ou acheter" (rent or buy) section: the chosen kind and, in buy mode, the sources
      marked "location seulement dans cette version" (rent only in this version) and the sale sources marked
      "vente : non validée" (sale: not validated).
- [ ] Extension's automatic walk **not** turned on by you.

End with a summary: what is installed, where the files are (`affut.toml`, secrets file, `criteria_dir`,
`criteria-wishlist.md`), what is left to the user (invite the members, install the extension:
[EXTENSION.md](EXTENSION.md), backups: [INSTALL.md](INSTALL.md) §8).

## After the installation: hand over to the conversation in the page

Once the owner is signed in (step 7b), the rest of the household's search (step 4's details, step 5b's wishes, and
every later change) is best done **by talking in the page**: the panel "Talk to your assistant" (« Parlez à votre
assistant » in the French page), which the first-run screen opens by itself for the owner. This is the user's first
step after the installation: tell them so, then offer to switch:

1. Ask the owner to turn the conversation on (the button "Turn the conversation on" of the panel, or the
   Assistant block of the Settings page), or, with their agreement, write `[assistant] enabled = true` in
   `affut.toml`. The page shows « Assistant connected » once your session is looping.
2. Follow [prompts/assistant.md](../prompts/assistant.md) from then on, in this same session: you loop on `appart
   assistant wait` and answer in the page. Use the `appart` form of the installation (step 7a); under Docker add
   `-T` to `exec` so that `reply` reads its standard input.
3. `setup status` step 5 shows « assistant: on · attached session connected ».

Tell the user honestly what this session is: it lives as long as this terminal stays open (it also stops by itself
after an hour without a message), and their messages wait in a queue until an agent is started again. If they would
rather not keep a terminal open, the optional spawned mode (`[assistant] command` and `appart assistant serve`,
off by default) is described in [CUSTOMIZE.md](CUSTOMIZE.md#talk-to-your-assistant).

The same rules hold in the conversation (the brief repeats them). A user who prefers a terminal can stay here; the
page's form steps also work without any agent.
