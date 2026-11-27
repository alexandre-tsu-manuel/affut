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

> All screenshots come from the demo mode: every listing in them is fictional, and the listing pictures are
> illustrations drawn by the demo generator.

<p align="center">
  <img src="docs/img/list-score.png" alt="The list of listings, best first, each with its illustrated photo, score ring, monthly cost and travel times; on the right, one member's score settings with a weight slider per criterion" width="100%">
  <br><sub>Best first, by your own formula. Each member has their own weights; the list re-sorts as you move a slider.</sub>
</p>

## First step after installing: talk to your assistant

Once Affût runs, you do not have to fill in boxes. Tell it **in your own words** what you are looking for, in a
conversation: the assistant asks you the questions (rent or buy, where, budget, who commutes where), then turns each
wish, even the ones no form has a box for ("a room for the piano", "not on a busy street"), into criteria that score
every listing. The assistant is **your own coding agent**, running on your server and answering you in the page.

1. [Install](#install) and start Affût, then sign in as the owner.
2. On the server, in the repository folder, launch your coding agent and tell it `Follow prompts/assistant.md`. With
   Claude Code: `claude "Follow prompts/assistant.md"`. It is tested with Claude Code; any coding agent that can run
   shell commands should work.
3. Open the page. On a new installation the owner lands on the conversation by itself ("Talk to your assistant",
   also in the account menu). It is off until the owner presses "Turn the conversation on"; then the page shows
   "Assistant connected" and you can write.

<p align="center">
  <img src="docs/img/assistant.png" alt="The first-run screen, Talk to your assistant: the status line reads Assistant connected, session open on the server; in the conversation the owner says where each of them works and the assistant answers with two destinations, then offers to write two criteria of their own; below, the message box" width="520">
  <br><sub>The conversation in the page. The replies in this screenshot come from a scripted stand-in, not from a model.</sub>
</p>

What to know:

- The agent shows you a few real listings with its verdict before it turns a criterion on, asks before any command
  as root or any model call, and writes only in the installation's own criteria folder. Only the household's owner
  sees the conversation.
- **This attached session lives as long as its terminal stays open** (and stops by itself after an hour without a
  message). Your messages wait in a queue until you start the agent again.
- If you prefer not to keep a terminal open, an optional spawned mode lets a service on the server start your agent
  for each message (`[assistant] command`, off by default):
  [docs/CUSTOMIZE.md](docs/CUSTOMIZE.md#talk-to-your-assistant), [docs/SECURITY.md](docs/SECURITY.md).
- Prefer forms? The first-run screen keeps a link to fill in the settings yourself, and the Settings page stays.

## French and English

<table>
  <tr>
    <td valign="middle">The interface speaks <strong>French and English</strong>. Each member picks their language
    in the account menu; the first visit follows the browser, and <code>[server] default_language</code> decides for
    a browser that asks for neither. What listings say and what you write (criteria, notes) is never translated.</td>
    <td width="360"><img src="docs/img/list-fr.png" alt="The same list of listings and score settings in French: Annonces, Favoris, Questions, Carte, Marché" width="360"></td>
  </tr>
</table>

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
    <td width="50%"><img src="docs/img/listing-detail.png" alt="A listing's detail: the end of its score table (each criterion with its bar and its points, then the score out of 100), the evidence behind the household's own criteria, then the Journeys section with the door-to-door trip to the centre and a map of the rail lines"><br><sub>Every listing explains its score and its door-to-door trips.</sub></td>
    <td width="50%"><img src="docs/img/compare.png" alt="Three flats side by side, scrolled to the rows: shared status, each member's favourites, then the cost rows, the best value of each row ticked on a blue background and the worst marked in pink"><br><sub>Compare flats line by line; the best value of each row stands out.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/map-dark.png" alt="Dark map of the search area with listing bubbles coloured by score, rail lines and the 30-minute driving limit around the workplace, the list of listings on the left"><br><sub>The map, here in the dark theme: scores, rail lines, the area within reach.</sub></td>
    <td width="50%"><img src="docs/img/market.png" alt="Market page: flats online, new in 7 days, observed removals, median time online and history, with three charts over time"><br><sub>The market at a glance: stock, arrivals, removals, time online.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/settings-destinations.png" alt="Household settings, Destinations: a destination named Bureau with its label, travel mode (car), position, role in the score, maximum travel time and the members it counts for"><br><sub>Your destinations, and who travels to each, set in the page.</sub></td>
    <td width="50%"><img src="docs/img/settings-criteria.png" alt="Household settings, Your criteria: two criteria written on the server, Boulangerie à pied (a walk to a place, no model) and Confort d'été (keywords and listing data), each with its folder and how many listings it has answered; their labels are in French because the household wrote them so"><br><sub>The household's own criteria, each a small folder on your server.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/img/members-formulas.png" alt="Questions tab, Together step, seen by Bruno: the weight of each criterion, out of 100, for Bruno and for Alice side by side"><br><sub>Two members, two formulas, side by side. Nothing averages them for you.</sub></td>
    <td width="50%" align="center"><img src="docs/img/members-status.png" alt="A favourite card on a phone-width screen: its score and Bruno's score, the status Visit planned set by Bruno two days ago, a note field read by the whole household, and each member's rating" width="230"><br><sub>Who set the status, and when; one rating per member.</sub></td>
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

The page opens in your browser's language, French or English; the account menu switches it. The demo needs no sign-in, and the server only accepts that mode on a local address. Listing links and photos point to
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
5. Sign in as the owner and [talk to your assistant](#first-step-after-installing-talk-to-your-assistant): your agent
   is already in the repository, and the installation procedure ends by offering to switch to the conversation.

Prefer to do it by hand? [docs/INSTALL.md](docs/INSTALL.md) covers Docker (`deploy/compose.yaml`) and systemd, with
nginx and Caddy examples.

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
- **Two languages only.** The interface is in French and English; the documentation is in English. Other languages are out of scope for now.
- **Buying is recent and not yet validated.** Few sources handle sales, and the reading of sale pages has not been
  checked against real ones: the Settings page marks the sale sources "sales: not validated" (« vente : non validée »
  in French), and `status` says so. Which source does what, for renting and for buying, is in
  [docs/SOURCES.md](docs/SOURCES.md).
- **The conversational onboarding is checked by automated tests, not by a fleet of real agents.** Its queue, its
  routes and its page are covered by the test suites and by a browser check in which a stand-in agent, with no model
  behind it, answers; no real agent or model is called by the tests. It has been tried with Claude Code; how another
  agent follows `prompts/assistant.md` is up to that agent.
- **Remote fonts and map.** By default each member's browser loads two typefaces from Google Fonts, the map library
  from cdnjs and the map tiles from OpenFreeMap. `[server] remote_fonts = false` (default `true`) stops the font
  request and uses the system fonts; details in [docs/SECURITY.md](docs/SECURITY.md).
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
