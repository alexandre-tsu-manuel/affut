// Rail lines of the map (RER, Transilien, tramway, métro): pure helpers, no DOM and no map object (node tests).
import { t } from './i18n.js';
// The lines come from api/geo/lines (data/lines.geojson: official IDFM course, colour and text colour of each line).

// 'train': a regional train that is neither RER nor Transilien (the demo's « Train V »)
export const MODES = ['rer', 'transilien', 'train', 'tram', 'metro'].map(m => [m, t(`raillines.mode.${m}`)]);
// The lines the region puts forward (api/household region.map.emphasis_lines): thicker when no flat is selected.
// Filled in place by setEmphasis(); empty until the household is read.
export const EMPHASIS = [];
export function setEmphasis(names) {
  EMPHASIS.splice(0, EMPHASIS.length, ...[...new Set((Array.isArray(names) ? names : []).filter(n => typeof n === 'string' && n.trim()).map(n => n.trim()))]);
  return EMPHASIS;
}
// The mode of a line from its name alone (the region's lines when the line file is missing).
export const modeOf = n => (/^RER\b/.test(n) ? 'rer' : /^M[ée]tro\b/.test(n) ? 'metro' : /^T\d+\w?$|^Tram/.test(n) ? 'tram' : /^Train\b/.test(n) ? 'train' : 'transilien');
const MODE_RANK = Object.fromEntries(MODES.map(([m], i) => [m, i]));
const MODE_WEIGHT = { rer: 1.25, transilien: 1.1, train: 1.1, tram: 0.85, metro: 0.7 };
const HEX = /^#[0-9a-f]{6}$/i;

// "RER A" -> "A", "Transilien J" -> "J", "Train V" -> "V", "Métro 3bis" -> "3bis", "T2" -> "T2"
export const shortOf = n => (/^RER\s+(\w)/.exec(n) || /^(?:Transilien|Train)\s+(\w)/.exec(n) || /^M[ée]tro\s+(\w+)/.exec(n) || /^(T\d+\w?)$/.exec(n) || [0, String(n).slice(0, 2)])[1];

// The lines of the file, in the order of the legend. A colour that is not "#rrggbb" becomes grey: it goes into a style.
export function lineList(geojson) {
  const out = [];
  for (const f of (geojson && geojson.features) || []) {
    const p = f.properties || {};
    if (!p.id || !p.name || !(p.mode in MODE_RANK)) continue;
    out.push({ id: p.id, name: p.name, short: p.short || shortOf(p.name), mode: p.mode, color: HEX.test(p.color) ? p.color : '#888888', text: HEX.test(p.text) ? p.text : '#ffffff' });
  }
  return out;
}
export function byMode(lines) {
  return MODES.map(([mode, label]) => ({ mode, label, lines: lines.filter(l => l.mode === mode) })).filter(g => g.lines.length);
}
// Ids of the lines a flat's journeys use. `names`: line names as the listing gives them ("RER A", "T2"...).
export function lineIds(names, lines) {
  const by = new Map(lines.map(l => [l.name, l.id]));
  return [...new Set((names || []).map(n => by.get(n)).filter(Boolean))];
}
// Line names of the best journeys of a scored flat (one option per access mode).
export function namesOfOptions(options) {
  const out = [];
  for (const o of options || []) {
    const op = o && o.option; if (!op) continue;
    if (op.line) out.push(op.line);
    for (const leg of op.legs || []) if (leg && leg.line && leg.mode !== 'bus') out.push(leg.line);
  }
  return [...new Set(out)];
}
// What is drawn: every line not hidden, plus the highlighted ones whatever the toggles say.
export function visibleIds(lines, hidden, highlight = []) {
  const hl = new Set(highlight);
  return lines.filter(l => !hidden.has(l.id) || hl.has(l.id)).map(l => l.id);
}
// One point per station that has a drawn line (or that a displayed flat uses). `big` keeps the search area's emphasis.
export function stationPoints(stations, lines, visible, used) {
  const by = new Map(lines.map(l => [l.name, l])), vis = new Set(visible), out = [];
  for (const s of stations || []) {
    const known = (s.lines || []).map(n => by.get(n)).filter(Boolean);
    const shown = known.filter(l => vis.has(l.id)).sort((a, b) => MODE_RANK[a.mode] - MODE_RANK[b.mode]);
    const isUsed = !!(used && used.has(s.id));
    if (!shown.length && !isUsed) continue;
    const main = EMPHASIS.map(n => shown.find(l => l.name === n)).find(Boolean) || shown[0] || known[0] || null;
    const big = isUsed || shown.some(l => EMPHASIS.includes(l.name));
    out.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
      properties: { sid: s.id, name: s.name, big, heavy: shown.some(l => l.mode === 'rer' || l.mode === 'transilien' || l.mode === 'train'), letter: main ? main.short : shortOf((s.lines || [''])[0]),
        color: main ? main.color : '#888888', text: main ? main.text : '#ffffff' } });
  }
  return out;
}
// Badges of a station for its tooltip: the known lines first (official colours), then the others in grey (TER...).
export function stationBadges(station, lines) {
  const by = new Map(lines.map(l => [l.name, l]));
  return (station.lines || []).map(n => by.get(n) || { id: null, name: n, short: shortOf(n), mode: 'oth', color: '#888888', text: '#ffffff' })
    .sort((a, b) => (MODE_RANK[a.mode] ?? 9) - (MODE_RANK[b.mode] ?? 9));
}

// ---- MapLibre expressions
export const lineFilter = ids => ['in', ['get', 'id'], ['literal', ids]];
const isHl = ids => ['in', ['get', 'id'], ['literal', ids]];
// Width in pixels: by mode, thicker for the highlighted lines; `extra` is the casing's margin.
export function widthExpr(highlight, extra = 0) {
  const k = ['*', ['match', ['get', 'mode'], 'rer', MODE_WEIGHT.rer, 'transilien', MODE_WEIGHT.transilien, 'train', MODE_WEIGHT.train, 'tram', MODE_WEIGHT.tram, MODE_WEIGHT.metro], ['case', isHl(highlight), 1.7, 1]];
  return ['interpolate', ['linear'], ['zoom'], 8, ['+', ['*', k, 1.1], extra], 11, ['+', ['*', k, 2.1], extra], 15, ['+', ['*', k, 4.2], extra]];
}
// With a selected flat (`dim`), the other lines fade.
export const opacityExpr = (highlight, dim, full = 0.92) => (dim ? ['case', isHl(highlight), Math.min(1, full + 0.08), full * 0.3] : full);
// Lines sharing tracks are drawn side by side: the file gives each a slot, here turned into pixels.
const slot = k => ['*', ['coalesce', ['get', 'slot'], 0], k];
export const offsetExpr = () => ['interpolate', ['linear'], ['zoom'], 8, slot(0.9), 11, slot(1.9), 15, slot(4.2)];
