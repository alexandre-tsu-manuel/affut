# Contributing

Thank you for your interest. Affût is a small project maintained by volunteers; focused contributions (a source, a
region, a fix, a test) are the easiest to take in. For a larger change, please open an issue first to discuss it.

## Repository layout

| Folder | Contents |
|---|---|
| `app/` | Collection, listings database, features, duplicates, travel times, enrichment (`python -m appart …`). |
| `web/` | FastAPI server (`dash/`) and framework-free page (`static/`). |
| `extension/` | Chrome extension (Manifest V3). |
| `data/build/`, `routing/` | Building the region data, routing engine. |
| `regions/`, `packs/` | Region presets and country-specific rules. |
| `deploy/` | Docker, systemd, nginx, Caddy. |
| `docs/` | Documentation; [ARCHITECTURE.md](ARCHITECTURE.md) describes the model and the design decisions. |

## Running the tests

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 22+.

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

The tests make **no network request** to a listing site: they read sample pages in `app/tests/fixtures/`.
Their configuration and geography are a fictional demo installation built by `scripts/make_demo_data.py` from
`scripts/demo/legacy_config.toml` (a former single-file config.toml) and `scripts/demo/reference.json`; neither is a
configuration to copy.
Continuous integration (`.github/workflows/tests.yml`) runs these four suites, the Python ones on 3.12, 3.14 and 3.15
and the JavaScript ones on Node.js 22 and 24, and starts the demo (`scripts/run_demo.sh`) to check `GET /healthz`. The
`web/` tests build the demo data in the environment of `app/`, offline: run `uv sync` in `app/` first.

Demo data set (fictional listings, no real data) to see the page without installing anything else: see the
[README](../README.md#try-it-in-2-minutes).

## Project rules

- **No secret and no personal data** in the repository: no real address, real name, real employer or identifiable
  real listing. Examples use `example.org`, generic names and public places. A sample page taken from a real site
  must be anonymised (names, phone numbers, references, photos).
- **No request to a listing site in the tests**, nor in continuous integration.
- **Text in the page**: any text that comes from a listing, a member or the server is inserted with `textContent` (or
  `setAttribute`), never with `innerHTML`.
- **Additive migrations**: tables or columns are added, never renamed or removed; an existing installation must start
  without any manual step.
- **Configuration**: a new `affut.toml` key goes into `app/appart/schema/affut.schema.json`, with its role in
  `scripts/config_reference.py`; regenerate the table in [CONFIGURATION.md](CONFIGURATION.md)
  (`cd app && uv run python ../scripts/config_reference.py --write`). A test checks that it is up to date.
- **Restraint towards the sites**: a source goes through the shared HTTP client (`app/appart/http.py`: pause per host,
  stop on a verification page) and bypasses no protection.

## Adding a source

1. A class in `app/appart/sources/`, modelled on `base.py`.
2. Anonymised sample pages in `app/tests/fixtures/` and the tests that read them.
3. A line in [SOURCES.md](SOURCES.md): what the source reads, what it requires.
4. Check for yourself that the site's terms allow what the source does; say so in the pull request.

## Adding a region

A folder `regions/<id>/region.toml` (keys described in [REGION.md](REGION.md)), tested with
`python -m appart region check` and then a full build. State the licence of each dataset.

## Pull requests

Small and focused, with the tests green. The text of the interface (web page and extension) is in French and
English, through the catalogues (see [ARCHITECTURE.md](ARCHITECTURE.md) §1.4); the documentation, code comments, log
lines and commit messages are in English. By submitting a contribution, you agree that it is published under the
project's MIT licence.
