<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo/lockup-on-dark.svg">
    <img src="brand/logo/lockup.svg" alt="Affût" width="260">
  </picture>
</p>

<p align="center"><strong>Your own home-search radar: every listing in one place, each one scored by what matters to you.</strong></p>

<p align="center">
  <a href="https://github.com/alexandre-tsu-manuel/affut/actions/workflows/tests.yml"><img src="https://github.com/alexandre-tsu-manuel/affut/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
</p>

Looking for a home means ten open tabs, the same flat posted three times by three agencies, listings that were gone
before you called, and no way to line them up against what actually counts for you: the commute of each person in the
household, the real monthly cost, the neighbourhood. Affût is a self-hosted tool that does that legwork. You install
it on your own server; it gathers the listings, merges the duplicates, follows prices and removals, works out
door-to-door travel times to *your* destinations, and gives every listing a score computed with the formula of *each*
member of the household.

> The interface is in French for now (the screenshots below show it as it is). All screenshots come from the demo
> mode: every listing in them is fictional.

<p align="center">
  <img src="docs/img/list-score.png" alt="The list of listings, best first, each with its score ring, its monthly cost and its travel times; on the right, the score settings of one member with a weight slider per criterion" width="100%">
  <br><sub>Best first, by your own formula. Each member has their own weights; the list re-sorts as you move a slider.</sub>
</p>

## What it does

- **One list instead of ten tabs.** Listings come from the sources you turn on: sites your server queries, alert
  e-mails delivered to a dedicated mailbox, and pages you open yourself, copied to your server by a browser extension
  ([which sources, and on what terms](docs/SOURCES.md)).
- **Each flat once.** The same home posted on several sites, or several times on one, is merged into a single card.
  Doubtful pairs wait on a review page for a human decision.
- **Nothing goes stale quietly.** Affût keeps the history of every listing: rent drops, removal, reappearance.
  Withdrawn listings are hidden, not forgotten.
- **Travel times that mean something.** For each destination you set (work, school, family), Affût computes the trip
  on your server: public transport door to door from the timetables, walk to the station included, and car or bike.
  Each destination can count for some members only.
- **The real monthly cost.** Rent, charges and an estimate of energy from the energy rating, added up and explained.
- **One score per person.** Each member weights the criteria (travel, cost, space, neighbourhood…) their own way, and
  every listing shows its score line by line, so you can see *why* it ranks where it does. A Questions tab helps each
  member find their formula by answering short questions; a side-by-side view shows where two members agree.
- **Decide together.** Favourites per member, a status for each flat (to contact, contacted, visit planned, visited,
  applied, ruled out), comparison of several flats line by line, and a link to share one listing.
- **See the market.** How many listings are online, how many arrive and leave each day, how long they stay up.
- **Private by design.** Sign-in through an identity provider you already use (Google, Microsoft, GitHub, GitLab, or
  your own OpenID Connect server), no passwords stored; members join by invitation, as owner, member or read-only.
- **Rent or buy**, one choice per installation (buying is recent and partly validated, see below).

<table>
  <tr>
    <td width="50%"><img src="docs/img/listing-detail.png" alt="A listing's detail: the last lines of its score table, then its travel times with a map of the nearby rail line and a table of the door-to-door trip to the city centre"><br><sub>Every listing explains its score and its door-to-door trips.</sub></td>
    <td width="50%"><img src="docs/img/compare.png" alt="Three flats side by side: cost and travel rows, the best value of each row highlighted"><br><sub>Compare flats line by line; the best value of each row stands out.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/map-dark.png" alt="Dark map of the search area with listing bubbles coloured by score, rail lines and the 30-minute driving limit around the workplace"><br><sub>The map, here in the dark theme: scores, rail lines, the area within reach.</sub></td>
    <td width="50%"><img src="docs/img/market.png" alt="Market page: listings online, new listings, removals and median time online, with three charts over time"><br><sub>The market at a glance: stock, arrivals, removals, time online.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/settings-destinations.png" alt="Household settings: a destination named Travail with its travel mode, position, role in the score and maximum travel time"><br><sub>Your destinations, your budget, your criteria: all set in the page.</sub></td>
    <td width="50%" align="center"><img src="docs/img/phone-map.png" alt="The map on a phone, with the tab bar at the bottom" width="260"><br><sub>Works on a phone too.</sub></td>
  </tr>
</table>

## Who it is for

Affût is for a household that wants its own tool and is comfortable with a small Linux server (a VPS is enough) and
with a coding agent running on it. It is **not a hosted service**: there is nothing to sign up for, and each
installation serves one household, with its data on its own server.

## Try it in 2 minutes

The demo runs on your machine with a few hundred **fictional** listings, produced by the real processing pipeline
over 14 simulated days (rent drops, removals, history), and a demo household with two destinations. You need
Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/alexandre-tsu-manuel/affut.git && cd affut
cd app && uv run python ../scripts/make_demo_data.py --out ../demo && cd ..

# the demo household: set up, with a budget and the two destinations written by the generator
cat > demo/affut.toml <<'EOF'
schema = 1
[household.setup]
done = true
[household.budget]
rent_max = 2000
surface_min = 65
rooms_min = 3
[household.default_weights]
drive = 17
paris = 18
EOF
cat demo/household.toml >> demo/affut.toml

cd web
AFFUT_CONFIG=../demo/affut.toml \
AFFUT_DB=../demo/var/appart.db AFFUT_DASHBOARD_DB=../demo/var/dashboard.db \
AFFUT_DATA_DIR=../demo/data AFFUT_ROUTING_DIR=../demo/data \
AFFUT_AUTH_MODE=none \
uv run uvicorn dash.app:app --host 127.0.0.1 --port 8767
```

Then open <http://localhost:8767/>, exactly this address: the server refuses changes coming from any other origin
(`127.0.0.1` included). `AFFUT_AUTH_MODE=none` is the demo mode: no sign-in, every visitor is the household's owner,
and the server only accepts it on a local address. Listing links and photos point to the reserved domain
`example.invalid` and do not load. The neighbourhood figures and places of the demo are random and say nothing about
the real towns whose names they carry. Generator options: `--listings N`, `--seed N`, `--out DIR`.

## Install

Installation and later adjustments are done **with a coding agent running on your server**, in the cloned repository.
The procedure is a plain document the agent follows step by step: it asks you the questions (domain, sign-in
provider, search area, destinations, rent or buy, budget, what matters to you), writes the configuration, runs and
checks each step, and asks for your go-ahead before any root command. It never displays or commits a secret, never
starts collecting from a site until you confirm you are allowed to, and never turns on the extension's automatic
browsing for you. Any capable coding agent can follow it; it has been tested with Claude Code.

1. Get a Linux server, a domain name pointing to it, and an account with a sign-in provider ([SSO.md](docs/SSO.md)).
2. Clone the repository on the server and start your coding agent in it.
3. Ask it to install Affût by following [docs/INSTALL-AVEC-CLAUDE.md](docs/INSTALL-AVEC-CLAUDE.md).
4. Do the few things that stay manual: create the sign-in application at your provider, point the DNS, type the
   secrets into the file meant for them, approve the installation of the services.

Prefer to do it by hand? [docs/INSTALL.md](docs/INSTALL.md) covers Docker (`deploy/compose.yaml`) and systemd, with
nginx and Caddy examples. The documentation is in French for now.

## How it works

```mermaid
flowchart LR
  S1["Sites queried<br>by your server"] --> DB
  S2["Alert e-mails in<br>a dedicated mailbox"] --> DB
  S3["Pages you open,<br>sent by the extension"] --> DB
  DB[("Listings and their history<br>prices, removals")] --> DD["Duplicates merged"]
  DD --> TR["Door-to-door trips<br>to your destinations"]
  TR --> SC["One score per member,<br>with their own formula"]
  SC --> UI["Private page<br>shared by the household"]
```

Everything runs on your server: collection on a schedule, two SQLite databases, travel times computed from public
timetables and map data of your region, and a web page for the household. An optional language model (Claude,
through the Claude Code command line or the Anthropic API) can read the text and photos of listings to fill in what
the sites leave out; it is off by default. Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Your criteria, not ours

Affût does not ship anyone's taste. What counts is yours to say: your destinations and who travels to each, your
budget and your hard limits, which criteria matter and how much, member by member. Beyond the built-in criteria, a
household can describe its own in plain words; each one is checked against every listing, by a simple rule or, if
you turn it on, by the language model. How households describe their own criteria is being reworked right now:
[docs/PERSONNALISER.md](docs/PERSONNALISER.md) has the current state.

## Respecting the sites

You alone are responsible for respecting the terms of use of each site you use, and the applicable law. Some sites
forbid any automated collection: check before turning a source on. The extension's automatic browsing is off by
default and needs explicit declarations before it can run. Read [DISCLAIMER.md](DISCLAIMER.md). Affût is not
affiliated with any listing site.

## Project status and limits

Affût was written for one household's search and this is its first public version. Here is what to expect:

- **France first.** The sources target French sites and the neighbourhood data comes from French public datasets.
  Only an Île-de-France region preset exists; building another region is documented in
  [docs/REGION.md](docs/REGION.md).
- **French interface and documentation**, for now.
- **Buying is recent and partly validated**: few sources handle sales, and some of the reading of sale listings has
  not yet been checked against real answers. The current list, for renting and for buying, is in
  [docs/SOURCES.md](docs/SOURCES.md), and it is changing.
- The extension targets Chrome and is loaded in developer mode (it is not on the Chrome Web Store).
- The Apple sign-in preset has not been tested with a real account.
- One household per installation; not meant as a service open to strangers.

## Documentation

| Document | Contents (in French) |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | Manual installation, first owner, scheduled tasks, backup. |
| [INSTALL-AVEC-CLAUDE.md](docs/INSTALL-AVEC-CLAUDE.md) | The procedure the coding agent follows. |
| [SSO.md](docs/SSO.md) | Creating the sign-in application at each provider. |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Every key of `affut.toml` and the environment variables. |
| [PERSONNALISER.md](docs/PERSONNALISER.md) | Area, destinations, budget, rent or buy, criteria. |
| [REGION.md](docs/REGION.md) | Building the data of your region; data licences. |
| [SOURCES.md](docs/SOURCES.md) | The listing sources and their terms. |
| [EXTENSION.md](docs/EXTENSION.md) | The browser extension. |
| [SECURITY.md](docs/SECURITY.md) | Reporting a vulnerability; threat model. |
| [CONTRIBUTING.md](docs/CONTRIBUTING.md) | Tests and project rules. |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Data model and technical choices. |

Tests need no network and no real data:

```sh
cd app && uv run pytest
cd web && uv run pytest && node --test
cd extension && node --test
```

## License

MIT, see [LICENSE](LICENSE). Third-party data and software: [NOTICE](NOTICE). Disclaimer: [DISCLAIMER.md](DISCLAIMER.md).
