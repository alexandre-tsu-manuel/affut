# Safety: sources, method and limits

Written on 12/11/2026. Files described: `securite_communes.json`, `qpv.geojson`.
Regeneration: `cd data/build && .venv/bin/python -I build_context.py securite` (and `qpv`). Downloads: `... build_context.py download`.

## 1. Main source: the SSMSI commune-level database

- **What**: "Bases statistiques communale, départementale et régionale de la délinquance enregistrée par la police et la gendarmerie nationales" (commune, département and region statistical databases of crime recorded by the national police and gendarmerie), Service statistique ministériel de la sécurité intérieure (SSMSI, the statistics office of the Ministry of the Interior).
- **Where**: https://www.data.gouv.fr/datasets/bases-statistiques-communale-departementale-et-regionale-de-la-delinquance-enregistree-par-la-police-et-la-gendarmerie-nationales
- **Edition used**: July 2026 (published on 09/07/2026, files produced on 25/06/2026), data 2016 to 2025, commune geography as of 1 January 2026. Licence Ouverte 2.0. Downloaded on 12/11/2026 into `raw/securite/` (commune database as parquet, département and region databases as CSV, supplementary xlsx file, PDF documentation).
- **What the database counts**: offences recorded by the police and the gendarmerie, assigned to the commune **where they were committed** (except fraud, counted at the victim's place of residence). Rates per 1000 inhabitants (municipal population 2023), or per 1000 dwellings for burglaries (dwellings 2022).
- Every commune of the scope (`communes_scope.json`, the installation's search area) must be present in the database; the build says which are missing.

### Indicators used (15, all those available at commune level)

| JSON key | SSMSI label | Counting unit |
|---|---|---|
| `violences_sexuelles` | Violences sexuelles (sexual violence) | victim |
| `violences_physiques_hors_famille` | Violences physiques hors cadre familial (physical violence outside the family) | victim |
| `violences_physiques_intrafamiliales` | Violences physiques intrafamiliales (domestic physical violence) | victim |
| `vols_avec_armes` | Vols avec armes (armed robbery) | offence |
| `vols_violents_sans_arme` | Vols violents sans arme (violent theft without a weapon) | offence |
| `vols_sans_violence_personnes` | Vols sans violence contre des personnes (non-violent theft from persons) | victim heard |
| `cambriolages_logement` | Cambriolages de logement (residential burglary) | offence, per 1000 dwellings |
| `vols_de_vehicule`, `vols_dans_vehicules`, `vols_accessoires_vehicules` | Vols de / dans / d'accessoires sur véhicules (theft of / from / of parts of vehicles) | vehicle |
| `destructions_degradations` | Destructions et dégradations volontaires (criminal damage) | offence |
| `usage_stupefiants`, `usage_stupefiants_afd`, `trafic_stupefiants` | Drug use (including fixed fines), drug trafficking | person implicated |
| `escroqueries` | Escroqueries et fraudes aux moyens de paiement (fraud, including payment fraud) | victim (place of residence) |

**Name change to be aware of**: the indicator "coups et blessures volontaires sur personne de 15 ans ou plus" (intentional assault on persons aged 15 or over) no longer exists since the July 2025 edition. It is replaced by "violences physiques intrafamiliales" and "violences physiques hors cadre familial" (all victims, minors included). The second of these serves as the measure of assaults outside the home.

Homicides and attempted homicides exist only at département and region level: they are not used.

### Withheld values

SSMSI rule (documentation, p. 6): a commune value is published (`est_diffuse = diff`) only if the commune recorded more than 5 offences in each of 3 successive years (or no offence 3 years in a row). Otherwise (`ndiff`) the count and the rate are empty, and the database gives instead the **mean of the withheld communes of the same département** for that indicator and year (`complement_info_nombre`, `complement_info_taux`).

Handling in the JSON:
- `taux_AAAA`, `nombre_AAAA`, `taux_moy3` stay **null** when the value is withheld, with `diffuse_2025: false` and `annees_diffusees` (0 to 3).
- `taux_moy3_estime` replaces each withheld year with `complement_info_taux`. It is the only fallback documented by the SSMSI and the one used here. It is not a value specific to the commune: every withheld commune of a département gets the same one. `estime: true` flags it.
- `par_annee` keeps the source rows (published or not, count, rate, and the two fallback columns).

Communes of the scope with a fully published 2023-2025 mean: the share varies by indicator (measured once, 12/11/2026: from about a third of the communes for armed robbery to about four in five for criminal damage). Armed robbery is withheld in most communes, including towns of 50 000 inhabitants (few offences).

### What is computed per commune

For each indicator: 2025 rate, 2023-2025 mean, rank and percentile **among the communes of the scope whose mean is published** (rank 1 = lowest rate; percentile = share of the other ranked communes with a lower rate), ratio to the rate of the Île-de-France region (region database, same edition). The `reference` block gives the rates of Île-de-France, of each département of the region and the distribution within the scope (quartiles).

Île-de-France mean rates 2023-2025 used as the baseline (per 1000): sexual violence 1.76; physical violence outside the family 3.32; violent theft without a weapon 1.54; armed robbery 0.14; burglary 6.55 (per 1000 dwellings); vehicle theft 2.56; theft from vehicles 4.23; theft of vehicle parts 1.81; criminal damage 8.24.

### The two composites

Shared formula: `indice = Σ poids × (taux_moy3_estime of the commune / taux_moy3 of Île-de-France)`. An index of 1.0 matches the region's average level (Paris included) over 2023-2025; 0.5 = half as much. The detail of each contribution is in `composites.<name>.detail`.

| Composite | Components and weights |
|---|---|
| `violence_personnes` | sexual violence 0.35; physical violence outside the family 0.35; violent theft without a weapon 0.20; armed robbery 0.10 |
| `atteintes_biens` | residential burglary 0.40; vehicle theft 0.15; theft from vehicles 0.15; theft of vehicle parts 0.10; criminal damage 0.20 |

Choice of weights: this is a judgement, not a measurement. The two kinds of violence against persons weigh the same and together 70 %; armed robbery weighs little because it is rare and almost always estimated.

Excluded from the composites: domestic violence (it says nothing about the street or the neighbourhood), non-violent theft (pickpocketing, strongly tied to stations and shopping centres), drugs (counts the persons implicated, hence the activity of the police), fraud (counted at the victim's home, often online).

Reliability: `poids_estime` gives the share of the weight carried by estimated components; `fiable` is true when it is ≤ 0.2 (the count per index is in the file's `meta`). `percentile` is computed over all the communes of the scope, `percentile_parmi_fiables` only among reliable communes. The two differ a lot (for one commune of the sample: 64 over all, 33 among the reliable ones), because the small estimated communes cluster at the bottom of the ranking. To compare towns with each other, use the index itself or `percentile_parmi_fiables`.

## 2. Limits to tell the user

1. **Recorded crime, not crime suffered.** The figure depends on complaints being filed and on police activity. According to the SSMSI documentation (p. 5, Cadre de vie et sécurité surveys 2011-2018), only 12 % of victims of sexual violence outside the household file a complaint, against 74 % for burglaries. A higher rate of sexual violence may reflect more reporting (an accessible police station, specialised support), not more assaults.
2. **The commune-level "violences sexuelles" indicator mixes everything**: offences inside and outside the family, female, male and minor victims, old offences reported late. The database gives neither the victim's sex nor the place (street, transport, home). Nationally, 34 541 domestic victims against 87 903 outside the family in 2024 (SSMSI time-series database), i.e. 28 % domestic. It is therefore not a measure of street assaults against women; physical violence outside the family and violent theft without a weapon come closer to it.
3. **The rate is relative to residents, not to the people present.** Communes with a large station, a shopping centre or an office district (Puteaux and Courbevoie for La Défense, Saint-Denis, Roissy, the arrondissements of Paris) have rates inflated by visitors. The regional reference mean includes Paris, which pulls it up for theft.
4. **Nothing below the commune.** No difference between neighbourhoods or streets is visible. A large commune that is average overall can have very different neighbourhoods.
5. **Small communes**: a few offences more or less move the rate a lot; many values there are withheld and replaced by a département mean.
6. **Domestic violence**: present in the JSON, not to be shown as a measure of the neighbourhood.
7. About 1 % of offences with no known commune are distributed by random draw by the SSMSI (documentation, p. 10).

### Recommended presentation in the tool

- Show **classes relative to the area** (for example 5 levels from `quintile` or from the index: well below the regional mean, below, close, above, well above), not a score with decimals.
- Show next to it the 3 or 4 rates that make up the index, with "x times the Île-de-France mean".
- When `fiable` is false: show "peu de faits enregistrés, valeur en partie estimée" (few offences recorded, value partly estimated) rather than a rank.
- Keep the 3-year mean as the main value; the 2025 year alone as information.
- Never call the index "risk of assault for a woman": an honest label is "violences contre les personnes enregistrées dans la commune" (violence against persons recorded in the commune).

## 3. What exists specifically on violence against women in public space and transport

Conclusion: **nothing usable to score a commune or a neighbourhood**. Everything about women, transport or harassment stops at France, Île-de-France or at best the département. The open regional series are included in `securite_communes.json` under `contexte_femmes_transports` (context only).

Search done on 12/11/2026. The site interieur.gouv.fr refuses automated reads: the Interstats pages were read through archived copies when they existed. "Checked" = page or file opened; "not checked" = known from a search-engine snippet or cited by another source.

| Source | What it measures | Granularity | Year | Licence / access | Usable for the score? |
|---|---|---|---|---|---|
| SSMSI, commune database (above) | Recorded victims of sexual violence, with no distinction of sex, place or family setting | Commune | 2016-2025 | Licence Ouverte 2.0 | **Yes**, the only commune-level measure; limits above |
| SSMSI, département database (same dataset) | Same indicators + homicides. Sexual violence 2025 per 1000 inhabitants: 78: 1.42; 92: 1.47; 95: 1.68; 93: 2.01; 75: 3.00 (checked) | Département | 2016-2025 | Licence Ouverte 2.0 | Reference only (`reference.departements`) |
| SSMSI, time-series database, https://www.data.gouv.fr/datasets/service-statistique-ministeriel-de-la-securite-interieure-base-des-series-chronologiques | Victims of sexual violence, physical violence and violent theft **on public transport**; domestic / non-domestic sexual violence; sexist insults (outrages sexistes) | France and Île-de-France only (France only for the last two) | 2016-2025 (insults 2018-2023) | Licence Ouverte 2.0, CSV | Context. Île-de-France: 1 478 victims of sexual violence recorded on transport in 2025 (1 382 in 2022), out of 3 509 in France |
| SSMSI, Interstats Info rapide no. 63, "Infractions pour outrage sexiste et sexuel enregistrées en 2025", 16/04/2026, https://www.interieur.gouv.fr/Interstats/Actualites/Infractions-pour-outrage-sexiste-et-sexuel-enregistrees-en-2025-hausse-de-17-sur-un-an (checked via archive) | Sexist and sexual insults (a petty offence since 2018, a misdemeanour for aggravated cases since April 2023): 3 900 offences in 2025, 90 % of victims women and 14 % on public transport (national police area) | France, a few rates per urban area | 2025 | Publication; no commune or département dataset on data.gouv.fr | No: tiny volumes, mostly reflecting how often fines are issued |
| SSMSI, annual Info rapide on crime on public transport (no. 67 for 2025) | Theft and violence recorded on transport networks | France, Île-de-France | 2025 | Page not reachable that day (not checked); open figures = series above | Context. No data per line or per station |
| SSMSI, "Vécu et ressenti en matière de sécurité" (VRS) survey, https://www.interieur.gouv.fr/Interstats/L-enquete-Vecu-et-ressenti-en-matiere-de-securite-VRS (checked via archive) | Annual victimisation survey since 2022, about 200 000 respondents: reported victimisation, feeling of insecurity, giving up going out alone, by sex | France, regions, a few département maps in the département atlas; no commune | 2025 collection published on 29/10/2026 | Tables attached to the publications; no dataset on data.gouv.fr; licence not stated | Context. Orders of magnitude reported by the specialised press (not checked against the SSMSI PDF): 26 % of women feel unsafe in their neighbourhood, 43 % of people on transport |
| Institut Paris Region, "Victimation et sentiment d'insécurité en Île-de-France", 12th survey (2023), first results, January 2024 (PDF opened from a third-party copy) | Telephone survey every two years since 2001, 9 048 residents of Île-de-France: fear on transport, by mode | Île-de-France; about 900 to 1 200 respondents per département | 2023 (no 2025 edition found) | Publication; no open data | Context. Reported fear by mode: RER 29.9 %, métro 29.2 %, train 19.0 %, bus 15.0 %, tram 14.2 %. 30.7 % of reported sexual assaults take place on transport or in stations. The breakdown by sex and by département is in earlier notes (Note rapide no. 780 of 2018 and no. 964 of 2022), not opened |
| Île-de-France Mobilités, SNCF, RATP (open-data portals) | Search for datasets on security, harassment, CCTV, the 3117 hotline, request stops | - | - | IDFM and RATP: nothing. SNCF: three national datasets dated 2017 (monthly security indicators, cameras, staff), not per station | No |
| Observatoire national de la délinquance dans les transports (ONDT) | Current status and publications | - | - | Not checked; nothing open found | No |
| Sub-commune crime data (IRIS, neighbourhood, geolocated offences) | - | - | - | No open official dataset in France. The SSMSI publishes studies on priority neighbourhoods (Info rapide no. 29 and no. 46) with no downloadable database. A dataset "classement des quartiers IRIS" uploaded by a private individual to data.gouv.fr has no documented method | No (avoid the third-party dataset) |
| National surveys: Virage (INED, 2015), Genese (SSMSI, 2021), HCE consultation of 2015 ("100 % des utilisatrices", 100 % of female users) | Violence suffered by women, including in public space | France | 2015-2021 | Publications. Not reopened that day. The HCE figure comes from a non-representative consultation | No |

Possible use, for the owner to decide: the reported fear by mode (Institut Paris Region survey) could feed a remark such as "RER journey at night" on a listing. That would be a judgement, not a measured local risk.

## 4. Priority neighbourhoods of urban policy (QPV): `qpv.geojson`

- **Source**: Agence nationale de la cohésion des territoires (ANCT), QPV 2024 boundaries (decree of 28/12/2023), https://www.data.gouv.fr/datasets/quartiers-prioritaires-de-la-politique-de-la-ville-qpv, file `QP2024_France_hexagonale_LB93.geojson` (version of 15/01/2026), Licence Ouverte.
- **Contents**: the neighbourhoods that touch the scope + 1.5 km. Properties: `code_qp`, `nom`, `insee_com`, `communes`, `departement`, `surface_ha`. Geometry simplified to 3 m, WGS84.
- **What it is**: a zoning defined by the concentration of low-income households. **It is not a measure of crime.** Show it only as optional context, never in the safety score.

## 5. Checked / assumed

- Checked: reading of the SSMSI PDF documentation (publication rules, fallback, indicator change); presence of every commune of the scope; labels of the 15 indicators; consistency of the regional rates with the region database; regional transport series re-read in the file.
- Assumed: the plain mean of the 3 annual rates (rather than the total of offences divided by the population); the weights of the composites; the 0.2 threshold for `fiable`.
- Not checked: the publications marked as such in the table.
