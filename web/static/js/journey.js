// Door-to-door journeys to a transit destination of the household (backend feature `door_to_door`, docs/ARCHITECTURE.md
// §6.2): pure helpers, no DOM and no map (node tests).
//   l.dest[<id>].door = l.paris.door (alias of the main transit destination)
//                    = { approx?, offpeak: P | null, peak: P | null }   (list and detail payloads)
//     P = { min, plan?, scored?, bus?, bike?, via? }      (whole minutes)
//         min: minutes of the best journey on foot (buses allowed), AVERAGE WAIT INCLUDED: the mean time of a rider who
//         leaves without looking at a timetable; plan: the same journey timed with the timetable in hand (absent: same
//         as min); scored: min plus the bus penalty (absent: no penalty); bus: number of bus rides (absent: 0); bike: minutes
//         by bike to a rail station, average wait included (absent: none; its planned time is in the detail); via: "6 min à pied,
//         bus 12, Ligne L Exemple-Ville" (absent in `peak` when it is the same as off-peak).
//         doorOf() below returns P with every key filled, `min`, `scored` and `bike` being those of the setting
//         paris.wait ('average' by default, 'planned'), plus `avg` and `plan`: both times whatever the setting.
//   l.paris.journeys = the full backend object (detail payload only): legs, paths, bus lines nearby
import { region } from './household.js';
import { t } from './i18n.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const RAIL = /^(RER \w|Transilien \w|Métro \w+|T\d+\w?|TER)(?:\s+(.*))?$/;

// ---- hubs of the region preset (older station model, §6.2: a fallback of the seed's destination `paris` only) -----
// GET api/household `region.hubs` = [{ name, weight, short? }] in the order of the preset: `name` is the key of
// l.paris.hubs, `weight` its default weight in a formula, `short` an optional short label. A region without hubs
// (absent, null, empty) gives [] and the page stays neutral: no hub weight, no hub slider, no hub name anywhere.
// `r`: a region object ({ hubs }), by default the one of the household loaded last (household.js region()).
export function regionHubs(r = region()) {
  const out = [], seen = new Set();
  for (const x of (r && Array.isArray(r.hubs) ? r.hubs : [])) {
    if (!x || typeof x.name !== 'string' || !x.name.trim() || seen.has(x.name)) continue;
    seen.add(x.name);
    out.push({ name: x.name, weight: isNum(x.weight) && x.weight > 0 ? x.weight : 0, short: typeof x.short === 'string' && x.short.trim() ? x.short : x.name });
  }
  return out;
}
// The hub the seed's computed journeys stand for: the region hub of highest default weight (the first one in the
// preset's order on a tie), or null when no hub has a positive weight (or the region has none).
export function doorHub(hubs = regionHubs()) {
  let best = null;
  for (const x of hubs) if (x.weight > 0 && (!best || x.weight > best.weight)) best = x;
  return best ? best.name : null;
}
// The short label of a hub ("short" of the region, else its name).
export function hubShort(name, hubs = regionHubs()) { const x = hubs.find(y => y.name === name); return x ? x.short : name; }
// The weight inputs of the settings panel: one per region hub, in the preset's order. [] without region hubs.
export const hubWeightInputs = (hubs = regionHubs()) => hubs.map(x => ({ hub: x.name, label: `Poids ${/^[aeiouyhéèêàâîôûœ]/i.test(x.short) ? "d'" : 'de '}${x.short}` }));
// Whether a formula scores the seed's destination with the older station model: some hub weighs, and not the door
// hub alone. The door hub is the one of the effective formula (`_doorHub`, scoring.js effective), else the region's.
export function usesHubModel(s) {
  const ws = Object.entries((s && s.paris && s.paris.hubs) || {}).filter(e => e[1] > 0);
  if (!ws.length) return false;
  const door = s && '_doorHub' in s ? s._doorHub : doorHub();
  return !(ws.length === 1 && door != null && ws[0][0] === door);
}

// The journey numbers of the seed's destination `paris` for a listing with these settings, or null: no computed journey,
// or the formula weighs other hubs (usesHubModel: the older station model then applies).
export function doorOf(l, s) {
  const d = l && l.paris && l.paris.door; if (!d) return null;
  if (usesHubModel(s)) return null;
  return doorFrom(d, s && s.paris);
}
// The journey numbers of a door object (`door` of §6.2) with the settings `p` of its destination (period, wait).
export function doorFrom(d, p) {
  if (!d || typeof d !== 'object') return null;
  p = p || {};
  const planned = p.wait === 'planned';
  const via = p => { if (!p) return null;
    const plan = isNum(p.plan) ? p.plan : p.min, min = planned ? plan : p.min, pen = isNum(p.scored) ? p.scored - p.min : 0;
    return { min, scored: min + pen, avg: p.min, plan, wait: planned ? 'planned' : 'average', bus: p.bus || 0, bike: isNum(p.bike) ? p.bike : null, via: p.via ?? (d.offpeak ? d.offpeak.via : '') ?? '' }; };
  const per = p.period;
  if (per !== 'average') return via(d[per === 'peak' ? 'peak' : 'offpeak']);
  const a = via(d.offpeak), b = via(d.peak);
  if (!a || !b) return a || b;
  return { ...a, min: (a.min + b.min) / 2, scored: (a.scored + b.scored) / 2, avg: (a.avg + b.avg) / 2, plan: (a.plan + b.plan) / 2, bike: isNum(a.bike) && isNum(b.bike) ? (a.bike + b.bike) / 2 : null, bus: Math.max(a.bus || 0, b.bus || 0) };
}
// "6 min à pied, bus 12, RER A Exemple" -> [{ text: '6 min à pied' }, { text: 'bus 12', bus: '12' }, { line: 'RER A', text: 'Exemple' }]
export function viaParts(via) {
  return String(via || '').split(', ').filter(Boolean).map(tok => {
    const m = RAIL.exec(tok);
    if (m) return { line: m[1], text: m[2] || '' };
    const b = /^bus (.+)$/.exec(tok);
    return b ? { text: tok, bus: b[1] } : { text: tok };
  });
}
export const linesOfVia = via => viaParts(via).filter(p => p.line).map(p => p.line);
// The option object of the scoring for a journey: what the cards, the comparison and the map read. The keys of the
// older station option are filled as far as they mean something (line, station, access, a change or not); the
// whole journey is in `door.via`.
// `hub`: the destination's label (the region's door hub when none is given, else null).
export function doorOption(d, mode, hub) {
  const parts = viaParts(d.via), rides = parts.filter(p => p.line || p.bus), rail = parts.filter(p => p.line);
  const m = mode === 'walk' ? d.min : d.bike, acc = /^(\d+) min/.exec((parts[0] || {}).text || '');
  const base = { hub: hub || doorHub(), door: d, access_mode: mode, min: { lo: m, mid: m, hi: m } };
  if (mode !== 'walk') return { ...base, line: null, legs: [] };
  return { ...base, line: rail.length ? rail[0].line : null, station: rail.length ? rail[0].text || null : null, access: acc ? Number(acc[1]) : null,
    transfer: rides.length > 1 ? { line: rail.length > 1 ? rail[rail.length - 1].line : null, via: null } : null, legs: rail.map(p => ({ line: p.line, mode: 'rail' })) };
}
// The headline of a card: { minutes, approx, bus, bike (only when faster than on foot), parts }
export function doorHeadline(l, s) {
  const d = doorOf(l, s); if (!d) return null;
  return { minutes: d.min, approx: !!l.paris.door.approx, bus: d.bus || 0, bike: isNum(d.bike) && Math.round(d.bike) < Math.round(d.min) ? d.bike : null, parts: viaParts(d.via) };
}

// Encoded polyline (precision 5) -> [[lon, lat], ...]
export function decodePath(str) {
  const out = []; let i = 0, lat = 0, lon = 0;
  const next = () => { let r = 0, shift = 0, b; do { b = str.charCodeAt(i++) - 63; r |= (b & 0x1f) << shift; shift += 5; } while (b >= 0x20 && i <= str.length); return r & 1 ? ~(r >> 1) : r >> 1; };
  while (i < (str || '').length) { lat += next(); lon += next(); out.push([lon / 1e5, lat / 1e5]); }
  return out;
}
const HEX = /^#[0-9a-f]{6}$/i;
// Map features of one journey: the walks (dashed), each ride in the colour of its line, the stops where one changes.
export function journeyFeatures(j) {
  const fs = [];
  for (const leg of (j && j.legs) || []) {
    const coords = decodePath(leg.path);
    if (coords.length >= 2) fs.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: coords },
      properties: leg.kind === 'ride' ? { kind: leg.mode === 'bus' ? 'bus' : 'rail', color: HEX.test(leg.color) ? leg.color : '#888888', label: leg.short || leg.line || '' } : { kind: leg.kind === 'bike' ? 'bike' : 'walk', color: '#888888', label: '' } });
    if (leg.kind === 'ride' && coords.length) {
      fs.push({ type: 'Feature', geometry: { type: 'Point', coordinates: coords[0] }, properties: { kind: 'stop', name: leg.from || '', color: HEX.test(leg.color) ? leg.color : '#888888' } });
      fs.push({ type: 'Feature', geometry: { type: 'Point', coordinates: coords[coords.length - 1] }, properties: { kind: 'stop', name: leg.to || '', color: HEX.test(leg.color) ? leg.color : '#888888' } });
    }
  }
  return fs;
}
// The journey of the full object that the headline shows, for a period ('average' shows the off-peak one).
export function shownJourney(journeys, period, mode) {
  if (!journeys) return null;
  const per = period === 'peak' ? 'peak' : 'offpeak';
  if (mode === 'bike') return (journeys.bike || {})[per] || null;
  const h = (journeys.headline || {})[per];
  return h ? (journeys[h.mode] || {})[per] || null : null;
}
// Waiting in words, for one journey of the full object: the first boarding, then the changes.
//   { first: { line, unit, headway, wait, shared }, transfer: { wait, lines: [{ line, unit, headway }] } | null }
// first.wait: the mean wait before the first departure (margin at the stop left out); shared: it is clearly shorter
// than that line alone would give, because other lines or stops are used at other times of the window.
const UNIT = { bus: 'bus', tram: 'tram', metro: 'metro', rer: 'train', transilien: 'train', ter: 'train' };
export function waitInfo(j) {
  const rides = ((j && j.legs) || []).filter(l => l.kind === 'ride');
  if (!rides.length) return null;
  const one = l => ({ line: l.line, unit: t(`journey.unit.${UNIT[l.mode] || 'other'}`), headway: isNum(l.headway_min) ? l.headway_min : null });
  const wait = Math.max(0, (j.wait_first_min ?? 0) - (j.margin_min ?? 0)), alone = rides[0].wait_avg_min;
  return { first: { ...one(rides[0]), wait, shared: isNum(alone) && wait < alone - 1.5 },
    transfer: rides.length > 1 ? { wait: j.wait_transfer_min ?? 0, lines: rides.slice(1).map(one) } : null };
}
// Rows of the detail table: one per access mode that has a journey.
export const MODE_LABEL = { walk_only: 'journey.mode.walk_only', walk_no_bus: 'journey.mode.walk_no_bus', bike: 'journey.mode.bike' };
export function journeyRows(journeys, period) {
  const per = period === 'peak' ? 'peak' : 'offpeak', out = [];
  if (!journeys) return out;
  const head = (journeys.headline || {})[per];
  for (const mode of ['walk_only', 'walk_no_bus', 'bike']) {
    const j = (journeys[mode] || {})[per];
    if (!j) continue;
    if (mode === 'walk_no_bus' && (journeys.walk_only || {})[per] && !(journeys.walk_only[per].bus_legs > 0)) continue;      // same journey as the row above
    out.push({ mode, label: t(mode === 'walk_only' && !(j.bus_legs > 0) ? 'journey.mode.walk' : MODE_LABEL[mode]), headline: !!head && head.mode === mode, j });
  }
  if (head && !out.some(r => r.headline) && out.length) out[0].headline = head.mode !== 'bike' && out[0].mode !== 'bike';
  return out;
}
