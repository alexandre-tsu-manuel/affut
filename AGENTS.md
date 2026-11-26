# Affût: guide for coding agents

Affût is a self-hosted tool with which a household follows the housing market of its region: it collects listings,
merges duplicates, computes travel times locally, scores each listing by criterion, and shows everything in a web
page shared by the members (SSO sign-in). This file is for any coding agent working in this repository (it follows
the cross-tool `AGENTS.md` convention); `CLAUDE.md` only points here.

## Layout

- `app/`: Python package `appart` (`python -m appart …`): collection, listings database, features, duplicates,
  travel times, model enrichment, criteria, configuration (`deploy.py`, `config.py`, `schema/`), installation state
  (`setupcli.py`). Tests in `app/tests/`, anonymised sample pages in `app/tests/fixtures/`.
- `web/`: FastAPI server (`web/dash/`) and framework-free page (`web/static/`). Tests in `web/tests/` (pytest and
  `node --test`).
- `extension/`: Chrome extension (Manifest V3) that sends captured pages to the server.
- `data/build/`, `routing/`, `regions/`, `packs/`: region data pipeline, local routing, region presets, country packs.
- `deploy/`: Docker (`compose.yaml`), systemd units, nginx and Caddy examples, `affut.env.example` (secrets).
- `affut.example.toml`: annotated example of the deployment file, in the order of the configuration steps.
- `docs/`: documentation. Data model and design decisions: `docs/ARCHITECTURE.md`. Every key of `affut.toml`:
  `docs/CONFIGURATION.md` (generated table).

## Tests

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

All three suites must be green at each commit. They need no network and no real data (the reference files and the
configuration of the tests come from `scripts/make_demo_data.py`).

## Project rules

- **No secret and no personal data in the repository.** Examples use `example.org`, `alerts@example.org`, "Alice",
  "Bruno", fictional towns. Secrets come from the environment only (`deploy/affut.env.example`); `affut.toml`, the
  filled secrets file, `secret.key` and `service.token` are ignored by git and are never added.
- **No request to a listing site, a CDN or a real model in the tests**; no real IMAP connection (use a fake mailbox
  or a fake server). Sample pages are anonymised and stored in `app/tests/fixtures/`. No absolute path in a test.
- **Page text is inserted with `textContent` (or `setAttribute`), never `innerHTML`.** Listing titles,
  descriptions, model answers and criterion evidence are untrusted content from other sites.
- **Database migrations are additive only** (new tables, new columns, one-time copies guarded by a `meta` flag).
- **New `affut.toml` key**: add it to `app/appart/schema/affut.schema.json`, give it its role (and its default when
  derived) in `scripts/config_reference.py`, then regenerate the reference:
  `cd app && uv run python ../scripts/config_reference.py --write` (a test checks `docs/CONFIGURATION.md`).
- **Language.** Markdown files, code comments and docstrings, log lines, CLI output and commit messages are written
  in English. The page, the login pages and the extension speak French and English: every visible text goes through
  the catalogues (`web/static/i18n/{fr,en}/<area>.js` with `t('<area>.<key>')` from `web/static/js/i18n.js`;
  `extension/_locales/{fr,en}/messages.json`), never a literal in the code (`web/tests/i18n_lint.test.js` fails on
  one). Keys are stable identifiers, not the French text; both languages have the same keys and placeholders
  (`web/tests/i18n.test.js`). The server returns codes the page translates, or both languages when it must write the
  text itself; what a household writes (custom criteria, notes) and what listings say are never translated.
- **Model calls** go through `appart.llm` only (backends `cli`, `api`, and an OpenAI-compatible `openai`), are
  optional (`[enrich] enabled = false` must leave every command working), capped, and announced before they are
  spent: a command that may call a model has a `--dry-run` or prints its cost first.
- **Mailbox**: read only. Only `LOGIN`, `EXAMINE`, `UID SEARCH`, `UID FETCH … BODY.PEEK[…]` and `LOGOUT` are sent.

## What the product ships

The product ships **general principles, never one household's tastes**: facts read from the listings and public
data, generic analysers (`field`, `keyword`, `poi`, and the model-backed `text`, `photos`, `plan`), the curves that
turn a fact into a score, and the framework with which an installer declares their own criteria
(`python -m appart criteria new|check|bench|sync|export`, `docs/ARCHITECTURE.md` §8).

- A judgement ("large", "pretty", "fits a double bed", "safe for a cat") is not added to the core. It becomes a
  criterion of the installation that wants it.
- An installation's own criteria live in `<criteria_dir>/<slug>/` (`criterion.toml`, optional `evaluate.py` and
  `cases.toml`), **outside the repository**, next to that installation's `affut.toml`. They and the installation's
  `criteria-wishlist.md` are never committed (`.gitignore` lists `/criteria/`, `/deploy/criteria/`,
  `criteria-wishlist.md`). The repository only holds generic examples under `examples/criteria/`.
- A local criterion module is the installer's own code: it is loaded from disk only, never by the web server, and is
  read by a human before it is activated.

## Installing, customising

- Guided installation by a coding agent on the user's server: follow
  [docs/INSTALL-WITH-AN-AGENT.md](docs/INSTALL-WITH-AN-AGENT.md), security rules included. Configuration comes
  first; `python -m appart setup status` tells at any time where the installation stands.
- Manual installation: [docs/INSTALL.md](docs/INSTALL.md).
- Adapting the search to a household (zone, destinations, budget, rent or buy, criteria):
  [docs/CUSTOMIZE.md](docs/CUSTOMIZE.md).
