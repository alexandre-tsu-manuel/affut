// The household's destinations on a flat (static/js/dests.js) and where the page reads them: the comparison rows,
// the filters and the sort, the two formulas side by side. l.dest[id]: car/bike {mode, mid, lo, hi, estimate},
// transit {mode, door, complete}; null = not computed yet; {stale: true} = being recomputed (docs/ARCHITECTURE.md §6.2).
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { destFact, destFacts, factLine, journeyLegs, destTitle } = await import('../static/js/dests.js');
const { DEFAULTS, clone, score, effective, destsOf, criteriaOf } = await import('../static/js/scoring.js');
const { rowsFor, buildTable, summarize } = await import('../static/js/compare.js');
const { destMinutes, valueOf, setLines, sortChoices, sortDef, sortGroups, sanitizeView, named } = await import('../static/js/filters.js');
const { weightSides, cutsOf, cutSides } = await import('../static/js/duo.js');

const R = (min, via = 'Gare Nord') => ({ min, via, walk: 6, bike: null, bus: null });
const DOOR = (off, peak = off + 4) => ({ offpeak: R(off), peak: R(peak) });
// a household of three destinations: work by car, a station by transit, a club by bike, and a school for information
const DESTS = [
  { id: 'd_work', label: 'Travail', mode: 'drive', role: 'score', position: 0, members: [] },
  { id: 'd_gare', label: 'Gare', mode: 'transit', role: 'score', position: 1, members: [] },
  { id: 'd_club', label: 'Club', mode: 'bike', role: 'score', position: 2, members: [] },
  { id: 'd_ecole', label: 'École', mode: 'drive', role: 'info', position: 3, members: [] },
];
const HH = { revision: 1, name: 'Foyer test', members: [], destinations: DESTS, criteria: [], thresholds: {}, default_weights: { d_work: 20, d_gare: 15, d_club: 5 }, setup: { done: true, missing: [] } };
const S = () => effective(clone(DEFAULTS), HH);
const L = (dest, o = {}) => ({ key: 'x:' + (o.id || 1), source: 'x', source_id: String(o.id || 1), status: 'active', photos: [], rent: 1500, rent_basis: 'cc', rent_cc: 1500, surface: 75, rooms: 3,
  furnished: false, summer: {}, capped: { kind: null }, cap: null, area: {}, paris: null, drive: null, parking: 'yes', layout: {}, outdoor: {}, dest, ...o });
const DEST = (over = {}) => ({ d_work: { mode: 'drive', mid: 31, lo: 29, hi: 34, estimate: true }, d_gare: { mode: 'transit', door: DOOR(38), complete: true },
  d_club: { mode: 'bike', mid: 12, lo: 12, hi: 12, estimate: false }, d_ecole: { mode: 'drive', mid: 9, lo: 9, hi: 9, estimate: false }, ...over });

test('a destination on a flat: computed, not computed yet, being recomputed, out of the area', () => {
  const s = S(), d = id => destsOf(s).find(x => x.id === id);
  assert.deepEqual(destsOf(s).map(x => [x.id, x.primary]), [['d_work', true], ['d_gare', true], ['d_club', true], ['d_ecole', false]]);
  const ok = destFact(L(DEST()), d('d_work'), s);
  assert.equal(ok.state, 'ok'); assert.equal(ok.text, '29-34 min'); assert.equal(ok.estimate, true); assert.equal(factLine(ok), 'Travail en voiture : 29-34 min (en pointe, estimé)');
  const tc = destFact(L(DEST()), d('d_gare'), s);
  assert.equal(tc.state, 'ok'); assert.equal(tc.minutes, 38); assert.equal(tc.note, 'Gare Nord');               // off-peak by default
  s.d_gare = { ...(s.d_gare || {}), period: 'peak' }; assert.equal(destFact(L(DEST()), d('d_gare'), s).minutes, 42);
  assert.equal(destFact(L(DEST({ d_work: null })), d('d_work'), s).state, 'missing');
  assert.equal(destFact(L(DEST({ d_work: null })), d('d_work'), s).text, 'pas encore calculé');
  const stale = destFact(L(DEST({ d_club: { mode: 'bike', mid: 12, stale: true } })), d('d_club'), s);
  assert.equal(stale.state, 'stale'); assert.equal(stale.text, 'recalcul en cours');
  assert.equal(destFact(L(DEST({ d_gare: { mode: 'transit', door: null, complete: false } })), d('d_gare'), s).text, 'hors de la zone couverte');
  assert.equal(destFacts(L(DEST()), s).length, 4);                                                   // informative ones too
  // a stale value is neither scored nor cutting: the line is neutral, the cut does not exclude
  const cut = clone(s); cut.cuts.d_work = { on: true, max: 10 };
  assert.equal(score(L(DEST()), cut).cut, true);
  assert.equal(score(L(DEST({ d_work: { mode: 'drive', mid: 31, stale: true } })), cut).cut, false);
});

test('the journey of a destination ends at its label, never at a place written in the data', () => {
  const j = { legs: [{ kind: 'walk', min: 5 }, { kind: 'ride', mode: 'train', line: 'T4', from: 'A', to: 'B', min: 20 }, { kind: 'walk', min: 4, to_dest: true }] };
  const legs = journeyLegs(j, destTitle(DESTS[1]));
  assert.equal(legs[2].to, 'Gare'); assert.equal(legs[1].mode, 'train'); assert.equal(legs[1].to, 'B');
  assert.deepEqual(journeyLegs(null, 'x'), []);
  assert.equal(destTitle({ mode: 'transit' }), 'Transports en commun');
});

test('comparison: one row per destination of the formula, in its order, with its state', () => {
  const s = S(), env = { settings: s, now: new Date('2026-11-13T12:00:00Z') };
  const trips = rowsFor(env).filter(r => r.group === 'trajets' && (!r.when || r.when(env))).map(r => r.id);
  assert.deepEqual(trips, ['d_work', 'd_gare', 'd_club', 'd_ecole']);                               // no stations rows without the seed's
  const mk = (code, dest) => { const l = L(dest, { id: code }); const g = { key: l.key, code, l, members: [l], status: 'active', firstSeen: null, removedAt: null }; return { code, g, base: g, l, r: score(l, s), full: true }; };
  const a = mk('aa', DEST()), b = mk('bb', DEST({ d_work: null, d_gare: { stale: true } }));
  const rows = buildTable([a, b], env).flatMap(g => g.rows), row = id => rows.find(r => r.id === id);
  assert.equal(row('d_work').label, 'Travail en voiture, en heure de pointe');
  assert.equal(row('d_gare').label, 'Gare, porte à porte'); assert.equal(row('d_ecole').label, 'École en voiture, en heure de pointe (pour information)');
  assert.equal(row('d_work').cells[0].t, '29-34 min'); assert.equal(row('d_work').cells[1].t, 'pas encore calculé');
  assert.equal(row('d_gare').cells[1].t, 'recalcul en cours');
  assert.ok(rows.some(r => r.id === 'c_d_work') && rows.some(r => r.id === 'c_d_club'));             // a note per scored destination
  for (const r of rows) for (const x of r.cells) assert.doesNotMatch(x.t, /undefined|null|NaN/, r.id);
  const sum = summarize([a, mk('cc', DEST({ d_work: { mode: 'drive', mid: 50, lo: 50, hi: 50 } }))], env);
  assert.ok(sum.find(x => x.code === 'cc').cons.some(t => /voiture le plus long \(Travail\)/.test(t)), JSON.stringify(sum));
});

test('filters and sort read the household destinations; a criterion key survives in the saved view', () => {
  const s = S(), ctx = { settings: s };
  const g = (id, dest) => { const l = L(dest, { id }); return { key: l.key, l, members: [l], status: 'active', result: score(l, s) }; };
  const near = g(1, DEST({ d_club: { mode: 'bike', mid: 5, lo: 5, hi: 5 } })), far = g(2, DEST({ d_club: { mode: 'bike', mid: 25, lo: 25, hi: 25 } })), none = g(3, DEST({ d_club: null }));
  assert.equal(valueOf('drive', near, ctx), 31); assert.equal(valueOf('paris', near, ctx), 38);     // the main car and transit ones
  assert.equal(valueOf('d:d_club', far, ctx), 25); assert.equal(destMinutes(none.l, destsOf(s)[2], s), null);
  setLines(s);
  assert.ok(sortChoices().some(c => c.key === 'c:d_club')); assert.equal(sortDef('c:d_club').label, 'Club à vélo');
  assert.deepEqual(sortGroups([far, none, near], { key: 'c:d_club', dir: 'desc' }, ctx).map(x => x.key), ['x:1', 'x:2', 'x:3']);
  const v = sanitizeView({ sort: { key: 'c:d_club', dir: 'asc' } }); assert.deepEqual(v.sort, { key: 'c:d_club', dir: 'asc' });
  assert.equal(sanitizeView({ sort: { key: 'c:<b>', dir: 'asc' } }).sort.key, 'score');
  assert.equal(named('{trajet voiture}, en pointe', { drive: 'Travail' }), 'Travail en voiture, en pointe');
  assert.equal(named('{transports}', {}), 'Transports'); assert.equal(named('Temps vers {transports}', {}), 'Temps en transports');      // no region name without a destination label
  setLines(clone(DEFAULTS)); assert.equal(sortDef('c:d_club').key, 'score');                         // turned off: the score
});

test('two formulas side by side: the union of their lines, a destination cut in words', () => {
  const a = S(), b = effective(clone(DEFAULTS), HH);
  b.cuts.d_gare = { on: true, max: 40 };
  const w = weightSides(a, b);
  assert.deepEqual(w.map(x => x.key), criteriaOf(a).map(c => c[0]));
  assert.ok(Math.abs(w.reduce((t, x) => t + x.a, 0) - 100) < 1e-6);
  assert.deepEqual(cutsOf(b).filter(c => c.key === 'd_gare'), [{ key: 'd_gare', text: 'Gare : au plus 40 min' }]);
  const side = cutSides(a, b).find(c => c.key === 'd_gare'); assert.deepEqual([side.a, side.b], [null, 'Gare : au plus 40 min']);
  // one formula without a household (the seed's two destinations) against one with: every line of both
  const seed = weightSides(clone(DEFAULTS), a).map(x => x.key);
  assert.ok(seed.includes('drive') && seed.includes('d_work'));
});
