// View filters and sorting: ONE pure module shared by the page and by the tests (node --test). No DOM, no storage.
// A "view" is personal (kept in the browser, per profile): what is shown and in which order. It never touches the
// profile's scoring formula nor its hard cuts (scoring.js); an unknown value passes a filter unless the user says no.
// Functions read a group {l, result, other, firstSeen, members, status} and a context {settings, now, stateOf, baseline}.
// result: the group scored with the active profile's formula; other: with the other profile's own (duo.js), for the
// "score de l'autre" and "écart" sort keys and filters only.
import { CRITERIA, DEFAULTS, destsOf, criteriaOf, costOf, surfaceOf, outdoorOf, parisMinutes, rentCCOf } from './scoring.js';
import { otherScore, scoreGap } from './duo.js';
import { doorOf, doorHub } from './journey.js';
import * as deal from './deal.js';
import * as custom from './custom.js';
import { t, num as fmtNum } from './i18n.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const DPE_CLASSES = ['A', 'B', 'C', 'D', 'E', 'F', 'G'];
export const STATUS_ORDER = ['candidate', 'visite', 'visite_prevue', 'contacte', 'a_contacter', 'nouveau', 'ecarte'];
export const GROUPS = [['seen', t('filters.group.seen'), t('filters.group.seen.hint')], ['prix', t('filters.group.prix'), t('filters.group.prix.hint')], ['logement', t('filters.group.logement'), t('filters.group.logement.hint')],
  ['trajets', t('filters.group.trajets'), t('filters.group.trajets.hint')], ['lieu', t('filters.group.lieu'), t('filters.group.lieu.hint')], ['suivi', t('filters.group.suivi'), t('filters.group.suivi.hint')]];

// ---- "fiche incomplète": a Leboncoin / SeLoger listing whose ad page has not been captured yet (it is known by a
// search card or an alert e-mail only: few fields, one thumbnail). The server says it (`detail_complete`); a server
// that does not falls back on what the listing looks like. Nothing to do with the precision of the position.
export const realPhotos = l => (l.photos || []).filter(p => p !== l.thumbnail_url);
export function incomplete(l) {
  if (l.detail_complete === true) return false;
  if (l.detail_complete === false) return true;
  if (l.detail_complete === null) return false;                       // a collected site: its listings are read in full
  if (realPhotos(l).length) return false;
  return !!l.thumbnail_url || l.has_features === false || !isNum(l.lat);
}
// A flat published several times is incomplete only if every publication is.
export const incompleteFlat = g => (g.members && g.members.length ? g.members.every(incomplete) : incomplete(g.l));
// ---- "position approximative": the listing gives its commune (or district) only, it is placed at the centre. This
// is what makes travel times uncertain; a complete listing can have it.
export const approxPosition = l => l.loc_basis === 'commune_centroid' || l.loc_basis === 'city_level';
// Card picture: the first photo, else the thumbnail quoted by the alert e-mail.
export const pictureOf = l => (l.photos && l.photos.length ? l.photos[0] : (typeof l.thumbnail_url === 'string' && /^https?:\/\//.test(l.thumbnail_url) ? l.thumbnail_url : null));

// ---- raw values: null = unknown; Infinity (the seed's transit destination only) = known to be out of reach
// Door-to-destination minutes of the seed's transit destination `paris`: the computed journey on foot (buses allowed);
// without one, the better of walking and cycling to the region's door hub (journey.js doorHub: older station model),
// with the period and the end of the range chosen in the scoring settings. A region without hubs: the journey only.
export function transitMinutes(l, settings = DEFAULTS) {
  const door = doorOf(l, { paris: { period: settings.paris.period, wait: settings.paris.wait, hubs: {} } });
  if (door) return door.min;
  const hub = settings && '_doorHub' in settings ? settings._doorHub : doorHub();
  if (!l.paris || !l.paris.complete || hub == null) return null;
  const s = { range: settings.range, paris: { period: settings.paris.period, hubs: { [hub]: 1 } } };
  const m = ['walk', 'bike'].map(mode => parisMinutes(l, s, mode)).filter(isNum);
  return m.length ? Math.min(...m) : Infinity;
}
// Labels that name the other profile carry "{de autre}": "Score de Chloé", "Score d'Anna", "Score de l'autre profil".
export const deName = n => (n ? t(/^[aeiouyhéèêàâîôûœ]/i.test(n) ? 'filters.deName.vowel' : 'filters.deName.name', { n }) : t('filters.deName.other'));
// "{voiture}" / "{transports}": the label of the household's main destination of that mode (names.drive,
// names.transit), else neutral words ("Voiture", "Transports"; "vers {transports}" becomes "en transports");
// "{trajet voiture}" / "{trajet transports}": the longer form.
export const named = (text, names) => {
  const car = names && names.drive, tc = names && names.transit;
  return String(text).replace('{de autre}', deName(names && names.other))
    .replace('{trajet voiture}', car ? t('filters.named.tripDrive', { name: car }) : t('filters.named.tripDriveNone')).replace('{voiture}', car || t('filters.named.drive'))
    .replace('{trajet transports}', tc ? t('filters.named.tripTransit', { name: tc }) : t('filters.named.tripTransitNone'))
    .replace(t('filters.named.toToken'), tc ? t('filters.named.toName', { name: tc }) : t('filters.named.toNone')).replace('{transports}', tc || t('filters.named.transit'));
};
// The main destination of a mode in a formula (scoring.js destsOf: the household's, else the seed's two).
const primaryOf = (s, mode) => destsOf(s || DEFAULTS).find(d => d.mode === mode && d.primary && d.role !== 'info') || null;
// Minutes to a destination of the formula: car and bike the central value, transit the door-to-door time of its
// period (the seed's destination: also the stations model). null: unknown, not computed yet, or being recomputed.
export function destMinutes(l, d, s) {
  if (!d) return null;
  if (d.id === 'paris' && d.mode === 'transit' && (!l.dest || !l.dest.paris || !l.dest.paris.stale)) return transitMinutes(l, s || DEFAULTS);
  const v = l.dest && typeof l.dest === 'object' && d.id in l.dest ? l.dest[d.id] : d.primary ? (d.mode === 'drive' ? l.drive : d.mode === 'transit' && l.paris ? { door: l.paris.door } : null) : null;
  if (!v || typeof v !== 'object' || v.stale) return null;
  if (d.mode === 'transit') {
    const p = (s && s[d.id]) || {}, door = v.door || {}, per = p.period === 'peak' ? 'peak' : 'offpeak', o = door[per] || door.offpeak || door.peak;
    return o && isNum(o.min) ? o.min : null;
  }
  return isNum(v.mid) ? v.mid : null;
}
const rentCC = l => rentCCOf(l).value;          // stated, or the backend's estimate when the rent is stated without charges
export const VALUES = {
  score: g => (g.result && isNum(g.result.score) ? g.result.score : null),
  scoreOther: g => otherScore(g),        // null when the other profile's own cuts exclude the flat
  scoreGap: g => scoreGap(g),
  cost: (g, ctx) => { const c = costOf(g.l, ctx && ctx.settings); return c.total ?? rentCC(g.l); },
  rent: g => rentCC(g.l),
  surface: g => (isNum(g.l.surface) ? g.l.surface : null),
  ppm: g => { const r = rentCC(g.l), s = surfaceOf(g.l).used; return r != null && s > 0 ? r / s : null; },
  rooms: g => (isNum(g.l.rooms) ? g.l.rooms : null),
  bedrooms: g => { const y = g.l.layout || {}; return isNum(y.bedroom_count) ? y.bedroom_count : isNum(g.l.bedrooms) ? g.l.bedrooms : null; },
  // the household's main destination by car, and by transit (labels: named, {voiture} and {transports})
  drive: (g, ctx) => { const s = (ctx && ctx.settings) || DEFAULTS; return destMinutes(g.l, primaryOf(s, 'drive'), s); },
  paris: (g, ctx) => { const s = (ctx && ctx.settings) || DEFAULTS; return destMinutes(g.l, primaryOf(s, 'transit'), s); },
  dpe: g => { const i = DPE_CLASSES.indexOf(g.l.dpe); return i < 0 ? null : i + 1; },
  firstSeen: g => (g.firstSeen ? +g.firstSeen : null),
  status: (g, ctx) => { const i = STATUS_ORDER.indexOf(ctx.stateOf(g).status); return i < 0 ? null : i; },
  // the shared contact rating, 1 to 5 (contact.js); null: not rated (last in a sort, out of the filter)
  rating: (g, ctx) => { const v = ctx && ctx.ratingOf ? ctx.ratingOf(g) : null; return isNum(v) && v >= 1 ? v : null; },
  // when the flat entered its current status (statuslog.js, enteredOf); null: unknown (never given a status, or the
  // server does not keep the history yet)
  statusAt: (g, ctx) => { const e = ctx && ctx.enteredOf ? ctx.enteredOf(g) : null, t = e && e.at ? Date.parse(e.at) : NaN; return Number.isFinite(t) ? t : null; },
};
// Sub-score of a criterion, 0..1; a note given by default to an unknown value counts as unknown.
export function subOf(g, key) { const s = g.result && g.result.subs && g.result.subs[key]; return !s || s.unknown || !isNum(s.sub) ? null : s.sub; }
// 'c:<line>': the note of a line of the formula; 'd:<destination>': the minutes to that destination.
export const valueOf = (key, g, ctx) => {
  if (key.startsWith('c:')) {
    // a household criterion: its note under the member's formula (polarity, curve, notes), whatever its mode; null
    // when unknown or not evaluated (sorted last)
    const d = CUSTOM_KEY.test(key.slice(2)) ? customDef(key.slice(2)) : null;
    if (d && d.sortValue) { const v = d.sortValue(g.l, (ctx && ctx.settings) || null); return isNum(v) ? v : null; }
    return subOf(g, key.slice(2));
  }
  if (key.startsWith('d:')) { const s = (ctx && ctx.settings) || DEFAULTS; return destMinutes(g.l, destsOf(s).find(d => d.id === key.slice(2)), s); }
  return VALUES[key] ? VALUES[key](g, ctx) : null;
};

// ---- ranges. bounds: which ends can be set. `digits`: values are compared as the cards show them (rounded).
const R = (id, group, label, short, unit, lo, hi, step, bounds, more = {}) => ({ id, group, label, short, unit, lo, hi, step, bounds, digits: 0, ...more });
export const RANGES = [
  R('cost', 'prix', t('filters.range.cost'), t('filters.range.cost.short'), '€', 800, 3000, 25, ['max'], { hint: t('filters.range.cost.hint') }),
  R('rent', 'prix', t('filters.range.rent'), t('filters.range.rent.short'), '€', 600, 2500, 25, ['max']),
  R('ppm', 'prix', t('filters.range.ppm'), t('filters.range.ppm'), '€/m²', 10, 40, 0.5, ['max'], { digits: 1, hint: t('filters.range.ppm.hint') }),
  R('surface', 'logement', t('filters.range.surface'), t('filters.range.surface'), 'm²', 15, 150, 1, ['min']),
  R('rooms', 'logement', t('filters.range.rooms'), t('filters.range.rooms.short'), '', 1, 8, 1, ['min'], { choices: [2, 3, 4, 5] }),
  R('bedrooms', 'logement', t('filters.range.bedrooms'), t('filters.range.bedrooms.short'), '', 0, 6, 1, ['min'], { choices: [1, 2, 3, 4] }),
  R('drive', 'trajets', t('filters.range.drive'), '{voiture}', 'min', 0, 60, 1, ['min', 'max'], { hint: t('filters.range.drive.hint') }),
  R('paris', 'trajets', '{trajet transports}', '{transports}', 'min', 10, 90, 1, ['min', 'max'], { hint: t('filters.range.paris.hint') }),
  R('score', 'suivi', t('filters.range.score'), t('filters.range.score'), '', 0, 100, 1, ['min'], { known: true }),
  // strict: a flat without the value (excluded by the other profile's cuts) never passes
  R('scoreOther', 'suivi', t('filters.range.scoreOther'), t('filters.range.scoreOther'), '', 0, 100, 1, ['min'], { strict: true, hint: t('filters.range.scoreOther.hint') }),
  R('scoreGap', 'suivi', t('filters.range.scoreGap'), t('filters.range.scoreGap.short'), t('filters.unit.points'), 0, 100, 1, ['min', 'max'], { strict: true, hint: t('filters.range.scoreGap.hint') }),
  // strict: a flat that is not rated never passes. chip / say: the words of the chip and of each choice
  R('rating', 'suivi', t('filters.range.rating'), t('filters.range.rating.short'), '', 1, 5, 1, ['min'], { strict: true, choices: [1, 2, 3, 4, 5], hint: t('filters.range.rating.hint'),
    chip: e => (e.min >= 5 ? t('filters.range.rating.chipFull') : t('filters.range.rating.chipMin', { n: String(e.min) })), say: v => (v >= 5 ? t('filters.range.rating.sayFull') : t('filters.range.rating.sayMin', { n: String(v) })) }),
];
const RANGE = Object.fromEntries(RANGES.map(r => [r.id, r]));

// ---- yes/no chips. tri(g, ctx): true / false / null (not stated). `exact`: the answer is always known.
const triOf = v => (v === true ? true : v === false ? false : null);
export const FLAGS = [
  { id: 'capped', group: 'prix', label: t('filters.flag.capped'), exact: true, tri: g => { const k = g.l.capped ? g.l.capped.kind : null; return k === 'intermediate' || k === 'mention' || !!(g.result && g.result.capHint); } },
  { id: 'parking', group: 'logement', label: t('filters.flag.parking'), tri: g => ({ yes: true, optional: true, no: false, nearby: false }[g.l.parking] ?? null) },
  { id: 'outdoor', group: 'logement', label: t('filters.flag.outdoor'), tri: g => { const o = outdoorOf(g.l); return o.known ? !!o.kind : null; } },
  { id: 'wc', group: 'logement', label: t('filters.flag.wc'), tri: g => triOf((g.l.layout || {}).wc_separate) },
  { id: 'complete', group: 'logement', label: t('filters.flag.complete'), exact: true, tri: g => !incompleteFlat(g) },
  { id: 'photos', group: 'logement', label: t('filters.flag.photos'), exact: true, tri: g => realPhotos(g.l).length > 0 },
  { id: 'plan', group: 'logement', label: t('filters.flag.plan'), exact: true, tri: g => !!g.l.plan },      // the gallery opens on the dwelling's floor plan
  { id: 'fav', group: 'suivi', label: t('filters.flag.fav'), exact: true, tri: (g, ctx) => !!ctx.stateOf(g).favourite },
];
const FLAG = Object.fromEntries(FLAGS.map(f => [f.id, f]));
export const flagLabel = (f, settings) => (typeof f.label === 'function' ? f.label(settings || DEFAULTS) : f.label);
// Display switches kept with the filters: [key, default, chip shown when it differs from the default]
export const SWITCHES = [['hideDiscarded', true, t('filters.switch.hideDiscarded')], ['showRemoved', false, t('filters.switch.showRemoved')], ['showCut', false, t('filters.switch.showCut')]];

// ---- detection date: the day a flat was first seen by the collection (g.firstSeen: the EARLIEST first sighting of
// its publications, so a flat published again on a second site is not new). view.seen is null, {preset} or
// {from, to} (local days 'YYYY-MM-DD', either one optional, both included). Days are local days of the browser.
// A flat without a first-seen date never passes while the filter is on.
// dN: since the start of the local day N days before today (d0 today, d1 since yesterday...); d2 is what the former
// "Nouveautés (moins de 48 h)" chip becomes. visit: since the profile's previous visit (ctx.baseline, see visitStep).
export const SEEN_PRESETS = [['d0', t('filters.preset.d0')], ['d1', t('filters.preset.d1')], ['d3', t('filters.preset.d3')], ['d7', t('filters.preset.d7')], ['visit', t('filters.preset.visit')]];
const SEEN_DAYS = { d0: 0, d1: 1, d2: 2, d3: 3, d7: 7 };
const p2 = n => String(n).padStart(2, '0');
export const dayKey = d => `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
// Local midnight of a 'YYYY-MM-DD' day, `plus` days later; null when it is not a real day.
function dayStart(key, plus = 0) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(typeof key === 'string' ? key : '');
  if (!m) return null;
  const d = new Date(+m[1], +m[2] - 1, +m[3]);
  if (d.getMonth() !== +m[2] - 1 || d.getDate() !== +m[3]) return null;
  if (plus) d.setDate(d.getDate() + plus);
  return d;
}
export function cleanSeen(raw) {
  if (!raw || typeof raw !== 'object') return null;
  if (raw.preset) return raw.preset === 'visit' || raw.preset in SEEN_DAYS ? { preset: raw.preset } : null;
  let from = dayStart(raw.from) ? raw.from : null, to = dayStart(raw.to) ? raw.to : null;
  if (from && to && from > to) [from, to] = [to, from];
  return from || to ? { from, to } : null;
}
// The moments the filter keeps: {lo, hi, open} in ms; lo included unless `open` (the visit itself is not "since"),
// hi excluded (the start of the day after the last one). null: nothing to compare with (a first visit), all pass.
export function seenBounds(seen, ctx = {}) {
  if (!seen) return null;
  if (seen.preset === 'visit') return ctx.baseline ? { lo: +ctx.baseline, hi: null, open: true } : null;
  if (seen.preset) { const n = new Date(ctx.now || Date.now()); return { lo: +new Date(n.getFullYear(), n.getMonth(), n.getDate() - SEEN_DAYS[seen.preset]), hi: null }; }
  const lo = dayStart(seen.from), hi = dayStart(seen.to, 1);
  return { lo: lo ? +lo : null, hi: hi ? +hi : null };
}
// t: a time in ms or null (never passes while the filter is on)
export function datePasses(t, sel, ctx) {
  const b = seenBounds(sel, ctx); if (!b) return true;
  return t != null && !(b.lo != null && (b.open ? t <= b.lo : t < b.lo)) && !(b.hi != null && t >= b.hi);
}
export const seenPasses = (g, seen, ctx) => datePasses(g.firstSeen ? +g.firstSeen : null, seen, ctx);
const dm = d => `${p2(d.getDate())}/${p2(d.getMonth() + 1)}`;
// ---- who put a flat in its status, and since when (statuslog.js). view.statusBy: null, a member id or 'unknown'
// (statuses set before the history was kept). view.statusSince: null, {preset} (d0, d3, d7) or {from, to} like the
// detection date, on the moment the flat entered its current status.
// The authors one can filter on: the household's members (ids, in the household's order), then the unknown author.
export const statusByChoices = (ids = []) => [...ids, 'unknown'];
// A member id as the server writes them (former profiles p1, p2; members m_ + 10 characters).
const MEMBER_ID = /^(p\d+|m_[a-z0-9]{10})$/;
const knownMember = (id, ids) => typeof id === 'string' && (Array.isArray(ids) ? ids.includes(id) : MEMBER_ID.test(id));
export const SINCE_PRESETS = [['d0', t('filters.preset.d0')], ['d3', t('filters.preset.d3')], ['d7', t('filters.preset.d7')]];
export function cleanSince(raw) {
  if (raw && raw.preset) return SINCE_PRESETS.some(p => p[0] === raw.preset) ? { preset: raw.preset } : null;
  return cleanSeen(raw);
}
// "passé à ce statut depuis le 20/11", "passé à ce statut aujourd'hui", "passé à ce statut du 12/11 au 14/11"
export function sinceLabel(sel, ctx = {}) {
  if (sel.preset === 'd0') return t('filters.since.today');
  if (sel.preset) return t('filters.since.from', { d: dm(new Date(seenBounds(sel, ctx).lo)) });
  const a = dayStart(sel.from), b = dayStart(sel.to);
  return a && b ? (sel.from === sel.to ? t('filters.since.on', { d: dm(a) }) : t('filters.since.range', { a: dm(a), b: dm(b) })) : a ? t('filters.since.from', { d: dm(a) }) : t('filters.since.until', { d: dm(b) });
}
export const dayTime = d => t('filters.dayTime', { day: dm(d), time: `${p2(d.getHours())}:${p2(d.getMinutes())}` });
// "Détectées depuis le 16/11", "Détectées du 12/11 au 14/11", "Depuis ma dernière visite (17/11 à 21:40)"
export function seenLabel(seen, ctx = {}) {
  if (seen.preset === 'visit') return ctx.baseline ? t('filters.seen.visitAt', { when: dayTime(new Date(+ctx.baseline)) }) : t('filters.seen.visit');
  if (seen.preset === 'd0') return t('filters.seen.today');
  if (seen.preset) return t('filters.seen.from', { d: dm(new Date(seenBounds(seen, ctx).lo)) });
  const a = dayStart(seen.from), b = dayStart(seen.to);
  return a && b ? (seen.from === seen.to ? t('filters.seen.on', { d: dm(a) }) : t('filters.seen.range', { a: dm(a), b: dm(b) })) : a ? t('filters.seen.from', { d: dm(a) }) : t('filters.seen.until', { d: dm(b) });
}
// Set, change or remove (null) the filter. The "Nouveautés" shortcut of the main page (toggleNews) also sorts by
// detection date and remembers the sort it replaced: removing the filter, however it is done, puts that sort back
// unless another one was chosen meanwhile.
export function setSeen(view, seen) {
  view.seen = cleanSeen(seen);
  if (!view.seen && view.newsPrev) { if (view.sort.key === 'firstSeen' && view.sort.dir === 'desc') view.sort = view.newsPrev; view.newsPrev = null; }
  return touch(view, 'seen');
}
export function toggleNews(view) {
  if (view.seen && view.seen.preset === 'visit') return setSeen(view, null);
  view.newsPrev ||= { ...view.sort };
  view.sort = { key: 'firstSeen', dir: 'desc' };
  return setSeen(view, { preset: 'visit' });
}
// "Since my last visit", per profile and per browser. rec: {base, at} in ms, as stored; now: the page is being looked
// at. A visit goes on while the page is seen again within `gap`; after a longer absence a new visit starts and its
// reference (base) is the last moment of the previous one. Returns the record to store; base null: first visit.
export const VISIT_GAP_MS = 30 * 60 * 1000;
export function visitStep(rec, now, gap = VISIT_GAP_MS) {
  const base = rec && isNum(rec.base) ? rec.base : null;
  if (!rec || !isNum(rec.at)) return { base, at: now };
  return now - rec.at > gap ? { base: rec.at, at: now } : { base, at: Math.max(rec.at, now) };
}

// ---- sort keys. The criteria come from the lens formula (scoring.js criteriaOf: the household's destinations, its
// criteria turned on), told by the store (setLines); before that, the seed's.
export const SORTS = [
  { key: 'score', label: t('filters.sort.score'), dir: 'desc', group: 'score' },
  ...CRITERIA.map(([k, label]) => ({ key: 'c:' + k, label, dir: 'desc', group: 'score' })),
  // the other profile's own score, and how far apart the two are (information: never part of my score)
  { key: 'scoreOther', label: t('filters.range.scoreOther'), dir: 'desc', group: 'score' },
  { key: 'scoreGap', label: t('filters.range.scoreGap'), dir: 'desc', group: 'score' },
  { key: 'cost', label: t('filters.range.cost.short'), dir: 'asc', group: 'values' },
  { key: 'rent', label: t('filters.range.rent.short'), dir: 'asc', group: 'values' },
  { key: 'surface', label: t('filters.range.surface'), dir: 'desc', group: 'values' },
  { key: 'ppm', label: t('filters.range.ppm'), dir: 'asc', group: 'values' },
  { key: 'drive', label: t('filters.sort.drive'), dir: 'asc', group: 'values' },
  { key: 'paris', label: t('filters.sort.paris'), dir: 'asc', group: 'values' },
  { key: 'dpe', label: 'DPE', dir: 'asc', group: 'values' },
  { key: 'firstSeen', label: t('filters.sort.firstSeen'), dir: 'desc', group: 'values' },
  { key: 'status', label: t('filters.sort.status'), dir: 'asc', group: 'values' },
  // when the flat entered its current status; worded with that status when the filter keeps exactly one (sortLabel)
  { key: 'statusAt', label: t('filters.sort.statusAt'), dir: 'desc', group: 'values' },
  { key: 'rating', label: t('filters.sort.rating'), dir: 'desc', group: 'values' },
];
// A note often saturates (every flat under the full mark has 100 % on the cost, every "parking: oui" has 100 %): flats with
// the same note are then ordered by the measure behind it, best first, before falling back on the global score.
// [raw key, its "best first" direction]
const BEHIND = { 'c:cost': ['cost', 'asc'], 'c:surface': ['surface', 'desc'] };
const behindOf = key => BEHIND[key] || (key.startsWith('c:') && LINES.dests.includes(key.slice(2)) ? [`d:${key.slice(2)}`, 'asc'] : null);
const SORT = Object.fromEntries(SORTS.map(s => [s.key, s]));

// ---- rent or buy, custom criteria (docs/ARCHITECTURE.md §10.3, §8.2). setKind(household) puts the household's
// ranges, chips and sort keys in RANGES, FLAGS and SORTS (in place, like setLines): a household that buys gets those of
// deal.filterDefs / deal.sortDefs in place of the rent ones; each household criterion gets a filter (CUSTOM,
// view.custom; custom.filterDefs: three states for tri, a range for scale and number, several choices for enum) and a
// sort key 'c:<id>' on its note (sortValue). A household that rents without custom criterion: the lists above, as they are.
const BASE = { ranges: RANGES.slice(), flags: FLAGS.slice(), sorts: SORTS.slice(), values: { ...VALUES } };
export const CUSTOM = [];
const refill = (obj, entries) => { for (const k of Object.keys(obj)) delete obj[k]; Object.assign(obj, Object.fromEntries(entries)); };
// the group of the filter sheet a custom criterion goes in: its group's name when the sheet has it, else "Logement"
// A household criterion stores the French name of its group ("Logement", "Prix"...), whatever the language of the page.
const STORED_GROUP = { 'nouveautés': 'seen', 'lieu & source': 'lieu', 'score & suivi': 'suivi' };   // i18n-ok: names stored by custom criteria
export const customGroup = d => { const k = String(d.group || '').toLowerCase(); const g = GROUPS.find(([id]) => id === k); return g ? g[0] : STORED_GROUP[k] || 'logement'; };
export function setKind(hh) {
  RANGES.splice(0, RANGES.length, ...BASE.ranges); FLAGS.splice(0, FLAGS.length, ...BASE.flags); SORTS.splice(0, SORTS.length, ...BASE.sorts);
  refill(VALUES, Object.entries(BASE.values));
  const kind = deal.kindOf(hh), fd = deal.filterDefs(kind), sd = deal.sortDefs(kind);
  if (fd) {
    const at = Math.max(0, RANGES.findIndex(r => r.id === 'cost'));
    for (let i = RANGES.length - 1; i >= 0; i--) if (fd.hide.includes(RANGES[i].id)) RANGES.splice(i, 1);
    for (let i = FLAGS.length - 1; i >= 0; i--) if (fd.hide.includes(FLAGS[i].id)) FLAGS.splice(i, 1);
    RANGES.splice(at, 0, ...fd.ranges.map(({ value, ...r }) => r));
    for (const r of fd.ranges) VALUES[r.id] = (g, ctx) => r.value(g.l, ctx && ctx.settings, hh);
    FLAGS.unshift(...fd.flags.map(f => ({ id: f.id, group: f.group, label: f.label, exact: !!f.exact, tri: g => f.tri(g.l) })));
  }
  if (sd) {
    const at = Math.max(0, SORTS.findIndex(x => x.key === 'cost'));
    for (let i = SORTS.length - 1; i >= 0; i--) if (sd.hide.includes(SORTS[i].key)) SORTS.splice(i, 1);
    SORTS.splice(at, 0, ...sd.sorts.map(({ value, ...x }) => x));
    for (const x of sd.sorts) if (!fd || !fd.ranges.some(r => r.id === x.key)) VALUES[x.key] = (g, ctx) => x.value(g.l, ctx && ctx.settings, hh);
  }
  refill(RANGE, RANGES.map(r => [r.id, r])); refill(FLAG, FLAGS.map(f => [f.id, f])); refill(SORT, SORTS.map(x => [x.key, x]));
  CUSTOM.splice(0, CUSTOM.length, ...custom.filterDefs(hh));
  return kind;
}
const CUSTOM_VALUES = ['yes', 'no', 'unknown'];
const CUSTOM_KEY = /^x_[a-z0-9_]{1,40}$/;
const customDef = key => CUSTOM.find(d => d.key === key) || null;
// The filter value of a criterion the household does not have now (turned off, or the household not read yet): any of
// the shapes custom.filterDefs takes (a tri state, a range {min, max}, a list of choices), cleaned; null otherwise.
function looseCustom(x) {
  if (CUSTOM_VALUES.includes(x)) return x;
  if (Array.isArray(x)) { const p = [...new Set(x.filter(c => typeof c === 'string' && /^[a-z0-9_]{1,60}$/i.test(c)))]; return p.length ? p : null; }
  if (x && typeof x === 'object') {
    const min = isNum(x.min) ? x.min : null, max = isNum(x.max) ? x.max : null;
    if (min == null && max == null) return null;
    return min != null && max != null && min > max ? { min: max, max: min } : { min, max };
  }
  return null;
}
// A filter value of criterion `key`, cleaned by its definition (custom.filterDefs normalize); null: no filter.
const customValue = (key, x) => { if (x == null) return null; const d = customDef(key); return d ? (d.normalize ? d.normalize(x) : CUSTOM_VALUES.includes(x) ? x : null) : looseCustom(x); };
export const customWord = (d, value) => { if (d.word) return d.word(value); const o = (d.options || []).find(x => x[0] === value); return o ? o[1] : value; };
let LINES = { lines: CRITERIA, dests: ['drive', 'paris'] };
const critSort = ([k, label]) => ({ key: 'c:' + k, label, dir: 'desc', group: 'score' });
// The lines of the lens formula (an effective formula): the criteria a sort can read.
export function setLines(settings) { LINES = { lines: criteriaOf(settings), dests: destsOf(settings).filter(d => d.role === 'score').map(d => d.id) }; }
// The household criteria that are not a line of the lens formula (mode like or info): a sort key each, on their note.
const customSorts = () => CUSTOM.filter(d => !LINES.lines.some(x => x[0] === d.key)).map(d => critSort([d.key, d.label]));
// The sort keys offered: the score, one per line of the formula, the other household criteria, then the others.
export const sortChoices = () => [SORT.score, ...LINES.lines.map(critSort), ...customSorts(), ...SORTS.filter(s => s.key !== 'score' && !s.key.startsWith('c:'))];
const CRIT_KEY = /^c:[a-z0-9_]{1,40}$/i;
export const sortDef = key => {
  if (typeof key === 'string' && key.startsWith('c:')) {
    const l = LINES.lines.find(x => 'c:' + x[0] === key), d = l ? null : customDef(key.slice(2));
    return l ? critSort(l) : d ? critSort([d.key, d.label]) : SORT.score;
  }
  return SORT[key] || SORT.score;
};
// Words for the two directions of a key: "du moins cher au plus cher" ...
export function dirWords(key, dir) {
  const W = { cheap: ['cheapest', 'dearest'], small: ['smallest', 'largest'], short: ['shortest', 'longest'], old: ['oldest', 'newest'], status: ['advanced', 'lessAdvanced'], rating: ['lowRated', 'highRated'], dpe: [null, null], other: ['worst', 'best'] };
  const kind = { cost: 'cheap', rent: 'cheap', ppm: 'cheap', price: 'cheap', price_m2: 'cheap', surface: 'small', drive: 'short', paris: 'short', scoreGap: 'small', dpe: 'dpe', firstSeen: 'old', statusAt: 'old', status: 'status', rating: 'rating' }[key] || 'other';
  const w = kind === 'dpe' ? ['A', 'G'] : W[kind].map(x => t(`filters.dir.${x}`));
  return dir === 'asc' ? t('filters.dir.line', { a: w[0], b: w[1] }) : t('filters.dir.line', { a: w[1], b: w[0] });
}
// The label of a sort key in the view: "Date de passage en « À contacter »" when the status filter keeps exactly one
// status. labels: {status id: words}.
export function sortLabel(key, view, labels = {}) {
  const def = sortDef(key);
  if (def.key === 'statusAt' && view && Array.isArray(view.statuses) && view.statuses.length === 1) return t('filters.sortLabel.statusAt', { status: labels[view.statuses[0]] || view.statuses[0] });
  return def.label;
}
// Unknown (or out of reach) values always last, whatever the direction; ties by score, then by key (stable).
// cutLast: listings excluded by the hard cuts stay after the others (they are only shown on request).
export function sortGroups(list, sort, ctx, { cutLast = true } = {}) {
  const def = sortDef(sort && sort.key), dir = (sort && sort.dir) || def.dir, sign = dir === 'asc' ? 1 : -1;
  // second key of a criterion: its raw measure, in the same sense (best first when the best notes come first)
  const behind = behindOf(def.key), sign2 = behind ? (behind[1] === 'asc' ? 1 : -1) * (dir === def.dir ? 1 : -1) : 0;
  const num = v => (isNum(v) ? v : null);
  const rows = list.map(g => ({ g, v: num(valueOf(def.key, g, ctx)), w: behind ? num(valueOf(behind[0], g, ctx)) : null }));
  const sc = g => (g.result && isNum(g.result.score) ? g.result.score : 0), cut = g => (cutLast && g.result && g.result.cut ? 1 : 0);
  const gone = g => (g.status === 'removed' ? 1 : 0);      // withdrawn flats, when they are shown: always after the live ones
  rows.sort((a, b) => gone(a.g) - gone(b.g) || cut(a.g) - cut(b.g) || (a.v == null) - (b.v == null) || (a.v == null ? 0 : sign * (a.v - b.v))
    || (a.w == null || b.w == null ? 0 : sign2 * (a.w - b.w)) || sc(b.g) - sc(a.g) || (a.g.key < b.g.key ? -1 : a.g.key > b.g.key ? 1 : 0));
  return rows.map(r => r.g);
}
// What the current sort reads on a flat, in words, for the card: "Parking : 100 % (oui)", "Temps en voiture : 23 min".
// null for the global score (the ring shows it). names: {status: id => label}.
export function sortNote(key, g, ctx, names = {}) {
  const def0 = sortDef(key), def = { ...def0, label: named(def0.label, names) };
  const line = text => t('filters.sortNote.line', { label: def.label, text });
  if (def.key === 'score') return null;
  if (def.key === 'scoreOther') return line(!g.other ? t('filters.sortNote.unknown') : g.other.cut ? t('filters.sortNote.otherCut') : t('filters.sortNote.outOf100', { n: String(Math.round(g.other.score)) }));
  if (def.key === 'scoreGap') {
    const gap = scoreGap(g);
    return line(gap == null ? t('filters.sortNote.gapNone') : t(gap > 1 ? 'filters.sortNote.gapMany' : 'filters.sortNote.gapOne', { gap: String(gap), a: String(Math.round(g.result.score)), b: String(Math.round(g.other.score)), other: (names && names.other) || t('filters.sortNote.theOther') }));
  }
  if (def.key.startsWith('c:')) { const s = g.result && g.result.subs && g.result.subs[def.key.slice(2)]; return s ? line(`${s.unknown ? t('filters.sortNote.unknownDefault') : t('filters.sortNote.pct', { n: String(Math.round(s.sub * 100)) })}${s.raw ? ` (${s.raw})` : ''}`) : null; }
  const v = valueOf(def.key, g, ctx);
  if (def.key === 'status') return line(names.status ? names.status(ctx.stateOf(g).status) : ctx.stateOf(g).status);
  if (def.key === 'rating') return line(v == null ? t('filters.sortNote.notRated') : t('filters.sortNote.outOf5', { n: String(v) }));
  if (def.key === 'statusAt') {
    const e = ctx.enteredOf ? ctx.enteredOf(g) : null, st = ctx.stateOf(g).status, word = names.status ? names.status(st) : st;
    if (v == null) return t('filters.sortNote.statusAtUnknown', { word });
    return t('filters.sortNote.statusAt', { word, when: dayTime(new Date(v)), by: e && e.profile && names.profile ? t('filters.sortNote.by', { name: names.profile(e.profile) }) : '' });
  }
  if (v == null) return line(t('filters.sortNote.unknown'));
  if (v === Infinity) return line(t('filters.sortNote.noStation'));
  const text = { cost: () => t('filters.sortNote.perMonth', { v: fmtNum(v) }), rent: () => t('filters.sortNote.euros', { v: fmtNum(v) }), price: () => t('filters.sortNote.euros', { v: fmtNum(v) }), price_m2: () => t('filters.sortNote.eurosM2', { v: fmtNum(v) }), surface: () => t('filters.sortNote.m2', { v: fmtNum(v, 1) }), ppm: () => t('filters.sortNote.eurosM2', { v: fmtNum(v, 1) }),
    drive: () => t('filters.sortNote.min', { v: fmtNum(v) }), paris: () => t('filters.sortNote.min', { v: fmtNum(v) }), dpe: () => DPE_CLASSES[v - 1], firstSeen: () => dayTime(new Date(v)) }[def.key];
  return line(text ? text() : v);
}

// ---- the view
export function defaultView() {
  return { v: 2, sort: { key: 'score', dir: 'desc' }, ranges: {}, dpe: null, flags: [], flagsUnk: true, cities: [], sources: [], statuses: [], statusBy: null, statusSince: null, seen: null, newsPrev: null,
    favWho: 'mine', hideDiscarded: true, showRemoved: false, showCut: false, order: [] };
}
// Whatever was stored (older shape, hand-edited, damaged): a valid view, unknown keys dropped.
// ctx: the household as it is now, {me: the lens member, members: ids of the members who score, all: ids of every
// active member}; a view naming a member who is gone falls back to the default. Without ctx, any well-formed id passes.
// The favourites choice of the two-profile page is converted (§2.4): 'other' is the other member when exactly two
// score, else "anyone's" ('any'); 'both' is "everyone's" ('all').
export function cleanFavWho(raw, ctx = {}) {
  const scorers = Array.isArray(ctx.members) ? ctx.members : null;
  if (raw === 'mine' || raw === 'any' || raw === 'all') return raw;
  if (raw === 'both') return 'all';
  if (raw === 'other') { const o = scorers && scorers.length === 2 ? scorers.find(id => id !== ctx.me) : null; return o ? `member:${o}` : 'any'; }
  if (typeof raw === 'string' && raw.startsWith('member:')) { const id = raw.slice(7); return knownMember(id, scorers) && id !== ctx.me ? raw : 'mine'; }
  return 'mine';
}
export function sanitizeView(raw, ctx = {}) {
  const v = defaultView();
  if (!raw || typeof raw !== 'object') return v;
  // a criterion's key is kept even when the formula does not have it now (a criterion turned off then on again)
  if (raw.sort && (SORT[raw.sort.key] || CRIT_KEY.test(raw.sort.key))) v.sort = { key: raw.sort.key, dir: raw.sort.dir === 'asc' || raw.sort.dir === 'desc' ? raw.sort.dir : (SORT[raw.sort.key] || { dir: 'desc' }).dir };
  for (const r of RANGES) {
    const x = raw.ranges && raw.ranges[r.id]; if (!x || typeof x !== 'object') continue;
    const e = {};
    for (const b of r.bounds) if (isNum(x[b])) e[b] = Math.min(r.hi, Math.max(r.lo, x[b]));
    if (e.min != null && e.max != null && e.min > e.max) [e.min, e.max] = [e.max, e.min];
    if (e.min != null || e.max != null) { e.unk = r.known ? true : r.strict ? false : x.unk !== false; v.ranges[r.id] = e; }
  }
  if (raw.dpe && DPE_CLASSES.includes(raw.dpe.worst)) v.dpe = { worst: raw.dpe.worst, unk: raw.dpe.unk !== false };
  const strs = a => (Array.isArray(a) ? [...new Set(a.filter(s => typeof s === 'string' && s))] : []);
  v.flags = strs(raw.flags).filter(id => FLAG[id]);      // a chip of a removed taste is dropped
  v.flagsUnk = raw.flagsUnk !== false;
  // the former "Nouveautés (moins de 48 h)" chip is now the detection-date filter: the last 2 days
  const was48 = Array.isArray(raw.flags) && raw.flags.includes('fresh');
  v.seen = cleanSeen(raw.seen) || (was48 ? { preset: 'd2' } : null);
  if (v.seen && raw.newsPrev && (SORT[raw.newsPrev.key] || CRIT_KEY.test(raw.newsPrev.key)) && (raw.newsPrev.dir === 'asc' || raw.newsPrev.dir === 'desc')) v.newsPrev = { key: raw.newsPrev.key, dir: raw.newsPrev.dir };
  v.cities = strs(raw.cities); v.sources = strs(raw.sources); v.statuses = strs(raw.statuses).filter(s => STATUS_ORDER.includes(s));
  // views saved before v2 have neither: no author, no date of passage (nothing else to carry over: `statuses` is kept)
  v.statusBy = raw.statusBy === 'unknown' || knownMember(raw.statusBy, ctx.all || ctx.members) ? raw.statusBy : null;
  v.favWho = cleanFavWho(raw.favWho != null ? raw.favWho : raw.favView, ctx);
  v.statusSince = cleanSince(raw.statusSince);
  for (const [k, d] of SWITCHES) v[k] = typeof raw[k] === 'boolean' ? raw[k] : d;
  v.order = strs(raw.order).map(id => (id === 'flag:fresh' ? 'seen' : id));
  // the filters on custom criteria: kept for a criterion the household does not have now (turned off then on again)
  if (raw.custom && typeof raw.custom === 'object') {
    const c = Object.fromEntries(Object.entries(raw.custom).filter(([k]) => CUSTOM_KEY.test(k)).map(([k, x]) => [k, customValue(k, x)]).filter(([, x]) => x != null));
    if (Object.keys(c).length) v.custom = c;
  }
  return syncOrder(v);
}

const numUnit = (v, unit) => `${fmtNum(v, 1)}${unit ? ' ' + unit : ''}`;
function rangeLabel(r, e) {
  const tail = e.unk === false && !r.strict ? t('filters.knownOnly') : '';
  if (r.chip) return r.chip(e);
  if (r.choices) return t('filters.rangeAndMore', { n: String(e.min), short: r.short }) + tail;
  if (e.min != null && e.max != null) return `${r.short} ${e.min === e.max ? '' : t('filters.rangeFrom', { a: fmtNum(e.min, 1) })}${numUnit(e.max, r.unit)}${tail}`;
  return `${r.short} ${e.max != null ? '≤' : '≥'} ${numUnit(e.max != null ? e.max : e.min, r.unit)}${tail}`;
}
// Active filters, in a fixed order: [{id, label}]. names: {source: id => label, status: id => label, now, baseline}.
export function activeFilters(view, names = {}) {
  const out = [];
  if (view.seen) out.push({ id: 'seen', group: 'seen', label: seenLabel(view.seen, names) });
  for (const r of RANGES) { const e = view.ranges[r.id]; if (e && (e.min != null || e.max != null)) out.push({ id: r.id, group: r.group, label: named(rangeLabel(r, e), names) }); }
  if (view.dpe) out.push({ id: 'dpe', group: 'logement', label: `${t('filters.dpe', { worst: view.dpe.worst })}${view.dpe.worst === 'A' ? '' : t('filters.orBetter')}${view.dpe.unk === false ? t('filters.knownOnly') : ''}` });
  for (const f of FLAGS) if (view.flags.includes(f.id)) out.push({ id: 'flag:' + f.id, group: f.group, label: flagLabel(f, names.settings) + (!f.exact && view.flagsUnk === false ? t('filters.stated') : '') });
  for (const c of view.cities) out.push({ id: 'city:' + c, group: 'lieu', label: c });
  for (const s of view.sources) out.push({ id: 'source:' + s, group: 'lieu', label: names.source ? names.source(s) : s });
  for (const s of view.statuses) out.push({ id: 'status:' + s, group: 'suivi', label: t('filters.chip.status', { status: names.status ? names.status(s) : s }) });
  // who put it in its status / since when: only while the server keeps the history (names.logOff: not yet)
  if (view.statusBy && !names.logOff) out.push({ id: 'statusBy', group: 'suivi', label: view.statusBy === 'unknown' ? t('filters.chip.byUnknown') : t('filters.chip.by', { name: names.profile ? names.profile(view.statusBy) : view.statusBy }) });
  if (view.statusSince && !names.logOff) out.push({ id: 'statusSince', group: 'suivi', label: sinceLabel(view.statusSince, names) });
  for (const [k, d, label] of SWITCHES) if (view[k] !== d) out.push({ id: k, group: 'suivi', label });
  for (const [key, value] of Object.entries(view.custom || {})) { const d = customDef(key); if (d) out.push({ id: 'custom:' + key, group: customGroup(d), label: t('filters.chip.custom', { label: d.label, word: customWord(d, value) }) }); }
  return out;
}
// Order in which the filters were switched on (the empty state offers to remove the last one).
export function syncOrder(view) {
  const ids = activeFilters(view).map(f => f.id);
  view.order = [...view.order.filter(id => ids.includes(id)), ...ids.filter(id => !view.order.includes(id))];
  return view;
}
// A filter just set or changed becomes the last one.
export function touch(view, id) { view.order = view.order.filter(x => x !== id); return syncOrder(view); }
export function lastFilter(view, names) {
  const act = activeFilters(view, names), id = syncOrder(view).order[view.order.length - 1];
  return act.find(f => f.id === id) || act[act.length - 1] || null;
}
export function removeFilter(view, id) {
  const [kind, ...rest] = id.split(':'), val = rest.join(':'), drop = (k, x) => { view[k] = view[k].filter(y => y !== x); };
  if (RANGE[id]) delete view.ranges[id];
  else if (id === 'seen') setSeen(view, null);
  else if (id === 'statusBy') view.statusBy = null;
  else if (id === 'statusSince') view.statusSince = null;
  else if (id === 'dpe') view.dpe = null;
  else if (kind === 'flag') drop('flags', val);
  else if (kind === 'city') drop('cities', val);
  else if (kind === 'source') drop('sources', val);
  else if (kind === 'status') drop('statuses', val);
  else if (kind === 'custom') setCustom(view, val, null);
  else { const sw = SWITCHES.find(s => s[0] === id); if (sw) view[id] = sw[1]; }
  return syncOrder(view);
}
export function clearFilters(view) {
  const d = defaultView();
  setSeen(view, null);
  for (const k of Object.keys(d)) if (k !== 'sort' && k !== 'v') view[k] = d[k];
  delete view.custom;
  return view;
}
// The filter on a household criterion, by its kind (custom.filterDefs): 'yes' | 'no' | 'unknown' (tri, and scale too),
// {min, max} (range: scale in %, number in its unit), [choice | 'unknown', …] (multi); null, or a value its definition
// does not take, removes it.
export function setCustom(view, key, value) {
  const c = { ...(view.custom || {}) }, v = customValue(key, value);
  if (v != null) c[key] = v; else delete c[key];
  if (Object.keys(c).length) view.custom = c; else delete view.custom;
  return touch(view, 'custom:' + key);
}
// Set one end of a range (null = no limit). The entry disappears when no end is left.
export function setBound(view, id, bound, value) {
  const r = RANGE[id], e = { unk: !r.strict, ...(view.ranges[id] || {}) };
  if (value == null || !isNum(value)) delete e[bound]; else e[bound] = Math.min(r.hi, Math.max(r.lo, value));
  if (e.min == null && e.max == null) delete view.ranges[id]; else view.ranges[id] = e;
  return touch(view, id);
}

const rounded = (v, digits) => { const k = 10 ** digits; return Math.round(v * k) / k; };
// Does a flat pass the view's filters? Text search, removed / discarded / cut are included (ctx.stateOf gives the status).
export function passes(g, view, ctx) {
  const st = ctx.stateOf(g);
  if (!view.showRemoved && g.status === 'removed') return false;
  if (!view.showCut && g.result && g.result.cut) return false;
  if (view.hideDiscarded && st.status === 'ecarte' && !view.statuses.includes('ecarte')) return false;
  if (view.statuses.length && !view.statuses.includes(st.status)) return false;
  // who put the flat in its current status (with a status filter: one of those chosen, since it is in one of them),
  // and since when. A flat never given a status has no entry: it never passes these two. Without the history
  // (ctx.enteredOf absent: older server) they are ignored rather than hiding everything.
  if ((view.statusBy || view.statusSince) && ctx.enteredOf) {
    const e = ctx.enteredOf(g);
    if (!e) return false;
    if (view.statusBy && (view.statusBy === 'unknown' ? e.profile != null : e.profile !== view.statusBy)) return false;
    if (view.statusSince && !datePasses(VALUES.statusAt(g, ctx), view.statusSince, ctx)) return false;
  }
  if (view.cities.length && !view.cities.includes(g.l.city)) return false;
  if (view.sources.length && !g.members.some(m => view.sources.includes(m.source))) return false;
  for (const id of Object.keys(view.ranges)) {
    const r = RANGE[id], e = view.ranges[id]; if (!r) continue;
    let v = VALUES[id](g, ctx);
    if (v == null) { if (e.unk === false || r.strict) return false; continue; }
    if (Number.isFinite(v)) v = rounded(v, r.digits);
    if (e.max != null && v > e.max) return false;
    if (e.min != null && v < e.min) return false;
  }
  if (view.seen && !seenPasses(g, view.seen, ctx)) return false;
  if (view.dpe) {
    const i = VALUES.dpe(g);
    if (i == null) { if (view.dpe.unk === false) return false; } else if (i > DPE_CLASSES.indexOf(view.dpe.worst) + 1) return false;
  }
  for (const id of view.flags) {
    const f = FLAG[id]; if (!f) continue;
    const t = f.tri(g, ctx);
    if (t === false || (t == null && view.flagsUnk === false)) return false;
  }
  for (const [key, value] of Object.entries(view.custom || {})) { const d = customDef(key); if (d && !d.test(g.l, value)) return false; }
  return true;
}
export const filterGroups = (groups, view, ctx) => groups.filter(g => passes(g, view, ctx));
// How many flats have no value for a range (shown beside "inclure les inconnus").
export const unknownCount = (groups, id, ctx) => groups.filter(g => (id === 'seen' ? g.firstSeen : id === 'dpe' ? VALUES.dpe(g) : VALUES[id](g, ctx)) == null).length;
