// Scoring of a listing: ONE pure module shared by the page and by the tests (node --test).
// No DOM, no network, no dates: score(listing, settings) -> {score, cut, cuts, flags, lines, capHint}.
// Fields the backend does not give yet (energy cost, effective surface, outdoor, layout) are null: every reader
// here falls back on what is known and never treats an unknown as a "no".
// A listing has the dashboard shape produced by dash/adapter.py.
// The household (GET api/household: destinations, thresholds, criteria registry) shapes the formula through
// effective(settings, household): one criterion per destination (docs/ARCHITECTURE.md §6.4), the criteria the household
// turned off removed and the others renormalised (§7). The stored formula is never modified.

import { doorOf, doorFrom, doorOption } from './journey.js';
// Lot H hooks (docs/ARCHITECTURE-H.md §11.4): custom criteria (custom.js, H1) and rent or buy (deal.js, H2).
// Neutral while the household has no custom criterion and rents: the notes stay those of before, exactly.
import * as custom from './custom.js';
import * as deal from './deal.js';                   // used by H2: cost, cuts and words by kind
export const DEFAULTS = Object.freeze({
  version: 5,
  range: 'pessimistic',            // which end of a min/max range of minutes: pessimistic | central | optimistic
  cuts: {
    rent: { on: true, max: 2000 },   // rent charges included (never the total cost: the energy part is an estimate)
    surface: { on: true, min: 65 },  // stated surface (never the effective one)
    rooms: { on: true, min: 3 },
    furnished: { on: true },
    drive: { on: true, max: 45, margin: 5 },
    ppm: { on: true, min: 9 },       // rent per m² too low to be a whole flat (room in a shared flat, data error)
    // Housing reserved to the staff of contributing employers (pack fr: Action Logement). On by default; the criterion
    // employer_reserved of the household turns both off (not active, or param `eligible`). `employer`: l.employer_scheme
    // 'reserved'; `employer_probable`: 'probable' (Foncière Logement's barème, where the condition may not be strict).
    employer: { on: true }, employer_probable: { on: true },
    // Off by default. The Questions page proposes them when an answer is "indispensable"; never switched on alone.
    // `drive` and `paris` are the cuts of the two destinations of the seed (§6.4: one cut per destination, `cuts[<id>]`).
    paris: { on: false, max: 45 }, parking: { on: false }, outdoor: { on: false }, wc: { on: false },
    office: { on: false }, supermarket: { on: false, max: 15 },
    ground_floor: { on: false }, top_floor: { on: false }, high_floor: { on: false },
    // Lot H, buy (docs/ARCHITECTURE-H.md §11.2.1): read for a SALE only (l.deal 'buy'), never for a rental, so a formula
    // that rents scores as before. max 0 = no amount yet: in buy, effective() takes thresholds.price_max. sale_kind on
    // by default: viager, vendu loué, nue-propriété, enchères and ventes de parts are cut (a plain or unknown kind passes).
    price: { on: false, max: 0 }, price_m2: { on: false, max: 0 }, sale_kind: { on: true },
  },
  // Out of 100. Replaced by the weights derived from the answers of the Questions page once they exist.
  weights: { drive: 17, paris: 18, cost: 17, surface: 7, layout: 6, parking: 6, summer: 7, outdoor: 3, aesthetic: 4, capped: 2, safety: 7, supermarket: 4, pharmacy: 2 },
  // `curve` (optional, on drive, paris, surface, supermarket and pharmacy): [[x, note 0..1], ...] by increasing x, straight lines
  // between the points, flat outside. Set by the Questions page from the answers; null = the parameters beside it.
  drive: { plateau: 10, exponent: 2, curve: null },
  // The transit destination of the seed (id `paris`): door-to-destination minutes on any line (walk + wait + ride +
  // transfer), off-peak by default. 1 up to `full` minutes, 0 at `zero`; unknown = neutral-low.
  // With a computed door-to-door journey (l.paris.door, journey.js), the note is ALWAYS the journey on foot, buses and
  // every public transport allowed: the bike time is shown, never scored. `hubs` and `bike_factor`: the older station
  // model of the region's hubs (§6.4: a fallback for `paris` only, when the journey is missing).
  // `access` is kept for stored formulas and is always 'walk' (mergeSettings and the server reset 'walk_bike').
  // `bus_penalty`: the minutes of a bus-dependent journey are counted with the backend's penalty (false: plain minutes).
  paris: { full: 25, zero: 60, curve: null, period: 'offpeak', bike_factor: 0.75, unknown: 0.3, access: 'walk', bus_penalty: true,
    // `wait`: which door-to-door time is displayed and scored. 'average' = the mean time of a rider who leaves without
    // looking at a timetable (average wait of every line included); 'planned' = the first leg timed with the timetable.
    wait: 'average',
    hubs: { 'Châtelet-les-Halles': 1, 'La Défense': 0, 'Charles de Gaulle-Étoile': 0, 'Auber/Saint-Lazare': 0, 'Gare du Nord': 0 } },
  // Coût total = rent + charges + estimated energy, per month. Linear between the two amounts: inside that range
  // one euro is always worth the same share of the note, which makes this criterion the currency of the Questions page.
  cost: { full: 1100, zero: 2200, curve: null },
  // Likes and dislikes: points added to (or, negative, taken from) the note out of 100 of a listing that has the
  // feature (featuresOf). 0 = no effect. Set by the Questions page; an unknown feature never counts.
  likes: { ground_floor: 0, top_floor: 0, high_floor: 0, cellar: 0, tiles: 0 },
  // Surface utile (effective surface; the stated one when the backend gives no effective surface)
  surface: { zero: 62, full: 80, curve: null },
  // Agencement: share of each point of the checklist; an unknown point is neutral, never counted as "no".
  // Owner's decision (22/11/2026): a double bed always fits in practice, so the bedroom counts as satisfied unless its
  // stated area is under `bedroom_min` m² (the AI's doubts were noise); its share is small since it rarely tells flats
  // apart. A cupboard known to be there is a small bonus (`no_cupboard`: the note of the bedroom without one known).
  // The 4 m sofa is no longer scored: "grand séjour" is the living-room area (open kitchen included when the sheet
  // says so), 0 at `living_zero` m² and below, 1 at `living_full` and above, straight in between; unknown = `unknown`.
  layout: { bedroom: 0.1, office: 0.4, living: 0.3, wc: 0.2, unknown: 0.5, no_cupboard: 0.85, bedroom_min: 9, living_zero: 18, living_full: 30 },
  parking: { unknown: 0.4, optional: 0.7, nearby: 0.2 },
  summer: { dpe: { A: 0.75, B: 0.65, C: 0.5, D: 0.35, E: 0.2, F: 0.1, G: 0.1, unknown: 0.3 }, top_floor: -0.25, through: 0.1, shutters: 0.05, max: 0.85 },
  // Extérieur: a small bonus. A loggia alone is not an exterior (it is counted in the surface).
  outdoor: { balcony: 0.5, terrace: 0.7, garden: 0.8, cat_safe: 1, unknown: 0.2 },
  capped: { hint: 0.5, tolerance_pct: 3 },
  aesthetic: { base: 0.4, parquet: 0.25, recent: 0.25, old: -0.15, recent_year: 2005, old_year: 1975 },
  // Quartier. Sécurité: commune-level ratios to the regional average (1.0 = average), mostly violence against persons.
  safety: { good: 0.4, bad: 1.4, w_violence: 0.75, unknown: 0.5 },
  supermarket: { full: 5, zero: 20, curve: null, superette: 0.5, unknown: 0.5 },
  pharmacy: { full: 5, zero: 20, curve: null, unknown: 0.5 },
});

// The criteria of a formula without household (the seed's two destinations first). With a household, criteriaOf(s)
// gives the lines of the effective formula: its destinations, then these keys, less the criteria turned off.
export const CRITERIA = [
  ['drive', 'Trajet en voiture'], ['paris', 'Transports en commun'], ['cost', 'Coût total'], ['surface', 'Surface utile'],
  ['layout', 'Agencement'], ['parking', 'Parking'], ['summer', "Confort d'été"], ['outdoor', 'Extérieur'],
  ['aesthetic', 'Esthétique'], ['capped', 'Loyer plafonné'],
  ['safety', 'Sécurité'], ['supermarket', 'Supermarché'], ['pharmacy', 'Pharmacie'],
];
// Headings of the settings panel.
export const GROUPS = [['Trajets', ['drive', 'paris']], ['Logement', ['surface', 'layout', 'parking', 'summer', 'outdoor', 'aesthetic']],
  ['Prix', ['cost', 'capped']], ['Quartier', ['safety', 'supermarket', 'pharmacy']]];
const BASE_KEYS = ['cost', 'surface', 'layout', 'parking', 'summer', 'outdoor', 'aesthetic', 'capped', 'safety', 'supermarket', 'pharmacy'];
const LABEL = Object.fromEntries(CRITERIA);

// ---- destinations (§6.4) ------------------------------------------------------
// Curve parameters of a new destination, by mode. `drive` and `paris` of DEFAULTS are those of the seed.
export function destDefaults(mode) {
  if (mode === 'transit') return { full: 25, zero: 60, curve: null, period: 'offpeak', wait: 'average', bus_penalty: true, unknown: 0.3 };
  if (mode === 'bike') return { full: 10, zero: 40, curve: null };
  return { plateau: 10, exponent: 2, curve: null };
}
const MODE_WORDS = { drive: 'en voiture', transit: 'en transports', bike: 'à vélo' };
// The destinations of a formula: those of the household (effective), else the seed's two.
const LEGACY_DESTS = Object.freeze([
  Object.freeze({ id: 'drive', mode: 'drive', role: 'score', label: null, primary: true }),
  Object.freeze({ id: 'paris', mode: 'transit', role: 'score', label: null, primary: true }),
]);
export function destsOf(s) { return (s && Array.isArray(s._dests)) ? s._dests : LEGACY_DESTS; }
function householdDests(hh) {
  const rows = (Array.isArray(hh.destinations) ? hh.destinations : []).filter(d => d && typeof d.id === 'string' && !d.archived_at)
    .slice().sort((a, b) => (a.position ?? 0) - (b.position ?? 0));
  const first = {};
  for (const d of rows) if (d.role !== 'info' && !first[d.mode]) first[d.mode] = d.id;
  for (const d of rows) if (!first[d.mode]) first[d.mode] = d.id;
  return rows.map(d => ({ id: d.id, mode: d.mode || 'drive', role: d.role || 'score', label: d.label || null, primary: first[d.mode] === d.id }));
}
export function destLineLabel(d) {
  if (!d.label) return LABEL[d.id] || 'Trajet';
  return `${d.label} ${MODE_WORDS[d.mode] || ''}`.trim();
}
// Is a criterion of the registry turned off (or unavailable) in this effective formula.
export const isOff = (s, id) => !!(s && Array.isArray(s._off) && s._off.includes(id));
// Lines of a formula: [key, label] of its scored destinations, then the base keys still on.
export function criteriaOf(s) {
  if (s && Array.isArray(s._lines)) return s._lines;
  return CRITERIA;
}
export function groupsOf(s) {
  const keys = new Set(criteriaOf(s).map(c => c[0]));
  const trips = destsOf(s).filter(d => d.role === 'score' && keys.has(d.id)).map(d => d.id);
  return [['Trajets', trips], ...GROUPS.slice(1).map(([g, ks]) => [g, ks.filter(k => keys.has(k))])].filter(g => g[1].length);
}

// ---- household → formula (§5.3, §6.4, §7) ----------------------------------------
// The defaults of a new formula for this household: its thresholds (display usage) as cuts (a null key cuts nothing),
// its weights (default_weights, else the registry's), one weight, cut and settings entry per destination.
export function defaultsFor(hh) {
  const d = clone(DEFAULTS);
  if (!hh || typeof hh !== 'object') return d;
  const t = (hh.thresholds && typeof hh.thresholds === 'object') ? hh.thresholds : {};
  const cut = (key, field, v) => { if (v === undefined) return; d.cuts[key] = v == null ? { ...d.cuts[key], on: false } : { ...d.cuts[key], on: true, [field]: v }; };
  cut('rent', 'max', t.rent_max); cut('surface', 'min', t.surface_min); cut('rooms', 'min', t.rooms_min); cut('ppm', 'min', t.ppm_min);
  if (typeof t.furnished === 'boolean') d.cuts.furnished.on = !t.furnished;
  if (deal.kindOf(hh) === 'buy' && t.price_max !== undefined) cut('price', 'max', isNum(t.price_max) && t.price_max > 0 ? t.price_max : null);
  const dw = (hh.default_weights && typeof hh.default_weights === 'object') ? hh.default_weights : {};
  for (const c of Array.isArray(hh.criteria) ? hh.criteria : []) {
    const k = c && c.weight_key !== undefined ? c.weight_key : (c && c.kind === 'destination' ? c.id : null);
    if (!k) continue;
    const w = isNum(dw[k]) ? dw[k] : isNum(c.weight) ? c.weight : null;
    if (w != null) d.weights[k] = w;
  }
  for (const [k, w] of Object.entries(dw)) if (isNum(w) && !(k in d.weights)) d.weights[k] = w;
  const margin = isNum(t.estimate_margin_min) ? t.estimate_margin_min : DEFAULTS.cuts.drive.margin;
  const mm = (t.max_minutes && typeof t.max_minutes === 'object') ? t.max_minutes : {};
  for (const x of Array.isArray(hh.destinations) ? hh.destinations : []) {
    if (!x || typeof x.id !== 'string' || x.role === 'info') continue;
    const max = isNum(x.max_minutes) ? x.max_minutes : isNum(mm[x.id]) ? mm[x.id] : null;
    d.cuts[x.id] = { on: max != null, max: max ?? 45, ...(x.mode === 'transit' ? {} : { margin }) };
    if (x.role !== 'score') continue;
    if (!(x.id in d.weights)) d.weights[x.id] = 0;
    if (!d[x.id] || typeof d[x.id] !== 'object') d[x.id] = destDefaults(x.mode);
  }
  custom.applyDefaults(d, hh);
  return d;
}
// The formula really applied for this household: the stored one merged over defaultsFor(household), then each
// criterion off (not enabled, or unavailable) taken out: its weight (the others renormalise), its cuts, its share in
// its parent. `saved` is never modified, so turning a criterion back on gives the formula as it was.
// Added keys (`_dests`, `_lines`, `_off`) belong to the effective formula only: never store it, store `saved`.
export function effective(saved, hh) {
  if (!hh || typeof hh !== 'object') return mergeSettings(saved);
  const s = mergeSettings(saved, defaultsFor(hh));
  const dests = householdDests(hh), off = [];
  const crit = Array.isArray(hh.criteria) ? hh.criteria : [];
  for (const c of crit) if (c && c.kind !== 'destination' && (c.enabled === false || c.available === false)) off.push(c.id);
  const offWeights = new Set();
  for (const c of crit) {
    if (!c || !off.includes(c.id)) continue;
    if (c.weight_key) offWeights.add(c.weight_key);
    for (const k of Array.isArray(c.cuts) ? c.cuts : []) if (s.cuts[k]) s.cuts[k] = { ...s.cuts[k], on: false };
  }
  if (off.includes('office') && s.layout) s.layout.office = 0;                   // its share goes to the other points
  const emp = crit.find(c => c && c.id === 'employer_reserved');
  if (emp && emp.params && emp.params.eligible === true) for (const k of ['employer', 'employer_probable']) if (s.cuts[k]) s.cuts[k] = { ...s.cuts[k], on: false };
  if (deal.kindOf(hh) === 'buy') buyBranch(s, saved, hh, off, offWeights);
  const destOff = new Set(crit.filter(c => c && c.kind === 'destination' && c.enabled === false).map(c => c.id));
  s._dests = dests.filter(d => !destOff.has(d.id));
  s._off = off;
  const label = s._kind === 'buy' ? k => (k === 'cost' ? deal.WORDS.buy.cost : LABEL[k]) : k => LABEL[k];
  s._lines = [...s._dests.filter(d => d.role === 'score').map(d => [d.id, destLineLabel(d)]),
    ...BASE_KEYS.filter(k => !offWeights.has(k)).map(k => [k, label(k)])];
  custom.applyEffective(s, hh, off);
  return s;
}
// Buy (§11.2.1, §11.2.3), in the effective formula only: the rental criteria and cuts are inoperative (the stored
// formula keeps its rent keys as they are), the price cut defaults to thresholds.price_max, and the cost criterion
// reads `cost_buy` {full, zero, curve}: stored ones when set (a pair with zero > full, or a curve), else 0 at the monthly
// cost of a flat bought at price_max and 100 % at half of it (deal.costScale; both null without rate or price_max).
// Added keys: `_kind` 'buy', `_finance` (hh.finance), `_priceMax` (thresholds.price_max or null).
const RENT_ONLY = { criteria: ['furnished', 'rent_cap', 'employer_reserved'], cuts: ['rent', 'ppm', 'furnished', 'employer', 'employer_probable'], weights: ['capped'] };
function buyBranch(s, saved, hh, off, offWeights) {
  const t = (hh.thresholds && typeof hh.thresholds === 'object') ? hh.thresholds : {};
  const priceMax = isNum(t.price_max) && t.price_max > 0 ? t.price_max : null;
  s._kind = 'buy'; s._finance = hh.finance && typeof hh.finance === 'object' ? hh.finance : null; s._priceMax = priceMax;
  for (const id of RENT_ONLY.criteria) if (!off.includes(id)) off.push(id);
  for (const k of RENT_ONLY.weights) offWeights.add(k);
  for (const k of RENT_ONLY.cuts) if (s.cuts[k]) s.cuts[k] = { ...s.cuts[k], on: false };
  const pc = s.cuts.price;
  // no amount of its own (max 0, the default a formula saved in rent carries): the budget cuts, when there is one
  if (!pc || !(isNum(pc.max) && pc.max > 0)) s.cuts.price = priceMax != null ? { on: true, max: priceMax } : { on: false, max: 0 };
  if (!s.cuts.price_m2) s.cuts.price_m2 = { on: false, max: 0 };
  if (!s.cuts.sale_kind) s.cuts.sale_kind = { on: true };
  const sv = saved && saved.cost_buy && typeof saved.cost_buy === 'object' ? saved.cost_buy : {};
  const own = isNum(sv.full) && isNum(sv.zero) && sv.zero > sv.full, scale = deal.costScale(s._finance, priceMax);
  s.cost_buy = { full: own ? sv.full : scale ? scale.full : null, zero: own ? sv.zero : scale ? scale.zero : null,
    curve: Array.isArray(sv.curve) ? clone(sv.curve) : null };
}

// Words for a crime composite relative to the search zone: never a pseudo-precise number.
export function bandWords(c) {
  if (!c) return null;
  if (c.label) return String(c.label);
  const b = String(c.band ?? '').toLowerCase();
  if (/calme|low|bas|faible|^1$/.test(b)) return 'parmi les plus calmes de la zone';
  if (/expos|high|haut|[ée]lev|^3$/.test(b)) return 'parmi les plus exposées de la zone';
  if (/moy|mid|average|^2$/.test(b)) return 'dans la moyenne de la zone';
  if (!isNum(c.ratio)) return null;
  return c.ratio <= 0.7 ? 'parmi les plus calmes de la zone' : c.ratio >= 1.2 ? 'parmi les plus exposées de la zone' : 'dans la moyenne de la zone';
}

const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const clamp = (x, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, x));
export const clone = o => JSON.parse(JSON.stringify(o));

// A formula stored before the layout change of 22/11/2026 (layout.sofa, no layout.living): the share of the sofa goes
// to "grand séjour" as it is, the share of the bedroom is cut to BEDROOM_FACTOR of what it was and what it frees goes to
// the other points in their proportions (the shares keep their sum). The sofa cut is gone from DEFAULTS, so it is
// dropped by the merge (droppedSofaCut tells the page to say so). A formula already migrated has no layout.sofa: idempotent.
export const BEDROOM_FACTOR = 1 / 3;
const r4 = x => Math.round(x * 1e4) / 1e4;
export function migrateLayout(lay) {
  if (!lay || typeof lay !== 'object' || !('sofa' in lay) || 'living' in lay) return lay;
  const { sofa, ...out } = lay, n = v => (isNum(v) && v > 0 ? v : 0);
  out.living = isNum(sofa) ? sofa : DEFAULTS.layout.living;
  const bed = n(out.bedroom), others = n(out.office) + n(out.living) + n(out.wc);
  if (bed > 0 && others > 0) {
    const cut = bed * BEDROOM_FACTOR, f = (others + bed - cut) / others;
    out.bedroom = r4(cut); for (const k of ['office', 'living', 'wc']) if (isNum(out[k])) out[k] = r4(n(out[k]) * f);
  }
  return out;
}
export const droppedSofaCut = saved => !!(saved && saved.cuts && saved.cuts.sofa && saved.cuts.sofa.on === true);
// Saved settings merged over the defaults, key by key, so a parameter added later gets its default.
export function mergeSettings(saved, base = DEFAULTS) {
  const out = clone(base);
  if (saved && typeof saved === 'object' && saved.layout && 'sofa' in saved.layout) saved = { ...saved, layout: migrateLayout(saved.layout) };
  const walk = (dst, src) => {
    if (!src || typeof src !== 'object') return;
    for (const k of Object.keys(dst)) {
      if (!(k in src) || src[k] == null) continue;
      if (dst[k] && typeof dst[k] === 'object') walk(dst[k], src[k]);
      else if (typeof src[k] === typeof dst[k]) dst[k] = src[k];
    }
  };
  walk(out, saved);
  // keys of a destination the base does not know (archived): kept as they are, never scored (§6.4)
  if (saved && typeof saved === 'object') {
    const keep = (dst, src) => { for (const k of Object.keys(src || {})) if ((k.startsWith('d_') || custom.keepKey(k)) && !(k in dst) && src[k] != null) dst[k] = clone(src[k]); };
    keep(out, saved);
    // buy (lot H): the scale of the monthly cost, not in DEFAULTS (a formula that rents never gets it); read in buy only
    if (saved.cost_buy && typeof saved.cost_buy === 'object' && !('cost_buy' in out)) out.cost_buy = clone(saved.cost_buy);
    for (const part of ['weights', 'cuts', 'likes']) if (out[part] && saved[part] && typeof saved[part] === 'object') keep(out[part], saved[part]);
  }
  // a formula saved with other criteria (version < 4: Loyer, Chambres, Cave, Vie de quartier): its weights are dropped
  if (saved && typeof saved.version === 'number' && saved.version < 4) out.weights = clone(base.weights);
  if (out.paris && 'access' in out.paris) out.paris.access = 'walk';      // the bike is never scored: a stored 'walk_bike' is reset
  out.version = base.version;
  return out;
}

// ---- curves ---------------------------------------------------------------
// 1 up to `full`, linear down to 0 at `zero` (full < zero).
export function falling(x, full, zero) {
  if (!isNum(x)) return null;
  if (x <= full) return 1;
  if (x >= zero || zero <= full) return 0;
  return (zero - x) / (zero - full);
}
// 0 up to `zero`, linear up to 1 at `full` (zero < full).
export function rising(x, zero, full) {
  if (!isNum(x)) return null;
  if (x >= full) return 1;
  if (x <= zero || full <= zero) return 0;
  return (x - zero) / (full - zero);
}
// Note read on an optional piecewise-linear curve [[x, y], ...] (x strictly increasing, y in 0..1). null when the
// curve is absent or malformed, or x unknown: the caller then falls back on its usual parameters.
export function curveAt(curve, x) {
  if (!isNum(x) || !Array.isArray(curve) || curve.length < 2) return null;
  for (let i = 0; i < curve.length; i++) {
    const p = curve[i];
    if (!Array.isArray(p) || !isNum(p[0]) || !isNum(p[1]) || p[1] < 0 || p[1] > 1 || (i && p[0] <= curve[i - 1][0])) return null;
  }
  if (x <= curve[0][0]) return curve[0][1];
  for (let i = 1; i < curve.length; i++) {
    const [x0, y0] = curve[i - 1], [x1, y1] = curve[i];
    if (x <= x1) return y0 + (y1 - y0) * (x - x0) / (x1 - x0);
  }
  return curve[curve.length - 1][1];
}
export function driveCurve(t, plateau, exponent) {
  if (!isNum(t)) return null;
  if (t <= 0) return 1;
  return Math.min(1, Math.pow(plateau / t, exponent));
}
// The minutes of a {mid, lo, hi} range for the chosen end; falls back on the central value.
export function pick(range, mode) {
  if (!range) return null;
  const v = mode === 'pessimistic' ? range.hi : mode === 'optimistic' ? range.lo : range.mid;
  return isNum(v) ? v : (isNum(range.mid) ? range.mid : null);
}

// ---- rent cap hint ---------------------------------------------------------
// true when the rent excluding charges is at or under the legal Pinel/LLI cap (+ tolerance). When only the
// rent with charges is known it is compared instead (it is >= the rent without charges, so no false hint).
export function capHint(l, s) {
  if (deal.isSale(l) || !l.cap || !isNum(l.cap.max_hc)) return false;
  const rent = isNum(l.rent_hc) ? l.rent_hc : (l.rent_basis === 'cc' ? l.rent : null);
  if (!isNum(rent)) return false;
  return rent <= l.cap.max_hc * (1 + s.capped.tolerance_pct / 100);
}

// ---- derived facts shared by the scoring, the cards and the detail ------------
// Monthly cost. total = the backend's total (rent + charges + estimated energy) when it gives one, else the rent
// with the energy when known. `complete` only when charges and energy are both in the total.
// Rent WITH charges, wherever one is needed (rent cut, "Loyer CC" filter and sort, rent per m², cost): the stated
// one; else, for a rent stated without charges and no amount of charges, the backend's estimate (`estimated`: true);
// null when only a bare rent without charges is known.
export function rentCCOf(l) {
  if (isNum(l.rent_cc)) return { value: l.rent_cc, estimated: false };
  if (l.rent_basis !== 'hc' && isNum(l.rent)) return { value: l.rent, estimated: false };
  if (isNum(l.rent_cc_estimate)) return { value: l.rent_cc_estimate, estimated: true };
  return { value: null, estimated: false };
}
// The rent the cuts and the cost fall back on: with charges when known or estimated, else the bare rent as before.
const rentOf = l => (l.rent_basis !== 'hc' && isNum(l.rent) ? l.rent : rentCCOf(l).value ?? (isNum(l.rent) ? l.rent : null));
// With the effective formula `s` of a household whose criterion energy_cost is off: cost = rent + charges.
// A SALE (lot H, l.deal 'buy'): deal.buyCost with the household's finance ({total, price, loan, …, complete, missing}),
// plus kind 'buy', rent null; total null while the rate is not entered.
export function costOf(l, s) {
  if (deal.isSale(l)) return { ...deal.buyCost(l, s && s._finance, s), kind: 'buy', basis: 'sale', rent: null };
  const rent = rentOf(l);
  if (isOff(s, 'energy_cost')) return { total: rent, rent, energy: null, basis: l.rent_basis || null, complete: rent != null && l.rent_basis !== 'hc', noEnergy: true };
  const energy = isNum(l.energy_cost_month) ? l.energy_cost_month : null;
  const total = isNum(l.total_cost_month) ? l.total_cost_month : rent != null ? rent + (energy ?? 0) : null;
  return { total, rent, energy, basis: l.rent_basis || null,
    complete: total != null && energy != null && l.rent_basis !== 'hc' && l.total_cost_complete !== false };
}
// Stated and effective surface; `used` is what the Surface criterion reads.
export function surfaceOf(l) {
  const stated = isNum(l.surface) ? l.surface : null, eff = isNum(l.surface_eff) ? l.surface_eff : null;
  return { stated, eff, used: eff ?? stated, differs: eff != null && stated != null && Math.round(eff) !== Math.round(stated) };
}
// Outdoor space. The backend object when present, else the listing's own balcony / terrace fields.
// known=false: nothing says whether there is one (no backend object, no listing field). The backend's object with
// kind null means "none found in the listing": counted as none. A loggia alone is not an exterior.
export function outdoorOf(l) {
  const o = l.outdoor;
  if (o && typeof o === 'object') {
    const kind = ['jardin', 'terrasse', 'balcon'].includes(o.kind) ? o.kind : o.kind == null && l.terrace === true ? 'terrasse' : o.kind == null && l.balcony === true ? 'balcon' : null;
    return { known: true, kind, loggia: o.kind === 'loggia', m2: isNum(o.m2) ? o.m2 : null, ground: o.ground_floor === true,
      private: o.private === true, enclosed: o.enclosed === true, catSafe: !!kind && o.cat_safe === true };
  }
  const base = { loggia: false, m2: null, ground: false, private: false, enclosed: false, catSafe: false };
  if (l.terrace === true) return { known: true, kind: 'terrasse', ...base };
  if (l.balcony === true) return { known: true, kind: 'balcon', ...base };
  if (l.terrace === false && l.balcony === false) return { known: true, kind: null, ...base };
  return { known: false, kind: null, ...base };
}
// Room layout as a checklist: state true (✓) / false (✗) / null (non précisé), the value counted and its share.
export function layoutChecks(l, s) {
  const y = (l.layout && typeof l.layout === 'object') ? l.layout : {}, p = s.layout;
  const tri = v => (v === true ? true : v === false ? false : null);
  const val = st => (st === true ? 1 : st === false ? 0 : p.unknown);
  const m2 = v => (isNum(v) ? `${Math.round(v)} m²` : null);
  const beds = isNum(y.bedroom_count) ? y.bedroom_count : isNum(l.bedrooms) ? l.bedrooms : null;
  // the bedroom: satisfied unless its stated area is under the threshold (main_bedroom_ok from the AI is not read: noise)
  const bm2 = isNum(y.main_bedroom_m2) ? y.main_bedroom_m2 : null, minB = isNum(p.bedroom_min) ? p.bedroom_min : DEFAULTS.layout.bedroom_min;
  const small = bm2 != null && bm2 < minB, cupboard = tri(y.bedroom_cupboard);
  // the living room: a note that rises with its area; unknown = neutral
  const lm2 = isNum(y.living_m2) ? y.living_m2 : null, lz = isNum(p.living_zero) ? p.living_zero : DEFAULTS.layout.living_zero, lf = isNum(p.living_full) ? p.living_full : DEFAULTS.layout.living_full;
  const unk = isNum(p.unknown) ? p.unknown : DEFAULTS.layout.unknown;
  let office = tri(y.office_room), officeNote = null;
  if (office === null && beds !== null) { office = beds >= 2; officeNote = `déduit du nombre de chambres (${beds})`; }
  const wc = tri(y.wc_separate), lv = lm2 == null ? unk : rising(lm2, lz, lf);
  const nb = v => String(v).replace('.', ',');
  const noOffice = isOff(s, 'office');                 // criterion off: the point is left out, its share goes to the others
  return [
    // presumed: nothing known about the bedroom (counted as satisfied all the same)
    { key: 'bedroom', short: 'chambre', label: 'Chambre principale', state: !small, presumed: bm2 == null && cupboard === null, share: p.bedroom,
      value: small ? 0 : cupboard === true ? 1 : p.no_cupboard,
      note: [small ? `${nb(Math.round(bm2 * 10) / 10)} m², moins de ${nb(minB)} m²` : bm2 != null ? m2(bm2) : 'surface non précisée, comptée comme suffisante',
        cupboard === true ? 'avec placard' : cupboard === false ? 'sans placard' : null].filter(Boolean).join(', ') },
    noOffice ? null : { key: 'office', short: 'bureau', label: 'Deuxième pièce pour un bureau', state: office, share: p.office, value: val(office), note: officeNote },
    // state: true from living_full m², false up to living_zero, 'partial' in between (its note rises with the area)
    { key: 'living', short: 'séjour', label: 'Grand séjour', state: lm2 == null ? null : lm2 >= lf ? true : lm2 <= lz ? false : 'partial', share: p.living, value: lv,
      m2: lm2, note: lm2 != null ? `séjour de ${Math.round(lm2)} m²` : null },
    { key: 'wc', short: 'WC séparés', label: 'WC séparés de la salle de bain', state: wc, share: p.wc, value: val(wc),
      note: isNum(y.wc_count) && y.wc_count > 1 ? `${y.wc_count} WC` : null },
  ].filter(Boolean);
}

// Esthétique without a note of interior photos (aesthetic.basis): what the estimate rests on, as shown beside the note
export const AESTHETIC_BASIS = { partiel: "estimée d'après le texte (aucune photo de l'intérieur)", texte: "estimée d'après le texte", regle: "estimée d'après l'année, l'état et le DPE" };
// Features a like or a dislike can bear on: true / false, null when the listing does not say.
export const LIKES = [['ground_floor', 'rez-de-chaussée sans jardin'], ['top_floor', 'dernier étage'], ['high_floor', 'étage élevé (4e ou plus)'], ['cellar', 'cave'], ['tiles', 'carrelage dans les pièces de vie']];
export function featuresOf(l) {
  const floor = isNum(l.floor) ? l.floor : null, od = outdoorOf(l), ae = l.aesthetic || {};
  // tiles: the floor of the living areas (aesthetic.floor); a wood-look floor known without its kind is not tiles
  return { tiles: ae.floor ? ae.floor === 'carrelage' : ae.parquet === 'yes' ? false : null, ground_floor: floor == null ? null : floor === 0 && od.kind !== 'jardin', top_floor: l.summer && typeof l.summer.top_floor === 'boolean' ? l.summer.top_floor : null,
    high_floor: floor == null ? null : floor >= 4, cellar: typeof l.cellar === 'boolean' ? l.cellar : null };
}

// ---- hard cuts -------------------------------------------------------------
// Unknown values never cut. Returns {cuts: [reason...], flags: [flag...]}.
export function hardCuts(l, s) {
  const c = s.cuts, cuts = [], flags = [], sale = deal.isSale(l);
  if (sale) saleCuts(l, c, cuts);
  const rent = sale ? null : rentOf(l), about = rentCCOf(l).estimated ? 'estimé ' : '';
  if (c.rent.on && isNum(rent) && rent > c.rent.max) cuts.push(`loyer ${about}${Math.round(rent)} € > ${c.rent.max} €`);
  if (c.surface.on && isNum(l.surface) && l.surface < c.surface.min) cuts.push(`surface ${l.surface} m² < ${c.surface.min} m²`);
  if (c.rooms.on && isNum(l.rooms) && l.rooms < c.rooms.min) cuts.push(`${l.rooms} pièce${l.rooms > 1 ? 's' : ''} < ${c.rooms.min}`);
  if (!sale && c.furnished.on && l.furnished === true) cuts.push('meublé');
  const es = employerCut(l, s);
  if (es) cuts.push(es);
  if (c.ppm.on && isNum(rent) && isNum(l.surface) && l.surface > 0 && rent / l.surface < c.ppm.min) cuts.push(`${(rent / l.surface).toFixed(1).replace('.', ',')} €/m² < ${c.ppm.min} €/m² (chambre en colocation ?)`);
  // one cut per destination of role score or cut (§6.4); a value not computed yet or being recomputed never cuts
  for (const d of destsOf(s)) {
    const dc = c[d.id];
    if (d.role === 'info' || !dc || !dc.on) continue;
    const v = destValue(l, d);
    if (!v || v.stale || v.missing) continue;
    if (d.mode === 'transit') {
      let m;
      if (d.id === 'paris' && v.legacy) {                // the seed's transit destination: journey, else the hubs model
        if (!l.paris.complete) continue;
        m = parisOptions(l, s).map(o => o.minutes);
      } else {
        const dd = v.door ? doorFrom(v.door, s[d.id] || destDefaults('transit')) : null;
        if (!dd) continue;
        m = [dd.min];
      }
      if (!m.length) cuts.push('aucune gare à portée');
      else if (Math.min(...m) > dc.max) cuts.push(`${d.label || 'transports'} en ${Math.round(Math.min(...m))} min > ${dc.max} min`);
      continue;
    }
    const t = isNum(v.mid) ? v.mid : null;
    if (t == null) continue;
    const near = v.estimate && Math.abs(t - dc.max) <= (isNum(dc.margin) ? dc.margin : 0);
    if (near) flags.push(d.label ? `trajet incertain vers ${d.label}` : 'trajet incertain');
    else if (t > dc.max) cuts.push(`trajet ${d.label ? `vers ${d.label} ` : ''}${Math.round(t)} min > ${dc.max} min`);
  }
  // optional cuts (off by default), proposed by the Questions page; an unknown value never cuts
  if (c.parking && c.parking.on && l.parking === 'no') cuts.push('pas de parking');
  if (c.outdoor && c.outdoor.on) { const o = outdoorOf(l); if (o.known && !o.kind) cuts.push("pas d'extérieur mentionné"); }
  const y = l.layout || {};
  if (c.wc && c.wc.on && y.wc_separate === false) cuts.push('WC non séparés');
  const officeCheck = c.office && c.office.on ? layoutChecks(l, s).find(k => k.key === 'office') : null;
  if (officeCheck && officeCheck.state === false) cuts.push('pas de pièce pour un bureau');
  const sm = l.area && l.area.supermarket;
  if (c.supermarket && c.supermarket.on && sm && sm.kind !== 'superette' && isNum(sm.walk_min) && sm.walk_min > c.supermarket.max) cuts.push(`supermarché à ${Math.round(sm.walk_min)} min > ${c.supermarket.max} min`);
  const ft = featuresOf(l);
  for (const [k, label] of LIKES) if (c[k] && c[k].on && ft[k] === true) cuts.push(label);
  custom.cuts(l, s, cuts, flags);
  return { cuts, flags };
}

// The cuts of a SALE (lot H §11.2.1): price, price per m², kind of sale. "prix 360 000 € > 350 000 €".
function saleCuts(l, c, cuts) {
  const p = c.price, pm = c.price_m2, sk = c.sale_kind, m2 = deal.priceM2Of(l);
  if (p && p.on && isNum(p.max) && p.max > 0 && isNum(l.price) && l.price > p.max) cuts.push(`prix ${deal.euros(l.price)} > ${deal.euros(p.max)}`);
  if (pm && pm.on && isNum(pm.max) && pm.max > 0 && m2 != null && m2 > pm.max) cuts.push(`prix au m² ${deal.eurosM2(m2)} > ${deal.eurosM2(pm.max)}`);
  const kind = deal.SALE_KIND_LABEL[l.sale_kind];
  if (sk && sk.on && kind) { const why = l.sale_kind_reason ? String(l.sale_kind_reason).slice(0, 200) : ''; cuts.push(why ? `${kind} : ${why}` : kind); }
}

// ---- sub-scores ------------------------------------------------------------
const fmtMin = v => (Math.round(v * 10) / 10).toString().replace('.', ',');

export const HUB_SHORT = { 'Châtelet-les-Halles': 'Châtelet', 'La Défense': 'La Défense', 'Charles de Gaulle-Étoile': 'Étoile', 'Auber/Saint-Lazare': 'Saint-Lazare', 'Gare du Nord': 'Gare du Nord' };
// Minutes of one hub option for the chosen period (offpeak | peak | average) and end of the range.
function hubMinutes(modeData, period, rangeMode) {
  if (!modeData) return null;
  const one = o => (o ? pick(o.min, rangeMode) : null);
  if (period === 'average') { const a = one(modeData.offpeak), b = one(modeData.peak); return isNum(a) && isNum(b) ? (a + b) / 2 : null; }
  return one(modeData[period] || null);
}
// Door-to-Paris minutes of a listing for an access mode: the average over the destinations, weighted as set.
// null when a weighted destination cannot be reached that way.
export function parisMinutes(l, s, mode) {
  const hubs = l.paris && l.paris.hubs; if (!hubs) return null;
  let sum = 0, wsum = 0;
  for (const [hub, w] of Object.entries(s.paris.hubs)) {
    if (!(w > 0)) continue;
    const m = hubMinutes(hubs[hub] && hubs[hub][mode], s.paris.period, s.range);
    if (!isNum(m)) return null;
    sum += w * m; wsum += w;
  }
  return wsum > 0 ? sum / wsum : null;
}
// The option to show: the one of the destination with the largest weight, for a mode.
export function parisOption(l, s, mode) {
  const hubs = l.paris && l.paris.hubs; if (!hubs) return null;
  const hub = Object.entries(s.paris.hubs).filter(e => e[1] > 0).sort((a, b) => b[1] - a[1]).map(e => e[0])[0];
  const md = hub && hubs[hub] && hubs[hub][mode]; if (!md) return null;
  const opt = md[s.paris.period === 'peak' ? 'peak' : 'offpeak'];
  return opt ? { hub, ...opt } : null;
}
export function parisOptions(l, s) {
  const p = s.paris, out = [];
  const d = doorOf(l, s);              // computed door-to-door journey to the destination: replaces the station model below
  if (d) {
    const note = m => curveAt(p.curve, m) ?? falling(m, p.full, p.zero);
    out.push({ mode: 'walk', minutes: d.min, sub: note(p.bus_penalty === false ? d.min : d.scored), option: doorOption(d, 'walk'), label: `${fmtMin(Math.round(d.min))} min à pied${d.bus ? ' avec bus' : ''}` });
    return out;
  }
  for (const [mode, factor, word] of [['walk', 1, 'à pied'], ['bike', p.bike_factor, 'à vélo']]) {
    const m = parisMinutes(l, s, mode);
    if (!isNum(m)) continue;
    out.push({ mode, minutes: m, sub: (curveAt(p.curve, m) ?? falling(m, p.full, p.zero)) * factor, option: parisOption(l, s, mode), label: `${fmtMin(Math.round(m))} min ${word}` });
  }
  return out;
}

// The value of a destination for a listing (§6.3): l.dest[id], else for the main destination of its mode the aliases
// l.drive and l.paris. {missing: true}: not computed yet; {stale: true}: being recomputed; null: nothing known.
// `legacy`: the seed's transit destination `paris`, read from l.paris (door-to-door journey, else the hubs model).
export function destValue(l, d) {
  if (!l || !d) return null;
  const all = l.dest;
  if (all && typeof all === 'object' && Object.prototype.hasOwnProperty.call(all, d.id)) {
    const v = all[d.id];
    // §6.4: the hubs model stays the fallback of `paris` while its door-to-door journey is absent (not computed yet)
    if (v == null || typeof v !== 'object') return d.id === 'paris' && d.mode === 'transit' && l.paris ? { legacy: true, door: l.paris.door || null, complete: !!l.paris.complete } : { missing: true };
    if (v.stale) return { stale: true };
    return d.id === 'paris' && d.mode === 'transit' && l.paris ? { ...v, legacy: true } : v;
  }
  if (!d.primary) return null;
  if (d.mode === 'transit') {
    if (!l.paris) return null;
    return d.id === 'paris' ? { legacy: true, door: l.paris.door || null, complete: !!l.paris.complete }
      : l.paris.door ? { door: l.paris.door, complete: !!l.paris.complete } : null;
  }
  return d.mode === 'drive' ? (l.drive || null) : null;
}
// The note of one destination: drive and bike from the minutes (central value), transit from the door-to-door journey.
function destSub(l, s, d) {
  const v = destValue(l, d), p = s[d.id] || destDefaults(d.mode);
  const unknownNote = d.mode === 'transit' ? (isNum(p.unknown) ? p.unknown : 0.3) : 0;
  if (v && v.stale) return { sub: unknownNote, raw: 'recalcul en cours', unknown: true, stale: true, options: [] };
  if (d.mode === 'transit') {
    if (v && v.legacy) {
      // the seed's transit destination: the journey; else the station model of the region's hubs
      if (!l.paris.complete && !doorOf(l, s)) return { sub: s.paris.unknown, raw: 'inconnu (hors des gares recensées)', unknown: true, options: [] };
      const opts = parisOptions(l, s);
      if (!opts.length) return { sub: 0, raw: 'aucune gare à portée', options: [] };
      const best = opts.reduce((a, b) => (b.sub > a.sub ? b : a));
      const names = d.label || Object.entries(s.paris.hubs).filter(e => e[1] > 0).map(e => HUB_SHORT[e[0]] || e[0]).join(', ');
      return { sub: best.sub, raw: `${names} en ${best.label}`, options: opts, best };
    }
    const dd = v && v.door ? doorFrom(v.door, p) : null;
    if (!dd) return { sub: unknownNote, raw: 'inconnu', unknown: true, options: [] };
    const m = p.bus_penalty === false ? dd.min : dd.scored;
    const opt = { mode: 'walk', minutes: dd.min, sub: curveAt(p.curve, m) ?? falling(m, p.full, p.zero),
      option: doorOption(dd, 'walk', d.label), label: `${fmtMin(Math.round(dd.min))} min à pied${dd.bus ? ' avec bus' : ''}` };
    return { sub: opt.sub, raw: `${d.label || 'destination'} en ${opt.label}`, options: [opt], best: opt };
  }
  const t = v && !v.missing && isNum(v.mid) ? v.mid : null;
  if (t == null) return { sub: 0, raw: 'inconnu', unknown: true };
  const sub = curveAt(p.curve, t) ?? (d.mode === 'bike' ? falling(t, p.full, p.zero) : driveCurve(t, p.plateau, p.exponent));
  return { sub, raw: `${fmtMin(t)} min (estimé)` };
}

export function subScores(l, s) {
  const r = {};
  // Destinations (one criterion each, §6.4)
  for (const d of destsOf(s)) if (d.role === 'score') r[d.id] = destSub(l, s, d);
  // Coût total: rent + charges + estimated energy; the rent alone while the energy is unknown
  const co = costOf(l, s);
  if (co.kind === 'buy') r.cost = saleCost(l, s, co);
  else if (co.total == null) r.cost = { sub: 0, raw: 'inconnu', unknown: true };
  else {
    const e = n => `${Math.round(n)} €`;
    const raw = co.energy != null ? `${e(co.total)} par mois, dont énergie estimée ${e(co.energy)}${rentCCOf(l).estimated ? ', charges estimées' : co.basis === 'hc' ? ', charges inconnues' : ''}`
      : `${e(co.total)} ${rentCCOf(l).estimated ? 'avec des charges estimées, énergie inconnue' : co.basis === 'hc' ? 'hors charges, charges et énergie inconnues' : 'charges comprises, énergie inconnue'}`;
    r.cost = { sub: curveAt(s.cost.curve, co.total) ?? falling(co.total, s.cost.full, s.cost.zero), raw, incomplete: !co.complete };
  }
  // Surface utile
  const sf0 = surfaceOf(l);
  r.surface = sf0.used != null
    ? { sub: curveAt(s.surface.curve, sf0.used) ?? rising(sf0.used, s.surface.zero, s.surface.full), raw: sf0.differs ? `${Math.round(sf0.eff)} m² utiles sur ${Math.round(sf0.stated)} m²` : sf0.eff != null ? `${Math.round(sf0.eff)} m² utiles` : `${sf0.stated} m² annoncés` }
    : { sub: 0, raw: 'inconnue', unknown: true };
  // Agencement: weighted checklist, unknown points neutral; nothing known at all (the bedroom only presumed) = neutral note
  const checks = layoutChecks(l, s), share = c => (isNum(c.share) ? Math.max(0, c.share) : 0), shares = checks.reduce((a, c) => a + share(c), 0);
  const allUnknown = checks.every(c => c.state === null || c.presumed), lu = isNum(s.layout.unknown) ? s.layout.unknown : DEFAULTS.layout.unknown;
  const mark = c => (c.state === true ? '✓' : c.state === false ? '✗' : c.state === 'partial' ? '≈' : '?');
  r.layout = { sub: allUnknown ? lu : shares > 0 ? checks.reduce((a, c) => a + share(c) * c.value, 0) / shares : 0,
    raw: allUnknown ? 'non précisé' : checks.map(c => `${mark(c)} ${c.key === 'living' && c.m2 != null ? `séjour ${Math.round(c.m2)} m²` : c.short}`).join(', '), unknown: allUnknown, checks };
  // Parking
  const pk = { yes: [1, 'oui'], no: [0, 'non'], optional: [s.parking.optional, 'en option / supplément'], nearby: [s.parking.nearby, 'dans la rue seulement'] }[l.parking];
  r.parking = pk ? { sub: pk[0], raw: pk[1] } : { sub: s.parking.unknown, raw: 'inconnu', unknown: true };
  // Confort d'été
  const su = l.summer || {}, sp = s.summer;
  if (su.ac === true) r.summer = { sub: 1, raw: su.ac_kind === 'pac_reversible' ? 'PAC réversible' : 'climatisation' };
  else {
    const letter = l.dpe && sp.dpe[l.dpe] != null ? l.dpe : null;
    let v = letter ? sp.dpe[letter] : sp.dpe.unknown;
    const parts = [letter ? `DPE ${letter}` : 'DPE inconnu'];
    if (su.top_floor === true) { v += sp.top_floor; parts.push('dernier étage'); }
    if (su.through === true) { v += sp.through; parts.push('traversant'); }
    if (su.shutters === true) { v += sp.shutters; parts.push('volets'); }
    r.summer = { sub: clamp(v, 0, sp.max), raw: parts.join(', '), unknown: !letter };
  }
  // Extérieur
  const od = outdoorOf(l), op = s.outdoor;
  if (!od.known) r.outdoor = { sub: op.unknown, raw: 'non précisé', unknown: true };
  else if (!od.kind) r.outdoor = { sub: 0, raw: od.loggia ? 'loggia seule, comptée dans la surface' : 'aucun mentionné' };
  else {
    const size = od.m2 != null ? ` de ${Math.round(od.m2)} m²` : '';
    r.outdoor = od.catSafe && !isOff(s, 'pets') ? { sub: op.cat_safe, raw: `${od.kind}${size}${od.ground ? ' en rez-de-chaussée' : ''}, clos et sûr pour un animal`, catSafe: true }
      : { sub: { jardin: op.garden, terrasse: op.terrace, balcon: op.balcony }[od.kind], raw: `${od.kind}${size}` };
  }
  // Loyer plafonné (never for a sale: the line is dropped)
  const kind = l.capped ? l.capped.kind : null;
  const hint = capHint(l, s);
  if (co.kind === 'buy') { /* no rent cap on a sale */ }
  else if (kind === 'intermediate' || kind === 'mention') r.capped = { sub: 1, raw: kind === 'intermediate' ? 'logement intermédiaire' : 'mention dans le texte' };
  else if (hint) r.capped = { sub: s.capped.hint, raw: 'loyer sous le plafond (indice)' };
  else r.capped = { sub: 0, raw: l.cap ? 'non' : 'non (zone ou surface inconnue)' };
  // Esthétique: the note of the interior photos, or (aesthetic.basis) an estimate made without them: by the AI from
  // the text / the exterior pictures, or by the backend rule (year, state, DPE) for a listing the AI has not read
  const a = l.aesthetic || {}, ap = s.aesthetic, yr = l.year_built;
  // basis 'programme': the note of the residence, shared by the lots of one new-build programme (aesthetic.lots of them)
  if (isNum(a.score) && a.basis === 'programme') { const how = `d'après la résidence (${isNum(a.lots) ? a.lots : 2} lots)`; r.aesthetic = { sub: clamp(a.score), raw: `${how}, ${Math.round(a.score * 100)} %`, how, programme: true }; }
  else if (isNum(a.score)) r.aesthetic = AESTHETIC_BASIS[a.basis] ? { sub: clamp(a.score), raw: `${AESTHETIC_BASIS[a.basis]}, ${Math.round(a.score * 100)} %`, estimated: a.basis, how: AESTHETIC_BASIS[a.basis] }
    : { sub: clamp(a.score), raw: `note photos ${Math.round(a.score * 100)} %` };
  else {
    const reno = a.renovated_or_recent === 'yes';
    const known = a.parquet != null || a.renovated_or_recent != null || isNum(yr);
    let v = ap.base; const parts = [];
    if (a.parquet === 'yes') { v += ap.parquet; parts.push('parquet ou stratifié'); }
    if ((isNum(yr) && yr >= ap.recent_year) || reno) { v += ap.recent; parts.push(reno ? 'rénové ou récent' : `construit en ${yr}`); }
    else if (isNum(yr) && yr < ap.old_year) { v += ap.old; parts.push(`construit en ${yr}`); }
    else if (isNum(yr)) parts.push(`construit en ${yr}`);
    if (a.parquet === 'no') parts.push('ni parquet ni stratifié');
    r.aesthetic = known ? { sub: clamp(v), raw: parts.join(', ') || 'rien de notable' }
      : { sub: ap.base, raw: 'non évalué', unknown: true };
  }
  // Quartier: sécurité, supermarché, pharmacie ("non évalué" = neutral note while the data is missing)
  const ar = l.area || {}, sf = ar.safety || {}, ss = s.safety;
  const ratioSub = c => (c && isNum(c.ratio) ? falling(c.ratio, ss.good, ss.bad) : null);
  const sv = ratioSub(sf.violence), sb = ratioSub(sf.property);
  if (sv == null && sb == null) r.safety = { sub: ss.unknown, raw: 'non évalué', unknown: true };
  else {
    const v = sv != null && sb != null ? ss.w_violence * sv + (1 - ss.w_violence) * sb : (sv ?? sb);
    r.safety = { sub: clamp(v), raw: [bandWords(sf.violence) ? `violences : ${bandWords(sf.violence)}` : null, bandWords(sf.property) ? `atteintes aux biens : ${bandWords(sf.property)}` : null].filter(Boolean).join(' ; ') || 'chiffres de la commune' };
  }
  const shopNote = m => curveAt(s.supermarket.curve, m) ?? falling(m, s.supermarket.full, s.supermarket.zero);
  const market = ar.supermarket && isNum(ar.supermarket.walk_min) && ar.supermarket.kind !== 'superette' ? shopNote(ar.supermarket.walk_min) : null;
  const ette = [ar.superette, ar.supermarket && ar.supermarket.kind === 'superette' ? ar.supermarket : null].filter(x => x && isNum(x.walk_min)).map(x => shopNote(x.walk_min) * s.supermarket.superette);
  if (market == null && !ette.length) r.supermarket = { sub: s.supermarket.unknown, raw: 'non évalué', unknown: true };
  else {
    const best = Math.max(market ?? 0, ...ette), isMarket = market != null && market >= best;
    const m = isMarket ? ar.supermarket.walk_min : Math.min(...[ar.superette, ar.supermarket && ar.supermarket.kind === 'superette' ? ar.supermarket : null].filter(x => x && isNum(x.walk_min)).map(x => x.walk_min));
    r.supermarket = { sub: best, raw: `${isMarket ? 'supermarché' : 'supérette'} à ${fmtMin(Math.round(m))} min à pied` };
  }
  r.pharmacy = ar.pharmacy && isNum(ar.pharmacy.walk_min) ? { sub: curveAt(s.pharmacy.curve, ar.pharmacy.walk_min) ?? falling(ar.pharmacy.walk_min, s.pharmacy.full, s.pharmacy.zero), raw: `à ${fmtMin(Math.round(ar.pharmacy.walk_min))} min à pied` }
    : { sub: s.pharmacy.unknown, raw: 'non évalué', unknown: true };
  custom.subs(l, s, r);
  return r;
}

// "Coût par mois estimé" of a sale (§11.2.3). Rate entered: the monthly cost on the scale `cost_buy` of the effective
// formula (unknown when there is none: price_max not entered). No rate: the PRICE, 1 at half of price_max, 0 at price_max
// (thresholds, else the price cut of the formula), said so in the text. Neither: unknown, with the reason.
function saleCost(l, s, co) {
  if (co.price == null) return { sub: 0, raw: 'prix inconnu', unknown: true };
  if (co.total != null) {
    const pb = deal.priceBlock(l, s), cb = s.cost_buy || null;
    const sub = cb ? curveAt(cb.curve, co.total) ?? (isNum(cb.full) && isNum(cb.zero) ? falling(co.total, cb.full, cb.zero) : null) : null;
    if (sub == null) return { sub: 0, raw: `${pb.main}, non noté : prix maximal non saisi`, unknown: true };
    return { sub, raw: `${pb.main} (${pb.sub})`, incomplete: !co.complete };
  }
  const max = isNum(s._priceMax) && s._priceMax > 0 ? s._priceMax : s.cuts.price && isNum(s.cuts.price.max) && s.cuts.price.max > 0 ? s.cuts.price.max : null;
  if (max == null) return { sub: 0, raw: "inconnu : taux d'emprunt et prix maximal non saisis", unknown: true };
  return { sub: deal.priceNote(co.price, max), raw: `${deal.euros(co.price)}, ${deal.WORDS.buy.rateMissing}`, incomplete: true, priceBased: true };
}

// ---- total -----------------------------------------------------------------
export function score(l, settings) {
  const s = settings || DEFAULTS;
  const subs = subScores(l, s);
  const { cuts, flags } = hardCuts(l, s);
  const crit = criteriaOf(s).filter(([k]) => subs[k]);
  let wsum = 0;
  for (const [k] of crit) wsum += Math.max(0, +s.weights[k] || 0);
  let total = 0;
  const lines = crit.map(([key, label]) => {
    const w = Math.max(0, +s.weights[key] || 0);
    const sub = clamp(subs[key].sub ?? 0);
    const contribution = wsum > 0 ? (w * sub / wsum) * 100 : 0;
    total += contribution;
    return { key, label, raw: subs[key].raw, sub, weight: w, contribution, unknown: !!subs[key].unknown, options: subs[key].options, best: subs[key].best };
  });
  // likes and dislikes: points on top of (or off) the weighted note, kept within 0..100
  const ft = featuresOf(l), likes = LIKES.map(([key, label]) => ({ key, label, points: ft[key] === true && s.likes ? +s.likes[key] || 0 : 0 })).filter(x => x.points);
  likes.push(...custom.likes(l, s));                  // household criteria of mode "like" (docs/ARCHITECTURE-K.md §12.2.7)
  const withLikes = clamp(total + likes.reduce((a, x) => a + x.points, 0), 0, 100);
  return { score: withLikes, base: total, likes, cut: cuts.length > 0, cuts, flags, lines, capHint: capHint(l, s), subs, unrated: custom.unrated(l, s) };
}

// Sort helper: not-cut first, then by score, ties by key for a stable order.
export function rank(items) {
  return items.slice().sort((a, b) => (a.result.cut - b.result.cut) || (b.result.score - a.result.score) || (a.key < b.key ? -1 : 1));
}

// "chambre en colocation ?" warning. room_only (read from the text by the backend): true = only a room is rented,
// false = the whole dwelling, null = unclear. A plain mention of flat-sharing ("idéal famille ou colocation") only
// counts while room_only is unknown; room_only === false always clears the warning.
export function roomOnlyFlag(l) {
  if (deal.isSale(l)) return false;                  // a sale is never a room in a shared flat
  if (l.room_only === true) return true;
  if (l.room_only === false) return false;
  return l.flat_sharing === 'yes';
}

// "demande de location ?" badge: the backend could not tell whether the ad offers a dwelling or is the ad of someone
// looking for one (ad_kind 'unknown-suspect'; absent or null = an offer). The ads known to be demands never reach the page.
// ---- housing reserved through Action Logement (backend features/employer.py) ----------------------------------
// l.employer_scheme: 'reserved' | 'probable' | absent; l.employer_scheme_reason: the sentence of the ad, quoted.
export const EMPLOYER_LABEL = { reserved: 'réservé Action Logement', probable: 'barème Foncière Logement' };
export function employerLabel(l) {
  if (!l || deal.isSale(l) || !EMPLOYER_LABEL[l.employer_scheme]) return null;
  // "probable" also covers a bare "réservé aux salariés": named after Foncière Logement only when the sentence says so
  return l.employer_scheme === 'probable' && l.employer_scheme_reason && !/fonci[èeê]re/i.test(l.employer_scheme_reason) ? 'réservé aux salariés ?' : EMPLOYER_LABEL[l.employer_scheme];
}
// The reason of the cut, or null: the label and the quoted sentence ("réservé Action Logement : « … »").
export function employerCut(l, s) {
  const c = (s || DEFAULTS).cuts, k = l && !deal.isSale(l) && l.employer_scheme;
  const on = k === 'reserved' ? c.employer && c.employer.on : k === 'probable' ? c.employer_probable && c.employer_probable.on : false;
  if (!on) return null;
  const why = l.employer_scheme_reason ? String(l.employer_scheme_reason).slice(0, 200) : '';
  return why ? `${employerLabel(l)} : ${why}` : employerLabel(l);
}
export const WANTED_BADGE = 'demande de location ?';
export function wantedSuspect(l) {
  return !!l && l.ad_kind === 'unknown-suspect';
}
