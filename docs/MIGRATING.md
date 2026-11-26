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

Do not overwrite the former code directory: it is your way back (step 9).

## 1. Back up first

Stop the former scheduled tasks (cron) so that nothing writes during the copy, then copy both databases with the
SQLite backup API of Python (consistent even while the former server runs; no `sqlite3` command needed). Their
paths are `[paths] db` and `[captures] dashboard_db` of the former `config.toml`, relative to its `app/` directory.
The copies are created with mode 0600 (`umask 077`); the command refuses a database that does not exist rather than
creating an empty one:

```sh
cd /srv/affut-old/app
umask 077
mkdir -p /srv/affut-backup
for db in var/appart.db var/dashboard.db; do
  python3 -c 'import sqlite3, sys, os; src, dst = sys.argv[1:]; assert os.path.isfile(src), src; s = sqlite3.connect(src); d = sqlite3.connect(dst); s.backup(d); d.close(); s.close()' \
    "$db" "/srv/affut-backup/$(basename "$db" .db)-$(date +%F).db"
done
```

This is the same API the server uses for its own copies (`web/dash/schema.py`, `backup()`). Copy as well, keeping
their modes: the former `config.toml` and the work place file it names, the secrets files it names (the
`env_file` of `[mail]`, the `token_file` of `[sources.jinka]`), the htpasswd file of the proxy and the proxy's
configuration, the crontab (`crontab -l > /srv/affut-backup/crontab.txt`), and the captures folder (`[captures]
dir`) if you want to be able to go back to it as it is.

On its first start, the new server also copies `dashboard.db` to `<backup_dir>/dashboard-YYYYMMDD-HHMMSS.db` (mode
0600; `backup_dir` is `<var_dir>/backup` by default) before migrating it, and migrates nothing if that copy fails.
It does not replace your own copies: it is made after the switch and does not cover `appart.db`.

## 2. Install the new code

As for a new installation: [INSTALL.md §4](INSTALL.md#4-installation-without-docker-systemd) (code, `uv sync` of
`app/` and `web/`, the extension's `.zip`), including the venv of the routing engine, `routing/.venv`: without it the
travel times fall back to the straight-line estimate. Do not start any service yet.

When the data stay where they are (for example under `/home`) or the units run as another user than `affut`, keep
the example units and add a drop-in: [`deploy/systemd/override.conf.example`](../deploy/systemd/override.conf.example).
The `cli` model backend (what a former `[enrich]` section becomes, see below) needs one too, unless the `claude` tool
is logged in as `affut`.

## 3. Turn the former config.toml into affut.toml

```sh
python -m appart migrate-config --from /srv/affut-old/app/config.toml --out /etc/affut/affut.toml
```

- Without `--out`, the file is printed on the standard output. With `--out`, an existing file is never overwritten,
  and the new one gets mode 0600 (give it to the user of the units afterwards: `chown`, or mode 0640 with its group).
- The relative paths of the former file are resolved against **the directory of that file** (its `app/`), never the
  current directory, and written as absolute paths: the new installation keeps using the former databases, captures
  and data where they are. When you migrate a copy placed elsewhere, give the former `app/` directory with
  `--base /srv/affut-old/app`.
- `[server] host` and `port` are taken from the former `[dashboard] url`, so that the new server listens where the
  former one did, and `[server] internal_url` (the address the commands use) is derived from them. The two servers
  cannot then run at the same time: stop the former one first. To run both side by side, change `[server] port` in
  the new file, the `--port` of `ExecStart` (drop-in) and the proxy's `upstream` to match; they then share the same
  databases, so keep the former scheduled tasks stopped. A former URL that was not local is kept as `internal_url`.
- `[household]` is a **seed**, written once into `dashboard.db` at the first start and ignored afterwards (the
  Réglages page, or `python -m appart household`, edits the household): search zone, budget and margins, optional
  criteria, default weights, map, and the destinations taken from the former work place file and transit settings.
  It sets `[household.capture] autopilot_sites = []`: no site is declared for the extension's automatic browsing.
- `[enrich]`: a former `[enrich]` section becomes `enabled = true` with `backend = "cli"` (the `claude` tool).
- Algorithm values of the former file that differ from the current defaults are kept under `[advanced.*]`; delete a
  line to take the shared value. Check `[advanced.routing] python` if present: it points to the former routing venv.
- **Read the notes it prints.** Each one tells what was not carried over and why: a section whose feature was
  retired (for example `[surface_eff]`: the effective surface is retired, the surface line now reads the stated
  surface) is explained there, never dropped silently; unknown sources are listed; a missing work place file means no
  drive destination. One note always reminds you of step 5.

Then check the file: `python -m appart --config /etc/affut/affut.toml config check`.

## 4. Complete affut.toml by hand

`migrate-config` cannot guess these:

1. `[server] public_url`: the address members open, `https`, with its prefix if any (it must match the reverse
   proxy exactly, [INSTALL.md §5](INSTALL.md#5-reverse-proxy)).
2. Sign-in providers, `[auth.providers.<key>]`, and their secret in the secrets file: [SSO.md](SSO.md).
3. `[auth.legacy_basic]` with `logins`, the map from each basic login of the former proxy to a member id. The former
   profiles become the members `p1` and `p2`:

   ```toml
   [auth.legacy_basic]
   enabled = false                          # true only during the extension transition (step 7)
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

## 5. Carry the member formulas over

The current page no longer has the lines `layout`, `summer` and `aesthetic`, the cuts `office`, `wc` and `sofa`, the
like `tiles`, nor the cat-safe note of the outdoor line (`outdoor.cat_safe`); the `surface` line now scores the
stated surface instead of the effective one. A stored formula keeps those keys but the page ignores them: a member
silently loses that part of their weights. `migrate-formulas` shows what each one loses and moves it to local
criteria that take it over.

```sh
python -m appart migrate-formulas [--apply] [--json] [--db PATH] [--criteria-dir DIR]
```

- **Dry run by default**: nothing is written. For each stored formula (each member's, and the shared formula that a
  former profile without its own copies) it lists every weight, cut, like and scale tied to a retired item: `MOVE`
  (a criterion takes it over), `KEPT` (that criterion already has a value in this formula: never overwritten),
  `DROPPED` (no criterion takes it over; with the share of the formula's weight lost and the example to start
  from), `CHANGED` (the surface weight stays, but now scores the stated surface).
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
  value the member already set, and leaves the former keys in place. Run it with the server stopped if you can; the
  members then reload the page (a page left open saves its own copy over the new one).

The workflow:

1. `python -m appart migrate-formulas` (dry run): note what is dropped, per member.
2. For each item worth keeping, write a local criterion from an example of
   [`examples/criteria/`](../examples/criteria) (the report names the one to start from):
   `python -m appart criteria new <slug> --from examples/criteria/<example>`, add its `[takes_over]`, then
   `python -m appart criteria check <slug>` and set `state = "active"` when it is right ([CUSTOMIZE.md](CUSTOMIZE.md),
   criteria written on the server). A value moved to a criterion still `off` counts once it is active.
3. `python -m appart migrate-formulas` again: the items now show as `MOVE`.
4. `python -m appart migrate-formulas --apply`.

`setup status` reports the values still to move.

## 6. Frozen values of the former version

Some values the former version computed per listing are no longer produced: the effective surface
(`home.surface_eff`), the room usable as an office (`home.layout.office_room`) and the cat-safe outdoor space
(`home.outdoor.cat_safe`). The first time the new version opens `appart.db` (any command or the server), the
migration `legacy_fields_v1` copies them once into the table `legacy_fields`, before the current code rewrites the
features without them. They are frozen: never refreshed, and absent for listings collected later. A local criterion
can read them as `listing.legacy` ([CUSTOMIZE.md](CUSTOMIZE.md)); `setup status` says how many listings keep some.

## 7. The extension: from 0.5.x to the current one

The current extension authenticates with a member's API token (`Authorization: Bearer afm_…`), no longer with the
proxy's login and password. Each member, once signed in (step 8):

1. Updates the extension **in the same folder** (another folder gives another extension id, with empty settings).
   At its first start, the new version erases the former login, password and profile from its storage.
2. Creates an API token in Affût and pastes it in the extension's settings; checks the server address.
3. Ticks again the autopilot declarations, if wanted: see the next paragraph.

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

While it is on, the server logs a warning at each start and the owner's Réglages page shows « Ancien accès par mot
de passe » with the date of its last use. To turn it off, once that date stops moving: `enabled = false` (keep
`logins`), remove `AFFUT_LEGACY_PROXY_SECRET` from the secrets file, remove the map, the location and the included
file from nginx (`nginx -t`, reload), restart `affut-web.service`. A 0.5.x extension then gets a refusal.

## 8. Scheduled tasks and first start

The former cron lines are replaced by systemd timers ([`deploy/systemd/`](../deploy/systemd)), each starting
`affut@<command>.service`, that is `python -m appart <command>`:

| Timer | Command | Default rhythm |
|---|---|---|
| `affut-jobs.timer` | `jobs` | every 5 minutes (first run 2 minutes after boot) |
| `affut-collect.timer` | `collect` | every 3 hours, at 00:10, 03:10… |
| `affut-enrich.timer` | `enrich` | hourly |
| `affut-criteria.timer` | `criteria` | hourly, at :20 |
| `affut-duel-reasons.timer` | `duel-reasons` | every 6 hours, at 00:40, 06:40… |
| `affut-answer-notes.timer` | `answer-notes` | every 6 hours, at 00:50, 06:50… |

Each has a random delay of a few minutes; the calendar ones catch up a run missed while the machine was off. `enrich`,
`duel-reasons` and `answer-notes` do nothing while `[enrich] enabled = false`. To keep the former rhythm of
collection (captures and alert e-mails are processed by `collect`), change it with a drop-in rather than in the
file, then check with `systemctl list-timers 'affut-*'`:

```sh
sudo systemctl edit affut-collect.timer
# [Timer]
# OnCalendar=
# OnCalendar=*-*-* *:10:00
```

(the empty `OnCalendar=` removes the 3-hour rhythm before adding the new one). Stay sober with the sites
([SOURCES.md](SOURCES.md)). With Docker the rhythms are in `AFFUT_SCHEDULE` ([INSTALL.md §7](INSTALL.md#7-scheduled-tasks)).

First start:

1. Remove the former cron lines (`crontab -e`) and stop the former server, for good: the new one takes its port.
2. Point the reverse proxy at the new server ([INSTALL.md §5](INSTALL.md#5-reverse-proxy)); remove the former
   password from the Affût locations (`auth_basic off;` where the server block has one).
3. `sudo systemctl enable --now affut-web.service`, then read its log (`journalctl -u affut-web.service`): the
   bootstrap link and the `capture_members_v1` warnings (logins or profiles left without member).
4. Open the bootstrap link and sign in: the page offers to take over an existing member (`p1` or `p2`). Invite the
   other members, each invitation naming the member to claim ([INSTALL.md §6](INSTALL.md#6-first-sign-in-bootstrap-of-the-owner)).
5. Enable the timers ([INSTALL.md §4](INSTALL.md#4-installation-without-docker-systemd)).
6. `python -m appart setup status` (add `--online` to ask the server): one line per step, with what is missing. It
   covers the public URL, the sign-in, the mailbox, the search, the criteria, the region and the start (with the
   formula values still to move and the number of listings keeping frozen values).
7. Check in the page: listings, notes and statuses of each member, a capture from each member's extension.

## 9. Going back

If the new version does not do, go back to the former one:

1. Stop and disable the new services: `sudo systemctl stop 'affut-*.timer' affut-web.service`, then
   `sudo systemctl disable` the same units by name (`affut-web.service affut-jobs.timer affut-collect.timer …`).
2. Restore the databases: with nothing running, move the current files aside (`appart.db`, `dashboard.db` and their
   `-wal` and `-shm` files), then copy your backups of step 1 to the former paths, with the same owner and mode.
3. Restore the former reverse-proxy configuration and htpasswd file (`nginx -t`, reload), the crontab
   (`crontab /srv/affut-backup/crontab.txt`), and start the former server as before.
4. In each extension, go back to 0.5.x in the same folder and type the login and password again (0.6.0 erased them).

`migrate-config` never writes to the former `config.toml`. The database migrations of the new version are additive
(new tables and columns, one-time copies flagged in `meta`: nothing is dropped or renamed), so the former version can
still open the databases it left; restoring the backups returns them to their exact state. What was written after
the switch is lost on restore: members' notes, statuses, formulas and captures recorded in `dashboard.db` meanwhile,
and the listings collected meanwhile (collected again by the former version's next runs).
