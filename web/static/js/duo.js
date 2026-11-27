// Two profiles, two fully independent formulas: what the page shows about the OTHER profile's score, for information.
// Pure module (no DOM, no network), shared by the page and by the tests (node --test).
// Nothing here ever blends the two: no mean, no common score. Each number is one profile's own.
import { LIKES, DEFAULTS, score, criteriaOf, destsOf } from './scoring.js';
import { destTitle } from './dests.js';
import { ROWS, CURVES, thresholds, resolve } from './questions.js';
import * as deal from './deal.js';
import * as custom from './custom.js';
import { criteria as hhCriteria, kind as hhKind } from './household.js';
import { t, num } from './i18n.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);

// What a flat's score is for the other profile, as kept on each group: {score, cut, cuts}. null without a formula.
export function otherResult(l, settings) {
  if (!settings) return null;
  const r = score(l, settings);
  return { score: r.score, cut: r.cut, cuts: r.cuts };
}
// The small secondary mark beside the active profile's ring: "Chloé : 71", or "Chloé : exclu par ses seuils" when
// the other profile's own hard cuts exclude the flat. {text, cut, title}; null when there is no other score.
export function otherMark(other, name) {
  if (!other || !isNum(other.score) || !name) return null;
  const sc = String(Math.round(other.score));
  if (other.cut) return { text: t('duo.mark.cut', { name }), cut: true, score: null, title: t('duo.mark.cutTitle', { name, cuts: other.cuts.join(t('duo.sep')), score: sc }) };
  return { text: t('duo.mark.score', { name, score: sc }), cut: false, score: Math.round(other.score), title: t('duo.mark.scoreTitle', { name, score: sc }) };
}
// Value read by the "score de l'autre" sort key and filter: null (last, and out of the filter) when the other
// profile's cuts exclude the flat or when there is no other formula.
export const otherScore = g => (g.other && !g.other.cut && isNum(g.other.score) ? g.other.score : null);
// Gap between the two scores, in points (the cards show rounded scores: the gap is the gap of what is shown).
// null when either profile excludes the flat.
export function scoreGap(g) {
  const o = otherScore(g);
  return o == null || !g.result || g.result.cut || !isNum(g.result.score) ? null : Math.abs(Math.round(g.result.score) - Math.round(o));
}

// ---- "Vos coups de cœur communs": the flats that are in BOTH top-N (each top-N by its own profile's score, among
// the flats that profile's cuts keep) and / or starred by both. rows: [{key, mine, theirs, cutMine, cutTheirs,
// favMine, favTheirs, off}] (off: removed or set aside: never in a top, still listed when starred by both).
// Returns [{key, rankMine, rankTheirs, top, fav}] : starred by both first, then by the worse of the two ranks (the
// smallest k for which the flat is in both top-k), never by a blend of the two scores.
export function commonTop(rows, n = 20) {
  const rank = (score, cut) => new Map((rows || []).filter(r => !r.off && !r[cut] && isNum(r[score])).sort((a, b) => b[score] - a[score] || (a.key < b.key ? -1 : 1)).map((r, i) => [r.key, i + 1]));
  const mine = rank('mine', 'cutMine'), theirs = rank('theirs', 'cutTheirs'), out = [];
  for (const r of rows || []) {
    const a = mine.get(r.key) ?? null, b = theirs.get(r.key) ?? null, top = a != null && b != null && a <= n && b <= n, fav = !!(r.favMine && r.favTheirs);
    if (top || fav) out.push({ key: r.key, rankMine: a, rankTheirs: b, top, fav });
  }
  const worse = x => Math.max(x.rankMine ?? Infinity, x.rankTheirs ?? Infinity);
  return out.sort((x, y) => (y.fav - x.fav) || (worse(x) - worse(y)) || ((x.rankMine ?? Infinity) - (y.rankMine ?? Infinity)) || (x.key < y.key ? -1 : 1));
}

// ---- "Vos deux formules côte à côte" ------------------------------------------------------
const norm100 = (w, lines) => { const tot = lines.reduce((a, [k]) => a + Math.max(0, +w[k] || 0), 0) || 1; return k => Math.max(0, +w[k] || 0) / tot * 100; };
// Weights of the two formulas, each out of 100 on its own total: [{key, label, a, b, gap}]. The lines are those of the
// formulas (the household's destinations, its criteria turned on: scoring.js criteriaOf), the first one's order.
export function weightSides(a = DEFAULTS, b = DEFAULTS) {
  const lines = [...criteriaOf(a)], keys = new Set(lines.map(l => l[0]));
  for (const l of criteriaOf(b)) if (!keys.has(l[0])) lines.push(l);
  const wa = norm100(a.weights, criteriaOf(a)), wb = norm100(b.weights, criteriaOf(b));
  return lines.map(([key, label]) => ({ key, label, a: wa(key), b: wb(key), gap: Math.abs(wa(key) - wb(key)) }));
}
// Thresholds of the continuous criteria in each formula: [{key, unit, a: {comfort, bother}, b: {comfort, bother}, same}].
export function curveSides(a = DEFAULTS, b = DEFAULTS) {
  return Object.keys(CURVES).map(key => { const ta = thresholds(key, a), tb = thresholds(key, b); return { key, unit: CURVES[key].unit, a: ta, b: tb, same: ta.comfort === tb.comfort && ta.bother === tb.bother }; });
}
// Hard cuts of a formula in words, the ones switched on only: [{key, text}].
const CUT_TEXT = {
  rent: c => t('duo.cut.rent', { max: String(c.max) }), surface: c => t('duo.cut.surface', { min: String(c.min) }), rooms: c => t('duo.cut.rooms', { min: String(c.min) }), furnished: () => t('duo.cut.furnished'),
  ppm: c => t('duo.cut.ppm', { min: num(+c.min, 2) }), supermarket: c => t('duo.cut.supermarket', { max: String(c.max) }),
  parking: () => t('duo.cut.parking'), outdoor: () => t('duo.cut.outdoor'),
  ground_floor: () => t('duo.cut.groundFloor'), top_floor: () => t('duo.cut.topFloor'), high_floor: () => t('duo.cut.highFloor'),
  employer: () => t('duo.cut.employer'), employer_probable: () => t('duo.cut.employerProbable'),
};
// The cut of a destination (cuts[<id>], docs/ARCHITECTURE.md §9.2): "Travail en voiture : au plus 45 min", "Gare : au plus 40 min".
const destCutText = d => c => t('duo.cut.dest', { dest: d.mode === 'drive' ? t('duo.cut.drive', { label: d.label || t('duo.cut.car') }) : d.mode === 'bike' ? t('duo.cut.bike', { label: d.label || t('duo.cut.bikeName') }) : destTitle(d), max: String(c.max) });
// The cut keys of a formula and their words: its destinations first (scoring.js destsOf), then the others.
// A household that buys: the cuts of a sale (deal.cutLabels) in place of the rent ones; its custom criteria last
// (custom.cutText). A household that rents without custom criterion: the words above.
const cutTexts = s => {
  const hh = { criteria: hhCriteria(), search: { kind: hhKind() } }, dl = deal.cutLabels(hhKind());
  const base = { ...CUT_TEXT };
  if (dl) for (const k of dl.hide) delete base[k];
  const own = Object.fromEntries(custom.customOf(hh).map(c => [c.id, custom.cutText(c.id, hh)]).filter(([, txt]) => txt).map(([id, txt]) => [id, () => txt]));
  return { ...Object.fromEntries(destsOf(s).filter(d => d.role !== 'info').map(d => [d.id, destCutText(d)])), ...(dl ? dl.text : {}), ...base, ...own };
};
export function cutsOf(settings = DEFAULTS) {
  const T = cutTexts(settings);
  return Object.keys(T).filter(k => settings.cuts[k] && settings.cuts[k].on).map(key => ({ key, text: T[key](settings.cuts[key]) }));
}
// The cuts of both formulas on the same lines: [{key, a: text | null, b: text | null, same}].
export function cutSides(a = DEFAULTS, b = DEFAULTS) {
  const ca = Object.fromEntries(cutsOf(a).map(x => [x.key, x.text])), cb = Object.fromEntries(cutsOf(b).map(x => [x.key, x.text]));
  return Object.keys({ ...cutTexts(a), ...cutTexts(b) }).filter(k => ca[k] || cb[k]).map(key => ({ key, a: ca[key] || null, b: cb[key] || null, same: ca[key] === cb[key] }));
}
// Likes and dislikes (points on the note) of both formulas: [{key, label, a, b}], the features either one counts.
export function likeSides(a = DEFAULTS, b = DEFAULTS) {
  return LIKES.map(([key, label]) => ({ key, label, a: +((a.likes || {})[key]) || 0, b: +((b.likes || {})[key]) || 0 })).filter(x => x.a || x.b);
}
// Where each profile put each row of "Ce qui compte", for the two friezes drawn on one axis:
// [{id, pos: {profile id: position}}], the rows at least one of them rated. byProfile: {profile id: answers}.
export function rowSides(byProfile) {
  const res = Object.fromEntries(Object.entries(byProfile || {}).map(([p, ans]) => [p, resolve(ans)]));
  return ROWS.map(r => ({ id: r.id, pos: Object.fromEntries(Object.keys(res).filter(p => res[p].rows[r.id]).map(p => [p, res[p].rows[r.id].pos])) })).filter(x => Object.keys(x.pos).length);
}
