// Map view (MapLibre GL, OpenFreeMap tiles): travel-time zones, stations, listings; linked with the list.
// Driving zones are contour lines labelled on the line, with a faint fill that lights up under the pointer;
// walking zones are soft halos around the stations.
import { h, isNum } from './util.js';
import { api, fullOf, S } from './store.js';
import { journeyFeatures, shownJourney } from './journey.js';
import { bandOf, BANDS } from './ui.js';
import { cluster, bubbleRadius, worldSize } from './cluster.js';
import { region, kind as householdKind, finance } from './household.js';
import { mapBubble, euros } from './deal.js';
import { destLabelFor } from './journeyview.js';
import { MODES, EMPHASIS, setEmphasis, modeOf, shortOf, lineList, byMode, lineIds, namesOfOptions, visibleIds, stationPoints, stationBadges, lineFilter, widthExpr, opacityExpr, offsetExpr } from './raillines.js';

const LIB = 'https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/';
const STYLES = { light: 'https://tiles.openfreemap.org/styles/positron', dark: 'https://tiles.openfreemap.org/styles/dark' };
const WALK_ALPHA = 0.1;
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const dark = () => window.matchMedia('(prefers-color-scheme: dark)').matches;
const FONT = ['Noto Sans Bold'], FONT_R = ['Noto Sans Regular'];
const fc = features => ({ type: 'FeatureCollection', features });
// The household's words on the map: its destinations by their label, the lines its region puts forward.
const regionMap = () => { const r = region(); return (r && r.map) || {}; };
const towards = (mode, fallback) => { const l = destLabelFor(mode, S.settings); return l ? `vers ${l}` : fallback; };
const emphasisText = sep => EMPHASIS.join(sep);
const parisOpts = g => ((g.result.subs.paris || {}).options || []);

function loadLib() {
  if (window.maplibregl) return Promise.resolve();
  return new Promise((ok, ko) => {
    document.head.append(h('link', { rel: 'stylesheet', href: LIB + 'maplibre-gl.min.css' }));
    const sc = h('script', { src: LIB + 'maplibre-gl.min.js' });
    sc.onload = ok; sc.onerror = () => ko(new Error('bibliothèque de carte injoignable'));
    document.head.append(sc);
  });
}
// Library + reference data + zones, fetched once and shared by the big map and the mini-maps.
let assetsPromise = null;
function assets() {
  assetsPromise ||= Promise.all([loadLib(), api('api/reference'), api('api/geo/drive').catch(() => ({})), api('api/geo/walk').catch(() => ({})), api('api/geo/lines').catch(() => ({}))])
    .then(([, ref, zd, zw, zl]) => {
      setEmphasis(regionMap().emphasis_lines);
      const out = { ref, drive: null, driveLines: null, walk: null, driveSteps: [], walkSteps: [], lines: null, lineList: [] };
      if (zl.available) { out.lineList = lineList(zl.geojson); if (out.lineList.length) out.lines = zl.geojson; }
      // no line file (older server, file missing): the lines the region puts forward, on the grey tracks of the base map
      if (!out.lines) out.lineList = EMPHASIS.map((name, i) => ({ id: name, name, short: shortOf(name), mode: modeOf(name), color: css(['--rer-a', '--line-j'][i] || '--none') || '#888888', text: '#ffffff' }));
      out.stationById = new Map(ref.stations.map(s => [s.id, s]));
      if (zd.available) {
        // nested isochrones -> bands (each zone minus the next smaller one) for the fill, outer rings for the contours
        const fs = zd.geojson.features.filter(f => f.geometry && f.geometry.type === 'Polygon').sort((a, b) => a.properties.rush_min - b.properties.rush_min);
        const props = (f, i) => ({ step: Math.min(5, i + 1), rush_min: f.properties.rush_min, from: i ? fs[i - 1].properties.rush_min : 0 });
        out.drive = fc(fs.map((f, i) => ({ type: 'Feature', id: i + 1, properties: props(f, i), geometry: { type: 'Polygon', coordinates: i ? [...f.geometry.coordinates, fs[i - 1].geometry.coordinates[0]] : f.geometry.coordinates } })));
        out.driveLines = fc(fs.map((f, i) => ({ type: 'Feature', properties: props(f, i), geometry: { type: 'LineString', coordinates: f.geometry.coordinates[0] } })));
        out.driveSteps = fs.map(f => f.properties.rush_min);
      }
      if (zw.available) {
        zw.geojson.features.sort((a, b) => b.properties.walk_min - a.properties.walk_min);
        out.walk = zw.geojson;
        out.walkSteps = [...new Set(zw.geojson.features.map(f => f.properties.walk_min))].sort((a, b) => a - b);
      }
      return out;
    });
  return assetsPromise;
}
function circlePolygon(lon, lat, radiusM, n = 48) {
  const ring = [], dLat = radiusM / 111320, dLon = radiusM / (111320 * Math.cos(lat * Math.PI / 180));
  for (let i = 0; i <= n; i++) { const a = 2 * Math.PI * i / n; ring.push([lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)]); }
  return { type: 'Polygon', coordinates: [ring] };
}

// Which rail lines are drawn: the reader's choice (legend), kept from one visit to the next on this device.
const HIDDEN_KEY = 'appart.map.lines.hidden';
let hiddenLines = null;
function hidden(A) {
  if (hiddenLines) return hiddenLines;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(HIDDEN_KEY)); } catch { /* private window... */ }
  hiddenLines = new Set(Array.isArray(saved) ? saved.filter(id => A.lineList.some(l => l.id === id)) : []);
  return hiddenLines;
}
function saveHidden() { try { localStorage.setItem(HIDDEN_KEY, JSON.stringify([...hiddenLines])); } catch { /* ignore */ } }
// Applies the choice of lines and the highlight to a map. `highlight`: ids of the lines of the selected flat's journeys
// (they are drawn thicker, even when hidden in the legend, and the others fade); null: the region's lines stand out.
function styleLines(map, A, highlight) {
  const sel = highlight && highlight.length ? highlight : null, hl = sel || lineIds(EMPHASIS, A.lineList);
  const vis = visibleIds(A.lineList, hidden(A), sel || []);
  if (map.getLayer('lines-line')) {
    for (const id of ['lines-case', 'lines-line']) map.setFilter(id, lineFilter(vis));
    map.setPaintProperty('lines-case', 'line-width', widthExpr(hl, 2));
    map.setPaintProperty('lines-line', 'line-width', widthExpr(hl, 0));
    map.setPaintProperty('lines-line', 'line-opacity', opacityExpr(hl, !!sel));
    map.setPaintProperty('lines-case', 'line-opacity', opacityExpr(hl, !!sel, dark() ? 0.5 : 0.9));
  }
  if (map.getSource('stations')) map.getSource('stations').setData(fc(stationPoints(A.ref.stations, A.lineList, vis, A.used)));
}
// A line's pictogram: its short name on its official colour (the colours come from the data, checked in raillines.js).
function lineBadge(l) {
  const b = h('span', { class: `lnb ${l.mode}`, text: l.short });
  b.style.setProperty('--lc', l.color); b.style.setProperty('--lt', l.text);
  return b;
}

// Zone, rail and station layers, shared by both kinds of map. Idempotent (called again after a style change).
function addBaseLayers(map, A, { labels = true, highlight = null } = {}) {
  const ink = css('--ink'), surface = css('--surface'), outline = css('--zone-outline'), walk = css('--zone-walk');
  const zoneColor = ['match', ['get', 'step'], 1, css('--zone-1'), 2, css('--zone-2'), 3, css('--zone-3'), 4, css('--zone-4'), css('--zone-5')];
  const firstSymbol = (map.getStyle().layers.find(l => l.type === 'symbol') || {}).id;
  const src = (id, data, extra) => { if (!map.getSource(id)) map.addSource(id, { type: 'geojson', data, ...extra }); };
  const add = (layer, before) => { if (!map.getLayer(layer.id)) map.addLayer(layer, before); };
  const halo = { 'text-halo-color': surface, 'text-halo-width': 2 };
  if (A.walk) {
    src('walk', A.walk);
    add({ id: 'walk-fill', type: 'fill', source: 'walk', paint: { 'fill-color': walk, 'fill-opacity': WALK_ALPHA, 'fill-antialias': false } }, firstSymbol);
  }
  if (A.drive) {
    src('drive', A.drive); src('drive-lines', A.driveLines);
    add({ id: 'drive-fill', type: 'fill', source: 'drive', paint: { 'fill-color': zoneColor, 'fill-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], 0.22, 0.05] } }, firstSymbol);
    add({ id: 'drive-case', type: 'line', source: 'drive-lines', layout: { 'line-join': 'round' }, paint: { 'line-color': outline, 'line-width': 4.6, 'line-opacity': 0.85 } }, firstSymbol);
    add({ id: 'drive-line', type: 'line', source: 'drive-lines', layout: { 'line-join': 'round' }, paint: { 'line-color': zoneColor, 'line-width': 2.6 } }, firstSymbol);
  }
  if (map.getSource('openmaptiles')) add({ id: 'rail', type: 'line', source: 'openmaptiles', 'source-layer': 'transportation', filter: ['==', ['get', 'class'], 'rail'], paint: { 'line-color': css('--ink-2'), 'line-opacity': A.lines ? 0.35 : 0.7, 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 0.8, 14, 2] } }, firstSymbol);
  // every rail line in its official colour, on a casing of the page's surface colour so that it reads on both themes
  if (A.lines) {
    src('lines', A.lines);
    const round = { 'line-join': 'round', 'line-cap': 'round' };
    add({ id: 'lines-case', type: 'line', source: 'lines', layout: round, paint: { 'line-color': dark() ? '#ffffff' : surface, 'line-offset': offsetExpr() } }, firstSymbol);
    add({ id: 'lines-line', type: 'line', source: 'lines', layout: round, paint: { 'line-color': ['get', 'color'], 'line-offset': offsetExpr() } }, firstSymbol);
  }
  src('stations', fc([]));
  const big = ['get', 'big'], zoomR = (a, b) => ['interpolate', ['linear'], ['zoom'], 9, a, 13, b];
  add({ id: 'stations-small', type: 'circle', source: 'stations', filter: ['all', ['!', big], ['any', ['get', 'heavy'], ['>=', ['zoom'], 11.5]]], minzoom: 9.5, paint: { 'circle-radius': zoomR(['case', ['get', 'heavy'], 2.2, 1.4], ['case', ['get', 'heavy'], 5.5, 4]), 'circle-color': surface, 'circle-stroke-color': ['get', 'color'], 'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 9, 1, 13, 2] } });
  add({ id: 'stations', type: 'circle', source: 'stations', filter: big, paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 2.5, 10.5, 5.5, 13, 9], 'circle-color': ['get', 'color'], 'circle-stroke-color': surface, 'circle-stroke-width': 2 } });
  add({ id: 'stations-letter', type: 'symbol', source: 'stations', filter: big, minzoom: 10.5, layout: { 'text-field': ['get', 'letter'], 'text-font': FONT, 'text-size': ['case', ['>', ['length', ['get', 'letter']], 1], 8, 10], 'text-allow-overlap': true }, paint: { 'text-color': ['get', 'text'] } });
  if (labels) {
    add({ id: 'stations-name', type: 'symbol', source: 'stations', filter: big, minzoom: 11.5, layout: { 'text-field': ['get', 'name'], 'text-font': FONT_R, 'text-size': 11, 'text-offset': [0, 1.3], 'text-anchor': 'top', 'text-optional': true }, paint: { 'text-color': ink, ...halo } });
    add({ id: 'stations-small-name', type: 'symbol', source: 'stations', filter: ['!', big], minzoom: 13, layout: { 'text-field': ['get', 'name'], 'text-font': FONT_R, 'text-size': 10.5, 'text-offset': [0, 0.9], 'text-anchor': 'top', 'text-optional': true }, paint: { 'text-color': css('--ink-2'), ...halo } });
  }
  styleLines(map, A, highlight);
  if (A.drive) add({ id: 'drive-label', type: 'symbol', source: 'drive-lines', layout: { 'symbol-placement': 'line', 'symbol-spacing': labels ? 300 : 160, 'text-field': ['concat', ['to-string', ['get', 'rush_min']], ' min'], 'text-font': FONT, 'text-size': 13, 'text-keep-upright': true, 'text-padding': 4 }, paint: { 'text-color': ink, 'text-halo-color': surface, 'text-halo-width': 2.4 } });
}
const styleUrl = () => (dark() ? STYLES.dark : STYLES.light);

// Plain sentence for the zones under a point.
function describeZones(map, point) {
  const out = { text: [], step: null };
  if (map.getLayer('walk-fill')) {
    const w = map.queryRenderedFeatures(point, { layers: ['walk-fill'] }).sort((a, b) => a.properties.walk_min - b.properties.walk_min)[0];
    if (w) out.text.push(`Moins de ${w.properties.walk_min} min à pied de la gare ${w.properties.station}`);
  }
  if (map.getLayer('drive-fill')) {
    const d = map.queryRenderedFeatures(point, { layers: ['drive-fill'] })[0];
    if (d) { out.step = d.id; out.text.push(`${d.properties.from ? `Entre ${d.properties.from} et ${d.properties.rush_min}` : `Moins de ${d.properties.rush_min}`} min en voiture ${towards('drive', 'de la destination')} en heure de pointe, estimé`); }
  }
  return out;
}

export function createMap(ctx) {
  const box = document.getElementById('map'), note = document.getElementById('map-note'), layersBox = document.getElementById('map-layers'), zoneBox = document.getElementById('map-zone');
  let map = null, ready = false, A = null, groups = [], hovered = null, selected = null, fitted = false, zoneStep = null, selLines = null;
  // bubbles: flats too close on the screen (or at the very same place) are one bubble with their count (cluster.js)
  let bubbles = [], byId = new Map(), ofKey = new Map(), byKey = new Map(), zoomDone = null;
  const tip = h('div', { class: 'map-tip', role: 'tooltip', hidden: true }), stTip = h('div', { class: 'st-tip', role: 'status', hidden: true }), keysBox = h('div', { class: 'map-bubbles', role: 'group', 'aria-label': 'Points de la carte : flèches pour passer de l\'un à l\'autre, Entrée pour ouvrir' });
  box.parentElement.append(keysBox, tip, stTip);
  const visibleLayers = { drive: true, walk: true, stations: true, listings: true, shops: true, journey: true, busnear: false }, shopMarkers = [];
  let journeyFC = fc([]), busFC = fc([]), journeyKey = null;          // journey of the selected flat to the transit destination, bus lines near it
  const LAYER_IDS = { drive: ['drive-fill', 'drive-case', 'drive-line', 'drive-label'], walk: ['walk-fill'], stations: ['rail', 'lines-case', 'lines-line', 'stations-small', 'stations', 'stations-letter', 'stations-name', 'stations-small-name'], listings: ['blur-fill', 'blur-line', 'approx-ring', 'listings', 'listings-num'],
    journey: ['journey-case', 'journey-ride', 'journey-walk', 'journey-stop'], busnear: ['busnear-line', 'busnear-label'] };
  const fail = msg => { note.textContent = msg; note.hidden = false; };

  const isApprox = l => l.loc_basis === 'commune_centroid' || l.loc_basis === 'city_level';
  const off = g => g.result.cut || g.status === 'removed';
  // Group the flats for the current zoom. The grouping does not depend on the pan: only a zoom or new data redo it.
  function recluster() {
    const pts = [];
    byKey = new Map();
    for (const g of groups) { const l = g.l; if (!isNum(l.lat) || !isNum(l.lon)) continue; byKey.set(g.key, g); pts.push({ key: g.key, lon: l.lon, lat: l.lat, score: off(g) ? g.result.score - 1000 : g.result.score, approx: isApprox(l) }); }
    zoomDone = map.getZoom();
    bubbles = cluster(pts, zoomDone);
    byId = new Map(bubbles.map(b => [b.id, b])); ofKey = new Map();
    for (const b of bubbles) for (const k of b.keys) ofKey.set(k, b.id);
  }
  function listingData() {
    const pts = [], blur = [], rings = [];
    const textOn = dark() ? [0, '#ffffff', '#0f0f28', '#0f0f28', '#0f0f28', '#0f0f28'] : [0, '#0f0f28', '#ffffff', '#ffffff', '#ffffff', '#ffffff'];
    for (const b of bubbles) {
      const g = byKey.get(b.bestKey), l = g.l, cut = off(g), band = bandOf(g.result.score), r = bubbleRadius(b.count);
      const color = cut ? css('--line-strong') : css(`--sc${band}`);
      pts.push({ type: 'Feature', id: b.id, geometry: { type: 'Point', coordinates: [b.lon, b.lat] },
        properties: { key: b.id, label: b.single ? String(Math.round(g.result.score)) : String(b.count), size: b.single ? 11 : 12.5, color, tc: cut ? '#ffffff' : textOn[band], approx: b.single && b.approx, r, rank: g.result.score + (b.single ? 0 : 200),
          sel: !b.single && !!selected && b.keys.includes(selected), gold: !cut && band === 5 } });
      if (b.single && isNum(l.loc_precision_m) && l.loc_precision_m > 0) blur.push({ type: 'Feature', geometry: circlePolygon(l.lon, l.lat, l.loc_precision_m), properties: { color } });
      // flats placed at the centre of their commune: a dashed ring says the place is not an address
      if (b.approx) rings.push({ type: 'Feature', properties: {}, geometry: circlePolygon(b.lon, b.lat, (r + 5) * 40075016.686 * Math.cos(b.lat * Math.PI / 180) / worldSize(zoomDone)) });
    }
    return { pts: fc(pts), blur: fc(blur), rings: fc(rings) };
  }
  // What a bubble says: "12 appartements ici, de 1 100 à 1 900 € par mois" / the flat itself.
  function describe(b) {
    if (householdKind() === 'buy') return describeSale(b);
    const gs = b.keys.map(k => byKey.get(k)), costs = gs.map(g => g.l.total_cost_month ?? g.l.rent).filter(isNum), eur = v => `${Math.round(v).toLocaleString('fr-FR')} €`;
    const price = !costs.length ? 'coût inconnu' : Math.min(...costs) === Math.max(...costs) ? eur(costs[0]) : `de ${eur(Math.min(...costs))} à ${eur(Math.max(...costs))}`;
    if (b.single) return `Score ${Math.round(gs[0].result.score)}, ${price} par mois, ${gs[0].l.city || 'ville inconnue'}${b.approx ? ', position approximative' : ''}`;
    return `${b.count} appartements ${b.colocated ? 'au même endroit' : 'proches'}, ${price} par mois${b.approx ? ', position approximative (centre de la commune)' : ''}`;
  }
  // Lot H, buy: "12 appartements proches, de 300 000 € à 420 000 €" / "Score 72, 349 000 €, ≈ 1 920 € par mois, Ville".
  function describeSale(b) {
    const gs = b.keys.map(k => byKey.get(k)), hh = { finance: finance() }, mb = gs.map(g => mapBubble(g.l, null, hh)).filter(x => x.kind === 'buy');
    const prices = mb.map(x => x.value).filter(isNum), lo = Math.min(...prices), hi = Math.max(...prices);
    const price = !prices.length ? 'prix inconnu' : lo === hi ? euros(lo) : `de ${euros(lo)} à ${euros(hi)}`;
    if (b.single) { const one = mb[0]; return `Score ${Math.round(gs[0].result.score)}, ${one ? [one.text, one.monthly].filter(Boolean).join(', ') : 'prix inconnu'}, ${gs[0].l.city || 'ville inconnue'}${b.approx ? ', position approximative' : ''}`; }
    return `${b.count} appartements ${b.colocated ? 'au même endroit' : 'proches'}, ${price}${b.approx ? ', position approximative (centre de la commune)' : ''}`;
  }
  const screenOf = b => { const p = map.project([b.lon, b.lat]); return { x: p.x, y: p.y, r: bubbleRadius(b.count) }; };
  function showTip(b) {
    if (!b) { tip.hidden = true; return; }
    const p = screenOf(b);
    tip.textContent = describe(b); tip.hidden = false;
    const w = tip.offsetWidth, W = box.clientWidth;
    tip.style.left = `${Math.max(6, Math.min(W - w - 6, p.x - w / 2))}px`;
    tip.style.top = `${p.y - p.r - tip.offsetHeight - 8 < 6 ? p.y + p.r + 8 : p.y - p.r - tip.offsetHeight - 8}px`;
  }
  // Keyboard way to the bubbles: one focusable (invisible) button per bubble on the screen, reused from move to move;
  // one of them is in the tab order, the arrows go to the others, Enter opens. The mouse goes through them.
  function activate(b, viaKeyboard) {
    if (b.single) { ctx.onSelect(b.keys[0]); return; }
    const p = screenOf(b);
    showTip(null);
    ctx.onCluster({ id: b.id, keys: b.keys, x: p.x, y: p.y, r: p.r, colocated: b.colocated, approx: b.approx, canZoom: !b.colocated && map.getZoom() < map.getMaxZoom() - 0.5, viaKeyboard,
      zoom: () => { const cs = b.keys.map(k => byKey.get(k).l); map.fitBounds(cs.reduce((bb, l) => bb.extend([l.lon, l.lat]), new window.maplibregl.LngLatBounds([cs[0].lon, cs[0].lat], [cs[0].lon, cs[0].lat])), { padding: 90, maxZoom: 17, duration: 500 }); } });
  }
  function layoutKeys() {
    if (!ready) return;
    const W = box.clientWidth, H = box.clientHeight;
    const vis = bubbles.map(b => ({ b, p: screenOf(b) })).filter(o => o.p.x > 0 && o.p.y > 0 && o.p.x < W && o.p.y < H).sort((a, c) => a.p.y - c.p.y || a.p.x - c.p.x).slice(0, 200);
    const had = document.activeElement && document.activeElement.parentElement === keysBox ? document.activeElement.dataset.id : null;
    while (keysBox.children.length > vis.length) keysBox.lastChild.remove();
    while (keysBox.children.length < vis.length) {
      const btn = h('button', { type: 'button', class: 'map-key' });
      btn.addEventListener('focus', () => { const b = byId.get(btn.dataset.id); if (b) { self.hoverId(b.id); showTip(b); } });
      btn.addEventListener('blur', () => { self.hoverId(null); showTip(null); });
      btn.addEventListener('click', () => { const b = byId.get(btn.dataset.id); if (b) activate(b, true); });
      btn.addEventListener('keydown', e => {
        const all = [...keysBox.children], i = all.indexOf(btn), to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[e.key];
        if (to === undefined || !all[to]) return;
        e.preventDefault(); for (const o of all) o.tabIndex = -1; all[to].tabIndex = 0; all[to].focus();
      });
      keysBox.append(btn);
    }
    vis.forEach((o, i) => { const btn = keysBox.children[i], d = Math.max(o.p.r * 2, 32);
      btn.dataset.id = o.b.id; btn.tabIndex = (had ? o.b.id === had : i === 0) ? 0 : -1; btn.setAttribute('aria-label', `${describe(o.b)}. ${o.b.single ? 'Entrée : aperçu.' : 'Entrée : lister ces appartements.'}`);
      btn.style.cssText = `left:${o.p.x - d / 2}px;top:${o.p.y - d / 2}px;width:${d}px;height:${d}px`; });
    if (had && ![...keysBox.children].some(c => c.tabIndex === 0) && keysBox.firstChild) keysBox.firstChild.tabIndex = 0;
  }
  function redraw() {
    if (!ready || !map.getSource('listings')) return;
    recluster();
    const d = listingData();
    map.getSource('listings').setData(d.pts); map.getSource('blur').setData(d.blur); map.getSource('approx').setData(d.rings);
    hovered = null; showTip(null);
    if (selected && byId.has(selected)) map.setFeatureState({ source: 'listings', id: selected }, { selected: true });
    layoutKeys();
  }
  function addLayers() {
    const ink = css('--ink'), surface = css('--surface');
    addBaseLayers(map, A, { highlight: selLines });
    recluster();
    const d = listingData();
    if (!map.getSource('blur')) map.addSource('blur', { type: 'geojson', data: d.blur });
    if (!map.getSource('approx')) map.addSource('approx', { type: 'geojson', data: d.rings });
    if (!map.getSource('listings')) map.addSource('listings', { type: 'geojson', data: d.pts, promoteId: 'key' });
    const add = layer => { if (!map.getLayer(layer.id)) map.addLayer(layer); };
    // under the bubbles: bus lines near the selected flat (thin, their own colour), then its journey to the destination
    if (!map.getSource('busnear')) map.addSource('busnear', { type: 'geojson', data: busFC });
    if (!map.getSource('journey')) map.addSource('journey', { type: 'geojson', data: journeyFC });
    const round = { 'line-join': 'round', 'line-cap': 'round' }, kind = ks => ['in', ['get', 'kind'], ['literal', ks]];
    add({ id: 'busnear-line', type: 'line', source: 'busnear', layout: round, paint: { 'line-color': ['get', 'color'], 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1.5, 15, 3.5], 'line-opacity': 0.85 } });
    add({ id: 'busnear-label', type: 'symbol', source: 'busnear', minzoom: 12, layout: { 'symbol-placement': 'line', 'symbol-spacing': 260, 'text-field': ['get', 'short'], 'text-font': FONT, 'text-size': 11, 'text-keep-upright': true }, paint: { 'text-color': ink, 'text-halo-color': surface, 'text-halo-width': 2 } });
    add({ id: 'journey-case', type: 'line', source: 'journey', filter: kind(['bus', 'rail']), layout: round, paint: { 'line-color': ink, 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 5, 15, 10] } });
    add({ id: 'journey-ride', type: 'line', source: 'journey', filter: kind(['bus', 'rail']), layout: round, paint: { 'line-color': ['get', 'color'], 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 3, 15, 7] } });
    add({ id: 'journey-walk', type: 'line', source: 'journey', filter: kind(['walk', 'bike']), paint: { 'line-color': ink, 'line-width': 3, 'line-dasharray': [0.6, 1.6] } });
    add({ id: 'journey-stop', type: 'circle', source: 'journey', filter: kind(['stop']), paint: { 'circle-radius': 4.5, 'circle-color': surface, 'circle-stroke-color': ink, 'circle-stroke-width': 2 } });
    add({ id: 'blur-fill', type: 'fill', source: 'blur', paint: { 'fill-color': ['get', 'color'], 'fill-opacity': 0.12 } });
    add({ id: 'blur-line', type: 'line', source: 'blur', paint: { 'line-color': ['get', 'color'], 'line-width': 1.2, 'line-dasharray': [2, 2] } });
    const st = name => ['boolean', ['feature-state', name], false];
    add({ id: 'approx-ring', type: 'line', source: 'approx', paint: { 'line-color': ink, 'line-width': 1.6, 'line-dasharray': [1.5, 1.5], 'line-opacity': 0.8 } });
    // the drive destination: drawn under the bubbles (a page marker would sit above them and hide a flat)
    const w = A.ref.workplace;
    if (w && isNum(w.lat) && isNum(w.lon) && !map.getSource('workplace')) map.addSource('workplace', { type: 'geojson', data: { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: [w.lon, w.lat] }, properties: { label: destLabelFor('drive', S.settings) || 'Destination' } }] } });
    if (map.getSource('workplace')) {
      add({ id: 'workplace-dot', type: 'circle', source: 'workplace', paint: { 'circle-radius': 6, 'circle-color': ink, 'circle-stroke-color': surface, 'circle-stroke-width': 2.5 } });
      add({ id: 'workplace-label', type: 'symbol', source: 'workplace', layout: { 'text-field': ['get', 'label'], 'text-font': FONT, 'text-size': 13, 'text-anchor': 'top', 'text-offset': [0, 0.7], 'text-allow-overlap': true, 'text-ignore-placement': true }, paint: { 'text-color': ink, 'text-halo-color': surface, 'text-halo-width': 2.5 } });
    }
    const on = ['any', st('selected'), ['get', 'sel']];
    add({ id: 'listings', type: 'circle', source: 'listings', layout: { 'circle-sort-key': ['get', 'rank'] }, paint: {
      'circle-radius': ['+', ['get', 'r'], ['case', on, 5, st('hover'), 3, 0]], 'circle-color': ['get', 'color'], 'circle-opacity': ['case', ['get', 'approx'], 0.75, 1],
      'circle-stroke-color': ['case', ['any', on, st('hover')], ink, ['get', 'gold'], css('--gold-2'), surface], 'circle-stroke-width': ['case', ['any', on, st('hover'), ['get', 'gold']], 3, 2] } });
    add({ id: 'listings-num', type: 'symbol', source: 'listings', layout: { 'text-field': ['get', 'label'], 'text-font': FONT, 'text-size': ['get', 'size'], 'text-allow-overlap': true, 'text-ignore-placement': true, 'symbol-sort-key': ['get', 'rank'] }, paint: { 'text-color': ['get', 'tc'] } });
    applyVisibility();
    if (selected && byId.has(selected)) map.setFeatureState({ source: 'listings', id: selected }, { selected: true });
    layoutKeys();
  }
  function applyVisibility() {
    for (const [k, ids] of Object.entries(LAYER_IDS)) for (const id of ids) if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', visibleLayers[k] ? 'visible' : 'none');
  }
  function buildLegend() {
    const sw = (color, cls = '') => { const i = h('i', { class: cls }); i.style.background = color; return i; };
    const row = (key, label, legend, missing) => {
      const cb = h('input', { type: 'checkbox', id: `layer-${key}`, checked: visibleLayers[key] && !missing, disabled: !!missing });
      cb.addEventListener('change', () => { visibleLayers[key] = cb.checked; if (ready) applyVisibility(); if (key === 'busnear') drawJourney(); if (key === 'shops' && !cb.checked) { for (const m of shopMarkers) m.remove(); shopMarkers.length = 0; } });
      return h('div', { class: 'layer-row' }, cb, h('div', {}, h('label', { for: `layer-${key}`, text: label }), missing ? h('div', { class: 'missing', text: missing }) : h('div', { class: 'lg' }, legend)));
    };
    layersBox.replaceChildren(h('details', { open: window.innerWidth >= 900 }, h('summary', { text: 'Calques et légende' }),
      row('listings', 'Annonces, couleur et chiffre du score', BANDS.slice().reverse().map(([, t], i) => h('span', {}, sw(`var(--sc${i + 1})`, 'dot'), t)).concat(h('span', { text: 'cercle pointillé : position floutée' }),
h('span', { text: 'contour doré : score de 85 ou plus' }),
                h('span', { text: 'bulle plus grosse avec un nombre : plusieurs appartements proches ou au même endroit, à la couleur du meilleur ; un clic les liste' }),
        h('span', { text: 'anneau pointillé serré : position approximative (centre de la commune), pas une adresse' }))),
      row('drive', `Temps en voiture ${towards('drive', 'vers la destination')} en heure de pointe (estimé)`, A.driveSteps.map((mn, i) => h('span', {}, sw(`var(--zone-${Math.min(5, i + 1)})`, 'zone'), `${mn} min`)).concat(h('span', { text: 'chaque ligne : limite de la durée indiquée' })), A.drive ? null : 'Zones indisponibles : le fichier des temps de trajet est absent.'),
      row('journey', `Trajet ${towards('transit', 'en transports')} de l'appartement sélectionné`, [h('span', { text: 'pointillé : marche (ou vélo)' }), h('span', { text: 'trait épais : bus, tram, train ou métro, à la couleur de la ligne' }), h('span', { text: 'trajet à pied, bus compris, de l\'horaire choisi dans les réglages' })]),
      row('busnear', 'Bus près du logement sélectionné', [h('span', { text: 'lignes de bus ayant un arrêt à moins de 600 m de l\'appartement sélectionné, avec leur numéro' })]),
      row('walk', EMPHASIS.length ? `Marche vers une gare ${emphasisText(' ou ')}` : 'Marche vers une gare', [h('span', {}, sw('var(--zone-walk)', 'halo'), `halo vert : ${A.walkSteps.join(', ')} min, plus dense près de la gare`)], A.walk ? null : 'Zones indisponibles : le fichier des temps de marche est absent.'),
      row('stations', 'Gares, stations et lignes ferrées', A.lines ? linesLegend() : [h('span', { text: 'Tracé des lignes indisponible : seules les voies du fond de carte sont dessinées.' })])));
  }
  // Per-line switches grouped by mode. A pressed pictogram is a drawn line.
  function linesLegend() {
    const hid = hidden(A), chips = new Map(), wrap = h('div', { class: 'lines-lg' });
    const refresh = () => { for (const [id, b] of chips) b.setAttribute('aria-pressed', String(!hid.has(id))); saveHidden(); if (ready) styleLines(map, A, selLines); };
    const setAll = (ls, on) => { for (const l of ls) { if (on) hid.delete(l.id); else hid.add(l.id); } refresh(); };
    wrap.append(h('div', { class: 'lines-all' },
      h('button', { type: 'button', class: 'linkbtn', id: 'lines-show-all', text: 'Tout afficher', onclick: () => setAll(A.lineList, true) }),
      h('button', { type: 'button', class: 'linkbtn', id: 'lines-hide-all', text: 'Tout masquer', onclick: () => setAll(A.lineList, false) })));
    for (const g of byMode(A.lineList)) {
      const row = h('div', { class: 'lines-mode', role: 'group', 'aria-label': g.label, 'data-mode': g.mode },
        h('button', { type: 'button', class: 'linkbtn lines-mode-name', text: g.label, title: `Afficher ou masquer toutes les lignes ${g.label}`, onclick: () => setAll(g.lines, g.lines.every(l => hid.has(l.id))) }));
      for (const l of g.lines) {
        const b = h('button', { type: 'button', class: 'line-chip', 'data-line': l.id, 'aria-pressed': String(!hid.has(l.id)), 'aria-label': l.name, title: l.name, onclick: () => { if (hid.has(l.id)) hid.delete(l.id); else hid.add(l.id); refresh(); } }, lineBadge(l));
        chips.set(l.id, b); row.append(b);
      }
      wrap.append(row);
    }
    wrap.append(h('div', { class: 'lines-note', text: `Trait plus épais : ${EMPHASIS.length ? `${emphasisText(', ')}, ou ` : ''}les lignes des meilleurs trajets ${towards('transit', 'en transports')} de l'appartement sélectionné. Survolez ou touchez une gare pour voir ses lignes.` }));
    return [wrap];
  }
  // Name and lines of the station under the pointer (built from DOM nodes: nothing here is ever parsed as markup).
  function showStation(point) {
    const ids = ['stations', 'stations-small'].filter(id => map.getLayer(id));
    const f = point && ids.length ? map.queryRenderedFeatures([[point.x - 6, point.y - 6], [point.x + 6, point.y + 6]], { layers: ids })[0] : null;
    const s = f && A.stationById.get(f.properties.sid);
    if (!s) { stTip.hidden = true; return false; }
    stTip.replaceChildren(h('strong', { text: s.name }), h('span', { class: 'st-lines' }, stationBadges(s, A.lineList).map(l => { const b = lineBadge(l); b.title = l.name; b.setAttribute('aria-label', l.name); return b; })));
    stTip.hidden = false;
    const p = map.project([s.lon, s.lat]), w = stTip.offsetWidth, W = box.clientWidth;
    stTip.style.left = `${Math.max(6, Math.min(W - w - 6, p.x - w / 2))}px`;
    stTip.style.top = `${p.y - stTip.offsetHeight - 12 < 6 ? p.y + 12 : p.y - stTip.offsetHeight - 12}px`;
    return true;
  }
  // The journey of the selected flat (walk dashed, each ride in its line's colour) and, when asked, the bus lines near it.
  // Both come from the full listing, fetched once per flat; nothing is drawn for a flat without computed journeys.
  function setJourney(j, bus) {
    journeyFC = j; busFC = bus;
    if (ready && map.getSource('journey')) { map.getSource('journey').setData(journeyFC); map.getSource('busnear').setData(busFC); }
  }
  function drawJourney() {
    const key = selected, g = key && groups.find(x => x.key === key);
    journeyKey = key;
    if (!g) { setJourney(fc([]), fc([])); return; }
    fullOf(g).then(full => {
      if (journeyKey !== key) return;
      const J = full.l.paris && full.l.paris.journeys;
      const j = fc(journeyFeatures(shownJourney(J, S.settings.paris.period)));
      const ids = visibleLayers.busnear && J ? (J.bus_near || []).map(b => b.route_id).slice(0, 30) : [];
      if (!ids.length) { setJourney(j, fc([])); return; }
      setJourney(j, busFC);
      api(`api/bus-lines?ids=${encodeURIComponent(ids.join(','))}`).then(r => { if (journeyKey === key) setJourney(j, r.geojson || fc([])); }, () => {});
    }, () => { if (journeyKey === key) setJourney(fc([]), fc([])); });
  }
  function pick(point, r = 16) {
    if (!map.getLayer('listings')) return null;
    const fs = map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]], { layers: ['listings'] });
    let best = null, bd = Infinity;
    for (const f of fs) { const p = map.project(f.geometry.coordinates); const d = (p.x - point.x) ** 2 + (p.y - point.y) ** 2; if (d < bd) { bd = d; best = f; } }
    return best ? best.properties.key : null;
  }
  const setState = (id, st) => { if (ready && id && byId.has(id) && map.getSource('listings')) map.setFeatureState({ source: 'listings', id }, st); };
  function showZone(point) {
    const z = point ? describeZones(map, point) : { text: [], step: null };
    if (z.step !== zoneStep) {
      if (zoneStep != null && map.getSource('drive')) map.setFeatureState({ source: 'drive', id: zoneStep }, { hover: false });
      zoneStep = z.step;
      if (zoneStep != null) map.setFeatureState({ source: 'drive', id: zoneStep }, { hover: true });
    }
    zoneBox.hidden = !z.text.length;
    zoneBox.replaceChildren(...z.text.map(t => h('div', { text: t + '.' })));
  }

  const self = {
    get ready() { return ready; },
    journey: () => ({ kinds: journeyFC.features.map(f => f.properties.kind), bus: busFC.features.map(f => f.properties.short) }),      // for the browser tests
    lines: () => ({ all: A ? A.lineList : [], hidden: A ? [...hidden(A)] : [], highlight: selLines || [] }),      // for the browser tests
    async show(gs) {
      groups = gs;
      if (map) { map.resize(); self.update(gs); return; }
      try {
        A = await assets();
        A.used = new Set(groups.flatMap(g => parisOpts(g).map(o => o.option && o.option.station_id)).filter(Boolean));   // stations of the listings' best options
        buildLegend();
        const w = A.ref.workplace, rm = regionMap(), rc = Array.isArray(rm.center) && rm.center.length === 2 && rm.center.every(isNum) ? rm.center : null;
        const center = rc || (w ? [w.lon, w.lat] : [2.2, 48.94]);
        map = new window.maplibregl.Map({ container: box, style: styleUrl(), center, zoom: isNum(rm.zoom) ? rm.zoom : 11, attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false });
        map.touchZoomRotate.disableRotation();
        map.addControl(new window.maplibregl.NavigationControl({ showCompass: false }), 'top-right');
        map.on('style.load', () => { ready = true; zoneStep = null; addLayers(); if (!fitted) self.fit(); });
        map.on('error', e => { if (!ready && e && e.error) fail(`Le fond de carte ne se charge pas (${e.error.message || 'réseau'}). Vérifiez la connexion puis rechargez.`); });
        map.on('mousemove', e => { if (touch) return; const k = pick(e.point, 8), b = k && byId.get(k); map.getCanvas().style.cursor = k ? 'pointer' : ''; self.hoverId(k); showTip(b && !b.single ? b : null); ctx.onHover(b && b.single ? b.keys[0] : null); const st = !k && showStation(e.point); if (k) showStation(null); if (st) map.getCanvas().style.cursor = 'help'; showZone(k || st ? null : e.point); });
        let touch = false;
        map.on('touchstart', () => { touch = true; });
        map.on('mouseout', () => { self.hoverId(null); showTip(null); showStation(null); ctx.onHover(null); if (!touch) showZone(null); });
        map.on('click', e => { const k = pick(e.point, touch ? 22 : 16), b = k && byId.get(k); if (b) activate(b, false); else ctx.onSelect(null); const st = showStation(b ? null : e.point); showZone(k || st ? null : e.point); });
        // a zoom changes which flats are close on the screen: regroup while zooming (a pan changes nothing)
        let raf = 0;
        map.on('zoom', () => { if (Math.abs(map.getZoom() - zoomDone) < 0.2) return; cancelAnimationFrame(raf); raf = requestAnimationFrame(redraw); });
        map.on('zoomend', () => { if (map.getZoom() !== zoomDone) redraw(); });
        map.on('moveend', layoutKeys); map.on('movestart', () => { showTip(null); showStation(null); });
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { ready = false; map.setStyle(styleUrl()); });
        window.__appartMap = map;                       // for the browser tests
      } catch (e) { fail(`La carte ne peut pas s'afficher : ${e.message}.`); }
    },
    update(gs) { groups = gs; redraw(); },
    fit() {
      const pts = groups.filter(g => isNum(g.l.lat) && isNum(g.l.lon)).map(g => [g.l.lon, g.l.lat]);
      if (A.ref.workplace) pts.push([A.ref.workplace.lon, A.ref.workplace.lat]);
      if (pts.length < 2) return;
      const b = pts.reduce((bb, p) => bb.extend(p), new window.maplibregl.LngLatBounds(pts[0], pts[0]));
      map.fitBounds(b, { padding: 60, maxZoom: 13.5, duration: 0 }); fitted = true;
    },
    hoverId(id) { if (id === hovered) return; setState(hovered, { hover: false }); hovered = id; setState(id, { hover: true }); },
    hover(key) { self.hoverId(key ? ofKey.get(key) || null : null); },             // a flat of the list: its own bubble, or the one it is merged in
    featureOf: key => ofKey.get(key) || null,
    // every bubble on the screen: centre and radius in pixels of the map box (tests, and the anchoring of the panel)
    bubbles: () => bubbles.map(b => ({ ...screenOf(b), id: b.id, count: b.count, keys: b.keys, colocated: b.colocated, approx: b.approx, single: b.single })),
    ms: () => { const t = performance.now(); recluster(); return performance.now() - t; },
    select(key, fly) {
      setState(selected, { selected: false }); selected = key;
      if (ready && map.getSource('listings')) map.getSource('listings').setData(listingData().pts);      // marks the merged bubble holding it
      setState(key, { selected: true });
      const g = key && groups.find(x => x.key === key);
      // the lines of its best journeys to the transit destination stand out, the others fade
      selLines = g && A ? lineIds(namesOfOptions(parisOpts(g)), A.lineList) : null;
      if (ready && A) styleLines(map, A, selLines);
      // nearest supermarket and pharmacy of the selected listing only (when the backend gives their position)
      for (const m of shopMarkers) m.remove(); shopMarkers.length = 0;
      if (g && ready && visibleLayers.shops) {
        const ar = g.l.area || {};
        for (const [s, letter, label] of [[ar.supermarket, 'S', 'Supermarché'], [ar.superette, 's', 'Supérette'], [ar.pharmacy, 'P', 'Pharmacie']]) {
          if (s && isNum(s.lat) && isNum(s.lon)) shopMarkers.push(new window.maplibregl.Marker({ element: h('div', { class: 'shop-marker', title: `${label}${s.name ? ' ' + s.name : ''}, ${Math.round(s.walk_min)} min à pied`, text: letter }) }).setLngLat([s.lon, s.lat]).addTo(map));
        }
      }
      drawJourney();
      if (fly && g && ready && isNum(g.l.lat)) map.easeTo({ center: [g.l.lon, g.l.lat], zoom: Math.max(map.getZoom(), 12.5), duration: 500 });
    },
    project(key) { const g = groups.find(x => x.key === key); if (!g || !ready) return null; const p = map.project([g.l.lon, g.l.lat]); const r = box.getBoundingClientRect(); return { x: r.left + p.x, y: r.top + p.y }; },
  };
  return self;
}

// ---- mini-map of one listing with its zones (detail view). At most 3 alive: a browser allows few WebGL contexts.
const minis = [];
export function miniMap(el, g) {
  const l = g.l;
  if (!isNum(l.lat) || !isNum(l.lon)) return { destroy() {} };
  let map = null, dead = false;
  const handle = { destroy() { dead = true; const i = minis.indexOf(handle); if (i >= 0) minis.splice(i, 1); if (map) { map.remove(); map = null; } el.replaceChildren(h('div', { class: 'mini-off', text: 'Carte fermée pour économiser la mémoire. Rouvrez le détail pour la revoir.' })); } };
  minis.push(handle);
  while (minis.length > 3) minis[0].destroy();
  el.replaceChildren(h('div', { class: 'mini-off', text: 'Chargement de la carte' }));
  assets().then(A => {
    if (dead) return;
    const canvas = h('div', { class: 'mini-canvas' }), cap = h('div', { class: 'mini-cap' });
    el.replaceChildren(canvas, cap);
    map = new window.maplibregl.Map({ container: canvas, style: styleUrl(), center: [l.lon, l.lat], zoom: 12.6, cooperativeGestures: true, dragRotate: false, pitchWithRotate: false, attributionControl: { compact: true },
      locale: {
        'CooperativeGesturesHandler.WindowsHelpText': 'Ctrl + molette pour zoomer la carte',
        'CooperativeGesturesHandler.MacHelpText': '⌘ + molette pour zoomer la carte',
        'CooperativeGesturesHandler.MobileHelpText': 'Deux doigts pour déplacer la carte',
      } });
    map.touchZoomRotate.disableRotation();
    map.addControl(new window.maplibregl.NavigationControl({ showCompass: false }), 'bottom-left');
    map.on('style.load', () => {
      addBaseLayers(map, A, { labels: false, highlight: lineIds(namesOfOptions(parisOpts(g)), A.lineList) });
      const color = css(`--sc${bandOf(g.result.score)}`);
      if (isNum(l.loc_precision_m) && l.loc_precision_m > 0) {
        map.addSource('blur', { type: 'geojson', data: { type: 'Feature', properties: {}, geometry: circlePolygon(l.lon, l.lat, l.loc_precision_m) } });
        map.addLayer({ id: 'blur-fill', type: 'fill', source: 'blur', paint: { 'fill-color': color, 'fill-opacity': 0.15 } });
        map.addLayer({ id: 'blur-line', type: 'line', source: 'blur', paint: { 'line-color': color, 'line-width': 1.2, 'line-dasharray': [2, 2] } });
      }
      new window.maplibregl.Marker({ element: h('div', { class: 'pin', 'aria-hidden': 'true' }) }).setLngLat([l.lon, l.lat]).addTo(map);
      if (A.ref.workplace) new window.maplibregl.Marker({ element: h('div', { class: 'work-marker', text: destLabelFor('drive', S.settings) || 'Destination' }) }).setLngLat([A.ref.workplace.lon, A.ref.workplace.lat]).addTo(map);
      map.once('idle', () => { if (dead || !map) return; const z = describeZones(map, map.project([l.lon, l.lat])); cap.textContent = z.text.length ? z.text.join('. ') + '.' : 'Hors des zones tracées.'; el.dataset.ready = '1'; });
    });
  }).catch(e => { if (!dead) el.replaceChildren(h('div', { class: 'mini-off', text: `Carte indisponible : ${e.message}.` })); });
  return handle;
}
