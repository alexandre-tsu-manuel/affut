# Sources d'annonces

**Rappel.** Chaque utilisateur est seul responsable du respect des conditions d'utilisation des sites qu'il consulte
et du droit applicable (voir [`DISCLAIMER.md`](../DISCLAIMER.md)). Les conditions d'un site peuvent interdire toute
collecte automatisée : lisez-les avant d'activer une source, et n'activez que celles que vous avez le droit
d'utiliser. Affût n'est affilié à aucun de ces sites.

Les sources actives se choisissent dans `affut.toml` :

```toml
[sources]
enabled = ["captures"]       # parmi bienici, inli, cdchabitat, jinka, mail, captures
```

La commande `python -m appart collect` (tâche planifiée) lance chaque source active, met à jour l'historique (baisses
de loyer, retraits), recalcule les features et les doublons. `python -m appart status` affiche, par source, le dernier
passage, les comptes et la dernière erreur.

## Les sources

| Source | Ce qu'elle fait | Ce qu'elle exige |
|---|---|---|
| `bienici` | Lit les pages de résultats publiques du site (réponses JSON que ses pages utilisent), commune par commune de la zone, puis vérifie qu'une annonce disparue est bien retirée. Aucune page de détail : la recherche donne déjà tout. | Rien d'autre que la zone de recherche (`communes_scope.json`, voir [REGION.md](REGION.md)). |
| `inli` | Lit les pages de recherche par département et les pages de détail des annonces nouvelles ou modifiées (HTML). | La correspondance des départements dans `[sources.inli]` de la région (fournie pour `idf`). |
| `cdchabitat` | Lit les pages de recherche par département et le détail des lots. N'appelle pas les adresses que le `robots.txt` du site interdit. | `[sources.cdchabitat]` de la région (fournie pour `idf`). |
| `jinka` | Lit les annonces des alertes de **votre** compte Jinka par son API, en lecture seule (aucune modification du compte). | `AFFUT_JINKA_TOKEN` : le jeton de votre session. Il expire ; `status` indique sa date d'expiration. |
| `mail` | Relève en lecture seule (IMAPS) une boîte dédiée qui reçoit les alertes e-mail de Leboncoin, SeLoger ou PAP, et en extrait les annonces. Vérifie l'expéditeur par l'en-tête `Authentication-Results` du serveur de la boîte. | `[sources.mail]` (`host`, `authserv_id`, `sites`…), `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`. Une boîte réservée à cet usage. |
| `captures` | Traite les pages que les membres ont ouvertes eux-mêmes dans Chrome et que l'extension a copiées vers Affût. Aucune requête réseau. | L'extension ([EXTENSION.md](EXTENSION.md)) et un jeton d'API par membre. |

Les alertes e-mail et l'extension sont la voie prévue pour les sites qui ne veulent pas de visite automatisée :
Affût ne lit alors que ce que le site vous a envoyé ou que vous avez affiché vous-même.

## Location ou achat

A household that buys (`household set search.kind '"buy"'`) collects only with the sources that can read sales:
`bienici`, `jinka`, `mail` (Leboncoin, SeLoger and PAP alerts) and `captures` (Leboncoin, SeLoger and PAP pages
opened in Chrome). Every one of them reads sales from **assumed** rules, not yet checked against real pages: see
"Bien'ici en vente : non validée" below and "Sale mode of the mail alerts, captures and Jinka". `inli` and
`cdchabitat` are social landlords: they only let, and stay « location seulement » :

- la collecte les saute et l'écrit dans son journal (une ligne par source, jamais une erreur) ;
- `status` les liste sous « location seulement » ;
- `config check` les signale par un avertissement, sans échouer.

Les annonces de location déjà en base sont gardées telles quelles. Un foyer qui revient à la location les retrouve.

### Bien'ici en vente : non validée

La lecture des annonces de vente de Bien'ici n'a jamais été confrontée à une vraie réponse du site. Les noms des
champs d'une vente (prix hors honoraires, honoraires, charges de copropriété, taxe foncière, nombre de lots,
procédure, neuf) sont **supposés**. Ils tiennent dans une seule table, `SALE_FIELDS`, en tête de
`app/appart/sources/bienici.py`. Chaque champ est lu avec `.get` : un nom faux donne une valeur inconnue, jamais une
erreur ni un faux chiffre. Le prix lui-même (`price`) est le même champ qu'en location.

Tant que ce n'est pas validé :

- la constante `SALE_VALIDATED` vaut `False` ;
- chaque collecte d'achat écrit un avertissement dans le journal ;
- `status` affiche « vente non validée » sous `bienici` ;
- la page Réglages le dit dans sa section Achat.

Pour valider (à faire à la main, par le propriétaire de l'installation, jamais par un test) :

1. Ouvrir une recherche de vente sur le site dans votre navigateur. Dans les outils de développement, onglet
   Réseau, enregistrer la réponse de `realEstateAds.json` (une page de résultats).
2. L'anonymiser : remplacer adresses, références, noms d'agence, téléphones, adresses des photos et coordonnées par
   des valeurs fictives ; garder les noms des champs et le type des valeurs. Ne garder que trois ou quatre annonces,
   dont une avec honoraires à la charge de l'acquéreur et une en viager ou occupée si possible.
3. Remplacer `app/tests/fixtures/bienici_search_buy.json` par cette réponse.
4. Corriger `SALE_FIELDS` (et `FEES_PAYER` pour les valeurs de la personne qui paie les honoraires) selon les vrais
   noms. Puis ajuster les valeurs attendues de `test_bienici_sale_fields_through_the_mapping_table`
   (`app/tests/test_parsers.py`).
5. Passer `SALE_VALIDATED` à `True`, retirer la mention « non validée » de la page Réglages (`dealview.js`), lancer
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
« vente : non validée » next to `jinka`, `mail` and `captures` (with the sites concerned).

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

## Sobriété des requêtes

- Une seule requête à la fois par site, avec une pause minimale entre deux requêtes au même hôte
  (`[advanced.http] delay_seconds`, 1,5 s par défaut), et un nombre maximal de pages de détail et de vérifications
  de retrait par passage (`[advanced.collect]`).
- Un passage de collecte toutes les quelques heures suffit à suivre un marché locatif ; le planning proposé est de
  3 heures.
- Une source qui reçoit un refus ou une page de vérification s'arrête pour ce passage, sans contourner.
- Les photos sont téléchargées une fois et gardées dans `var/`.

## Le parcours automatique de l'extension

L'extension sait aussi parcourir seule une recherche et ouvrir les annonces à compléter (« autopilote »). Ce mode est
**désactivé par défaut** et exige **deux déclarations** :

1. Le propriétaire du foyer déclare, dans la page Réglages, que le foyer a obtenu l'**autorisation du site** pour ce
   parcours automatisé. <!-- à vérifier après lot G -->
2. Chaque membre coche, dans les réglages de son extension, sa propre déclaration pour ce site.

Sans les deux, le bouton du parcours reste inactif et l'extension dit pourquoi. N'activez ce mode que si le site vous
y autorise expressément.

## Ajouter une source

Le code des sources est dans `app/appart/sources/` (une classe par site, `base.py` pour le contrat), les analyseurs
d'e-mails dans `app/appart/mail.py`, ceux des pages capturées dans `app/appart/capture_parsers.py`. Toute
contribution d'une nouvelle source doit s'accompagner de pages d'exemple anonymisées dans `app/tests/fixtures/` : les
tests ne font aucune requête réseau. Voir [CONTRIBUTING.md](CONTRIBUTING.md).
