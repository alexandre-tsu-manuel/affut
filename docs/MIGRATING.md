# Migrating a former installation

This guide replaces an installation of a former version (0.5.x: one `config.toml` under `app/`, a password asked by
the reverse proxy, an extension that sends that login and password) by the current version, keeping its two
databases, its listings, the members' notes, statuses and formulas, and the captures. Follow the steps in this order;
each refers to [INSTALL.md](INSTALL.md) for what does not differ from a new installation.

In the examples, the former installation is in `/srv/affut-old` (its configuration `/srv/affut-old/app/config.toml`)
and the new code in `/opt/affut`, as in [INSTALL.md §4](INSTALL.md#4-installation-without-docker-systemd). The
`python -m appart …` commands run from `app/` of the new code, with `uv run` or with its venv
(`/opt/affut/app/.venv/bin/python -m appart …`), as the user that owns the data. They find `affut.toml` in
`$AFFUT_CONFIG`, `./affut.toml` or `/etc/affut/affut.toml`; add `--config <file>` after `appart` otherwise.

Steps 1 to 3 prepare the new version while the former one keeps running: they write nothing to its databases. From
step 4 the former version is stopped, and nothing but the commands of this guide writes to the databases until the new
server starts at step 7. Do not overwrite the former code directory: it is your way back (step 10).

## 1. Install the new code

As for a new installation: [INSTALL.md §4](INSTALL.md#4-installation-without-docker-systemd) (code, `uv sync` of
`app/` and `web/`, the extension's `.zip`), including the venv of the routing engine, `routing/.venv`. Do not start
any service and do not enable any timer yet.

When the data stay where they are (for example under `/home`) or the units run as another user than `affut`, keep
the example units and add a drop-in: [`deploy/systemd/override.conf.example`](../deploy/systemd/override.conf.example).
The `cli` model backend (what a former `[enrich]` section becomes, see below) needs one too, unless the `claude` tool
is logged in as `affut`.

## 2. Turn the former config.toml into affut.toml

```sh
python -m appart migrate-config --from /srv/affut-old/app/config.toml --out /etc/affut/affut.toml
```

- Without `--out`, the file is printed on the standard output. With `--out`, an existing file is never overwritten,
  and the new one gets mode 0600 (give it to the user of the units afterwards: `chown`, or mode 0640 with its group).
- The relative paths of the former file are resolved against **the directory of that file** (its `app/`), never the
  current directory, and written as absolute paths: the new installation keeps using the former databases, captures
  and data where they are. `var_dir` becomes the directory of the former `[paths] db`, so the new version's backups
  go to `<var_dir>/backup`. When you migrate a copy placed elsewhere, give the former `app/` directory with
  `--base /srv/affut-old/app`.
- `[server] host` and `port` are taken from the former `[dashboard] url`, so that the new server listens where the
  former one did, and `[server] internal_url` (the address the commands use) is derived from them. The two servers
  cannot then run at the same time; the former one is stopped at step 4. A former URL that was not local is kept as
  `internal_url`.
- `[household]` is a **seed**, written once into `dashboard.db` at the first start and ignored afterwards (the
  Réglages page, or `python -m appart household`, edits the household): search zone, budget and margins, optional
  criteria, default weights, map, and the destinations taken from the former work place file and transit settings.
  It sets `[household.capture] autopilot_sites = []`: no site is declared for the extension's automatic browsing.
- `[enrich]`: a former `[enrich]` section becomes `enabled = true` with `backend = "cli"` (the `claude` tool).
- Algorithm values of the former file that differ from the current defaults are kept under `[advanced.*]`; delete a
  line to take the shared value. `[advanced.routing] python`, when written, is the path of the former routing venv's
  own interpreter (`…/routing/.venv/bin/python`, a link that is kept as is, never replaced by the system interpreter
  it points to). If that venv is not where the new installation can run it, delete the line to use the new
  `routing/.venv`. `setup status` says when the interpreter is missing or is not the one of a venv, and every run
  that cannot use the routing engine logs a warning: travel times then fall back to the straight-line estimate.
- **Read the notes it prints.** Each one tells what was not carried over and why: a section whose feature was
  retired (for example `[surface_eff]`: the effective surface is retired, the surface line now reads the stated
  surface) is explained there, never dropped silently; unknown sources are listed; a missing work place file means no
  drive destination. One note always reminds you of step 6.

Then check the file: `python -m appart --config /etc/affut/affut.toml config check`.

## 3. Complete affut.toml by hand

`migrate-config` cannot guess these:

1. `[server] public_url`: the address members open, `https`, with its prefix if any (it must match the reverse
   proxy exactly, [INSTALL.md §5](INSTALL.md#5-reverse-proxy)).
2. Sign-in providers, `[auth.providers.<key>]`, and their secret in the secrets file: [SSO.md](SSO.md).
3. `[auth.legacy_basic]` with `logins`, the map from each basic login of the former proxy to a member id. The former
   profiles become the members `p1` and `p2`:

   ```toml
   [auth.legacy_basic]
   enabled = false                          # true only during the extension transition (step 8)
   logins = { alice = "p1", bruno = "p2" }  # login of the htpasswd file -> member
   ```

   This map attributes the former capture rows recorded under a login (capture walks, pages gone, walk starts) to
   their member; the captures themselves are attributed from their former profile, without it. It is read even with
   `enabled = false`: it is data, not an access. The attribution (`capture_members_v1`) runs at the server's start-up
   and fills only rows without a member; a login it cannot place (missing from the map, or mapped to an id that is
   not a member) is never guessed: the rows stay without member and the log says which login and how many rows. A
   login mapped after the first start is caught up at the next start (rows still without member only). The logins
   are the first field of each line of the former htpasswd file.
4. The former secrets files. `migrate-config` copies `[sources.mail] env_file` and `[sources.jinka] token_file` as
   absolute paths. Both are deprecated and still read when the environment has no value (with a warning in the log;
   `setup status` shows a step to do while the mailbox credentials come from `env_file`). Put the values in the
   secrets file instead (`AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`, `AFFUT_JINKA_TOKEN`, see
   [`deploy/affut.env.example`](../deploy/affut.env.example)), typed by you, then delete both keys.
5. The `cli` backend: an absolute `[enrich] claude_bin` (a service's `PATH` has no `~/.local/bin`), or another
   backend, or `enabled = false` ([INSTALL.md §2.4](INSTALL.md#24-the-model-optional)).

Run `config check` again.

## 4. Stop the former installation, then back up

From here on, nothing of the former version may write: neither its scheduled tasks nor its server (members' page,
extension captures). The service is interrupted until step 7.

1. Save the crontab, then remove the former lines: `mkdir -p /srv/affut-backup`,
   `crontab -l > /srv/affut-backup/crontab.txt`, `crontab -e`.
2. Stop the former server (the way it was started: its unit, or its process).

Then copy both databases with the SQLite backup API of Python (no `sqlite3` command needed). Their paths are
`[paths] db` and `[captures] dashboard_db` of the former `config.toml`, **relative to its `app/` directory** (the
former default `../var/appart.db` puts `var/` beside `app/`, not inside it). This prints them, resolved:

```sh
python3 -c 'import os, sys, tomllib; f = sys.argv[1]; c = tomllib.load(open(f, "rb")); b = os.path.dirname(os.path.abspath(f)); print(*(os.path.normpath(os.path.join(b, p)) for p in (c["paths"]["db"], c["captures"]["dashboard_db"])))' \
  /srv/affut-old/app/config.toml
```

Copy each of the two paths it prints (the copies are created with mode 0600; the command refuses a database that does
not exist rather than creating an empty one):

```sh
umask 077
for db in /srv/affut-old/var/appart.db /srv/affut-old/var/dashboard.db; do   # the two paths printed above
  python3 -c 'import sqlite3, sys, os; src, dst = sys.argv[1:]; assert os.path.isfile(src), src; s = sqlite3.connect(src); d = sqlite3.connect(dst); s.backup(d); d.close(); s.close()' \
    "$db" "/srv/affut-backup/$(basename "$db" .db)-$(date +%F).db"
done
```

This is the same API the server uses for its own copies (`web/dash/schema.py`, `backup()`). Copy as well, keeping
their modes: the former `config.toml` and the work place file it names, the secrets files it names (the
`env_file` of `[mail]`, the `token_file` of `[sources.jinka]`), the htpasswd file of the proxy and the proxy's
configuration, and the captures folder (`[captures] dir`) if you want to be able to go back to it as it is.

On its first start, the new server also copies `dashboard.db` to `<backup_dir>/dashboard-YYYYMMDD-HHMMSS.db` (mode
0600; `backup_dir` is `<var_dir>/backup` by default) before migrating it, and migrates nothing if that copy fails.
It does not replace your own copies: it does not cover `appart.db`.

## 5. Frozen values of the former version

Some values the former version computed per listing are no longer produced: the effective surface
(`home.surface_eff`), the room usable as an office (`home.layout.office_room`) and the cat-safe outdoor space
(`home.outdoor.cat_safe`). The first time the new version opens `appart.db` (the server's start-up, or any command
that opens it, such as those of step 6), the migration `legacy_fields_v1` copies them once into the table
`legacy_fields`, before the current code rewrites the features without them. `setup status` says whether that copy
is still to do and, once done, how many listings keep some.

What they are, exactly: a one-time copy, at migration time, of what the former version had last stored for each
listing. They are never refreshed, they are absent for listings collected later, and they may already be stale for a
listing that changed (new photos, new description, enrichment) shortly before the former version stopped and that
the former version had not recomputed. A local criterion can read them as `listing.legacy`
([CUSTOMIZE.md](CUSTOMIZE.md)), but should compute from the current facts of the listing (stated surface, rooms,
plan, answers to its questions) and use `listing.legacy` only as a fallback when those say nothing.

## 6. Local criteria and member formulas

The current page no longer has the lines `layout`, `summer` and `aesthetic`, the cuts `office`, `wc` and `sofa`, the
like `tiles`, nor the cat-safe note of the outdoor line (`outdoor.cat_safe`); the `surface` line now scores the
stated surface instead of the effective one. A stored formula keeps those keys but the page ignores them: a member
silently loses that part of their weights. `migrate-formulas` shows what each one loses and moves it to local
criteria that take it over. Do this step before the new server starts (step 7): no member has the page open, so no
page can save an older copy of a formula over the moved one.

```sh
python -m appart migrate-formulas [--apply] [--json] [--db PATH] [--criteria-dir DIR]
```

- **Dry run by default**: nothing is written. For each stored formula (each member's, and the shared formula that a
  former profile without its own copies) it lists every weight, cut, like and scale tied to a retired item: `MOVE`
  (a criterion takes it over), `KEPT` (that criterion already has a value in this formula: never overwritten),
  `DROPPED` (no criterion takes it over; with the share of the formula's weight lost and the example to start
  from), `CHANGED` (the surface weight stays, but now scores the stated surface), `OFF` (the member had set that line
  to weight 0: nothing is lost).
- **A weight 0 is a choice, and it is carried over.** A member who had turned a retired line off gets weight 0 on the
  criterion that takes it over (`MOVE`, "turned off"), not the criterion's default weight: their scores do not change.
- A local criterion takes an item over by declaring it in its `criterion.toml`, one key per criterion:

  ```toml
  [takes_over]
  line = "summer"          # or cut = "office", or like = "tiles"
  ```

  A `line` needs `mode = "weight"`, a `like` needs `mode = "like"`, a `cut` needs `cut = true`
  ([CUSTOMIZE.md](CUSTOMIZE.md), fields of `criterion.toml`). When two criteria declare the same key, both are
  refused (the report says so); a criterion with errors is not used. For `surface` and `outdoor`, which still
  exist, the core line's weight is set to 0 so that nothing counts twice.
- `--apply` first copies `dashboard.db` with the SQLite backup API to
  `<backup_dir>/dashboard-YYYYMMDD-HHMMSS-formulas.db` (mode 0600), then writes. It is idempotent, never overwrites a
  value the member already set, and leaves the former keys in place.

The workflow, in this order:

1. `python -m appart migrate-formulas` (dry run): note what is dropped, per member.
2. For each item worth keeping, write a local criterion from an example of
   [`examples/criteria/`](../examples/criteria) (the report names the one to start from):
   `python -m appart criteria new <slug> --from examples/criteria/<example>`, add its `[takes_over]`, then
   `python -m appart criteria check <slug>` and set `state = "active"` when it is right ([CUSTOMIZE.md](CUSTOMIZE.md),
   criteria written on the server).
3. `python -m appart criteria sync`: the criterion folders become criteria of the household, the ones the page
   shows and the formulas weigh. A criterion that is not synced and active has no value, whatever weight it receives.
4. `python -m appart criteria eval --dry-run` (counts the model calls, spends nothing), then
   `python -m appart criteria eval`: the criteria get their values on the listings (capped by `[criteria]
   per_run_cap`; the hourly `affut-criteria.timer` does the rest once enabled). `python -m appart criteria status`
   shows how far it went.
5. `python -m appart migrate-formulas` again: the items now show as `MOVE`.
6. `python -m appart migrate-formulas --apply`.

## 7. First start of the new server

1. Point the reverse proxy at the new server ([INSTALL.md §5](INSTALL.md#5-reverse-proxy)); remove the former
   password from the Affût locations (`auth_basic off;` where the server block has one). Keep the transition access
   of step 8 in mind if some members keep the former extension for a while.
2. `sudo systemctl enable --now affut-web.service`, then read its log (`journalctl -u affut-web.service`): the
   bootstrap link, the migrations (`backup_v1`, `capture_members_v1` with its warnings about logins or profiles left
   without member, `legacy_fields_v1` if no command opened `appart.db` before).
3. Open the bootstrap link and sign in: the page offers to take over an existing member (`p1` or `p2`). Invite the
   other members, each invitation naming the member to claim ([INSTALL.md §6](INSTALL.md#6-first-sign-in-bootstrap-of-the-owner)).
4. `python -m appart setup status` (add `--online` to ask the server): one line per step, with what is missing. It
   covers the public URL, the sign-in, the mailbox, the search, the criteria, the region (with the routing engine)
   and the start (with the formula values still to move and the frozen values of step 5).
5. Check in the page: listings, notes and statuses of each member, the local criteria and each member's weights.

## 8. The extension: from 0.5.x to the current one

The current extension authenticates with a member's API token (`Authorization: Bearer afm_…`), no longer with the
proxy's login and password. Each member, once signed in (step 7):

1. Updates the extension **in the same folder** (another folder gives another extension id, with empty settings).
   At its first start, the new version erases the former login, password and profile from its storage.
2. Creates an API token in Affût and pastes it in the extension's settings; checks the server address.
3. Ticks again the autopilot declarations, if wanted: see the next paragraph.
4. Sends a capture, and checks it in the page.

Details: [EXTENSION.md](EXTENSION.md). The seed declares no site for automatic browsing: the owner declares, in
Réglages, « Parcours automatique de l'extension », each site for which the household has the site's permission, and
each member ticks their own declaration in the extension. Declare only what is true ([SOURCES.md](SOURCES.md)).

**Transition access** (optional), for members who keep 0.5.x for a while: the server can accept their captures with
the former basic login, on `api/capture` only. A request is accepted that way only when `[auth.legacy_basic]
enabled = true`, the proxy sent the header `X-Affut-Legacy-Secret` equal to `AFFUT_LEGACY_PROXY_SECRET`, the path is
under `api/capture`, and the request carries a Basic header; the member comes from `logins`.

1. `enabled = true` in `[auth.legacy_basic]`, every login in `logins`.
2. In the secrets file, `AFFUT_LEGACY_PROXY_SECRET=` a long random value (for example `openssl rand -base64 32`).
3. nginx: uncomment the `map $affut_legacy_realm` and the transition `location` of your layout in
   [`deploy/nginx/affut.conf`](../deploy/nginx/affut.conf). It asks for the password only when the request sends
   Basic credentials, so current extensions (Bearer) and the page pass through. The secret header goes in
   `/etc/nginx/affut-legacy-secret.conf` (root, mode 0600), not in the main file; keep the former htpasswd file
   (root:www-data, mode 0640). `sudo nginx -t`, reload, then test a capture from each version.
4. Restart `affut-web.service`.

While it is on, the server logs a warning at each start and the owner's Réglages page shows « Ancien accès par mot
de passe » with the date of its last use. To turn it off, once that date stops moving: `enabled = false` (keep
`logins`), remove `AFFUT_LEGACY_PROXY_SECRET` from the secrets file, remove the map, the location and the included
file from nginx (`nginx -t`, reload), restart `affut-web.service`. A 0.5.x extension then gets a refusal.

## 9. Scheduled tasks and the assistant

The former cron lines (removed at step 4) are replaced by systemd timers ([`deploy/systemd/`](../deploy/systemd)),
each starting `affut@<command>.service`, that is `python -m appart <command>`:

| Timer | Command | Default rhythm |
|---|---|---|
| `affut-jobs.timer` | `jobs` | every 5 minutes (first run 2 minutes after boot) |
| `affut-collect.timer` | `collect` | every 3 hours, at 00:10, 03:10… |
| `affut-enrich.timer` | `enrich` | hourly |
| `affut-criteria.timer` | `criteria` | hourly, at :20 |
| `affut-duel-reasons.timer` | `duel-reasons` | every 6 hours, at 00:40, 06:40… |
| `affut-answer-notes.timer` | `answer-notes` | every 6 hours, at 00:50, 06:50… |

Enable them as in [INSTALL.md §4](INSTALL.md#4-installation-without-docker-systemd). Each has a random delay of a few
minutes; the calendar ones catch up a run missed while the machine was off. `enrich`, `duel-reasons` and
`answer-notes` do nothing while `[enrich] enabled = false`. To keep the former rhythm of collection (captures and
alert e-mails are processed by `collect`), change it with a drop-in rather than in the file, then check with
`systemctl list-timers 'affut-*'`:

```sh
sudo systemctl edit affut-collect.timer
# [Timer]
# OnCalendar=
# OnCalendar=*-*-* *:10:00
```

(the empty `OnCalendar=` removes the 3-hour rhythm before adding the new one). Stay sober with the sites
([SOURCES.md](SOURCES.md)). With Docker the rhythms are in `AFFUT_SCHEDULE` ([INSTALL.md §7](INSTALL.md#7-scheduled-tasks)).

The assistant (a conversation of the owner with a coding agent, [ARCHITECTURE.md §14](ARCHITECTURE.md#14-the-assistants-conversation))
did not exist in the former version and stays off unless you turn it on. Only its spawned mode has a unit,
`deploy/systemd/affut-assistant.service`, needed only when `[assistant] command` is set; read the comment at the top
of that file (it runs the command as the user of the units) before enabling it.

## 10. Going back

If the new version does not do, go back to the former one:

1. Stop and disable the new services: `sudo systemctl stop 'affut-*.timer' affut-web.service` (and
   `affut-assistant.service` if enabled), then `sudo systemctl disable` the same units by name
   (`affut-web.service affut-jobs.timer affut-collect.timer …`).
2. Restore the databases: with nothing running, move the current files aside (`appart.db`, `dashboard.db` and their
   `-wal` and `-shm` files), then copy your backups of step 4 to the former paths, with the same owner and mode.
3. Restore the former reverse-proxy configuration and htpasswd file (`nginx -t`, reload), the crontab
   (`crontab /srv/affut-backup/crontab.txt`), and start the former server as before.
4. In each extension, go back to 0.5.x in the same folder and type the login and password again (0.6.0 erased them).

`migrate-config` never writes to the former `config.toml`. The database migrations of the new version are additive
(new tables and columns, one-time copies flagged in `meta`: nothing is dropped or renamed), so the former version can
still open the databases it left; restoring the backups returns them to their exact state. What was written after
the switch is lost on restore: members' notes, statuses, formulas and captures recorded in `dashboard.db` meanwhile,
and the listings collected meanwhile (collected again by the former version's next runs).
