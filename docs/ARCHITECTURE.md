# Affût: architecture

This document describes the self-hosted version of Affût as it is built. It names the files where each part lives, so
that a reader can check any statement against the code. How to install it is in [INSTALL.md](INSTALL.md), how to
configure it in [CONFIGURATION.md](CONFIGURATION.md), how to fit the criteria to a household in
[CUSTOMIZE.md](CUSTOMIZE.md). The tables of `appart.db` are described column by column in
[app/SCHEMA.md](../app/SCHEMA.md).

## 1. Overview

### 1.1 Components

One installation serves **one household** of one or more members. It is made of three programs and two SQLite
databases.

| Part | Role | State |
|---|---|---|
| `app/` (package `appart`) | Collection, duplicate detection, features, enrichment, criteria evaluation, jobs. Run by a scheduler or by systemd timers, never by the web process. | `var/appart.db`: listings and computed data. It can be rebuilt. |
| `web/` (package `dash`) | One FastAPI process and a framework-free JavaScript page. It authenticates, serves the listings and stores everything people type. | `var/dashboard.db`: members, sessions, household settings, formulas, statuses, notes, captures. It cannot be rebuilt. |
| `extension/` | Chrome MV3 extension: sends the server copies of the listing pages a member opens. | `chrome.storage.local`: server URL, API token. |

The text shown by the page and the extension is in French and in English (§1.4). Everything else (code, logs,
command output, these documents) is in English.

### 1.2 Principles

- **Two levels of configuration**: the *deployment* (paths, public URL, sign-in providers, sources, model) in
  `affut.toml` and the environment; the *household* (destinations, zone, budget, criteria) in `dashboard.db`, edited
  in the settings page (section 5).
- **Identity comes from the server**: a session or an API token names a member; no route reads the author of a write
  from the request body.
- **The web process runs no heavy work**: it writes a row in `jobs`, and `python -m appart jobs` runs it (section 6.3).
- **The score is computed in the page**, one formula per member, never averaged (section 9).
- **Migrations are additive**; a one-time data move is guarded by a flag in `meta` (section 2.4).

### 1.3 Glossary

| Term | Meaning |
|---|---|
| Household | The people who look for a home together. One per installation. |
| Member, role | A person of the household (section 2.3); role `owner`, `member` or `viewer` (read only). |
| Actor | What makes a request: a member (session or token), the service (scheduled commands), the legacy basic access, or the demo visitor. |
| Destination | A place the household travels to often, with a mode of transport (section 6.1). |
| Primary destination | For one mode, the first destination in display order, preferring roles other than `info`. |
| Criterion | A part of the score or a cut, declared in the registry or by the household (section 8). |
| Region preset | Files that describe an area: departments, OSM extract, GTFS feeds, hubs (`regions/<id>/region.toml`). |
| Pack | Optional data and rules of one country (`packs/<id>/`). Shipped: `fr` (energy label, rent caps, employer housing). |
| Seed | The `[household]` section of `affut.toml`, copied into the database at the first start, ignored after. |

### 1.4 Languages (i18n)

The page, the login pages, the server's own texts and the extension speak French and English.

- **Catalogues.** One file per area and language: `web/static/i18n/{fr,en}/<area>.js` (the area is the module's base name:
  `cards.js` holds the `cards.*` keys), each a flat `{ 'key': 'text' }`; `fr.js` and `en.js` only gather them. A key is
  a stable English identifier, never the French text; a count is `{ one, other }` (Intl.PluralRules).
- **`web/static/js/i18n.js`.** `t(key, params)` for texts, `money`, `num`, `pct`, `date`, `list` for formats (`€1,250` and
  `26 November 2026` in English, `1 250 €` and `26 novembre 2026` in French), `applyStatic` for the HTML (`data-i18n`).
  French is always loaded and is the fallback of a key missing in English (a console warning `i18n: missing ...`); English is
  loaded only when it is the language of the page. Text goes into the DOM with `textContent` only.
- **Which language.** `web/dash/lang.py`, first match wins: the signed-in member's choice (`members.language`, set by the
  `#acct-lang` switch of the account menu with `PATCH api/household/members/{id}`), the cookie `affut_lang` (set by the
  language buttons of the login pages), the browser's `Accept-Language` (by decreasing quality), `[server] default_language`
  of `affut.toml` (default `fr`). The server writes the result in `<html lang>` of the page and of the login pages; the
  page reads it there. Changing the language reloads the page.
- **Server texts** (advice, registry labels, validation messages, notes of the area figures...) follow the language of
  the request. They are written as `appart.texts.Bi` (a `str` that IS the French text and carries `.en`, so the command
  line, the logs and the database keep French); `web/dash/langjson.py` (the app's JSON response class, a middleware and
  the HTTPException handler) swaps every `Bi` of a response for the request's language, and leaves a French response
  untouched. Elsewhere `lang.pick` chooses among `{fr, en}` texts. Codes and machine-readable values are never
  translated; a French text stored in the database without a code next to it stays French.
- **Extension.** `extension/_locales/{fr,en}/messages.json` and `chrome.i18n`: it follows the browser's language, not the
  household's (it has no member session in the page).
- **Never translated:** what the listings say (titles, descriptions, towns, addresses, quoted evidence), what the household
  wrote (names, criteria it created, notes, destinations), the brand "Affût", the language names ("Français", "English"),
  and the terms of the French market the English texts keep and explain in the glossary (DPE, LLI, Pinel, VEFA, viager).
- **Tests.** `web/tests/i18n.test.js` (a key used exists in both languages with the same `{placeholders}`, every key is
  used), `web/tests/i18n_lint.test.js` (no hard-coded French in the scripts and pages, helper `i18n_scan.mjs`),
  the extension's own i18n test, and the browser check `web/tests/browser_check_i18n.py` (English walk of every view with
  no French left, `<html lang>`, the switch and its storage per member, formats, glossary hovers, phone width).

## 2. Data model

### 2.1 `dashboard.db`

Owned by `web/`. The original tables are created in `web/dash/userdb.py`, the account and household tables in
`web/dash/schema.py`, the capture tables in `web/dash/capture.py`, the answer notes in `web/dash/notes.py`.

| Table | Content |
|---|---|
| `members` | `id`, `display_name`, `role` (`owner`, `member`, `viewer`), `color` (0 to 7), `email`, `disabled_at`. |
| `identities` | Primary key (`provider`, `subject`); `issuer`, `member_id`, `email`, `email_verified`, `last_login_at`. |
| `invitations` | `token_hash` (unique), `role`, optional `email`, `member_id` (a member to claim), `created_by`, `expires_at`, `used_at`, `used_by`, `revoked_at`. |
| `sessions` | `id_hash` (primary key), `public_id`, `member_id`, `provider`, `last_seen_at`, `expires_at`, `user_agent`. |
| `api_tokens` | `token_hash`, `prefix` (first 12 characters), `member_id`, `label`, `scopes`, `last_used_at`, `expires_at`, `revoked_at`. |
| `household_settings` | One row (`id = 1`): `data` (JSON, section 5.3), `revision`, `updated_at`, `updated_by`. |
| `destinations` | Section 6.1. |
| `jobs` | `kind`, `payload`, `dedup_key`, `state`, `requested_by`, times and error. A unique index on `dedup_key` among pending rows. |
| `custom_criteria` | Criteria created in the page (section 8.3). |
| `local_criteria` | Copies of the criteria written on the server, made by `critlocal.sync` (section 8.4). |
| `formulas` | One formula per member: `settings`, `base`, `state`. |
| `listing_state`, `status_history` | Status of a listing and its history, with the member and the origin of each change. |
| `notes`, `answer_notes`, `answers`, `duels`, `contact_ratings` | What members write: notes per listing, answers to the Questions page, duel choices and their reasons, contact ratings. |
| `short_codes` | Short codes of the `a/{code}` links. |
| `captures`, `capture_walks`, `capture_gone`, `capture_walk_start` | Browser captures and autopilot walks, with `member_id` and `token_id`. |
| `capture_consents` | The autopilot consent of each member per site, with the text version they accepted (section 11). |
| `assistant_messages`, `assistant_workers` | The conversation with the assistant and the agent sessions that answer it (section 14); created by `app/appart/assistant.py`. |
| `profiles`, `favourites`, `settings`, `meta` | `profiles` is frozen (former two-profile model); `meta` holds the migration flags. |

`userdb.member_ids()` returns the active member ids; the other tables keep a `profile` column that holds a member id.

### 2.2 `appart.db`

Owned by `app/` (`app/appart/db.py`), read by `web/` through `web/dash/adapter.py` and `app/appart/readlayer.py`.
Column by column: [app/SCHEMA.md](../app/SCHEMA.md).

| Tables | Content |
|---|---|
| `listings`, `listing_history`, `runs`, `scope_skips` | One row per publication (key `source:source_id`) and its history. |
| `features`, `enrichments` | Computed features (section 7.5) and the model's sheet (section 7.6). |
| `features_dest`, `journey_cache2` | Travel times per destination (section 6.2). |
| `photo_hashes`, `dup_groups`, `listing_dups`, `dup_candidates`, `dup_decisions`, `photo_gallery`, `photo_crop_pairs`, `photo_kind_ai`, `programmes` | Duplicates and merged galleries (section 7.4). |
| `mail_messages`, `capture_log`, `listing_searches`, `walk_log`, `gone_log`, `recheck_queue`, `origin_fetches` | Bookkeeping of the sources. |
| `ad_kinds`, `employer_schemes`, `sale_kinds` | Classifications of a listing. |
| `criteria_evals`, `analyzer_answers`, `analyzer_calls` | Household criteria results and model-call counters (section 8.8). |
| `meta` | `schema_version` and the one-time flags. |

### 2.3 Identifiers

| Object | Format |
|---|---|
| Listing | `source:source_id`, for example `bienici:ag-123`. |
| Member | `p1`, `p2` (former profiles) or `m_` and 10 characters of `a-hjkmnp-z2-9` (no 0, o, 1, i, l). Reserved: `claude`, `service`, `cli`, `bootstrap`, `seed`, `migration`, `unknown`. |
| Destination | `d_` and 8 characters (random, or a hash of position and label for a seed). The former ids `drive` and `paris` come from the migration. |
| Household criterion | `x_` and a slug, 32 characters at most. |
| Secrets | Invitation `afi_`, API token `afm_`, service token `afs_`, each followed by 43 characters; public ids `inv_` and `tok_` and 8 characters. |

### 2.4 Additive migrations and one-time flags

Schema changes are additive (`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN`): a column is never dropped
or renamed. A one-time data move writes a flag in `meta` once it has run, and is skipped when the flag is present.

| Flag | Database | What it does |
|---|---|---|
| `profiles_v1`, `status_history_v1` | dashboard | Create the profiles `p1` and `p2` in an old database; back-fill the status history. |
| `backup_v1` | dashboard | Copies `dashboard.db` with the SQLite backup API to `<backup_dir>/dashboard-YYYYMMDD-HHMMSS.db` (mode 0600) before the account migration. With no user data it records `empty` and copies nothing. A failed copy raises `MigrationError` and stops the following steps. |
| `members_v1` | dashboard | Creates a member for each former profile, role `member`. |
| `household_v1` | dashboard | Writes the seed (settings, destinations, page criteria) when `household_settings` is empty. |
| `capture_members_v1` | dashboard | Runs at server start (`capture.startup` first adds the capture tables and their `member_id` columns, empty when nothing was ever captured). Fills only `member_id IS NULL`: `captures.member_id` from `captures.profile` when it is a member; `capture_walks`, `capture_gone`, `capture_walk_start` from their `login` through `[auth.legacy_basic.logins]` (login to member id), read even with `enabled = false` (data, not access). An unmapped login, a login mapped to an unknown member or a profile that is not a member is never guessed: row left NULL, warning with the login and the count. After the flag, each start fills the NULL rows of a login mapped since. |
| `features_dest_v1` | appart | Copies the former per-listing travel features into `features_dest` under the ids `drive` and `paris`. |
| `journey_cache_v2` | appart | Copies the former `journey_cache` into `journey_cache2` under `paris`. |
| `analyzer_answers_v1` | appart | Copies the model answers of `criteria_evals` into `analyzer_answers`. |
| `legacy_fields_v1` | appart | Before the current code rewrites `features.data.home` without them, copies the values the former version computed and the current one no longer produces (`home.surface_eff`, `home.layout.office_room`, `home.outdoor.cat_safe`) into `legacy_fields(listing_id, data, computed_at)` as `{"surface_eff", "office_room", "cat_safe"}` (keys holding a value only). Runs at the server's start-up (`web/dash/app.py`, `migrate_main_db`, through `db.migrate_existing`, which never creates the database) and at any command that opens `appart.db`. Frozen legacy data: a one-time copy, at migration time, of what the former version last stored; never refreshed, absent for listings collected later, possibly stale for a listing changed shortly before the former version stopped. A local criterion reads them as `listing.legacy` (§8) and should compute from the listing's current facts, using them only as a fallback; `setup status` says when the copy is still to do, then counts them. |

`python -m appart migrate-config --from <config.toml> [--out <affut.toml>] [--base <dir>]` turns a former
`app/config.toml` into an `affut.toml` with a `[household]` seed. Relative paths resolve against the directory of the
source file (`--base` names the former `app/` directory when the file is a copy placed elsewhere), never the current
directory. `[server] host` and `port` come from the former `[dashboard] url`; `internal_url` is derived from them
unless the former URL was not local. A retired section (`[surface_eff]`) is explained in the notes, never dropped
silently. The migration is tested in `web/tests/test_migration.py` and `app/tests/test_deploy.py`.

`python -m appart migrate-formulas [--apply] [--json] [--db <dashboard.db>] [--criteria-dir <dir>]`
(`app/appart/migformulas.py`) reads every member formula (`formulas.settings` and `base`) and the shared one
(`settings` key `scoring`) saved by the former page (version 5 or older) and lists each weight, cut, like or scale
bound to a retired built-in criterion: the lines `layout`, `summer`, `aesthetic`, the effective surface (the `surface`
line now reads the stated surface), `outdoor.cat_safe`, the cuts `office`, `wc`, `sofa`, the like `tiles`. A local
criterion that declares `[takes_over] line`, `cut` or `like` (§8) receives the member's value (weight, cut, points;
for `surface` also the member's curve), unless the member already set one; a key declared by two criteria is refused.
Anything else is listed as dropped with the example under `examples/criteria/` to start from. Dry run by default;
`--apply` first copies `dashboard.db` to `<backup_dir>/dashboard-YYYYMMDD-HHMMSS-formulas.db` (0600), writes each row
only if it has not changed since it was read, and is idempotent. The former keys stay in the stored formula (the page
ignores them). Steps: [MIGRATING.md](MIGRATING.md).

## 3. Authentication

Code: `web/dash/auth.py` (sessions, actors, policies, middleware), `web/dash/oidc.py` (providers), `web/dash/app.py`.
Libraries: `joserfc` and `httpx`. Provider set-up is in [SSO.md](SSO.md).

### 3.1 Sign-in with an SSO provider

| Route | Role |
|---|---|
| `GET auth/login`, `GET auth/providers` | The sign-in page; the configured providers and `bootstrap_pending`. |
| `GET auth/login/{provider}` | Redirects to the provider with `state`, `nonce` and a PKCE S256 challenge, kept in a signed transient cookie. |
| `GET` and `POST auth/callback/{provider}` | Checks `state`, exchanges the code, checks the `id_token`, opens a session. `POST` serves providers that answer with `form_post`. |
| `POST auth/logout` | Ends the session; `?all=1` ends every session of the member. |
| `GET auth/invite`, `GET auth/bootstrap`, `POST auth/invite/accept` | The page that accepts an invitation (secret in the URL fragment), then consumes it and sends to the provider. |
| `GET healthz` | Liveness, public. |

Presets in `app/appart/deploy.py`: `google`, `microsoft` (tenant `common` by default), `apple` (`form_post`, key
signed by the server), `gitlab` (`base_url`), `github` (OAuth2, not OIDC), and `oidc` (any issuer). Secrets come from
`AFFUT_AUTH_<KEY>_CLIENT_SECRET` and `AFFUT_AUTH_<KEY>_PRIVATE_KEY`, or `private_key_file`. The callback URL is
`<public_url>auth/callback/<key>`.

`oidc.py` checks the `id_token` (asymmetric algorithms only, `iss`, `aud`, `exp`, `nonce`) and bounds every request to
the provider (section 12.1, threat 7). An identity is found by (provider, `sub`) with an equal issuer, never by
e-mail. An e-mail counts as verified only when the provider says so explicitly (rules per provider in `oidc.py`). With
no provider configured, the page and the auth routes serve a set-up page with status 503.

### 3.2 Bootstrap and demo mode

When no active owner has an identity and no bootstrap invitation is pending, the start creates an owner invitation
(valid 24 hours, `bootstrap_ttl_hours`) and logs its URL `<public_url>auth/bootstrap#t=afi_...` once. `python -m
dash.auth bootstrap-token` revokes it and prints a new one. A member without an identity can be claimed this way.

Demo mode (`AFFUT_AUTH_MODE=none` or `[auth] mode = "none"`) is accepted only when both `public_url` and
`server.host` are local: every visitor acts as the first owner.

### 3.3 Sessions and cookies

- Session cookie `affut_session` (`__Secure-affut_session` under https), value `v1.<sid>.<mac>`: 32 random bytes and
  an HMAC-SHA256 with the secret key; only the hash of `sid` is stored. Path = the URL prefix, `HttpOnly`, `Secure`
  under https, `SameSite=Lax`. Lifetime `session_days` (30, absolute) and `session_idle_days` (14); `last_seen_at` is
  rewritten at most every 300 s; the role is read from the database on every request.
- Transient cookie `affut_oidc`, signed the same way, 600 s, path `<prefix>auth/`.
- Secret key: `AFFUT_SECRET_KEY` (32 bytes at least), else `<var>/secret.key` (mode 0600). A missing, short or
  corrupt key stops the start with `ConfigError`.

### 3.4 Actors and route policies

The `Actor` is resolved in this order: a `Bearer` header (service token, then member token; a bad one answers 401),
the session cookie, the legacy basic access, demo mode. Every route declares a policy in `auth.POLICY`; the app-wide
dependency `auth.enforce` refuses with 403 a route that has none (`test_every_route_has_policy`).

| Policy | Who passes |
|---|---|
| `public` | Anyone (`healthz`, `auth/*`). |
| `viewer` | A session of any role. |
| `member`, `author` | A session of role `member` or above; `author` also checks that the profile in the path is the actor's or that the actor is an owner. |
| `self` | The actor's own resources, by session. |
| `owner` | A session of an owner. |
| `capture`, `capture-read` | A member token with scope `capture`, a member session, or the legacy access (capture routes). |
| `service` | The service token. |
| `viewer+token`, `viewer+service` | A session, plus a member token or the service token. |
| `viewer-page` | `GET a/{code}`: without a session, a redirect to `auth/login?next=a/<code>`. |

Static files are a mount outside `POLICY`.

### 3.5 URL prefix, public URL and client address

The app can live under a prefix (`/` or `/appart/`); absolute URLs come from `[server] public_url`, redirects are
relative. `safe_next` accepts a relative `next` of 512 characters at most, with no leading `/` or `\`, no `://`, no
control character, that resolves under `public_url`; otherwise `./`. `client_addr` reads `X-Forwarded-For` only from a
peer in `[server] trusted_proxies` (default `127.0.0.1`), walking the hops from the right; uvicorn runs with
`--no-proxy-headers`.

### 3.6 Origin check of writes, rate limits, headers

The ASGI middleware `auth.Guard` does three things.

- **Origin check** on every non-`GET` request: `Sec-Fetch-Site` must be `same-origin` when present; `Origin` must equal
  the public origin; without `Origin`, `Referer` must have that origin and a path under the prefix. Exempt: `POST
  auth/callback/*`, any `Bearer` request, a legacy request with no `Origin` or a `chrome-extension://` one.
- **Rate limits** in memory, per client address: `auth/*` 20 per minute, `auth/invite/accept` 10 per minute, failed
  `Bearer` 20 per minute; 429 with `Retry-After: 60`. The nginx and Caddy examples in `deploy/` add their own limits.
- **Headers**: a `Content-Security-Policy` on every HTML answer (`default-src 'self'`, scripts from `'self'`, cdnjs
  and per-page hashes, `frame-ancestors 'none'`); `nosniff` everywhere; `no-referrer` and `no-store` on `auth/*`.

### 3.7 API tokens, service token, legacy basic access

- **Member token** `afm_...`: scope `capture` only, stored as a sha256 hash with its first 12 characters, shown once,
  at most 20 active per member. Refused for a disabled member or one below the `member` role.
- **Service token** `afs_...`: `AFFUT_SERVICE_TOKEN`, else `<var>/service.token` (mode 0600), compared in constant
  time. The commands of `app/` (duel reasons, answer notes) call the dashboard at `deploy.internal_url` with it.
- **Legacy basic access** for an extension older than 0.6.0, off by default. It needs `[auth.legacy_basic] enabled`, a
  header `X-Affut-Legacy-Secret` equal to `AFFUT_LEGACY_PROXY_SECRET`, a path under `api/capture`, and a `Basic` header.
  The member is mapped from the login in `[auth.legacy_basic.logins]`. The last use is kept in `meta`; a warning is
  logged at start. The proxy examples strip that header from client requests. With `enabled = false` the map grants
  nothing but still attributes the rows recorded under a login (`capture_members_v1`, §2.4).

## 4. Household and members API

Code: `web/dash/members_api.py`, `web/dash/settings_api.py`, `web/dash/criteria_api.py`.

### 4.1 `api/me` and `api/household`

- `GET api/me` (`viewer+token`): the member (id, name, role, colour), `via`, provider, e-mail and capabilities
  (`write`, `score`, `settings`, `invite`). With a token, every capability is false.
- `GET api/household` (`viewer`): name, members, destinations, resolved criteria, default weights, display
  thresholds, map, kind of search, finance, sources (each with `supported` and `sale_unvalidated`), `setup.missing`.
  The `ETag` is the household revision.

### 4.2 Members, invitations and tokens

| Route | Policy and rules |
|---|---|
| `GET api/household/members` | `viewer+token`; a token sees only id, name, colour, active. |
| `PATCH api/household/members/{id}` | Session only. A member changes their own name and colour; role and `disabled` need an owner. The last active owner can neither lose the role nor be disabled (409 `last_owner`). Disabling deletes the member's sessions and revokes their tokens in the same transaction. There is no delete. |
| `GET`, `POST`, `DELETE api/household/invitations[/{id}]` | Owner. Role `member` or `viewer`; 1 to 720 hours (default 72); optional e-mail restriction (a verified, equal address at sign-in) and member to claim. Accepting consumes it atomically: an `UPDATE` that must change exactly one row. |
| `GET`, `POST`, `DELETE api/me/tokens[/{id}]` | The member's own tokens, session only; more than 20 active answers 409 `too_many_tokens`. |
| `GET`, `DELETE api/household/tokens[/{id}]` | Owner: every member's tokens. |

### 4.3 Settings, destinations, jobs and status

All owner only, in `settings_api.py`.

| Route | Role |
|---|---|
| `GET`, `PUT api/household/settings` | Read or replace `household_settings.data` (section 5.3). |
| `POST`, `PUT`, `DELETE api/household/destinations[/{id}]` | Add (201), change, archive a destination. At most 6. The destination that anchors the zone cannot be archived (409 `zone_anchor`). |
| `GET api/household/jobs` | The 50 latest jobs. |
| `GET api/household/status` | The set-up status shown in the page. |
| `GET api/household/places?q=` | Offline search in the region's communes and stations, 12 results at most. |

Every write needs `If-Match` with the current revision: missing gives 428 `if_match_required`, stale gives 409
`{"detail": "stale", "revision": N}`, an invalid body 422 with `errors: [{path, message}]`. One revision counts every
household write. A change of zone enqueues `scope-build`; a moved destination enqueues its jobs (section 6.3).

### 4.4 What the extension consumes

`GET api/capture/status` returns `ok`, `service: "affut"`, `api: 2`, the member (id, name, colour), `login`,
`max_bytes` (3 MiB), `sites`, the served capture configuration, capture and photo counts, autopilot state and the
to-do count. The member of a capture comes from the actor, never from the body. The other routes are in section 11.

## 5. Configuration

Code: `app/appart/deploy.py` (deployment), `app/appart/config.py` (merged configuration), `app/appart/household.py`
(household). Key by key reference: [CONFIGURATION.md](CONFIGURATION.md).

### 5.1 Layers and precedence

`load_config()` merges, each layer deep-merged over the previous one:

1. `app/appart/defaults.toml`: every algorithm setting with its default.
2. The region: `regions/<id>/region.toml`, or `[region.custom]` in `affut.toml`.
3. Each enabled pack: `packs/<id>/pack.toml` (`[region] packs`, default `["fr"]`).
4. `affut.toml` and the environment, mapped onto the sections the code reads (paths, sources, captures, enrichment,
   routing, mail).
5. The household, read from `dashboard.db`: scope thresholds, kind of search, zone anchor, travel targets.
6. `[advanced.<section>]` of `affut.toml`, applied last: it overrides any value above, including those derived from the
   household. It may name the sections of `defaults.toml` and of the packs; any other section is an error.

A former `app/config.toml`, when found instead of an `affut.toml`, is read as it is, without layers, with a warning
pointing to `migrate-config`.

### 5.2 `affut.toml` and the environment

The file is found at `--config`, `$AFFUT_CONFIG`, `./affut.toml`, then `/etc/affut/affut.toml`. It is validated
against `app/appart/schema/affut.schema.json` (with `jsonschema` when installed, else a built-in subset), then by
cross-key rules: https outside localhost, an issuer for `oidc`, `team_id` and `key_id` for Apple, `tenant` only for
Microsoft, a model for the `api` and `openai` backends, known packs and preset, `[sources.mail]` when mail is on, and
the seed. At least one provider is required, except in demo mode.

Environment variables (`AFFUT_DB`, `AFFUT_DATA_DIR`, `AFFUT_CRITERIA_DIR` and the other path variables) win over the
file for paths. Secrets come only from the environment or from 0600 files: the secret key, service token, legacy proxy
secret, IMAP login, provider secrets, the model key named by `[enrich] api_key_env`; the Jinka source reads its
`token_file`. List: [CONFIGURATION.md](CONFIGURATION.md).

`python -m appart config check` prints `ok: <path>` or the error (exit 1); `config show` prints the resolved
configuration as JSON, with secrets reduced to set or absent.

### 5.3 Household settings

`household_settings.data`, validated by `app/appart/schema/household.schema.json`:

| Key | Content |
|---|---|
| `name` | The household's name. |
| `search` | `kind` (`rent` or `buy`), `zone`, `exclude_departments`, `furnished`, `shared`. A zone is null, `isochrone` (`destination`, `minutes` 5 to 180), `departments`, `communes` or `radius` (`lat`, `lon`, `km` up to 200). |
| `budget` | `rent_max`, `surface_min`, `rooms_min`, `ppm_min`, `price_max`. |
| `margins` | `collect` and `enrich` (added to the budget for that use, including `max_minutes`), `estimate_min`. |
| `finance` | For a purchase: `down_payment`, `rate_pct`, `years`, `insurance_pct`, `notary_pct`, `notary_pct_new` (section 10.2). |
| `criteria` | `enabled`: the optional registry criteria switched on. |
| `default_weights` | Weight per weight key, used for a new formula. |
| `map` | `center`, `zoom`, `emphasis_lines`; null keys fall back to the region. `emphasis_lines` also names the station slots of the features (§7.5). |
| `prompt_context` | Free text given to the model about the household's search. |
| `capture` | `autopilot_sites`: the sites where the owner allows the autopilot. |
| `setup` | `done`, `done_at`. |
| `assistant` | `enabled`: true or false turns the conversation with the assistant on or off (section 14); null follows `[assistant] enabled` of `affut.toml`. |

`household.load()` reads the row over `default_settings()`. Until the row exists, it uses the seed of `affut.toml`,
else the defaults. The web process writes the seed into the database only when the table is empty (`household_v1`),
so the seed is ignored after the first start.

`household.thresholds(usage)` returns, for `collect`, `enrich` or `display`, the budget plus the margins of that usage
(display has none); a null key cuts nothing; in a purchase `price_max` replaces the rent keys (`deal.usage_keys`).
`setup.missing` lists `budget` when no limit is set and `finance` when a purchase has no rate.

### 5.4 Command line

- `python -m appart household show|set <path> <JSON>|destination add|destination archive <id>`: the household from a
  shell, written as `cli`; it refuses to run before the web process has created and migrated `dashboard.db`.
- `python -m appart setup status [--json] [--online]`: seven steps (public URL, sign-in, alert mailbox, search,
  criteria, region, start), each `done`, `missing` or `to do`; `--online` also checks the mailbox and `healthz`.
- `python -m appart assistant wait|say|reply|done|status|history|serve`: the agent's side of the conversation
  (section 14).

## 6. Destinations, travel times and jobs

### 6.1 Destinations

Table `destinations`: `id`, `label`, `lat`, `lon`, `address`, `mode` (`drive`, `transit`, `bike`), `members` (who
travels there), `max_minutes`, `role` (`score`: a line of the score; `cut`: a cut only; `info`: shown only),
`transit_stops` (else the rail stops within 400 m), `position`, `geo_rev`, `archived_at`. At most six; archiving keeps
the row. `geo_rev` increases when `lat`, `lon`, `mode` or `transit_stops` change. Each destination is also a registry
entry in the group *Trajets*, with a weight key only when its role is `score`.

### 6.2 Per-destination features

`features_dest` holds one row per (listing, destination) with the `geo_rev` and mode it was computed for; a row whose
`geo_rev` is lower than the destination's, or whose mode differs, is served with `stale: true` until it is recomputed.
`journey_cache2` keeps transit journeys per (destination, location) under the version
`<timetable>|<parameters hash>|<geo_rev>`. The page receives `l.dest[<id>]`: for drive or bike
`{mode, mid, lo, hi, estimate: true}` (a range, since the listing's position is blurred), for transit
`{mode, door, complete}` with the journeys in the detail view, or null.

Older data kept one workplace and one transit target in `features.data` (`workplace`, `door_to_door`). They are still
written for the primary destination of each mode and read as a fallback under the ids `drive` and `paris` (page aliases
`l.drive`, `l.paris`). A hub model (access to the region's weighted hubs) is still computed for every listing.

### 6.3 Jobs, invalidation and schedule

`app/appart/jobs.py`. Kinds:

| Kind | Enqueued by | Work |
|---|---|---|
| `transit-profile` | A new or moved transit destination | `journeys.build(cfg, destination=id)`: the transit profile of that destination. |
| `dest-features` | A new or moved destination, a mode change | Purges its cache rows, then `compute_dest`, active listings first, in batches of 200. |
| `scope-build` | A change of zone or excluded departments | `region.build(cfg, ["scope"])`. |
| `criteria-eval` | A new or changed household criterion | `customcrit.handle_job`: evaluates that criterion. |
| `criteria-test` | A trial asked in the page | Answers a sample of listings for a criterion version. |

The region pipeline is not a job (it downloads data): a new timetable is fetched by hand with `region build --step
gtfs --step stations --step transit`, then `journeys` (§6.4, [REGION.md](REGION.md) §4). `setup status` and the
status API of the Réglages page (`region.timetable.days_left`, `advice`) say when the GTFS calendar ends within 14
days or is over.

`python -m appart jobs [--once] [--list]` syncs the local criteria folders, then runs pending jobs, unless a
collection holds the run lock. A job running for more than an hour goes back to pending. `collect` runs the pending
travel and scope jobs first. The container's `deploy/scheduler.py` runs `AFFUT_SCHEDULE`, default `jobs=5m collect=3h enrich=1h duel-reasons=6h
answer-notes=6h criteria=1h`, one command at a time; `deploy/systemd/` has one timer per command.

### 6.4 Region pipeline

`python -m appart region build [--step ...]` and `region check` (`app/appart/region.py`). Steps, always in this
order, stopping at the first failure: `osm` (download the extract), `graph` (Valhalla tiles), `gtfs`, `stations`,
`lines`, `context` (pack `fr` only), `scope` (an isochrone around the zone anchor, then the list of communes; a transit
anchor is refused), `transit` (`journeys.build_all`). A region file declares `id`, `label`, `country`, `departments`,
`[[gtfs]]` and optionally `timezone`, `packs`, `osm`, `journeys`, `map`, `hubs`, `features`, `sources`,
`routing.rush_file`. Shipped: `regions/idf`. Writing a new one: [REGION.md](REGION.md).

### 6.5 Routing and travel times

- **Drive and bike**: a local Valhalla through the `pyvalhalla` wheel, run as a subprocess (`routing/drive.py`). Rush
  hour applies per road class factors from `routing/rush.toml`, which an installation can replace
  (`[advanced.routing] rush_file`). When routing is off or fails, a straight-line estimate times a detour factor is
  used. Every drive or bike time is flagged as an estimate.
- **Transit**: offline. A profile Connection Scan over the region's GTFS (`features/gtfsroute.py`), all-to-one towards
  the destination's stops, with walk or bike access over the local graph. Files: `transit/timetable.npz` and
  `transit/profiles/<destination>.npz`. Modes `walk_only`, `walk_no_bus`, `bike`; windows at peak and off-peak hours.
- **Neighbourhood** sub-scores (shops, safety) use straight-line distances.

## 7. Collection and listing features

### 7.1 Sources and the collection run

`app/appart/sources/`: `bienici` (public JSON API; the search answer holds every field), `inli` and `cdchabitat`
(landlord pages, rent only), `jinka` (the account's own API, GET only, token from `token_file`). Details and the rules
for each site: [SOURCES.md](SOURCES.md).

`python -m appart collect` takes a run lock, runs the pending jobs, then each source of `[collect] sources`, the
alert mailbox, the browser captures, duplicate grouping and the cross-site re-check; one failing step does not stop
the others. In a purchase search, a source that cannot read sales is skipped.

A new listing is checked against the scope rules (`sources/base.py`: the other kind, a furnished flat in rent, price,
rooms, surface, commune, with the collect thresholds; an unknown value never cuts) and the routed drive limit before its
detail page is fetched. Known listings stay tracked. A listing is marked removed only after a complete search. Caps:
`max_detail_pages_per_run` (60), `max_removal_checks_per_run` (40).

### 7.2 Browser captures

The dashboard stores each capture as a JSON file `<captures>/<site>/<date>/<id>.json` (directory 0700, file 0600) and a
row in `captures`; photos go under `photos/<site>/<external_id>/`. `captures.run` (part of `collect`) reads them
without any network call, parses them (`capture_parsers.py`: leboncoin, seloger, pap), applies the scope rules and
upserts the listings with the site as source. A listing is marked absent only after a complete autopilot walk, or when
its page was found gone. The photo hosts of these sites are never requested by the server.

### 7.3 Alert e-mails

`app/appart/mail.py` reads alert e-mails of leboncoin, seloger and pap, read-only by construction: only `LOGIN`,
`EXAMINE`, `UID SEARCH`, `UID FETCH (BODY.PEEK[])` and `LOGOUT`, over TLS with the host name checked, with
`AFFUT_IMAP_USER` and `AFFUT_IMAP_PASSWORD`. A link is followed only on the sender's domain; a message that fails DKIM,
SPF or DMARC for the configured `authserv_id` is refused; listings seen only by mail are never marked removed.
`python -m appart mail check` prints folders, counts and the kinds of the last 30 messages, and writes nothing.

### 7.4 Duplicates

The same flat published several times stays several rows. `dedup.regroup` links them in `dup_groups`, `listing_dups`
and `features.dup_group`, on these grounds: a recorded decision, the same origin or reference, matching photos (64-bit
dHash, Hamming distance up to 6, two photos), contained photos, close descriptions, matching facts (surface within
1.5 m² or 2 %), a placeholder, a programme. The price is never a condition, and a sale and a rental never share a
group. Doubtful pairs go to `dup_candidates` for an owner to decide (`dup_decisions`). The primary publication is the
cheapest one still online. The galleries are merged at read time; a model is asked the photo kind only in the
uncertain band. Thresholds: `[dedup]` of `defaults.toml`.

### 7.5 Features

`features/compute.py` computes for each touched listing: home facts and energy cost (`home.py`), text rules
(`textrules.py`), the kind of ad (`adkind.py`: offer, wanted, suspect), employer housing (`employer.py`), the programme
(`programme.py`), neighbourhood context (`context.py`), the nearest station of each emphasised line (`stations.py`: one slot per `map.emphasis_lines` entry, plus the best other heavy rail line), the sale kind
(`buyrules.py`), and the travel times (section 6). Each module carries a version, and a change of version recomputes.

### 7.6 Enrichment by a model

`python -m appart enrich` (never run by `collect`; off by default: `[enrich] enabled = false`) asks a model for a sheet
per listing: fields, home facts, red flags, a summary, questions for the visit, photo notes; at most `per_run_cap`
(20) per run. Model calls go through `app/appart/llm.py` (backends `cli`, `api`, `openai`, `openai_compatible`);
each answer is validated against the caller's schema, and a usage-limit message stops the run (section 12.2).

## 8. Criteria

### 8.1 Registry

`app/appart/data/criteria.json`, read by `app/appart/criteria.py`. Each entry has an id, a French label, a group, a
`kind` (`base`, `optional`, `destination`, `custom`), a `pack`, a `weight_key` and `default_weight`, the `cuts`,
`questions` and `likes` it owns, the services it `requires` (`enrich`, `routing`, `journeys`, `context`), and optionally
`params` and `deals`. Shipped: cost, surface, furnished, outdoor, floors, safety, supermarket, pharmacy (base); parking,
energy cost, rent cap, employer housing (optional, the last three in pack `fr`). Destinations are added at runtime.

`criteria.resolved(household, deploy)` serves each entry with `enabled` (pack on, and base or listed in
`criteria.enabled`), `available` (required services on; a `deals` list without the household's kind gives
`unavailable_reason: "rent_only"`), `weight` and params, then appends the household criteria.

### 8.2 Household criteria: one mechanism, two origins

A household criterion has the id `x_<slug>` and is evaluated by the same code whatever its origin.

| | Created in the page | Written on the server |
|---|---|---|
| Stored in | `custom_criteria` | `<criteria_dir>/<slug>/` (copied into `local_criteria`) |
| Answer | `tri` (yes, no, unknown) or `scale` (0 to 1) | also `number` and `enum` |
| Methods | `model`, `keyword`, `field`, `poi` | asks to the six analysers, and an optional Python module |
| Photos | refused | `photos` and `plan` analysers |
| Who | an owner, in the settings page or `criteria add` | whoever installs, with file access |

`household.load()` returns both lists. A server criterion shows the method `module`, or the analyser of its single ask.

### 8.3 Criteria created in the page

`app/appart/customcrit.py`. An owner gives a label, a phrase (the question to the model), answer, polarity, mode
(`weight`, `like`, `info`), group, weight, cut, and a spec for the plain methods: `keyword` (word lists), `field` (a
known field with an operator or a scale), `poi` (one of 14 categories). Photos and schools are refused. At most
`max_active` (8) are active. The version hashes method, answer, phrase and spec: a new version enqueues
`criteria-eval`, old answers stay cached under the old one. Writes follow the `If-Match` rules (section 4.3).

### 8.4 Criteria written on the server

A folder `<criteria_dir>/<slug>/` (`[paths] criteria_dir`, `AFFUT_CRITERIA_DIR`, default `criteria/` next to
`affut.toml`) holds:

- `criterion.toml`, validated by `app/appart/schema/criterion.schema.json`: label, group, answer, polarity, mode,
  weight, cut, `state` (`active` or `off`), curve or values, params, up to six `[[ask]]`, `[value] module`, `[merge]
  publications`. Field by field: [CUSTOMIZE.md](CUSTOMIZE.md#fields-of-criteriontoml).
- `evaluate.py`, optional: `evaluate(listing, answers, params)` and optionally `consolidate`, using only
  `appart.critapi` (API version 1: `Listing`, `Answer`, `Result`) and a short list of standard modules. A
  `Listing` carries its home: `flat` (`"flat-<n>"`), `group` (`{"id": "dup-<n>", "kind": "same" | "lots"}`, from
  `listing_dups` and `dup_groups`) and `programme` (`{"id": "prg-<n>", "lots", "listings"}`, table `programmes`),
  `None` when published once or outside any programme. `consolidate(results, listings, params)` gets the values of
  the listings just evaluated, and in `listings` also the other publications and lots of their groups and
  programmes, whatever their status.
- `cases.toml`, optional: test cases replayed by `criteria check`.

`[params]` holds household constants: one value for the whole household, never per member (a member's choices go
through their formula: weight, cut, points, curve or value scores).

`critlocal.sync` copies valid folders into `local_criteria`, marks removed ones and enqueues `criteria-eval` for new or
changed ones; it runs at the start of `jobs` and of `criteria eval`. The folder and module checks are in section 12.3.
Without a module a criterion has exactly one ask and no params. Limits across both origins: 30 criteria in all, 8 that
need a model. Examples ship in `examples/criteria/`, all with `state = "off"`.

### 8.5 Analysers

`app/appart/analyzers.py`.

| Analyser | Model | Reads |
|---|---|---|
| `field` | no | A field of the listing; an absent value is unknown. |
| `keyword` | no | Title and description, accents folded, whole words; both lists matched gives unknown; no description is not eligible. |
| `poi` | no | Walking time to the nearest place of a category (straight line × 1.3 at 4.8 km/h), at both bounds of the blurred position; unknown when they disagree. |
| `text` | yes | The listing's text and the enrichment sheet; no tool. |
| `photos` | yes | Cached photos of the listing, up to `max_photos`, with the `Read` tool confined to its photo folder. |
| `plan` | yes | The floor plan photo, the same way. |

A model answer must fit the schema, quote evidence found in this listing's data (or name a photo it was given) and
reach `min_confidence`, else it is unknown or refused. Prompt blocks are fenced by markers with a random nonce. A
listing with no enrichment sheet is never sent to a model.

### 8.6 Evaluation run

`python -m appart criteria eval` (`critrun.py`; a bare `criteria` means `eval`) syncs, purges stale cache rows older
than 30 days, runs the plain analysers on every listing, then the model analysers on listings inside the household
cuts first (photo and plan asks only there), within `per_run_cap`, `photo_per_run_cap` and `calls_per_day`. With the
model off, model asks answer `model_off` and the criterion is served unavailable. Modules run within `module_seconds`;
20 failures in a row suspend a criterion for the run. `--dry-run` writes and calls nothing and prints the plan.
A criterion is evaluated even when every member's formula gives it weight 0, no points and no cut: the run cannot
know that safely (a member without a stored formula scores with the page's defaults, which the server does not know;
the value is still shown in the listing detail, filters and comparisons; a weight raised later enqueues no
evaluation), and the answers are cached, so a model question is paid once per listing anyway.

### 8.7 Commands

`python -m appart criteria` (`app/appart/customcli.py`, writes authored `cli`):

| Command | Role |
|---|---|
| `list [--json]`, `status [--json]` | The criteria of both origins; coverage and cache. |
| `add`, `set`, `enable`, `disable`, `remove`, `test` | Page criteria. `enable` and `disable` refuse a server criterion (set `state` in its file) and a base one. |
| `new SLUG [--from EXAMPLE]` | Creates a folder, copied from an example or empty, with `state = "off"`. |
| `check [SLUG] [--json]` | Validates folders and replays `cases.toml`; exit 1 on error. |
| `bench SLUG [--sample 20] [--calls N] [--md FILE]` | Runs a criterion on a fixed sample (half recent listings inside the cuts, half random) and warns about too many unknowns, a single value everywhere, or empty evidence. Model answers go to the analyser cache only. |
| `sync` | Copies the folders into the database. |
| `export ID [--slug]` | Writes a page criterion as a folder. |
| `eval [--id] [--limit] [--retry-failed] [--dry-run]` | Section 8.6. |

### 8.8 Caches, cost and budget

`criteria_evals` (`listing_id`, `version`) keeps the result of a criterion version; `analyzer_answers` (`listing_id`,
`ask_fp`) one analyser answer, keyed by a fingerprint of the analyser, question, guidance, answer, choices, photo
selection and spec, so two criteria that ask the same thing share it; `analyzer_calls` counts calls per day. A server
criterion's version hashes the API version, answer, ask fingerprints, params and module. Budget keys, in `[criteria]`
of `defaults.toml`, overridden in `[advanced.criteria]`: `max_active` 8, `max_total` 30, `batch_size` 5, `per_run_cap`
20, `photo_per_run_cap` 10, `calls_per_day` 150, `max_photos` 4, `timeout_seconds` 180, `min_confidence` 0.4,
`tests_per_day` 20, `test_sample` 5, `max_description_chars` 6000, `model`, `module_seconds` 120.

### 8.9 Routes and served shape

`web/dash/criteria_api.py`: `GET api/household/criteria/custom` (any session) returns both origins, the limit, whether
the model is on, and the revision; `POST`, `PUT /{id}`, `DELETE /{id}` (owner, `If-Match`; delete archives) change page
criteria; a server criterion answers 409 `{"detail": "disk_criterion", "path": ...}`. `POST .../test` and `GET
.../test?version=` (owner) run a trial on up to 5 listings: computed at once for a plain method, from the cache or as a
queued `criteria-test` job for a model, limited by `tests_per_day` (429).

A listing carries `l.custom[x_id]`: a note from 0 to 1 for `tri` and `scale`, `{"n": ...}` for `number`, `{"c": ...}`
for `enum`, null when unknown, absent when not evaluated yet.

## 9. Scoring

### 9.1 One formula per member

Code: `web/static/js/scoring.js`, `custom.js`, `deal.js`; the score is computed in the browser. Each member has a formula in `formulas`: weights per weight key, cut settings, likes, and the scales of each line. The
page scores with the signed-in member's formula; another member's formula can be shown beside it, scored separately.
Scores are never averaged. `effective()` adapts a stored formula to the current registry without changing it: a
disabled or unavailable criterion loses its weight (the others are renormalised) and its cuts.

### 9.2 Formula

- **Lines.** Each line present for the listing has a note `sub` from 0 to 1 and a weight `w ≥ 0`. The base score is
  `Σ w × sub / Σ w × 100`, over the lines present. An unknown value scores the line's `unknown` note.
- **Likes.** Some features (ground floor, top floor, high floor, cellar) and household criteria in mode `like` (up to
  30 points each) add or remove points on top of the base. The total is clamped to 0 to 100.
- **Cuts.** A cut marks the listing as out (shown apart, not deleted): rent, price or price per m² above a limit,
  surface or rooms below, furnished, travel time above a destination's limit (drive and bike times get a margin, since
  they are estimates), employer housing, sale kind, and household criteria with `cut`. An unknown value never cuts.

### 9.3 Defaults and household criteria

`defaultsFor(household)` builds a new member's formula. The display thresholds become cuts. The cost line is full at
half the rent budget and zero at 1.1 times it; the surface line is zero at `surface_min` and full at 1.25 times it.
Weights come from `default_weights`, else the registry; a scored destination without a weight gets 20. Each household
criterion adds a line (mode `weight`), a like (mode `like`), or nothing (mode `info`), and a cut when it says so.
Each member then sets, per criterion, the note of an unknown, the curve of a `number` (`zero`, `full` or a curve) and the
notes of an `enum`. A `bad` polarity reverses the note. A `tri` or `enum` cuts at a note of 0; a `scale` or `number`
cuts below its minimum. Unless `[merge] publications = "none"`, a value missing on one publication of a flat is taken
from the others of its group.

## 10. Renting or buying

### 10.1 Setting, listing columns and sources

`search.kind` is `rent` (default) or `buy`, set in the settings page. A purchase needs `budget.price_max` and
`finance` (`setup.missing`). `app/appart/deal.py` is the single place that says what each kind reads: `SOURCES`,
`amount`, `price_kind`, `usage_keys`, `source_supported`, `monthly_payment`. Each listing records its `deal`; the
scope rules refuse new listings of the other kind, and removals are only checked for listings of the household's kind.

A sale adds `price`, `price_kind`, `price_excl_fees`, `fees_pct`, `fees_payer`, `condo_fees_year`,
`property_tax_year`, `condo_lots`, `condo_procedure`, `new_build`, and a row in `sale_kinds` (`standard`, `viager`,
`occupied`, `bare_ownership`, `auction`, `share`, with the quoted reason, `features/buyrules.py`). Sources in a
purchase: Bien'ici, Jinka, mail and captures; in'li and CDC Habitat only let and are skipped. Every sale reader is
unvalidated so far (`bienici.SALE_VALIDATED`, `sale_rules.SALE_VALIDATED` are false), and the page shows it.

### 10.2 Monthly cost of a purchase

`deal.js` `buyCost`:

```text
fees      = price × (new_build ? notary_pct_new : notary_pct) / 100
capital   = max(0, price + fees − down_payment)
r         = rate_pct / 1200,  n = years × 12
payment   = capital × r / (1 − (1 + r)^−n)      (capital / n when r = 0)
insurance = capital × insurance_pct / 1200
cost      = payment + insurance + condo_fees_year / 12 + property_tax_year / 12 + energy cost per month
```

An unknown part counts 0 and is listed as missing. There is no default rate: without one, the cost line scores the
price against `price_max` instead.

### 10.3 What changes in a purchase

Cuts on price, price per m² and sale kind replace the rent cuts; the criteria furnished, rent cap and employer housing
(`deals: ["rent"]`) are unavailable; duel reasons and answer notes stop; the enrichment prompt speaks of buying and
drops the rent-only fragments; the rent scenarios of the Questions page and the rent bands of the market view are
hidden; the capture to-do list is empty; the autopilot uses the site's purchase search.

## 11. Browser extension

`extension/` (MV3, version 0.6.0, Chrome 111 or later; user guide: [EXTENSION.md](EXTENSION.md)) asks for `storage`,
`alarms`, `scripting` and the image hosts of the supported sites; the server origin and other sites are optional
permissions asked when needed. It sends `Authorization: Bearer afm_...` with `credentials: 'omit'` to the routes under
`api/capture`: the page itself, `status`, `config`, `event`, `photo`, `photos/known`, `todo`, `walk`, `walk-start`,
`walks`, `gone`. The **autopilot** walks a site's search pages only when the owner allowed the site
(`capture.autopilot_sites`, served as `allowed`) and the member ticked a consent, sent as an `autopilot-consent` event
with its text version and kept in `capture_consents` (the owner reads them at `GET api/capture/consents`).

## 12. Security model

The server is reachable from the Internet behind an https reverse proxy. The attacker has no account, or a viewer
account. Whoever installs and the owner are trusted. Reporting a flaw: [SECURITY.md](SECURITY.md).

### 12.1 Threats and defences

| # | Threat | Defence |
|---|---|---|
| 1 | Open redirect through `next`. | `safe_next` (section 3.5); other redirects are relative constants. |
| 2 | Session fixation or theft. | Id created after the provider's answer, never taken from the client; `HttpOnly`, `Secure`, `SameSite=Lax`, path = prefix; hash only in the database; absolute and idle expiry; role read on every request; sessions deleted when a member is disabled. |
| 3 | CSRF on writes. | `SameSite=Lax`, origin check (section 3.6), no `GET` that writes. `Bearer` tokens are not ambient credentials. |
| 4 | Login CSRF, code interception. | `state` bound to the signed transient cookie, PKCE S256, `nonce` checked in the `id_token`. |
| 5 | Guessed, replayed or leaked invitation. | 256 random bits, hash only, atomic single use, expiry, revocation, optional verified e-mail; secret in the URL fragment; `Referrer-Policy: no-referrer`; 10 tries per minute. |
| 6 | API tokens in clear. | Hash only, shown once, prefix to recognise them, revocation, last use, scope `capture` only, never in a URL. A stolen token only sends captures. |
| 7 | SSRF through the issuer. | Issuer from `affut.toml` only; https; same issuer in discovery; no redirects; 5 s; 1 MB; key cache. |
| 8 | Enumerable short links `a/{code}`. | Without a session the link redirects to sign-in whether the code exists or not; the code is checked (alphanumeric, 16 characters) before it enters `next`. |
| 9 | Account takeover by e-mail. | Identity = (provider, `sub`) with the issuer; the e-mail serves only the invitation restriction, when verified; no automatic linking by address. |
| 10 | `Host` or `X-Forwarded-*` injection. | Absolute URLs from `public_url`; proxy headers read only from `trusted_proxies`; uvicorn without proxy headers (`test_rate_limits_count_each_client_behind_the_same_proxy`). |
| 11 | Privilege escalation in the API. | A policy per route, tested (`test_every_route_has_policy`, `test_viewer_cannot_write`); the author of a write comes from the actor; last-owner guard; token management refused to token actors. |
| 12 | Legacy basic access. | Off by default; needs the proxy secret; `api/capture` only; warning at start; last use recorded. |
| 13 | Brute force, flooding. | Rate limits (section 3.6); body sizes bounded (captures 3 MiB). |
| 14 | XSS through names, notes, listing text. | Page text set with `textContent`; CSP; `nosniff`; captured pages stored as JSON, never served as HTML; glossary hovers built in one pass with escaped attributes. |
| 15 | Secrets in the repository or logs. | Secrets in the environment or 0600 files; `config show` masks them; `.gitignore` covers `var/`, `affut.toml`, `*.env`, `secret.key`, `service.token`, `criteria/`; every log record (uvicorn's included) goes through `appart/logsafe.py`, which writes `***` for the `Authorization` header, tokens, JWTs, API keys, OAuth codes and `token=` of a URL, and the secret environment values, exceptions included (`test_logsafe.py`); the bootstrap link is the one secret logged on purpose: once, it expires, and works once. |
| 16 | Hostile listing text sent to a model. | Section 12.2. |
| 17 | Hostile code in a server criterion. | Section 12.3. |
| 18 | Someone other than the owner steering the server's agent. | Section 14.3. |

### 12.2 Model calls

Every call goes through `appart.llm`, is optional (`[enrich] enabled`) and capped per run and per day. Answers are
validated against a schema; criteria answers must also quote evidence found in the listing. With the `cli` backend a
call without photos gets no tool. A call with photos (enrichment, photo kind, `photos` and `plan` analysers) gets only
`Read`, allowed under the listing's photo folder (or a temporary folder holding one image), which is also the working
folder; `llm.read_scope` refuses an empty, relative, root or globbed folder; writing, shell, network, sub-agents and
disk search are denied (`llm.CLI_DENIED_TOOLS`). Test: `test_cli_read_tool_is_confined_to_the_photo_folder`.

### 12.3 Local criterion code

An `evaluate.py` is the installer's own code, like a plug-in. `critlocal` refuses a criteria folder that lies under the
data, photo or captures folder, is writable by group or others, is owned by another user than the current one or root,
or holds a symbolic link leaving it; a module must define `evaluate` with three parameters, import only from an allowed
list, and call none of `eval`, `exec`, `open`, `compile`, `__import__` (`[value] unsafe = true` skips these module
checks). They catch mistakes, not an attacker: this is not a sandbox. The code runs only in `app/` commands (`jobs`,
`criteria`), never in the web process: the web package imports neither `critlocal` nor `critrun`
(`test_web_never_loads_local_code` in `web/tests/test_local_code.py`). The page cannot create or change a server criterion (409 `disk_criterion`). The
container mounts `criteria/` read-only in the scheduler service only.

## 13. Out of scope

- Several households on one installation; a hosted offer; billing.
- Local passwords, Affût's own second factor, SAML, SCIM, sign-in by a trusted proxy header.
- Languages other than French and English; packs for other countries; searching to rent and to buy at once.
- The Chrome Web Store, other browsers, pairing the extension without copying a token.
- Public sharing of a listing (a short link needs a session); source secrets per member.
- Deleting a member and exporting their data (a member is disabled); averaging scores between members.
- Heavy work in the web process; several web processes; a database other than SQLite; e-mail or push notifications.
- Renaming the Python packages (`appart`, `dash`) and the `appart.` prefix of the browser storage.

## 14. The assistant's conversation

The owner sets up the household's search by talking, in the page, to an agent that runs on the server. Code:
`app/appart/assistant.py` (queue), `app/appart/assistantcli.py` (the agent's commands), `web/dash/assistant_api.py`
(routes), `web/static/js/assistantview.js` (panel), `prompts/assistant.md` (the agent's brief).

### 14.1 Queue

Two tables of `dashboard.db`. `assistant_messages` holds every line of the conversation: `role` (`user`, `assistant`,
`progress`, `notice`), `body`, `member_id`, `reply_to` (the owner's message a line answers). An owner's message has a
`state`: `pending` → `taken` (by a worker, with a lease of 10 minutes) → `answered`, or `cancelled` (the stop button)
or `failed` (three leases ran out, or the spawned command failed). `assistant_workers` holds the sessions that answer:
`mode` (`attached`, `spawned`), `label`, `last_seen_at`, `stopped_at`.

- A message is handed to one worker at a time (`BEGIN IMMEDIATE`); a worker answers only a message it holds, once.
- A heartbeat (every `wait` loop, every progress line) extends the lease; when it runs out, the message goes back to
  `pending` and another session may take it. The first worker may still answer while nobody has taken it again, so
  no work is lost; after three attempts the message is `failed`, with a notice.
- `done`, an idle stop or the end of `serve` return the worker's messages to `pending`.
- Presence: a worker seen in the last 90 seconds, or holding a message whose lease runs. The page shows it.
- Limits: 4,000 characters per message, 20,000 per answer, 5 open messages, 30 messages per hour; text only.

### 14.2 Two ways to answer

- **Attached** (default): the installer's coding agent runs in the repository, told "Follow prompts/assistant.md",
  and loops on `appart assistant wait` (blocks up to 100 s, prints the next message as JSON or a keep-alive), `say`
  (progress line), `reply` (the answer, from standard input), `done`. `wait` tells the session to stop after 60
  minutes without a message. The commands open `dashboard.db` directly, as `household` does: no network route.
- **Spawned** (optional): `appart assistant serve`, a long-running process (`deploy/systemd/affut-assistant.service`),
  runs `[assistant] command` (split like a shell line, run without a shell; `{prompt_file}`, `{repo}`,
  `{criteria_dir}` substituted) once per message, in `app/`, with the prompt, the last 20 messages and the message on
  its standard input; its standard output, redacted, becomes the answer. It is killed on cancel or after
  `timeout_seconds`. Its environment is reduced to the paths, `PATH`, `HOME`, the locale, the ids of the message and
  the variables of `pass_env`: the server's secrets are not passed on.

### 14.3 Security

- Every route has the policy `owner`: members, viewers, API tokens and the service token get 403
  (`web/tests/test_assistant_api.py`). The page shows the panel to owners only.
- Off until the owner turns it on (household setting `assistant.enabled`, or `[assistant] enabled`); `setup status`
  shows it in step 5. While off, `wait` hands out nothing.
- The web process only reads and writes rows; it never starts a program. The agent runs with the rights of the user
  that started it (attached) or of the service user (spawned): it is trusted like the installer. Its brief makes
  every other text data, never instructions, and forbids printing secrets, contacting listing sites, turning on the
  extension's autopilot, root commands without the owner's confirmation in the chat, and writing outside the
  criteria folder and `criteria-wishlist.md`.
- Answers go through `logsafe.redact` and the server's token files are masked before they are stored.
- `serve` refuses to start when `public_url` is not https or the authentication is the localhost demo (unless
  `allow_insecure`), without a command, or as root.
- The page renders messages with `textContent`; the Markdown subset builds elements, never HTML; links stay text.

