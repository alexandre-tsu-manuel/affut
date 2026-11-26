# Offline driving and cycling times to a destination

Car and bicycle routing for the rental search, fully local: Valhalla (via the `pyvalhalla` wheel) on an
OpenStreetMap extract of the region. No server, no background process: the graph is opened in-process for each
call. No coordinate ever leaves the machine; the only network use is the bulk extract download.

The destination is always given by the caller (`--dest LAT,LON`); nothing here reads a workplace file.

## What is here

| Path | Content |
|---|---|
| `.venv/` | Python venv with `pyvalhalla` (bundles the Valhalla binaries), a few hundred MB |
| `<routing-dir>/osm/<extract>.osm.pbf` | OpenStreetMap extract of the region ([osm] extract_url) |
| `<routing-dir>/valhalla/tiles/` | routing graph built from the extract |
| `drive.py` | module + CLI: times from points to one destination |
| `access.py` | walking and cycling times from points to nearby stops (used by the transit journeys) |
| `rush.toml` | published rush-hour model: generic per-road-class factors (see below) |
| `build_graph.py` | build / update of the graph |
| `isochrones.py` | travel-time zones around the destination (`iso_drive.geojson`, `iso_walk.geojson`) |

`<routing-dir>` is the deploy's `routing_dir` (env `AFFUT_ROUTING_DIR`, or `--routing-dir`); default `data/` here.
Normally all of this runs through `python -m appart region build` (steps `osm`, `graph`, `scope`).

## Install

    cd routing
    uv venv --python 3.14 .venv
    uv pip install --python .venv/bin/python pyvalhalla
    .venv/bin/python build_graph.py --region ../regions/<id>/region.toml --download

No root, no docker. Admin and timezone databases are not built (not needed for routing without time-dependent
data).

## Update the map

    .venv/bin/python build_graph.py --region REGION --download

Downloads a fresh extract (checked against `<url>.md5` when the server publishes one), builds into `tiles.new`,
then swaps. Without `--download` it rebuilds from the extract on disk. `--url` overrides the region's extract
(http(s), `file://` or a local path). Log: `<routing-dir>/valhalla/build.log`.

## Use

    .venv/bin/python drive.py --dest LAT,LON --lat LAT --lon LON
    .venv/bin/python drive.py --dest LAT,LON --json-in points.json --json-out times.json
    .venv/bin/python drive.py --dest LAT,LON --costing bicycle --json-in points.json --json-out times.json
    .venv/bin/python drive.py --dest LAT,LON --sanity --data-dir ../app/data   # communes nearest the destination
    .venv/bin/python drive.py --dest LAT,LON --bench 500
    .venv/bin/python drive.py --dest LAT,LON --rush COPY.toml --calibrate [--dry-run]

Options: `--costing auto|bicycle` (default auto), `--rush FILE` (default `rush.toml` here), `--routing-dir DIR`.

`--json-in` accepts `[[lat, lon], ...]`, `[{"lat":..,"lon":..,"id":..}, ...]` or `{"points": [...]}`; `id`,
`name`, `url` are copied to the output rows.

From the app:

- same interpreter (`pyvalhalla` installed in the app venv): `sys.path.insert(0, "routing")`, then
  `from drive import drive_to_work`; `rows = drive_to_work([(lat, lon), ...], dest={"lat": .., "lon": ..})`.
  Calls with 40 points or more start short-lived worker processes, so the calling script needs the usual
  `if __name__ == "__main__":` guard.
- other interpreter: write the points to a JSON file and run
  `routing/.venv/bin/python routing/drive.py --dest LAT,LON --json-in in.json --json-out out.json`.

Each row: `free_flow_min`, `distance_km`, `rush_hour_min`, `rush_multiplier`, `method`, `class_min` (free-flow
minutes per road class, road_class mode only), `snap_m`, `straight_km`, and for the return trip
`back_free_flow_min`, `back_distance_km`, `back_rush_hour_min`.

`method`:
- `valhalla+road_class`: routed by car, rush estimate from per-road-class factors;
- `valhalla+flat`: routed by car, flat multiplier (mode = "flat", or class split unavailable);
- `valhalla+bicycle`: routed by bicycle; `rush_hour_min` is the free-flow time, the return trip is not computed
  (`back_*` null);
- `haversine_fallback`: point not routable (outside the extract, no road nearby): straight line x 1.4 at 30 km/h
  (car) or 15 km/h (bicycle). Treat as unknown.

Check `snap_m`: a large value means the listing coordinates are far from any road.

Speed (measured, 32 cores): 500 points in about 6 s with road classes and return trip, 3.6 s flat with return
trip, 2 s flat one way. One point: under 1 s.

## Travel-time zones (isochrones)

    .venv/bin/python isochrones.py --dest LAT,LON [--costing bicycle] [--minutes 40]
    .venv/bin/python isochrones.py --walk --stations ../app/data/stations.json --walk-lines "Line A,Line B"

- `<routing-dir>/iso_drive.geojson`: zones from which the destination is reached within 10 / 15 / 20 / 30 / 45
  rush-hour minutes (plus `--minutes`), direction origin -> destination (Valhalla reverse isochrone). By car each
  rush target is converted to a free-flow budget with the flat model of the rush file:
  `free_flow_min = (rush_min - fixed_overhead_min) / default_multiplier`; by bicycle the budget is the free-flow
  time. Properties: `rush_min`, `free_flow_min`, `multiplier`, `direction`, `costing`, `area_km2`. The search
  zone (`communes_scope.json`) is cut from the zone of the household's minutes. **Re-run after changing the rush
  file.** With a road_class rush model the zones still use the flat multiplier, so a listing near a zone edge can
  fall on the other side.
- `<routing-dir>/iso_walk.geojson`: 5 / 10 / 15 min walking zones (walking to the station, pedestrian costing
  5.1 km/h) around the stations of `stations.json` served by the given lines, outside the core of the network.
  Properties: `station_id`, `station`, `lines`, `walk_min`.

Both: WGS84, one Polygon per feature, outer ring only (largest polygon of the contour), Douglas-Peucker
simplification done by Valhalla (50 m driving, 15 m walking), coordinates rounded to 5 decimals, features ordered
largest first.

## Rush-hour model

OpenStreetMap has no traffic. By car, `rush_hour_min` is free-flow time multiplied by the factors of the rush
file; **all factors are assumptions** until real trips are entered. The published `rush.toml` uses
per-road-class factors (mode "road_class", 2.0 motorway to 1.5 residential); mode "flat" applies one multiplier
(1.7) to every trip. Formulas and reasoning are in the comments of `rush.toml`.

A calibrated model is local to your area: keep it outside the repository and point the app to it with
`[advanced.routing] rush_file` in `affut.toml` (or a region's `[routing] rush_file`). Absent, the published
`rush.toml` is used.

Valhalla free-flow is optimistic on local streets (legal speeds, no queueing at signals), so the free-flow figure
is a lower bound, not an off-peak estimate.

Calibration: copy `rush.toml`, add measured trips at the end of the copy

    [[calibration.trips]]
    lat = 0.0
    lon = 0.0
    minutes = 24
    direction = "to_work"   # or "from_work"

then `python drive.py --dest LAT,LON --rush COPY.toml --calibrate`. It refits `default_multiplier` (all trips,
ratio to free-flow) and `calibration_scale` (to_work trips, ratio to the road-class model) as geometric means of
measured / predicted, and rewrites those two lines of the copy. The per-class factors are not refitted (too few
trips to separate them).

## Limits

- Commune centroids are geometric: a commune with a large forest can have its centroid away from the town.
- The return trip uses the flat multiplier only; by bicycle it is not computed.
- No time-of-day, no roadworks, no bridge closures.
