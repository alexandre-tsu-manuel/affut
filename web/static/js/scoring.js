// Scoring of a listing: ONE pure module shared by the page and by the tests (node --test).
// No DOM, no network, no dates: score(listing, settings) -> {score, cut, cuts, flags, lines, capHint}.
// Fields the backend does not give yet (energy cost, outdoor) are null: every reader here falls back on what is known
// and never treats an unknown as a "no".
// No taste of any household lives here: the scored lines are facts (cost, surface,
// journeys, parking, outdoor, neighbourhood) read through curves each member sets. A household's own criteria come
// from custom.js. The defaults below are neutral round numbers; defaultsFor() derives them from the household's budget.
// A listing has the dashboard shape produced by dash/adapter.py.
// The household (GET api/household: destinations, thresholds, criteria registry) shapes the formula through
// effective(settings, household): one criterion per destination (docs/ARCHITECTURE.md §6.1), the criteria the household
// turned off removed and the others renormalised (§9.1). The stored formula is never modified.

import { doorOf, doorFrom, doorOption, regionHubs, doorHub, hubShort } from './journey.js';
import { t, num, money, getLang } from './i18n.js';
// Hooks: custom criteria (custom.js, §9.3) and rent or buy (deal.js, §10).
// Neutral while the household has no custom criterion and rents: the notes stay those of before, exactly.
import * as custom from './custom.js';
import * as deal from './deal.js';                   // buy: cost, cuts and words by kind
// Neutral fallback of a formula without household: plain round numbers, no household's figures. With a household,
// defaultsFor() replaces the rent, surface and rooms cuts and the cost and surface notes by what its budget says, and
// the weights by those of its criteria registry (api/household).
export const DEFAULTS = Object.freeze({
  version: 6,
  range: 'pessimistic',            // which end of a min/max range of minutes: pessimistic | central | optimistic
  cuts: {
    // off without a budget: rent charges included (never the total cost: the energy part is an estimate), stated surface
    rent: { on: false, max: 1500 },
    surface: { on: false, min: 40 },
    rooms: { on: false, min: 2 },
    furnished: { on: true },
    drive: { on: true, max: 45, margin: 5 },
    ppm: { on: true, min: 9 },       // rent per m² too low to be a whole flat (room in a shared flat, data error)
    // Housing reserved to the staff of contributing employers (pack fr: Action Logement). On by default; the criterion
    // employer_reserved of the household turns both off (not active, or param `eligible`). `employer`: l.employer_scheme
    // 'reserved'; `employer_probable`: 'probable' (Foncière Logement's barème, where the condition may not be strict).
    employer: { on: true }, employer_probable: { on: true },
    // Off by default. The Questions page proposes them when an answer is "indispensable"; never switched on alone.
    // `drive` and `paris` are the cuts of the two destinations of the seed (§9.2: one cut per destination, `cuts[<id>]`).
    paris: { on: false, max: 45 }, parking: { on: false }, outdoor: { on: false }, supermarket: { on: false, max: 15 },
    ground_floor: { on: false }, top_floor: { on: false }, high_floor: { on: false },
    // Buy (§10.3): read for a SALE only (l.deal 'buy'), never for a rental, so a formula
    // that rents scores as before. max 0 = no amount yet: in buy, effective() takes thresholds.price_max. sale_kind on
    // by default: life annuity (viager), sold with a tenant, bare ownership, auctions and sales of shares are cut (a plain or unknown kind passes).
    price: { on: false, max: 0 }, price_m2: { on: false, max: 0 }, sale_kind: { on: true },
  },
  // Out of 100, the same for every line (neutral). With a household: the weights of its registry (defaultsFor); then
  // the weights derived from the answers of the Questions page once they exist.
  weights: { drive: 10, paris: 10, cost: 10, surface: 10, parking: 10, outdoor: 10, capped: 10, safety: 10, supermarket: 10, pharmacy: 10 },
  // `curve` (optional, on drive, paris, surface, supermarket and pharmacy): [[x, note 0..1], ...] by increasing x, straight lines
  // between the points, flat outside. Set by the Questions page from the answers; null = the parameters beside it.
  drive: { plateau: 10, exponent: 2, curve: null },
  // The transit destination of the seed (id `paris`): door-to-destination minutes on any line (walk + wait + ride +
  // transfer), off-peak by default. 1 up to `full` minutes, 0 at `zero`; unknown = neutral-low.
  // With a computed door-to-door journey (l.paris.door, journey.js), the note is ALWAYS the journey on foot, buses and
  // every public transport allowed: the bike time is shown, never scored. `hubs` and `bike_factor`: the older station
  // model of the region's hubs (§6.2: a fallback for `paris` only, when the journey is missing). `hubs` is
  // { <hub name>: weight }: empty here (no region), filled by defaultsFor() from the region preset (region.hubs).
  // `access` is kept for stored formulas and is always 'walk' (mergeSettings and the server reset 'walk_bike').
  // `bus_penalty`: the minutes of a bus-dependent journey are counted with the backend's penalty (false: plain minutes).
  paris: { full: 25, zero: 60, curve: null, period: 'offpeak', bike_factor: 0.75, unknown: 0.3, access: 'walk', bus_penalty: true,
    // `wait`: which door-to-door time is displayed and scored. 'average' = the mean time of a rider who leaves without
    // looking at a timetable (average wait of every line included); 'planned' = the first leg timed with the timetable.
    wait: 'average',
    hubs: {} },
  // Coût total = rent + charges + estimated energy, per month. Linear between the two amounts: inside that range
  // one euro is always worth the same share of the note, which makes this criterion the currency of the Questions page.
  // Fallback 1000 to 2000 €; with a budget: COST_FULL and COST_ZERO times its rent_max (defaultsFor).
  cost: { full: 1000, zero: 2000, curve: null },
  // Likes and dislikes: points added to (or, negative, taken from) the note out of 100 of a listing that has the
  // feature (featuresOf). 0 = no effect. Set by the Questions page; an unknown feature never counts.
  likes: { ground_floor: 0, top_floor: 0, high_floor: 0, cellar: 0 },
  // Surface: the stated one. 0 at `zero` m² and below, 1 at `full` and above. Fallback 40 to 80 m²; with a budget: 0 at
  // its surface_min, 1 at SURFACE_FULL times it (defaultsFor).
  surface: { zero: 40, full: 80, curve: null },
  parking: { unknown: 0.4, optional: 0.7, nearby: 0.2 },
  // Extérieur: a small bonus. A loggia alone is not an exterior (it is counted in the surface).
  outdoor: { balcony: 0.5, terrace: 0.7, garden: 0.8, unknown: 0.2 },
  capped: { hint: 0.5, tolerance_pct: 3 },
  // Quartier. Sécurité: commune-level ratios to the regional average (1.0 = average), mostly violence against persons.
  safety: { good: 0.4, bad: 1.4, w_violence: 0.75, unknown: 0.5 },
  supermarket: { full: 5, zero: 20, curve: null, superette: 0.5, unknown: 0.5 },
  pharmacy: { full: 5, zero: 20, curve: null, unknown: 0.5 },
});

// The criteria of a formula without household (the seed's two destinations first). With a household, criteriaOf(s)
// gives the lines of the effective formula: its destinations, then these keys, less the criteria turned off.
export const CRITERIA = [
  ['drive', t('scoring.crit.drive')], ['paris', t('scoring.crit.paris')], ['cost', t('scoring.crit.cost')], ['surface', t('scoring.crit.surface')],
  ['parking', t('scoring.crit.parking')], ['outdoor', t('scoring.crit.outdoor')], ['capped', t('scoring.crit.capped')],
  ['safety', t('scoring.crit.safety')], ['supermarket', t('scoring.crit.supermarket')], ['pharmacy', t('scoring.crit.pharmacy')],
];
// Headings of the settings panel.
export const GROUPS = [[t('scoring.group.trips'), ['drive', 'paris']], [t('scoring.group.home'), ['surface', 'parking', 'outdoor']],
  [t('scoring.group.price'), ['cost', 'capped']], [t('scoring.group.area'), ['safety', 'supermarket', 'pharmacy']]];
const BASE_KEYS = ['cost', 'surface', 'parking', 'outdoor', 'capped', 'safety', 'supermarket', 'pharmacy'];
const LABEL = Object.fromEntries(CRITERIA);

// ---- destinations (§6.1) ------------------------------------------------------
// Curve parameters of a new destination, by mode. `drive` and `paris` of DEFAULTS are those of the seed.
export function destDefaults(mode) {
  if (mode === 'transit') return { full: 25, zero: 60, curve: null, period: 'offpeak', wait: 'average', bus_penalty: true, unknown: 0.3 };
  if (mode === 'bike') return { full: 10, zero: 40, curve: null };
  return { plateau: 10, exponent: 2, curve: null };
}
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
  if (!d.label) return LABEL[d.id] || t('scoring.journey');
  return `${d.label} ${['drive', 'transit', 'bike'].includes(d.mode) ? t(`scoring.modeWords.${d.mode}`) : ''}`.trim();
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
  return [[GROUPS[0][0], trips], ...GROUPS.slice(1).map(([g, ks]) => [g, ks.filter(k => keys.has(k))])].filter(g => g[1].length);
}

// ---- household → formula (§5.3, §6.1, §9.3) --------------------------------------
// The notes of the cost and of the surface, derived from the budget (§9.3):
// cost: 100 % at COST_FULL x rent_max (half of the budget, as the buy scale of deal.costScale), 0 at COST_ZERO x
// rent_max (a tenth above the budget: the rent cut leaves a margin for the charges and the energy). Rounded to 10 €.
// surface: 0 at surface_min (the smallest surface the household accepts), 100 % at SURFACE_FULL x surface_min (a
// quarter more). Rounded to 1 m².
export const COST_FULL = 0.5, COST_ZERO = 1.1, SURFACE_FULL = 1.25;
// The defaults of a new formula for this household: its thresholds (display usage) as cuts (a null key cuts nothing)
// and as the scales of the cost and surface notes, its weights (default_weights, else the registry's: only the keys of
// a line of the page, a destination or a custom criterion), one weight, cut and settings entry per destination.
// The weight of a scored destination the household gives no weight for (the registry's neutral weights: cost and
// surface 20, the other lines 5).
export const DEST_WEIGHT = 20;
export function defaultsFor(hh) {
  const d = clone(DEFAULTS);
  if (!hh || typeof hh !== 'object') return d;
  // the hubs of the region preset and their default weights (§6.2); none: the formula stays without hub
  d.paris.hubs = Object.fromEntries(regionHubs(hh.region).map(x => [x.name, x.weight]));
  const t = (hh.thresholds && typeof hh.thresholds === 'object') ? hh.thresholds : {};
  const cut = (key, field, v) => { if (v === undefined) return; d.cuts[key] = v == null ? { ...d.cuts[key], on: false } : { ...d.cuts[key], on: true, [field]: v }; };
  cut('rent', 'max', t.rent_max); cut('surface', 'min', t.surface_min); cut('rooms', 'min', t.rooms_min); cut('ppm', 'min', t.ppm_min);
  if (typeof t.furnished === 'boolean') d.cuts.furnished.on = !t.furnished;
  if (deal.kindOf(hh) === 'buy' && t.price_max !== undefined) cut('price', 'max', isNum(t.price_max) && t.price_max > 0 ? t.price_max : null);
  if (isNum(t.rent_max) && t.rent_max > 0) d.cost = { ...d.cost, full: Math.round(t.rent_max * COST_FULL / 10) * 10, zero: Math.round(t.rent_max * COST_ZERO / 10) * 10 };
  if (isNum(t.surface_min) && t.surface_min > 0) d.surface = { ...d.surface, zero: t.surface_min, full: Math.round(t.surface_min * SURFACE_FULL) };
  const dw = (hh.default_weights && typeof hh.default_weights === 'object') ? hh.default_weights : {};
  const destIds = new Set((Array.isArray(hh.destinations) ? hh.destinations : []).map(x => x && x.id));
  // a weight key the page has no line for (a criterion an older registry still lists) is not taken into the formula
  const known = k => k in DEFAULTS.weights || destIds.has(k) || k.startsWith('d_') || custom.keepKey(k), given = new Set();
  for (const c of Array.isArray(hh.criteria) ? hh.criteria : []) {
    const k = c && c.weight_key !== undefined ? c.weight_key : (c && c.kind === 'destination' ? c.id : null);
    if (!k || !known(k)) continue;
    const w = isNum(dw[k]) ? dw[k] : isNum(c.weight) ? c.weight : null;
    if (w != null) { d.weights[k] = w; given.add(k); }
  }
  for (const [k, w] of Object.entries(dw)) if (isNum(w) && !given.has(k) && !(k in d.weights) && known(k)) { d.weights[k] = w; given.add(k); }
  const margin = isNum(t.estimate_margin_min) ? t.estimate_margin_min : DEFAULTS.cuts.drive.margin;
  const mm = (t.max_minutes && typeof t.max_minutes === 'object') ? t.max_minutes : {};
  for (const x of Array.isArray(hh.destinations) ? hh.destinations : []) {
    if (!x || typeof x.id !== 'string' || x.role === 'info') continue;
    const max = isNum(x.max_minutes) ? x.max_minutes : isNum(mm[x.id]) ? mm[x.id] : null;
    d.cuts[x.id] = { on: max != null, max: max ?? 45, ...(x.mode === 'transit' ? {} : { margin }) };
    if (x.role !== 'score') continue;
    if (!given.has(x.id)) d.weights[x.id] = DEST_WEIGHT;
    if (!d[x.id] || typeof d[x.id] !== 'object') d[x.id] = destDefaults(x.mode);
  }
  custom.applyDefaults(d, hh);
  return d;
}
// The formula really applied for this household: the stored one merged over defaultsFor(household), then each
// criterion off (not enabled, or unavailable) taken out: its weight (the others renormalise), its cuts, its share in
// its parent. `saved` is never modified, so turning a criterion back on gives the formula as it was.
// Added keys (`_dests`, `_lines`, `_off`, `_doorHub`) belong to the effective formula only: never store it, store `saved`.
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
  const emp = crit.find(c => c && c.id === 'employer_reserved');
  if (emp && emp.params && emp.params.eligible === true) for (const k of ['employer', 'employer_probable']) if (s.cuts[k]) s.cuts[k] = { ...s.cuts[k], on: false };
  if (deal.kindOf(hh) === 'buy') buyBranch(s, saved, hh, off, offWeights);
  const destOff = new Set(crit.filter(c => c && c.kind === 'destination' && c.enabled === false).map(c => c.id));
  s._dests = dests.filter(d => !destOff.has(d.id));
  s._off = off;
  s._doorHub = doorHub(regionHubs(hh.region));          // the hub the seed's computed journeys stand for (journey.js)
  const label = s._kind === 'buy' ? k => (k === 'cost' ? deal.WORDS.buy.cost : LABEL[k]) : k => LABEL[k];
  s._lines = [...s._dests.filter(d => d.role === 'score').map(d => [d.id, destLineLabel(d)]),
    ...BASE_KEYS.filter(k => !offWeights.has(k)).map(k => [k, label(k)])];
  custom.applyEffective(s, hh, off);
  return s;
}
// Buy (§10.2, §10.3), in the effective formula only: the rental criteria and cuts are inoperative (the stored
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
  if (/calme|low|bas|faible|^1$/.test(b)) return t('scoring.band.calm');
  if (/expos|high|haut|[ée]lev|^3$/.test(b)) return t('scoring.band.exposed');
  if (/moy|mid|average|^2$/.test(b)) return t('scoring.band.average');
  if (!isNum(c.ratio)) return null;
  return c.ratio <= 0.7 ? t('scoring.band.calm') : c.ratio >= 1.2 ? t('scoring.band.exposed') : t('scoring.band.average');
}

const isNum = v => typeof v === 'number' && Number.isFinite(v);
// The numbers inside the reasons and the raw values keep their plain French writing (1500, not 1 500); in English they
// are written in the usual grouped way.
const plain = v => (getLang() === 'fr' ? String(v) : num(v, 2));
const eur0 = v => (getLang() === 'fr' ? `${Math.round(v)} €` : money(v));
const dec1 = x => { const s = x.toFixed(1); return getLang() === 'fr' ? s.replace('.', ',') : s; };
export const clamp = (x, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, x));
export const clone = o => JSON.parse(JSON.stringify(o));

// Saved settings merged over the defaults, key by key, so a parameter added later gets its default. A key the defaults
// do not know is dropped (a formula stored before the removal of the tastes keeps them in the database, never read).
export function mergeSettings(saved, base = DEFAULTS) {
  const out = clone(base);
  const walk = (dst, src) => {
    if (!src || typeof src !== 'object') return;
    for (const k of Object.keys(dst)) {
      if (!(k in src) || src[k] == null) continue;
      if (dst[k] && typeof dst[k] === 'object') walk(dst[k], src[k]);
      else if (typeof src[k] === typeof dst[k]) dst[k] = src[k];
    }
  };
  walk(out, saved);
  // keys of a destination the base does not know (archived): kept as they are, never scored (§6.1)
  if (saved && typeof saved === 'object') {
    const keep = (dst, src) => { for (const k of Object.keys(src || {})) if ((k.startsWith('d_') || custom.keepKey(k)) && !(k in dst) && src[k] != null) dst[k] = clone(src[k]); };
    keep(out, saved);
    // buy: the scale of the monthly cost, not in DEFAULTS (a formula that rents never gets it); read in buy only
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
// A SALE (l.deal 'buy'): deal.buyCost with the household's finance ({total, price, loan, …, complete, missing}),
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
// The surface the Surface criterion reads: the stated one (`used` is kept for the readers of the map and the comparison).
export function surfaceOf(l) {
  const stated = isNum(l.surface) ? l.surface : null;
  return { stated, used: stated };
}
// Outdoor space. The backend object when present, else the listing's own balcony / terrace fields.
// known=false: nothing says whether there is one (no backend object, no listing field). The backend's object with
// kind null means "none found in the listing": counted as none. A loggia alone is not an exterior.
export function outdoorOf(l) {
  const o = l.outdoor;
  if (o && typeof o === 'object') {
    const kind = ['jardin', 'terrasse', 'balcon'].includes(o.kind) ? o.kind : o.kind == null && l.terrace === true ? 'terrasse' : o.kind == null && l.balcony === true ? 'balcon' : null;
    return { known: true, kind, loggia: o.kind === 'loggia', m2: isNum(o.m2) ? o.m2 : null, ground: o.ground_floor === true, private: o.private === true };
  }
  const base = { loggia: false, m2: null, ground: false, private: false };
  if (l.terrace === true) return { known: true, kind: 'terrasse', ...base };
  if (l.balcony === true) return { known: true, kind: 'balcon', ...base };
  if (l.terrace === false && l.balcony === false) return { known: true, kind: null, ...base };
  return { known: false, kind: null, ...base };
}

// Features a like or a dislike can bear on: true / false, null when the listing does not say.
export const LIKES = [['ground_floor', t('scoring.like.ground_floor')], ['top_floor', t('scoring.like.top_floor')], ['high_floor', t('scoring.like.high_floor')], ['cellar', t('scoring.like.cellar')]];
export function featuresOf(l) {
  const floor = isNum(l.floor) ? l.floor : null, od = outdoorOf(l);
  return { ground_floor: floor == null ? null : floor === 0 && od.kind !== 'jardin', top_floor: l.summer && typeof l.summer.top_floor === 'boolean' ? l.summer.top_floor : null,
    high_floor: floor == null ? null : floor >= 4, cellar: typeof l.cellar === 'boolean' ? l.cellar : null };
}

// ---- hard cuts -------------------------------------------------------------
// Unknown values never cut. Returns {cuts: [reason...], flags: [flag...]}.
export function hardCuts(l, s) {
  const c = s.cuts, cuts = [], flags = [], sale = deal.isSale(l);
  if (sale) saleCuts(l, c, cuts);
  const rent = sale ? null : rentOf(l), about = rentCCOf(l).estimated ? t('scoring.cut.estimated') : '';
  if (c.rent.on && isNum(rent) && rent > c.rent.max) cuts.push(t('scoring.cut.rent', { about, n: plain(Math.round(rent)), max: plain(c.rent.max) }));
  if (c.surface.on && isNum(l.surface) && l.surface < c.surface.min) cuts.push(t('scoring.cut.surface', { n: String(l.surface), min: String(c.surface.min) }));
  if (c.rooms.on && isNum(l.rooms) && l.rooms < c.rooms.min) cuts.push(t(l.rooms > 1 ? 'scoring.cut.rooms' : 'scoring.cut.room', { n: String(l.rooms), min: String(c.rooms.min) }));
  if (!sale && c.furnished.on && l.furnished === true) cuts.push(t('scoring.cut.furnished'));
  const es = employerCut(l, s);
  if (es) cuts.push(es);
  if (c.ppm.on && isNum(rent) && isNum(l.surface) && l.surface > 0 && rent / l.surface < c.ppm.min) cuts.push(t('scoring.cut.ppm', { a: dec1(rent / l.surface), min: String(c.ppm.min) }));
  // one cut per destination of role score or cut (§9.2); a value not computed yet or being recomputed never cuts
  for (const d of destsOf(s)) {
    const dc = c[d.id];
    if (d.role === 'info' || !dc || !dc.on) continue;
    const v = destValue(l, d);
    if (!v || v.stale || v.missing) continue;
    if (d.mode === 'transit') {
      let m;
      if (d.id === 'paris' && v.legacy) {                // the seed's transit destination: journey, else the hubs model
        if (!l.paris.complete || noTransitData(l, s)) continue;
        m = parisOptions(l, s).map(o => o.minutes);
      } else {
        const dd = v.door ? doorFrom(v.door, s[d.id] || destDefaults('transit')) : null;
        if (!dd) continue;
        m = [dd.min];
      }
      if (!m.length) cuts.push(t('scoring.cut.noStation'));
      else if (Math.min(...m) > dc.max) cuts.push(t('scoring.cut.transit', { name: d.label || t('scoring.transitName'), n: String(Math.round(Math.min(...m))), max: String(dc.max) }));
      continue;
    }
    const tm = isNum(v.mid) ? v.mid : null;
    if (tm == null) continue;
    const near = v.estimate && Math.abs(tm - dc.max) <= (isNum(dc.margin) ? dc.margin : 0);
    if (near) flags.push(d.label ? t('scoring.flag.uncertainTo', { label: d.label }) : t('scoring.flag.uncertain'));
    else if (tm > dc.max) cuts.push(d.label ? t('scoring.cut.journeyTo', { label: d.label, n: String(Math.round(tm)), max: String(dc.max) }) : t('scoring.cut.journey', { n: String(Math.round(tm)), max: String(dc.max) }));
  }
  // optional cuts (off by default), proposed by the Questions page; an unknown value never cuts
  if (c.parking && c.parking.on && l.parking === 'no') cuts.push(t('scoring.cut.noParking'));
  if (c.outdoor && c.outdoor.on) { const o = outdoorOf(l); if (o.known && !o.kind) cuts.push(t('scoring.cut.noOutdoor')); }
  const sm = l.area && l.area.supermarket;
  if (c.supermarket && c.supermarket.on && sm && sm.kind !== 'superette' && isNum(sm.walk_min) && sm.walk_min > c.supermarket.max) cuts.push(t('scoring.cut.supermarket', { n: String(Math.round(sm.walk_min)), max: String(c.supermarket.max) }));
  const ft = featuresOf(l);
  for (const [k, label] of LIKES) if (c[k] && c[k].on && ft[k] === true) cuts.push(label);
  custom.cuts(l, s, cuts, flags);
  return { cuts, flags };
}

// The cuts of a SALE (§10.3): price, price per m², kind of sale. "prix 360 000 € > 350 000 €".
function saleCuts(l, c, cuts) {
  const p = c.price, pm = c.price_m2, sk = c.sale_kind, m2 = deal.priceM2Of(l);
  if (p && p.on && isNum(p.max) && p.max > 0 && isNum(l.price) && l.price > p.max) cuts.push(t('scoring.cut.price', { a: deal.euros(l.price), b: deal.euros(p.max) }));
  if (pm && pm.on && isNum(pm.max) && pm.max > 0 && m2 != null && m2 > pm.max) cuts.push(t('scoring.cut.priceM2', { a: deal.eurosM2(m2), b: deal.eurosM2(pm.max) }));
  const kind = deal.SALE_KIND_LABEL[l.sale_kind];
  if (sk && sk.on && kind) { const why = l.sale_kind_reason ? String(l.sale_kind_reason).slice(0, 200) : ''; cuts.push(why ? t('scoring.labelWhy', { label: kind, why }) : kind); }
}

// ---- sub-scores ------------------------------------------------------------
const fmtMin = v => num(Math.round(v * 10) / 10, 1);

// Minutes of one hub option for the chosen period (offpeak | peak | average) and end of the range.
function hubMinutes(modeData, period, rangeMode) {
  if (!modeData) return null;
  const one = o => (o ? pick(o.min, rangeMode) : null);
  if (period === 'average') { const a = one(modeData.offpeak), b = one(modeData.peak); return isNum(a) && isNum(b) ? (a + b) / 2 : null; }
  return one(modeData[period] || null);
}
// Door-to-hubs minutes of a listing for an access mode: the average over the region's hubs, weighted as set.
// null when a weighted destination cannot be reached that way.
export function parisMinutes(l, s, mode) {
  const hubs = l.paris && l.paris.hubs; if (!hubs) return null;
  let sum = 0, wsum = 0;
  for (const [hub, w] of Object.entries(s.paris.hubs || {})) {
    if (!(w > 0)) continue;
    const m = hubMinutes(hubs[hub] && hubs[hub][mode], s.paris.period, s.range);
    if (!isNum(m)) return null;
    sum += w * m; wsum += w;
  }
  return wsum > 0 ? sum / wsum : null;
}
// The seed's destination has no computed journey and the formula weighs no hub (a region without hubs): unknown,
// never "no station in reach".
const noTransitData = (l, s) => !doorOf(l, s) && !Object.values(s.paris.hubs || {}).some(w => w > 0);
// The option to show: the one of the destination with the largest weight, for a mode.
export function parisOption(l, s, mode) {
  const hubs = l.paris && l.paris.hubs; if (!hubs) return null;
  const hub = Object.entries(s.paris.hubs || {}).filter(e => e[1] > 0).sort((a, b) => b[1] - a[1]).map(e => e[0])[0];
  const md = hub && hubs[hub] && hubs[hub][mode]; if (!md) return null;
  const opt = md[s.paris.period === 'peak' ? 'peak' : 'offpeak'];
  return opt ? { hub, ...opt } : null;
}
export function parisOptions(l, s) {
  const p = s.paris, out = [];
  const d = doorOf(l, s);              // computed door-to-door journey to the destination: replaces the station model below
  if (d) {
    const note = m => curveAt(p.curve, m) ?? falling(m, p.full, p.zero);
    out.push({ mode: 'walk', minutes: d.min, sub: note(p.bus_penalty === false ? d.min : d.scored), option: doorOption(d, 'walk'), label: t(d.bus ? 'scoring.raw.doorBus' : 'scoring.raw.door', { n: fmtMin(Math.round(d.min)) }) });
    return out;
  }
  for (const [mode, factor] of [['walk', 1], ['bike', p.bike_factor]]) {
    const m = parisMinutes(l, s, mode);
    if (!isNum(m)) continue;
    out.push({ mode, minutes: m, sub: (curveAt(p.curve, m) ?? falling(m, p.full, p.zero)) * factor, option: parisOption(l, s, mode), label: t(mode === 'walk' ? 'scoring.raw.minWalk' : 'scoring.raw.minBike', { n: fmtMin(Math.round(m)) }) });
  }
  return out;
}

// The value of a destination for a listing (§6.2): l.dest[id], else for the main destination of its mode the aliases
// l.drive and l.paris. {missing: true}: not computed yet; {stale: true}: being recomputed; null: nothing known.
// `legacy`: the seed's transit destination `paris`, read from l.paris (door-to-door journey, else the hubs model).
export function destValue(l, d) {
  if (!l || !d) return null;
  const all = l.dest;
  if (all && typeof all === 'object' && Object.prototype.hasOwnProperty.call(all, d.id)) {
    const v = all[d.id];
    // §6.2: the hubs model stays the fallback of `paris` while its door-to-door journey is absent (not computed yet)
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
  if (v && v.stale) return { sub: unknownNote, raw: t('scoring.raw.recalculating'), unknown: true, stale: true, options: [] };
  if (d.mode === 'transit') {
    if (v && v.legacy) {
      // the seed's transit destination: the journey; else the station model of the region's hubs
      if (!l.paris.complete && !doorOf(l, s)) return { sub: s.paris.unknown, raw: t('scoring.raw.unknownOutsideStations'), unknown: true, options: [] };
      if (noTransitData(l, s)) return { sub: s.paris.unknown, raw: t('scoring.raw.unknown'), unknown: true, options: [] };
      const opts = parisOptions(l, s);
      if (!opts.length) return { sub: 0, raw: t('scoring.raw.noStation'), options: [] };
      const best = opts.reduce((a, b) => (b.sub > a.sub ? b : a));
      const names = d.label || Object.entries(s.paris.hubs || {}).filter(e => e[1] > 0).map(e => hubShort(e[0])).join(', ') || t('scoring.raw.destinationCap');
      return { sub: best.sub, raw: t('scoring.raw.namesIn', { name: names, label: best.label }), options: opts, best };
    }
    const dd = v && v.door ? doorFrom(v.door, p) : null;
    if (!dd) return { sub: unknownNote, raw: t('scoring.raw.unknown'), unknown: true, options: [] };
    const m = p.bus_penalty === false ? dd.min : dd.scored;
    const opt = { mode: 'walk', minutes: dd.min, sub: curveAt(p.curve, m) ?? falling(m, p.full, p.zero),
      option: doorOption(dd, 'walk', d.label), label: t(dd.bus ? 'scoring.raw.doorBus' : 'scoring.raw.door', { n: fmtMin(Math.round(dd.min)) }) };
    return { sub: opt.sub, raw: t('scoring.raw.namesIn', { name: d.label || t('scoring.raw.destinationLow'), label: opt.label }), options: [opt], best: opt };
  }
  const tm = v && !v.missing && isNum(v.mid) ? v.mid : null;
  if (tm == null) return { sub: 0, raw: t('scoring.raw.unknown'), unknown: true };
  const sub = curveAt(p.curve, tm) ?? (d.mode === 'bike' ? falling(tm, p.full, p.zero) : driveCurve(tm, p.plateau, p.exponent));
  return { sub, raw: t('scoring.raw.minEstimated', { n: fmtMin(tm) }) };
}

export function subScores(l, s) {
  const r = {};
  // Destinations (one criterion each, §6.1)
  for (const d of destsOf(s)) if (d.role === 'score') r[d.id] = destSub(l, s, d);
  // Coût total: rent + charges + estimated energy; the rent alone while the energy is unknown
  const co = costOf(l, s);
  if (co.kind === 'buy') r.cost = saleCost(l, s, co);
  else if (co.total == null) r.cost = { sub: 0, raw: t('scoring.raw.unknown'), unknown: true };
  else {
    const est = rentCCOf(l).estimated;
    const raw = co.energy != null ? t('scoring.raw.costEnergy', { total: eur0(co.total), energy: eur0(co.energy), note: est ? t('scoring.raw.chargesEstimated') : co.basis === 'hc' ? t('scoring.raw.chargesUnknown') : '' })
      : t('scoring.raw.costNoEnergy', { total: eur0(co.total), why: est ? t('scoring.raw.noEnergyEstimated') : co.basis === 'hc' ? t('scoring.raw.noEnergyHc') : t('scoring.raw.noEnergyCc') });
    r.cost = { sub: curveAt(s.cost.curve, co.total) ?? falling(co.total, s.cost.full, s.cost.zero), raw, incomplete: !co.complete };
  }
  // Surface: the stated one
  const sf0 = surfaceOf(l);
  r.surface = sf0.used != null
    ? { sub: curveAt(s.surface.curve, sf0.used) ?? rising(sf0.used, s.surface.zero, s.surface.full), raw: t('scoring.raw.surfaceStated', { n: String(sf0.stated) }) }
    : { sub: 0, raw: t('scoring.raw.unknownF'), unknown: true };
  // Parking
  const pk = { yes: [1, t('scoring.raw.yes')], no: [0, t('scoring.raw.no')], optional: [s.parking.optional, t('scoring.raw.optional')], nearby: [s.parking.nearby, t('scoring.raw.street')] }[l.parking];
  r.parking = pk ? { sub: pk[0], raw: pk[1] } : { sub: s.parking.unknown, raw: t('scoring.raw.unknown'), unknown: true };
  // Extérieur
  const od = outdoorOf(l), op = s.outdoor;
  if (!od.known) r.outdoor = { sub: op.unknown, raw: t('scoring.raw.notStated'), unknown: true };
  else if (!od.kind) r.outdoor = { sub: 0, raw: t(od.loggia ? 'scoring.raw.loggiaOnly' : 'scoring.raw.noneMentioned') };
  else {
    const kindWord = t(`scoring.raw.kind.${od.kind}`);
    r.outdoor = { sub: { jardin: op.garden, terrasse: op.terrace, balcon: op.balcony }[od.kind], raw: od.m2 != null ? t('scoring.raw.outdoorSized', { kind: kindWord, m2: String(Math.round(od.m2)) }) : kindWord };
  }
  // Loyer plafonné (never for a sale: the line is dropped)
  const kind = l.capped ? l.capped.kind : null;
  const hint = capHint(l, s);
  if (co.kind === 'buy') { /* no rent cap on a sale */ }
  else if (kind === 'intermediate' || kind === 'mention') r.capped = { sub: 1, raw: t(kind === 'intermediate' ? 'scoring.raw.cappedIntermediate' : 'scoring.raw.cappedMention') };
  else if (hint) r.capped = { sub: s.capped.hint, raw: t('scoring.raw.cappedHint') };
  else r.capped = { sub: 0, raw: t(l.cap ? 'scoring.raw.no' : 'scoring.raw.cappedUnknown') };
  // Quartier: sécurité, supermarché, pharmacie ("non évalué" = neutral note while the data is missing)
  const ar = l.area || {}, sf = ar.safety || {}, ss = s.safety;
  const ratioSub = c => (c && isNum(c.ratio) ? falling(c.ratio, ss.good, ss.bad) : null);
  const sv = ratioSub(sf.violence), sb = ratioSub(sf.property);
  if (sv == null && sb == null) r.safety = { sub: ss.unknown, raw: t('scoring.raw.notRated'), unknown: true };
  else {
    const v = sv != null && sb != null ? ss.w_violence * sv + (1 - ss.w_violence) * sb : (sv ?? sb);
    r.safety = { sub: clamp(v), raw: [bandWords(sf.violence) ? t('scoring.raw.violence', { band: bandWords(sf.violence) }) : null, bandWords(sf.property) ? t('scoring.raw.property', { band: bandWords(sf.property) }) : null].filter(Boolean).join(t('scoring.raw.sep')) || t('scoring.raw.townFigures') };
  }
  const shopNote = m => curveAt(s.supermarket.curve, m) ?? falling(m, s.supermarket.full, s.supermarket.zero);
  const market = ar.supermarket && isNum(ar.supermarket.walk_min) && ar.supermarket.kind !== 'superette' ? shopNote(ar.supermarket.walk_min) : null;
  const ette = [ar.superette, ar.supermarket && ar.supermarket.kind === 'superette' ? ar.supermarket : null].filter(x => x && isNum(x.walk_min)).map(x => shopNote(x.walk_min) * s.supermarket.superette);
  if (market == null && !ette.length) r.supermarket = { sub: s.supermarket.unknown, raw: t('scoring.raw.notRated'), unknown: true };
  else {
    const best = Math.max(market ?? 0, ...ette), isMarket = market != null && market >= best;
    const m = isMarket ? ar.supermarket.walk_min : Math.min(...[ar.superette, ar.supermarket && ar.supermarket.kind === 'superette' ? ar.supermarket : null].filter(x => x && isNum(x.walk_min)).map(x => x.walk_min));
    r.supermarket = { sub: best, raw: t(isMarket ? 'scoring.raw.supermarketWalk' : 'scoring.raw.superetteWalk', { n: fmtMin(Math.round(m)) }) };
  }
  r.pharmacy = ar.pharmacy && isNum(ar.pharmacy.walk_min) ? { sub: curveAt(s.pharmacy.curve, ar.pharmacy.walk_min) ?? falling(ar.pharmacy.walk_min, s.pharmacy.full, s.pharmacy.zero), raw: t('scoring.raw.pharmacyWalk', { n: fmtMin(Math.round(ar.pharmacy.walk_min)) }) }
    : { sub: s.pharmacy.unknown, raw: t('scoring.raw.notRated'), unknown: true };
  custom.subs(l, s, r);
  return r;
}

// "Coût par mois estimé" of a sale (§10.2). Rate entered: the monthly cost on the scale `cost_buy` of the effective
// formula (unknown when there is none: price_max not entered). No rate: the PRICE, 1 at half of price_max, 0 at price_max
// (thresholds, else the price cut of the formula), said so in the text. Neither: unknown, with the reason.
function saleCost(l, s, co) {
  if (co.price == null) return { sub: 0, raw: t('scoring.raw.priceUnknown'), unknown: true };
  if (co.total != null) {
    const pb = deal.priceBlock(l, s), cb = s.cost_buy || null;
    const sub = cb ? curveAt(cb.curve, co.total) ?? (isNum(cb.full) && isNum(cb.zero) ? falling(co.total, cb.full, cb.zero) : null) : null;
    if (sub == null) return { sub: 0, raw: t('scoring.raw.notScoredNoMax', { main: pb.main }), unknown: true };
    return { sub, raw: `${pb.main} (${pb.sub})`, incomplete: !co.complete };
  }
  const max = isNum(s._priceMax) && s._priceMax > 0 ? s._priceMax : s.cuts.price && isNum(s.cuts.price.max) && s.cuts.price.max > 0 ? s.cuts.price.max : null;
  if (max == null) return { sub: 0, raw: t('scoring.raw.unknownNoRateNoMax'), unknown: true };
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
  likes.push(...custom.likes(l, s));                  // household criteria of mode "like" (§9.2)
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
export const EMPLOYER_LABEL = { get reserved() { return t('scoring.employer.reserved'); }, get probable() { return t('scoring.employer.probable'); } };
export function employerLabel(l) {
  if (!l || deal.isSale(l) || !EMPLOYER_LABEL[l.employer_scheme]) return null;
  // "probable" also covers a bare "réservé aux salariés": named after Foncière Logement only when the sentence says so
  return l.employer_scheme === 'probable' && l.employer_scheme_reason && !/fonci[èeê]re/i.test(l.employer_scheme_reason) ? t('scoring.employer.employees') : EMPLOYER_LABEL[l.employer_scheme];
}
// The reason of the cut, or null: the label and the quoted sentence ("réservé Action Logement : « … »").
export function employerCut(l, s) {
  const c = (s || DEFAULTS).cuts, k = l && !deal.isSale(l) && l.employer_scheme;
  const on = k === 'reserved' ? c.employer && c.employer.on : k === 'probable' ? c.employer_probable && c.employer_probable.on : false;
  if (!on) return null;
  const why = l.employer_scheme_reason ? String(l.employer_scheme_reason).slice(0, 200) : '';
  return why ? t('scoring.labelWhy', { label: employerLabel(l), why }) : employerLabel(l);
}
export const WANTED_BADGE = t('scoring.wantedBadge');
export function wantedSuspect(l) {
  return !!l && l.ad_kind === 'unknown-suspect';
}
