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
- **One score per person.** Each member weights the criteria (travel, cost, space, neighbourhood, the household's own
  criteria) their own way, and every listing shows its score line by line, so you can see *why* it ranks where it
  does. A Questions tab helps each member find their formula by answering short questions; a side-by-side view puts
  two members' formulas next to each other.
- **Decide together.** Favourites and a rating per member, a shared status for each flat (to contact, contacted, visit
  planned, visited, applied, ruled out) that says who set it and when, notes the whole household reads, comparison of
  several flats line by line, and a link to share one listing.
- **See the market.** How many listings are online, how many arrive and leave each day, how long they stay up.
- **Private by design.** Sign-in through an identity provider you already use (Google, Microsoft, GitHub, GitLab, or
  your own OpenID Connect server), no passwords stored; members join by invitation, as owner, member or read-only.
- **Your own criteria.** "A bakery within walking distance", "no close vis-à-vis": say it in one sentence and your
  coding agent turns it into a criterion checked on every listing ([below](#your-criteria-not-ours)).
- **Rent or buy**, one choice per installation (buying is recent and sale listings are not fully validated, see
  below).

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
    <td width="50%"><img src="docs/img/settings-destinations.png" alt="Household settings: a destination named Bureau with its travel mode, position, role in the score, maximum travel time and the members it counts for"><br><sub>Your destinations, and who travels to each, set in the page.</sub></td>
    <td width="50%"><img src="docs/img/settings-criteria.png" alt="Household settings, Vos critères: two criteria written on the server, Boulangerie à pied (a walk to a place, no model) and Pas de vis-à-vis (listing text, then photos), each with its folder and how many listings it has answered"><br><sub>The household's own criteria, each a small folder on your server.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/members-formulas.png" alt="Questions tab seen by Bruno: the weight of each criterion, out of 100, for Bruno and for Alice side by side"><br><sub>Two members, two formulas, side by side. Nothing averages them for you.</sub></td>
    <td width="50%" align="center"><img src="docs/img/members-status.png" alt="A favourite card: its score for Alice and for Bruno, the status Visite prévue set by Bruno two days ago, a note field read by the whole household, and each member's rating" width="230"><br><sub>Who set the status, and when; one rating per member.</sub></td>
  </tr>
  <tr>
    <td width="50%" align="center" colspan="2"><img src="docs/img/phone-map.png" alt="The map on a phone, with the tab bar at the bottom" width="260"><br><sub>Works on a phone too.</sub></td>
  </tr>
</table>

## Who it is for

Affût is for a household that wants its own tool and is comfortable with a small Linux server (a VPS is enough) and
with a coding agent running on it. It is **not a hosted service**: there is nothing to sign up for, and each
installation serves one household, with its data on its own server.

## Try it in 2 minutes

The demo runs on your machine with a few hundred **fictional** listings, produced by the real processing pipeline
over three simulated weeks (rent drops, removals, history), and a household of three: Alice (owner), Bruno (member) and
Chloé (read-only), with their own formulas, favourites and statuses. You need Python 3.12+ and
[uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/alexandre-tsu-manuel/affut.git && cd affut
scripts/run_demo.sh          # or scripts/run_demo.sh 8810 for another port
```

It builds the demo data in a temporary directory (kept if you set `DEMO_DIR`), serves the page and prints its
address, by default <http://localhost:8800/>. Use exactly that address: the server refuses changes coming from any
other origin. You are Alice. To see the page as Bruno or Chloé, the script prints one line per member to paste into
the browser console before reloading (and one to come back to Alice). Ctrl-C stops the server and removes the
temporary data.

The demo needs no sign-in, and the server only accepts that mode on a local address. Listing links and photos point to
the reserved domain `example.invalid`; the pictures you see are drawn by the generator. The neighbourhood figures and
places are random and say nothing about the real towns whose names they carry. Options: `DEMO_LISTINGS`, `DEMO_SEED`
(see the head of the script).

## Install

Installation and later adjustments are done **with your coding agent running on your server**, in the cloned
repository; it has been tested with Claude Code. The procedure, [docs/INSTALL-WITH-AN-AGENT.md](docs/INSTALL-WITH-AN-AGENT.md),
is a plain document the agent follows step by step. **Configuration comes first**: it asks you the questions (address,
sign-in provider, rent or buy, search area, budget, destinations, a model or not, what matters to you), writes each
answer where it belongs and checks it before the next question. The services come after: region data, start, first
owner, scheduled tasks. At any point,

```sh
cd app && uv run python -m appart --config /etc/affut/affut.toml setup status
```

prints where the installation stands, one line per step, without changing anything. The agent asks for your
go-ahead before any root command, never displays or commits a secret, never starts collecting from a site until you
confirm you are allowed to, and never turns on the extension's automatic browsing for you.

1. Get a Linux server, a domain name pointing to it, and an account with a sign-in provider ([SSO.md](docs/SSO.md)).
2. Clone the repository on the server and start your coding agent in it.
3. Ask it: "Install Affût by following docs/INSTALL-WITH-AN-AGENT.md".
4. Do the few things that stay manual: create the sign-in application at your provider, point the DNS, type the
   secrets into the file meant for them, approve the installation of the services.

Prefer to do it by hand? [docs/INSTALL.md](docs/INSTALL.md) covers Docker (`deploy/compose.yaml`) and systemd, with
nginx and Caddy examples.

## First step after installing: talk to your assistant

Once the page opens, tell Affût what you are looking for **in your own words**, in a conversation, instead of filling
boxes: the assistant asks you the questions (rent or buy, where, budget, who commutes where), then turns each wish,
even the ones no form has a box for ("a room for the piano", "not on a busy street"), into criteria that score every
listing. It is your coding agent, running on your server, that answers you in the page.

```sh
git clone https://github.com/alexandre-tsu-manuel/affut.git && cd affut
# start Affût (see Install above), sign in as the owner, then, in the same folder:
claude "Follow prompts/assistant.md"     # or start your own coding agent and tell it: Follow prompts/assistant.md
```

Then open the page: the first-run screen opens on "Parlez à votre assistant" (also in the account menu). The agent
waits for your messages and answers them; it shows you a few real listings with its verdict before turning a
criterion on, asks before any command as root or any model call, and writes only in the installation's own criteria
folder. Tested with Claude Code; any agent that can read files and run commands will do. The conversation is for
the household's owner only and stays off until they turn it on. Optionally, `[assistant] command` in `affut.toml`
lets a server-side service start the agent for each message instead (spawned mode, off by default:
[docs/CUSTOMIZE.md](docs/CUSTOMIZE.md#talk-to-your-assistant), [docs/SECURITY.md](docs/SECURITY.md)). Prefer forms?
The first-run screen keeps a link to fill in the settings yourself.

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
timetables and map data of your region, and a web page for the household.

A language model is **optional**. It reads the text, photos and floor plans of listings to fill in what the sites
leave out and to answer the household's criteria. Three backends, pick one or none: the Claude Code command line, the
Anthropic API, or any OpenAI-compatible endpoint, a local one included (Ollama, vLLM, LM Studio). Model calls are off
by default, capped per run and per day, can be priced in advance with a dry run, and their answers are cached, so a
listing is not read twice for the same question. Without a model, everything else works, and criteria that need one
are shown as not evaluated. Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Your criteria, not ours

Affût does not ship anyone's taste. What counts is yours to say: your destinations and who travels to each, your
budget and your hard limits, which criteria matter and how much, member by member.

Beyond the built-in criteria (travel, cost, surface, outdoor space, safety, shops nearby…), a criterion of your own
starts as one sentence you tell your assistant in the page (or your coding agent in a terminal): "a bakery within ten
minutes' walk", "a room to work from home", "no close vis-à-vis". The agent writes it as a small folder on your server: a definition file, optionally a short
Python module that combines answers, and a few test cases. The criterion asks questions; the core answers them with
generic analysers that read:

- the structured fields of the listing (floor, energy rating, rooms…);
- keywords in its text;
- the places nearby (bakery, supermarket, station, park…), from your region's map data;
- and, with a model, the listing text, its photos and its floor plan.

The agent checks the folder, tries it on 20 listings without writing anything, shows you the answers and their quoted
evidence, and only then turns it on. Questions without a model cost nothing. Questions to a model are cached and
counted against the budget you set. The criterion then appears in every member's settings, with its own weight, and
in each listing's score table. Eleven worked examples are in [examples/criteria/](examples/criteria/); the format and
the commands are in [docs/CUSTOMIZE.md](docs/CUSTOMIZE.md).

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
- **French interface**, for now (the documentation is in English).
- **Buying is recent and not yet validated.** Few sources handle sales, and the reading of sale listings has not been
  checked against real ones: such listings carry a "vente : non validée" badge in the page. Which source does what,
  for renting and for buying, is in [docs/SOURCES.md](docs/SOURCES.md).
- **No school or noise data**: criteria that need them cannot be written yet.
- The extension targets Chrome and is loaded in developer mode (it is not on the Chrome Web Store).
- The Apple sign-in preset has not been tested with a real account.
- One household per installation; not meant as a service open to strangers.

## Documentation

| Document | Contents |
|---|---|
| [INSTALL-WITH-AN-AGENT.md](docs/INSTALL-WITH-AN-AGENT.md) | The procedure your coding agent follows. |
| [INSTALL.md](docs/INSTALL.md) | Manual installation, first owner, scheduled tasks, backup. |
| [SSO.md](docs/SSO.md) | Creating the sign-in application at each provider. |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Every key of `affut.toml` and the environment variables. |
| [CUSTOMIZE.md](docs/CUSTOMIZE.md) | Area, destinations, budget, rent or buy, model, the household's criteria. |
| [examples/criteria](examples/criteria/) | Eleven example criteria, one mechanism each. |
| [REGION.md](docs/REGION.md) | Building the data of your region; data licences. |
| [SOURCES.md](docs/SOURCES.md) | The listing sources, their terms, and what is validated for buying. |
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
