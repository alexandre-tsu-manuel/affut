# data/ : transport data (sources, licences, refresh)

Other files of this directory have their own notes: `poi_sources.md` (shops, parks, context), `securite_sources.md`.
The rent caps live in the pack "fr" (`packs/fr/rent_caps.json`). This file covers public transport.

Nothing here is computed from a listing or from the workplace by an online service: the files below are public bulk
downloads (no parameter in the request), everything else is computed locally.

## Sources

| File on disk | Source | Edition | Licence | Used for |
|---|---|---|---|---|
| `raw/gtfs/IDFM-gtfs.zip`, unpacked in `raw/gtfs/x/` (117 MB zipped) | Île-de-France Mobilités, GTFS timetable of every operator (rail, métro, tram, bus), https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip | downloaded 12/11/2026, calendar 08/11/2026 to 10/12/2026 | IDFM open-data licence as shown on the dataset page "Horaires prévus sur les lignes de transport en commun d'Île-de-France (GTFS)" of data.iledefrance-mobilites.fr (ODbL at the time of writing; not re-checked by a script) | `stations.json` (frequencies, direct times to the hubs), official line colours in `lines.geojson` |
| `raw/ref/emplacement-des-gares-idf.csv` | IDFM, "Gares et stations du réseau ferré d'Île-de-France (par ligne)" | downloaded 12/11/2026 | as shown on its dataset page | station list of `stations.json` |
| `raw/traces/traces-du-reseau-ferre-idf.geojson` (3.2 MB) | IDFM, "Tracés du réseau de transport ferré d'Ile-de-France", https://data.iledefrance-mobilites.fr/explore/dataset/traces-du-reseau-ferre-idf/ | downloaded 13/11/2026, dataset modified 21/10/2026 | Licence Ouverte v2.0 (Etalab), read from the dataset's metadata | course of the rail lines in `lines.geojson` |

## Built files

| File | Built by | Content |
|---|---|---|
| `stations.json` | `build/build.py` | 679 rail stations around the search area and in Paris, lines, frequencies, direct minutes to the hubs |
| `transit/timetable.npz` (16 MB), `transit/profiles.npz` (31 MB) | `python -m appart transit-build` (in `app/`; code `appart/features/gtfsroute.py`, `journeys.py`) | Timetable of one service day (17/11/2026, a Tuesday) from the IDFM GTFS, every operator, buses included: 1.9 million connections between 06:30 and 19:00 inside the area, the walks of `transfers.txt`, frequencies per stop and line; and for every stop the list of (be there at, arrive at Châtelet at) pairs, with and without buses. Used for the door-to-door journeys of the listings (`features.door_to_door`, see app/SCHEMA.md). |
| `bus_lines.geojson` (2.8 MB, never sent whole) | `build/build_bus_lines.py` | Course of the 1 230 bus lines of the area (most used GTFS shape of each direction, simplified to 10 m), for the map's "bus près du logement sélectionné" layer: the dashboard serves only the few lines asked by `api/bus-lines?ids=`. |
| `lines.geojson` (84 kB, 24 kB gzipped) | `build/build_lines.py` | 44 rail lines for the map: RER A to E, Transilien H J K L N P R U V, tramways T1 to T13 (T3a, T3b), métro 1 to 14 (3bis, 7bis). One MultiLineString per line with `id` (GTFS route id), `short`, `name` (same spelling as `stations.json`), `mode`, `color`, `text` (official colours from the GTFS `routes.txt`), `slot` (side offset so that lines sharing tracks are drawn next to each other). Cut to the extent of `stations.json` plus 4 km, simplified to 8 m. |

The TER, Orlyval, CDGVAL, the funicular and the cable car are left out of `lines.geojson`.
The GTFS `shapes.txt` was tried for the course of the lines and dropped: several métro shapes are wrong (line 6 is
36 km long there, 13.6 km in reality), the dedicated "tracés" dataset is clean.

## Refresh

    cd data/build
    .venv/bin/python -I build_lines.py --download     # fetches the "tracés" file again, rebuilds lines.geojson (5 s)
    .venv/bin/python -I build_lines.py                # rebuild only

The dashboard reads `lines.geojson` at `api/geo/lines` and notices a new file by its date (no restart for a refresh).

New timetable (the GTFS on disk is valid until 10/12/2026; IDFM publishes a new file several times a week):

    cd data/raw/gtfs && curl -sS -o IDFM-gtfs.zip https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip && unzip -o -q IDFM-gtfs.zip -d x
    # then set [journeys] service_date in app/config.toml to a Tuesday inside the new calendar.txt, and:
    cd ../../../app && uv run python -m appart transit-build     # 30 s: timetable.npz, profiles.npz
    uv run python -m appart journeys                              # 1 min: every listing recomputed (the cache is keyed by timetable)
    cd ../data/build && .venv/bin/python -I build_bus_lines.py    # 3 s: bus_lines.geojson

The download is a public bulk file fetched without any parameter; listings and the workplace never leave the machine
(walking times come from the local Valhalla graph, `routing/access.py`).
