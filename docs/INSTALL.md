# Installing Affût

This document describes a manual installation. The recommended way is to install with a coding agent (for example
Claude Code) on the server, which follows [INSTALL-WITH-AN-AGENT.md](INSTALL-WITH-AN-AGENT.md) and asks you the
questions in order; the steps below remain valid and let you check what was done.

An installation serves **one household** (one to a few people searching together). It consists of a web server,
commands run at regular intervals (collection, tasks, enrichment, criteria), two SQLite databases and the reference
data of your region.

Replacing a former installation (a `config.toml` under `app/`, an extension 0.5.x behind a proxy password): follow
[MIGRATING.md](MIGRATING.md), which refers back to the sections below.

Contents: requirements · configuration first · installation with Docker · installation without Docker · reverse
proxy · first sign-in · scheduled tasks · update and backup · troubleshooting.

## 1. Requirements

- A Linux server reachable from the Internet (a small VPS is enough for the web server; building the region data
  needs more memory and disk, see [REGION.md](REGION.md)).
- A domain name (or a subdomain) pointing to this server, and an https certificate. Caddy obtains one by itself; with
  nginx, use for example certbot. Affût refuses an http `public_url` outside `localhost`.
- An account with at least one identity provider (Google, Microsoft, GitHub, GitLab, or an OIDC server of your own),
  to create the sign-in application there: [SSO.md](SSO.md). Affût has no local password.
- With Docker: Docker Engine and the Compose plugin 2.24 or newer.
- Without Docker: Python 3.12 or newer (tested on 3.12, 3.14 and 3.15), [uv](https://docs.astral.sh/uv/), systemd,
  nginx or Caddy.
- Optional: Node.js 22 or newer to run the JavaScript tests.
- Optional: a language model. **Affût works fully without any model**; with one, it also completes the listing
  sheets and evaluates the criteria that read text or photos (section 2.4).

## 2. Configuration first

Write and check the configuration **before** installing any service. Each answer is written at once and checked;
`python -m appart setup status` tells you at any time where you stand (read-only; exit code 0 when nothing is
missing, 1 otherwise, 2 when `affut.toml` is invalid; `--json` for a stable output, `--online` to also test the
mailbox and the running server).

```sh
cd app && uv run python -m appart --config ../affut.toml setup status
```

The order, the one `setup status` follows:

1. Public URL of the instance.
2. Sign-in provider (SSO).
3. Mailbox for the alerts (optional, renting only).
4. Rent or buy, zone, budget, destinations (the seed `[household]`).
5. Model (yes or no, which backend) and "which criteria matter to you?".
6. Region data.
7. Start, bootstrap of the owner, scheduled tasks.

Two files, whatever the method:

| File | Content | Template |
|---|---|---|
| `affut.toml` | The deployment: public URL, SSO providers, region, sources, paths, model. No secret. | [`affut.example.toml`](../affut.example.toml) |
| environment file | The secrets: SSO client secrets, tokens, IMAP credentials, API key. Mode 0600. | [`deploy/affut.env.example`](../deploy/affut.env.example) |

Every key is described in [CONFIGURATION.md](CONFIGURATION.md). A variable of the environment always overrides the
same setting in `affut.toml`.

### 2.1 URL and sign-in

1. `[server] public_url`: the address you will type in the browser, with the final `/`
   (`https://affut.example.org/`, or `https://example.org/affut/` behind a prefix).
2. `[server] trusted_proxies`: the address of the reverse proxy as seen by Affût (`127.0.0.1` without Docker;
   `172.30.57.1` with the provided `compose.yaml` and a proxy installed on the host).
3. `[auth.providers.<key>]`: at least one provider, with its `client_id` ([SSO.md](SSO.md)). Its secret goes in the
   environment file: `AFFUT_AUTH_<KEY>_CLIENT_SECRET`.
4. `[server] default_language` (optional, default `"fr"`): the language of the page for a visitor whose browser asks
   for neither French nor English and who has not chosen one. The page is bilingual (French and English): each member
   picks theirs in the account menu, and the first visit follows the browser (`Accept-Language`).
5. `[server] remote_fonts` (optional, default `true`): by default the page loads its two typefaces from Google
   Fonts, so each member's browser contacts Google on every visit. `remote_fonts = false` serves the pages without
   them (system fonts, a stricter `Content-Security-Policy`); see [SECURITY.md](SECURITY.md), "What the browser asks
   of third parties".

### 2.2 Sources and the alert mailbox

`[sources] enabled`: the sources you are allowed to use ([SOURCES.md](SOURCES.md)). Start with `["captures"]` or an
empty list if in doubt.

The `mail` source reads the e-mail alerts that listing sites send to a mailbox **dedicated** to them (create one,
with IMAP enabled). Its server goes in `[sources.mail]` (`host`, `port`, `folders`, `sites`, `authserv_id`); its
credentials go only in the environment file:

```sh
AFFUT_IMAP_USER=alerts@example.org
AFFUT_IMAP_PASSWORD=…        # typed by you, never by an agent
```

The former `[sources.mail] env_file` (a `KEY=value` file with `IMAP_USER`, `IMAP_PASSWORD`) is deprecated: still read,
with a warning; the variables take precedence. Then check the mailbox, read-only:

```sh
cd app && uv run python -m appart --config ../affut.toml mail check
```

It prints the messages per folder, the id seen in `Authentication-Results` (to copy into `authserv_id`), the type of
the latest messages and, per configured site, how many alerts it recognises. It writes nothing and exits with code 1
when the connection fails. A message of type `verification` is an alert to confirm: open its link yourself from your
mailbox. When buying, the `mail` source is not used (renting only).

### 2.3 The household

Optional: the section `[household]` (seed of the household: rent or buy, zone, budget, destinations), copied into the
database on the first start. Without it, the owner enters these settings in the Réglages page. See
[CUSTOMIZE.md](CUSTOMIZE.md).

### 2.4 The model (optional)

`[enrich] enabled = false` is a complete installation: collection, scores, filters, maps and every criterion that
reads facts (`field`, `keyword`, `poi`) work. With `enabled = true`, choose one of three backends:

| `backend` | What it calls | Settings and secret |
|---|---|---|
| `cli` | The `claude` command-line tool, without interface, installed on the server (not in the Docker image). | `claude_bin`, `model` (default `sonnet`). |
| `api` | The Anthropic API. | `model` (full id, required); `ANTHROPIC_API_KEY` in the environment. |
| `openai` | Any OpenAI-compatible chat-completions endpoint (a hosted service or a local server). | `base_url`, `model`; the key in the variable named by `api_key_env` (default `OPENAI_API_KEY`). |

The cost of model calls is yours; the calls are capped per run and per day ([CUSTOMIZE.md](CUSTOMIZE.md),
"Cost, cache and budget").

### 2.5 Your criteria

Ask yourself which criteria matter to you. Most are a setting of each member in the page (weights, cuts, likes); a
sentence becomes a criterion created in the page; anything else is a criterion written on the server, as a folder
`<criteria_dir>/<slug>/criterion.toml` ([CUSTOMIZE.md](CUSTOMIZE.md)). `criteria_dir` is
`[paths] criteria_dir` (variable `AFFUT_CRITERIA_DIR`), by default `criteria/` next to `affut.toml`. It is ignored by
git and never committed; it must not be under `var_dir`. Check it with:

```sh
cd app && uv run python -m appart --config ../affut.toml criteria check
```

### 2.6 Check the file

Check the file before starting anything:

```sh
cd app && uv run python -m appart --config ../affut.toml config check   # "ok: …" or the list of errors
cd app && uv run python -m appart --config ../affut.toml config show    # resolved configuration, secrets masked
```

The web server refuses to start on an invalid configuration.

## 3. Installation with Docker

The files are in [`deploy/`](../deploy): `Dockerfile` (multi-stage image, non-root user `affut`, dependencies
installed by uv from the `uv.lock` files), `compose.yaml` (service `web` and service `scheduler`), `entrypoint.sh`,
`scheduler.py`.

```sh
git clone <repository address> affut && cd affut
cp affut.example.toml deploy/affut.toml          # then edit it (section 2)
cp deploy/affut.env.example deploy/affut.env     # then fill in the secrets
chmod 600 deploy/affut.env
mkdir -p deploy/criteria                         # your criteria written on the server (ignored by git)
docker compose -f deploy/compose.yaml run --rm --no-deps web appart config check
docker compose -f deploy/compose.yaml up -d --build
```

`deploy/affut.toml`, `deploy/affut.env` and `deploy/criteria/` are ignored by git. In the container, `affut.toml` is
mounted as `/srv/affut/affut.toml`: the relative paths of the example (`./var`, `./data`, `./routing/data`) land in
the three named volumes `affut-var`, `affut-data` and `affut-routing`. Keep them relative. `deploy/criteria/` is
mounted read-only as `/srv/affut/criteria` (the default `criteria_dir`), in the `scheduler` service only: the web
server never sees the code of your criteria.

What `compose.yaml` does:

- `web` listens on `127.0.0.1:8767` of the host only. Put an https reverse proxy in front
  ([section 5](#5-reverse-proxy)).
- `scheduler` shares the network of `web`: the commands reach the server at `http://127.0.0.1:8767` (the default of
  `server.internal_url`) with the service token. It runs the periodic commands one at a time following
  `AFFUT_SCHEDULE` (by default `jobs=5m collect=3h enrich=1h duel-reasons=6h answer-notes=6h criteria=1h`) and keeps
  the time of the last run in `var/scheduler.json`.
- The containers run read-only, unprivileged, with `restart: unless-stopped`.

The local routing engine (Valhalla, several hundred MB) is not in the default image. To include it:

```sh
AFFUT_WITH_ROUTING=1 docker compose -f deploy/compose.yaml build
```

Without it, car and bike times are straight-line estimates (`[routing] enabled = false`).

Running a command by hand:

```sh
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart setup status
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart status
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart region build
```

The `cli` backend (the `claude` command-line tool) is not available in the image: use `backend = "api"` or
`backend = "openai"`, or keep `[enrich] enabled = false`.

## 4. Installation without Docker (systemd)

The example units are in [`deploy/systemd/`](../deploy/systemd). They assume the code in `/opt/affut`, a system user
`affut`, the configuration in `/etc/affut/` and the data in `/var/lib/affut/`.

```sh
sudo useradd --system --home-dir /var/lib/affut --shell /usr/sbin/nologin affut
sudo git clone <repository address> /opt/affut
cd /opt/affut
sudo uv sync --project app --frozen --no-dev --group build
sudo uv sync --project web --frozen --no-dev
sudo python3 extension/build.py                  # the extension .zip served by the page ext/
sudo install -d -o affut -g affut -m 0750 /var/lib/affut /var/lib/affut/var /var/lib/affut/data /var/lib/affut/routing
sudo install -d -m 0755 /etc/affut
sudo install -d -o root -g affut -m 0750 /etc/affut/criteria   # criteria written on the server, read-only for affut
sudo cp affut.example.toml /etc/affut/affut.toml
sudo install -m 0640 -g affut deploy/affut.env.example /etc/affut/affut.env
```

In `/etc/affut/affut.toml`, give **absolute** paths (a relative path starts from the folder of the file, here
`/etc/affut`, which the service cannot write):

```toml
[paths]
var_dir = "/var/lib/affut/var"
data_dir = "/var/lib/affut/data"
routing_dir = "/var/lib/affut/routing"
criteria_dir = "/etc/affut/criteria"        # the default; files root:affut, mode 640
```

The web server and the commands read the reference files of the region in `paths.data_dir`. The table of rent caps
ships with the code (pack `fr`, `packs/fr/rent_caps.json`); add the towns of your zone and their Pinel zone in
`<data_dir>/rent_caps.json` (see [CONFIGURATION.md](CONFIGURATION.md)).

Then check and install the services (root commands: read them first):

```sh
sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml /opt/affut/app/.venv/bin/python -m appart --config /etc/affut/affut.toml config check
sudo cp deploy/systemd/affut-web.service deploy/systemd/affut@.service deploy/systemd/affut-*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now affut-web.service
sudo systemctl enable --now affut-jobs.timer affut-collect.timer
# optional, only with [enrich] enabled = true:
sudo systemctl enable --now affut-enrich.timer affut-duel-reasons.timer affut-answer-notes.timer
# household criteria (those without a model run even with [enrich] enabled = false):
sudo systemctl enable --now affut-criteria.timer
```

`affut@.service` runs a command of `app/` (`affut@collect.service` runs `python -m appart collect`). If you change
`[server] port`, carry it over to the `ExecStart` line of `affut-web.service`. `trusted_proxies` need not be repeated
there: uvicorn is started with `--no-proxy-headers` and the server itself reads `X-Forwarded-For`, only when the
connection comes from an address of that list.

Routing engine (optional, for driving and cycling times): its own venv in `routing/.venv`, which the commands look
for at `[advanced.routing] python` (default `../routing/.venv/bin/python`, relative to `app/`). Without it, travel
times fall back to the straight-line estimate (a warning in the log of each run). Create it as in
`routing/README.md`, then build the graph ([REGION.md](REGION.md)):

```sh
cd /opt/affut/routing
sudo uv venv --python 3.14 .venv
sudo uv pip install --python .venv/bin/python pyvalhalla
```

Another user, other paths, data under `/home`, or the `cli` model backend: keep the units and add a drop-in, as shown
in [`deploy/systemd/override.conf.example`](../deploy/systemd/override.conf.example) (`sudo systemctl edit
affut-web.service`, and the same for `affut@.service`). The `cli` backend runs the `claude` tool as the user of the
units, with that user's `HOME`: either log the tool in as `affut` (its home is `/var/lib/affut`, writable by the
units), or run the units as the user who holds the subscription (`User=`, `ProtectHome=read-only` and
`ReadWritePaths=` for its `~/.claude`), with an absolute `[enrich] claude_bin`.

## 5. Reverse proxy

- nginx: [`deploy/nginx/affut.conf`](../deploy/nginx/affut.conf). Two variants: at the root of a name
  (`https://affut.example.org/`) or under a prefix (`https://example.org/affut/`). Rate limit on `auth/`,
  `X-Forwarded-*` headers, request size raised to 4 MB for captures.
- Caddy: [`deploy/caddy/Caddyfile`](../deploy/caddy/Caddyfile). Automatic certificate. The rate limit needs a
  third-party module (noted in the file); the server itself limits attempts on `auth/*`.

In both cases the server stays mounted at the root and the proxy strips the prefix. Absolute URLs (SSO return,
invitation links) come only from `public_url`: the value of `public_url` and the real address must match exactly,
prefix included.

## 6. First sign-in: bootstrap of the owner

On the first start, if no owner has ever opened a session by SSO and at least one provider is declared in
`[auth.providers]`, the server writes **once** in its log a bootstrap link, valid 24 hours
(`[auth] bootstrap_ttl_hours`) and single-use. While that link is valid, a restart writes no other; if it expired
unused, the next start writes a new one:

```
Affût: no owner yet. Open https://affut.example.org/auth/bootstrap#t=afi_… (valid 24 h, single use)
```

To find it:

```sh
docker compose -f deploy/compose.yaml logs web | grep auth/bootstrap     # Docker
journalctl -u affut-web.service | grep auth/bootstrap                     # systemd
```

Open this link, choose your provider and sign in: you become the owner of the household. On a migrated
installation, the page also offers to take over an existing member that has no account yet (`p1`, `p2`) instead of
creating a new one. Then:

1. **Talk to your assistant** (recommended first step). On the server, in the repository folder, start your coding
   agent and tell it `Follow prompts/assistant.md` (with Claude Code: `claude "Follow prompts/assistant.md"`; tested
   with Claude Code, any agent that can run shell commands should work). On a new installation the page opens by
   itself on the conversation ("Talk to your assistant" in English, « Parlez à votre assistant » in French; also in
   the account menu); the owner presses "Turn the conversation on" (or sets `[assistant] enabled = true`) and
   describes the search in their own words: the assistant writes the household settings and the criteria that do not
   fit in boxes. The attached session lives as long as the agent's terminal stays open and stops by itself after an
   hour without a message; to have a service start the agent for each message instead, see
   [CUSTOMIZE.md](CUSTOMIZE.md#talk-to-your-assistant). Without an agent, fill in the Settings page (Réglages in
   French) yourself, the same settings: household name, destinations, search zone, budget, criteria (if you put no
   `[household]` seed).
2. Invite the other members (Réglages, Membres: one invitation link per person, single-use, valid 72 h by default,
   `[auth] invitation_ttl_hours`). Roles: `member` (writes), `viewer` (read-only). An invitation can be reserved to
   an e-mail address: it then works only if the provider declares that address verified.
3. Build the region data: [REGION.md](REGION.md).
4. For the extension, each member of role `member` or owner creates their API token (a `viewer` has none):
   [EXTENSION.md](EXTENSION.md).

`setup status` should now report every line as done.

Lost or expired link, or an owner who lost their access: the following command revokes the pending bootstrap links
and prints a new one (it stops with an error if no provider is declared).

```sh
docker compose -f deploy/compose.yaml exec web /opt/affut/deploy/entrypoint.sh dash auth bootstrap-token   # Docker
sudo -u affut env AFFUT_CONFIG=/etc/affut/affut.toml sh -c 'cd /opt/affut/web && .venv/bin/python -m dash.auth bootstrap-token'
```

## 7. Scheduled tasks

| Command | Suggested pace | Role |
|---|---|---|
| `jobs` | 5 min | Recomputations requested by a settings change (zone, destination, criterion). |
| `collect` | 3 h | Collection from the sources of `[sources] enabled`, history, removals, features, duplicates. |
| `enrich` | 1 h | Completion of the listing sheets by a model; does nothing while `[enrich] enabled = false`. |
| `duel-reasons`, `answer-notes` | 6 h | The model reads the free texts typed in the page; same. When buying: clean stop, « location seulement ». |
| `criteria` | 1 h | Household criteria ([CUSTOMIZE.md](CUSTOMIZE.md)): reads `criteria_dir`, runs the analyzers without a model, then the model calls within the budget of `[advanced.criteria]` (`per_run_cap`, `photo_per_run_cap`, `calls_per_day`); the model part does nothing while `[enrich] enabled = false`. |

Docker: the `scheduler` service (variable `AFFUT_SCHEDULE`). systemd: the timers `affut-*.timer`. A tighter collection
pace multiplies requests to the sites: stay sober ([SOURCES.md](SOURCES.md)).

## 8. Update and backup

To back up: `var/dashboard.db` (members, settings, scores, statuses: **cannot be rebuilt**), `affut.toml`, the
secrets file, `criteria_dir` and `criteria-wishlist.md` (your criteria and the list of requests: they exist nowhere
else), `var/captures/`. `var/appart.db` and the region data can be rebuilt (the cache of model answers it holds only
costs calls again).

Consistent copy of a SQLite database in service, with the SQLite backup API of Python (no `sqlite3` command needed),
as the user that owns the database; the copy is created with mode 0600:

```sh
umask 077
python3 -c 'import sqlite3, sys, os; src, dst = sys.argv[1:]; assert os.path.isfile(src), src; s = sqlite3.connect(src); d = sqlite3.connect(dst); s.backup(d); d.close(); s.close()' \
  /var/lib/affut/var/dashboard.db /backups/dashboard-$(date +%F).db
```

With the `sqlite3` command-line tool installed, `sqlite3 <database> ".backup '<copy>'"` does the same.

Update: `git pull`, then `docker compose -f deploy/compose.yaml up -d --build`, or without Docker `uv sync` of both
projects and `systemctl restart affut-web.service`. Database migrations are additive and run at start-up. Your
`criteria_dir` is outside the code: an update never touches it; run `criteria check` after an update.

## 9. Troubleshooting

| Symptom | Lead |
|---|---|
| Where am I? | `appart setup status`: one line per step, with what is missing. |
| The server does not start | `appart config check`: each error gives the path of the faulty key. |
| "redirect_uri mismatch" at the provider | The declared return URL must be exactly `<public_url>auth/callback/<key>` ([SSO.md](SSO.md)). |
| Sign-in refused, page 403 « pas invité » | No account is created without an invitation: go through the bootstrap or invitation link. |
| Changing requests refused (`bad_origin`) | `public_url` does not match the browser address (scheme, name, port, prefix). |
| The tasks get 401 | The service token differs between the web and the commands: same `AFFUT_SERVICE_TOKEN`, or same `var_dir`. |
| Empty map, no travel time | Region data missing: [REGION.md](REGION.md). |
| No mail alert collected | `appart mail check`: connection, folders, alerts recognised per site. |
| A criterion of `criteria_dir` is not shown | `appart criteria check <slug>`: schema, module, permissions (a file writable by the group is refused). |
