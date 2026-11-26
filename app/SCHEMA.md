# Apartment-search backend: database and read layer

Database: `var/appart.db` (SQLite, WAL). Code: `app/appart/`.
Config: `app/config.toml`. Scope communes: `app/data/communes_scope.json`
(Île-de-France communes that intersect the 45-minute rush-hour driving zone, Paris excluded; rebuilt with
`uv run --group build python scripts/build_scope.py`). A new listing whose routed drive exceeds 55 minutes is not stored
(`scope_skips.reason` = `drive N min > 55`). All times are UTC, ISO 8601, `YYYY-MM-DDTHH:MM:SSZ`
(dates given by a source, such as `published_at`, are kept as the source wrote them; see "Publication date and site
refresh date" for how they are read and which one is kept).

A dashboard should use the **read layer** (last section) and never write to the database.

## Commands

Run from `app`:

| Command | Effect |
|---|---|
| `uv run python -m appart collect [--source X]` | One full run per source: search, upsert, history, removal checks, features of touched listings. Lock file `var/collect.lock` (a second run exits 0 at once). Exit 1 when every source failed. Log: `var/log/collect.log` (rotated). |
| `uv run python -m appart features --all` | Recompute the whole `features` table (and the duplicate groups, from the stored photo fingerprints). |
| `uv run python -m appart features --home` | Recompute only `features.home` (real cost, effective surface, layout, outdoor) of every listing: after a change of `[energy]` / `[surface_eff]` in config.toml. No routing call, a few seconds. |
| `uv run python -m appart adkind [--list]` | Offer or "demande de location" (section "Ad kind"): decide every listing again and write what changed in `ad_kinds` (a second, no network, no model); `--list` prints the listings that are not plain offers. `adkind --set ID offer\|wanted\|unknown-suspect\|auto [--note "…"]`: verdict set by hand (`auto` gives the listing back to the rule), then the duplicate groups are recomputed. |
| `uv run python -m appart employer [--list]` | Housing reserved through an employer-funded scheme (section "Employer scheme"): decide every listing again and write what changed in `employer_schemes` (no network, no model); `--list` prints the flagged listings. `employer --set ID reserved\|probable\|none\|auto [--note "…"]`: verdict set by hand (`none` = never flagged; `auto` gives the listing back to the rule and the sheet). |
| `uv run python -m appart enrich [--limit N] [--id ID ...] [--retry-failed] [--force] [--outdated] [--workers N]` | AI completion of the sheets with the Claude Code CLI (model `sonnet`). Never run by `collect`. Default: active listings with rent <= 2000 (rent with charges: stated, or ESTIMATED for a rent stated without charges only, see "Rent stated without charges only"), rooms >= 3, surface >= 60, not yet enriched, with something to read (`enrich.has_material`: a description of at least 80 characters, or a picture the server can open — an uploaded file for `leboncoin` / `seloger` / `pap`, a downloadable URL for the others; a listing known only from a result card or an alert e-mail waits for the capture of its ad page; not applied to `--id` nor `--outdated`), newest first, 20 per run. `--outdated`: only adds the `home` part (layout, outdoor, energy facts) to the valid sheets that lack the current `HOME_VERSION`, with a smaller call; the rest of the sheet (aesthetic score...) is kept; and rewrites the `look` part (`floor_type` + aesthetic estimate with its basis, `LOOK_VERSION`) of the valid sheets that lack it, with a text-only call (no photo: it reads the sheet's own notes on the photos), see "Floor and aesthetic estimate"; one call per missing part; every such listing unless `--limit` / `--id`. `--workers N`: N CLI calls at a time (photo downloads stay one at a time). `features.home` of the listings written is refreshed at the end. Exit 3 when stopped by a usage limit or login error. |
| `uv run python -m appart dedup [--report] [--no-fetch] [--photos-all [--photos-retry]]` | Duplicate publications, full pass: fingerprints the photos of every listing that lacks them (downloads the missing pictures, first 6 per listing, one request at a time; `--no-fetch`: photo cache only), then recomputes every group. `--report` prints each group with its evidence (photos in common, description similarity, rents), most doubtful first, then the twin-lot pairs left apart, the confirmed pairs refused by the chaining guard and the near misses, then the review: the queue of pairs to review by class and rule, the owners' decisions, a `PROBLEM` line per decision that contradicts more recent ones or names a listing that is gone, the ties a decision cut, and how often each rule was confirmed or rejected ("Review of the doubtful pairs"). `collect` does the same incrementally at its end (new / changed listings only, at most `max_photo_fetch_listings_per_run` listings downloaded per run). Then the merged galleries ("Merged gallery"): every photo of the listings that share a flat is looked at once (`photo_gallery`); plain `dedup` only reads files already here, `--photos-all` downloads every missing one (collected sites only, once; `--photos-retry`: the failed ones again), `collect` at most `gallery_fetch_photos_per_run` (150) per run. |
| `uv run python -m appart dup-cases [--pending] [--class uncertain\|near_miss\|probable ...] [--limit N] [--json]` | The duplicate pairs waiting for a review, for a reviewer who works without the dashboard (section "Review of the doubtful pairs", "Reviewer tooling"). Reads only. |
| `uv run python -m appart dup-decide <id_a> <id_b> same\|different\|lots --by claude\|p1\|p2 [--note "…"] [--dry-run]` | Record a decision about two listings and group again at once (same code path as the dashboard). Exit 1 when refused (unknown listing; `claude` against a decision of an owner), 2 on an unknown decider. `--dry-run` writes nothing. |
| `uv run python -m appart cities [--report]` | Re-resolve the commune of every stored listing (`city`, `city_raw`, `insee`) and refresh duplicate groups; no refetch, short transactions. `--report` only lists unresolved city strings. |
| `uv run python -m appart mail [--reparse]` | E-mail alert channel (section "E-mail alerts"): fetch the new messages of the mailbox (read-only IMAP), classify, parse, store the listings of `leboncoin` / `seloger`. Idempotent. `--reparse`: no IMAP connection, every stored `.eml` is classified and parsed again (after a parser change). Also run by `collect` as its last step (`"mail"` in `collect.sources`; `collect --source mail` runs it alone). Exit 1 when the mailbox could not be read. Own lock `var/mail/poll.lock`. |
| `uv run python -m appart captures --clean-photos [--apply]` | Only: finds the uploaded `gallery` files that are not pictures of their ad (section "Captured photos", "Foreign uploads"). Without `--apply` a dry run that prints the counts; with it the files are moved to `<ad folder>/rejected/` (never deleted), the indexes updated, the fingerprints and duplicate groups refreshed (no download). Takes the collect lock. The ordinary `captures` step does the same at each run (`[captures] clean_photos = false` switches that off). |
| `uv run python -m appart captures --scope-recheck [--apply] [--site S]` | Only: the stored listings of the capture sites whose now-known facts are outside the collection scope ("Scope re-check of stored listings"). Without `--apply` a dry run over the three sites (or `--site`): counts per site / rule / reason, the ids, the listings HELD (current results of the owner's declared search). With `--apply`: sets them aside for the sites of `[captures] scope_recheck_sites` (default `pap`), or for `--site`. The ordinary `captures` step does the same at each run for the configured sites. Takes the collect lock. |
| `uv run python -m appart captures [--reprocess] [--site S]` | Browser captures (section "Browser captures"): parse the captures the dashboard received and not yet processed, store / complete the listings of `leboncoin` / `seloger`, apply the scope rules, mark the captures processed, then apply the search walks and `gone` events of the extension (listings `missing` / `removed`, section "Walks and gone events"), then fingerprints and duplicate groups. No network request. Idempotent. `--reprocess`: every stored capture again (after a parser change; a higher `capture_parsers.PARSER_VERSION` does it by itself on the next run, 400 captures per run). `--site pap` (or `leboncoin` / `seloger`): only that site's captures — `--reprocess --site pap` is the targeted way to read ONE site's captures again after its parser changed, without raising `PARSER_VERSION`. Also run by `collect` (`"captures"` in `collect.sources`, after the mail; `collect --source captures` runs it alone). Takes the collect lock. Exit 1 when every capture failed. |
| `uv run python -m appart recheck [--source X] [--no-fetch] [--limit N]` | Cross-site re-check (section "Cross-site re-check"), the same step `collect` runs at its end, under the collect lock: writes the requests for the other publications of the flats that lost one, asks the collected sources again within the per-run budget (`--no-fetch`: no source is asked), closes what is settled. Prints what was requested, asked and closed. |
| `uv run python -m appart status` | Per source: last run, counts active/missing/removed, last error; Jinka token days left; mailbox: messages per kind and **the alert e-mails in which no listing was recognised** (`PROBLEM` lines); captures: received / waiting / in error, walks applied / suspect / incomplete, and **a search whose last complete walk looks incomplete** (`PROBLEM    walk …`: nothing was marked, walk that search again); per collected source, **the same photo stored on two listings that cannot be one building** (`PROBLEM    photos: …`, see "Photos: the ad's own gallery"). |
| `uv run python -m appart export-json [--out F] [--status active] [--with-raw] [--indent 1]` | The read layer as JSON. |
| `uv run python -m appart transit-build [--date YYYYMMDD]` | Door-to-door journeys (section "Door-to-door journeys to Châtelet"): GTFS of `[journeys] gtfs_dir` to `data/transit/timetable.npz` and `profiles.npz` (about 30 s). After a new GTFS download. |
| `uv run python -m appart journeys [--force]` | Recompute `features.door_to_door` of every listing, nothing else (about 1 min for 2 000 listings the first time, 1 s when the positions are cached). |

Sources: `bienici`, `inli`, `cdchabitat`, `jinka` (fetched from the sites), and `leboncoin`, `seloger` (these sites
block the server and are never requested: their listings are known from the alert e-mails, see "E-mail alerts", and
from the pages the owner's browser extension captures while he browses, see "Browser captures").

## Tables

### `listings`: one row per listing of a source

Key: `id` (integer), unique `(source, source_id)`. `source_id` is the source's own id: Bien'ici ad id,
in'li last URL segment (`PRV-<n>` or `441-<n>-<n>`), CDC Habitat lot id, Jinka ad id, Leboncoin / SeLoger ad id
(Leboncoin: the number of the ad URL, `/ad/locations/<id>`; SeLoger: the 12 letters and digits that end the ad URL,
`/annonce/location/<region>/<dept>/<city-cp>/<ID>`; `img-<picture key>` for a SeLoger ad known only from an alert
e-mail that gives no ad address, until a capture shows that ad). The same flat published twice (two sources, or twice on
one) is two rows, linked by a duplicate group (`dup_groups`, `listing_dups`, `features.dup_group`) and never merged.

Normalized fields (source data only; nothing here is derived from the description):

| Column | Type | Meaning |
|---|---|---|
| `url` | text | Public page of the listing. Jinka: `https://www.jinka.fr/ad/<uuid>`, readable without login. |
| `title` | text | Source title (built from type/rooms/surface/city for Jinka, which has none). |
| `rent_cc` | real | Monthly rent, charges included. in'li: also includes the parking rent line. Jinka: its `rent`, assumed charges included. |
| `rent_hc` | real | Rent without charges, when the source gives it or gives the charges. |
| `charges` | real | Monthly charges. |
| `charges_known` | 0/1 | 1 when `charges` was published. |
| `surface` | real | m². |
| `rooms`, `bedrooms` | int | As published. `bedrooms` is null on CDC Habitat (see `features.merged.bedrooms`). |
| `city` | text | Official commune name ("Saint-Germain-en-Laye", "Le Vésinet") when the listing is resolved to a commune; otherwise the source's string tidied (title case). Resolution order: INSEE code given by the source, point-in-commune for an exact position (or a blurred one when the stated city does not match), postal code + name, postal code alone only when a single commune has it. See `appart/communes.py`. |
| `city_raw` | text | The city exactly as the source wrote it. |
| `postal_code` | text | As published. |
| `insee` | text | Commune code, resolved with `data/communes_all.json` (every Île-de-France commune, Paris by arrondissement); null only when unresolved (`cities --report` lists those). |
| `address` | text | Street address (in'li, CDC Habitat), neighbourhood name (Jinka), usually null on Bien'ici. |
| `lat`, `lon` | real | Position given by the source. |
| `geo_precision_m` | real | 0 = exact; N = position blurred within N metres; null = city-level position or no position. Jinka: `assumed_geo_precision_m` of the config (300), because Jinka does not say. |
| `floor`, `floors_in_building` | int | 0 = ground floor. |
| `elevator`, `cellar`, `balcony`, `terrace`, `furnished`, `air_conditioning` | 0/1/null | null = not stated. in'li and CDC Habitat never state "no": they are 1 or null. Bien'ici: `furnished` null = the advertiser left the site's flag unset (about a quarter of its ads in our zones; collected since 2026-11-22, see "Origin back-fill"). |
| `parking` | text | `yes` / `no` / `unknown`. |
| `parking_rent` | real | Parking rent line (in'li). |
| `dpe`, `ges` | text | Letters A-G. |
| `year_built` | int | |
| `heating` | text | Free text of the source. |
| `exposition` | text | Free text of the source (Bien'ici), e.g. `Sud Ouest`. |
| `description` | text | Plain text. Jinka sometimes cuts it (`raw.search.description_is_truncated`). |
| `photos` | text | JSON array of URLs: the gallery of THIS ad only, as its source delivers it (see "Photos: the ad's own gallery" below). |
| `published_at` | text | The site's publication date, the EARLIEST it ever gave for this ad and never later than our first sighting (`first_seen_at`); null when the site gives none we can believe. Taken from Bien'ici `publicationDate`, Jinka `created_at`, Leboncoin `first_publication_date`, SeLoger `creationDate` (search and ad page), pap the "Publié le" date of the ad page; null for in'li and CDC Habitat. See "Publication date and site refresh date". |
| `available_at` | text | `YYYY-MM-DD` (Bien'ici). |
| `agency_name`, `reference` | text | Advertiser and its own reference. |
| `housing_category` | text | `libre` / `intermediaire` / `social` / `unknown`. Only CDC Habitat publishes it. |
| `rent_capped_hint` | text | Structured hint from the source, never from the text: `category_intermediaire`, `category_social` (CDC Habitat), `landlord_intermediate_housing` (every in'li listing: the landlord is an intermediate-housing company, the regime per listing is not published), null otherwise. Text mentions (Pinel, LLI...) are in `features.text.rent_cap`; both are combined in `features.merged.rent_capped`. |
| `property_type` | text | `flat` / `house`. |
| `origin`, `origin_id` | text | Jinka only: the site the ad was taken from (Jinka's `source`: `foncia_...`, `locservice`, `bienici`...) and that site's id (`external_id`). CDC Habitat copies: `origin` is a Jinka partner code (`jkr-wpgo5jdafcywyunxkwsx`), `agency_name` `cdc-habitat`, `origin_id` the CDC lot id (= `cdchabitat.source_id`). |
| `origin_url` | text | Jinka only: the advertiser's own page when it can be derived (ads taken from Bien'ici); Jinka does not expose it otherwise. |
| `thumbnail_url` | text | `leboncoin` / `seloger` only: one picture URL of the ad (quoted by the alert e-mail, or the first picture of a capture). Text only: the backend never fetches it. For these sources `photos` holds the site's own picture URLs when a capture gave them (empty for a listing known from e-mails only); they are for the owner's browser only: no code path downloads them (`appart/photosrc.py`). |

Bookkeeping:

| Column | Meaning |
|---|---|
| `raw_json` | JSON `{"search": <object of the search answer>, "detail": <object extracted from the detail page>}` as of the last change. HTML sources: the embedded JSON item and the fields extracted from the detail page, not the HTML. `leboncoin` / `seloger`: `mail` (alert e-mails) and / or `search`, `detail`, `capture` (browser captures, see that section). |
| `search_sig` | Hash of the search-level data; a detail page is re-read only when it changes. |
| `needs_detail` | 1 when the detail page could not be read yet (retried on the next run). |
| `detail_fetched_at` | Last successful detail read. |
| `status` | `active` / `missing` / `removed` (below). |
| `first_seen_at` | Our own first detection (not the source's publication date). |
| `last_seen_at` | Last time the source showed it (search answer, or for Jinka its ad endpoint saying "not expired"). |
| `missing_since` | Start of the first complete run in which it was absent; null while active. `leboncoin` / `seloger`: time of the first evidence of absence (the complete walk that did not list it, or the `gone` event). |
| `miss_count` | Consecutive complete runs without it. |
| `removed_at` | Set when removed: equals `missing_since` (the FIRST evidence of absence: the upper bound of the real removal time; `last_seen_at` is the lower bound). |
| `removal_evidence` | Why it is considered removed (codes below). |
| `last_check_at`, `last_check_result` | Last removal check, e.g. `alive: detail_200`, `inconclusive: detail_http_500`. |
| `first_run_id`, `last_seen_run_id`, `updated_at` | Run references; `updated_at` = last change of a normalized field. |
| `site_updated_at` | The LATEST date the site ever gave for the ad: its publication dates (a re-dated one included) and, for Leboncoin, `index_date` (the "remontée en tête" / sorting date). Never moves back. Later than `published_at` = the site re-dated or bumped the ad. Added 2026-11-22 (additive migration in `db.migrate`); not a normalized field (a change of it alone does not touch `updated_at` nor count as `changed`). |

#### Photos: the ad's own gallery

`photos` holds the pictures of the ad itself and of nothing else. Where each source takes them:

| Source | Taken from | Never taken |
|---|---|---|
| `cdchabitat` | detail page: the carousel of the lot, `div#carousel<lot id>` in `#modalResidencePresentation` (`cdchabitat.own_photos`). Fallback when no carousel carries the lot id: the carousels outside every card. Search page: the carousel of the lot's own `article.residenceCard`. | The carousels of `section.similarHousings` ("Ces logements pourraient vous intéresser"): one `article.residenceCard` per OTHER lot (other addresses, other programmes), each with its own `div#carousel<other lot id>`. |
| `inli` | detail page: `.advert-carousel img`, absolute URLs only. | Site assets inside the carousel: `/images/360-badge.svg` (the link to a virtual visit, `a.advert-carousel-3d`), `/images/placeholder.png` (ad without photo). The cards of other ads are outside the carousel. |
| `bienici` | `photos[].url` of the ad object of the JSON API. | - |
| `jinka` | `images` of the ad object (comma-joined; a proxied URL is replaced by its `url` parameter). | - |

- **Bug fixed on 2026-11-13.** `cdchabitat.parse_detail` selected every `.carousel` of the page: 61 of the 68 listings
  online (and the 6 removed ones) stored, after their own 0 to 8 photos, up to 29 photos of the 1 to 4 other lots shown
  at the bottom of the page (1472 photos stored for 74 listings, 467 real ones). The parser was fixed and the stored
  galleries rewritten from the live pages (removed lots: from the gallery of their own search card kept in `raw_json`,
  or, for 2 lots without a card, from the copy of the same lot on another site). The `photo_gallery` rows of the URLs
  taken away were deleted, the fingerprints (`photo_hashes`) and groups recomputed. in'li: 3 listings stored a site
  asset as a photo. Bien'ici and Jinka were clean (the 41 Jinka / Bien'ici copies of CDC lots hold a subset of the
  lot's own gallery).
- **A gallery that shrinks is an ordinary change**: `photos` is not a history field; `upsert_listing` replaces the list
  and the run counts the listing as `changed`. The fingerprints follow by themselves (`photohash.pending` compares the
  first photos with the URLs fingerprinted) and so does the input hash of the AI sheet (`enrich.input_hash`: the sheet
  is made again). The rows of `photo_gallery` are keyed by (listing, URL): rows of URLs a listing no longer
  shows are never displayed (`gallery.merge` reads the current `photos`) and are deleted by the next
  `gallery.refresh` (`gallery.prune`, in the dedup step of every `collect`). A detail page WITHOUT any photo leaves the stored list as it is (an empty
  list is "not stated" for `_merge` / `normalize_detail`).
- **Invariant** (`sources/base.py: foreign_photo_suspects`, printed by `status`): for each collected source, no photo
  URL is stored on two listings (not removed) that cannot be one building: more than 1 km apart once the precision of
  both positions (`geo_precision_m`) is taken off, or in two communes when a position is unknown. Lots of one programme
  share its pictures legitimately: they are neighbours (at most 340 m apart in the data of 2026-11-13) and are not
  reported. On the data before the fix: `cdchabitat` 51 listings, 175 pairs; after: none on the four sources. Not
  applied to `leboncoin` / `seloger` (positions too coarse, agencies reuse pictures: 47 pairs that mean nothing). It
  does not see a site asset shared inside one commune (the in'li badge): those are refused by the parser.

#### Publication date and site refresh date

Rule (`store.site_dates`, applied by `upsert_listing`, the single write path of every source, e-mails and captures
included):

- A site date is read by `store.site_time`: ISO with `Z` or an offset as written; WITHOUT a time zone it is Paris time
  (Leboncoin writes `2026-11-12 14:46:12` in local time: an ad captured at 13:46Z shows 14:4x); a date without time
  (pap) is the start of that day in Paris. A date before 2000 is no date (Bien'ici sends `1970-01-01T00:00:00.000Z`,
  with `userRelativeData.canSeeRealDates: false`, once an ad is older than its `thresholdDate`).
- `published_at` = the EARLIEST date given as publication date that is not after our first sighting
  (`first_seen_at`, or the time of this sighting when it is earlier: a capture processed late) plus 2 minutes of clock
  difference. It never moves forward. A site date after our first sighting is not a publication date: the site
  re-dated the ad. It is refused, and a stored value that a later-known earlier sighting shows to be after it is
  dropped (null).
- `site_updated_at` = the LATEST of every date the site gave (publication dates, refused or not, and Leboncoin
  `index_date`). It never moves back.
- A date not given (absent, null, unreadable, 1970) never erases a stored one. The strings are stored as the site
  wrote them (`dash/market.py` reads them the same way, with a one-hour margin of its own).
- `captures.combine` passes the earliest publication date of the search and ad parts of a capture listing and the
  latest date of all as `site_updated_at`; `site_updated_at` is not part of the scope-skip signature.

Why (bug found 2026-11-22: "the listing's date looks like the last time it was seen"). Until then every write replaced
`published_at` with the site's current value, and three sites re-date their ads:

| Source | What moves | Earlier value available on the site? |
|---|---|---|
| `jinka` | `created_at` (and `sendDate`, same value or later) is re-set when Jinka re-imports the ad from its origin site, for every origin (agencies, `bienici`, `locservice`, `paruvendu`...): 166 of 475 listings online had a date after our first sighting, 137 by more than a day. A few are re-set within the hour after a sighting. | No: the ad object has no other date. |
| `leboncoin` | `first_publication_date` AND `index_date` are reset to the renewal time when the ad is renewed under the same `list_id` (about 60 days after publication: 18 September became 13-18 November). 45 ads changed date across the stored captures; only 2 stored listings were hit because the ad-page part wins over the search part in `captures.combine`. `index_date` alone also moves on a bump (197 listings online have `index_date` later than the first publication). | No: only the older captures hold it. |
| `pap` | The ad page's "Publié le" date shows the re-publication date (3 ads changed across captures; 6 listings online dated after our first sighting). The JSON-LD has no `datePosted` on any captured page. | No. |
| `bienici` | `publicationDate` is replaced by 1970-01-01 once the ad passes `thresholdDate`: 21 real dates (September) had been overwritten. | No (`modificationDate` is an edit date, not used). |
| `seloger` | `creationDate` never changed across 961 captured ads (`updateDate`, an edit date, moves: kept in `facts.updated_at`, not used here). | - |

No history of `published_at` was kept (`listing_history` does not log it). Repair of 2026-11-22 (backup before it:
`var/backup/appart-before-published-fix.db`; every row written, old and new values: `var/backup/published-fix-20261122.json`):
the rule above folded over every date ever reported for each listing: the stored value, the backups of 13 and 18
November, every stored capture parsed again, `raw_json`. All listings / online only:

| Source | Restored to an earlier date | Set to null (nothing earlier known) | Earlier date found for a believed one |
|---|---|---|---|
| `jinka` | 103 / 89 | 100 / 77 | - |
| `bienici` | 21 / 19 (1970 replaced by the real September date) | 232 / 176 (1970 = no date) | - |
| `leboncoin` | 2 / 2 | - | 2 / 2 |
| `pap` | 3 / 3 | 6 / 3 | - |
| `seloger`, `inli`, `cdchabitat` | - | - | - |

`site_updated_at` was filled for every dated listing (for the nulled ones it holds the re-dated value). Effect on the
dashboard's "Marché" page (same day, same code): flats initial / new unchanged (1318 / 730); publications new 1368 ->
1371; flats with a plausible publication date on the "âge de l'annonce" clock 1792 -> 1807 (the dashboard already
ignored a date more than one hour after first sighting, so moved dates had made listings undated, not wrongly "new";
5 Jinka listings dated within that hour lost their date and stay "new" by the `watching` rule).

### `listing_history`: append-only log of changes

`(id, listing_id, run_id, changed_at, field, old_value, new_value, note)`; values are JSON-encoded.
Triggers forbid UPDATE and DELETE.

- Fields logged on change: `rent_cc`, `rent_hc`, `charges`, `surface`, `rooms`, `title`, `description`,
  `available_at`, `furnished`, `parking`, `housing_category`.
- At first sight (old value null): `status` = `active`, and `rent_cc`, `rent_hc`, `charges`, `surface` when known,
  so the price history is complete on its own.
- Removal state machine: `status` (each transition, `note` = reason), `removed_at`, `removal_evidence`
  (set on removal, back to null when the listing reappears: the episode stays readable).

### `runs`: one row per source and run

`id, source, started_at, finished_at, status (running|ok|failed), search_complete (0/1), requests,
n_seen, n_new, n_changed, n_details, n_missing, n_removed, n_reopened, n_out_of_scope, error, notes (JSON)`.

`ok` = every search page was read and the site did not block. Anything else is `failed`: what was read is
still stored, but **no listing is marked missing or removed**. A captcha / 403 / 429 answer stops the
source for the run (`error` starts with `blocked:`); nothing tries to get around it.
A non-null `error` on an `ok` run means the removal checks were cut short.

Mail sources (`leboncoin`, `seloger`): one row per site and per poll, `notes.channel = "mail"`, `requests` = messages
fetched, `n_seen` = listings named by the e-mails parsed in this poll, **`search_complete` always 0** (capture
runs too: `notes.channel = "capture"`, with `n_missing` / `n_removed` = what the walks and `gone` events of that step
changed, `notes.walks` = the walk ids applied, `notes.gone` = the number of events applied). `failed` = the
mailbox could not be read (or one of its folders); an `ok` run with an `error` = alert e-mail(s) without any listing
recognised.

### `scope_skips`: listings seen but outside the collection scope

`(source, source_id, search_sig, reason, decided_at)`. Avoids re-reading the detail page of a listing
already known to be outside the scope (other commune, fewer than 3 rooms, under 60 m², above 2200 EUR,
furnished, a room in a shared flat). A listing already in `listings` is never moved here by its source: it stays
tracked as long as its source shows it — except the listings of the capture sites set aside by the scope re-check
("Scope re-check of stored listings"): their `listings` row stays (status `removed`, `removal_evidence =
'out_of_scope'`) and a row is written here with the reason and `search_sig = 'recheck:<rule>'`. Such a row is
NOT a removal (the ad is still online): the read layer leaves it out, see that section.

### `ad_kinds`: offer of a dwelling, or the ad of someone looking for one

`(listing_id, kind, basis, reason, rule_version, decided_at)`: one row per listing, written by `features/adkind.py`
(section "Ad kind"). `kind` = `offer` | `wanted` | `unknown-suspect`; `basis` = `structured` | `text` | `ai` |
`human`; `reason` = the wording found, the model's line or its red flag (NULL for a plain offer); `decided_at` = when the verdict
last CHANGED. A listing without a row yet is decided on the fly by the read layer. Nothing is ever deleted because
of a verdict: a wanted ad keeps its row in `listings`, its history and its features.

### `employer_schemes`: housing reserved through Action Logement (2026-11-23)

`(listing_id, scheme, basis, reason, rule_version, decided_at)`: one row per FLAGGED listing (or a human verdict),
written by `features/employer.py` (section "Employer scheme"). `scheme` = `reserved` | `probable` | `none` (`none`:
human only, "never flag"); `basis` = `text` | `ai` | `human`; `reason` = the sentence of the ad in « », the
model's line or the human note. A listing without a row is not flagged; the read layer computes on the fly only
when the table does not exist.

### `capture_log`: one row per browser capture processed

`(capture_id, site, page_type, received_at, processed_at, parser_version, n_drafts, n_stored, n_out_of_scope, error,
signature, search_role)`. `signature` (added 2026-11-17, search captures only) = the search's signature;
`search_role` = `owner` | `foreign` for a search capture of a site that DECLARES the owner's search(es), NULL
otherwise ("The owner's own searches" in "Walks and gone events": a `foreign` capture stored its ads but gave no
`listing_searches` membership).
`capture_id` = `captures.id` of the dashboard database. A capture is processed again when its `parser_version` is
lower than `capture_parsers.PARSER_VERSION` (or with `captures --reprocess`). `error` = why nothing could be read
(the capture then keeps `processed_at` NULL in the dashboard database and is listed by `status` as `PROBLEM`).

### `features`: computed values, never mixed with source data

`(listing_id, computed_at, rules_version, dup_group, data)`; `data` is JSON (shape in the read-layer section).
Entirely recomputable: `uv run python -m appart features --all`. No relevance score is computed.

### `enrichments`: AI completion of the sheets (one row per listing, latest attempt)

`(listing_id, status ok|failed, model, model_resolved, prompt_version, input_hash, created_at, duration_s,
photos_given, photos_read, data, error, home_version, home_at, look_version, look_at)`. `data` is the answer validated against the JSON schema of
`appart/enrich.py` (`SCHEMA`); it is null when the attempt failed (invalid answer, timeout, unexpected tool
use): nothing of a failed answer is kept. `input_hash` covers the description and the first 6 photo URLs
(for a publication of a flat published several times whose merged gallery starts with pictures it does not show
among its own first 6: the description and those merged pictures, see "Merged gallery"):
a listing is enriched again only when one of them or `PROMPT_VERSION` changes (a failure with unchanged
input only with `--retry-failed`). `photos_read` counts the photo files the model really opened.
`home_version` = `HOME_VERSION` of the `home` part inside `data` (null: the sheet has none yet), `home_at` = when it was
written. A sheet of prompt version 2 stays valid under version 3 (`COMPATIBLE_VERSIONS`): it is completed by
`enrich --outdated`, which leaves `created_at`, `prompt_version`, `input_hash` and every other value untouched; a
failed `--outdated` call changes nothing (the listing stays outdated). Both columns are added by `db.migrate`.
`look_version` = `LOOK_VERSION` of the `floor_type` / `aesthetic` (estimate + basis) part, `look_at` = when it was written;
null on the sheets of prompt versions 2 and 3, which stay valid under version 4 and are read through a bridge until
`enrich --outdated` rewrites that part ("Floor and aesthetic estimate"). Added by `db.migrate` too.
Photos are cached under `var/photos/<listing id>/`.

### `duel_reason_jobs`: analysis of the dashboard's duel reasons

`(duel_id, text_hash, status ok|failed, created_at, model, prompt_version, mapping, result, error)`. Written by
`uv run python -m appart duel-reasons [--limit N] [--retry-failed] [-v]`, which reads the unmapped free-text
reasons of the dashboard (`GET /api/duel-reasons`), asks Sonnet (Claude Code CLI, no tool, untrusted text in a
delimited block, strict JSON schema) and writes `PUT /api/duels/{id}/mapping`. `mapping` is what was sent
(polarity +1: advantage of the chosen listing or defect of the rejected one; -1: chosen despite it, or defect
of both). `result` keeps the full answer, including `contradiction {value, explanation}` (the stated reason is
contradicted by the data) and `injection_attempt`, which the dashboard's mapping has no field for. A failed
attempt is not retried until the reason text changes. Quiet no-op when nothing is pending or the dashboard is down.

### `mail_messages`: one row per message of the alert mailbox

Written by `appart/mail.py`. The raw RFC822 message is in `var/mail/<yyyy-mm>/<id>.eml` (directories
700, files 600; `<yyyy-mm>` = month of the fetch). The mailbox itself is never modified.

| Column | Meaning |
|---|---|
| `id` | Also the name of the `.eml` file. |
| `folder`, `uidvalidity`, `uid` | IMAP identity, unique together: a message is fetched once. |
| `message_id` | `Message-ID` header. |
| `sender`, `subject`, `date` | Address of `From` (lower case), decoded subject, `Date` header in UTC (null when unreadable). |
| `auth` | What the receiving server concluded about the sender: verdicts of its `Authentication-Results` header (only the one of `mail.authserv_id`) and the authentication tests of its `X-Spam-Status`, e.g. `spf=pass(bounce.leboncoin.fr) sa=DMARC_PASS,SPF_PASS`. |
| `size`, `sha256` | Of the raw message. |
| `path` | Raw message, relative to the mail directory; null for a duplicate. |
| `fetched_at` | Our fetch time. |
| `dup_of` | Set when the same message (same bytes or same `Message-ID`) was already ingested under another UID (moved to another folder, UIDVALIDITY reset): nothing is saved or parsed twice. |
| `kind` | `lbc_alert`, `seloger_alert`, `pap_alert`, `jinka_code` (login-code mails of Jinka: classified and kept, not used yet), `verification` (codes, address confirmations), `other`. |
| `parsed_at`, `parser_version` | Last classification + parsing (null = fetched, not parsed yet: done by the next poll). |
| `n_listings` | Alerts: listings recognised in the message. **An alert with 0 is a problem** (`error` says why) and is listed by `status`. Null for the other kinds. |
| `n_stored` | Of which stored in `listings` (the rest is outside the collection scope, see `scope_skips`). |
| `error` | Why nothing was recognised (`no leboncoin ad link recognised among N links; link hosts: ...`), `not authenticated as <domain> ...`, or the exception of a failed parse. |

### `photo_hashes`, `dup_groups`, `listing_dups`: duplicate publications

- `photo_hashes (listing_id, idx, url, phash, hashed_at)`: perceptual fingerprint of the first photos of a listing
  (`idx` = position in `listings.photos`, the first `enrich.max_photos` = 6). `phash` = 64-bit difference hash
  (dHash, 16 hex digits) of the file of the photo cache (`var/photos/<listing id>/`, shared with `enrich`); null when
  the picture could not be read, is blank, or may not be downloaded. A listing is fingerprinted again when its
  photo URLs change. Only pictures of the four collected sources are ever downloaded; a listing of `leboncoin` /
  `seloger`, or one whose pictures are hosted by leboncoin / seloger / pap (`photosrc.blocked`), is never fetched.
  A `leboncoin` / `seloger` listing whose pictures were uploaded by the owner's browser is fingerprinted from those
  files: `url` is then their dashboard-relative URL (`api/capture/photo/<site>/<id>/<file>`), and the listing is
  fingerprinted again when the uploaded set changes.
- `photo_gallery (listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at)`, key
  `(listing_id, url)`: one row per photo of a listing that shares its flat with another publication ("Merged
  gallery" below), ALL its photos (up to `gallery_max_photos` = 40), not only the first 6. `url` = the photo as the
  listing displays it (its URL, or `api/capture/photo/<site>/<id>/<file>` for an uploaded file); `state`: `ok` |
  `blank` (uniform picture) | `failed` (not downloaded, too big, not an image) | `gone` (HTTP 404 / 410); `phash` =
  the same dHash as `photo_hashes`, `vhash` = the vertical one (column against the column below); `width`, `height`
  of the picture and `bytes` of its file; `generic` = 1 for a picture seen in 3 communes (logo, energy label).
  Written only by `features/gallery.py` (`refresh`); a photo is looked at once; rows are never needed by the
  duplicate detection, which keeps reading `photo_hashes`. Files: `var/photos/<listing id>/g_<sha1 of the URL, 16
  hex>.<ext>` next to the files of `enrich` (which the step reuses through `manifest.json`).
- `dup_groups (group_id, kind, n_members, created_at, updated_at)`: one row per group of two or more listings.
  `group_id` is stable: the smallest listing id when the group was formed, kept afterwards whatever joins or
  leaves (a group keeps the id most of its members had). `kind`: `same` = one flat published several times;
  `lots` = twin lots of one programme (only with `group_twin_lots = true`).
- `listing_dups (listing_id, group_id, matched_id, basis, n_photos, desc_sim, evidence, updated_at, flat_id)`: one row per
  grouped listing, with the pair that ties it to its group: `matched_id` = the other listing, `basis` =
  `origin` | `reference` | `picture` | `photos` | `contained` | `photos+description` | `description` | `facts` |
  `placeholder` | `programme` | `decision` (the pair was
  put together by a decision of the owners; `evidence.decision` = `same` | `lots`), `n_photos` = distinct photos in
  common, `desc_sim` = description similarity (null: not comparable), `evidence` = the same as JSON with `rent_gap`.
- `dup_candidates (a_id, b_id, class, rule, merged, basis, veto, n_photos, desc_sim, score, evidence, created_at,
  updated_at)`, key `(a_id, b_id)` with `a_id < b_id`: the pairs the rule is not sure about, one row per question
  (section "Review of the doubtful pairs"). `class`: `probable` | `uncertain` | `near_miss`; `rule`: what decided
  (names in that section); `merged`: how the pair stands today, `same` | `lots` | `apart`; `basis` / `veto`: the
  evidence that merged it / why the rule left it apart; `score`: review order inside a class, highest first, no
  other meaning; `evidence` (JSON): `surface`, `rooms`, `floor`, `rent`, `reference`, `agency`, `placeholder`
  (each `[a, b]`), `rent_gap`, `reference_match`, `same_commune`, `distance_m`, `photos` (fingerprints compared on
  each side), `photo_pairs` (`[[picture of a, picture of b], ...]`: addresses of the pictures in common, as in
  `photo_hashes.url`), `groups` (`[group of a, group of b]`), `note`. Recomputed with the groups (only what changed
  is written; `created_at` = when the question first appeared); a decided pair is not in it.
- `dup_decisions (id, a_id, b_id, decision, decided_by, decided_at, note, a_key, b_key, class_at, rule_at, evidence)`,
  unique `(a_id, b_id)` with `a_id < b_id`: what the owners decided about a pair, **never recomputed**. `decision`:
  `same` | `different` | `lots`; `decided_by`: dashboard profile (`p1` / `p2`); `a_key` / `b_key`:
  `source:source_id` of each listing (kept up to date; if a listing row is created again under another id, the
  decision is pointed at the row with that key); `class_at` / `rule_at` / `evidence`: class, rule and
  `dup_candidates` row of the pair when it was decided (null: a pair reported by hand). Written by the dashboard
  (`api/dups/*`, the only write of the dashboard to this database) through `appart/dupreview.py`.
- `features.dup_group` = `"dup-<group_id>"` (null when alone): what the read layer and the dashboard group on.

`dup_groups`, `listing_dups` and `dup_candidates` are recomputed (never edited by hand); `dup_decisions` is the owners' and is only read; `listing_history` and every per-publication column stay untouched.
See "Duplicate publications" below for the rule.

### `listing_searches`, `walk_log`, `gone_log`: removal tracking of `leboncoin` / `seloger` / `pap`

Written by the `captures` step (section "Walks and gone events"). All additive.

- `listing_searches (listing_id, signature, site, first_seen_at, last_seen_at, last_capture_id, n_seen, absent_since,
  absent_walk_id, left_at)`, key `(listing_id, signature)`: the searches in which a captured search page DISPLAYED the
  listing, and when (reception times of the captures). `signature` names a search whatever its page (below).
  `absent_since` / `absent_walk_id`: the first complete walk of that search that did not list it since `last_seen_at`
  (null again as soon as a later page of that search displays it); `left_at`: the listing was shown online elsewhere
  after that absence and was absent from the search again — it left that search, not the site, and that search no
  longer says anything about it (until one of its pages displays it again). Listings stored before the table existed
  are backfilled once from `raw_json.capture.search` (`meta.listing_searches_backfill`).
- `walk_log (walk_id, site, signature, walk_at, received_at, processed_at, outcome, n_ads, n_known, n_missing,
  n_removed, n_left, run_id, note, mode)`: one row per walk summary read from the dashboard database; a walk is applied
  once. `outcome`: `applied` | `suspect` (complete but implausible: nothing marked, `note` says why) | `incomplete`
  (nothing marked, `note` = the reason given by the extension or the dashboard) | `foreign` (a walk of a search
  that is not one of the owner's declared searches of that site: nothing marked, never looked at again) | `short`
  (pap: complete, but its captures hold fewer distinct exact results than the site announced: nothing marked, `note`
  gives both numbers). `complete` (added 2026-11-17, NULL in older rows) = `capture_walks.complete` as read then: a
  walk logged `incomplete` / `short` whose dashboard row says otherwise later is read again. `walk_at` = the walk's time (reception
  of its first page capture); `n_known` = listings known from that search before it. `mode` (added 2026-11-16,
  NULL in older rows): `param` (pages loaded one after the other) | `scroll` (one page view scrolled to its end, pap).
- `gone_log (gone_id, site, external_id, state, evidence, received_at, processed_at, outcome, listing_id, run_id)`: one
  row per `gone` event read from the dashboard database. `outcome`: `removed` | `unknown` (an `unknown` event: nothing
  done) | `no_listing` | `already_removed` | `seen_later` (a later page displayed the ad: the event was out of date);
  for a pap redirect to a listing page ("Redirect = evidence of removal"): `missing` (first one) | `removed`
  (confirmed) | `redirect_again` (already missing, too soon to conclude).

### `recheck_queue`: cross-site re-check requests

One row per (publication to re-check, trigger event); written by `appart/recheck.py` (section "Cross-site
re-check"), never deleted: the rows are the audit trail. Additive table (2026-11-18).

| Column | Meaning |
|---|---|
| `id` | |
| `listing_id` | the publication to re-check (`listings.id`) |
| `source` | its source when requested |
| `channel` | `server` (asked again by `collect`: bienici, inli, cdchabitat, jinka) \| `browser` (leboncoin, seloger, pap: first in `api/capture/todo`) \| `none` (uncheckable mail-only row, closed at once) |
| `group_id`, `flat_id` | `listing_dups` values when requested (audit only; the groups may change later) |
| `reason` | "une autre publication de ce logement a été retirée (`<site>`, `<jj/mm/aaaa>`)" — "n'est plus visible" when the trigger is only `missing` |
| `trigger_listing_id`, `trigger_site`, `trigger_status`, `trigger_at` | the publication that disappeared: its id, source, status then (`missing` \| `removed`) and its `missing_since` / `removed_at` |
| `requested_at` | when the request was written |
| `attempts`, `last_attempt_at`, `last_result` | server channel: checks tried and the last answer (`alive: …`, `removed: …`, `inconclusive: …`) |
| `done_at`, `outcome` | NULL = pending. Outcome: `alive: <evidence>` (asked, online) \| `alive: seen <time>` / `alive: confirmed <time>` (the normal path showed it online after the request) \| `removed: <evidence>` \| `uncheckable` \| `obsolete: …` (the trigger came back) \| `inconclusive: …` (no usable answer in `max_attempts` runs) \| `out_of_scope` |

`UNIQUE (listing_id, trigger_listing_id, trigger_status, trigger_at)`: writing the requests is idempotent; a
publication that goes `missing` then `removed` gives two events (two rows), a new episode after a reappearance a new
one. A publication is asked once whatever the number of its pending rows; they are closed together.

### `origin_fetches`: ads a Jinka row names on a collected site, read by id

One row per (origin site, its ad id); written by `appart/originfill.py` (section "Origin back-fill"), never deleted.
Additive table (2026-11-22).

| Column | Meaning |
|---|---|
| `source`, `source_id` | the origin site (a collected source: `bienici`) and its own ad id, as the Jinka row's `origin_id` names it. Key. |
| `pointer_listing_id` | the Jinka row (`listings.id`) that named it first |
| `first_tried_at`, `last_tried_at`, `attempts` | requests made for it as a new id |
| `outcome` | `found` (read on the market: handed to the normal path of the run, so it is now a `listings` row or a `scope_skips` row) \| `gone: <evidence>` (`detail_404` / `detail_410` / `onTheMarket=false`: nothing stored) \| `error: <...>` (network error, other HTTP status, unusable answer: asked again next run) \| `failed: <...>` (still an error after `origin_fill_max_attempts`) |
| `done` | 1 = never asked again as a new id (`found`, `gone`, `failed`) |

A `found` row whose listing is active or missing and that the search still does not show is read again at each run
(the "kept alive" rule of the section).

### `journey_cache`: door-to-door journeys per position

`(loc_key, version, computed_at, data)`: `loc_key` = `"lat,lon"` at 5 decimals, with `~` appended for an approximate
position (centre of a commune); `version` = service day / build time of the timetable / hash of the `[journeys]`
parameters; `data` = the `door_to_door` feature without its `approx` and `loc_basis` keys. Created on first use.
Only a cache: deleting its rows costs one minute of recomputation.

### `meta`

`schema_version`, `listing_searches_backfill`.

## Door-to-door journeys to Châtelet (`features.door_to_door`)

Code: `appart/features/gtfsroute.py` (timetable, routing), `appart/features/journeys.py` (per listing, cache),
`routing/access.py` (walking and cycling times on the local Valhalla graph). Config: `[journeys]`.
Everything runs on this machine: no coordinate is sent anywhere.

**Method.**
1. `transit-build` reads the IDFM GTFS (every operator, buses included) for ONE service day (`service_date`, a Tuesday),
   keeps the connections inside the area of `stations.json` plus a margin that leave between 06:30 and 19:00
   (1.9 million), and the walks between stops of `transfers.txt`.
2. One profile Connection Scan (CSA, all-to-one) gives, for every stop, every useful pair (be at the stop at, arrive at
   Châtelet at) of the day; a second scan does the same without any bus. Destination: the rail platforms of
   "Châtelet - Les Halles" and "Châtelet" (`target_parents`). A change costs the walk of `transfers.txt` plus
   `transfer_buffer_min`; only the arrival time is optimised, and a tie keeps the rider seated.
3. Per listing, the access stops: rail stations up to `walk_max_min` on foot, bus stops up to `bus_walk_max_min`;
   by bike, rail stations up to `bike_max_min`. Times come from Valhalla (pedestrian at `[features] walk_kmh`; bike =
   length of the cycling path at `bike_kmh`); a station is as near as the nearest of its own point and of the street
   stops of the same station; without an answer, straight line x detour factor. An APPROXIMATE position (centre of a
   commune, `city_level`) always uses the straight-line estimate: the walking graph from an arbitrary centre is noise.
4. For each door departure of a window (peak 07:00 to 09:00, off-peak 10:00 to 16:00, one departure every
   `*_step_min` = 30 seconds, taken at the middle of each step), the earliest arrival. Two times come out of them:
   - `minutes_average`: the MEAN of (arrival - door departure). The rider leaves home without looking at a timetable:
     the whole wait before the first departure counts (half the headway of a regular line; more when the gaps are
     irregular, exactly as sum(gap^2) / (2 x sum(gap)) gives), the waits of the changes are averaged the same way
     (mean over the window, not the luckiest connection), plus `boarding_margin_min` at the first stop. No cap
     (`average_wait_cap_min = 0`). When several lines or stops serve the place, each departure uses the best one, so
     the mean first wait can be shorter than that of one line alone.
   - `minutes_planned`: the MEDIAN of the journey from the latest moment one may leave for that arrival, the wait
     before it counted up to `first_wait_cap_min` (5): the rider times the first leg with the timetable in hand.
   `minutes` is the one of `[journeys] wait_mode` ("average" by default: the owner's rule of 13/11/2026);
   `minutes_lo` / `minutes_hi` are the 10th and 90th percentiles of the same per-departure times.
   Walk and ride are means over the departures too: `walk_min + wait_min + ride_min (+ access_min by bike) =
   minutes_average`. The journey stored (legs, summary) is the most frequent sequence of lines, at its median departure.
5. Bus penalty, separate and flat: `minutes` stays the timetable's; `minutes_scored` = `minutes` +
   `bus_leg_penalty_min` (3) per bus ride. The former extra for a line running less often than every 15 min
   (`bus_headway_penalty_min`) is 0: the average wait already counts infrequent lines, a positive value would count them twice.

```
door_to_door
  version, target ("Châtelet"), service_date
  access_method        valhalla | estimate | mixed (some stops routed, some estimated)
  approx               true: position = centre of the commune (or city level); the UI shows "≈", "depuis le centre de la commune"
  loc_basis            exact | blurred | city_level | commune_centroid
  walk_only            {peak, offpeak: journey | null}   on foot to any stop, buses allowed
  walk_no_bus          {peak, offpeak: journey | null}   on foot to a rail station (RER, train, tram, métro), no bus anywhere
  bike                 {peak, offpeak: journey | null}   by bike to a rail station (+ bike_lock_min), no bus
  headline             {peak, offpeak: {mode, minutes, minutes_scored, minutes_average, minutes_planned, bike_minutes} | null}
                       mode = walk_no_bus or walk_only, whichever has the lowest minutes_scored (the bus journey must
                       win by more than its penalty); bike_minutes only when the bike journey is faster than it
  bus_near             [{route_id, line, color, text, stop, dist_m, headway_peak_min, headway_offpeak_min,
                         first_departure, last_departure}]   bus lines with a stop within near_bus_m (straight line),
                       day lines only, most frequent first
journey
  minutes              door to platform at Châtelet; = minutes_average (wait_mode "average") or minutes_planned
  minutes_average, minutes_planned, minutes_lo, minutes_hi, penalty_min, minutes_scored
  access_mode (walk | bike), access_min
  walk_min             every walk (access on foot + changes); ride_min: on board; wait_min: every wait, on average
                       walk_min + wait_min + ride_min (+ access_min by bike) = minutes_average
  wait_first_min       mean wait before the first departure + margin_min (boarding margin; + bike_lock_min by bike)
  wait_transfer_min    mean wait at the changes (wait_min - wait_first_min); wait_planned_min: the wait inside minutes_planned
  transfers, bus_legs, depart, arrive ("HH:MM" of the median departure), served_share (share of the departures with a journey)
  summary              "8 min à pied → bus 272 (6 min) → RER A Trappes - Gare → Châtelet"
  legs[]               {kind: walk | bike, min, to, transfer?, path}
                       {kind: ride, mode (bus | rer | transilien | metro | tram | ter), line ("bus 272", "RER A"), short,
                        route_id, color, text, from, to, dep, arr, min, stops, path, first (true: first boarding),
                        headway_min (mean gap, in the period, between the departures of the line at `from` that later
                        call at `to`), wait_avg_min (mean wait of a random arrival for them: sum(gap^2) / (2 x sum(gap))),
                        and for a bus: headway_peak_min, headway_offpeak_min, first_departure, last_departure}
                       path: encoded polyline, precision 5 (stop to stop for a ride, straight for a walk)
```

A mode is null when fewer than `min_share_served` of the departures have a journey (no stop in reach, no service).
The slim view keeps `headline`, `approx`, and per mode `minutes`, `minutes_average`, `minutes_planned`, `minutes_scored`, `bus_legs`, `transfers`, `summary`.

**Dashboard fields** (stable names, read by the cards, the scoring, the filters, the map and the comparison):
- `paris.door` (list AND detail payloads): `{approx?: true, offpeak: P | null, peak: P | null}`,
  `P = {min, plan?, scored?, bus?, bike?, via?}`, whole minutes: `min` = headline minutes on foot, buses and every public
  transport allowed, AVERAGE WAIT INCLUDED; `plan` = the same journey with the timetable in hand (absent: same minute);
  `scored` = `min` + bus penalty (absent: no penalty); `bus` = bus rides (absent: 0); `bike` = minutes by bike to a rail
  station, average wait included (absent: none; information only, never scored); `via` = `"6 min à pied, bus 272, RER A Trappes"`
  (absent in `peak` when equal to the off-peak one). `journey.js` `doorOf(l, settings)` returns `P` with every key filled
  for the period and the `paris.wait` of the settings (`min`, `scored`), plus `avg` and `plan` whatever the setting.
- `paris.journeys` (detail payload only): the `door_to_door` object above.
- When `paris.door` is there, `paris.hubs[...]` of the LIST payload only carries `min` (the station option details stay in the detail).
- Scoring settings (per profile, defaults in `scoring.js` DEFAULTS, merged into every stored formula on load):
  `paris.wait` (`"average"` default: `min` is displayed, scored, filtered and sorted; `"planned"`: `plan`);
  `paris.bus_penalty` (`true` default: the bus penalty counts in the note); `paris.access`: always `"walk"`. Owner's decision
  of 13/11/2026: the score's "Accès Paris" is the walk + bus + public-transport time; the bike time is displayed
  ("à vélo : N min"), never scored. A stored `"walk_bike"` is reset to `"walk"` by the server at every read of the formulas
  (`userdb._formulas_walk_only`, idempotent) and by `mergeSettings` in the page. The Questions item "gare à pied / à vélo"
  (`paris_walk`) stays in the pool, worded as information ("information : hors note"): its answer only sets `paris.bike_factor`, read by the older station model alone.
  The journeys are used when Châtelet is the only destination with a weight; otherwise, and for the few listings without a
  computed journey, the older station model applies (there, `paris.bike_factor` still counts a bike option).
- `GET api/bus-lines?ids=<route_id,...>`: course of at most 40 bus lines (`data/bus_lines.geojson`).

**Limits.** Planned timetable of one weekday: no real time, no strike or works after the GTFS was published, no crowding
(a full RER A at 8:30 is not modelled), no lift or stairs time inside stations beyond `transfers.txt`. The GTFS on disk
is valid from 08/11/2026 to 10/12/2026: refresh it (data/README.md), run `transit-build`, then `journeys`. Bus times
are the timetable's, hence the penalty. Walks are OpenStreetMap paths at a flat speed. Arrival = the platform, not the street.

## Removal tracking

```
active --absent from a complete run--> missing --source confirms--------------------> removed
                                          |------still absent after 3 complete runs--> removed ("absent")
missing / removed --shown again by the source--> active
```

- Only a run with `search_complete = 1` can move a listing to `missing` or `removed`.
- `removed_at` = start time of the first complete run in which the listing was absent. The real removal
  happened between `last_seen_at` and `removed_at`.
- Each complete run asks the source about every `missing` listing (at most `max_removal_checks_per_run`).
- `removal_evidence`:

| Value | Source | Meaning |
|---|---|---|
| `onTheMarket=false` | bienici | The ad endpoint says it is off the market. |
| `detail_404`, `detail_410` | all | The ad endpoint / page no longer exists. |
| `detail_301_to_search` | cdchabitat | The lot page redirects to the search page. |
| `expired_at=<time>` | jinka | Jinka's own expiry time. |
| `absent` | bienici, inli, cdchabitat | No confirmation, but absent from 3 consecutive complete runs. `last_check_result` tells what the source answered last (e.g. `alive: onTheMarket=true` = still published but outside the search, for instance rent raised above 2200 EUR). |
| `detail_404`, `detail_410` | leboncoin, seloger, pap | The ad address answered 404 / 410 in the owner's browser (`gone` event of the extension). |
| `page_expired` | leboncoin, seloger, pap | The ad address showed the site's "this ad is no longer online" page in the owner's browser (`gone` event, wording recognised by the extension). |
| `absent_2_walks` | leboncoin, seloger, pap | **Inferred**, no confirmation: absent from two complete walks of a search that used to list it, at least 12 hours apart, and not shown by any page in between. |

- **Jinka is different**: its alert list only holds recent, non-expired ads, so an ad can leave the list
  without being withdrawn. Absence alone never changes a Jinka listing. Each ad that left the list is
  asked to Jinka's ad endpoint: `expired_at` set or 404 -> `removed`; `expired_at` null -> still `active`
  (`last_seen_at` refreshed, asked again after `recheck_hours`); no usable answer -> left untouched.
  `absent` therefore never occurs for Jinka.
- A listing that reappears goes back to `active`; `removed_at` and `removal_evidence` are cleared and
  the whole episode stays in `listing_history`.
- **`leboncoin`, `seloger`, `pap` are marked on explicit evidence only, listing by listing.** An alert
  e-mail says that an ad exists at the time it is sent; no later e-mail says that it is gone, and the site cannot be
  asked. ONE captured search page is one page of a filtered search: absence from it proves nothing. So a mail or
  capture run is never a "complete run" (`runs.search_complete` always 0) and `store.apply_removals` refuses these
  sources (`db.MAIL_SOURCES`) as a run-wide machine. Two things do count, both produced by the owner's browser
  extension and applied by the `captures` step through the evidence-based path of the same function
  (`apply_removals(only_ids=…, missing_at=…)`; rules and tables in "Walks and gone events"):
  - a **complete walk** of a search (every page from 1 to the last, in one go): a listing that a page of that search
    displayed before and that the walk does not list becomes `missing`; absent again from a complete walk of the same
    search at least 12 h later, it becomes `removed` (`absent_2_walks`, inferred);
  - a **`gone` event**: its ad address answered 404 / 410 or showed the "no longer online" page -> `removed`.
  A missing / removed listing displayed again by a later capture (search or ad page), or named again by a later alert
  e-mail, goes back to `active` like on every source. Same timestamp convention as the other sources:
  `missing_since` / `removed_at` = first evidence of absence, `last_seen_at` = last sighting.
  **A listing never displayed by a captured search page (known from alert e-mails only) is never touched by a walk**:
  it stays `active` with `missing_since`, `removed_at`, `removal_evidence` null until its own ad page is found gone.
  `last_seen_at` = the last time an alert e-mail named it or a captured page displayed it: **a reader must still treat
  an old `last_seen_at` on an `active` listing of these sources as "state unknown", not as "still online"** (no walk
  may have covered it: mail-only listing, search never walked completely, listing that left its search). The same
  flat seen on another source (same `dup_group`) follows that source's own removal tracking.
- **A flat is removed only when every publication of it is.** Removal is tracked per publication (per row, as
  above); the read layer gives the flat's own state in `dup.flat`: `status` = `active` if any publication is,
  else `missing`, else `removed`; `first_seen_at` = the earliest; `removed_at` = the latest removal, only when all
  are removed. The dashboard's counts and market statistics count flats (one per duplicate group).

## Cross-site re-check (`appart/recheck.py`, 2026-11-18)

Owner's rule: "I only want to consider a listing removed if it is removed everywhere. When a listing is removed
somewhere, the check must be launched on the other sites."

- **Trigger** (`recheck.enqueue`, state-based, idempotent, also takes any backlog): a publication that is `missing`
  or `removed`, whatever its source and evidence (never a row set aside as `out_of_scope`: its ad is online). Every
  OTHER publication of the same flat that is not removed gets a request in `recheck_queue`. Same flat = same
  `listing_dups.group_id` AND same `flat_id`: in a `lots` group the twin lots are other flats and are not asked.
- **When**: last step of every `collect` (after the sources, the mail, the captures and the duplicate groups;
  `collect.collect` → `recheck.step`), and the `recheck` command. `[recheck] enabled = false` switches the step
  of `collect` off.
- **Collected sources** (`channel` `server`: bienici, inli, cdchabitat, jinka; `recheck.run_source`): the source is
  asked with its own `check_removed` — the detail path of the normal removal machine (bienici: the ad's JSON,
  `onTheMarket`; inli: the ad page, 410; cdchabitat: the ad page, 301 to the search; jinka: the ad of the API,
  `expired_at` / 404, with the bearer token) — through the polite client of that very run (same per-host delay).
  At most `[recheck] max_per_source_per_run` (30) publications per source and run, oldest request first; no retry
  (an inconclusive answer or a network error leaves the request for the next run, closed as `inconclusive` after
  `max_attempts` = 5; `max_errors_per_run` = 3 network errors in a row, a challenge / block or a Jinka token problem
  stop the source for the run); only the sources whose own run went fine in that collect are asked. Not asked
  while its source confirmed it online on its own page (an `alive` answer of a removal check, or its detail page
  read) less than `fresh_hours` (3) ago, nor while Jinka's own `recheck_hours` spares it; a confirmation that came
  AFTER the request closes it without a request. (A place in a search answer is not counted as such a
  confirmation: asking the ad itself is the point.)
  Answer `alive` → `store.mark_seen` (confirmed sighting: `last_seen_at`; a `missing` listing is `active` again),
  `last_check_at` / `last_check_result` set, request closed. Answer `removed` → the normal machine
  (`store.apply_removals`, evidence path: `missing` then `removed`, `removed_at` = the time of the check, the
  source's own `removal_evidence`, history rows); that removal is itself a trigger. What was done is kept in
  `runs.notes.recheck` of the source's run.
- **Browser-fed sources** (`channel` `browser`: leboncoin, seloger, pap): **the server never requests these sites.**
  The dashboard reads the pending rows (`dash/capture.py`, `_recheck_state`) and puts the publication FIRST in
  `GET api/capture/todo` (`priority` 0, `recheck: true`, reason "à vérifier : retirée sur `<site>` (`<date>`)",
  see "The dashboard's side"), whether its ad page was merged before or not. The capture of its page or the `gone`
  event then follows the normal path; `recheck.settle` closes the request at the next `collect`: displayed at or
  after the request (ad page or search page: `last_seen_at`) → `alive: seen <time>`; removed → `removed:
  <evidence>`. Opened at most once per 12 h per publication (the dashboard's `RECHECK_RETRY_SECONDS`).
- **Uncheckable rows** (`recheck.uncheckable`: a row of a browser-fed site without an ad page to open — the SeLoger
  rows known from a picture of an alert e-mail only, id `img-…`, whose only address is a tracking link): the request
  is written closed, outcome `uncheckable` (`channel` `none`); the row is left as it is. Such rows never keep a flat
  "online" by themselves: see `flat_state` in the read layer.
- **Settling** (`recheck.settle`): besides the above, a pending request whose trigger publication is back online is
  closed `obsolete`.
- **Status**: `python -m appart status` prints "revérifications en attente: N" with the count per source and per
  channel, and the closed requests per outcome.
- **Semantics unchanged**: removal is tracked per publication; a card is withdrawn only when ALL its publications
  are removed (`dup.flat`), and shows the cheapest publication still online (`readlayer.choose_primary`); the
  removed publications stay in `dup.publications` with `status` `removed` and `removed_at`.

## Origin back-fill (`appart/originfill.py`, 2026-11-22)

Owner's report (card `gqchdv`, Jinka listing 2879): "You saw this flat only on Jinka, but Jinka points you to Bien'ici;
you should have seen the Bien'ici ad too, and it has many more details."

- **Cause found** (2026-11-22): the Bien'ici search sent `isFurnished: false`, which keeps only the ads stated
  unfurnished. The site's flag is tri-state (true / false / null) and a quarter of the ads leave it unset: of the 52
  Bien'ici ads that Jinka showed (rows not removed), 32 were ours and the 20 others were all on the market, in scope
  and in a resolved zone, with `isFurnished` null. CDC Habitat: the 49 Jinka copies were all ours (45 listings, 4
  scope skips): its search reads every lot of a department. No Jinka row names in'li. The sites the server never
  requests (leboncoin, seloger, pap) are left alone.
- **Search** (`bienici.Bienici.furnished_filter`): `isNotFurnished: true` (the site's own negative filter: ads stated
  unfurnished and ads with the flag unset; measured on the 9 zone batches: 452 false + 206 null, 0 true, against
  869 = 452 + 206 + 211 furnished without a filter). Same request count (11 search pages per run before and after).
  `[sources.bienici] unknown_furnished = false` sends `isFurnished: false` again. An ad stated furnished that the site
  would still return is set aside by the scope rule (`scope_skips.reason` `furnished`), as before. A listing with
  `furnished` null goes through like any other (dashboard doubt badge, AI sheet; `features.text.furnished` reads the
  text: of the 206 of 2026-11-22, the text rule read 35 as let furnished, 12 as unfurnished, 159 silent).
- **Back-fill** (`originfill.backfill`, called by `collect.run_source` right after the search of a source of
  `SERVER_ORIGINS` = `bienici`): the ids that a Jinka row (not removed, `origin` = `bienici`) names and that are
  neither a `bienici` listing nor a `bienici` scope skip nor settled in `origin_fetches` are read by id
  (`realEstateAd.json?id=`, the removal-check request, same polite client and per-host delay), oldest Jinka row
  first, at most `[sources.bienici] origin_fill_per_run` (20) requests per run (0 = off). An ad on the market is
  added to the search answer as an ordinary item: scope rules, drive limit, upsert, history, features, and at the end
  of the collect `dedup`'s `origin` basis groups it with the Jinka row. Gone at the origin (404 / 410 /
  `onTheMarket` false): recorded, never asked again. A network error or another answer: asked again on the next
  runs, given up after `origin_fill_max_attempts` (3). A block stops the back-fill for the run (noted in
  `runs.notes.origin_fill.stopped`); the search answer is stored as usual.
- **Kept alive**: a back-filled listing that the search still does not show is read again by id at each run (before
  the new ids, within the same budget) and counts as seen while Bien'ici says it is on the market; once the site says
  it is gone it is not added any more and the normal removal machine closes it (absent from the run, then its own
  removal check). Without this a back-filled ad outside the search would be closed as `absent` after 3 runs.
- **Jinka runs after Bien'ici** in a collect: the pointers read are those of the previous Jinka run (an hour old).
- **What it did**: `runs.notes.origin_fill` of the Bien'ici run (`kept`, `asked`, `found`, `gone`, `errors`,
  `waiting` = ids still to ask, `stopped`); `runs.requests` includes these requests.
- **Duplicates**: `dedup.origin_key` also reads a Jinka row copied from CDC Habitat (`origin`
  `jkr-wpgo5jdafcywyunxkwsx` or `agency_name` `cdc-habitat`) as a pointer to the `cdchabitat` lot `origin_id`
  (basis `origin`); the 45 such pairs of 2026-11-22 were already grouped by their photos.

## E-mail alerts (`leboncoin`, `seloger`)

Leboncoin and SeLoger block this server (anti-bot protection, never worked around: **no request at all** goes to
leboncoin.fr / seloger.com or their image hosts, not even to follow a link of an e-mail). The owner's saved searches
on both sites send alert e-mails to a dedicated mailbox; `appart/mail.py` reads it. Its only network connection is
IMAP over TLS to the host of `[mail]` in config.toml (credentials in `.secrets/imap.env`, never logged or copied).

1. **Poll**: `EXAMINE` (read-only select) of each folder of `mail.folders` (INBOX, Spam), `UID SEARCH ALL`,
   `UID FETCH <uid> (BODY.PEEK[])` for the UIDs not yet in `mail_messages`. No flag is set, nothing is moved or deleted.
   The certificate of the server is verified against `mail.tls_hostname` (it names `example.org`, not the mail host).
2. **Classify** (`classify`): Jinka sender -> `jinka_code` when the subject speaks of a code / connection; a sender of
   a site whose message holds ad links of that site -> its alert kind, whatever the subject; else a verification
   subject (code, confirm, activation, welcome...) -> `verification`; else an alert-like subject from a site sender
   -> its alert kind (it will then be an alert **without listing**: reported); else `other`.
3. **Parse**: `parse(kind, message) -> list[ListingDraft]` (`site, external_id, url, title, price, price_basis,
   surface, rooms, bedrooms, city, postal_code, property_type, thumbnail, snippet, district, agency`). A site parser can be registered in
   `mail.PARSERS[kind]`; without one the generic machinery is used:
   - every `<a href>` is resolved to an ad **offline** (`resolve_ad`): the link itself, or a URL carried inside it
     (query value, fragment, base64 path segment, URL appended to the path; up to 3 levels). The canonical URL is
     `https://<site host><path>`: query and fragment (tracking parameters) are dropped. A wrapper whose target is not
     readable in the link (opaque token) cannot be resolved without a request: it is counted in the error text.
   - the block of an ad = the largest element that contains its links and no link to another ad; price, surface,
     rooms, bedrooms, city / postal code and house / flat are read from its text lines with regular expressions, the
     title from the link text, the thumbnail from its first picture that is not a logo / pixel. A message with a
     single ad also uses its subject. Plain-text messages: the lines before each ad link.
4. **Store**: the drafts of one poll are merged per ad (a later e-mail completes / overrides an earlier one) and go
   through `store.upsert_listing` like any search result: scope check (`scope_skips`; an unknown commune, surface or
   number of rooms does not exclude), commune resolution, history, then features. What the e-mail does not say stays
   null (no position: `features.location.basis` is city-level). A later e-mail naming a known ad (price drop) updates
   it and its history. A listing is accepted only with a link to the sender's own site, and only when the receiving
   server does not say the message fails authentication for that site (`auth`; refused messages are reported).
5. `--reparse` re-reads every stored `.eml`: listings that gain nothing are left untouched (`last_seen_at` included);
   a listing found only now gets `first_seen_at` = the fetch time of its e-mail. Raising `mail.PARSER_VERSION` makes
   the next poll retry the alerts that gave nothing.

Field mapping (ASSUMPTIONS until real alerts are seen): `price` -> `rent_cc` unless the e-mail says "HC" / "hors
charges" (then `rent_hc`); `charges_known` 0; `snippet` -> `description` (a cut text, at most 500 characters);
`thumbnail` -> `thumbnail_url`; `district` -> `address`; `agency` -> `agency_name`; `raw_json` = `{"mail": {"mail_ids": [...], "draft": {...}}}`.

**SeLoger alerts are real since 2026-11-12** (parser `mail.parse_seloger`, `PARSER_VERSION` 3; four messages seen:
"N nouvelles annonces", the digest "N annonces correspondant à votre recherche", "Baisse de prix", and a partner
agency's "exclusivité", all from
`annonces@alertes.seloger.com`, SPF pass on `bounce.by.seloger.com`, DKIM valid and aligned, DMARC pass):

- Every visible link is `https://click.by.seloger.com/?qs=<opaque token>` (click tracking, one token per link and
  recipient): the ad cannot be resolved from it without a request, which is never made.
- One block per ad; its anchors are named `ad<part><i>_<n>` (`adimage1_3`, `adprice1_3`, `adtype1_3`,
  `adcriteria1_3`, `adlocation1_3`, `adbutton1_3`; no suffix when the message holds one ad; `adpricechange<i>_<n>`
  = the former price, struck through, in a price-drop alert). The digest (campaign `…-ALI-RESENDING`, up to 10 ads,
  promotional blocks between them) has the same blocks, but its names end with `&ssa_id=<id of the saved search>`
  (`adprice1_10&ssa_id=…`): anything after `&` in the name is ignored. `<n>` and the subject announce the number of
  ads: fewer blocks read than announced is written in `mail_messages.error` ("3 ad block(s) found, 10 announced"):
  - `adprice`: `1 450 €/mois` followed by `charges comprises`, or by `plus charges` (seen in the digest: the rent
    **without** charges, `price_basis` = `hc` -> `rent_hc`). On a listing a capture already completed with a single
    rent "with charges" (often the capture's own assumption), such a `plus charges` rent is not written;
    `charges comprises` in the new-ad and partner alerts: **the alert price is the rent with charges, stated**
    (`price_basis` = `cc`). The price-drop alert shows the new price without any label (stored as `rent_cc` like
    every unlabelled price, the documented assumption);
  - `adtype`: the ad's title (sometimes the raw word `APARTMENT`); `adcriteria`: `4 pièces · 77,08 m²`;
    `adlocation`: `<district>, <city> (<postal code>)` (district optional);
  - the picture is the `background` of the `<td>` around `adimage`:
    `https://cdnihddipa.cloudimg.io/<a>/<b>/<c>/<d>/<picture key>.jpg?ci_seal=…&h=…&w=…` (never fetched).
- The ad's own address (`https://www.seloger.com/annonce/location/<region>/<dept>/<city-cp>/<ID>?utm_…&utm_term=<i>_<n>`)
  is written only by the price-drop alert, inside a conditional comment for Outlook. Otherwise the ad is
  identified by its picture: `source_id` = `img-<picture key>`, `url` = the click address (for the owner's browser).
  `mail.resolve_placeholder` and `captures._adopt_placeholder` join the two worlds: when a captured ad's gallery
  holds that picture, the e-mail's row takes the ad's real id and address (one row, history kept), and a later
  e-mail about the same picture updates that row. An e-mail about a listing already completed by a capture only
  moves its rent. The join is made at ingest too (`resolve_placeholder`: the picture key is looked up in `photos` /
  `thumbnail_url` of the ads with a real id), so an ad captured first gets no second row. Limits: a search capture
  keeps about 3 pictures per ad, so an e-mail picture outside them is not recognised (placeholder row, linked later
  by a duplicate group at best); and `_adopt_placeholder` only acts when the captured ad is new: a placeholder is
  not folded into a row that already exists under the real id. Both cases end in the duplicate rule, which never
  deletes a row: a placeholder and a row of the same site whose pictures hold its picture key are one group
  (evidence `picture`), and a placeholder that merely has the facts of another listing is proposed for review
  (`placeholder:facts`, "Review of the doubtful pairs").
- No real ad id anywhere in the digest / new-ad / partner alerts (checked: image paths = picture key only, `alt`
  empty, Outlook comments = `v:image` of the same picture, no `data-*` attribute, text part = the same click links).
- Kept from the e-mail: price and its basis, surface, rooms, bedrooms, city, postal code, district (`address`),
  title, picture URL (`thumbnail_url`), and the agency (`agency_name`) of a partner alert, named by its subject
  ("<agency> vous adresse ses dernières exclusivités"). Nothing else is in the message (no description, no date, no
  bedrooms, no agency in the other alerts, no floor, no DPE).

**No real Leboncoin alert e-mail has arrived yet** (state on 2026-11-12): its link patterns are still hypotheses,
Leboncoin `/ad/<category>/<id>` (and the older `/<category>/<id>.htm`), PAP `/annonces/<slug>-r<id>`. Structural
notes from the other real messages received so far (address confirmations and verification codes, no content kept
here):

- Leboncoin transactional mail: sender `no.reply@leboncoin.fr`, envelope sender under `bounce.leboncoin.fr` (SPF pass,
  DMARC pass, DKIM signature seen as invalid by the server), HTML + text parts, links written directly
  (`www.leboncoin.fr`, no click-tracking wrapper), pictures on `img8.leboncoin.fr`.
- SeLoger transactional mail: sender under `signin.seloger.com` (sent through Amazon SES; SPF pass on
  `mail.signin.seloger.com`, DKIM valid and aligned), HTML + text parts, direct links (`www.seloger.com`,
  `signin.seloger.com`), pictures on `image.by.seloger.com`.
- The receiving server writes `Authentication-Results: example.org; spf=<verdict> smtp.mailfrom=<domain>` (no DKIM
  verdict there) and SpamAssassin's `X-Spam-Status` (`DKIM_VALID_AU`, `DMARC_PASS`, `SPF_PASS`...).

Alert e-mails may be sent by another system than these transactional ones (other sender address, tracked links).

**PAP alerts (`parse_pap`, written on the 14 real alerts of 2026-11-16 / 17; `PARSER_VERSION` 6; fixture
`tests/fixtures/mail/pap_alert_real.eml`, anonymised).** ONE ad per e-mail, sent within minutes of its publication.
Sender `users-alertes@pap.fr` (SPF pass, DKIM valid and aligned, DMARC pass), subject `Alerte email : Appartement
4 pièces Poissy (78300)` / `Alerte email : Maison Pontoise (95)`, a text part and an HTML part.

- **Link: direct**, no click-tracking wrapper: `https://www.pap.fr/annonces/-r<digits>?a=<alert id>&email=…&md5=…&utm_*`
  — no slug, and a personal query that is dropped: `url` = `https://www.pap.fr/annonces/-r<digits>`, `source_id` =
  `r<digits>` (the id of the page address: a capture of the same ad completes the row and brings the address with its
  slug). Never followed.
- **Card** (the table around the ad's two links): a picture (`cdn.pap.fr/photos/pap/<aa>/<bb>/<32 hex>/<x>-p5.jpg`,
  or the older `static.pap.fr/photos/<ref>.thumb.jpg`; sometimes none) -> `thumbnail_url` (text only), then three
  lines: `Location appartement · Poissy (78300)` (kind; commune with its postal code, or with the department alone:
  `Pontoise (95)`), `1.850 € / mois`, `4 pièces · 90 m²`; an optional badge `Annonce Exclusive` (not stored).
  `title` = `Appartement 4 pièces 90 m²` (the wording of a result card).
- **Price basis: not stated** ("/ mois" and nothing about the charges): stored as `rent_cc`, the flagged assumption of
  every alert (`draft.price_basis` NULL).
- **Not in the e-mail**: the text of the ad, bedrooms, floor, DPE, position. No `description` is stored: the lines
  around the card (the search's criteria, "Accès Prioritaire", the webinar) are the site's own promotion. The generic
  parser used until 2026-11-17 stored them as `description` and the banner "Votre recherche sur pap.fr" as `title`;
  `mail --reparse` corrected the titles, a `description` already written is only replaced when a capture brings the
  ad's own text (`upsert_listing` never erases a field).
- The text part says the same four lines and the link; it is read when the HTML gives nothing. A PAP message of
  another shape goes through the generic parser.

Messages received when the owner set the alert up (none lists an ad):

| subject | header `X-Type-Envoi` | kind | content |
|---|---|---|---|
| `Création de votre alerte e-mail` (x2) | `pap/alerte-creation` | `verification` | the criteria in one line, "Il y a actuellement N annonces", ONE link to the search (`https://www.pap.fr/annonce/location-appartement-maison-…-g101g102g103-a-partir-du-2-pieces-…?a=<alert id>&utm_…`) and one link to delete the alert (`/utilisateur/alertes?email=…&md5=…`) |
| `Suppression de votre alerte e-mail` | `pap/alerte-suppression` | `verification` | no link |
| `Créez votre compte sur PAP.fr`, `Création de votre compte` | `pap/utilisateur-signup`, `pap/utilisateur-welcome` | `other`, `verification` | account links |

These are written directly too (`www.pap.fr`, `utm_*` parameters). A confirmation that an alert was created /
deleted is classified `verification` (`VERIFICATION_RE`; it was first taken for an alert without listing:
`mail.PARSER_VERSION` 4 and 5), unless it holds ad links of its own site. `"pap"` is in `[mail] sites` (one `runs` row
per poll).

## Ad kind: offers and "demandes de location"

Some Leboncoin ads are posted by people LOOKING FOR a dwelling ("Recherche maison à louer", no picture, the "rent"
is their budget). They are kept in the database and left out of everything derived.

**Verdict** (`features/adkind.py` `resolve`, first that applies):

1. `structured`: the site's own field says demand (Leboncoin `ad_type` in `raw_json.search` / `raw_json.detail`).
   An `ad_type` of `offer` proves nothing: on 2026-11-13 the 5 347 ad objects of the captures were ALL `offer`, the 14
   wanted ads included (people post their search in the offers).
2. `ai`: `home.ad_kind` of the AI sheet when it says `offer` or `wanted` (it overrides the text rule both ways;
   `unknown` or a sheet without the key leaves the text rule). The field was added to the `home` part of the sheet
   WITHOUT a new `PROMPT_VERSION` / `HOME_VERSION` and is not required by the schema: sheets written before do not
   have it, nothing is enriched again for it.
3. `ai` again: the `red_flags` of the AI sheet (`adkind.red_flag_kind`, since 2026-11-13, `rule_version` 2), read
   when `home.ad_kind` is absent or `unknown`. The model reads the photos, so a search request written INSIDE a
   photo shows up there even on a sheet older than `home.ad_kind` (listing 1277: "Fausse annonce : c'est une demande
   de location, pas une offre", evidence quoting photo 2). Each flag is read as `flag — evidence`, which is also the
   stored `reason` (200 characters):
   - `wanted`: a flag states a search request: "demande de location", "pas une offre" / "non offre de location",
     "annonce de recherche", "recherche de logement", "en recherche d'un appartement", "cherche un logement",
     "recherche … à louer" (not after "pas", "aucune", "sans"; "vous recherchez" is not matched).
   - `unknown-suspect`: a flag says the photos show no dwelling at all ("photos qui ne sont pas celles d'un
     logement", "texte sur fond noir", "images de texte"); or a flag quotes a text that sends the reader to a photo
     ("voir photo", "informations sur la seconde photo") AND another says that no photo shows the dwelling ("aucune
     photo du logement"). Such a doubt never weakens a `wanted` of the text rule.
   - nothing (the text rule decides): every other flag, the scam flags included ("annonce possiblement
     frauduleuse", "prix anormalement bas", "arnaque", "photos … pas celles DU logement", money before the visit),
     "la recherche vise du non meublé", "recherche locataire". Fraud is another concern.
4. `text`: `textrules.ad_kind(title, description)` (not part of `features.text`):
   - `wanted`: a seeker says he looks for a DWELLING, in the first person anywhere ("je recherche une maison", "nous
     sommes à la recherche d'un T3") or as the first words of a sentence ("Recherche maison à louer", "Cherche
     maison ou app", "Famille recherche T3 ou T4", "Couple sérieux … cherche T3") — in the TITLE, or in the
     description of a text without offer wording; "agence recherche pour ses clients …" in a title.
   - `unknown-suspect`: seeker wording in the description of a text that also reads like an offer ("dépôt de
     garantie", "honoraires", "comprenant", "DPE", "nous vous proposons"…); "recherchons pour nos clients" in a
     description (agency boilerplate at the end of real offers); a housing exchange ("échange de logement");
     "notre budget", "budget max", "étudie toute proposition" alone; a description of at most 300 characters that
     only sends the reader to a photo ("Merci de prendre connaissance des informations sur la seconde photo", "voir
     photo", "tout est indiqué sur les photos") and says nothing of a dwelling (no number of two digits, no room,
     rent, floor, equipment or availability word, no offer wording): the real text is inside the photo, the badge
     stays until the sheet has read it. Never `wanted` on its own.
   - never matched: an owner looking for a TENANT ("recherche locataire sérieux", "nous recherchons un locataire",
     "je recherche profils sérieux"), the reader described in an offer ("idéal pour une famille à la recherche d'un
     logement", "pour ceux qui recherchent un logement", "personne recherchant le calme"), the second person
     ("Vous recherchez un appartement ?", "à la recherche d'un bien ? contactez-nous"), "quartier recherché", "je
     cherche à louer mon appartement".
5. `human`: `adkind --set` writes a row that no recompute touches. In the dashboard a doubtful ad is discarded like
   any other listing (status "écarté"); there is no other interface.

**When**: `store.upsert_listing` decides every listing it stores (collection, browser captures, alert e-mails: a
search card whose title says it is classified before it is ever proposed for completion; a title that says nothing
is classified when the ad page brings the description), and `enrich.store` / `store_home` decide again when a sheet
is written. `adkind` (command) decides everything again.

**Effect of `wanted`** — the listing is not shown and not counted, by:

- the read layer: `load_listings` / `export` / `export_slim` leave it out unless `include_wanted=True` (so the
  dashboard's list, map, counts, Marché statistics and to-complete list `api/capture/todo`, which all read
  `load_listings`, never see it); `source_status` counts it apart (`wanted`, not in `counts`) and `status` prints
  "demandes de location écartées: N" under the source; `get_listing(id)` still returns it;
- the duplicate detection (`dedup.load_listings`: no group, no candidate pair, no review case);
- the enrichment selection (`enrich.select_listings`, except an explicit `--id`), the photo fingerprints
  (`photohash.pending`) and the gallery downloads (`gallery` targets of active listings): no model call, no download.

`unknown-suspect` changes nothing but the card: badge "demande de location ?" (the web adapter sends `ad_kind` in
the slim list only when it is not `offer`). It stays in the enrichment selection, so its sheet decides at the next
enrichment: `home.ad_kind` or a red flag makes it `wanted` (it then leaves everything, as above) or `offer`.

The verdict is STORED (`ad_kinds`), not evaluated at read time: the read layer only reads the row, and computes
with the code it has loaded only for a listing without a row yet.

## Employer scheme: housing reserved through Action Logement (`features/employer.py`, 2026-11-23)

The owners are not eligible to housing reserved through Action Logement (the tenant must work for a private,
non-agricultural company of 10 staff or more that pays the employers' contribution, "1 % logement" / PEEC). The
dashboard cuts it by default (cuts `employer` and `employer_probable` of each profile's formula).

- `reserved`: the ad says so (`textrules.employer_scheme`): "réservé aux salariés d'entreprises cotisant à Action
  Logement", "logement réservé / réservation / contingent Action Logement", "accessible aux salariés du secteur privé
  (entreprises de plus de 10 salariés)", "salarié d'une entreprise du secteur privé non agricole", "employé par une
  entreprise participant au dispositif du 1 % logement", "locataire devant être salarié du secteur privé", "via la
  plateforme AL'in", "1 % logement / 1 % patronal" as a condition.
- `probable`: "soumis au barème Foncière Logement", "plafonds / conditions de la Foncière Logement", or a bare
  "réservé aux salariés." with nothing after it. Foncière Logement's homes are let under its barème, often (not
  always) to employees of contributing companies.
- Never flagged (a mention, not a restriction): in'li / 3F / Seqens / Foncière Logement as a landlord name or logo,
  "Garantie Visale", "Visale (Action Logement)", Loca-Pass / Mobili-Pass aids, LLI income ceilings, a negation ("pas
  réservé…"), "ex-" / "filiale du groupe Action Logement".

Precedence: `human` > the stronger of `text` and `ai` (`home.employer_scheme` of the AI sheet: optional key, no
prompt-version bump, filled as sheets are rewritten); a tie goes to `text`; the sheet can add a flag, never remove
one. Refreshed on every upsert that changes the raw, title or description, and on every stored sheet;
`appart employer` decides everything again.

## Read layer

```python
from appart.readlayer import load_listings, export
listings = load_listings()                       # list[dict], newest first
listings = load_listings(statuses=["active"])    # filter on status
payload  = export()                              # what `export-json` prints
```

Both open the database read-only and return plain JSON-serializable dicts.

Site dates: `published_at` (earliest publication date, see "Publication date and site refresh date") and
`site_updated_at` (latest date the site gave, refresh or bump included; null on a database not yet migrated) are both
top-level keys of every view, slim included.

Three views (sizes measured on the real database, 667 listings, 2026-11-12):

| View | Function / command | Raw | Gzipped |
|---|---|---|---|
| Full list | `load_listings()`, `export()` / `export-json` | 16.3 MB | 1.69 MB |
| Slim list (list, map, scoring) | `load_listings_slim()`, `export_slim()` / `export-slim [--out F]` | 6.0 MB | 0.64 MB |
| One listing, full (detail view) | `get_listing(id)` / `export-json --id N`; `export-details --out-dir D` writes `<id>.json` for all | about 20 KB | about 4 KB |

**Slim shape**: the same object and the same key paths as the full listing, with these cuts
(`readlayer.slim()`); anything cut is in the full object of the listing:

- `photos`: first 3 URLs, plus `photo_count`; `photos_merged`: first 3 entries, plus `photo_count_merged` (both null
  when there is no merged gallery); `description`: first 200 characters, plus `description_truncated`.
- removed keys: `history`, `raw`, `last_check_at`, `last_check_result`, `detail_fetched_at`, `updated_at`,
  `features_computed_at`, `heating`, `address`, `reference`, `origin_id`, `city_raw`, `parking_rent` (`price_history` stays).
- `features.text.*`: values without `evidence`. `features.stations.*`: station, line, distance, walk range, bike, peak frequency, `minutes_to`.
- `features.transit_options`: only the option(s) used by the off-peak route to the weighted hubs (best per access mode).
- `features.transit_hubs`: full breakdown for the off-peak option of the weighted hubs (Châtelet by default);
  every other entry is `{minutes, line}`. `features.transit_weights` is given once at the top of the export.
- `features.shops.*`: `name, class, source, walk_min(+_min/_max), to_verify` and the two counts.
- `features.safety`: composites and, per rate, `rate_3y, estimated, percentile_scope`.
- `features.neighbourhood`: `within_10min`, `vie_quartier`, `nearest_park {name, area_m2, walk_min range}`.
- `features.town`: `vie_commune`, the three densities, `part_vert_ou_eau`, `equipements_presents`, presence flags.
- `ai`: values and confidences without `evidence`, `red_flags` as a list of strings, no `photo_notes` / `questions_for_visit`.
- `energy_cost_detail`, `surface_eff_detail`, `room_only_reason`: full view only; `ai.home` without its `evidence`.
- `export_slim()` adds `"view": "slim"` and `transit_weights` next to `generated_at`, `count`, `sources`.

`export()`:

```
{
  "generated_at": "...Z",
  "schema_version": 1,
  "count": <number of listings>,
  "sources": [ {"source", "last_run": {<runs row>}, "last_ok_at", "counts": {"active","missing","removed"},
                "wanted": <n, not in counts>, "out_of_scope": <n set aside by the scope re-check, not in counts>,
                "last_error": {"at","error"} | null} ],
  "mail": {"messages", "last_fetched_at", "last_message_date", "kinds": {kind: {"messages","listings","stored"}},
           "pending", "failed", "unparsed_alerts_total",
           "unparsed_alerts": [{"id","kind","date","folder","error"}]} | null,     no subject, no sender
  "listings": [ <listing>, ... ]
}
```

`<listing>`:

| Key | Content |
|---|---|
| `id`, `source`, `source_id` | Identity. |
| `status`, `first_seen_at`, `last_seen_at`, `missing_since`, `removed_at`, `removal_evidence`, `last_check_at`, `last_check_result`, `detail_fetched_at`, `updated_at` | Tracking state (see above). |
| every normalized field of `listings` | Same names. Flags are `true` / `false` / `null`; `photos` is a list. |
| `dup_group` | `"dup-<group id>"` shared by the publications of one flat (any sources), else null. |
| `dup` | null when the listing is the only publication of its flat, else `{group, kind: same\|lots, n, primary (bool), primary_id, matched_id, basis (as `listing_dups.basis`, `decision` included), n_photos, desc_sim, flat {status, first_seen_at, removed_at}, publications [...]}`. `publications`: every member, the primary first, each `{id, source, source_id, origin, url, status, primary, rent, rent_cc, total_cost_month, rent_diff (rent minus the primary's), floor, surface, first_seen_at, removed_at}`. **Primary** = the publication a card should show: the cheapest one still online (active before missing before removed), by total monthly cost when every candidate has a complete one, else by rent with charges; within `price_tie_eur` (1 EUR: aggregators round cents) the best-documented one, then a direct source rather than an aggregator, then the oldest. Present in the slim view. A status filter does not cut the group: `publications` always lists every member. |
| `photos_merged` | Merged gallery of the listing's FLAT, for a flat published several times ("Merged gallery"): `[{url, from (listing id of the copy kept), sources [{id, idx}] (every publication showing that picture and its position there, the primary first), width, height, verified, collapsed, variant ("crop" or null), kind}]` (the unverified ones last, see "Merged gallery" and "Photo kinds"), the same list on every publication of the flat. null: flat published once, photos not all looked at yet, or database without `photo_gallery`. `photos` (and `photos_origin`, `photos_remote`) stay the listing's OWN gallery. Computed at each read from the current groups: nothing merged is stored. |
| `features` | Object below (null only if never computed). |
| `features_computed_at` | |
| `price_history` | `[{"at", "rent_cc", "rent_hc", "charges"}]`: first sight, then one point per change. |
| `history` | Every `listing_history` row: `[{"at", "field", "old", "new", "note", "run_id"}]`. |
| `ai` | AI sheet (object below) or null when the listing has no valid enrichment. |
| `ai_status` | `ok` / `failed` / null (never attempted). |
| `aesthetic` | Shortcut of `ai.aesthetic.score` (0..1) or null (no sheet, or an older sheet that had no interior photo to score). |
| `parquet` | `yes` / `no` / `unknown`, or null when not enriched. Since 11/2026 it is the WOOD-LOOK floor notion (`wood_floor`): `yes` for a parquet, a laminate or a wood-look vinyl. |
| `floor_type`, `wood_floor`, `floor_note` | Floor of the main living areas: `parquet` / `stratifie` / `vinyle_bois` / `carrelage` / `moquette` / `lino` / `beton` / `autre`, null when unknown; `wood_floor` true for the first three, false for the others, null when unknown; `floor_note`: the other rooms ("carrelage dans la cuisine"), full sheets of version 4 only. Section "Floor and aesthetic estimate". |
| `aesthetic_estimate`, `aesthetic_basis` | ALWAYS present: `{score 0..1, basis, confidence, note}` (slim: `note` only for the basis `regle`). `basis`: `photos_interieur` (note of real interior photos), `photos_partielles` (only facade / plan / thumbnail / 3D renders), `texte` (no picture), `regle` (no model estimate: deterministic rule), `programme` (lot of a new-build programme: the note of the residence, section "Programme finish"). Section "Floor and aesthetic estimate". |
| `programme` | null, or `{id, lots, listings, photo_lots, from, score, own {score, basis}, own_floor, deviates}` for a lot of a new-build programme: its `aesthetic_estimate`, `floor_type`, `wood_floor`, `floor_note`, `parquet` are then the residence's. Section "Programme finish". |
| `renovated_or_recent` | Shortcut of `ai.renovated_or_recent.value`: `yes` / `no` / `unknown`, or null. |
| `room_only`, `room_only_reason` | `ai.home.room_only`: true = the ad rents a single room / a share of a flat-share, false = the whole dwelling, null = unclear or not enriched. Reason: one French line (full view only). Before enrichment, `features.text.flat_sharing` is the fallback. |
| `ad_kind`, `ad_kind_basis`, `ad_kind_reason` | Section "Ad kind": `offer` \| `unknown-suspect` (\| `wanted`, only with `include_wanted=True` or `get_listing`); basis `structured` \| `text` \| `ai` \| `human`; reason: the wording found or the model's line, null for a plain offer. |
| `employer_scheme`, `employer_scheme_basis`, `employer_scheme_reason` | Section "Employer scheme": `reserved` \| `probable` \| null; basis `text` \| `ai` \| `human` (null when not flagged, `human` for a hand-set "none"); reason: the quoted sentence of the ad, the model's line or the note. The web adapter sends both fields in the slim list only when flagged. |
| `energy_cost_month`, `energy_cost_detail`, `total_cost_month`, `total_cost_complete`, `surface_eff`, `surface_eff_detail`, `layout`, `outdoor` | Real monthly cost and effective surface: section "Real cost and effective surface". Always present. `energy_cost_detail` and `surface_eff_detail` are in the full view only. |
| `raw` | Only with `with_raw=True` / `--with-raw`. |

`features`:

```
location   {lat, lon, precision_m, basis}        basis: exact | blurred | city_level | commune_centroid | none
stations   {rer_a, transilien_j, other_heavy_rail}   (null without any location); each slot:
             station_id, station, line, station_lines[]
             distance_km, distance_km_min, distance_km_max        straight line
             walk_min, walk_min_min, walk_min_max                 distance x 1.3 at 4.8 km/h
             bike_min, bike_min_min, bike_min_max                 distance x 1.3 at 15 km/h
             peak_trains_per_hour, offpeak_trains_per_hour        of `line` at that station, towards Paris
             minutes_to {"La Défense", "Châtelet-les-Halles", "Paris Saint-Lazare"}:
                        {minutes, line} best direct train of the station at the morning peak, or null
workplace  {distance_km, distance_km_min, distance_km_max,       straight line
            drive_min, drive_min_min, drive_min_max, drive_method,
            drive_free_flow_min, drive_road_km, drive_back_min, drive_snap_m}
text       rules on title + description, each {value, evidence, ...}:
             parking {value: yes|optional|no|nearby|null, kinds[]}   optional = extra cost / on request
             cellar {value: yes|optional|no|null}
             cooling {value: true|false|null, kind: climatisation|pac_reversible|rafraichissement}
             through {value, multi_exposure}      top_floor {value}      shutters {value, kinds[]}
             exposure {value, directions[]}       rent_cap {value, mentions[]}
             furnished {value}                    flat_sharing {value: yes|no|null}
                flat_sharing: yes only for wording that says a ROOM of a shared flat is rented ("chambre en
                colocation", "colocation de N chambres", "une chambre est disponible", "bail individuel",
                rent per room, "loué en colocation", co-living); no = explicitly refused; "idéal pour /
                possible / acceptée / adapté à ... colocation", "famille ou colocation" give null
             rooms {rooms, bedrooms, office}
merged     source field first, text as fallback, each {value, origin: source|text|null}:
             parking, cellar, rent_capped, bedrooms; plus furnished_contradiction, rooms_contradiction (bool)
summer     inputs only: air_conditioning {value, origin}, cooling_kind, top_floor {value, origin},
             dpe, year_built, through {value, origin}, multi_exposure,
             exposure {value, directions[], origin}, shutters {value, kinds[], origin}
price      {per_m2, basis: rent_cc|rent_hc|null, flagged, charges_known}
```

`ai` (written by a language model from the listing text and photos: treat as an opinion, check `confidence`):

```
each field below is {value, confidence 0..1, evidence}   evidence = quote of the text, "photo N: ...", or "field: name"
bedrooms {value: int|null}            second_room_office {yes|no|unknown}
living_room {value: sizeable|average|small|unknown, area_m2}
kitchen_layout {open|semi_open|closed|unknown}      kitchen_equipped {yes|partly|no|unknown}
parking {value: included|extra_cost|none|unknown, price_eur}      cellar {yes|no|unknown}
cooling {air_conditioning|reversible_heat_pump|none|unknown}
top_floor, under_roof, through {yes|no|unknown}     floor {value: int|null}     exposure {value: text}
sun_protection {value: yes|no|unknown, kinds[]}
floor_type {value: parquet|stratifie|vinyle_bois|carrelage|moquette|lino|beton|autre|inconnu, note, wood_look bool|null}   living areas decide
parquet {yes|no|unknown}   DERIVED from floor_type (yes = wood-look floor); older sheets: the model's own answer (real parquet only)
flooring {parquet|tiles|lino|carpet|mixed|unknown}   former field; derived too on version 4 (laminate = unknown there): read floor_type
renovated_or_recent {yes|no|unknown}
building_period {before_1950|1950_1975|1975_2000|2000_2015|after_2015|unknown}
rent_cap_signals {value: yes|no|unknown, kinds[]}   furnished_or_coliving_contradiction {yes|no|unknown}
and:
summer_comfort {score 0..1|null (1 = stays cool), confidence, reasons[]}
aesthetic {score 0..1 (never null from version 4 / LOOK_VERSION 1; null on older sheets without interior photo), confidence, justification,
           basis: photos_interieur|photos_partielles|texte (absent on older sheets)}   without interior photos: score <= 0.85
look_previous {parquet, aesthetic}   what an older sheet said before `enrich --outdated` rewrote its look part (full view only)
red_flags [{flag, evidence}]     summary_fr (two French sentences)     questions_for_visit []
photos_viewed, photo_notes []    (the model's own account; meta.photos_read is the measured count)
home {...}                        layout, outdoor space and energy facts (below); absent from a sheet not yet completed
meta {model, model_resolved, prompt_version, enriched_at, photos_given, photos_read, input_hash}
```

`ai.home` (flat object; null = not known, never a guess):

```
room_only bool|null, room_only_reason
ad_kind "offer" | "wanted" | "unknown", ad_kind_reason   (optional keys: absent from the sheets written before 2026-11-13)
employer_scheme "reserved" | "probable" | "none", employer_scheme_reason   (optional keys: from 2026-11-23)
wc_count, wc_separate (a WC outside the bathroom), bathroom_count (bathrooms + shower rooms)
has_entrance, entrance_m2          cellar, cellar_m2
loggia (loggia or veranda), loggia_m2, loggia_in_surface (counted in the stated living surface)
bedroom_count, bedrooms_m2 [], main_bedroom_m2, main_bedroom_fits_double_and_wardrobe, bedroom_cupboard
living_m2 (open kitchen included), kitchen_open, living_fits_4m_sofa, living_sofa_reason
outdoor {kind: jardin|terrasse|balcon|loggia|aucun|null, m2, ground_floor, private, enclosed}    aucun = stated absent
floor
heating_mode collectif|individuel|null, heating_energy electricite|gaz|reseau_chaleur|fioul|pompe_a_chaleur|bois|autre|null,
hot_water_collective, heating_in_charges, hot_water_in_charges,
energy_cost_low, energy_cost_high (EUR/year stated by the ad), energy_cost_ref_year, dpe_value (kWh/m²/year)
sources {wc, entrance, cellar, loggia, bedrooms, living, outdoor, energy}: texte|photo|champ|déduit|null per group
evidence []   short quotes / "photo N: ..."
```

The prompt holds the listing only: its normalized fields, `source_facts` (below), its description and its photos.

### Floor and aesthetic estimate

`appart/features/look.py` (pure functions), used by `enrich` and by the read layer. Owners' rules (11/2026):

* a laminate ("sol stratifié", "parquet flottant") or a wood-look vinyl is worth exactly a parquet: one notion, the
  wood-look floor (`wood_floor`; `ai.floor_type.wood_look`), true for `parquet` / `stratifie` / `vinyle_bois`, false for
  the other known floors, null when unknown. The living room and the bedrooms decide; the rest goes to `note`.
* a listing ALWAYS has an aesthetic estimate (`aesthetic_estimate`, `aesthetic_basis`). With real interior photos the
  model scores them (`photos_interieur`). Without (`photos_partielles`: only facade, plan, thumbnail or 3D renders of a
  programme; `texte`: no picture) it infers the score from the text, the year / "neuf" / "récent" / "rénové", the DPE
  class, the kind of programme and landlord, the equipment: about 0.70-0.85 for a flat built from about 2012, new-build
  or recently renovated (top of the range with DPE A-C), 0.60-0.70 for 2000-2011 or a good DPE with an unknown age,
  0.30-0.50 for an old building without renovation (lowest with DPE E-G), 0.50 with a confidence <= 0.2 when nothing is
  known; never 0, never above `ESTIMATE_CAP` = 0.85 (also enforced in code, `look.cap_estimate`; "photos_interieur" is
  refused when no photo was read), confidence <= 0.5, justification starting with what it rests on.
* no model estimate (not enriched, failed, or an older sheet without a score): `look.rule_estimate`, basis `regle`
  (table in its docstring: year / new-build / renovated / DPE, +0.04 wood-look floor, -0.03 another known floor,
  0.20..0.85, nothing known = 0.50 with confidence 0.15). The model's estimate replaces it as soon as a sheet has one.

Versions: `PROMPT_VERSION` 4 writes the part with the whole sheet. Sheets of versions 2 and 3 stay valid
(`COMPATIBLE_VERSIONS`, `look_version` null): the read layer bridges them (`look.floor_of`: parquet "yes" -> `parquet`;
parquet "no" whose evidence names a laminate / wood imitation -> `stratifie`, wood-look true; else the former `flooring`
word; a scored sheet counts as `photos_interieur`) until `enrich --outdated` rewrites the part with a text-only call
given `previous_sheet` (photo notes, former floor fields and score): with interior photos the former score is kept,
raised by at most 0.10 when a laminate had been counted as a weakness; without, the estimate above. The former values
are kept once in `ai.look_previous`.

### Programme finish

`appart/features/programme.py`: the lots of one new-build programme / residence share ONE aesthetic note and ONE
floor (owners, 11/2026: three lots of one residence had 0.75 / 0.80 / 0.68 only because each ad showed other photos).
Deterministic post-step, no model call: `programme.refresh(conn)` rewrites the table
`programmes (listing_id PK, programme_id "prg-<smallest listing id>", data JSON, updated_at)` from the listings that
are not removed, their sheets (never written) and the duplicate groups. It runs at the end of every `enrich` run
(`enrich._refresh_programmes`, never fails the run) and by `uv run python -m appart.features.programme [--dry]`.

* Identity (conservative). Only NEW or RECENT listings (built from 2012, or new-build / recent residence in the text
  or the sheet) and the other publications of their flats are linked: same duplicate group; same advertiser and
  commune with the same reference stem (`45_1321_01_0004` / `45_1321_01_0012`: the last short numeric part is the
  lot; plain numbers and long ids have no stem) not farther than 1 km; same advertiser, commune and street address
  (with a number); same advertiser within 100 m, both located within 50 m, no different DPE class or year. A
  duplicate group of kind `lots` is a programme whatever its age. At least two flats. Never: two flats of one
  agency that merely share a commune.
* Pool, per flat (a flat published several times counts once): the median of the flats' notes of real interior
  photos; without any, of the text / partial estimates (capped 0.85); without any sheet, of the rule estimates.
  A flat deviates only on its own interior photos scored at least 0.20 away with a confidence >= 0.6: it keeps its
  own note and the note says why. Floor: the living room decides, read room by room in the sheets' evidence and
  notes ("séjour en carrelage", "parquet dans la chambre"); a mix is recorded in the note; lots that disagree while
  nothing names a room keep their own floor.
* `data`: `{id, version, lots (flats), listings, photo_lots, from: photos_interieur|texte|regle, score,
  aesthetic {score, basis: programme | photos_interieur (deviating lot), confidence, note, deviates},
  own {score, basis} (the listing's own sheet or rule), floor {floor_type, wood_floor, note} | null, own_floor}`.
* Read layer (`programme.apply`, after `look.attach`): `programme {id, lots, listings, photo_lots, from, score, own,
  own_floor, deviates}` or null; `aesthetic_estimate` / `aesthetic_basis` become the programme's (basis `programme`,
  note "Esthétique de la résidence (3 lots), d'après les photos de 2 autres lots de la résidence."); `floor_type`,
  `wood_floor`, `floor_note`, `parquet` the programme's floor when it has one. `ai` and the `aesthetic` shortcut keep
  the lot's own values. Surface, layout, floor level, outdoor space and exposure are never shared.

### Real cost and effective surface

Computed by `appart/features/home.py` into `features.home` (by `collect`, `features --all`, `features --home` and at the
end of `enrich`); the read layer moves it to the top level of the listing (`features` has no `home` key there).
Every coefficient and price is in config.toml (`[energy]`, `[energy.index]`, `[energy.hot_water]`, `[energy.shares]`,
`[surface_eff]`).

```
rent_cc, rent_hc, charges        existing columns: rent with charges, without, charges
energy_cost_month                EUR/month, null when unknown
total_cost_month                 rent_cc (else rent_hc + charges, else rent_cc_estimate) + energy_cost_month; the rent alone when the energy is unknown
total_cost_complete              false when the energy part (or the rent) is missing, and when the rent is the ESTIMATE below
rent_cc_estimated                true when the listing states its rent WITHOUT charges only (see below); false otherwise
rent_cc_estimate                 EUR/month: rent_hc + estimated charges; null unless rent_cc_estimated
charges_estimate                 {charges (EUR/month), per_m2 (median used), basis: commune|source|all, of (INSEE code or source), n}; null unless rent_cc_estimated
energy_cost_detail {annual_low, annual_high, annual_used, method: annonce|dpe_valeur|dpe_classe|periode|null,
                    heating_collective, heating_energy, heating_in_charges, assumptions [French strings],
                    hot_water_collective, heating_origin: source|ai|text|null, dpe, dpe_value,
                    stated {low, high, ref_year, ref_years, origin: source|text|ai, ref_years_used, index_factor,
                            index_total} | null,
                    annual_dpe_estimate (the DPE-based estimate, also given next to a stated amount),
                    breakdown {heating, hot_water, other, subscriptions} (EUR/year; DPE-based methods only),
                    hot_water_inferred: collective|individual|uncertain|null (collective heating, hot water not
                      stated; null otherwise), hot_water_basis (French reason) | null,
                    hot_water_removed (0..1: part of the hot-water share taken out as already in the charges),
                    charges_m2 (EUR/m²/month used by the inference) | null,
                    stated_month, dpe_month, discrepancy (stated vs DPE, both after the same removals; null unless
                      method annonce with a DPE estimate)}
surface_eff                      m²; the stated surface when nothing is known
surface_eff_detail [{label (French), m2_delta, assumed}]     assumed: the area of the line is a default
layout  {main_bedroom_m2, main_bedroom_ok, bedroom_cupboard, office_room, living_m2, living_fits_sofa, living_reason,
         wc_separate, wc_count, bedroom_count, kitchen_open, bathroom_count}
outdoor {kind: jardin|terrasse|balcon|loggia|null, m2, ground_floor, private, enclosed, cat_safe}
```

#### Rent stated without charges only (`appart/rentest.py`)

Some ads state their rent "hors charges" and no amount of charges ("charges sur justificatif", or nothing): `rent_cc`
NULL, `rent_hc` set, `charges` NULL (10 active listings on 2026-11-12, all SeLoger). **The facts stay as stated:
nothing is ever written into `rent_cc` or `charges`.** At read time an estimate is added, always flagged:

- `charges_estimate.charges` = surface x the MEDIAN charges per m² of the listings that state both a rent without
  charges and an amount of charges (`rent_hc` and `charges` > 0, any status, values outside 0.3–12 EUR/m² ignored),
  taken from the same commune (`insee`) when at least 5 such listings exist (`basis: "commune"`), else from the same
  source (`"source"`), else from every such listing (`"all"`). `n` = listings behind the median.
- `rent_cc_estimate` = `rent_hc` + that amount; `rent_cc_estimated` = true. No estimate (keys null / false) when
  the surface is unknown or nothing states both.
- `total_cost_month` uses the estimate; `total_cost_complete` is then false. The primary publication of a duplicate
  group (`choose_primary`) compares that estimate too, not the bare rent without charges.
- `enrich` selects on the same rent (`ChargesModel.rent`): a listing whose estimated rent is under `[enrich] rent_max`
  is enriched like the others (it was left out before: the selection required `rent_cc`).
- `features.price` is unchanged (`per_m2` on `rent_hc`, `basis: "rent_hc"`, `flagged: true`).

**For the dashboard** (not done in `web/static`): a listing with `rent_cc_estimated` should show its rent as
"≈ <rent_cc_estimate> € CC (estimé)" next to the stated "<rent_hc> € HC", with the basis in a hover ("charges estimées
: <charges> €/mois, médiane de <n> annonces de la commune / de la source"), flag the total cost the same way
("≈", `total_cost_complete` is false), and use `rent_cc_estimate` — not `rent_hc` — for the rent cut, the rent filter,
the sort by rent and the rent per m². `dash/adapter.py` currently gives `rent = rent_hc`, `rent_basis = "hc"` for
these listings.

`source_facts` (read in `raw_json`, never from the text): Bien'ici `energyValue`, `energyPerformanceDiagnosticDate`,
`minEnergyConsumption` / `maxEnergyConsumption` (+ `energySimulationReferenceDate`), `toiletQuantity`,
`hasSeparateToilet`, bathrooms + shower rooms, cellar / garden / terrace / balcony flags (only when true: these flags
default to false), `balconySurfaceArea`; Jinka `dpe_infos` (`valeur_energie`, `amounts`, date, `years_ref`) and its
`features`; in'li `dpe_value` and feature list; CDC Habitat feature list ("Eau chaude comprise", "Cave", "Loggia").

**Energy cost.** Method, first that applies:

1. `annonce`: the yearly range stated by the ad (source payload, else the legal mention "montant estimé des dépenses
   annuelles d'énergie ... entre X € et Y €" in the description, else `ai.home.energy_cost_*`), midpoint used. It
   includes the subscriptions and is at the prices of its reference year(s): it is **re-indexed to today's prices**,
   consumption part only: (amount - subscriptions of the reference year, floored at 0) x (today's kWh price / kWh
   price of the reference year) + today's subscriptions, with the tables of `[energy.index]` (values in force on
   1 January; mean over the years when several are given). Individual gas heating: gas + electricity (6 kVA)
   subscriptions, and a kWh factor weighted by what gas (heating + hot water shares of the class) and electricity
   (the rest) cost at the reference-year prices. Every other case (electric, unknown, collective: what is left to
   the tenant is electricity): electricity only, with the 9 kVA subscription for individual electric heating.
   Reference years not given (742 of the 1 114 active stated amounts on 2026-11-22): deduced from the DPE date
   (`[energy.index]`): DPE dated from 2024-07-01 on → mean prices 2021, 2022, 2023; before → 2021; DPE not dated →
   2021-2023. Calibration on the live database (2026-11-22): every jinka DPE that prints its years and is dated
   from August 2024 on says "2021, 2022, 2023" (88/88), 27/29 of those dated before July 2024 say 2021; Bien'ici's
   single reference year is mostly 2021 before mid-2024 and most often 2023 after; 2/3 of the dated DPEs of active
   listings are from July 2024 on, hence the undated default. Said in `assumptions` ("année de prix inconnue, prix
   moyens 2021-2023 supposés, DPE du 2026-10-13 établi après juin 2024"); `stated.ref_years_used` gives the years
   used. A year the ad gives is never replaced. Before 2026-11-22 the default was 2021 for all, which over-indexed
   recent amounts (electricity: ×1.31 instead of ×1.26 in all; individual gas: consumption ×2.8 instead of ×1.85,
   since the 2021 gas price was low). A year outside 2020-2026 uses the nearest.
   The raw range stays in `stated {low, high, ref_year, ref_years, origin, index_factor (kWh factor), index_total
   (re-indexed / raw)}`; `annual_low/high/used` are re-indexed (then reduced for collective heating, below); the
   first line of `assumptions` reads "montant de l'annonce (prix 2021, abonnements compris) réindexé aux prix 2026 :
   consommation ×1,29, abonnements actualisés, soit ×1,31". `annual_dpe_estimate` gives the DPE-based estimate for
   comparison. `prefer_stated = false` ignores stated amounts.

   | 1 January | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | today |
   |---|---|---|---|---|---|---|---|---|
   | electricity EUR/kWh | 0.1524 | 0.1557 | 0.1558 | 0.1740 | 0.2276 | 0.2516 | 0.1952 | 0.2001 |
   | electricity subscription 6 kVA EUR/year | 119.72 | 128.52 | 137.66 | 136.85 | 149.96 | 151.86 | 185.94 | 190.32 |
   | gas EUR/kWh, heating tier | 0.055 | 0.053 | 0.090 | 0.1036 | 0.1095 | 0.11845 | 0.10192 | 0.1576 |
   | gas subscription, heating tier EUR/year | 249.84 | 249.84 | 249.84 | 249.84 | 257.18 | 277.43 | 343.90 | 360.79 |

   Electricity: regulated tariff "Tarif Bleu", option Base, 6 kVA, TTC (history tables of
   comparonslenergie.com/prix/evolution-prix-electricite and fournisseurs-electricite.com/contrat-electricite/prix/
   evolution; they agree on the kWh; read 2026-11-12); 9 kVA subscription of a past year = 6 kVA x today's ratio.
   Gas: one tier throughout, **"Chauffage"** (consumer type of 11.37 MWh/year, the former B1 tier), average kWh, TTC.
   2024-2026 and today: the CRE's "prix repère de vente de gaz", GRDF zone, sheet "Historique grilles" of its
   open-data workbook `OPEN_DATA_GRDF.xlsx` (cre.fr). The other tier, "Cuisson / eau chaude" (0.19027 EUR/kWh,
   152.46 EUR/year in November 2026), is not used; the "prix repère moyen" in EUR/MWh (194.90) is an all-in average
   of both tiers with subscriptions and is not used either. The CRE series does rise from 0.10192 (January 2026) to
   0.1576 (November 2026). 2023: last regulated grid, B1 zone 1. 2020-2022: **approximate** (regulated tariff B1
   zone 1, no official table found: 2022 = 2023 / 1.15; 2021 and 2020 from secondary sources; subscription assumed
   equal to 2023's). The regulated tariff's "zone 1" is not exactly the CRE's GRDF-zone average (a few percent).
   Limits: 1 January prices stand for the whole year; the default years above are a rule observed on the data, not
   read on each DPE; a single year stated by Bien'ici (e.g. 2023 on a 2025 DPE) is taken as that year alone,
   although it is probably the last of 2021-2023.

   **Consistency guard**: with a stated amount and a DPE estimate (same collective removals), `stated_month`,
   `dpe_month` and `discrepancy` (larger / smaller) are given; above `[energy] discrepancy_ratio` (1.6) a line
   "écart à vérifier : montant de l'annonce X €/mois contre Y €/mois d'après le DPE (×r) ; montant de l'annonce
   retenu" is added. The method is not changed (47 of 1 114 active stated amounts flagged on 2026-11-22).
2. `dpe_valeur`: DPE value (kWh primary energy / m² / year) x surface. 3. `dpe_classe`: class midpoint
   (A 50, B 90, C 145, D 215, E 290, F 375, G 480). 4. `periode`: no DPE, typical value of the construction period
   (`year_built`, else `ai.building_period`), flagged "très incertain". Otherwise null.

For 2 to 4 the primary energy is split between heating, hot water and the rest (lighting, auxiliaries, cooling) with
the shares of `[energy.shares]` (ASSUMPTION, by class: heating 30 % in A to 80 % in G), each part is converted to
final energy (electricity / 2.3, or / 1.9 when the DPE is dated 2026 or later or the building is from 2026; gas,
heat network, oil x 1; gas x 1.11 from PCI to billed PCS) and priced: electricity 0.2001 EUR/kWh (regulated tariff,
Base, 1 Aug 2026), gas 0.1576 EUR/kWh (CRE reference price, Nov 2026, heating tier); plus the electricity
subscription (190.32 EUR/year at 6 kVA, 238.56 at 9 kVA when heating is electric) and the gas subscription
(360.79 EUR/year) with individual gas heating. Low / high: value +/- 15 %, class bounds, period +/- 30 %.

Collective heating is already paid in the charges: its share is removed (DPE methods: heating part = 0 and no gas
subscription; stated amount: the share is removed from what exceeds the electricity subscription). Same for hot water
when it is collective or included in the charges. Hot water not stated with collective heating: inferred
(`infer_hot_water`, thresholds in `[energy.hot_water]`), three outcomes, the reason written in `assumptions` ("eau
chaude : non précisée ; charges de 3,4 €/m²/mois et chauffage collectif au gaz → supposée collective, part retirée
(28 % des 5 usages)"):

- `individual` (share counted, as electricity): the description names one's own production ("eau chaude ...
  individuelle", "ballon d'eau chaude", "cumulus", "chauffe-eau", "production d'eau chaude électrique"); an
  individual METER ("compteurs d'eau chaude individuels") is not a clue.
- `collective` (share removed): district heating (`reseau_chaleur`), or charges ≥ 3.0 EUR/m²/month with collective
  heating by gas, district heating or an unknown energy.
- `uncertain` (otherwise: charges lower or unknown, fuel oil, electricity): half the hot-water share is removed,
  `annual_low` with all of it removed, `annual_high` with all of it counted.

A hot-water mode stated by the listing (source, AI sheet, description) is never changed; `hot_water_collective` stays
the stated value (null when inferred). Calibration on the live database (2026-11-22), listings with collective
heating whose hot water is stated (668 collective, 42 individual; duplicates of one flat on several sites counted
each time):

| charges EUR/m²/month | stated collective | stated individual | share collective |
|---|---|---|---|
| ≥ 3.0 | 361 | 13 | 97 % |
| < 3.0 | 245 | 26 | 90 % |
| unknown | 62 | 3 | 95 % |

Medians 3.2 (collective) and 2.8 (individual): the charges separate the two only weakly, and not at all for gas
alone (≥ 3.0: 95 %, below: 92 %). CDC Habitat, whose feature list says "Eau chaude comprise" in a structured way,
gives a less selective base rate: 96 of its 127 collective-heating listings (76 %), with the same charges either way
(median 3.2 with, 3.1 without). Listings that state their hot water mention it mostly when collective, so the true
rate among the unstated ones is somewhere between ~75 % and ~94 %: the old default (all individual) was the least
likely case. The rule applied to the stated listings with their text hidden: collective 364 / individual 10 for
"collective", 304 / 32 for "uncertain"; the text clue alone finds 29 of the 42 stated individual (1 false
positive). Live outcome (2026-11-22, active listings with collective heating): 197 collective, 269 uncertain, 1
individual, 542 stated. Heating mode unknown: counted as individual; energy unknown: electricity; both are written
in `assumptions`. Heating facts: the source's `heating` field first, then `ai.home`, then rules on the description.
Not counted: appliances and cooking (outside the DPE's 5 usages, the same for every dwelling).

**Effective surface** = stated surface, with one line of `surface_eff_detail` per correction: each WC beyond the first
- 1.5 m²; entrance x 0.5 (3 m² when its size is unknown); each bedroom beyond 2 (bedroom + office) x 0.5 (the smallest
stated ones, 10 m² when unknown); cellar + 0.3 x its area (4 m² when unknown); loggia / veranda + 0.4 x its area when
outside the stated surface (also when not said: `assumed`), - 0.6 x its area when included; a loggia of unknown size
changes nothing. Inputs: `ai.home`, then `source_facts`; bedrooms and cellar also fall back on `ai.bedrooms`, the
source columns and `features.merged`. A null input gives no line.

`layout.office_room`: `ai.second_room_office`, else at least 2 bedrooms. `outdoor.kind` falls back on the source flags
(garden, terrace, balcony) when the AI sheet does not say; `ground_floor` is deduced from the floor when not stated.
`cat_safe`: true only for a garden or terrace that is ground-floor, private and enclosed; false for a balcony or
loggia, when one of the three is false or when the ad says there is no outdoor space; null otherwise.

Access to Paris by any line (added keys of `features`; the RER A / Transilien J fields above are unchanged):

```
transit_options  [ up to 8 station+line options within 25 min on foot or 15 min by bike, every mode, Paris included ]
                 station_id, station, line, mode, in_paris, distance_km,
                 walk_min, walk_min_min, walk_min_max, bike_min, bike_min_min, bike_min_max   (x 1.3 detour, blur range)
                 walk_reachable, bike_reachable, peak_trains_per_hour, offpeak_trains_per_hour,
                 wait_peak_min, wait_offpeak_min        (30 / trains per hour, capped at 20)
                 direct_hubs[], used_by_best_route
transit_hubs     {hub: {walk|bike: {offpeak|peak: best door-to-hub option or null}}}
                 hubs: La Défense, Charles de Gaulle-Étoile, Auber/Saint-Lazare, Châtelet-les-Halles, Gare du Nord
                 option: minutes, minutes_min, minutes_max, station_id, station, line, mode,
                         access_mode (walk|bike), access_min, wait_min, ride_min,
                         transfer: null | {via, from_station, board_station, penalty_min, walk_min, wait_min,
                                           ride_min, line, lines[], source (timetable|constant), minutes}
                 minutes = access_min + wait_min + ride_min [+ penalty_min + walk_min + transfer wait + transfer ride]
paris_minutes    {walk|bike: {paris_minutes_offpeak, paris_minutes_peak: {value, min, max}}}
transit_weights  hub weights used for paris_minutes (config [transit.hubs]; default Châtelet-les-Halles 1, others 0)
transit_data_complete   false when the listing is too far from the workplace for stations.json (15 km radius)
                        to hold every station it could use: its transit values are then incomplete, not "no train"
door_to_door     door-to-door public transport to Châtelet, from the timetable (section "Door-to-door journeys
                 to Châtelet" below); null without position or without built timetable. THE time the dashboard
                 shows and scores; transit_hubs / paris_minutes above are the older station model, kept as they
                 were (other destinations than Châtelet, listings without computed journey).
```

- `walk` = stations reached on foot only; `bike` = a bike or scooter is allowed (a station under 10 min on foot is still walked to).
- `paris_minutes_*` is the weighted average of the per-hub `minutes`; the dashboard may recompute it
  client-side from `transit_hubs` with other weights. It is null when a weighted hub cannot be reached.
- At most one transfer, and only at one of the five hubs. Hub-to-hub rides and waits come from the same
  timetable data (RER A La Défense/Auber -> Châtelet, métro 14 Saint-Lazare -> Châtelet, RER B+D Gare du Nord ->
  Châtelet with their combined frequency); pairs without a direct link use the constants of
  `[transit.hub_to_hub_fallback]`. Transfer cost = `transfer_penalty_min` (6) + the walk between two stations
  of one complex (`[transit.intra_hub_walk_min]`, assumptions). "peak" = morning peak towards Paris.

Real example (listing 320, Bezons, position blurred by 300 m):

```json
{
 "transit_options": [
  {
   "station_id": "IDFM:64758",
   "station": "Pont de Bezons",
   "line": "T2",
   "mode": "tram",
   "in_paris": false,
   "distance_km": 0.297,
   "walk_min": 4.8,
   "walk_min_min": 0.0,
   "walk_min_max": 9.7,
   "bike_min": 1.5,
   "bike_min_min": 0.0,
   "bike_min_max": 3.1,
   "walk_reachable": true,
   "bike_reachable": true,
   "peak_trains_per_hour": 17.5,
   "offpeak_trains_per_hour": 8.2,
   "wait_peak_min": 1.7,
   "wait_offpeak_min": 3.7,
   "direct_hubs": [
    "La Défense"
   ],
   "used_by_best_route": true
  },
  "... up to 8"
 ],
 "transit_hubs": {
  "Châtelet-les-Halles": {
   "walk": {
    "peak": {
     "minutes": 36.7,
     "minutes_min": 31.9,
     "minutes_max": 41.6,
     "station_id": "IDFM:64758",
     "station": "Pont de Bezons",
     "line": "T2",
     "mode": "tram",
     "access_mode": "walk",
     "access_min": 4.8,
     "wait_min": 1.7,
     "ride_min": 13.0,
     "transfer": {
      "via": "La Défense",
      "from_station": "La Défense",
      "board_station": "La Défense",
      "penalty_min": 6.0,
      "walk_min": 0.0,
      "wait_min": 1.2,
      "ride_min": 10.0,
      "line": "RER A",
      "lines": [
       "RER A"
      ],
      "source": "timetable",
      "minutes": 17.2
     }
    },
    "offpeak": {
     "minutes": 38.5,
     "minutes_min": 33.7,
     "minutes_max": 43.4,
     "station_id": "IDFM:64758",
     "station": "Pont de Bezons",
     "line": "T2",
     "mode": "tram",
     "access_mode": "walk",
     "access_min": 4.8,
     "wait_min": 3.7,
     "ride_min": 13.0,
     "transfer": {
      "via": "La Défense",
      "from_station": "La Défense",
      "board_station": "La Défense",
      "penalty_min": 6.0,
      "walk_min": 0.0,
      "wait_min": 2.0,
      "ride_min": 9.0,
      "line": "RER A",
      "lines": [
       "RER A"
      ],
      "source": "timetable",
      "minutes": 17.0
     }
    }
   },
   "bike": {
    "offpeak": "same shape",
    "peak": "same shape"
   }
  },
  "La Défense": "same shape",
  "Charles de Gaulle-Étoile": "same shape",
  "Auber/Saint-Lazare": "same shape",
  "Gare du Nord": "same shape"
 },
 "paris_minutes": {
  "walk": {
   "paris_minutes_peak": {
    "value": 36.7,
    "min": 31.9,
    "max": 41.6
   },
   "paris_minutes_offpeak": {
    "value": 38.5,
    "min": 33.7,
    "max": 43.4
   }
  },
  "bike": {
   "paris_minutes_peak": {
    "value": 27.5,
    "min": 26.0,
    "max": 29.1
   },
   "paris_minutes_offpeak": {
    "value": 28.5,
    "min": 27.0,
    "max": 30.1
   }
  }
 },
 "transit_weights": {
  "La Défense": 0.0,
  "Charles de Gaulle-Étoile": 0.0,
  "Auber/Saint-Lazare": 0.0,
  "Châtelet-les-Halles": 1.0,
  "Gare du Nord": 0.0
 },
 "transit_data_complete": true
}
```

Safety, shops, neighbourhood and town (added keys of `features`; inputs only, the dashboard builds the sub-scores).
Sources and limits: `data/securite_sources.md` and `poi_sources.md`.

```
safety        commune-level, from securite_communes.json (police / gendarmerie records, average 2023-2025):
              composites {violence_personnes, atteintes_biens}: index (ratio to the Île-de-France average, 1.0 = average),
                 reliable (false = partly estimated: show "peu de faits enregistrés, valeur en partie estimée"),
                 estimated_weight, band 1..5, band_label, percentile_among_reliable
              rates {violences_sexuelles, violences_physiques_hors_famille, vols_violents_sans_arme, vols_avec_armes}:
                 rate_3y (per 1000 inhabitants), estimated (true = unpublished value replaced by the SSMSI's
                 departmental fallback), ratio_idf, percentile_scope (null when estimated)
qpv_context   NEUTRAL CONTEXT, not a crime measure: QPV = "quartier prioritaire de la politique de la ville", a
              perimeter defined by the concentration of low-income households. Never part of the safety score.
              value: inside | near (within 300 m) | possibly (the blur disk straddles a limit) | no | unknown (city-level position)
              nearest {code, name}, distance_m, distance_m_min, distance_m_max
shops         supermarket (OSM classes hypermarche / supermarche; drive pick-up points excluded),
              superette (small-format supermarkets and convenience stores), organic, pharmacy
                 each: name, class, [source osm|bpe], distance_km(+_min/_max), walk_min(+_min/_max), method ("estimate")
              supermarkets_within_10min
neighbourhood within_10min / within_5min: bakeries, restaurants_cafes_bars, fast_food, shops, market (0/1),
                 cultural_venues (cinema, theatre, library, arts centre, museum), parks_gardens,
                 sports_facilities (sports centres + pools), sports_pitches, pedestrian_streets_m, riverside_path (0/1)
              nearest_park {name, kind, area_m2, distance to its edge, walk minutes with range}
              vie_quartier 0..1, vie_quartier_ranks
town          commune indicators of villes_cadre_de_vie.json (densities per 1000, green shares, centre, presence flags),
              equipements_presents, vie_commune 0..1, vie_commune_ranks
```

- Walking minutes = straight line x 1.3 at 4.8 km/h (`method: "estimate"`; the pedestrian router is not called).
  "Within 10 minutes" = 615 m, "within 5" = 308 m. Counts are taken at the stated position; distances carry
  the min/max range of a blurred position (null for city-level positions).
- **Safety bands**: quintiles of the composite index among the scope communes whose composite is `reliable`
  (limits computed at load: `violence_personnes` and `atteintes_biens` separately). 1 "parmi les plus calmes de
  la zone", 2 "plutôt calme pour la zone", 3 "dans la moyenne de la zone", 4 "plutôt exposée pour la zone",
  5 "parmi les plus exposées de la zone". An unreliable commune still gets the band of its index, with `reliable: false`.
  The index describes recorded offences in the whole commune: nothing below the commune, and no measure of
  street violence against women exists at this scale (see securite_sources.md, section 2 and 3).
- Supermarkets: OpenStreetMap first; BPE hyper/supermarkets with no OSM food shop within 200 m are added as a
  second source (`source: "bpe"`, `confidence: "low"`: company names, a few are not shops). `shops.supermarket`
  is the nearest of both and carries `to_verify: true` when it is known from BPE only (show "à vérifier");
  `shops.supermarket_osm` is the nearest one confirmed by OSM; `supermarkets_within_10min` counts OSM only,
  `supermarkets_bpe_only_within_10min` the BPE-only ones.
- Pharmacies: OSM plus the BPE-only ones, a BPE-only pharmacy within 250 m of an OSM pharmacy being dropped.
- **`vie_quartier`** = mean of the percentile ranks of 9 values within 10 minutes: bakeries, restaurants_cafes_bars,
  shops, cultural_venues, parks_gardens, sports_facilities, pedestrian_streets_m, market, riverside_path.
  Percentile rank of v = (reference values below v + half of those equal to v) / n. Reference = the listings
  stored at the last `features --all` (kept in `meta.vie_quartier_reference`), so it is relative to the current stock.
- **`vie_commune`** = mean of the percentile ranks, among the 268 scope communes, of: restaurants_cafes_bars_pour_1000,
  boulangeries_pour_1000, lieux_culturels_pour_1000, part_vert_ou_eau, centre.commerces_300m, equipements_presents
  (number of: market, cinema, pool, library, theatre, riverside).

Example (shortened; the figures are illustrative):

```json
{
 "listing_id": 232,
 "city": "Guyancourt",
 "geo_precision_m": 0.0,
 "safety": {
  "insee": "78297",
  "commune": "Guyancourt",
  "composites": {
   "violence_personnes": {
    "index": 0.6669,
    "reliable": true,
    "estimated_weight": 0.1,
    "band": 2,
    "band_label": "plutôt calme pour la zone",
    "percentile_among_reliable": 33.1
   },
   "atteintes_biens": "same shape"
  },
  "rates": {
   "violences_sexuelles": {
    "rate_3y": 1.2572,
    "estimated": false,
    "ratio_idf": 0.7143,
    "percentile_scope": 38.7
   },
   "violences_physiques_hors_famille": "same shape",
   "vols_violents_sans_arme": "same shape",
   "vols_avec_armes": "same shape"
  },
  "note": "faits enregistrés par la police et la gendarmerie dans la commune, moyenne 2023-2025; aucune donnée sous la commune"
 },
 "qpv_context": {
  "value": "no",
  "nearest": {
   "code": "QN07814M",
   "name": "Plateau"
  },
  "distance_m": 1030,
  "distance_m_min": 1030,
  "distance_m_max": 1030
 },
 "shops": {
  "supermarket": {
   "name": "Intermarché",
   "class": "supermarche",
   "distance_km": 0.885,
   "distance_km_min": 0.885,
   "distance_km_max": 0.885,
   "walk_min": 14.4,
   "walk_min_min": 14.4,
   "walk_min_max": 14.4,
   "method": "estimate"
  },
  "superette": "same shape as supermarket",
  "organic": "same shape as supermarket",
  "pharmacy": {
   "name": "Pharmacie de la Place Nationnale",
   "class": "pharmacie",
   "source": "osm",
   "distance_km": 0.263,
   "distance_km_min": 0.263,
   "distance_km_max": 0.263,
   "walk_min": 4.3,
   "walk_min_min": 4.3,
   "walk_min_max": 4.3,
   "method": "estimate"
  },
  "supermarkets_within_10min": 0
 },
 "neighbourhood": {
  "within_10min": {
   "bakeries": 1,
   "restaurants_cafes_bars": 0,
   "fast_food": 1,
   "shops": 2,
   "market": 0,
   "cultural_venues": 0,
   "parks_gardens": 2,
   "sports_facilities": 1,
   "sports_pitches": 4,
   "pedestrian_streets_m": 4,
   "riverside_path": 1
  },
  "within_5min": "same keys as within_10min",
  "nearest_park": {
   "name": "Parc Youri Gagarine",
   "kind": "parc",
   "area_m2": 205605,
   "distance_km": 0.38,
   "distance_km_min": 0.38,
   "distance_km_max": 0.38,
   "walk_min": 6.2,
   "walk_min_min": 6.2,
   "walk_min_max": 6.2,
   "method": "estimate"
  },
  "vie_quartier": 0.28,
  "vie_quartier_ranks": {
   "bakeries": 0.163,
   "restaurants_cafes_bars": 0.027,
   "shops": 0.068,
   "cultural_venues": 0.125,
   "parks_gardens": 0.712,
   "sports_facilities": 0.181,
   "pedestrian_streets_m": 0.106,
   "market": 0.283,
   "riverside_path": 0.852
  }
 },
 "town": {
  "insee": "78297",
  "commune": "Guyancourt",
  "population": 30000,
  "densite_hab_km2": 2300,
  "restaurants_cafes_bars_pour_1000": 0.72,
  "boulangeries_pour_1000": 0.28,
  "lieux_culturels_pour_1000": 0.09,
  "part_vert_ou_eau": 0.0711,
  "part_parcs_jardins": 0.0394,
  "part_forets_bois": 0.0061,
  "parcs_jardins_m2_par_hab": 6.3,
  "rues_pietonnes_m": 1450,
  "berges_cheminements_m": 5226,
  "commerces_total": 245,
  "a_marche": true,
  "a_cinema": true,
  "a_piscine": true,
  "a_bibliotheque": true,
  "a_theatre": true,
  "bord_eau": true,
  "centre": {
   "lat": 48.938443,
   "lon": 2.157782,
   "commerces_300m": 77,
   "restaurants_cafes_bars_300m": 11,
   "boulangeries_300m": 5,
   "restauration_rapide_300m": 5
  },
  "equipements_presents": 6,
  "vie_commune": 0.541,
  "vie_commune_ranks": {
   "restaurants_cafes_bars_pour_1000": 0.433,
   "boulangeries_pour_1000": 0.481,
   "lieux_culturels_pour_1000": 0.375,
   "part_vert_ou_eau": 0.226,
   "centre_commerces_300m": 0.812,
   "equipements_presents": 0.918
  }
 }
}
```

Rules to know:

- `*_min` / `*_max`: the range due to a blurred position (`precision_m` = r): distance - r (floored at 0)
  and distance + r. Exact position: min = max = value. City-level position (`basis` `city_level` or
  `commune_centroid`): min and max are null, the single value is computed from the city point and is only indicative.
- `stations.other_heavy_rail`: nearest station with an RER / Transilien / TER line other than RER A and
  Transilien J (it may be the same station as another slot); `line` is its most frequent such line.
- `workplace.drive_min` is a rush-hour estimate. `drive_method`: `valhalla+road_class` or `valhalla+flat`
  when the local routing engine (`routing`) answered; `estimate` = fallback formula
  (straight line x 1.35 at 22 km/h) when it is disabled, fails or cannot route the point. The hook is
  `appart/features/commute.py: drive_times()`. `drive_min_min/max` scale `drive_min` by the distance range.
- `summer.top_floor`: origin `source` when `floor` and `floors_in_building` are both known
  (`floor >= floors_in_building`), else the text rule.
- `price.flagged` is true when the price per m² is not based on a rent with charges.
- Duplicate groups: see "Duplicate publications" below.

### Duplicate publications

`appart/features/dedup.py`; thresholds in config.toml `[dedup]` (`enabled = false` is a kill switch: groups are
left as they are). One flat is often published several times: on several sites (Jinka is an aggregator), by
several agencies, or again by the same advertiser at another price. **The price is never a condition**: two
publications of one flat at 1 580 and 1 650 EUR are one group.

1. **Candidates** (always required, and pairwise between ALL members of a group): same commune (INSEE code; postal
   code when unresolved), or two positions within 1 km (`near_m`) or within the sum of their precisions; surfaces
   within 1.5 m² or 2 % of the larger; same room count when both are known. Two exact positions
   (`geo_precision_m` = 0) more than 300 m apart are two addresses. Why 1 km: the blur a site states is often
   smaller than the real one (the same Bien'ici / CDC Habitat lot is seen 380 m apart, Jinka copies up to 1.3 km),
   and a site may write the agency's commune (one flat of Montesson is also published under Chatou). Inside a
   group, a member without any position cannot contradict the place of members it is not directly tied to.
2. **Evidence**, first that applies:
   - `origin`: an aggregator row whose `origin` / `origin_id` is exactly another row's `source` / `source_id`
     (the only case exempt from 1: the aggregator says it copied that ad). `dedup.origin_key` maps Jinka's names:
     `pap-…` → `pap` `r<id>`, the CDC Habitat partner code / label `cdc-habitat` → `cdchabitat` (2026-11-22).
   - `reference`: same advertiser reference (5+ characters), or same lot number = last run of 5+ digits of a
     composite reference (`SNI_0000_389736` on Bien'ici = `A810-389736` on CDC Habitat; a reference made of
     digits only, `25862`, is an agency's ad counter, not a lot number).
   - `picture`: an e-mail placeholder (`source_id` = `img-<picture key>`) and a row of the same site whose own
     picture addresses (`photos`, `thumbnail_url`) hold that key: the same ad, stored twice. No download: the key
     is read in the addresses.
   - `photos`: at least 2 distinct photos in common. Two photos are the same when their fingerprints differ by at
     most 6 bits of 64 (re-encoding, resizing, a watermark). Generic pictures are ignored: a fingerprint seen on
     listings of 3 or more communes (agency logo, "photo à venir", energy label), and blank pictures. Compared:
     every fingerprinted photo of both galleries (`dedup.load_photos`: `photo_hashes`, plus the rows of
     `photo_gallery`; `full_gallery`), without what the gallery names a logo, an energy label or a site plan.
   - `contained`: the single photo of the smaller gallery is in the other gallery, with surfaces within 0.5 m² and
     the same room count stated on both sides ("What the second review taught").
   - `photos+description`: 1 photo in common when one of the two listings has at most 3 photos, and a
     description similarity of 0.6 or more.
   - `facts`, `placeholder`: see "What the first review taught" and "What the second review taught".
   - `description`: similarity of 0.85 or more, only when one of the two has no usable photo. (Two listings that
     both have photos, none in common, are not grouped on their text: lots of one programme share their text.)
   Description similarity = Jaccard of the word 3-grams, lower case, without accents, numbers (prices, surfaces,
   references, phones), the usual closing sentences (fees, deposit, Géorisques) and every 3-gram seen in 3 or more
   communes (an advertiser's template). Fewer than 12 3-grams: not comparable. A text less than half as long as the
   other (Jinka cuts descriptions) is compared by the share of it found in the long one.
3. **Two dwellings, not one** (the evidence is then reported as a "twin" pair and the rows stay apart): different
   floors when both are known; different lot numbers (5+ digits, same length); two rows of the landlord's own site
   (`single_inventory_sources`: in'li, CDC Habitat hold one entry per dwelling); on any one site, two references
   of one advertiser unless both rows state the same floor (an agency does publish one flat again under a new
   reference: such a group carries `"note": "two references on one site"` in `listing_dups.evidence` and comes
   first in `dedup --report`; two rooms of one flat-share, "chambre 1" / "chambre 2", are grouped the same way). The lots of a new-build programme share their photos and their text, and typically differ
   by a few euros: they are several flats to rent, not one flat at several prices.
   `group_twin_lots = true` groups them too, in groups of kind `lots` (one card per programme and surface).
4. **Groups**: confirmed pairs are merged surest first (`origin`, `reference`, then photos in common, then
   description similarity; the rent gap only orders otherwise equal candidates, e.g. an aggregator copy without
   floor nor reference joins the twin lot with the nearest rent). A merge is refused when any member of one side
   fails 1 or 3 against any member of the other: no chaining (A like B and B like C does not make A and C one flat).
5. Listings known from alert e-mails only (no photo, a line of text) are therefore grouped only by a shared
   reference or a full, near-identical description.

Everything is recomputed from the stored rows and fingerprints in well under a second, at the end of every
`collect` and by `dedup`, `features --all` and `cities`; only what changed is written.

#### Review of the doubtful pairs

The owners confirm or reject the pairs the rule is not sure about, on the dashboard page "Doublons à vérifier".
Code: `features/dedup.py` (`classify`, `near_rule`, `resolve_decisions`, `assemble`) and `appart/dupreview.py`
(decisions, queue, report); tables `dup_candidates` and `dup_decisions` above; thresholds in `[dedup]`. The classes
decide what is SHOWN for review, never what is grouped.

**Classes.** Every candidate pair gets a class and the name of the rule that decided:

| Class | Stands | Rule names (`dup_candidates.rule`) |
|---|---|---|
| `sure` (not stored) | grouped | `origin`; `reference` in one commune; `photos`: 3+ photos in common (`sure_photo_matches`) or 2 with a description similarity of 0.6+; `photos:contained` / `photo:contained`: the smaller gallery is inside the other; `facts:decimal`, `facts:supported`, `photos+facts`, `photo+text+facts`, `description+facts`: the exact facts, alone when both surfaces have decimals, else with a photo or the text; `placeholder:unique`; `lots`: twin lots on two floors, with two lot numbers of one advertiser, or two entries of a landlord's site with two surfaces or rents. |
| `probable` | grouped | `photos:few` (2 photos, no text to confirm); `description:identical` (similarity >= `desc_identical` = 0.97, no photo to compare); `reference:cross-commune`; `placeholder:picture` (evidence `picture`). |
| `uncertain` | grouped | `description` (0.85 to 0.97, no photo to compare); `photo+text` (1 photo and a similar text); `new-reference` (one advertiser, a new reference, same floor); `cross-commune` (any evidence but a reference, two communes within 1 km). |
| `near_miss` | NOT grouped as one flat | `facts`: same commune and rooms, no other floor, surfaces within `near_surface_m2` (0.5), rents within `near_rent_eur` (15) or `near_rent_pct` (1 %), no photo nor text in common; `placeholder:facts`: the same when one of the two is an e-mail placeholder; `text:similar`: description similarity >= 0.6 without a photo in common; `photo:one`: a single photo in common; `placeholder:picture`: a placeholder and the row holding its picture whose facts disagree; `veto:reference`: evidence, but one advertiser with two references and a floor unknown (kind `lots` today); `lots:same-floor`: evidence, two lot numbers or two rows of the landlord's site on ONE floor; `chain-guard`: a confirmed pair refused because another member of the group cannot be that flat. |

One row of `dup_candidates` is one question. Grouped pairs: inside a flat, the ties that hold it together when the
surest are taken first (a listing tied by a sure pair is not a question, whatever its other pairs). Near misses: one
row per pair of flats, the likeliest pair. A pair that has a decision, or whose two flats a decision already keeps
apart, is not a question.

**Decisions** (`dup_decisions`) are authoritative and survive every recomputation:

- `same`: the two listings are one flat whatever the rule says (a veto, no evidence, not even the candidate
  conditions). The decision bridges what the rule tied to each of them: both groups become one, nobody is left out,
  and the chaining guard keeps working inside each side only.
- `different`: no group may hold both, also through other listings. Ties are made surest first, so when a chain of
  evidence would put the two together, the WEAKEST tie of the chain is the one left out (`Result.splits`, a
  `split:` line in `dedup --report`).
- `lots`: same programme, another dwelling: never one flat, always one group, of kind `lots` (also with
  `group_twin_lots = false`).
- Conflicts: decisions that cannot all hold (A = B, B = C, A ≠ C) never raise. They are read newest first
  (`decided_at`, then `id`): the one that cannot hold with more recent ones is ignored, kept in the table, shown as
  "en conflit" in the dashboard and printed by `dedup --report` as `PROBLEM    decision #n ... is ignored: it
  contradicts the more recent #m, #k`. A decision about a listing that no longer exists is a `PROBLEM` line too.
- Keys: `listings.id`, which a change of `source_id` keeps (an e-mail placeholder that becomes the real ad).
- `[dedup] enabled = false`: decisions are stored and applied by the first pass after the switch is back on.

**At once.** `dupreview.apply` runs `dedup.regroup` right after a decision. The costly part of a pass (the pair
evidence: texts, fingerprints, about half a second) only depends on the listings and the fingerprints; it is kept
in memory by the process and reused while they are unchanged, so a decision only assembles the groups again
(about 0.1 s). `regroup` takes the database write lock before reading (`BEGIN IMMEDIATE`): a decision and the hourly
`collect` cannot overwrite each other's groups.

**Feedback.** Each decision keeps the class and the rule its pair had (`class_at`, `rule_at`); `dedup --report`
prints, per class and rule, how many were confirmed (`same`), rejected (`different`) or called twin lots. Nothing is
tuned automatically.

**What the first review taught** (12/11/2026: 132 decisions, 116 by the model reviewer; every rule below has its
switch or threshold in `[dedup]`, and was checked against those decisions: without any decision given, the rule
alone settled 56 of the pairs rightly, 1 wrongly and left 79 as questions before; 115 rightly, 0 wrongly, 18 as
questions after. The check is in-sample: the rules were written from these very decisions.)

- `truncated_prefix`: a description the site cut (it ends with "..." or "…"; SeLoger search results stop at about
  500 characters) is compared by the share of its 3-grams found in the other text, its last, possibly half, word
  dropped. Such a pair is then description evidence like any other.
- `strip_city`: 3-grams holding a word (4+ letters) of the listing's own commune name are left out, like the phrases
  seen in 3 communes: a template text ("T4 de particulier à louer sur Aubervilliers…") has nothing distinctive left
  and is not compared.
- Evidence `facts` (`facts_basis`, last in the order of 2.): same commune (INSEE), floors known on both sides and
  equal, surfaces within `exact_surface_m2` (0.1; 0.5 when one site publishes whole m²), and the same rent: equal to
  the cent, or one site's rent rounded to the euro by the other (1 821.84 / 1 822; 1 249.15 and 1 250 are not one
  rent). Never between two rows of a site of `single_inventory_sources`; the vetoes of 3. apply. Class `probable`,
  rule `facts:exact`.
- Description-only evidence needs surfaces within `desc_only_surface_m2` (0.3; 0.5 for whole m²): beyond, the same
  text is two lots (veto `surface`: kind `lots` with `group_twin_lots`, question `near_miss` / `lots:surface`).
  A description pair between 0.85 and 0.97 whose rent, surface and floor also agree is `probable`
  (`description:facts`) instead of `uncertain`.
- `room_veto`: a room of a flat-share never merges with another listing, whatever they share. A room = a reference
  ending in `chambre<N>`, a title saying so ("Chambre disponible…", "Chambre en colocation…"), `home.room_only` of
  the AI sheet, or a rent per m² under `room_rent_ratio` (half) of the commune's median. Exceptions: the same
  reference on both rows (one room published twice), and a single "room" at the very rent of the other row (a whole
  flat filed under the site's flat-share heading).
- `house_floors`: no "other floor" veto between two houses (`property_type`).
- Near misses on the facts alone: rents within `near_rent_eur` = 5 EUR (was 15 EUR / 1 %: every decided pair 9 EUR
  or more apart was two flats, every pair within 1 EUR one flat).
- `programme_min_lots` (2): when that many pairs of one programme (same advertiser, same commune) were decided
  `lots`, its other pairs that look alike (description similarity 0.6+) without being confirmed as one flat are
  lots too: grouped on the card (evidence `programme`, rule `lots:programme`, class `sure`), no question each.
- **Presence of a flat** ("Cross-site re-check"): every listing carries `uncheckable` (true for a row of a
  browser-fed site without an ad page to open: mail-only SeLoger placeholder) and `flat_state`, computed at each read
  over the publications of ITS flat (itself when published once; the same `flat_id` in a group): `removed` when
  every publication is removed; `unknown` ("état inconnu") when the only publications not removed are uncheckable
  rows that no e-mail or capture has shown for `[recheck] placeholder_unknown_days` (7) days — nothing says the flat
  is still offered and nothing can be asked; `online` otherwise. `dup.card_state` is the same over every member of
  the group (the card), and each `dup.publications[]` entry has `uncheckable`. **A statistic must count a flat as
  online only when `flat_state` is `online`**; the stored `status` of the rows is untouched and nothing is deleted.
- A group of kind `lots` can hold a flat published several times AND another lot: `listing_dups.flat_id` (the
  smallest listing id of the flat) says which publications are one flat; the read layer gives `dup.flat_id`,
  `dup.n_flats` and `publications[].flat_id` (null on a database not yet regrouped), and the card says "même
  logement" / "autre lot".
- `review_archive_days` (7): a pending pair whose two listings were removed that long ago is `archived`: out of the
  counts, of `dup-cases` and of the page unless asked ("Aussi les annonces retirées"), still decidable.

**What the second review taught** (18/11/2026; the owner: "there are still very obvious cases you could guess, notably all
the cases where only the agency changes (and therefore the reference), or only the rent: it is necessarily the same.
Especially if the photos of one are included in the photos of the other"). 173 decisions (57 by the owners); every rule
has its switch or threshold in `[dedup]` and was run against those decisions WITHOUT giving them to the rule (in-sample:
the rules were written while looking at these decisions and at the queue). Before: 123 pairs settled rightly, 7 not
(6 pairs decided "same" / "lots" that the rule left apart without asking, 1 contradiction below), 43 left as
questions. After: 144 rightly, 6 not (the same ones but one), 23 questions; no rule merges a pair decided
`different` / `lots`, nor separates one decided `same`. Queue of 18/11: 170 pending pairs (111 to review + 59
probable) before, 42 (27 + 15) after; 648 groups before, 683 after (59 flats gained a publication, none was split).

- **a. Containment** (`contain_basis`, `contain_share`, `contain_single_surface_m2`; `Corpus.contained`): when the
  smaller gallery (distinct real photos, generic ones and logos left out) is inside the other one, the two listings are
  one flat whatever agency, reference and rent: all of 2 photos, 80 % of 3 or more (and at least 2) -> basis `photos`,
  class `sure`, rule `photos:contained`, `evidence.contained` = size of the smaller gallery. ONE photo of one (a
  listing known by its result card, or whose other pictures were never uploaded) -> basis `contained`, rule
  `photo:contained`, only with surfaces within 0.5 m² and the same room count stated on both sides. The candidate
  conditions and every veto of 3. stay (another floor, lot numbers, the landlord's own site, flat-share rooms). A
  gallery of 1 or 2 photos found inside the galleries of two listings that cannot be one flat (the programme's picture
  on the cards of two lots) proves nothing (`dedup._unambiguous`): back to `photos:few` / near miss `photo:one`.
  With it, `full_gallery`: 20 281 fingerprints instead of 13 582, which alone turned 5 one-photo near misses into
  6-photo matches. Alone on the decisions: +9 right, 0 wrong, 15 pending pairs settled.
- **b. Exact facts** (`facts_decimal`, `decimal_surface_m2`, `facts_rent_eur`, `supported_sure`): the stated precision
  matters. Two sites stating the same surface to the cm² (81.42 = 81.42, both with decimals, within 0.05), in one
  commune, with the same room count stated on both sides, no other floor (one may be unknown) and the same rent within
  1 EUR: evidence `facts`, class `sure`, rule `facts:decimal` (some 50 decided pairs of that kind, all "same", 6 of them with
  a floor unknown; each agency often has its OWN photos: no photo in common is no objection). Why 1 EUR: in'li's ads on
  SeLoger are 1 EUR dearer than on its own site; decided pairs 3 to 17 EUR apart were all two lots of one programme, so
  a "small relative gap" is NOT accepted on the facts alone (a flat listed again at another price is recognised by its
  photos or its reference). In whole m² (65 = 65) the first rule stands (floors known and equal, rent equal or
  rounded): `probable` / `facts:exact`, unless a photo or the text is shared too (`facts:supported`, `photos+facts`,
  `photo+text+facts`, `description+facts`: `sure`). Why the 34 `facts:exact` pairs were held back: nothing was
  wrong, the class `probable` was simply never promoted; 24 of them are now sure. Alone: +12 right, 0 wrong, 45 settled.
- **c. References count inside one advertiser only** (`advertiser_refs`, `lot_ref_spread_digits`, `landlord_ids`,
  `landlord_lots_sure`). Another agency, and therefore another reference, is no counter-evidence: the veto
  `lot reference` needs ONE numbering (`Corpus.one_numbering`: the same advertiser on one site, a row of the landlord's
  own site, or two numbers differing by their last 3 digits only: 389690 / 389722), the veto `reference` and the doubt
  `new-reference` need the same site AND no two different agency names; the site of an aggregator row is the site it
  copied (`dedup.site_of`: two Jinka rows copied from Bien'ici and ParuVendu are two sites). Checked on 18/11: the 17
  pairs held by `lot reference` (CDC Habitat 0070-0038xx, SNI_/A952- numbers, QWACIO "PRV 060197" / "PRV 060166") and
  the 7 by `two entries of the landlord's own site` (in'li PRV-3863xx, other surfaces) are all real lots: both vetoes
  are right and kept, and such pairs on ONE floor are no question any more (`lots`, class `sure`; still asked: the same
  surface and rent under two ids of a landlord's site, maybe one lot listed again). The lot id of a row of a
  landlord's own site is its reference when it states none (`Corpus.ref`: in'li `PRV-341249`), and matches a
  distributor's reference that holds it (`dedup.embedded_ref`: "LF-PRV 341249-COLOMB", "DF-409 40004 3010-BO"; never
  the start of a longer number): evidence `reference`; another lot id of that numbering is the veto. Alone: +8 right,
  0 wrong, 30 settled.
- **d. E-mail placeholders** (`placeholder_facts`; `Corpus.placeholder_exact`, done in `assemble`): a row
  `img-<picture key>` has no picture file, no text, no floor. One whose commune, room count, surface (0.1 m²; 0.5 when
  a side is in whole m²) and rent (1 EUR: the e-mail rounds) match exactly ONE flat (all the rows it matches or nearly
  matches, on any site, are already one flat) is folded into it: basis `placeholder`, rule `placeholder:unique`,
  class `sure`. Two flats: the question stays (`placeholder:facts`); two placeholders alone: the question stays; a
  flat that is a lot of a programme with known twin lots (a twin pair, or a `lots` decision): the question stays too
  (`placeholder_programmes = false`: the e-mail states neither floor nor lot. Decision #212, taken by an owner the
  evening the rule went live: the CDC Habitat e-mail of a T4 of 82 m² at 1 859 EUR in Colombes is NOT the lot at
  1 858.64 EUR whose SeLoger ad was already captured; the 6 other placeholder pairs he decided that evening were
  "same", as the rule said). What
  the data says: of 176 placeholders only 4 have a real SeLoger row with their facts (`mail.resolve_placeholder` and
  `captures._adopt_placeholder` already rename a placeholder as soon as a captured gallery holds its picture): the
  others are ads the owner's browser never opened, and their twin is the SAME FLAT ON ANOTHER SITE. A wrong fold is
  cheap and heals itself: the row holds nothing to hide, and gets its floor, reference and photos (and is judged
  again) when the ad is captured. Alone: +1 right, 0 wrong, 49 settled (48 placeholders folded).
- **Separations re-verified on the decisions**: different known floors, surfaces beyond the tolerance, two lot numbers
  of one advertiser (`lots`), flat-share rooms, the same text for two surfaces: no pair decided `different` or `lots`
  is merged by the rule, with ONE exception that predates these rules and is left to the owners: decision #175
  (#1955 Jinka/LocService and #2031 SeLoger/LocService, Argenteuil, 70 m², 1 200 EUR, decided `different` on 13/11 when
  the SeLoger pictures were not uploaded yet). Today their 4 photos are the same 4, and the Jinka picture address holds
  SeLoger's reference (197238). The decision wins (`split:` line of `dedup --report`) until an owner changes it.

- **Model review of what was left** (18/11/2026, `decided_by = "claude"`, each pair read and its photo files looked
  at when both sides had some): 33 decisions, 29 `same` (the same rooms on the photos of two agencies or of the owner
  and an agency, the same text, an ad put on line again) and 4 `different`, no `lots`; 2 more were refused because an
  owner had just decided the pair himself. Left as questions: a placeholder matching two lots of one in'li residence,
  a Foncia pair whose Leboncoin photos are not uploaded yet (the photos will settle it), three pairs under 95 %.
- **The dashboard process keeps the rule code it loaded at start**: a decision taken on the page regroups with the
  rules of THAT process until it is restarted (seen that evening: the queue went back to 133 pairs after a decision on
  the page). Any `dedup` / `dup-decide` command and the hourly `collect` apply the current rules again.

**Automatic reviewer.** `decided_by = "claude"` (`dupreview.AI_DECIDERS`) marks a decision taken by a model
reviewer on the evident cases, with its one-line reason in `note`. A human decision always wins: an owner may
change or delete a decision of `claude` (it then carries his profile), and `dupreview.decide` / `change` / `revoke`
raise `Superseded` when `claude` tries to replace or delete a decision of an owner, whatever the route (command:
exit 1; API: 409). `claude` may revise its own decisions. `queue()["counts"]["by_claude"]` counts them; the
dashboard tags them "tranché par Claude", filters on them and announces them above the queue.

**Reviewer tooling.** `dup-cases --json` prints `{count, cases}`; each case: `class`, `rule`, `stands` (`same` |
`lots` | `apart`), `created_at`, `evidence {basis, veto, photos_in_common, description_similarity, same_commune,
distance_m, rent_gap, reference_match, photos, photo_pairs, placeholder, note}` and the two listings `a`, `b`, each
with `id` (what `dup-decide` takes), `key`, `source`, `source_id`, `origin`, `url`, `title`, `status`, `rent_cc`,
`rent_hc`, `charges`, `total_cost_month`, `total_cost_complete`, `surface`, `rooms`, `bedrooms`, `floor`,
`floors_in_building`, `city`, `postal_code`, `address`, `lat`, `lon`, `geo_precision_m`, `agency_name`,
`reference`, `published_at`, `first_seen_at`, `last_seen_at`, `removed_at`, the full `description`, `photo_urls`,
`thumbnail_url`, `local_photos` (absolute paths of the picture files this server holds: the photo cache
`var/photos/<listing id>/` for the collected sources, the copies sent by the owner's browser under
`var/captures/photos/<site>/<id>/` for leboncoin / seloger; nothing is downloaded) and `group` (null, or `{label,
kind, other_members: [{id, key, url, rent_cc, surface, floor, status}]}`). Order: uncertain, near_miss, probable,
then the review score.

**Dashboard API** (`web/dash/dups.py`; listings are named by `source:source_id`): `GET api/dups/cases?state=
pending|decided&offset=&limit=` (paged; pending: uncertain, then near misses, then probable), `GET api/dups/count`,
`POST api/dups/decisions {a, b, decision, profile, note}` (also a pair never proposed), `POST api/dups/separate
{key, profile}` (one publication out of its group: `different` with every other member), `PUT` /
`DELETE api/dups/decisions/{id}`. Every write answers with the decisions, `outcome {applied, reason, conflicts,
splits}`, the new counts and `changed` (`[{key, dup_group, dup}]`: the new group of every listing the decision
touched, so the page regroups its cards without reading the whole list again). `profile` is `p1`, `p2` or `claude`.
For speed the page never waits for the whole list: `GET api/dups/cases?full=1&limit=10` gives complete cases (each
side with its `listing`: the fields the page shows and `photos [{src, thumb, match}]`), `GET api/dups/sides?keys=
k1|k2…` the complete listings of the next cases (read straight from the database, kept in memory while the row is
unchanged), `GET api/dups/thumb/<listing id>/<n>` a JPEG at most 640 px wide of a picture this server already holds
(the files of `local_photos`; never a request to another host).

#### Merged gallery

`appart/features/gallery.py`; thresholds in `[dedup]` (`gallery_*`). A card shows one flat; before, it showed the
photos of its primary publication only, so a photo that only another publication had was lost. Now:

- **Unit**: the FLAT (`listing_dups.flat_id`), never the group: the lots of a `lots` group are not mixed; a lot
  published once keeps its own photos (`photos_merged` null).
- **Union** of the photos of every publication of the flat, active, missing or removed (a removed one may hold the
  only copy). Left out: the single result-card thumbnail of a listing known by its card only (`photos_origin` =
  `thumbnail`) when another publication has real photos.
- **Same picture** (one entry): fingerprints `phash` within `photo_max_hamming` (6 of 64, the threshold of the
  duplicate detection) AND `vhash` within `gallery_max_vhamming` (8) AND proportions within
  `gallery_ratio_tolerance` (15 %: a 4:3 crop of a 3:2 photo is still that photo); or the same URL; or the same
  picture key of one site (seloger UUID, leboncoin file name). Each photo is compared with the FIRST photo of a
  cluster (no chaining). On the real data the dHash alone is bimodal (copies: 0 to 6 bits, different pictures: 10+)
  but two shots of one room from nearly the same spot were seen at 4 bits: their `vhash` differ by 11, they stay two
  photos. Mirrored variants are not searched: they stay as two photos.
- **Same picture framed differently** (`features/cropmatch.py`, table `photo_crop_pairs`): a site that cuts a strip
  off a picture, adds or removes margins, or zooms in gives other fingerprints. Second stage, only between photos of
  ONE flat, of two DIFFERENT publications, both fingerprinted, neither generic, that the fingerprints call different:
  uniform margins trimmed, ORB keypoints + ratio test, a scale + translation transform fitted by RANSAC (rotation
  under 2 degrees, at least 20 agreeing keypoints, the shared part at least 80 % of the smaller frame); then the
  aligned shared parts must be one picture: both difference hashes within 10 bits, correlation >= 0.95, and local
  agreement (6 x 6 cells: 90 % agree, 10th percentile >= 0.70). The local test is what keeps two shots of one room,
  two plans of twin lots of a programme (same title block, other walls) and a virtually furnished copy as TWO
  photos. Each pair is compared once per `cropmatch.VERSION` (verdict stored, positive or not, keyed by
  `gallery.photo_id` = hashes + size + weight of the two files): in the dedup step, `gallery_crop_pairs_per_run`
  pairs per collect (about 25 ms a pair), all with `dedup --photos-all`; never at request time (`merge` only reads
  the positive verdicts: `gallery.load_crops`). Such an entry carries `variant: "crop"`. Looked at one by one
  (`tools/cropmatch_labels.json`, `tools/eval_cropmatch.py`): 85 pairs of one picture, 83 hard negatives; no false
  merge, 1 copy missed (other exposure + watermark): a doubtful pair stays two photos. On 13/11/2026: 117 photos
  shown once instead of twice, on 94 of 490 merged flats.
- **Stale rows**: a row of `photo_gallery` whose URL is no longer among its listing's photos (the site replaced a
  picture, an uploaded file was moved away) is never read (`merge` goes by the current photos) and is deleted by the
  next `gallery.refresh` (`gallery.prune`); the verdicts about the FILE stay.
- **Generic pictures** (`photo_gallery.generic`: a fingerprint seen on listings of `generic_min_communes` = 3
  communes, over the first photos of every listing and the galleries of the grouped ones): never the same as a real
  photo; two generic ones are one only within `generic_max_hamming` (2), so a logo repeated in a gallery or on two
  sites is shown once and two energy labels stay two.
- **Unverified**: a photo without fingerprint (remote picture of leboncoin / seloger not uploaded by the owner's
  browser, host of the block-list, download failed or gone, beyond the cap, blank) is "unverified different":
  always kept, merged only with its own URL / key (`verified: false`), and placed AFTER every verified photo (it may
  repeat one of them), in its own order. The unverified photos of a publication are `collapsed: true` (shown on
  request only) when the verified real photos (not generic) are at least as many as its unverified ones and at least
  3 (`gallery.MIN_REAL`): that publication is then not the flat's only real gallery. Order: verified, unverified
  shown, unverified collapsed. With no verified photo at all nothing moves. Once the extension uploads the pictures
  they are fingerprinted by the next `collect` and are ordinary photos again (merged with their copies). Never given
  to the model (`enrich.merged_inputs` takes verified photos only). On 13/11/2026: 1 772 such photos (SeLoger) on
  197 of 434 merged cards, collapsed on 176 of them.
- **Copy kept**: one that still resolves first (a file held here, or the URL of a publication that is not removed),
  then, among copies framed differently, the one showing the MOST of the scene (the picture that contains the
  others) unless its pixel density is under 60 % of the sharpest copy's (`gallery.DENSITY_FLOOR`: then the sharpest);
  then the largest picture (width x height), the largest file, a file held here rather than a URL, the primary's.
- **Order**: the primary publication's order; each other publication (by status, then id) puts its extra photos
  right after the photo they followed in its own gallery, at the end when they followed none. Then the
  kinds reorder it ("Photo kinds" below): floor plan first, logos / energy labels / site plans after the real
  photos, the unverified photos after all of them. Deterministic.
- **Pending**: while a photo that may be looked at (uploaded file, or URL of a collected source on an allowed host,
  within the cap) has no row yet, `photos_merged` is null and the card shows the primary's own photos as before
  (never the same photo twice for want of fingerprints).
- **Where**: `gallery.refresh` (dedup step of `collect` / `captures`, `dedup --photos-all`) fills `photo_gallery`:
  uploaded files and files of the photo cache are read, the others downloaded (collected sources only, never a host
  of `photosrc.blocked`, redirects checked hop by hop, `gallery_pause_seconds` between two requests to a host,
  `gallery_workers` hosts at a time, 3 MB per photo, each photo tried once). `gallery.merge` (pure: no file, no
  network, integers only) runs in the read layer (`attach_dups`) at each load: a decision of the owners, a split or
  a new member changes the gallery at the next read, nothing is stored. A new member's photos are fetched by the
  next `collect` (the card shows the primary's own photos meanwhile).
- **Enrichment** (`enrich.merged_inputs`): the photos given to the model for a publication of such a flat are the
  first 6 entries of the merged gallery the server can open, when they are not all among the publication's own
  first 6 (then nothing changes: same input, same hash). `input_hash` then covers the description and those
  pictures, each named by its copy in the OLDEST publication showing it, so a better copy or a new publication of
  the same pictures does not cause a new enrichment; another set of pictures does. Files: copies named
  `merged_<n>.<ext>` in the listing's photo folder.
- **Dashboard** (`web/dash/adapter.py`, `_merged` / `merged_slim`): each listing keeps its own `photos`; the full
  listing (`api/listing`) adds `photos_merged` (addresses), `photos_pubs` (keys `source:source_id` of the
  publications showing at least one of them), `photos_sources` (per photo: positions in `photos_pubs`),
  `photos_unverified` (positions of the photos never compared), `photos_own_at` (per own photo: its position in the
  merged gallery), `photo_count_merged`, `photo_count_main` (photos before the unverified ones: the card's counter)
  and `photo_count_hidden` (unverified photos shown on request only). The list (`api/listings`) only carries
  `photo_count_merged` (and the two other counts when some photos are unverified), with the PRIMARY publication (the list must stay under its 1.5 MB budget: 1.46 MB gzipped on 13/11/2026, 1.45 without this
  key). The page (`store.js` `mergeMembers`, `photoNote`; `cards.js` `photoBrowser`): the card's counter gives the
  merged size at once; the merged photos are fetched with the full listing when the pointer reaches the photo (or at
  the first arrow / swipe / opening, which waits for them); the detail and the full-screen viewer show the merged
  gallery, the viewer says "Aussi dans l'annonce Bien'ici" / "Photo de l'annonce in'li". Unverified photos: the
  counters read "3 / 29 + 29 photos non comparées", then "non comparée 2 / 29"; the viewer shows them after a gap
  under "Photos de l'annonce SeLoger, non comparées — peuvent répéter les précédentes"; the collapsed ones are out
  of the card's carousel and behind "Voir aussi les N photos non comparées" (viewer and detail). The review page of the doubtful pairs keeps comparing each publication's own
  photos; a decision taken there answers with the new `photo_count_merged` of the listings it touched (`changed`).
- **First backfill** (13/11/2026, `dedup --photos-all`): 1 120 listings sharing a flat, 7 955 photos fingerprinted
  (2 280 uploaded files, 2 916 from the photo cache, 2 759 downloaded from the four collected sites in about 15
  minutes, 546 MB of new files, 10 failed, none refused).

#### Photo kinds

`appart/features/photokind.py` (what a picture is), `gallery.arrange` / `gallery.merge` (where it goes); `[dedup]
kind_ai`, `kind_ai_per_run`. The owner wants the floor plan as the FIRST photo of every card.

- **Kinds** (`photo_gallery.kind`, per photo, with `kind_by` and `kind_version` = `photokind.VERSION`): `plan` (2D
  floor plan of one dwelling) | `plan_3d` (axonometric view) | `situation` (site plan, map, plan of a whole
  programme) | `dpe` (energy label) | `logo` (logo, banner, page of text, form, screenshot, collage) | `photo`.
  NULL: not named (yet). A `generic` picture (seen in 3 communes) not named otherwise counts as `logo`.
- **Which photos**: every fingerprinted row of `photo_gallery`, i.e. ALL photos (cap `gallery_max_photos` = 40) of
  the listings that share a flat AND of the active listings inside the default hard cuts of the dashboard
  (`gallery.eligible`: rent with charges, stated or estimated, <= 2000; surface >= 65; rooms >= 3; not furnished;
  drive <= 45 min when known), since a plan is usually among the last photos. Collected sources: downloaded within
  `gallery_fetch_photos_per_run` per collect (all: `dedup --photos-all`); leboncoin / seloger: uploaded files only.
- **Statistics first** (`photokind.measures`, `by_rule`; once per file, about 30 ms): paper-white share, colour,
  long horizontal / vertical strokes, small ink components (labels), spread of the ink. `photo` (not a candidate)
  and `plan` (`sure_plan`: narrow) are final, `kind_by` = `rule`. Everything else is the UNCERTAIN BAND (about 3 %
  of the pictures: half of the plans, the logos, pages of text, 3D plans, some very white rooms).
- **Second opinion, uncertain band only** (`photokind.ask`, `kind_ai`): one call of the Claude Code CLI (model and
  binary of `[enrich]`) on a copy of the image alone, strict JSON `{kind, sure, surface_m2, rooms, lot, floor,
  programme}`; stored once per FILE and detector version in `photo_kind_ai` (key `gallery.photo_id`), shared by
  the copies of that file; `kind_ai_per_run` pictures per collect. `kind_by` = `ai`; a "plan" the model was not sure
  of is kept a photo (`ai-unsure`). Without an answer the picture is not named and keeps its place. The model is
  also shown the plans named by the statistics when a gallery (listing or duplicate group) holds SEVERAL distinct
  plans, to read what they print (`kind_info` = `{surface, rooms, lot, floor, programme}`).
- **Order of a gallery** (a listing's own `photos` and a flat's `photos_merged` alike): this dwelling's plan(s),
  then 3D plans, then the photos in the listing's order (unnamed pictures included), then `plan_other`,
  `situation`, `dpe`, `logo`; in a merged gallery the photos that could not be compared come after all that.
- **Which plan is this dwelling's** (`gallery.plan_roles`; roles are computed at read time, never stored):
  `plan_match` = the lot printed is in the listing's reference, or the surface printed is within 1.5 m2 of the
  listing's (and the room count does not differ); contradicted = more than 3 m2 away.
  Plans of ONE dwelling (a single plan, or several printing the same lot / surface: the levels of a duplex):
  `plan_own` when matched, `plan` when nothing tells; both come first. `plan_unknown` (keeps its place) only when
  the surface contradicts and the room count does not confirm (a surface read on a small picture is not reliable
  enough to send the only plan away). Plans of SEVERAL dwellings: matched ones `plan_own` (first, in order), those
  printing another lot / surface `plan_other` (after the real photos), those printing nothing `plan_unknown` (in
  place); none matched: all `plan_unknown`, none comes first.
- **Read layer**: `photos` is in display order; `photos_kinds` (parallel: role or kind, null when not named) and
  `photos_pos` (position of each photo in the listing's own order) on the FULL listing only; each `photos_merged`
  entry carries `kind` and `variant` there. The slim view (`readlayer.slim`, `export-slim`) has none of them: its
  `photos` are in display order (the plan first) and that is all. Dashboard: `photos_kinds` /
  `photos_merged_kinds` in the detail (`api/listing`), one boolean `plan` (the card's gallery opens on the
  dwelling's plan; absent = no) in the list.
- **Enrichment input** (`enrich.merged_inputs`): at most ONE plan of this dwelling (`plan_own` / `plan`) plus real
  photos up to `max_photos`; other kinds only when there is nothing else. Re-enrichment only through `input_hash`.
- **Figures** (13/11/2026; `tools/photokind_labels.json`, `tools/eval_photokind.py`): 375 pictures looked at one by
  one (128 plans of varied styles, 247 others: 26 3D plans, 51 logos / pages / banners, 2 site plans, 168 photos
  among which the whitest rooms). Statistics alone: 66 plans, none wrong. With the model's answers: 119 of 128
  plans, none wrong (precision 1.00, recall 0.93; the 9 missed keep their place). Live: 7 216 distinct pictures =
  6 902 photo and 124 plan by the statistics, 190 uncertain; 151 active cards have a plan, 150 show it first.

### One listing (fictional example in the exported shape)

`photos` and `description` are shortened here. The values are invented; the shape is the exported one.

```json
{
 "id": 284,
 "source": "cdchabitat",
 "source_id": "900920",
 "status": "active",
 "first_seen_at": "2026-11-12T00:36:49Z",
 "last_seen_at": "2026-11-12T00:36:49Z",
 "missing_since": null,
 "removed_at": null,
 "removal_evidence": null,
 "last_check_at": null,
 "last_check_result": null,
 "detail_fetched_at": "2026-11-12T00:36:49Z",
 "updated_at": "2026-11-12T00:36:49Z",
 "url": "https://www.cdc-habitat.fr/annonces-immobilieres/location/ile-de-france/hauts-de-seine/-/900920",
 "title": "4 pièces - 6ème étage - 95m²",
 "rent_cc": 1999.24,
 "rent_hc": 1688.32,
 "charges": 310.92,
 "charges_known": true,
 "surface": 95.0,
 "rooms": 4,
 "bedrooms": null,
 "city": "EXEMPLEVILLE",
 "postal_code": "92000",
 "insee": "92000",
 "address": "12 RUE DE L'EXEMPLE",
 "lat": 48.90000,
 "lon": 2.25000,
 "geo_precision_m": 0.0,
 "floor": 6,
 "floors_in_building": null,
 "elevator": true,
 "parking": "yes",
 "parking_rent": null,
 "cellar": null,
 "balcony": true,
 "terrace": true,
 "furnished": null,
 "dpe": "C",
 "ges": "C",
 "year_built": 2026,
 "heating": "Collectif Chaudière gaz",
 "air_conditioning": null,
 "exposition": null,
 "description": "Grand 4 pièces neuf avec terrasses et parking, disponible immédiatement (texte d'exemple)…",
 "photos": [
  "https://referentiel-photos.cdc-habitat.fr/photos/0000000000000000000000000000EX01.jpg",
  "https://referentiel-photos.cdc-habitat.fr/photos/0000000000000000000000000000EX02.jpg",
  "..."
 ],
 "published_at": null,
 "available_at": null,
 "agency_name": "CDC Habitat",
 "reference": "A000-900752",
 "housing_category": "libre",
 "rent_capped_hint": null,
 "property_type": "flat",
 "origin": null,
 "origin_id": null,
 "dup_group": "dup-102",
 "features": {
  "location": {
   "lat": 48.90000,
   "lon": 2.25000,
   "precision_m": 0.0,
   "basis": "exact"
  },
  "stations": {
   "rer_a": {
    "station_id": "IDFM:71517",
    "station": "La Défense",
    "line": "RER A",
    "station_lines": [
     "Métro 1",
     "RER A",
     "RER E",
     "T2",
     "Transilien L",
     "Transilien U"
    ],
    "distance_km": 4.658,
    "distance_km_min": 4.658,
    "distance_km_max": 4.658,
    "peak_trains_per_hour": 24.5,
    "offpeak_trains_per_hour": 15.2,
    "minutes_to": {
     "La Défense": {
      "minutes": 0,
      "line": null
     },
     "Châtelet-les-Halles": {
      "minutes": 10,
      "line": "RER A"
     },
     "Paris Saint-Lazare": {
      "minutes": 13,
      "line": "Transilien L"
     }
    },
    "walk_min": 75.7,
    "walk_min_min": 75.7,
    "walk_min_max": 75.7,
    "bike_min": 24.2,
    "bike_min_min": 24.2,
    "bike_min_max": 24.2
   },
   "transilien_j": {
    "station_id": "IDFM:72287",
    "station": "Le Stade",
    "line": "Transilien J",
    "station_lines": [
     "Transilien J"
    ],
    "distance_km": 0.976,
    "distance_km_min": 0.976,
    "distance_km_max": 0.976,
    "peak_trains_per_hour": 6.0,
    "offpeak_trains_per_hour": 4.0,
    "minutes_to": {
     "La Défense": null,
     "Châtelet-les-Halles": null,
     "Paris Saint-Lazare": {
      "minutes": 16,
      "line": "Transilien J"
     }
    },
    "walk_min": 15.9,
    "walk_min_min": 15.9,
    "walk_min_max": 15.9,
    "bike_min": 5.1,
    "bike_min_min": 5.1,
    "bike_min_max": 5.1
   },
   "other_heavy_rail": {
    "station_id": "IDFM:72177",
    "station": "Les Vallées",
    "line": "Transilien L",
    "station_lines": [
     "Transilien L"
    ],
    "distance_km": 1.897,
    "distance_km_min": 1.897,
    "distance_km_max": 1.897,
    "peak_trains_per_hour": 10.0,
    "offpeak_trains_per_hour": 6.0,
    "minutes_to": {
     "La Défense": null,
     "Châtelet-les-Halles": null,
     "Paris Saint-Lazare": {
      "minutes": 13,
      "line": "Transilien L"
     }
    },
    "walk_min": 30.8,
    "walk_min_min": 30.8,
    "walk_min_max": 30.8,
    "bike_min": 9.9,
    "bike_min_min": 9.9,
    "bike_min_max": 9.9
   }
  },
  "workplace": {
   "distance_km": 5.518,
   "distance_km_min": 5.518,
   "distance_km_max": 5.518,
   "drive_min": 17.7,
   "drive_min_min": 17.7,
   "drive_min_max": 17.7,
   "drive_method": "valhalla+road_class",
   "drive_free_flow_min": 9.9,
   "drive_road_km": 8.94,
   "drive_back_min": 17.5,
   "drive_snap_m": 6
  },
  "text": {
   "parking": {
    "value": "yes",
    "evidence": "GRAND T4 NEUF TERASSES+ PARKING",
    "kinds": [
     "parking"
    ]
   },
   "cellar": {
    "value": null,
    "evidence": null
   },
   "cooling": {
    "value": null,
    "evidence": null,
    "kind": null
   },
   "through": {
    "value": null,
    "evidence": null,
    "multi_exposure": null
   },
   "top_floor": {
    "value": null,
    "evidence": null
   },
   "shutters": {
    "value": null,
    "evidence": null,
    "kinds": []
   },
   "exposure": {
    "value": null,
    "directions": [],
    "evidence": null
   },
   "rent_cap": {
    "value": null,
    "mentions": [],
    "evidence": null
   },
   "furnished": {
    "value": null,
    "evidence": null
   },
   "flat_sharing": {
    "value": null,
    "evidence": null
   },
   "rooms": {
    "rooms": 4,
    "bedrooms": 3,
    "office": null,
    "evidence": "HONORAIRES. COLOMBES ? GRAND T4 NEUF TERASSES+ PARKING ? DISP"
   }
  },
  "merged": {
   "parking": {
    "value": "yes",
    "origin": "source"
   },
   "cellar": {
    "value": null,
    "origin": null
   },
   "rent_capped": {
    "value": null,
    "origin": null
   },
   "bedrooms": {
    "value": 3,
    "origin": "text"
   },
   "furnished_contradiction": false,
   "rooms_contradiction": false
  },
  "summer": {
   "air_conditioning": {
    "value": null,
    "origin": null
   },
   "cooling_kind": null,
   "top_floor": {
    "value": null,
    "origin": null
   },
   "dpe": "C",
   "year_built": 2026,
   "through": {
    "value": null,
    "origin": null
   },
   "multi_exposure": null,
   "exposure": {
    "value": null,
    "directions": [],
    "origin": null
   },
   "shutters": {
    "value": null,
    "kinds": [],
    "origin": null
   }
  },
  "price": {
   "per_m2": 21.04,
   "basis": "rent_cc",
   "flagged": false,
   "charges_known": true
  }
 },
 "features_computed_at": "2026-11-12T00:44:18Z",
 "price_history": [
  {
   "at": "2026-11-12T00:36:49Z",
   "rent_cc": 1999.24,
   "rent_hc": 1688.32,
   "charges": 310.92
  }
 ],
 "history": [
  {
   "at": "2026-11-12T00:36:49Z",
   "field": "status",
   "old": null,
   "new": "active",
   "note": "first seen",
   "run_id": 3
  },
  {
   "at": "2026-11-12T00:36:49Z",
   "field": "rent_cc",
   "old": null,
   "new": 1999.24,
   "note": "first seen",
   "run_id": 3
  },
  {
   "at": "2026-11-12T00:36:49Z",
   "field": "rent_hc",
   "old": null,
   "new": 1688.32,
   "note": "first seen",
   "run_id": 3
  },
  {
   "at": "2026-11-12T00:36:49Z",
   "field": "charges",
   "old": null,
   "new": 310.92,
   "note": "first seen",
   "run_id": 3
  },
  {
   "at": "2026-11-12T00:36:49Z",
   "field": "surface",
   "old": null,
   "new": 95.0,
   "note": "first seen",
   "run_id": 3
  }
 ]
}
```

## Browser captures (leboncoin, seloger, pap)

Written by the dashboard (`web/dash/capture.py`), read by this backend (`appart/captures.py`,
`appart/capture_parsers.py`). Leboncoin and SeLoger are never requested by the server; the owner's Chrome extension
(`extension`) posts what a page showed while HE was browsing it (`POST api/capture`).

One capture = one file + one row. Both are written together; a capture is never modified afterwards, except `processed_at`.

- File: `var/captures/<site>/<yyyy-mm-dd>/<id>.json` (UTC date of reception; directories 0700, files 0600;
  `APPART_CAPTURES_DIR` overrides `var/captures`). `<site>` is `leboncoin` or `seloger`, the value of `listings.source`.
- Row: table `captures` of `var/dashboard.db`.

| column | |
|---|---|
| `id` | `<yyyymmddThhmmssZ>-<8 hex>`; sorts by time of reception |
| `site` | `leboncoin` \| `seloger` |
| `page_type` | `ad` \| `search` (account, message and other pages are refused) |
| `url` | address of the page as the browser showed it (https, host of the site or a subdomain) |
| `external_id` | ad id guessed from the URL path, same shapes as the alert e-mail links, so it should equal `listings.source_id`; NULL for a search or an unknown URL shape |
| `profile` | `p1` (Alice) \| `p2` (Bruno) \| NULL: whose browser |
| `received_at` | UTC, ISO 8601 |
| `bytes` | size of the file |
| `processed_at` | NULL until a parser has consumed the capture |
| `content_hash` | hash of the page text, computed by the extension (same URL + same hash within 10 minutes is not stored twice) |
| `known` | 1 when the ad was already a listing (same source and `source_id`, or same URL path) at reception |
| `path` | the file, relative to the captures directory |

File content: `{"id", "received_at", "site", "page_type", "url", "external_id", "profile", "login", "known", "capture"}`;
`login` is the HTTP basic-auth user, `capture` is what the extension sent, untouched:

| key of `capture` | |
|---|---|
| `v` | format version of the extension payload (1) |
| `url`, `canonical`, `title`, `lang`, `captured_at` | address, `<link rel=canonical>`, document title, `<html lang>`, browser time (UTC ISO) |
| `site`, `page_type`, `page_type_basis`, `external_id` | the extension's own guesses; `page_type_basis`: `url` or `hint` (page type deduced from the embedded JSON because the URL shape was unknown) |
| `next_page`, `ld_types` | `page` of `__NEXT_DATA__` and the `@type` values of the JSON-LD blocks, when present |
| `meta` | `og:*`, `twitter:*`, `product:*`, `article:*` and `description` meta tags |
| `json` | every embedded JSON blob as raw text: `[{"kind", "id", "type", "text", "chars", "truncated"}]`; `kind`: `next_data` (`script#__NEXT_DATA__`), `ld_json`, `json` (other `application/json` scripts), `state` (inline script assigning `window.__SOMETHING__`, or `__next_f.push`: JavaScript source, not pure JSON). A blob over the size budget has `text: ""` and `truncated: true` |
| `root` | where the main content was taken: `main`, `role-main` or `body` |
| `text`, `text_truncated` | text of the main content, one line per block, at most 200 000 characters. Taken from the sanitised HTML, so text hidden by CSS is included |
| `images` | absolute http(s) image URLs of the main content (`src`, `srcset`, lazy-loading attributes, CSS backgrounds) plus `og:image`, at most 300 |
| `html`, `html_truncated` | sanitised copy of the main content, at most 600 000 characters: no script, style, iframe, SVG, input, textarea, select, editable region, event handler, inline style or `value` attribute; `<form>` tags unwrapped; site navigation, banner, footer and dialogs removed. `class` and `data-*` attributes are kept |
| `content_hash`, `profile`, `extension_version`, `trimmed` | hash of `text`; profile chosen in the extension; its version; what was dropped to fit the 3 MB limit (`html` first, then the largest blobs) |

Newer versions of the extension add `nav` (`load` | `spa`), `blob_fresh`, and on search pages `cards` = `[{id, href,
text, images}]` (compact list of the result cards, never cut), and the table `captures` has `seq`, `supersedes`,
`superseded_by` (the same page view captured again). The backend skips the rows with `superseded_by` set; when
`cards` is present it is the list of the ads the page displayed, each card read from its text lines (Leboncoin:
the same sentences as the HTML card; SeLoger: price, kind, key facts, address only) and completed by the HTML card
when there is one; `blob_fresh: false` marks the blob as stale. None of these fields was present in the first 33
captures studied (the section below); the captures of extension 0.3.0 carry them.

### What the real captures hold (33 captures of 2026-11-12: 14 Leboncoin and 19 SeLoger SEARCH pages, no ad page)

**Both sites are single-page applications: the embedded JSON is the state of the FIRST page loaded in the tab.**
Going to the next result page, or changing a filter, updates `html` / `text` / `images` but not the blob (the 10
Leboncoin pages of one search carry the same 833 270 characters, the 19 SeLoger pages the same 281 756). So the
result cards of `html` say what the page shows; the blob completes the ads it happens to hold. Fresh blob: 1 of 14
Leboncoin captures, 1 of 19 SeLoger captures (plus partial overlaps).

**Leboncoin, search page** (`/recherche?category=10&locations=…&page=N`):

- Blob `kind: next_data` (`__NEXT_DATA__`), `page` = `/recherche` (`/` when the tab was opened on the home page: no
  ad in it). Results: `props.pageProps.searchData.ads[]` (35 per page) and `…searchData.ads_widget[].ads[]`
  (featured ads of a professional); `searchData.total`, `max_pages`. Other keys of `pageProps` describe the visitor
  and are never read.
- One ad: `list_id` (the ad id), `url` (`https://www.leboncoin.fr/ad/locations/<id>`), `subject` (title), `body`
  (EMPTY in search results; filled only in `ads_widget` and, presumably, on the ad page), `price[0]` /
  `price_cents`, `first_publication_date`, `index_date` (last re-indexing), `expiration_date`,
  `images.{nb_images, thumb_url, small_url, urls[], classifications[].is_plan}`,
  `location.{city, zipcode, district, lat, lng, source, type, is_shape}`, `owner.{type: pro | private, name, …}`,
  and `attributes[]` = `{key, value, values[], value_label}`:

  | attribute `key` | value | stored as |
  |---|---|---|
  | `charges_included` | `1` yes / `2` no (present on every ad seen, always `1`) | `1`: `price` -> `rent_cc`; `2`: -> `rent_hc` |
  | `monthly_charges`, `rent_excluding_charges` | euros (about 80 % of the ads) | `charges`, `rent_hc` (computed from the other two when absent) |
  | `square`, `rooms`, `bedrooms` | numbers | `surface`, `rooms`, `bedrooms` |
  | `real_estate_type` | `1` house / `2` flat | `property_type` |
  | `furnished` | `1` furnished / `2` unfurnished | `furnished` |
  | `energy_rate`, `ges` | letters a-g (other values = not stated) | `dpe`, `ges` |
  | `annual_energy_budget_min` / `_max` | euros per year (half of the ads) | `raw_json.capture.facts.energy_cost_low` / `_high` -> real cost |
  | `floor_number`, `nb_floors_building`, `elevator` (`1` / `2`) | | `floor`, `floors_in_building`, `elevator` |
  | `nb_parkings`, `specificities` (`with_garage_or_parking_spot`, `cellar`, `second_bathroom`…) | | `parking` (`yes` / `no`), `cellar`, facts |
  | `outside_access` (`balcony`, `terrace`, `garden`) | | `balcony`, `terrace`, `facts.garden` |
  | `heating_type` (`communal` / `individual`), `heating_mode` (`gas`, `electric`, `other`) | | `heating` = "Chauffage collectif gaz" |
  | `real_estate_charges_details` (`heating`, `hot_water`, `cold_water`…) | | `facts.heating_in_charges`, `facts.hot_water_in_charges` |
  | `building_year`, `orientation`, `custom_ref`, `store_name` | | `year_built`, `exposition`, `reference`, `agency_name` (professionals only) |
  | `available_date` | `dd/mm/yyyy` or `mm/yyyy` | `available_at` (full dates only), `facts.available` |
  | `security_deposit`, `nb_bathrooms`, `nb_shower_room`, `land_plot_surface` | | `facts.deposit`, `facts.bathroom_count`, `facts.land_m2` |

  Position: `location.source` = `address` with `is_shape: false` -> the advertiser gave an address:
  `geo_precision_m` 0 when `type` is `streetNumber`, 250 (ASSUMPTION) when `street`; `source` = `city`
  (`is_shape: true`) -> centre of the city or district: `lat` / `lon` kept, `geo_precision_m` null (city level).
  About a third of the ads have an address-level position.
- Result cards of `html`: `<article>` holding `[data-qa-id=aditem_container]`; the link `/ad/locations/<id>?…`;
  `<p>Prix: 1 500 €.` (`. Baisse de prix` after a drop); `<p>Appartement · 5 pièces · 88m² · Étage 3/3`;
  `<img alt="Classe énergie B">`; tags (`Terrasse`, `Balcon`, `Jardin`, `Parking`, `Dernier étage`);
  `<p>Située à <city> <postal code> [<district>].`; `[data-qa-id=pro-store-name]` (professionals); up to 5 pictures
  (`img.leboncoin.fr/…?rule=ad-image`). A card gives: id, URL, price (no charges information: stored as `rent_cc`,
  flagged `price_basis: assumed_cc`), type, rooms, surface, floor / floors, DPE letter, commune, district, agency
  name, parking / balcony / terrace / garden when shown, a few pictures. NOT in a card: title (built from type /
  rooms / surface), description, position, bedrooms, charges, furnished flag, dates, reference.
  **The HTML copy is cut at 600 000 characters on every Leboncoin search capture** (each picture carries six
  `srcset` sources): 28 to 39 of the 35 to 40 cards of a page survive, the last one cut (dropped).
- Reliability: blob fields are the site's own structured data (as reliable as the advertiser's input); card
  fields are what the page displays. `charges_included` is the only statement about the price basis.

**SeLoger, search page** (`/classified-search?distributionTypes=Rent&…&page=N`):

- Blob `kind: state`, `id: __UFRN_FETCHER__`: JavaScript `window["__UFRN_FETCHER__"]=JSON.parse("<JSON string>")`
  (decoded twice). Results: `data["classified-serp-data"].classifieds[]` (ids, page order) and
  `.classifiedsData{<id>: classified}` (30 per page); `.totalCount`, `.page`, `.renderedAt`. The other state blobs
  (`__UFRN_LIFECYCLE_SERVERREQUEST__`: IP address and visitor ids, feature flags) are never read.
- One classified: `id` (12 letters and digits = last URL segment), `metadata.{legacyId, creationDate, updateDate}`,
  `url`, `location.address.{city, zipCode, district}`, `location.isAddressPublished` (no coordinates in results),
  `hardFacts.{title, facts[{type, value, splitValue}], price.{value, chargesLabel, additionalInformation}}`
  (`facts` types: `numberOfRooms`, `numberOfBedrooms`, `livingSpace`, `plotSpace`, and `numberOfFloors` which is the
  FLOOR of the flat: `3ème étage`, `Étage 3/4`, `RDC/3`), `rawData.{price, surface.main, nbroom, nbbedroom,
  propertyType: APARTMENT | HOUSE, offererMarketingKey}` (the advertiser's reference), `energyClass` (letter),
  `gallery.images[].url` (`https://cdnihddipa.cloudimg.io/…/<picture key>.jpg?ci_seal=…`, every picture),
  `mainDescription.{headline, description}` (description CUT at about 500 characters, ending `...`),
  `provider.{isPrivateOwner, publisherType, intermediaryCard.title}` (agency name), `tags.{isNew, isExclusive}`.
  The contact person, phone numbers, legal details and tracking objects are never kept.
  Price basis: `chargesLabel` `cc` / "charges comprises" (29 of 30) -> `rent_cc`; `+ch` / "plus charges" -> `rent_hc`.
- Result cards of `html`: `[data-testid=serp-core-classified-card-testid]` (`id="classified-card-<ID>"`); link
  `[data-testid=card-mfe-covering-link-testid]`; `cardmfe-price-testid` (`aria-label="1448 €"`);
  `cardmfe-keyfacts-testid` (`3 pièces`, `2 chambres`, `65,3 m²`, `Étage 3/4`, `300 m² de terrain`), preceded by the
  kind (`Appartement à louer`, `Colocation à louer`…); `cardmfe-description-box-address`
  (`<district>, <city> (<postal code>)`); `cardmfe-description-text-test-id` (cut description);
  `cardmfe-card-bottom-strip-test-id` (agency, `Exclusivité`); 3 to 5 pictures (with `&w=…&h=…`, removed).
  All 30 cards of a page are in the HTML (never truncated). NOT in a card: charges label (price stored as
  `rent_cc`, flagged `assumed_cc`: 1 result in 30 is in fact "plus charges"), DPE letter, publication date,
  reference, the full gallery.
- No furnished flag anywhere in the results (only in titles / texts such as "Meublé"): `furnished` stays null.

**Ad pages.** Leboncoin: the ad object (same shape as a search result, with `body`) found under `props.pageProps`
whose `list_id` is the id of the URL — validated on the 135 real ad pages of 2026-11-12 (135 / 135 read). SeLoger: next
section (the first parser, written before any real page existed, looked in `__UFRN_FETCHER__`: wrong, see below).

### SeLoger ad page: what the real captures hold (251 captures of 2026-11-12 = 216 distinct ads, parser version 3)

All of them are full page loads by the autopilot (`nav: load`, `blob_fresh: true`); no `spa` ad capture, no expired
page and no challenge page exists among them. URL: `/annonce/location/<region>/<dept>/<city-cp>/<ID>` — `<ID>` (12
capitals and digits) is `listings.source_id`, the same id as the search results and `captures.external_id`.

**Where the ad is.** NOT in `__UFRN_FETCHER__` (on an ad page it is `{"data":{},"errors":{}}`, 69 characters). It is
in the state blob `__UFRN_LIFECYCLE_SERVERREQUEST__` (`window["…"]=JSON.parse("<JSON string>")`, decoded twice), at
`app_cldp.data.classified` (`app_cldp.data.error` is null). On a search page that same blob holds visitor data:
`sl_ad_classified` reads this one path only, and `_sl_ad_clean` keeps an explicit list of parts for
`raw_json.detail` (never: contact person, phone numbers, agency address / legal details / web links, a private
owner's name, `tracking` / `advertising` / `seo` / `farbwelt`, `defaultBackToSearch` = the visitor's search, schools,
the district outline itself). The other blobs: three `ld_json` (`Organization`, `RealEstateListing` with
`datePosted` and a description cut at 150 characters, `BreadcrumbList`), feature flags — nothing else about the ad.

| part of `classified` | holds | stored as |
|---|---|---|
| `id`, `metadata.{legacyId, creationDate, updateDate}` | ids, dates (`status.status` true on every page seen) | `source_id`, `extra.legacy_id`, `published_at`, `facts.updated_at` |
| `sections.description.{headline, description}` (= `mainDescription`) | the advertiser's title and the FULL text (155 of 216 over 600 characters) | `title`, `description` |
| `sections.hardFacts.{title, facts[], price}` | `Appartement à louer` / `Maison à louer` / `Colocation à louer` / `… - Première occupation`; facts `numberOfRooms`, `numberOfBedrooms`, `livingSpace`, `plotSpace`, `availability` (`Dès le 25/11/2026`), `numberOfFloors` = the floor of the flat (`Étage 3/4`, `3ème Étage`, `RDC/3`, `RDC`; `2 étages` = floors of the building); `price.{value (rounded), ariaLabel (exact), chargesLabel: cc \| hc \| +ch, additionalInformation, history.previousPrice}` | `rooms`, `bedrooms`, `surface`, `floor`, `floors_in_building`, `facts.land_m2`, `facts.available`, `property_type` (`rawData.propertyType`; none for a flat-share), `extra.previous_price` |
| `sections.price.components[]` (`PRIMARY`: the rent; `SECONDARY`: fees, deposit, energy bill) | unit `main.price.{label.main, value.main.{value, ariaLabel}}` then `details[].prices[]` under "dont" | see "Rent" below; `facts.deposit`, `facts.fees` ("Honoraires TTC à la charge du locataire"), `facts.fees_inventory` ("réalisation état des lieux"), `facts.rent_control` (`richDivider`: "Zone soumise à encadrement des loyers…"), `facts.rent_supplement` ("Complément de loyer") |
| `sections.location.{address{city, zipCode, district}, isAddressPublished, geometry}` | no street name, ever | `city`, `postal_code`, `address` (district name), `facts.address_published`, position (below) |
| `sections.energy.features[]` (`yearOfConstruction`, `state`, `heatingSystem`, `energySource`) | | `year_built`, `facts.condition`, `heating` = "Chauffage individuel: Radiateur, Gaz" (**"Chauffage central" is not "collectif"**: 107 of 175 say only "central", the mode then stays unknown) |
| `sections.energy.certificates[].scales[]` (`type` `FR_ENERGY_*` / `FR_GHG_*`, `efficiencyClass.rating`, `values[]`) and `.features[]` (`nameOfCertificate`, `minMaxEstimation`, `estimationDescription`, `excessiveConsumption`) | letters, kWh/m².an (primary and final), kg CO₂/m².an, "entre 1120 et 1560 €/an", "Prix moyens des énergies indexés au 01/01/2021" (25 pages; else "[object Object]" or "non communiquée") | `dpe`, `ges`, `facts.dpe_value`, `facts.final_energy_kwh_m2`, `facts.ges_value`, `facts.dpe_regime` (`after_2021-07` / `before_2021-07`), `facts.energy_cost_low` / `_high`, `facts.energy_cost_ref_year` / `_ref_date`, `facts.energy_excessive`; no letter: `facts.dpe_note` ("DPE vierge…", "Un certificat énergétique n'est pas nécessaire…") |
| `sections.features.details.categories[].elements[]` = `{icon, value, enrichment?}`; `details` is null on 1 page in 7: then `features.preview[]` | the "Caractéristiques" strings, read by their wording (`sl_feature_facts`): `Meublé` / `Non meublé`, `Étage 3ème / 5`, `Dernier étage`, `Rez-de-chaussée / 3 étages`, `Ascenseur` / `Pas d'ascenseur`, `Cave (Total 4 m²)` / `Pas de cave`, `Parking`, `2 Parkings`, `Box de stationnement`, `Garage`, `Balcon (Total 5 m²)` / `Pas de balcon`, `2 Terrasses`, `Jardin`, `1 Salle de bain; 1 Salle de douche`, `1 WC séparées`, `WC dans la salle de bains`, `Exposition: sud, ouest`, `Disponible à partir du 05/12/2026`, `Salon (total 23 m²)` | `furnished`, `floor`, `floors_in_building`, `elevator`, `cellar`, `parking`, `balcony`, `terrace`, `exposition`, `available_at`; `facts.{top_floor, cellar, cellar_m2, garden, garden_m2, terrace, terrace_m2, terrace_count, balcony, balcony_m2, balcony_count, parking_kinds, parking_count, parking_closed, bathroom_count, wc_count, wc_separate, living_room_m2, kitchen, amenities (every string)}` |
| ... elements with `"enrichment": "ai"` (= `aiEnrichments`; the page shows them under "Caractéristiques détectées par IA — Bêta": parking on 42 pages, kitchen, terrace, balcony…) | detected by the site in the text | **never a fact**: `extra.site_ai_features` only |
| `sections.key.keys[]` (`Identifiant`, `Référence annonce`) | | `reference` |
| `sections.gallery.images[].url` (= `domains.medias.images`), `domains.medias.floorplans[]`, `.virtualTours[]` | every picture, gallery order, host **`mms.seloger.com`** (the result pages use `cdnihddipa.cloudimg.io` for the same picture keys) | `photos`, `thumbnail_url`, `extra.image_keys`, `extra.floorplans`, `extra.virtual_tour` |
| `contactSections.provider.{isPrivateOwner, publisherType: AGENCY \| REAL_ESTATE_AGENT, intermediaryCard.title}` | | `extra.advertiser_type`, `extra.publisher_type`, `agency_name` (never for a private owner) |
| `tags.{isExclusive, isNew}` | | `extra.exclusive`, `extra.new` |
| `legacyTracking.products[0].product_geolocation` (the only tracking field read) | `localisation_street` / `localisation_district` / `localisation_city` | precision of the position (below) |

**Rent** (`sl_price_facts`). The headline label (`hardFacts.price.chargesLabel`) is the statement of the basis, the same
one a search blob carries: `cc` -> `rent_cc`, `hc` / `+ch` -> `rent_hc` (`extra.price_basis`). The amounts come from
the cost table, whose `ariaLabel` is unrounded:

| cost table | stored |
|---|---|
| "Loyer charges comprises" X, "dont Loyer hors charges" Y, "Charges forfaitaires" or "Provisions pour charges avec régularisation annuelle" Z | `rent_cc` X, `rent_hc` Y, `charges` Z, `facts.charges_kind` `forfait` / `provision` |
| ... without the "Loyer hors charges" line (3 pages in 4) | `rent_hc` = X − Z, `extra.rent_hc_basis: "rent - charges"` (not computed when a parking price or a rent supplement is listed) |
| "Loyer charges comprises" X alone (1 page in 18) | `rent_cc` X; `rent_hc`, `charges` unknown |
| "Loyer hors charges" X (headline "hors charges" / "plus charges") | `rent_hc` X; `rent_cc` = X + Z only when a monthly charges line exists, else unknown |
| "Les charges sont à rembourser tous les ans par le locataire sur justificatif" 214 € (no "/mois") | `facts.charges_on_proof`, `charges_kind: "sur justificatif"`; never added to a rent. On the 2 pages seen, deposit + this amount = the price: `extra.price_note` says so, the label is still followed |
| headline "hors charges" but table "Loyer charges comprises" for the same amount (4 pages) | the headline is followed (`rent_hc`), `extra.price_label_conflict`, nothing computed |
| "Prix du parking": an amount, or "inclus dans le loyer" | `parking_rent` (an extra cost: not inside `rent_cc`) or `facts.parking_in_rent`; `parking: yes` |

**Position** (`sl_geometry`): the site never publishes a street or a number.

| `geometry` | `isAddressPublished` / `product_geolocation` | stored | measured |
|---|---|---|---|
| `Point` (drawn as a pin) | true / `localisation_street` (57 %) | `lat`, `lon`, `geo_precision_m` = 250 (**ASSUMPTION**, `SL_STREET_PRECISION_M`, same as Leboncoin's street level), `extra.geo_basis: "point/localisation_street"` | against the same flat on a source with the exact address (44 pairs of duplicate groups): median 37 m, 70 % within 50 m, 82 % within 250 m, worst 342 m |
| `Point` | true / `localisation_district` (2 %; several ads share the very same point) | `lat`, `lon`, no precision (city level), `geo_basis: "point/localisation_district"` | |
| `MultiPolygon` (outline of the district, or of the commune when the address names no district) | false / `localisation_city` (40 %; the page says "L'adresse exacte n'est pas communiquée pour des raisons de confidentialité.") | `lat`, `lon` = area centroid of the outline, no precision (city level), `geo_basis: "area/district"` / `"area/commune"`, `extra.geo_radius_m` = centre to farthest vertex (224 to 2 400 m) | district, against the same flat on Bien'ici (itself ± 50 m; 35 pairs): 16 to 760 m from the centre, median 170 m, always inside the radius |

**Fallback: the page itself** (`_sl_src_from_page`, `basis: "html"`), when the blob is absent, cut, or describes
another ad (navigation inside the page: `classified.id` ≠ id of the URL). Sections `data-testid="cdp-…"` of `html`:
`cdp-hardfacts-title`, `cdp-seo-wrapper` (price: the exact amount in a hidden span, then the label),
`cdp-hardfacts-keyfacts`, `cdp-main-description-title` / `-expandable-text` (full text), `cdp-price` (cost table),
`cdp-energy-features`, `cdp-preview-scale-highlighted` (letters), `cdp-location-address`, `cdp-classified-keys`,
`media-preview-slider` (the 3 or 4 pictures loaded), `…IntermediaryCard.Title.Link` (agency); the position from the
static map picture (`…/static/geojson(<GeoJSON>)` in `images`); `datePosted` of the JSON-LD. The block "Plus de
biens similaires" (`cdp-similar-listings`: other ads) is never read. Checked by reading the 216 real pages with their
blob removed: every rent field, surface, rooms, floor, address, position, DPE, heating, agency, reference and
description identical. Missing in this mode: the full feature list (preview of 8, where the site's own text
detections are NOT marked — so no positive amenity is read from it, only "Pas de …", floors, furnished:
`extra.features_preview_only`), DPE values, the update date, the qualification of a pin (no precision:
`geo_basis: "point/unknown"`), most pictures (`extra.photos_partial`).

**Not an ad** (`_sl_not_an_ad`): an ad address with neither the classified nor the ad markup is a `ParseProblem`
naming what it looks like — `challenge or block page`, `the ad seems gone (expired / removed page)`, `embedded data cut
by the size limit`, or `not an ad page (no classified data, no ad markup)` — with the title, the first 160
characters of the text, the blob names and `app_cldp.data.error` when the site gave one. **No such page exists among
the captures**: these wordings are guesses (tests on synthetic pages only). A removed SeLoger ad answers **HTTP 410**
(5 `gone` events of 2026-11-12, all `evidence: http-410`, `phrase` empty, `title` = the ad id): the extension
reports it without capturing the page, so the wording of that page is still unknown.

### PAP (pap.fr): third capture source — search cards and ad page VALIDATED on real captures (2026-11-17)

`site` = `pap` = `listings.source`. Two states (`capture_parsers`): `PAP_SEARCH_VALIDATED = True` — the result cards
were read from the first real capture (2026-11-17, a search page of 12 cards; reduced, anonymised copy:
`tests/capture_fixtures.py` `pap_real_search_doc`), drafts carry `extra.parser = "pap-search"`;
`PAP_AD_VALIDATED = True` — the ad page was read from 21 real captures (2026-11-17, extension 0.5.1: 16 flats and
1 house of the owner's search, 5 flat-share ads of a foreign list; reduced, anonymised copy:
`tests/capture_fixtures.py` `pap_real_ad_doc`). A page of the REAL shape (a JSON-LD `Product` + `h1.item-title`) is
read by `_pap_page` on top of the generic reading: `extra.parser = "pap-ad"`; any other page still goes through the
first, generic parser alone (next bullet "Ad page, generic") and says `extra.parser = "pap-unvalidated"`.
`PAP_VALIDATED` = both. Not validated on real data: the map point (ONE capture), a price stated without charges
(never seen), the page of a removed ad.

**The real ad page (what the 21 captures hold; `pap_ad_page` + `_pap_page`).**

| What | Where in the capture | Stored |
|---|---|---|
| JSON-LD | `json[kind=ld_json]`: exactly two blocks, `Product` and `BreadcrumbList` (21 / 21). No `Apartment`, no `geo`, no `datePosted` | — |
| Id | `Product.sku` = `location-<ad number>`, `Product.offers.url` = the ad address, `data-annonce='{"id":"<number>"}'`, `/recherche/detail/fiche-visite?id=<number>`: all equal to the `r<number>` of the address (21 / 21) | `source_id`; a `sku` / `offers.url` naming another ad refuses the capture |
| Title, rent | `h1.item-title` (text + `span.item-price` "1.850 €"), `Product.name` (holds `&nbsp;` entities), `Product.offers.price` "1850" | `title` (without the price), `rent_cc` |
| Price basis | block "Conditions financières": `<b>Loyer charges comprises</b> 1.850 € / mois`, `<b>Dont charges</b> 250 € / mois`, `<b>Dépôt de garantie</b> 1.600 €` (21 / 21 say "charges comprises"; deposit absent once; "Dont charges 0 €" once) | `extra.price_basis = "cc"` STATED (`extra.price_basis_from = "conditions"`), `charges`, `charges_known`, `rent_hc` = rent − charges; `facts.deposit`; a 0 € share: no split, `extra.charges_stated_zero`. `assumed_cc` only when the block is absent; a label "Loyer hors charges" would give `hc` (never seen) |
| Surface, rooms, bedrooms | `Product.additionalProperty` (`Surface` "90.00", `Nombre de pièces` 4), `ul.item-tags li` ("4 pièces", "3 chambres", "90 m²", "Terrain 120 m²", "Chambre en colocation") | `surface`, `rooms`, `bedrooms` (tags only), `facts.land_surface` |
| Kind | `additionalProperty` `Type de bien` = `Appartement` (16) / `Maison` (1) / `Colocation` (4) | `property_type` `flat` / `house`; a flat-share room: NULL, `facts.shared = true`, `facts.kind_label = "Colocation"` (surface and rooms are the whole flat's, the rent the room's) |
| Furnished, equipment | `additionalProperty`: `Meublé` Oui / Non (always there), `Ascenseur` Oui, `Balcon / Terrasse` Oui, `Dernier étage` Oui (only ever "Oui") | `furnished` (stated both ways), `elevator`, `facts.balcony_or_terrace` (which of the two is not said: no column), `facts.top_floor` |
| Floor | nowhere in the data (only in the free text) | NULL |
| Commune | `h1`: "Cergy (95800)" = the AD's postal code (absent in 2 headings); `.item-description h2` and `Product.address.postalCode`: the COMMUNE's main code ("Cergy (95000)") | `city` (h2 spelling), `postal_code` = the heading's, else the commune's; `facts.commune_postal_code` when they differ |
| Address | `Product.address.streetAddress`: the street WITHOUT its number, as typed by the owner ("Rue Danton", "bis Rue de Liege 95100 Argenteuil", "Residence Elysee 2", the commune's name, or empty); link `a.dialog-box-handler-carte`: "Voir l'adresse du bien sur une carte" (19) or "Voir la commune sur une carte" (2, street empty) | `address` = the street, its trailing "postal code commune" and orphan "bis" removed; NULL when the owner shows the commune only or the value is the commune's name; `extra.address_level` = `street` \| `commune` (never a number), `facts.map_level` |
| Position | NOT in the page as captured (20 / 21): the map sits in a dialog the page's scripts take out of `body`. ONE capture, made before the scripts ran, holds `#dialog_carte #carte_mappy.map-annonce-adresse[data-thunderforest='{"center":["49.01…","2.23…"],"zoom":15}']` | `lat` / `lon` when that attribute is there, NEVER a `geo_precision_m` (`extra.geo_basis = "map/street/unknown-precision"` or `map/commune/…`: the point of a street without number at best) |
| Reference, date | `p.item-date`: "Réf. : G59/0145 / Publié le 17 novembre 2026" (no date on the 2 "Annonce exclusive" pages) | `reference`, `published_at` = `2026-11-17` (the date the page shows; a re-publication shows its new date) |
| Text | `Product.description` = the full text (197 to 2 692 characters, line breaks kept) = `.item-description > div > p` | `description` (never truncated) |
| Pictures | `Product.image[]` = `a[data-fancybox="galerie"]` hrefs (inside `div.owl-carousel`, or `div.no-carousel` for a single picture), same list, same order (20 / 20; 1 to 12 pictures); host `cdn.pap.fr`, path `/photos/pap/<aa>/<bb>/<32 hex>/<x>-p1.jpg` (one variant only on the ad page; the result cards use another). `div.owl-thumbs img` repeats them. The page shows NO other ad (no "similar ads" block in any of the 21): the only other images are site icons on `www.pap.fr/images/…` | `photos` (complete: no `photos_partial`), `extra.image_keys` (the 32 hex) |
| DPE / GES | `.energy-indice li.active` / `.ges-indice li.active` (letter; block absent = not given: 6 without DPE, 8 without GES) | `dpe`, `ges` |
| Stations | `ul.item-transports .label` | `facts.transports` |
| Phone | in clear, no button: `p.tel-wrapper` "Appeler le propriétaire : 06 …" and `a[href^="tel:"]` (11 / 21; the others have the contact form only) | NOT stored; `extra.phone_shown = true` |
| Other | `.annonce-exclusive-text` ("Annonce exclusive", 2), a Matterport link (1) | `extra.exclusive`, `facts.virtual_tour` |

A part stored by the unvalidated first parser is REPLACED, not merged, by the reading of the validated one
(`captures._part`: it had taken the commune's name for a street and the commune's code for the ad's).

- **What is real** (read in data, not on the site): Jinka relays PAP ads with `origin` `pap-<3 digits>-<n>`
  (`pap-456-3`, `pap-459-4`…), `origin_id` = the ad's number, 9 digits (`996100441`), `reference` = `G61/0441` /
  `912/B753` (the 8 rows of 2026-11: `listings.source = 'jinka' AND agency_name = 'pap.fr'`; their `url` is Jinka's,
  no pap.fr address is stored), pictures `https://cdn.pap.fr/photos/pap/<aa>/<bb>/<32 hex>/<x>-p1.jpg`; PAP's own
  e-mails quote the search address `/annonce/location-appartement-maison-…-g101g102g103-a-partir-du-2-pieces-…`.
- **Id (CONFIRMED 2026-11-17)**: ad address `https://www.pap.fr/annonces/<slug>-r<digits>` (real: `/annonces/appartement-poissy-78300-r995900145`; the postal code is absent from the slug when the card shows none); `source_id` = `r<digits>` WITH its
  "r", lower case (`pap_id_from_url`; same as the alert e-mail links, `mail.SITES`). Read from the capture's `url`,
  else `canonical`, else `og:url`; an `og:url` / `canonical` naming another ad refuses the capture.
- **Ad page, generic reading** (`pap_ad_page`; the base of the real reading above, and all there is for a page of
  another shape), in this order: JSON-LD blocks (`json[kind=ld_json]`; types `Apartment`, `House`,
  `Residence`, `SingleFamilyResidence`, `Accommodation`, `Product`, `Offer`, `RealEstateListing`, `Place`: `name`,
  `description`, `offers.price`, `floorSize`, `numberOfRooms`, `numberOfBedrooms`, `address`, `geo`, `image`,
  `datePosted`), then the `h1` of `html`, `og:title` and the document title (amount in euros, `N pièces`,
  `N chambres`, `N m²`, `City (postal code)`), then text lines made of one fact only (`1.300 €`, `3 pièces`…),
  `Réf. : G61/0441` (`reference`), `DPE : D` / `GES : B`. Description: JSON-LD, else an element whose class holds
  `description` (at least 80 characters), else `og:description` / `description` with
  `extra.description_is_truncated`. Everything else stays NULL.
- **Price basis** (generic reading; the real page states it in "Conditions financières", table above):
  `extra.price_basis` = `cc` / `hc` only when the heading or a line holding the price says
  "charges comprises" / "CC" or "hors charges" / "HC" / "+ charges"; otherwise the price is stored as `rent_cc` with
  `price_basis = "assumed_cc"` (the flagged assumption of the result cards). A charges amount ("dont charges 120 €")
  is only used when the basis is stated. `hc` without a charges amount: no `rent_cc`.
- **Position**: `lat` / `lon` only from the page's own map point (real page) or the JSON-LD `geo`, and NEVER a `geo_precision_m` (PAP publishes no address;
  `extra.geo_basis = "ld_json/unknown-precision"`; unknown precision = city-level everywhere in the backend). A city
  name alone gives no position: the commune is resolved from `city` / `postal_code` like for every source.
- **Pictures**: `photos` = the `cdn.pap.fr/photos/…` addresses named by the page's DATA for this ad (JSON-LD `image`,
  `og:image`; real page: the `a[data-fancybox="galerie"]` links too — the ad's own carousel), `extra.photos_partial`
  for a page of another shape only; the other images displayed by the page are not read. Text only: the server
  never requests them (`photosrc.blocked`: `pap.fr` and every subdomain, so `cdn.pap.fr`); the files are the ones
  the extension uploads (`var/captures/photos/pap/<r…>/`). No own-picture guard yet for pap (`photosrc.PHOTO_KEYS`
  has no `pap` entry: the ad's own list is not validated, so nothing uploaded is ever set aside).
- **Search page** (`parse_pap`, VALIDATED): one draft per result card, from `capture.cards[]` (cumulative across the
  scroll: `{id, href, text, images}` + `seen_at`, `batch` from extension 0.5.1; the id is read from `href`) completed
  by the HTML card when it is there, else from the HTML alone. Real card = `div.search-list-item-alt`; its text,
  read BY POSITION (`pap_card_from_lines`):

  | line | HTML | stored |
  |---|---|---|
  | `‹›` | carousel arrows | ignored |
  | `À la une` / `Visite virtuelle` (optional) | `.item-thumb-tag` | `extra.featured` / `extra.virtual_tour` |
  | `1.850 €` | `.item-price`: a DOT for the thousands, no word about the charges | `rent_cc`, `extra.price_basis = "assumed_cc"` |
  | `Poissy (78300)` or `La Celle-Saint-Cloud` | `span.h1`: the commune, with or WITHOUT its postal code | `city`, `postal_code` (else from the slug, else NULL: the commune is resolved by its name) |
  | `4 pièces`, `3 chambres`, `90 m²` | `.item-tags li` | `rooms`, `bedrooms`, `surface` |
  | the rest, ending with `...` | `.item-description`: the START of the ad's text, cut by the site | `description`, `extra.description_is_truncated = true` (never replaces a full text: `_part`) |

  A fact is never taken from the excerpt. `property_type` / `title` from the first word of the slug (`appartement`,
  `maison`: only `appartement` seen) + rooms + surface. From the HTML only: `dpe` = the letter of
  `div.item-thumb-dpe.item-thumb-dpe-<letter>` (absent on some cards = no DPE mark; checked against the Jinka copies
  of two ads: same letter), `photos` = the card's carousel in its real order (`.owl-item` not `.cloned` — the clones
  come first in the DOM, so without the HTML the order of `cards[].images` is the DOM's and the first one is not the
  main picture), `extra.photos_partial`, and the batch of the card (below). The same list holds cards that are no ad
  of the site (a workshop, a partner's ad on another host): no `/annonces/…-r<digits>` link, never read. An ad shown
  twice (in its place and "À la une") is one draft, `featured` only when every card of it is.
- **Proximity** (`extra.proximity`, `extra.proximity_basis`; `pap_proximity`). When the exact results of a search are
  exhausted, pap.fr goes on with NEARBY results and rewrites the address to `/proximite/<slug>-<N>`. Per card:
  `false` = a result of the search itself, `true` = a nearby result, `null` = unknown. In this order:
  1. `batch` — the `data-infinite-scroll` value of the `.page-item` block the card sits in (`cards[].batch`, else the
     HTML; real value: `{"piano":{"page":"annonces/location/liste/69/rhone-69/some-typebien",…,"annonces_total":64,
     "annonces_page":10},"page":1}`; its `page` -> `extra.batch_page`): `true` when the value contains "proximit";
     `false` when it does not while another batch of the same capture does. **UNVERIFIED GUESS**: no capture of a
     `/proximite/` page existed on 2026-11-17, so how a nearby batch names itself is unknown; while no batch of a
     capture carries the marker, the batch decides nothing and the next rules apply. The raw value is kept in
     `raw_json.search.batch` to settle this with the first real proximity capture.
  2. `cards[].seen_at` (the pathname shown when the card appeared): `/proximite/…` -> `true`, `/annonce/…` -> `false`
     (it may lag by one batch: a card of the first nearby batch can still say the last `/annonce/` page).
  3. the capture's address (`capture.shown_url`, else `url`): `/proximite/…` -> `null` (extension 0.5.0 after the
     rewrite: exact and nearby cards mixed, nothing per card); `/annonce/…` -> `false`.
  Merged state (`captures._keep_established`): `false` is never lost to a later `true` / `null`, `true` never to
  `null`, whatever the order in which the captures are processed. **Walks**: only a card with `proximity = false` that
  is not "À la une" records its ad in `listing_searches` (`captures.in_search`); an ad seen only nearby, or only
  promoted, is stored and shown online like any other but is never EXPECTED in the walks of that search, so its
  absence from a complete walk says nothing ("À la une": promoted cards, seen 2026-11-17 with a furnished flat in a
  search for unfurnished ones — the rule is a precaution). Reprocessing a capture that an earlier parser had counted
  sets `listing_searches.left_at` for such a card.
- **Loud failure** (`ParseProblem` -> `capture_log.error` -> a `PROBLEM` line of `status`, capture left unprocessed
  for the dashboard; nothing is stored). Ad page MINIMUM: the id `r<digits>`, a rent, and a surface or a title (the
  site's name alone is no title); a challenge / block page and a "no longer available" page are named as such. The
  error line quotes the page title, the JSON-LD types, the meta keys and the start of the text, so that the first
  real captures say what the page holds. Search page: no card read.
- **Lifecycle**: exactly the rules of leboncoin / seloger (`db.MAIL_SOURCES` already held `pap`: no run-wide
  removal; walks and `gone` events below). `captures.SITE_DOMAINS` / `SEARCH_PATHS` know pap; a walk or `gone` event
  naming a pap ad by its digits alone is read as `r<digits>` (`captures.site_id`).
- **Search signature of pap** (`captures.search_signature`, `PAP_SEARCH`; EXACT rule shared with the extension,
  `pagination.path_pages` of `capture_config.json`): a search address = `https`, host `pap.fr` or a subdomain; its
  path in lower case without trailing slash must match `^/(?:annonce|proximite)/([a-z0-9-]+?)(?:-(\d{1,3}))?$` and
  not end like an ad address (`-r\d{6,}$`). Signature = `"pap /annonce/" + group 1 + "?"`: no query at all (tracking,
  the `a=<alert id>` of the e-mails' search link), no page suffix (`/annonce/<slug>-<N>`: the address pap.fr writes
  for the result page N), and `/proximite/<slug>-<N>` is the SAME search. `/annonces/…` (plural) is never a search.
  Accepted loss: a slug whose own last token is 1 to 3 digits loses it (`/annonce/locations-rhone-69` ->
  `…/locations-rhone?`); not seen in a real address (the real slugs end with a geo code `-g<number>…` or a criterion
  `…-m2`, `…-euros`). Vectors: `tests/test_pap.py` (`SIGNATURES`).
- **Duplicates with the PAP ads relayed by Jinka**: `dedup.origin_key` reads a Jinka row whose `origin` is `pap` or
  `pap-…` as a pointer to the `pap` listing `r<origin_id>` (basis `origin`, class `sure`, like Jinka -> Bien'ici).
  CONFIRMED 2026-11-17: 5 Jinka rows have their `pap` twin under `r<origin_id>`, same commune, rent, surface and
  rooms (2 of the twins with their real page address from the capture, 3 from the alert e-mails' links). The number
  also holds the reference: `r990012345` = `G00/2345` (digits 3-4 after a letter for the first two, then the last four).
  A flat published again under a NEW number is two `pap` ads: the ordinary rules pair those, not the pointer.
- **Ad kind, read layer, enrichment, fingerprints**: nothing specific (`CAPTURE_SOURCES`, `AGGREGATORS` and
  `features.home` treat `pap` like the two other capture sources).
- `capture_parsers.PARSER_VERSION` was NOT raised (3) for the validated search parser: a raise makes the next runs
  read every stored leboncoin / seloger capture again (about 1 500, 400 per run) for nothing. The pap captures were
  read again by `captures --reprocess --site pap` (2026-11-17).
- **Walk by numbered pages VALIDATED (2026-11-17; walk `wmwkps601-ee8a62d7`, 6 pages `/annonce/<slug>`, `-2` … `-6`,
  `ended_by = end`, mode NULL = `param`).** Stored `complete = 0, why = 'unvalidated'` at first, set to `complete = 1`
  by the web server once the site's rules were validated (capture configuration v5: pap `walk.can_complete: true`,
  `validated: true`) — same row, same `received_at` — and then read again by the backend (re-read rule, "Walks and
  gone events"): `walk_log` `applied`, known 53, missing 0. What its six captures hold:
  - page N loaded directly holds TWO blocks `.page-item[data-infinite-scroll]`: block N-1 and block N — the cards
    repeat across the pages (page 1: one block);
  - every block's JSON says `"annonces_total":64`; `annonces_page` = 10, 9, 9, 12, 12, 12 for the blocks 1..6 (sum 64);
  - each block ALSO holds 3 promoted cards whose text has the line `À la une` (13 = 10 + 3, 12 = 9 + 3, 15 = 12 + 3…),
    not counted by the site;
  - over the six captures: 147 cards, 80 distinct ids, exactly **64 distinct ids among the cards that are not
    "À la une"** = the announced total; 16 ids appear ONLY as "À la une" (5 of them outside the collection scope —
    other communes —, 11 stored; none is a member of the search);
  - no proximity block in pages 1–6 (every block is `…/some-typebien` or `…/page-N`); on page 6 the "Suivante" link
    goes to `/proximite/<slug>-7`, which the walk never loaded: the exact results END where `/proximite/` begins. How
    a nearby block names itself is still unverified.
  **Guard (`captures.pap_walk_exact`, in `_apply_walk`, pap only):** the captures of the walk's pages are read again;
  when a block states `annonces_total` and the number of distinct ads shown as exact results (`in_search`: not
  "À la une", not nearby) over the walk's pages is LOWER, the walk is not applied: `walk_log.outcome = 'short'`,
  `note` = "<n> distinct exact results in the walk's captures, the site announced <total>", a `PROBLEM` line of
  `status` while it is the newest walk of that search. Equal or higher: applied, the same note kept (this walk:
  64 / 64). No `annonces_total` in the captures: no guard. **Membership = exact results only**: an ad that is
  "À la une" on one page and an ordinary card on another is a member (each capture's ordinary sighting writes
  `listing_searches`; a promoted sighting only takes back a membership the SAME capture gave under an earlier
  parser), whatever the order in which the captures are processed (`tests/test_pap.py`). State after that walk
  (71 pap listings): 53 members of the owner's search, 12 known only from "À la une" cards, 5 only from the foreign
  Pontoise search, 1 only from an alert e-mail, 0 only nearby.
- **Seen on the first real capture, to keep in mind**: the page announced 64 results (`annonces_total`) and the
  capture held 12 cards of ONE batch (`scroll.end = "quiet"`): the scroll of extension 0.5.0 did not load the next
  batches (see "Pages numbered in the path" below: 0.5.1). Walks of pap stay incomplete (`can_complete`) until the
  rules of the site are declared validated in `capture_config.json`.

### From captures to listings (`appart/captures.py`)

1. **Pending** = captures without a `capture_log` row of the current `PARSER_VERSION`, oldest first.
2. **Parse** (`capture_parsers.parse`) -> drafts `{site, external_id, kind: search | ad, record, item, facts, extra,
   basis: blob | html | blob+html, shown}`. `shown` = the page displayed the ad (its card is in the HTML); an ad
   present only in a stale blob is used to create or complete a listing, never as evidence that it is online.
3. **Scope** for an ad not yet stored: `scope_check` (furnished, rent, rooms, surface, commune; unknown does not
   exclude; `captures.scope_of` adds: a room in a shared flat — `facts.shared`, pap slug `/annonces/colocation-…`,
   kind "Colocation" — is out unless `[scope] shared = true`, reason `flat-share`) and the drive-time cut for an
   address-level position -> `scope_skips` otherwise, like every source. A stored listing is never moved out by this
   step; see "Scope re-check of stored listings" below for the one exception.
4. **Merge**, per listing, state in `raw_json.capture`:
   - `capture.search` / `capture.ad` = `{capture_id, received_at, path (the raw capture file, relative to the
     captures directory), basis, record, facts, extra}` of the newest capture of each kind;
     `capture.facts` / `capture.extra` = the combined values (`extra.price_basis`: `cc` | `hc` | `assumed_cc`,
     `advertiser_type`: `pro` | `private`, `geo_basis`, `legacy_id`, `image_keys`, `description_is_truncated`,
     `photos_partial`; SeLoger ad pages add `price_basis_was`, `price_label_conflict`, `price_note`, `rent_hc_basis`,
     `geo_radius_m`, `publisher_type`, `site_ai_features`, `floorplans`, `previous_price`...: see "SeLoger ad page");
     `raw_json.search` / `raw_json.detail` = the site's own object, cleaned;
   - the listing's columns = search fields overridden by ad-page fields; when a NEWER search page shows another rent,
     the rent follows it;
   - **price basis**: a page that STATES what its price is (`cc` / `hc`) is not mixed with one that only assumed
     "with charges" (a result card) or said otherwise: the rent fields then come from the stating page alone
     (`extra.price_basis_was` keeps the former value). A rent stated without charges, with no charges amount, has
     no `rent_cc`: the column is written NULL (it may have held the same price, assumed with charges). A newer
     result card showing another amount moves the field of the stated basis (`rent_hc` when the ad page said `hc`);
   - within one kind a newer capture overrides field by field, an older one (or an ad seen only in a stale blob)
     only fills unknown fields; a full photo list / description is not replaced by a card's partial one;
   - `first_seen_at` = earliest capture (or e-mail), `last_seen_at` = latest page that displayed the ad; nothing is
     inferred from its absence from one page (only from a complete walk: "Walks and gone events"); a capture
     NEWER than the evidence of absence reopens a missing / removed listing, an older one (reprocessing) never does;
     a listing created by an alert e-mail (same id, or same picture for SeLoger) is completed in place;
   - each search capture that displays a listing is recorded in `listing_searches` under the search's signature —
     unless the site declares the owner's search(es) and this one is not among them ("The owner's own searches").
5. Walks and `gone` events received by the dashboard and not applied yet (`captures.apply_absences`, next section).
6. One `runs` row per site and step that had captures (or absences to apply): `notes.channel = "capture"`,
   `search_complete` 0. `captures.processed_at` (dashboard database) is set for the captures parsed without error.
7. Features of the touched listings, then (in `collect` / the command) fingerprints and duplicate groups.
   `features.home` reads `raw_json.capture.facts` (stated energy cost range and its reference year, DPE value,
   outdoor flags, balcony area, bathrooms, WC count / separate, what the charges include).

#### Scope re-check of stored listings (`captures.scope_recheck`, 2026-11-17)

A result card often says too little for the scope rules (no "furnished"; a foreign search lists anything): an ad can
be stored and turn out to be outside the scope once its ad page is read. Seen 2026-11-17: 5 ads of the foreign
Pontoise list (flat-share rooms and a furnished flat, about 500 €) stayed `active`. At the end of each `captures`
step, for the sites of `[captures] scope_recheck_sites` (default `["pap"]`; `[]` switches it off), a stored listing
(`active` / `missing`) is **set aside** when

- **(a) `ad_page`** — the facts of its AD PAGE (`raw_json.capture.ad.record` / `.facts`, read by a validated parser:
  pap `extra.parser = "pap-ad"`) fail `scope_of` (furnished, rent, rooms, surface, commune, flat-share); or
- **(b) `no_membership`** — it has no open `listing_searches` row in a search of the owner (seen only promoted,
  nearby, in a foreign search, in an e-mail) and its own facts (the listing's columns) fail them.

A current member of the owner's search is never touched by (b). Rule (a) is **held back** for a current member of a
search the owner DECLARED (reported under `held`, nothing changed) unless `[captures] scope_recheck_members = true`:
on 2026-11-17 five exact results of the owner's pap search for unfurnished flats had an ad page saying "Meublé : Oui"
(r995700844, r994100342, r998401680, r995802131 — its text: "meublé OU non meublé" —, r995800920); the declared
search and the page disagree, the owner decides. Unknown facts exclude nothing; the drive-time cut is not re-checked;
there is no rent floor.

Set aside = no new status: `status = 'removed'`, `removed_at` = the time of the decision (`missing_since` too when
it was null), `removal_evidence = 'out_of_scope'` (`store.OUT_OF_SCOPE`), three `listing_history` rows with the note
`out of scope (<rule>): <reason>`, and a `scope_skips` row (`reason`, `search_sig = 'recheck:<rule>'`). Nothing is
deleted. A listing set aside is NOT reopened by a later sighting
(`store.mark_seen` only moves its `last_seen_at`); it comes back — `active`, history note `back in scope`, its
`recheck:` row of `scope_skips` deleted — when neither rule holds any more (its ad page says otherwise, or it becomes
an exact result of the owner's search). `runs.notes.scope_out` / `scope_back` count them; the command prints one
`scope <site> <id>` line each. Dry run: `captures --scope-recheck`.

**Set aside is not removed** (2026-11-17). The ad is still online, we only stopped following it: reading
`status = 'removed'` alone as "the ad left its site" is wrong for these rows. `store.is_out_of_scope(row)` /
`store.out_of_scope_ids(conn)` tell them apart (`status = 'removed' AND removal_evidence = 'out_of_scope'`), and they
are treated like a listing that was never tracked:

- the read layer: `load_listings` / `export` / `export_slim` (and `export-details`) leave them out unless
  `include_out_of_scope=True` (a parameter of `load_listings` and `export`, for tools; same idea as `include_wanted`).
  So the dashboard never receives them: not in the list (also with "retirées" shown), not on the map, and the Marché
  page counts them neither as an arrival (new / initial stock) nor as a removal, in no tile, event, per-source
  table or survival curve. `get_listing(id)` still returns one (a link to it keeps working);
- `source_status`: not in `counts` (so not in `removed`), counted apart as `out_of_scope`; `status` prints
  `écartées hors critères: N` under the source;
- duplicates: `dedup.load_listings` leaves them out, like the wanted ads — no group, no pair to review, and they
  leave a group they were in at the next regroup;
- nothing proposes them again: the to-complete list of the autopilot and the enrichment only select listings that
  are not `removed`, and they never reach the dashboard's list of the capture sites.

On the live database (2026-11-17, the 9 rows below): removals counted by the Marché page 169 -> 160, flats 1632 ->
1623 (3 "new" and 6 "initial" fewer), `pap` counts `removed=9` -> `removed=0` + `out_of_scope=9`.

First run (2026-11-17, 71 pap listings): 9 set aside — the 5 Pontoise leftovers (r999501823, r994800400, r990901220,
r998400679: `flat-share`; r991700800: `furnished`) and 4 promoted-only furnished flats (r998300153, r997502503,
r999003336, r998902872) —, 5 held. NOT applied to the other sites: the dry run found 43 `seloger` listings whose ad
page says furnished (rule (a); seloger declares no owner's search, so none is "held") and 0 `leboncoin`.

### Capture configuration: the rules per site are served to the extension (extension 0.5.0, `dash/capture_config.py`)

Everything the extension knows about a site is DATA in one file, `web/dash/capture_config.json`
(`$APPART_CAPTURE_CONFIG` overrides the path), served as is by `GET api/capture/config` (`Cache-Control: no-store`).
No code in it (MV3 forbids remote code): patterns, CSS selectors, JSON paths and numbers. The server validates the
file with a schema (pydantic models of `capture_config.py`; unknown keys refused, patterns compiled) and reads it
again when its date or size changes — no restart to change a rule or add a site; an invalid file is NOT served: the
last valid document stays in force and `GET api/capture/status` -> `config.error` says why (`config`: `{config_version,
updated_at, min_ext, source: file | shipped, error}`). The same document gives this server its allow-lists:
`capture.SITES` (`listings.source` -> domain) and `capture.AD_PATHS` (ad id from a URL) are live views of it, so a
site added to the file is accepted at once by captures, photos, walks, gone events, events and the to-complete list.

| Top-level key | Content |
|---|---|
| `config_version` | integer, to increase at each edit (shown in the popup, stored in each capture as `capture.config_version`) |
| `schema` | 1 — the format; an extension that does not know it keeps its previous rules and says an update is needed |
| `updated_at` | UTC ISO date of the edit |
| `min_ext` | lowest extension version able to read the document; above the installed one: not applied, popup warning « mise à jour de l'extension nécessaire » |
| `limits` | payload caps (`html`, `htmlSearch`, `text`, `images`, `blob`, `blobs`, `payload`): at most the extension's hard maxima |
| `defaults` | what applies to every site: `private_segments` (ADDED to the extension's built-in private list), `volatile_params`, `photos` (`exclude_path`, `max_per_ad`, `max_thumbs`, `min_side`), `cards`, `gone` (`statuses` 404 / 410, `phrases`), `challenge` (`frame_wall`, `frame_form`, `titles`, `phrases`, `statuses`, `thresholds`), `autopilot` (`intervalS`, `variationPct`, `runCap`, `dayCap`, `resumeH`, `pageTimeoutMs`), `walk` (`max_pages`, `max_ads_per_page`, `max_signature`, `resume_ms`, `can_complete`) |
| `sites[]` | one object per site, below |

A site: `id` (= `listings.source`), `label`, `validated` (false: the rules are hypotheses), `enabled`, `note`,
`domain`, `hosts` (page hosts: content script and autopilot), `matches` (exactly `https://<host>/*` per host),
`ad_paths` (`[{re, flags, group}]`: an ad page, and its id = that group), `search_paths`, `private_paths` (added to
the private list for that site), `volatile_params` (query parameters that do not change which ads a search lists; the
signature of a search drops them — keep `appart/captures.py` `search_signature` in step), `pagination`, `ad_data`
(ordered locators of the ad's own data in the embedded blobs: `{kind: next_data | ld_json | json | state, assign |
script_id | selector, ad_path + id_path | find {id_key, require_any} | ld_types, gallery: [{path, item}],
authoritative}`), `dom` (`gallery`: where the ad's pictures are rendered; `exclude`: containers that never hold them,
e.g. "similar listings"), `cards` (`selector`, `link`, `max`, `text_max`, `images_max`), `photos` (`hosts` = the image
hosts the browser may fetch = the Chrome origins asked for; `path_require`, `exclude_path`, `exclude_param`,
`size_params`, `key_path` (address -> key of the picture whatever its size), `rank` (which variant is the largest),
`rank_default`, caps), and per-site additions to `gone`, `challenge`, `autopilot` (+ `start_search`: the owner's own
search, where the autopilot starts when the browser has not seen one yet), `walk`.

`pagination.mode`: `param` (result pages are `?<param>=N`, absent on the first: leboncoin, seloger with `page`;
`next_link`, `max_page`, and `max_pages` / `total` = `{kind, path}` of a number in an embedded blob), `scroll` (ONE
page view whose list grows as it is scrolled: pap; `step_ms`, `quiet_steps`, `max_steps`, `max_cards`, `max_updates`,
`end_marker {selector, text}`, `more_selector`), `none` (one page, no continuation).

**Scroll mode, extension side.** While the owner scrolls such a search, updated captures follow (`seq`, `supersedes`)
as long as NEW cards appear, up to `max_updates` / `max_cards`; `capture.cards` is cumulative over the page view, one
per ad id (the page may have dropped the first ones), and the capture carries `pagination: "scroll"`. The autopilot
loads the search once and scrolls it with plain `window.scrollTo`, one step every `step_ms`, until nothing new came
for `quiet_steps` steps at the bottom (`quiet`), the end marker shows (`marker`), a cap is reached (`cap-steps`,
`cap-cards`) or a « voir plus » control shows (`more-button`: NEVER clicked, the walk is then incomplete); then ONE
capture, with `capture.scroll = {end, steps, cards}`. Its walk summary (`POST api/capture/walk`) carries `mode:
"scroll"`, `scroll`, one page; `end = "end"` for `quiet` / `marker`, else `scroll-cap`, `more-button`,
`scroll-interrupted`. `capture_walks.mode` (additive column) stores it. The server accepts `complete` only when the
site's mode is `scroll`, there is exactly one page whose capture is the last one of its view (`superseded_by` NULL),
and **`walk.can_complete` of the site is not false**: for a site whose rules are not validated (pap today) every walk
is stored incomplete (`why = "serveur : règles du site non validées"`; the extension itself says `unvalidated`), so
the backend never concludes anything from the absence of an ad there. Setting `validated` / `can_complete` to true in
the file, once real captures have confirmed the rules, is all it takes.

**Pages numbered in the path, address rewritten on scroll (pap, seen on the first real capture of 2026-11-17;
extension 0.5.1).** pap.fr's result page holds blocks `.page-item[data-infinite-scroll='{…,"page":N}']`, a plain
pagination (`#pagination`: links `/annonce/<slug>-2`…, `a#pagination-next`), and grows on scroll while REWRITING its
address by the history API: `/annonce/<slug>-N`, then `/proximite/<slug>-N` when it runs out of exact results and
widens the search to nearby areas. Extension 0.5.0 took each rewrite for a new page (and `/proximite/…` for an unknown
one): only the first cards were sent. Rules for it:
- `sites[].pagination.path_pages = {re, flags, base_group, page_group, canonical}` (any mode): applied to the
  lower-cased path without trailing slash; the search signature is `"<site> <canonical><base>?…"` whatever the page
  and the prefix (pap: `^/(?:annonce|proximite)/([a-z0-9-]+?)(?:-(\d{1,3}))?$`, canonical `/annonce/`; = the rule of
  `appart/captures.py search_signature`), the page number is `page_group` (1 when absent), page 1 is `canonical + base`.
- Owner scrolling (mode `scroll`): an address change WITHOUT a new document to an address of the same signature is
  the same page view: `capture.url` stays the address the view started with (so the updates supersede one another),
  `capture.shown_url` is the address shown when the capture was made, `cards[]` keeps accumulating. Each card of a
  scroll-mode search carries `seen_at` (the path shown when it first appeared; may lag by one block) and, with
  `sites[].cards.batch = {selector, attr}`, `batch` = that attribute of the block it sits in (pap: the raw
  `data-infinite-scroll` JSON, 600 characters at most) — how the results of the search are told from the widened ones.
- Autopilot: a site with `path_pages` is walked page after page (walk mode `param`, no `mode` in the summary) through
  the page's OWN links: the next page is the link to page N + 1 of the same signature under the canonical prefix
  (`nav.links`); no such link and none to a later page = last page (natural end); a later page linked but not the next
  one = `bad-next` (not complete). The page is not scrolled (that would append the next pages to it) and a
  `/proximite/` page is never loaded. `capture_config.Loaded.modes` says `param` for such a site.
- With extension 0.5.0 and this configuration: no cumulative view; each address the owner stops on is captured as its
  own search page (`url` = `/annonce/<slug>-N` or `/proximite/<slug>-N`) with every card then in the page.

**Which search is walked, removed and redirected ads (extension 0.5.2, config v4).**
- *Cause of "no walk since 13 Nov"*: the search to walk only lived in the extension's own storage (`lastSearch`, set
  by a search page captured in that install). A reinstalled extension (or a new profile) had none: « Activer » went
  straight to the to-complete list and « Relancer la recherche » had nothing to relaunch.
- The SERVER now names it: `GET api/capture/walks` -> `start[site] = {start_url, origin: pinned | last-complete |
  config, pinned_at, last_complete_at, last_complete_pages, last_complete_ads, due, due_hours}` (`capture.walk_start`):
  the search the owner pinned (`POST api/capture/walk-start {site, url}`, table `capture_walk_start`; `url: null`
  unpins), else the `url` of the site's last COMPLETE walk, else the configuration's `autopilot.start_search`. `due`:
  no complete walk, or the last one older than `walk.due_hours` (defaults: 20).
- The extension chooses with `C.walkSeed`: the search in front of the owner; else the pinned / configured one; else
  one he opened himself in this browser since the last complete walk; else the server's; else the browser's memory.
  A search whose complete walk is recent is not walked again by « Activer » (to-complete list only); « Relancer la
  recherche depuis la page 1 » always walks. The popup shows « Dernier parcours complet : 13/11 à 15:29 (il y a 4
  jours, 27 pages, 925 annonces) — à refaire » and « Utiliser la recherche de cet onglet ». The caps per run / day
  stay the owner's: a walk they cut is incomplete and the popup says at which page and that the cap can be raised.
- `lastSearch` is only set from a page the owner opened himself (never from the autopilot's tab).
- *Redirected ad*: ads opened from the popup are opened by the service worker, which remembers which ad each tab was
  asked for (`chrome.storage.session.requested`); the autopilot knows its own. When the page that comes is not that
  ad (`C.adRedirect`), NOTHING is captured (the landing list would pass for the owner's search — the Pontoise incident
  of 2026-11-17) and a `gone` event is sent: `state: unknown`, `evidence: redirect`, `to` (path), `to_kind` (`search` |
  `ad` | `other`, new column `capture_gone.to_kind`), `context` (first 200 characters of the landing page). The same
  redirect is stored again only 12 h later; `api/capture/todo` proposes the ad again after 12 h when `to_kind` is
  `search` (a second redirect confirms: see "Redirect = evidence of removal").
- *Feedback on a removed ad* (404 / 410, wording, redirect): grey badge ✓ with the tooltip « Annonce supprimée :
  signalée à Affût », a toast, a line in the popup's log; an error is shown like a capture's. `api/capture/todo`
  marks an ad with a `gone` event as waiting for the backend at once (it leaves the popup's list).

**pap validated (config v5, 2026-11-17).** The real walk `wmwkps601-ee8a62d7` (6 numbered pages, 64 exact results =
`annonces_total`, end where « Suivante » leads to `/proximite/…-7`) validated the rules: `sites[pap].validated` and
`walk.can_complete` are true. A walk stored incomplete ONLY because the rules were not validated then (`why` =
`unvalidated` / `serveur : règles du site non validées`) can be checked again with the configuration in force:
`capture.reevaluate_walk(id)` (by hand: `cd web && uv run python -c "from dash import capture;
print(capture.reevaluate_walk('<id>'))"`) sets `complete = 1` when every other condition holds; a walk cut for any
other reason is never changed. The walk start order is: pinned search, the configuration's `start_search`, the last
complete walk's search.

**What the extension checks before applying a served document** (`validateConfig`, lib/core.js; otherwise the
previous one stays): shape and sizes (200 kB, 12 sites, 30 patterns per list); every pattern — at most 600
characters, flags `i` only, no back-reference / look-behind / named group, at most 10 unbounded quantifiers, no
unbounded repetition of a group that ends with one or holds an unbounded `.` or an alternative with one, and it must
compile; numbers within hard limits (payload caps only downwards, photos per ad <= 30, autopilot defaults >= 10 s per
page, <= 500 pages per run, <= 2000 per day, cards <= 200…); stop rules can only be ADDED (every built-in challenge
pattern and status must still be present; thresholds only towards "stops more easily"); `gone.statuses` within 404 /
410; a built-in site keeps its domain, no site may take another's domain nor the Affût server's; `matches` exactly its
hosts. NOT configurable at all: the built-in private-path list, what a capture holds (no cookie, no storage, no form
value), the server address (options page only), photo sizes and pacing.

**Sites are only ever added by the owner's click.** leboncoin / seloger are in the manifest. For any other site of
the document the popup shows « Autoriser <site> »: `chrome.permissions.request` (Chrome's own prompt) for its page
and image origins, recorded in `chrome.storage.local.approvedOrigins`; only then is its content script registered
(`chrome.scripting.registerContentScripts`, permission `scripting`) and its photos fetched. The service worker
refuses any capture from a host that is not approved, whatever the document says.

**Pages no rule recognises on a site whose rules are hypotheses** (`validated: false`): the extension still captures
them when the page's own hints say ad or search (JSON-LD types: `page_type_basis: "hint"`), and otherwise tells only
their SHAPE — `POST api/capture/event` `kind: "unmatched-page"` `{path (no query), title, ld_types, next_page,
config_version}`, at most 30 a day per site, never a private path — so that the rules can be corrected in the file.
Every capture carries `config_version` and `rules_validated`.

**Adding or correcting a site**: edit `capture_config.json` (increase `config_version`, set `updated_at`), check it
(`cd web && uv run pytest tests/test_capture_config.py`, and `node --test
extension/tests/config.test.js` which runs the extension's validator on the shipped file); the
server serves it within a second; the extension takes it within the hour or on « Mettre à jour la configuration »;
for a NEW site the owner clicks « Autoriser <site> ». The backend needs its own parser for a new source
(`appart/capture_parsers.py`), and `photosrc` must refuse the site's hosts.

### Walks and gone events: when a Leboncoin / SeLoger / PAP ad disappears (extension 0.3.0; walks from page 1, resumable, gone-page text: 0.4.0)

Until 0.3.0 a captured search page only proved "these ads are online". Two things now say that an ad is gone.

**Search walk.** When the extension's autopilot loads the pages of ONE search one after the other, each capture of
that walk carries `capture.walk = {id, site, signature, page, started_at}` (absent from older captures and from pages
the owner browses himself: both are simply not part of a walk), and when the walk ends the extension posts a summary
(`POST api/capture/walk`). `signature` names the search whatever its page: `"<site> <path>?<key=value&…>"`, path in
lower case without trailing slash, parameters decoded and sorted, a comma-separated value sorted, WITHOUT `page` and the
volatile parameters (`from`, `sa`, `saved_id_view`, `m`, `serp_view`, `ln`, `utm_*`, `at_*`, `gclid`, `fbclid`, `xtor`:
where the search was opened from, tracking). Two implementations kept in step by shared test vectors:
`searchSignature` (extension, `lib/core.js`) and `captures.search_signature` (backend, which computes it from the
addresses it reads and does not depend on the extension's string).

**Scroll walks (pap; `capture_walks.mode`, read defensively: an absent column or NULL = `param`).** A search whose
list is scrolled instead of paged is walked in ONE page view: the summary has the same shape (`first_page` 1,
`n_pages` 1, `pages = [{page: 1, capture_id, ads: [cumulative, de-duplicated ids]}]`, `ended_by = "end"`), its
`capture_id` is the LAST cumulative capture of that view (the earlier ones are superseded and skipped), and
`complete = 1` means the list was scrolled to its end without a stop. The backend reads both modes the same way —
columns used: `id, site, url, complete, why, pages, first_capture_at` (else `started_at`), `received_at`,
`site_total`, `mode`; the ads a walk lists = the union of `pages[].ads`; nothing depends on the number of pages nor
on a `page` parameter — and applies the SAME rules (missing at the first complete walk without the ad, removed only
after a second one at least 12 hours later, suspect walks, deferral). A mode it does not know is logged
`incomplete` and changes nothing. `walk_log.mode` keeps it.

A walk is **complete** only when ALL of this holds (anything else is stored with `complete = 0` and changes nothing):
it started at page 1 (since 0.4.0 EVERY walk does: "Activer" walks the search in front of the owner, else the last
one captured, from its page 1; until 0.3.1 "Activer" went on from the page AFTER the one last seen, which is why the
walks of 2026-11-12 started at pages 2, 2 and 6 and were `not-from-page-1`); every page from 1 to the last was loaded by the autopilot and its capture
accepted by the server (each page of the summary names its capture id); every page shown was the page asked for, of
the same search; it ended because the site had nothing more — the last page's number is the site's `max_pages`
(Leboncoin), or a page listed no ad that was not already seen — and NOT because of a cap (pages per run / per day,
500 pages), a challenge, an error or login page, a failed page, the tab being closed or the owner stopping it; it
listed at least one ad. The dashboard checks the claim again (`store_walk`: page 1, numbering without gap, `end`,
every capture id is a search capture of that site it holds, received in page order — within the 10 minutes of the
capture dedup — and never more than 70 minutes after the previous page) before storing `complete = 1`.

**Resumed walk (0.4.0).** A walk cut by a verification of the site (challenge) on page N is not lost:

- at the stop the extension posts its summary as usual — incomplete, `end = "challenge"`, `why = "stopped:challenge"`,
  pages 1..N-1 — and keeps the walk HELD in its session state (id, pages, ads seen);
- when the owner lets it go on within **60 minutes** ("Débloquer" then "Activer", or the automatic resumption when the
  delay chosen in the options is that short), page N is loaded again and the walk continues **under the same id**;
  its captures carry the same `walk.id`, pages N, N+1…; "Relancer la recherche depuis la page 1" never resumes;
- after 60 minutes (or when the browser was closed: the held walk is session state) the walk is over as it was
  reported, and the search is walked again from page 1 under a new id — never from page N;
- at its end the extension posts the summary again, same id, with every page and `resumes = [{page, stopped_at,
  resumed_at, reason}]`. `store_walk` REPLACES the stored row of that id when the stored one is incomplete and the
  new one has more pages (or the same pages and another end); `received_at` becomes the new reception. A complete
  walk is never replaced. The completeness rule is the same as for any walk: every page 1..N captured in order,
  natural end, plus the server's own limit on the pause (70 minutes between two consecutive page captures);
- the backend (`apply_absences`) looks again at a walk it logged as `incomplete` when the dashboard's row was
  received later than the one it logged — or, **general re-read rule (2026-11-17)**, when the dashboard's row no
  longer says about its completeness what the backend logged (`capture_walks.complete` ≠ `walk_log.complete`; a
  `walk_log` row older than that column and logged `incomplete` counts as read with `complete = 0`): the web server
  evaluates a stored walk again when a site's rules change, same row, same `received_at` (pap: `unvalidated` ->
  complete). A `short` walk is looked at again on the same two conditions; an `applied` or `suspect` walk is never
  applied twice, a `foreign` one never looked at again. The walk's time T
  stays the reception of its FIRST page capture: an ad listed on page 1 before the pause and gone after it is simply
  seen by this walk (not missing), and whatever any page displayed since T is never marked.

The popup tells the walk's state per site in plain French (`walkLine`, `lib/core.js`): "Parcours en cours — page 6,
5 pages, 187 annonces jusqu'ici", "Parcours interrompu par une vérification du site à la page 6 — … Reprise possible
à cette page jusqu'à 18:36", "Dernier parcours (17:36) : parcours complet — 14 pages, 487 annonces", or "incomplet —
interrompu par une vérification du site à la page 6 / démarré à la page 2 / plafond atteint (pages par session) avant
la page 81 / arrêté par vous…" and, when the server refused the extension's claim, "non retenu par Affût : …".

**Gone page.** When an ad address (opened by the autopilot or by the owner) answers 404 / 410, or shows the site's
"cette annonce n'est plus disponible / est désactivée / expirée…" page, the extension sends no capture but a small
event (`POST api/capture/gone`): `state = gone`, `evidence` = `http-404` | `http-410` | `title` | `text-start` (the
wording in the page title, or within the first 400 characters of the main content). The wording found further down
the page, or (autopilot) the site answering with another page than the ad asked for, is `state = unknown`
(`evidence` = `text` | `redirect`, with the 200 characters around the wording): stored to be looked at, never acted
upon. A challenge / block page is never read as a removed ad (the extension's stop rules come first). **The wording
list (`GONE_PHRASES`, `lib/core.js`) is still a guess: no expired page of either site is among the captures.** What is
known since the evening of 2026-11-12: SeLoger answers HTTP 410 for a removed ad (5 events, all `http-410`, no
wording involved); the text of that page was not kept. **Since 0.4.0 a `gone` event carries a small capture of the
page** — `page: {title (200 characters), text (the first 2 000 characters of the visible text, line breaks kept),
status, text_length}` — stored with the event (`page_status`, `page_title`, `page_text`, `page_text_length`), on a
404 / 410 as on a page recognised by its wording, so that `GONE_PHRASES` can be corrected from real pages. An
`unknown` event carries none (that page is captured as usual). The stop rules and the verdicts are unchanged. The
same verdict again within 24 h is still stored once, but gains the page when the stored event had none.

Dashboard database (`var/dashboard.db`, written by `dash/capture.py`, read-only for the backend):

| table | columns |
|---|---|
| `capture_walks` | `id` (the extension's walk id), `site`, `signature`, `url` (page 1 of the search), `started_at`, `ended_at` (browser clock), `received_at` (server clock; of the LAST summary when a resumed walk replaced its first one), `first_page`, `n_pages`, `n_ads` (distinct ads listed), `site_total` (results the site announced, Leboncoin `searchData.total`, when read), `ended_by` (`end` or the reason it was cut: `run-cap`, `day-cap`, `challenge`, `http-error`, `login`, `tab-closed`, `user`, `page-limit`…), `complete` (0/1, after the server's checks), `why` (why not complete: `not-from-page-1`, `stopped:<reason>`, `page-mismatch`, `other-search`, `page-not-captured`, `no-ad`, or `serveur : …`), `first_capture_at`, `last_capture_at` (reception of its first / last page capture), `login`, `extension_version`, `pages` (JSON `[{"page", "capture_id", "ads": [ad ids in page order]}]`), `resumes` (JSON `[{"page", "stopped_at", "resumed_at", "reason"}]`, NULL when the walk was never cut and resumed) |
| `capture_gone` | `id`, `site`, `external_id` (= `listings.source_id`), `path` (of the ad address, no query), `state` (`gone` \| `unknown`), `evidence`, `status` (HTTP), `phrase` (wording matched), `title`, `context` (unknown only; redirect: the first 200 characters of the landing page), `to_path` (redirect only), `to_kind` (redirect only, extension 0.5.2+: `search` \| `ad` \| `other`; column may be absent), `at` (browser clock), `received_at` (server clock), `by` (`autopilot` \| `user`), `login`, `extension_version`, `page_status`, `page_title`, `page_text`, `page_text_length` (gone only, extension 0.4.0+: what the page showed; NULL before). The same verdict about the same ad within 24 h is stored once. |
| `captures` | (see "The dashboard's side") + `extension_version` (of the extension that sent the capture; NULL for the captures received before the dashboard restart that added the column) |

Endpoints (relative to the dashboard root): `POST api/capture/walk` (JSON, gzip accepted, at most 1 MB, 500 pages, 200
ad ids per page; answer `{ok, id, complete, why, duplicate, replaced}`; the same id again is not stored twice, except
the longer summary of a resumed walk, which replaces the first: `replaced: true`);
`POST api/capture/gone` (JSON, at most 16 kB; `{ok, id, state, duplicate}`; `path` must be the ad path of `external_id`);
`GET api/capture/walks[?site=][&limit=1..50]` -> `{"sites": {site: {"counts": {total, complete}, "last",
"last_complete", "walks": [newest first, without the page lists]}}, "gone": {total, gone, unknown, last_received_at}}`
(for the extension's popup and the dashboard). `GET api/capture/todo` also lists the **listings to verify** (below).

**The owner's own searches (2026-11-17; `captures.owner_searches`).** A search page captured in the owner's browser
is not always HIS search. Seen that day: pap.fr answered the address of a removed ad with the listing page of its
town (`/annonce/locations-pontoise-95-g43636`); the extension captured it as a search (3 captures of 9 cards), took
it for the last search, and its autopilot walked it and opened its ads. Rule, per site:

- a site DECLARES the owner's search(es) by `sites[].autopilot.start_search` of the capture configuration
  (`web/dash/capture_config.json`; path: `[captures] capture_config`, else `$APPART_CAPTURE_CONFIG`) and / or by a
  row of `capture_walk_start (site PRIMARY KEY, url, set_at, login)` of the dashboard database (the search the owner
  pinned; read defensively, the table may not exist). Both are turned into signatures; their union is the site's set.
  The file's part is remembered in `meta.owner_searches`: an unreadable file (being rewritten) keeps the last one;
- for a site with a declaration, ONLY the search captures and walks whose signature is in that set count. Any other
  search is **foreign**: its ads are stored, merged and "seen online" exactly as before (scope rules included), but
  it writes no `listing_searches` row (`capture_log.search_role = 'foreign'`; a membership of that signature written
  before the rule gets `left_at`, nothing is deleted), and its walks are logged `walk_log.outcome = 'foreign'` and
  mark nothing. `status` prints one `foreign` line per such search (information, not a PROBLEM);
- a COMPLETE walk does not make a search the owner's (the autopilot walks whatever the browser last showed: that is
  how the foreign one was walked);
- a site that declares nothing (leboncoin, seloger today) is unchanged: every search of it counts;
- when the owner changes his declared search, the former one becomes foreign for the captures processed from then on.

**Redirect = evidence of removal (pap only, conservative; extension 0.5.2; `captures._apply_redirect`).** A
`capture_gone` row with `state = 'unknown'`, `evidence = 'redirect'` and `to_kind = 'search'` — the ad address was
answered with a LISTING page of the same site (`to_path`; `to_kind` = `search` | `ad` | `other`, what the landing
page is by the site's URL rules; the column is absent from older dashboard databases and NULL = unknown) — is
evidence, not proof. Columns read: `id, site, external_id, state, evidence, received_at, to_kind`.

| event | effect (`gone_log.outcome`) |
|---|---|
| first such redirect at G, listing `active`, nothing displayed it after G | `missing`, `missing_since` = G (`missing`) |
| again at G2 >= `walk_infer_hours` (12 h) after `missing_since`, nothing displayed it in between | `removed`, `removed_at` = `missing_since`, `removal_evidence` = `redirect_2` — or `absent_walk_redirect` when the listing was missing because a complete walk had missed it (`removed`) |
| again, sooner | nothing more (`redirect_again`) |
| the listing, missing by a redirect, is absent from the next complete walk of its (owner's) search | `removed`, `removal_evidence` = `redirect_absent_walk` (counted in `walk_log.n_removed`; no 12 h needed: two independent pieces of evidence) |
| any ad-page or search capture received after `missing_since` | `active` again (the existing rule) |
| a page displayed the ad after the event / no such listing / already removed | `seen_later` / `no_listing` / `already_removed` |
| redirect with `to_kind` `ad`, `other`, NULL or no column; any redirect on leboncoin / seloger; `evidence = 'text'` | nothing (`unknown`), as before |

A listing known from alert e-mails only (no `listing_searches` row) is confirmed by the second redirect alone.

**What the backend does with them** (`captures.apply_absences`, in each `captures` step after the captures, in the
order the walks / events were received, each applied once: `walk_log`, `gone_log`):

| evidence | effect |
|---|---|
| Complete walk of search S on site X, at time T = reception of its first page capture | For each listing of X that a search capture of S displayed before (`listing_searches`), that the walk does not list (ids of its summary) and that no page displayed since T: **first walk without it -> `missing`, `missing_since` = T**. |
| ... the listing was already absent from an earlier complete walk of S, at least 12 h before T, and nothing displayed it since | **-> `removed`, `removed_at` = `missing_since`, `removal_evidence` = `absent_2_walks` (inferred).** Less than 12 h: nothing more. |
| ... the listing was shown online (its ad page, an alert e-mail) after its first absence from S, and is absent from S again | It left that search (rent or criteria changed), not the site: `listing_searches.left_at` is set, the listing stays `active` and S says nothing more about it. |
| `gone` event at time G (reception) for a listing | **-> `removed`**; `removed_at` = `missing_since` when a walk had already missed it, else G; `removal_evidence` = `detail_404` / `detail_410` / `page_expired`. Ignored when a page displayed the ad after G (`seen_later`) or when it is not a listing. |
| `unknown` event, incomplete walk | Nothing. |
| Suspect walk: complete, but it lists no ad, or fewer than 60 % of the ads of the previous complete walk of S, or fewer than 60 % of the results the site announced | **Nothing is marked.** `walk_log.outcome = suspect`; `status` prints a `PROBLEM` line while it is the last complete walk of that search. (The next complete walk is compared with this one: two small walks in a row are believed.) |
| A missing / removed listing displayed by a capture received AFTER the evidence of absence | -> `active` (`store.mark_seen`: `missing_since`, `removed_at`, `removal_evidence` back to null, the episode stays in `listing_history`). A capture older than the evidence (reprocessing) never reopens. |

- **Scope of a walk**: only the listings recorded under the same signature. A listing seen only in another search,
  or known from alert e-mails only, is never touched by it.
- **Order**: a walk or event waits (`deferred`) while captures of its site received before it are not processed yet,
  so that nothing older can contradict it afterwards.
- **Timestamps, the same convention as every source**: `last_seen_at` = the last page that displayed the ad (lower
  bound), `missing_since` = `removed_at` = the first evidence that it was absent (upper bound). **The ad disappeared
  between `last_seen_at` and `removed_at`; both are stored**, and the interval is as wide as the time between two
  walks (or between the last sighting and the visit of the dead page). The market statistics of the dashboard
  ("Marché": `dash/market.py`, `static/js/market.js`) take `removed_at` as the removal time for every source — time
  online = `removed_at` − `first_seen_at`, an upper bound — and treat `missing` as still online (censored at
  `last_seen_at`); these removals enter them without any change. Settings (optional keys of `[captures]`, defaults
  in `captures.py`): `walk_suspect_ratio` 0.6, `walk_infer_hours` 12.
- **Listings to verify**: `GET api/capture/todo` lists the `missing` listings of the two sites after its priority-1
  items and before the rest (oldest absence first), with `verify: true`, `priority` 2 and
  `reason: "à vérifier : absente du dernier parcours"`. The autopilot opens their ad page: the page is there (captured
  -> the listing is `active` again at the next step) or gone (`gone` event -> `removed`). `captured_at` is set
  (= not proposed again) by an ad-page capture or a `gone` event received since `missing_since` and not yet used by
  the backend, or by an `unknown` event of the last 7 days.

### Pictures (`appart/photosrc.py`)

- The server never requests `leboncoin.fr`, `seloger.com`, `pap.fr` or `cdnihddipa.cloudimg.io` (SeLoger's picture
  host), whatever listing quotes the URL (`photosrc.blocked`; used by `enrich.cache_photos` and the fingerprints), and
  never downloads anything for a `leboncoin` / `seloger` / `pap` listing.
- The owner's browser may upload the pictures: `var/captures/photos/<site>/<external_id>/index.json` (ordered list of
  `{url, file, order, kind: gallery | thumb, width, height, bytes, received_at}`) next to the files, served by the
  dashboard at `api/capture/photo/<site>/<external_id>/<file>`. When they exist: the read layer gives them in
  `photos` (below), `enrich` gives copies of the first 6 to the model (inside `var/photos/<listing id>/`, the only
  folder the CLI can read), and the fingerprints are computed from them. Their arrival changes the enrichment input
  hash (for these sources: description + uploaded file names, the remote URLs are not part of it), so a listing
  enriched without pictures is picked up again by the next `enrich` run; the `captures` step reports
  `photos.{with_photos, to_fingerprint, to_enrich}` and recomputes the features of the listings concerned.
- **Guard (`photosrc.own_keys`, `is_foreign`; 2026-11-12).** An uploaded `gallery` file counts as a picture of an ad
  only when its original URL names one of the ad's OWN pictures, once those are known: the picture key in the URL
  (seloger: the UUID; leboncoin: the file name under `/images/`) must be one of the keys of `listings.photos`
  (= `extra.image_keys` of the parsed capture). Known: for `seloger` as soon as `listings.photos` holds a key; for
  `leboncoin` once the ad page is merged (`detail_fetched_at`), and then an EMPTY list means "the ad has no
  picture". Every reader applies it — the read layer (`photos`), `enrich` (files given to the model, input hash),
  the fingerprints (`photo_hashes`), `dup-cases` — through `local_photos(..., photos=, ad_seen=)`. A foreign file is
  never shown, read or fingerprinted; `thumb` entries are not concerned. See "Foreign uploads" below.
- Read layer, `leboncoin` / `seloger` listings: `photos` = the uploaded pictures' dashboard-relative URLs when
  there are some (`photos_origin: "captured"`), else the site's own URLs (`"remote"`: only the owner's browser
  loads them), else `[thumbnail_url]` (`"thumbnail"`); `photos_remote` = the site's own URLs (not in the slim view).

### The dashboard's side

Helpers of the dashboard (its own environment, `web`; the backend reads the same table and files
directly, without importing the dashboard):

```python
from dash import capture
for row in capture.pending(site="leboncoin", page_type="ad"):   # processed_at IS NULL, oldest first
    doc = capture.read(row)                                     # the file above
    ...                                                         # parse doc["capture"], update the listing
    capture.mark_processed(row["id"])
```

**Publications to re-check come first** (2026-11-18, "Cross-site re-check"): a publication of the sites with a
pending row in the backend's `recheck_queue` (`channel` `browser`) is listed before everything else, oldest request
first, with `priority` 0, `recheck: true`, `reason` "à vérifier : retirée sur `<site>` (`<jj/mm/aaaa>`)" ("absente
sur" when the other publication is only missing), `recheck_site`, `recheck_status`, `recheck_at`,
`recheck_requested_at`, `recheck_reason` (the backend's sentence) — also when its ad page is already merged, and
beyond `MAX_AD_FAILURES`; `verify: true` too when it is `missing`. `captured_at`: an ad-page capture or a `gone`
event received since the request and within the last 12 h (`RECHECK_RETRY_SECONDS`): not opened again before that.
The item leaves when the backend closes the request.

`GET api/capture/todo[?site=leboncoin|seloger][&limit=1..500]` (`capture.todo_state`) lists the listings to verify
(`status = missing`: see "Walks and gone events") and the listings whose source
is `leboncoin` or `seloger`, `status = active`, whose ad page the backend never merged (`listings.detail_fetched_at`
NULL, read directly in the main database; the `captures` table no longer decides):
`{"count", "to_open", "total", "items": [{"key", "source", "origin": "listing", "title", "city", "price", "url",
"captured_at", "priority", "reason"}], "problems": [...]}`. `total` = before `limit` (default and maximum 500);
`captured_at` = an ad-page capture was received and has no `capture_log` row yet (the extension does not open it again).

**Photos to fetch (`?photos=1`, sent by the extension from 0.4.0).** With that parameter the list also holds, LAST
(`priority` 4, `photos: true`, `reason: "photos à récupérer"`, those passing the cuts first), the active SeLoger
listings whose ad page IS merged, whose own pictures are known (`listings.photos`) and of which no stored `gallery`
photo is one (`capture.has_own_gallery`): the ads whose uploads were foreign. The autopilot opens their page like any
other; the extension uploads the ad's gallery even when the page capture itself is unchanged (not re-sent within its
10 minutes, or stored again otherwise). As soon as one own photo is stored the listing leaves the list. A page opened
`PHOTO_TRIES` (2) times by an extension >= 0.4.0 (`captures.extension_version`) without any own photo arriving goes to
`problems` (`reason: "photos non récupérées après 2 ouvertures de la page"`) and is not opened again. Without the
parameter (older extensions, `api/capture/status`) these listings are never listed: an older extension would upload
the wrong pictures again.

- Order (the extension opens the pages in this order). `priority` 1: passes the default hard cuts of the scoring and
  is not in a duplicate group with a directly collected listing still online (`bienici`, `inli`, `cdchabitat`,
  `jinka`); 2: passes the cuts, is such a duplicate (full data exists already); 3: fails the cuts (listed last, not
  removed). Inside each: no usable description first (under 80 characters), then the lower rent per m² (unknown last),
  then the newer `first_seen`; the listings with `captured_at` after everything else. `reason` is one French line
  (`dans les critères, sans description`, `hors critères : loyer 2100 € > 2000 €, meublé`...).
- The cuts (`capture.CUTS`, `capture.hard_cuts`) copy the client's defaults, which are the reference (`cuts` of
  `DEFAULT_SETTINGS` and `hardCuts()` in `web/static/js/scoring.js`; a test compares the numbers): rent with charges
  > 2000, surface < 65, rooms < 3, furnished, rent per m² < 9, drive time > 45 min (an estimated time up to 5 min over
  the limit does not cut, as in the page). An unknown value never cuts.
- `problems`: listings left out of `items` because more than `MAX_AD_FAILURES` (2) captures of their ad page were
  processed by the backend (`capture_log`, `page_type = ad`; older versions of one page view not counted) while the
  listing is still not completed: `{"key", "source", "origin", "title", "city", "price", "url", "failures",
  "last_capture_at", "reason"}`, `reason` = the `error` of the last one, or that it was read without completing the
  listing. They are no longer opened by the autopilot; a later successful merge simply completes the listing.
- Ads seen in a search-page capture that are not listings yet are no longer listed: they become listings (or
  `scope_skips`) at the next `captures` step.

URL shapes seen for real: Leboncoin ad `/ad/locations/<digits>` (matches `AD_PATHS`); SeLoger ad
`/annonce/location/<region>/<dept>/<city-cp>/<12 letters and digits>` (NOT matched by the `AD_PATHS` of
`dash/capture.py` nor by the extension's patterns, which expect `/annonces/…/<digits>.htm`: `captures.external_id`
would be NULL for a SeLoger ad page; the backend parser reads the id from the URL itself).

### Captured photos (extension 0.2.0, `dash/capture.py`)

Written by the dashboard when the extension uploads the listing photos the browser showed (the server never fetches
them). CONTRACT:

- Files: `var/captures/photos/<site>/<external_id>/<sha1(original url)[:16]>.jpg` (under `APPART_CAPTURES_DIR` when
  set; directories 0700, files 0600). Always JPEG, at most 1.5 MB, normally at most 1280 px on the long side (reduced
  and re-encoded in the browser, quality 0.8; a PNG / WebP upload is converted). At most 30 files per ad.
- `var/captures/photos/<site>/<external_id>/index.json`: a JSON list, rewritten atomically at each upload, of
  `{"url", "file", "order", "kind", "width", "height", "bytes", "received_at"}`. `url` = the address the browser
  fetched (its sha1 names `file`); `kind` = `gallery` (photo of the ad page, `order` = position in the gallery, from
  0; positions can have gaps: a tiny or unreadable picture is skipped) or `thumb` (the picture of a search result,
  `order` 0); `width` / `height` / `bytes` = of the stored file; `received_at` UTC ISO. Sorted: gallery photos by
  `order`, then thumbnails. The same `url` for the same ad is stored once; a thumbnail later seen in the gallery
  becomes `gallery` with its gallery `order`. A search thumbnail is only uploaded for an ad that has no photo yet,
  so an ad seen only in searches has 1 entry (`thumb`), and may later have its gallery next to it (other variant of
  the same picture, other `url`).
- `<external_id>`: the ad id of the page address (ad page) or of the result card's link (search page). Leboncoin:
  digits (`list_id`). SeLoger: since 0.2.0 `AD_PATHS` (dashboard and extension) also read the real shape
  `/annonce/<type>/…/<8-16 capitals and digits>` (e.g. `26FLKK77RQYG`), so SeLoger folders are named by that id, and
  `captures.external_id` is no longer NULL for such an ad page.
- Endpoints (all relative to the dashboard root): `POST api/capture/photos/known` `{site, items: [{external_id, url}]}`
  -> `{ok, known: [bool per item], counts: {external_id: n}}`; `POST api/capture/photo?site=&external_id=&url=&order=&kind=&capture_id=`
  (raw image body) -> `{ok, file, duplicate, count}`, 409 at 30 photos, 413 over 1.5 MB, 422 when it is not a
  readable JPEG / PNG / WebP or a parameter is invalid (`capture_id` is checked, not stored);
  `GET api/capture/photo/<site>/<external_id>/<file>` serves one (`Cache-Control: private, max-age=31536000, immutable`);
  `GET api/capture/status` has `photos: {ads, files}`. Python: `capture.photo_index(site, external_id)` -> the list.
- Photos chosen by the extension (0.4.0). **Ad page: the list the page embeds FOR THIS AD, and nothing else**
  (`adPhotos`, basis `blob`) — Leboncoin: the ad of `__NEXT_DATA__` whose `list_id` is the page's id,
  `images.urls_large`, else `urls`; SeLoger: `app_cldp.data.classified` of the state blob
  `__UFRN_LIFECYCLE_SERVERREQUEST__` when its `id` is the page's id, `sections.gallery.images[].url` (else
  `domains.medias.images[].url`), on `mms.seloger.com` (shape checked on 277 real ad pages). That list is the
  allow-list: when the blob describes the ad, nothing else of the page is ever uploaded — also when the list is
  EMPTY (an ad without picture has no gallery). Without a usable blob (client-side navigation: `blob_fresh` false;
  blob too big) the fallback (basis `images`) takes only the images the page RENDERED that are not foreign
  (`photoForeign`): not inside a card or link of another ad, not inside a part of the page that lists other ads
  ("Plus de biens similaires", recommendations: the largest element around a link to another ad that does not hold
  the page's `h1`), not inside a link that leads elsewhere (agency page, banner), not in an `aside` / `footer` /
  `nav`, not named logo / banner by the page, not banner-shaped (over 3:1), at least 120 px. At most 20. Search page:
  per result card, the first picture that was loaded (at least 120 px). Hosts: `img.leboncoin.fr`,
  `cdnihddipa.cloudimg.io` (SeLoger result cards), `mms.seloger.com` (SeLoger ad galleries; new host permission of
  0.4.0).
- **Foreign uploads (defect of the extensions before 0.4.0, cleaned from 2026-11-12 on).** On a SeLoger ad page those
  versions only accepted `cdnihddipa.cloudimg.io` and took "the largest gallery list" of the page's blobs: every file
  they uploaded as `gallery` for a SeLoger ad was a picture of the "Plus de biens similaires" carousel or an agency
  banner — never the ad (0 own file out of the 2 485 `gallery` files of 183 ads set aside by the end of 2026-11-12,
  the 0.3.0 autopilot still adding about 20 per ad page it opens; the `thumb` entries were right). On Leboncoin the
  blob rule was right (1 428 `gallery` files of 160 ads all belong to their ad) except for ads WITHOUT any picture,
  where the fallback uploaded the pictures of the similar ads shown under them (7 ads, 24 files; judged once their
  ad page is merged). `appart captures --clean-photos --apply` (`captures.clean_photos`, also run by each `captures` step)
  compares each `index.json` entry with the ad's own picture keys and MOVES the foreign `gallery` files to
  `<ad folder>/rejected/<file>`, their index lines to `rejected/index.json` (same fields + `rejected_at`, `reason`);
  `index.json` keeps the rest. Nothing is deleted. A folder the dashboard wrote in the last 2 minutes is left for the
  next run. The dashboard never serves `rejected/` (a photo file name has no `/`), answers `known: true` for an
  address listed there and does not store it again (`POST api/capture/photo` -> `{duplicate: true, rejected: true}`).
  The listings left without a gallery picture are the "photos to fetch" of `GET api/capture/todo?photos=1`.
  Duplicate groups that rested on such files were recomputed: two groups split (two different flats of Courbevoie
  joined as twin lots by 2 common carousel pictures; three flats of Ville-d'Avray, each with its own reference,
  joined through their SeLoger publications).

Capture fields and columns added by extension 0.2.0:

- `capture.nav` = `load` | `spa` (page reached by a full document load, or by a navigation inside the page);
  `capture.blob_fresh` = false when the embedded JSON is the one of the address first loaded in the tab (do not trust
  `json` then); `capture.cards` (search pages) = `[{"id", "href", "text", "images"}]`, one per result card (never
  dropped by the size fitting; `html` is capped at 1 600 000 characters on search pages);
  `capture.seq` / `capture.supersedes`: the page grew after its first capture (lazy content, scrolling) and was
  captured again (`seq` 1 to 5, at least 4 s apart) — the envelope also has `seq` and `supersedes`.
- Table `captures`: `seq`, `supersedes`, `superseded_by` (id of the newer capture of the same page view). **A row
  with `superseded_by` set is an older version: process the newest one** (`capture.pending()` leaves the others
  out; every version stays on disk).
- `GET api/capture/todo` items carry `origin` (now always `listing`: see "The dashboard's side" above); the extension's
  autopilot loads these pages, per site, in the owner's browser, in the order given.
