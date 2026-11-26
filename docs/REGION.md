# Building the data for your region

Affût computes on your machine the travel times, the nearby stations, the transport lines and the context of the
communes. For that it needs reference data that **you download yourself** from public sources, under their own
licences. None of this data is in the repository, and no listing or destination position is sent to an online
service: the downloads are whole files, with no parameter.

## 1. Choosing the region

`[region] preset` in `affut.toml` names a folder of `regions/`. A single preset is provided: `idf`
(Île-de-France, [`regions/idf/region.toml`](../regions/idf/region.toml)): départements, OpenStreetMap extract,
Île-de-France Mobilités GTFS, interchange hubs, settings of the in'li and CDC Habitat sources.

For another area, there are two options:

- `preset = "custom"` and a `[region.custom]` section in `affut.toml`, with the same keys as `region.toml`;
- or a new folder `regions/<id>/region.toml` (contributions welcome).

Keys of a region (validated by `app/appart/region.py`):

| Key | Required | Role |
|---|---|---|
| `id`, `label` | yes | Identifier (`[a-z0-9_-]`) and displayed name. |
| `country` | yes | Two-letter country code. The `fr` pack and the `context` and `scope` steps assume France. |
| `departments` | yes | Codes of the départements covered. |
| `[[gtfs]]` | yes | One block per transport network: `id`, `url` (http(s), `file://` or local path), `id_prefix`, `line_labels` (`idfm` or `generic`), `dir`. |
| `[osm] extract_url` | for routing | OpenStreetMap extract in `.osm.pbf` format (for example a regional Geofabrik file). |
| `timezone`, `packs` | no | Time zone; packs that make sense here. |
| `[journeys]` | no | `service_date` (`"auto"`: the next Tuesday that is not a public holiday in the GTFS calendar), `gtfs_dir`. |
| `[map]` | no | `center` `[lon, lat]`, `zoom`, `emphasis_lines`. |
| `[hubs.*]`, `[hubs_walk]`, `[hubs_fallback]`, `[features]` | no | Interchange hubs: only a fallback for door-to-door journeys. |
| `[sources.inli]`, `[sources.cdchabitat]` | for these sources | Mapping from département to the site's search address. |
| `[routing] rush_file` | no | Rush-hour model fitted to your area (see `routing/rush.toml`). |

```sh
cd app && uv run python -m appart region check      # validates the chosen region
```

Regions outside France: outside the scope of version 1. A `custom` region with its own GTFS works for public
transport journeys, but the `context` and `scope` steps read French public files.

## 2. What you need before building

- The household's **search zone** and, for a zone defined by travel time, its **anchor destination** (the place
  around which the zone is drawn, in driving time): the `[household]` seed of `affut.toml` or the Réglages (settings)
  page. The `scope` step needs it.
- For routing: the Valhalla engine, in its own environment (`routing/README.md`):

  ```sh
  cd routing && uv venv .venv && uv pip install --python .venv/bin/python pyvalhalla
  ```

  With Docker: an image built with `AFFUT_WITH_ROUTING=1` ([INSTALL.md](INSTALL.md)).
- Disk space and memory: a regional OpenStreetMap extract weighs hundreds of MB, the routing graph more, and building
  it can take several GB of memory.

## 3. Building

```sh
cd app && uv run python -m appart region build                 # every step, in order
cd app && uv run python -m appart region build --step gtfs     # one step (repeatable: --step a --step b)
```

With Docker:

```sh
docker compose -f deploy/compose.yaml exec scheduler /opt/affut/deploy/entrypoint.sh appart region build
```

The steps, in the order they run:

| Step | Network | What it produces |
|---|---|---|
| `osm` | yes | Downloads the `[osm] extract_url` extract into `<routing_dir>/osm/`. |
| `graph` | no | Builds the Valhalla routing graph (`<routing_dir>/valhalla/tiles/`). |
| `gtfs` | yes (except local files) | Downloads and unpacks each `[[gtfs]]` under `<data_dir>/raw/gtfs/`. |
| `stations` | no | `stations.json`: stations, lines, frequencies, direct times to the hubs. |
| `lines` | yes for `idfm` | `lines.geojson`: course of the lines for the map. |
| `context` | no | Safety, priority neighbourhoods, shops, green spaces, living environment of the communes (`fr` pack). |
| `scope` | yes (missing boundaries) | Travel-time zone around the anchor destination, `communes_scope.json`, `communes_all.json`. |
| `transit` | no | Timetable of one service day and door-to-door journey profiles (`<data_dir>/transit/`). |

The `context` step reads French public files that must have been downloaded once (INSEE, data.gouv.fr):

```sh
cd app && uv run python -I ../data/build/build_context.py download --data-dir <data_dir> --region ../regions/idf/region.toml
```

A step that fails stops the build and prints the end of its log; rerun it alone with `--step` once the problem is
fixed.

## 4. Updating

- Timetables: GTFS feeds have a limited calendar (a few weeks). Nothing refreshes them automatically (the step
  downloads data): rerun `--step gtfs --step stations --step transit`, then `python -m appart journeys` to recompute
  the journeys of the listings. `setup status` and the Réglages page warn 14 days before the calendar ends.
- Road map: `--step osm --step graph` a few times a year is enough.
- Zone or destination changed in the Réglages page: the recomputations go through the `jobs` command (scheduled
  task).

## 5. Licences of the data you download

You download this data yourself and you are bound by its licences. Affût does not redistribute it.

| Data | Usual licence | What it means for you |
|---|---|---|
| OpenStreetMap (roads, shops, green spaces) | Open Database License (ODbL) 1.0, © OpenStreetMap contributors | Private use is free. If you **publish** a derived database (graph, built files), it must stay under ODbL, with the attribution. Any map or image shown publicly carries the notice "© OpenStreetMap contributors". |
| Île-de-France Mobilités GTFS | ODbL at the time of writing (check the dataset's page) | Same obligations: attribution, share-alike for a published derived database. |
| Other GTFS feeds | Varies by publisher (ODbL, Licence Ouverte, CC BY…) | Read the dataset's licence before using it. |
| INSEE, data.gouv.fr, Base Adresse Nationale, geo.api.gouv.fr, crime statistics | Licence Ouverte / Open Licence 2.0 (Etalab) | Free reuse with attribution of the source. |
| Île-de-France rail network routes ("Tracés du réseau ferré d'Île-de-France") | Licence Ouverte 2.0 | Same. |

In practice: keep the built files on your server, do not commit them (the `.gitignore` excludes them) and do not
publish them without meeting these conditions. The base maps shown in the page come from OpenFreeMap, with the
required OpenStreetMap attribution. Details: [`NOTICE`](../NOTICE), `data/README.md`, `data/poi_sources.md`,
`data/safety_sources.md`.
