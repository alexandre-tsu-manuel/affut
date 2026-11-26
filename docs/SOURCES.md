# Listing sources

**Reminder.** Each user alone is responsible for complying with the terms of use of the sites they consult and with
the applicable law (see [`DISCLAIMER.md`](../DISCLAIMER.md)). A site's terms may forbid any automated collection:
read them before you enable a source, and enable only the sources you are allowed to use. Affût is not affiliated
with any of these sites.

The active sources are chosen in `affut.toml`:

```toml
[sources]
enabled = ["captures"]       # among bienici, inli, cdchabitat, jinka, mail, captures
```

The command `python -m appart collect` (a scheduled task) runs each active source, updates the history (rent drops,
withdrawals), and recomputes the features and the duplicates. `python -m appart status` shows, per source, the last
run, the counts and the last error.

## The sources

| Source | What it does | What it needs |
|---|---|---|
| `bienici` | Reads the site's public result pages (the JSON answers its pages use), town by town over the zone, then checks that a listing that disappeared has really been withdrawn. No detail page: the search already gives everything. | Nothing but the search zone (`communes_scope.json`, see [REGION.md](REGION.md)). |
| `inli` | Reads the search pages per department and the detail pages of new or changed listings (HTML). | The department mapping in the region's `[sources.inli]` (supplied for `idf`). |
| `cdchabitat` | Reads the search pages per department and the detail of the units. Does not call the addresses that the site's `robots.txt` forbids. | The region's `[sources.cdchabitat]` (supplied for `idf`). |
| `jinka` | Reads the listings of the alerts of **your** Jinka account through its API, read-only (the account is never changed). | `AFFUT_JINKA_TOKEN`: the token of your session. It expires; `status` shows its expiry date. |
| `mail` | Reads, read-only (IMAPS), a dedicated mailbox that receives the e-mail alerts of Leboncoin, SeLoger or PAP, and extracts the listings from them. Checks the sender through the `Authentication-Results` header written by the mailbox's server. See [Email alerts](#email-alerts). | `[sources.mail]` (`host`, `authserv_id`, `sites`…), `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`. A mailbox reserved for this use. |
| `captures` | Processes the pages that the members opened themselves in Chrome and that the extension copied to Affût. No network request. | The extension ([EXTENSION.md](EXTENSION.md)) and one API token per member. |

E-mail alerts and the extension are the intended way for sites that do not want automated visits: Affût then reads
only what the site sent you or what you displayed yourself.

## Email alerts

Leboncoin, SeLoger and PAP block automated access from a server. Their saved searches can send e-mail alerts
instead; the `mail` source reads those e-mails in a mailbox and stores the listings they describe. The code is
`app/appart/mail.py`.

### A dedicated mailbox

Create an address used for the alerts and nothing else, with IMAP access enabled (an app password when the provider
offers one). Affût reads every message of the configured folders: a personal mailbox would put your own mail in its
database and its `mail` folder.

Credentials come from the environment only, through the secrets file of the deployment
([`deploy/affut.env.example`](../deploy/affut.env.example), step 3):

```sh
AFFUT_IMAP_USER=alerts@example.org
AFFUT_IMAP_PASSWORD=...
```

The password is used for the IMAP `LOGIN` only, and is never logged, stored or printed; error messages mask it, and
`mail check` shows the user name masked (`a***@example.org`). The former `[sources.mail] env_file` (a `KEY=value`
file) is still read, with a deprecation warning; the environment variables win over it, variable by variable.

The server is described in `[sources.mail]` of `affut.toml` ([CONFIGURATION.md](CONFIGURATION.md)):

| Key | Default | Role |
|---|---|---|
| `host` | (required) | IMAP server, reached over TLS (IMAPS). |
| `port` | `993` | IMAPS port. |
| `tls_hostname` | `host` | Name expected in the server certificate, when it names another host than `host`. The certificate is always verified. |
| `authserv_id` | none | The server's id at the start of its `Authentication-Results` header (see the sender check below). `mail check` prints the value to copy. |
| `folders` | `["INBOX"]` | The folders read, in this order. Add the spam folder if alerts land there. |
| `sites` | `["leboncoin", "seloger", "pap"]` | The sites whose alerts you expect: each gets a run row at every poll (`status`), and `mail check` reports on each. |

The e-mails fetched are saved under `paths.mail_dir` (by default `<var_dir>/mail`), one `.eml` file per message, in
folders of mode `700` and files of mode `600`. At most 200 new messages are fetched per folder and per run; the rest
come at the next run.

### Read-only access

Affût sends only `LOGIN`, `EXAMINE` (the read-only form of `SELECT`), `UID SEARCH`, `UID FETCH … BODY.PEEK[]` and
`LOGOUT`. No flag changes (messages stay unread), nothing is moved or deleted, nothing is sent. A message is known by
its folder, the folder's `UIDVALIDITY` and its UID, so a run fetches only the messages it has not seen; the same
message found in two folders (or after a `UIDVALIDITY` reset) is stored once.

The e-mails are untrusted input. The only network connection of the mail code is the IMAP one: links are never
opened, pictures never downloaded. A tracking link whose target can be read in the link itself is decoded offline;
otherwise it is counted as opaque. A listing is accepted only when its link points to the site of the sender, and
when the receiving server did not flag the message as failing authentication: if the server's verdict (the topmost
`Authentication-Results` header, or the topmost one carrying `authserv_id` when it is set, plus the authentication
tests of `X-Spam-Status`) shows neither a DKIM or SPF pass for the site's domain nor a DMARC pass, the listings of that
message are ignored. Without any verdict in the message, nothing is rejected on this ground: set `authserv_id` so
that a header added by someone else upstream is not taken for your server's.

### Checking the mailbox: `mail check`

```sh
set -a; . deploy/affut.env; set +a        # the credentials, in the environment of the command
cd app && uv run python -m appart mail check
```

`mail check` opens the mailbox read-only and stores nothing (no file, no database row). It prints:

- the server, the masked user and where the credentials came from (environment or the deprecated `env_file`);
- per folder, the number of messages, or the error if it cannot be opened;
- the `authserv_id` values seen in the `Authentication-Results` headers, and the one configured: none (with the value
  to copy into `[sources.mail] authserv_id`), not seen in the messages read, or seen;
- the date, folder, kind and sender domain of the last 30 messages, newest first;
- per configured site, "N alerts recognised" or "no alert received: check the alert on the site";
- the number of `verification` messages (a site asking to confirm an alert or an account): open them in your own mail
  client and confirm there, never from the server.

It exits with code 1 when the connection fails or a folder cannot be opened, 0 otherwise.

### How the mail job runs

There is no separate timer for the mailbox. When `"mail"` is in `[sources] enabled`, every `collect` (every 3 hours
with the proposed schedule) polls the mailbox after the other sources and before the captures; a mailbox problem is
logged and never stops the collection. `python -m appart mail` runs the same poll by hand and prints what was fetched
per folder, the kinds of the messages processed, the listings seen, new, changed and out of scope per site, the
errors, and what needs a look (see below). It exits with code 1 when the mailbox could not be read. Two polls never
run at the same time: the second one does nothing.

A poll fetches the new messages, classifies and parses those not parsed yet, and stores the listings under the
sources `leboncoin`, `seloger` and `pap`, then recomputes their features. A listing outside the household's search
(zone, rooms, surface) is set aside as for the other sources. An alert e-mail is not a sign that a listing is still
online: listings that come from e-mails are never marked missing or withdrawn. When the same listing is also known
from a page captured by the extension, the e-mail only updates its rent (or its price, for a sale).

### Which alert e-mails are understood

A message is classified from its sender, its subject and the ad links it holds:

| Kind | Messages | What is read |
|---|---|---|
| `lbc_alert` | From `leboncoin.fr`, with ad links of the site (`/ad/<category>/<id>`, or the older `…/<id>.htm`), or an alert subject | Every ad of the e-mail, HTML or plain text: price, surface, rooms, bedrooms, town and postal code, property type, a picture; for an e-mail about a single ad, the subject fills what the body lacks. |
| `seloger_alert` | From `seloger.com`: new listings, the digest of a saved search, price drop, an agency's "exclusivités" | The ad blocks of the e-mail. Their links are opaque tracking addresses, never followed: when the e-mail does not write the ad's own address (only the price-drop alert does), the ad is identified by its picture (id `img-<key>`) until it is known under its real id. |
| `pap_alert` | From `pap.fr`, one ad per e-mail (ad addresses `…-r<digits>`) | The ad's card: price, surface, rooms, town; not the text around it, which is the site's promotion. |
| `verification` | A code, a confirmation, an account or alert creation or deletion | Nothing: shown by `mail check`, for you to confirm in your own mail client. |
| `jinka_code` | A login code or magic link from `jinka.fr` | Nothing: it is only recognised. |
| `other` | Anything else | Nothing. |

The alerts of all three sites are recognised whatever `sites` says; `sites` only decides which sites are expected and
reported on. Sale alerts are read with assumed rules: see [Sale mode of the mail alerts, captures and
Jinka](#sale-mode-of-the-mail-alerts-captures-and-jinka-not-validated).

### Setting up the alerts

On each site you want to follow, save a search with the household's criteria (zone, budget, rooms) and an e-mail alert
sent to the dedicated mailbox. **Choose the highest frequency the site offers (immediate, or "as soon as a listing is
published").** Affût only knows what the e-mails contain and reads the mailbox at each collect: an immediate alert
brings a listing in at the next run, while a daily digest can hold it back by up to a day, which matters in a market
where good flats go fast. The site often sends a confirmation e-mail first: `mail check` shows it as `verification`.
When `mail check` shows alerts for each site and you have confirmed that you may use the sources (see the reminder at
the top), add `"mail"` to `[sources] enabled`.

### Messages not understood

Nothing is lost and the mailbox is never changed:

- every message fetched is kept as its `.eml` file with a row in the database, whatever its kind;
- an alert e-mail in which no listing was recognised (an unknown layout, or every link opaque) is reported as a
  **PROBLEM** by `python -m appart mail` and `python -m appart status`, with its subject and the reason, and the run of
  its site records the error;
- an e-mail from one of the three sites classified `other` is listed as a `note` by the same commands;
- an e-mail whose sender fails the authentication check is stored, but its listings are ignored and the reason is
  recorded;
- when a parser improves, the alert e-mails without any listing are retried by the next poll on their own (the
  parser version changed). `python -m appart mail --reparse` classifies and parses again every stored e-mail, without
  any IMAP connection; `--reparse --site leboncoin` (or `seloger`, `pap`) only that site's alert e-mails.

## Renting or buying

A household that buys (`household set search.kind '"buy"'`) collects only with the sources that can read sales:
`bienici`, `jinka`, `mail` (Leboncoin, SeLoger and PAP alerts) and `captures` (Leboncoin, SeLoger and PAP pages
opened in Chrome). Every one of them reads sales from **assumed** rules, not yet checked against real pages: see
"Bien'ici sale mode: not validated" below and "Sale mode of the mail alerts, captures and Jinka". `inli` and
`cdchabitat` are social landlords: they only let, and stay « location seulement » (rent only):

- the collection skips them and says so in its log (one line per source, never an error);
- `status` lists them under "rentals only (not collected for a purchase)";
- `config check` reports them with a warning, without failing.

Rental listings already in the database are kept as they are. A household that goes back to renting finds them again.

### Bien'ici sale mode: not validated

The reading of Bien'ici sale listings has never been checked against a real answer of the site. The field names of a
sale (price without fees, fees, condo fees, property tax, number of lots, procedure, new build) are **assumed**. They
are held in a single table, `SALE_FIELDS`, at the top of `app/appart/sources/bienici.py`. Each field is read with
`.get`: a wrong name gives an unknown value, never an error or a false figure. The price itself (`price`) is the same
field as for a rental.

Until this is validated:

- the constant `SALE_VALIDATED` is `False`;
- each buying collection logs a warning;
- `status` shows "sale NOT VALIDATED" under `bienici`;
- the Réglages (settings) page says so in its buying section.

To validate it (by hand, by the owner of the installation, never by a test):

1. Open a sale search on the site in your browser. In the developer tools, Network tab, save the answer of
   `realEstateAds.json` (one page of results).
2. Anonymise it: replace addresses, references, agency names, phone numbers, photo addresses and coordinates with
   fictitious values; keep the field names and the value types. Keep only three or four listings, among them one with
   fees paid by the buyer and, if possible, one sold as a life annuity (viager) or occupied.
3. Replace `app/tests/fixtures/bienici_search_buy.json` with this answer.
4. Correct `SALE_FIELDS` (and `FEES_PAYER` for the values that name who pays the fees) after the real names. Then
   adjust the expected values of `test_bienici_sale_fields_through_the_mapping_table` (`app/tests/test_parsers.py`).
5. Set `SALE_VALIDATED` to `True`, remove the « non validée » mention from the Réglages page (`dealview.js`), and run
   `cd app && uv run pytest`.

### Sale mode of the mail alerts, captures and Jinka: NOT VALIDATED

No real sale page, sale alert e-mail or Jinka sale ad has been read yet. Everything that tells a sale from a rental,
and every sale field, is an assumption kept in **one table per site** in `app/appart/sale_rules.py` (`LEBONCOIN`,
`SELOGER`, `PAP`, `JINKA`), flagged by `SALE_VALIDATED[site] = False`:

| Site | Sale page or ad recognised by (assumed) | Sale fields read when the page states them |
|---|---|---|
| Leboncoin | ad address `/ad/ventes_immobilieres/…`, search `category=9` or `/c/ventes_immobilieres`, `category_id` 9 or the `lease_type` attribute `sell` in the page data, a « Vente » title | price; attributes `annual_charges`, `property_tax`, `nb_lots`, `agency_fees_percentage`, `immo_sell_type` (new/old, viager); labels of the description |
| SeLoger | ad address `/annonces/achat/…` or `/annonce/vente/…`, search `distributionTypes=Buy`, `rawData.distributionType` BUY/SALE, « … à vendre » | `rawData.price`, `metadata.isNewBuildProject`, `rawData.distributionSubType`, the cost lines of the ad page, labels |
| PAP | the ad address does not say its kind: the `sku` `vente-…` of its page data, a title starting with « Vente »; search `/annonce/vente-…` | price (up to 999 999 999 €), labels (« quote-part de charges », « taxe foncière », lots…) |
| Jinka | `search_type` `for_sale` / `sale` / `buy` (every ad seen so far says `for_rent`) | `price` (else `rent`), labels of the description |

The labels shared by all sites (lots, condo fees per year or per month, property tax, price without fees, fees %,
who pays the fees, procedure, VEFA / programme neuf) are `COMMON_LABELS`. The nature (viager, nue-propriété,
enchères, vendu loué, parts) is read from the text by `app/appart/buyrules.py`, as for Bien'ici.

What the code guarantees whatever the tables say:

- a sale never fills a rent column (`rent_cc`, `rent_hc`, `charges`…) and a rental never fills `price`;
- a field not found, or outside plausible bounds (`_BOUNDS`), stays unknown and the ad is kept: no exception, no
  invented value; `extra.sale.missing` lists what was not found;
- an ad of the other kind than the household's search is set aside (`scope_skips`, reason `deal:buy` or `deal:rent`),
  and a stored listing of the other kind is never overwritten;
- a page the parser does not understand is logged as an error and kept intact; it is read again by itself when the
  site's table changes (`capture_log.sale_rules`, a fingerprint of the table) or the household switches kind;
- rental pages are read exactly as before (same records, same search signatures).

While a site is not validated: each collect of a buying household logs a warning per site, `status` prints
"NOT VALIDATED" under `jinka` and in its "sale pages and alert e-mails" section, and the Réglages page shows the badge
« vente : non validée » (sale: not validated) next to `jinka`, `mail` and `captures` (with the sites concerned).

The extension needs no new code: `web/dash/capture_config.json` already matches the Leboncoin and SeLoger sale
addresses, now accepts PAP's `/annonce/vente-…` searches, and gives PAP an `autopilot.start_search_buy`. The server
serves it as `start_search` to a household that buys (`dash/capture_config.py`, `served`); the Leboncoin and SeLoger
autopilot start searches stay those of a rental, and the household's own declared searches come first anyway.

Jinka: its API does not document the kind of an ad. The `search_type` field seen in every ad says `for_rent`; a sale
is assumed to say `for_sale` (or `sale`, `buy`). If Jinka sales come out as rentals, or the reverse, correct
`JINKA["search_type"]`. An alert of the wrong kind on the Jinka account is set aside, never mixed.

#### Validating the sale mode of a site

To be done by hand by the owner of the installation, never by a test (no test or tool ever opens these sites):

1. In Chrome with the extension, open three sale pages of the site yourself: one search page, one ad with condo
   fees and property tax, and if possible a viager or a new-build programme. For the mail channel, let one sale alert
   arrive in the mailbox.
2. Run `cd app && uv run python -m appart captures --diagnose --site leboncoin` (or `seloger`, `pap`; add
   `--all-pages` to see the rental pages too, `--limit N` for more). It reads the stored captures only, writes
   nothing, and prints per page the kind found and the rule that decided it, then per ad its kind, price, the sale
   fields found, those missing, and any rent key (there must be none on a sale).
3. Where a kind, a price or a field is wrong or missing, correct that site's table in `app/appart/sale_rules.py`.
   Copy the anonymised shape of the page into a fixture under `app/tests/fixtures/sale/` (fictitious addresses,
   references, names, phones and photo addresses; keep the field names and value types) and assert it in
   `app/tests/test_sale_captures.py`.
4. Run `captures --diagnose` again: the pages are re-read with the corrected table. The next `captures` run re-reads
   the sale pages stored before by itself (their table fingerprint changed).
5. Set `SALE_VALIDATED[site] = True`, remove the site from `SALE_UNVALIDATED` in `web/static/js/deal.js` once mail,
   captures and Jinka are all validated, and run `cd app && uv run pytest`.

## Request restraint

- One request at a time per site, with a minimum pause between two requests to the same host
  (`[advanced.http] delay_seconds`, 1.5 s by default), and a maximum number of detail pages and withdrawal checks
  per run (`[advanced.collect]`).
- One collection run every few hours is enough to follow a rental market; the proposed schedule is every 3 hours.
- A source that gets a refusal or a verification page stops for that run, without working around it.
- Photos are downloaded once and kept in `var/`.

## The extension's automatic walk

The extension can also walk through a search by itself and open the listings to complete (« autopilote »). This mode
is **off by default** and requires **two declarations**:

1. The owner of the household declares, in the Réglages page, that the household has obtained the **site's
   permission** for this automated walk. <!-- to check after lot G -->
2. Each member ticks, in the settings of their extension, their own declaration for this site.

Without both, the walk button stays inactive and the extension says why. Turn this mode on only if the site expressly
allows it.

## Adding a source

The code of the sources is in `app/appart/sources/` (one class per site, `base.py` for the contract), the e-mail
parsers in `app/appart/mail.py`, those of captured pages in `app/appart/capture_parsers.py`. Every contribution of a
new source must come with anonymised sample pages in `app/tests/fixtures/`: the tests make no network request. See
[CONTRIBUTING.md](CONTRIBUTING.md).
