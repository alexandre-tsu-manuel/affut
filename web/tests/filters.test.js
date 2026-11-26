// View filters and sorting (static/js/filters.js): unknown values, every sort key, directions, the list of criteria.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CRITERIA, DEFAULTS, score, hardCuts, costOf, rentCCOf } from '../static/js/scoring.js';
import { RANGES, FLAGS, SORTS, VALUES, defaultView, sanitizeView, activeFilters, removeFilter, clearFilters, setBound, lastFilter, passes, filterGroups,
  sortGroups, sortDef, dirWords, sortNote, valueOf, chateletMinutes, incomplete, incompleteFlat, approxPosition, pictureOf, unknownCount, syncOrder,
  GROUPS, SEEN_PRESETS, cleanSeen, seenBounds, seenPasses, seenLabel, setSeen, toggleNews, visitStep, VISIT_GAP_MS, dayKey } from '../static/js/filters.js';

const NOW = new Date('2026-11-12T12:00:00Z');
const hub = m => ({ walk: { offpeak: { min: { mid: m, lo: m, hi: m } }, peak: { min: { mid: m, lo: m, hi: m } } }, bike: null });
const L = (o = {}) => ({ rent: 1500, rent_cc: 1500, rent_basis: 'cc', total_cost_month: 1600, total_cost_complete: true, energy_cost_month: 100, surface: 75, surface_eff: 72,
  rooms: 3, bedrooms: 2, dpe: 'C', city: 'Trappes', parking: 'yes', photos: ['p'], lat: 48.9, has_features: true, drive: { mid: 20, lo: 18, hi: 22 },
  paris: { complete: true, hubs: { 'Châtelet-les-Halles': hub(35) } }, outdoor: { kind: 'balcon', cat_safe: null }, layout: { wc_separate: true, living_fits_sofa: null, office_room: null },
  summer: {}, aesthetic: {}, capped: { kind: null }, area: {}, ...o });
let n = 0;
const G = (o = {}, g = {}) => { const l = L(o), key = g.key || `s:${++n}`; return { key, l, members: [{ ...l, key, source: g.source || 'bienici' }], status: 'active', firstSeen: new Date('2026-11-01T00:00:00Z'), result: score(l, DEFAULTS), ...g }; };
const states = new Map();
const ctx = { settings: DEFAULTS, now: NOW, stateOf: g => states.get(g.key) || { status: 'nouveau', favourite: false } };
const view = o => ({ ...defaultView(), showCut: true, ...o });
const keys = list => list.map(g => g.key);

test('the sort keys follow the criteria of scoring.js, in the same order, with their labels', () => {
  const crit = SORTS.filter(s => s.key.startsWith('c:'));
  assert.deepEqual(crit.map(s => [s.key.slice(2), s.label]), CRITERIA);
  assert.equal(SORTS[0].key, 'score');
  for (const k of ['cost', 'rent', 'surfEff', 'ppm', 'drive', 'paris', 'dpe', 'firstSeen', 'status']) assert.ok(SORTS.some(s => s.key === k), k);
  assert.equal(new Set(SORTS.map(s => s.key)).size, SORTS.length);
  const g = G();
  for (const [k] of CRITERIA) assert.equal(typeof valueOf('c:' + k, g, ctx) === 'number' || valueOf('c:' + k, g, ctx) === null, true, k);
});

test('default direction per key', () => {
  const dir = Object.fromEntries(SORTS.map(s => [s.key, s.dir]));
  assert.deepEqual([dir.score, dir.cost, dir.rent, dir.surfEff, dir.ppm, dir.drive, dir.paris, dir.dpe, dir.firstSeen, dir['c:drive']], ['desc', 'asc', 'asc', 'desc', 'asc', 'asc', 'asc', 'asc', 'desc', 'desc']);
  assert.equal(sortDef('nope').key, 'score');
  assert.equal(dirWords('cost', 'asc'), 'du moins cher au plus cher');
  assert.equal(dirWords('c:parking', 'desc'), 'du meilleur au moins bon');
});

test('each raw sort key orders by its value, both directions, unknown always last', () => {
  const cases = {
    cost: [{ total_cost_month: 1400 }, { total_cost_month: 1900 }, { total_cost_month: null, rent: null, rent_cc: null }],
    rent: [{ rent_cc: 1200 }, { rent_cc: 1800 }, { rent_cc: null, rent: null }],
    surfEff: [{ surface_eff: 60 }, { surface_eff: 90 }, { surface_eff: null, surface: null }],
    ppm: [{ rent_cc: 1000, surface_eff: 100 }, { rent_cc: 2000, surface_eff: 50 }, { surface_eff: null, surface: null }],
    drive: [{ drive: { mid: 10 } }, { drive: { mid: 40 } }, { drive: null }],
    paris: [{ paris: { complete: true, hubs: { 'Châtelet-les-Halles': hub(20) } } }, { paris: { complete: true, hubs: { 'Châtelet-les-Halles': hub(50) } } }, { paris: { complete: false, hubs: {} } }],
    dpe: [{ dpe: 'A' }, { dpe: 'F' }, { dpe: null }],
  };
  for (const [key, [lo, hi, unk]] of Object.entries(cases)) {
    const a = G(lo, { key: 'lo' }), b = G(hi, { key: 'hi' }), u = G(unk, { key: 'unk' });
    assert.deepEqual(keys(sortGroups([u, b, a], { key, dir: 'asc' }, ctx, { cutLast: false })), ['lo', 'hi', 'unk'], key + ' asc');
    assert.deepEqual(keys(sortGroups([u, a, b], { key, dir: 'desc' }, ctx, { cutLast: false })), ['hi', 'lo', 'unk'], key + ' desc');
  }
});

test('date of first sight, status and score sorts', () => {
  const old = G({}, { key: 'old', firstSeen: new Date('2026-11-01T00:00:00Z') }), fresh = G({}, { key: 'fresh', firstSeen: new Date('2026-11-12T00:00:00Z') }), none = G({}, { key: 'none', firstSeen: null });
  assert.deepEqual(keys(sortGroups([none, old, fresh], { key: 'firstSeen', dir: 'desc' }, ctx)), ['fresh', 'old', 'none']);
  assert.deepEqual(keys(sortGroups([none, fresh, old], { key: 'firstSeen', dir: 'asc' }, ctx)), ['old', 'fresh', 'none']);
  states.set('old', { status: 'visite', favourite: true });
  assert.deepEqual(keys(sortGroups([fresh, old], { key: 'status', dir: 'asc' }, ctx)), ['old', 'fresh']);
  states.clear();
  const good = G({ total_cost_month: 1100, drive: { mid: 5 } }, { key: 'good' }), bad = G({ total_cost_month: 2100, drive: { mid: 40 } }, { key: 'bad' });
  assert.deepEqual(keys(sortGroups([bad, good], { key: 'score', dir: 'desc' }, ctx)), ['good', 'bad']);
  assert.deepEqual(keys(sortGroups([good, bad], { key: 'score', dir: 'asc' }, ctx)), ['bad', 'good']);
  assert.deepEqual(keys(sortGroups([bad, good], undefined, ctx)), ['good', 'bad']);            // no sort given: the score
});

test('a criterion sort uses its sub-score; a note given by default to an unknown value goes last', () => {
  const yes = G({ parking: 'yes' }, { key: 'yes' }), no = G({ parking: 'no' }, { key: 'no' }), unk = G({ parking: null }, { key: 'unk' });
  assert.equal(valueOf('c:parking', unk, ctx), null);                                          // although its note (0.4) beats "no" (0)
  assert.deepEqual(keys(sortGroups([unk, no, yes], { key: 'c:parking', dir: 'desc' }, ctx)), ['yes', 'no', 'unk']);
  assert.deepEqual(keys(sortGroups([unk, yes, no], { key: 'c:parking', dir: 'asc' }, ctx)), ['no', 'yes', 'unk']);
  for (const [k] of CRITERIA) assert.equal(sortGroups([yes, no, unk], { key: 'c:' + k, dir: 'desc' }, ctx).length, 3, k);
});

test('listings excluded by the hard cuts stay last in the list, not in a shortlist; ties are stable', () => {
  const cut = G({ rent: 2500, total_cost_month: 1000 }, { key: 'cut' }), ok = G({ total_cost_month: 1500 }, { key: 'ok' });
  assert.equal(cut.result.cut, true);
  assert.deepEqual(keys(sortGroups([cut, ok], { key: 'cost', dir: 'asc' }, ctx)), ['ok', 'cut']);
  assert.deepEqual(keys(sortGroups([cut, ok], { key: 'cost', dir: 'asc' }, ctx, { cutLast: false })), ['cut', 'ok']);
  const a = G({}, { key: 'a' }), b = G({}, { key: 'b' });
  assert.deepEqual(keys(sortGroups([b, a], { key: 'cost', dir: 'asc' }, ctx)), ['a', 'b']);
  assert.deepEqual(keys(sortGroups([b, a], { key: 'cost', dir: 'desc' }, ctx)), ['a', 'b']);
});

test('ranges: maximum, minimum, both, and values compared as the cards show them', () => {
  const g = G({ total_cost_month: 1800.4, surface_eff: 69.6, drive: { mid: 25 } });
  assert.ok(passes(g, view({ ranges: { cost: { max: 1800 } } }), ctx));                       // shown as 1 800 €
  assert.ok(!passes(g, view({ ranges: { cost: { max: 1775 } } }), ctx));
  assert.ok(passes(g, view({ ranges: { surfEff: { min: 70 } } }), ctx));                      // shown as 70 m²
  assert.ok(!passes(g, view({ ranges: { surfEff: { min: 71 } } }), ctx));
  assert.ok(passes(g, view({ ranges: { drive: { min: 20, max: 30 } } }), ctx));
  assert.ok(!passes(g, view({ ranges: { drive: { min: 26 } } }), ctx));
  assert.ok(!passes(g, view({ ranges: { drive: { max: 24 } } }), ctx));
  assert.ok(passes(g, view({ ranges: { rooms: { min: 3 }, bedrooms: { min: 2 }, score: { min: 10 }, ppm: { max: 22 }, rent: { max: 1500 }, surface: { min: 75 }, paris: { max: 35 } } }), ctx));
  assert.ok(!passes(g, view({ ranges: { rooms: { min: 4 } } }), ctx));
  assert.ok(!passes(g, view({ ranges: { score: { min: 99 } } }), ctx));
  assert.ok(!passes(g, view({ ranges: { paris: { min: 40 } } }), ctx));
});

test('the total cost falls back on the rent charges included', () => {
  const g = G({ total_cost_month: null, energy_cost_month: null, rent: 1450, rent_cc: 1450 });
  assert.equal(VALUES.cost(g, ctx), 1450);
  assert.equal(VALUES.rent(G({ rent_cc: null, rent: 1300, rent_basis: 'hc' }), ctx), null);   // a rent without charges is not a rent CC
  assert.equal(VALUES.surfEff(G({ surface_eff: null, surface: 66 })), 66);
});

test('unknown values pass a filter unless the user excludes them, for every range and for the DPE', () => {
  const blank = G({ total_cost_month: null, energy_cost_month: null, rent: null, rent_cc: null, surface: null, surface_eff: null, rooms: null, bedrooms: null, drive: null, dpe: null,
    paris: { complete: false, hubs: {} }, layout: {} });
  const set = { cost: { max: 1000 }, rent: { max: 800 }, ppm: { max: 12 }, surfEff: { min: 100 }, surface: { min: 100 }, rooms: { min: 5 }, bedrooms: { min: 4 }, drive: { max: 5 }, paris: { max: 15 } };
  for (const r of RANGES.filter(x => !x.known && !x.strict)) {
    assert.ok(set[r.id], r.id);
    assert.ok(passes(blank, view({ ranges: { [r.id]: { ...set[r.id] } } }), ctx), `${r.id}: unknown included by default`);
    assert.ok(passes(blank, view({ ranges: { [r.id]: { ...set[r.id], unk: true } } }), ctx), r.id);
    assert.ok(!passes(blank, view({ ranges: { [r.id]: { ...set[r.id], unk: false } } }), ctx), `${r.id}: unknown excluded on request`);
    assert.ok(!passes(G(), view({ ranges: { [r.id]: { ...set[r.id] } } }), ctx), `${r.id}: a known value outside the range is out`);
    assert.equal(unknownCount([blank, G()], r.id, ctx), 1, r.id);
  }
  assert.ok(passes(blank, view({ dpe: { worst: 'B', unk: true } }), ctx));
  assert.ok(!passes(blank, view({ dpe: { worst: 'B', unk: false } }), ctx));
  assert.ok(!passes(G({ dpe: 'N' }), view({ dpe: { worst: 'G', unk: false } }), ctx));         // "N" (not a class) counts as unknown
  assert.equal(unknownCount([blank, G()], 'dpe', ctx), 1);
});

test('DPE: the worst class accepted', () => {
  const pass = (dpe, worst) => passes(G({ dpe }), view({ dpe: { worst, unk: true } }), ctx);
  assert.ok(pass('A', 'A') && !pass('B', 'A'));
  assert.ok(pass('A', 'D') && pass('D', 'D') && !pass('E', 'D'));
  assert.ok(pass('G', 'G'));
});

test('Châtelet: the better of walking and cycling; known but out of reach is not "unknown"', () => {
  assert.equal(chateletMinutes(L()), 35);
  assert.equal(chateletMinutes(L({ paris: { complete: true, hubs: { 'Châtelet-les-Halles': { walk: hub(50).walk, bike: hub(31).walk } } } })), 31);
  assert.equal(chateletMinutes(L({ paris: { complete: false, hubs: {} } })), null);
  const far = G({ paris: { complete: true, hubs: { 'Châtelet-les-Halles': { walk: null, bike: null } } } }, { key: 'far' });
  assert.equal(VALUES.paris(far, ctx), Infinity);
  assert.ok(!passes(far, view({ ranges: { paris: { max: 60, unk: true } } }), ctx));           // no station within reach: over any maximum
  assert.deepEqual(keys(sortGroups([far, G({}, { key: 'near' })], { key: 'paris', dir: 'desc' }, ctx)), ['near', 'far']);
});

test('yes / no chips: a "no" is out, a "not stated" stays unless excluded', () => {
  const v = (flags, flagsUnk = true) => view({ flags, flagsUnk });
  assert.ok(passes(G({ parking: 'yes' }), v(['parking']), ctx) && passes(G({ parking: 'optional' }), v(['parking']), ctx));
  assert.ok(!passes(G({ parking: 'no' }), v(['parking']), ctx) && !passes(G({ parking: 'nearby' }), v(['parking']), ctx));
  assert.ok(passes(G({ parking: null }), v(['parking']), ctx) && !passes(G({ parking: null }), v(['parking'], false), ctx));
  assert.ok(passes(G(), v(['outdoor']), ctx) && !passes(G({ outdoor: { kind: null } }), v(['outdoor']), ctx));
  assert.ok(!passes(G({ outdoor: null, balcony: null, terrace: null }), v(['outdoor'], false), ctx));
  assert.ok(passes(G({ outdoor: { kind: 'jardin', cat_safe: true } }), v(['catsafe'], false), ctx));
  assert.ok(!passes(G({ outdoor: { kind: 'balcon', cat_safe: false } }), v(['catsafe']), ctx) && passes(G(), v(['catsafe']), ctx) && !passes(G(), v(['catsafe'], false), ctx));
  assert.ok(passes(G(), v(['wc'], false), ctx) && !passes(G({ layout: { wc_separate: false } }), v(['wc']), ctx));
  // "Grand séjour (≥ N m²)": N is layout.living_full of the formula in force; the former "Canapé de 4 m" chip of a saved view becomes it
  const big = m2 => G({ layout: { living_m2: m2 } });
  assert.ok(passes(G(), v(['living']), ctx) && !passes(G(), v(['living'], false), ctx) && !passes(big(29), v(['living']), ctx) && passes(big(30), v(['living'], false), ctx));
  { const s = JSON.parse(JSON.stringify(DEFAULTS)); s.layout.living_full = 25; assert.ok(passes(big(26), v(['living'], false), { ...ctx, settings: s }));
    assert.equal(activeFilters(v(['living']), { settings: s })[0].label, 'Grand séjour (≥ 25 m²)'); }
  assert.equal(activeFilters(v(['living']))[0].label, 'Grand séjour (≥ 30 m²)'); assert.ok(FLAGS.every(f => f.id !== 'sofa'));
  assert.deepEqual(sanitizeView({ flags: ['sofa', 'wc'] }).flags, ['living', 'wc']); assert.deepEqual(sanitizeView({ flags: ['sofa', 'living'] }).flags, ['living']);
  assert.ok(passes(G({ bedrooms: 2 }), v(['office'], false), ctx) && !passes(G({ bedrooms: 1 }), v(['office']), ctx));   // deduced from the bedrooms, as in the score
  assert.ok(passes(G({ capped: { kind: 'intermediate' } }), v(['capped']), ctx) && !passes(G(), v(['capped']), ctx));
  assert.ok(passes(G(), v(['photos', 'complete']), ctx) && !passes(G({ photos: [] }), v(['photos']), ctx));
  assert.ok(passes(G({ plan: true }), v(['plan']), ctx) && !passes(G(), v(['plan']), ctx) && !passes(G(), v(['plan'], false), ctx));   // "Avec plan": the gallery opens on the floor plan
  const fav = G(); states.set(fav.key, { status: 'nouveau', favourite: true });
  assert.ok(passes(fav, v(['fav']), ctx) && !passes(G(), v(['fav']), ctx));
  states.clear();
  assert.equal(FLAGS.length, 11);          // "Nouveautés (moins de 48 h)" became the detection-date filter (below)
});

test('a listing known through an alert e-mail: incomplete, its thumbnail as picture', () => {
  const mail = L({ photos: [], thumbnail_url: 'https://img.example/1.jpg', lat: null, has_features: false });
  assert.equal(incomplete(mail), true); assert.equal(pictureOf(mail), 'https://img.example/1.jpg');
  assert.equal(incomplete(L()), false); assert.equal(pictureOf(L()), 'p');
  assert.equal(incomplete(L({ photos: [] })), false);                                         // a full listing without photo is not "incomplete"
  assert.equal(pictureOf(L({ photos: [], thumbnail_url: 'javascript:alert(1)' })), null);
  assert.ok(!passes(G({ photos: [], thumbnail_url: 'https://img.example/1.jpg', lat: null }), view({ flags: ['complete'] }), ctx));
  // the read layer may hand the thumbnail over as the only photo: still incomplete, still "without photos"
  const asPhoto = L({ photos: ['https://img.example/1.jpg'], thumbnail_url: 'https://img.example/1.jpg', lat: null, has_features: false });
  assert.equal(incomplete(asPhoto), true); assert.equal(pictureOf(asPhoto), 'https://img.example/1.jpg');
  assert.ok(!passes(G({ photos: ['t'], thumbnail_url: 't' }), view({ flags: ['photos'] }), ctx));
  assert.equal(incomplete(L({ photos: ['t', 'u'], thumbnail_url: 't' })), false);
});

test('communes, sites, statuses; removed, discarded and cut listings', () => {
  const a = G({ city: 'Trappes' }, { key: 'a', source: 'jinka' }), b = G({ city: 'Chatou' }, { key: 'b' });
  assert.deepEqual(keys(filterGroups([a, b], view({ cities: ['Chatou', 'Bezons'] }), ctx)), ['b']);
  assert.deepEqual(keys(filterGroups([a, b], view({ sources: ['jinka'] }), ctx)), ['a']);
  const multi = { ...b, key: 'm', members: [{ key: 'm1', source: 'bienici' }, { key: 'm2', source: 'seloger' }] };
  assert.ok(passes(multi, view({ sources: ['seloger'] }), ctx));                               // any publication of the flat
  states.set('a', { status: 'ecarte', favourite: false }); states.set('b', { status: 'visite', favourite: false });
  assert.deepEqual(keys(filterGroups([a, b], view(), ctx)), ['b']);
  assert.deepEqual(keys(filterGroups([a, b], view({ hideDiscarded: false }), ctx)), ['a', 'b']);
  assert.deepEqual(keys(filterGroups([a, b], view({ statuses: ['ecarte'] }), ctx)), ['a']);    // asking for the discarded ones shows them
  assert.deepEqual(keys(filterGroups([a, b], view({ statuses: ['visite', 'contacte'] }), ctx)), ['b']);
  states.clear();
  const gone = G({}, { status: 'removed' }), cut = G({ rent: 2500 });
  assert.ok(!passes(gone, view(), ctx) && passes(gone, view({ showRemoved: true }), ctx));
  assert.ok(!passes(cut, defaultView(), ctx) && passes(cut, view(), ctx));
});

test('active filters: labels, order of activation, removal one by one, reset', () => {
  const v = defaultView(), names = { source: s => ({ jinka: 'Jinka' }[s] || s), status: s => ({ visite: 'Visité' }[s] || s) };
  const nb = s => s.replace(/[  ]/g, ' ');
  assert.deepEqual(activeFilters(v), []);
  assert.equal(lastFilter(v), null);
  setBound(v, 'surfEff', 'min', 70); setBound(v, 'cost', 'max', 1800); setBound(v, 'drive', 'min', 10); setBound(v, 'drive', 'max', 30); setBound(v, 'rooms', 'min', 3);
  v.dpe = { worst: 'D', unk: false }; v.flags.push('parking'); v.cities.push('Trappes'); v.sources.push('jinka'); v.statuses.push('visite'); v.showCut = true; syncOrder(v);
  assert.deepEqual(activeFilters(v, names).map(f => nb(f.label)), ['Coût total ≤ 1 800 €', 'Surface utile ≥ 70 m²', '3 pièces et plus', 'Voiture 10 à 30 min', 'DPE D ou mieux, connus seulement',
    'Parking', 'Trappes', 'Jinka', 'Statut : Visité', 'Exclues par les seuils affichées']);
  assert.deepEqual(activeFilters(v).map(f => f.group), ['prix', 'logement', 'logement', 'trajets', 'logement', 'logement', 'lieu', 'lieu', 'suivi', 'suivi']);
  assert.deepEqual(v.order.slice(0, 4), ['surfEff', 'cost', 'drive', 'rooms']);
  v.ranges.cost.unk = false; v.flagsUnk = false;
  assert.equal(nb(activeFilters(v)[0].label), 'Coût total ≤ 1 800 €, connus seulement');
  assert.equal(activeFilters(v).find(f => f.id === 'flag:parking').label, 'Parking, précisé');
  v.flags.push('wc'); syncOrder(v);
  assert.equal(lastFilter(v).id, 'flag:wc');
  removeFilter(v, 'flag:wc');
  assert.equal(lastFilter(v).id, 'showCut');
  for (const f of activeFilters(v)) removeFilter(v, f.id);
  assert.deepEqual(activeFilters(v), []); assert.deepEqual(v.order, []);
  assert.deepEqual({ ...v, sort: 0 }, { ...defaultView(), flagsUnk: false, sort: 0 });
  setBound(v, 'cost', 'max', 1500); v.sort = { key: 'cost', dir: 'asc' };
  clearFilters(v);
  assert.deepEqual(v, { ...defaultView(), sort: { key: 'cost', dir: 'asc' } });               // a reset of the filters keeps the sort order
  setBound(v, 'cost', 'max', 99999); assert.equal(v.ranges.cost.max, 3000);
  setBound(v, 'cost', 'max', null); assert.deepEqual(v.ranges, {});
});

test('a stored view is repaired: unknown keys dropped, bad values back to the defaults', () => {
  assert.deepEqual(sanitizeView(null), defaultView());
  assert.deepEqual(sanitizeView('x'), defaultView());
  const v = sanitizeView({ sort: { key: 'c:drive', dir: 'up' }, ranges: { cost: { max: '1800' }, drive: { min: 40, max: 10, unk: false }, nope: { max: 1 }, score: { min: 50, unk: false } },
    dpe: { worst: 'Z' }, flags: ['parking', 'nope', 'parking'], cities: ['Trappes', 3], statuses: ['visite', 'zzz'], showCut: 'yes', hideDiscarded: false, order: ['drive', 'gone'] });
  assert.deepEqual(v.sort, { key: 'c:drive', dir: 'desc' });
  assert.deepEqual(v.ranges, { drive: { min: 10, max: 40, unk: false }, score: { min: 50, unk: true } });
  assert.equal(v.dpe, null); assert.deepEqual(v.flags, ['parking']); assert.deepEqual(v.cities, ['Trappes']); assert.deepEqual(v.statuses, ['visite']);
  assert.equal(v.showCut, false); assert.equal(v.hideDiscarded, false);
  assert.equal(v.order[0], 'drive'); assert.ok(!v.order.includes('gone'));
  assert.deepEqual(sanitizeView({ sort: { key: 'zzz' } }).sort, { key: 'score', dir: 'desc' });
  assert.deepEqual(sanitizeView(JSON.parse(JSON.stringify(v))), v);                            // survives a round trip through storage
});

test('the whole set is sorted before it is cut into batches: 170 flats, 40 per batch, monotonic across every boundary', () => {
  // deterministic pseudo-random costs with many ties, a few unknown, a few excluded by the cuts; given in score order
  let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const all = Array.from({ length: 170 }, (_, i) => G({ total_cost_month: i % 17 === 0 ? null : 1000 + Math.floor(rnd() * 60) * 10, rent: i % 17 === 0 ? null : 1400, rent_cc: i % 17 === 0 ? null : 1400,
    drive: { mid: 5 + Math.floor(rnd() * 30) }, parking: ['yes', 'no', null][i % 3] }, { key: 'k' + String(i).padStart(3, '0') }));
  const byScore = sortGroups(all, { key: 'score', dir: 'desc' }, ctx);
  for (const dir of ['asc', 'desc']) {
    const sorted = sortGroups(byScore, { key: 'cost', dir }, ctx), sign = dir === 'asc' ? 1 : -1;
    assert.equal(sorted.length, 170); assert.equal(new Set(sorted.map(g => g.key)).size, 170);
    const batches = [0, 40, 80, 120, 160].map(i => sorted.slice(i, i + 40));
    assert.equal(batches.length, 5);
    const vals = sorted.map(g => VALUES.cost(g, ctx)), known = vals.filter(v => v != null);
    assert.equal(known.length, 160); assert.deepEqual(vals.slice(160), Array(10).fill(null));              // unknown last, in both directions
    for (let i = 1; i < known.length; i++) assert.ok(sign * (known[i] - known[i - 1]) >= 0, `${dir}: rank ${i} out of order`);
    for (let b = 1; b < 4; b++) assert.ok(sign * (VALUES.cost(batches[b][0], ctx) - VALUES.cost(batches[b - 1][39], ctx)) >= 0, `${dir}: boundary of batch ${b}`);
    // equal costs: by global score, then by key; never the order the flats came in
    for (let i = 1; i < 160; i++) if (vals[i] === vals[i - 1]) { const a = sorted[i - 1], b = sorted[i]; assert.ok(a.result.score > b.result.score || (a.result.score === b.result.score && a.key < b.key), `${dir}: tie at ${i}`); }
    // the same order whatever the order received (score order, reversed, shuffled)
    assert.deepEqual(keys(sortGroups(byScore.slice().reverse(), { key: 'cost', dir }, ctx)), keys(sorted));
    assert.deepEqual(keys(sortGroups(all.slice().sort((a, b) => (a.key.slice(2) + a.key < b.key.slice(2) + b.key ? -1 : 1)), { key: 'cost', dir }, ctx)), keys(sorted));
    // a batch is a slice of that one array: batches 1 to 3 put end to end are its first 120 flats
    assert.deepEqual(keys([...batches[0], ...batches[1], ...batches[2]]), keys(sorted.slice(0, 120)));
  }
});

test('a note that saturates is ordered by the measure behind it, then by the global score', () => {
  // three flats at 100 % on the cost (under the "full" amount), two cheaper ones with a worse global score
  const a = G({ total_cost_month: 1090, drive: { mid: 5 } }, { key: 'a' }), b = G({ total_cost_month: 900, drive: { mid: 40 } }, { key: 'b' }), c = G({ total_cost_month: 1000, drive: { mid: 20 } }, { key: 'c' }),
    d = G({ total_cost_month: 1500 }, { key: 'd' });
  assert.equal(valueOf('c:cost', a, ctx), 1); assert.equal(valueOf('c:cost', b, ctx), 1);
  assert.ok(a.result.score > c.result.score && c.result.score > b.result.score);
  assert.deepEqual(keys(sortGroups([a, b, c, d], { key: 'c:cost', dir: 'desc' }, ctx)), ['b', 'c', 'a', 'd']);   // cheapest first among the 100 %, not the best score
  assert.deepEqual(keys(sortGroups([a, b, c, d], { key: 'c:cost', dir: 'asc' }, ctx)), ['d', 'a', 'c', 'b']);    // and the exact reverse
  // no measure behind the parking note: equal notes fall back on the global score
  assert.deepEqual(keys(sortGroups([b, c, a], { key: 'c:parking', dir: 'desc' }, ctx)), ['a', 'c', 'b']);
});

test('the card says what the sort reads', () => {
  const nb = s => s && s.replace(/[\u00a0\u202f]/g, ' ');
  const g = G({ total_cost_month: 1219, parking: 'yes', dpe: 'B', drive: { mid: 23.4 } }, { firstSeen: new Date(2026, 10, 12, 14, 8) });
  assert.equal(sortNote('score', g, ctx), null);
  assert.equal(nb(sortNote('cost', g, ctx)), 'Coût total : 1 219 € par mois');
  assert.equal(nb(sortNote('c:parking', g, ctx)), 'Parking : 100 % (oui)');
  assert.equal(nb(sortNote('drive', g, ctx)), 'Temps en voiture : 23 min');
  assert.equal(sortNote('dpe', g, ctx), 'DPE : B');
  assert.equal(sortNote('firstSeen', g, ctx), 'Date de première vue : 12/11 à 14:08');
  assert.equal(sortNote('dpe', G({ dpe: null }), ctx), 'DPE : inconnu');
  assert.equal(nb(sortNote('c:parking', G({ parking: null }), ctx)), 'Parking : inconnu, note par défaut (inconnu)');
  assert.equal(sortNote('status', g, ctx, { status: s => ({ nouveau: 'Nouveau' }[s]) }), 'Statut de suivi : Nouveau');
});

test('"fiche incomplète" follows the server: the ad page of a Leboncoin / SeLoger listing captured or not; the position is another matter', () => {
  // captured ad page: complete, even with a thumbnail only, no features and a position at the centre of the commune
  const captured = L({ source: 'leboncoin', detail_complete: true, photos: [], thumbnail_url: 'https://img.example/1.jpg', has_features: false, lat: 48.9, loc_basis: 'city_level' });
  assert.equal(incomplete(captured), false); assert.equal(approxPosition(captured), true);
  // not captured yet: incomplete, even with photos and an exact position
  const card = L({ source: 'seloger', detail_complete: false, photos: ['a', 'b'], loc_basis: 'exact' });
  assert.equal(incomplete(card), true); assert.equal(approxPosition(card), false);
  // a collected site (null): never incomplete, whatever it lacks
  assert.equal(incomplete(L({ source: 'bienici', detail_complete: null, photos: [], lat: null, has_features: false })), false);
  // a server that does not say (undefined): the former guess
  assert.equal(incomplete(L({ photos: [], thumbnail_url: 'https://img.example/1.jpg', lat: null })), true);
  assert.deepEqual(['commune_centroid', 'city_level', 'blurred', 'exact', null].map(b => approxPosition({ loc_basis: b })), [true, true, false, false, false]);
  // a flat published twice is incomplete only if every publication is; the filter "Fiche complète" follows
  const both = { ...G(), members: [card, captured] }, none = { ...G(), members: [card, { ...card }] };
  assert.equal(incompleteFlat(both), false); assert.equal(incompleteFlat(none), true);
  assert.ok(passes(both, view({ flags: ['complete'] }), ctx) && !passes(none, view({ flags: ['complete'] }), ctx));
});

test('a rent stated without charges uses the estimated rent with charges: cuts, cost, filters, sort', () => {
  const hc = o => ({ rent: 1900, rent_cc: null, rent_hc: 1900, rent_basis: 'hc', charges: null, total_cost_month: null, energy_cost_month: null, total_cost_complete: false, ...o });
  const est = hc({ rent_cc_estimated: true, rent_cc_estimate: 2080, charges_estimate: { charges: 180, per_m2: 2.4, basis: 'commune', of: '78146', n: 23 } });
  assert.deepEqual(rentCCOf(L(est)), { value: 2080, estimated: true });
  assert.deepEqual(rentCCOf(L(hc())), { value: null, estimated: false });                       // no estimate: a bare rent is not a rent with charges
  assert.deepEqual(rentCCOf(L()), { value: 1500, estimated: false });
  assert.deepEqual(rentCCOf(L({ rent_cc: 1500, rent_cc_estimate: 9999 })), { value: 1500, estimated: false });   // a stated rent with charges always wins
  // hard cut "loyer CC ≤ 2 000 €": 1 900 € without charges passed before; with estimated charges it is over the limit
  assert.deepEqual(hardCuts(L(hc()), DEFAULTS).cuts, []);
  assert.deepEqual(hardCuts(L(est), DEFAULTS).cuts, ['loyer estimé 2080 € > 2000 €']);
  assert.deepEqual(hardCuts(L(hc({ rent: 1700, rent_hc: 1700, rent_cc_estimated: true, rent_cc_estimate: 1880 })), DEFAULTS).cuts, []);
  // rent per m² cut (rooms in shared flats): on the estimate too
  assert.ok(hardCuts(L(hc({ rent: 600, rent_hc: 600, rent_cc_estimated: true, rent_cc_estimate: 650, surface: 75 })), DEFAULTS).cuts.some(c => c.startsWith('8,7 €/m²')));
  // cost: the estimate when the backend gives no total; flagged, never "complete"
  assert.deepEqual([costOf(L(est)).total, costOf(L(est)).rent, costOf(L(est)).complete], [2080, 2080, false]);
  assert.equal(costOf(L(hc())).total, 1900);
  assert.equal(costOf(L({ ...est, total_cost_month: 2210, energy_cost_month: 130 })).total, 2210);                // the backend's total already holds the estimate
  // filters and sort "Loyer CC", price per m²
  const g = G(est, { key: 'est' }), bare = G(hc(), { key: 'bare' }), cheap = G({ rent_cc: 1950 }, { key: 'cheap' });
  assert.equal(VALUES.rent(g, ctx), 2080); assert.equal(VALUES.rent(bare, ctx), null); assert.equal(VALUES.ppm(g, ctx), 2080 / 72);
  assert.ok(!passes(g, view({ ranges: { rent: { max: 2000 } } }), ctx) && passes(g, view({ ranges: { rent: { max: 2100 } } }), ctx));
  assert.ok(passes(bare, view({ ranges: { rent: { max: 1000 } } }), ctx) && !passes(bare, view({ ranges: { rent: { max: 1000, unk: false } } }), ctx));
  assert.deepEqual(keys(sortGroups([bare, g, cheap], { key: 'rent', dir: 'asc' }, ctx, { cutLast: false })), ['cheap', 'est', 'bare']);
  assert.equal(score(L(est), DEFAULTS).subs.cost.raw.includes('charges estimées'), true);
});

// ---- detection date. Every date below is built in LOCAL time, as the page compares them (the tests pass in any zone).
const at = (d, h = 12, m = 0) => new Date(2026, 10, d, h, m);          // a moment of November 2026
const seenCtx = { ...ctx, now: at(18, 15, 30), baseline: at(17, 21, 40) };
const S_ = (d, h, m) => G({}, { key: `d${d}-${h ?? 12}-${m ?? 0}`, firstSeen: at(d, h, m) });
const pass = (g, seen, c = seenCtx) => passes(g, view({ seen }), c);

test('detection date, quick choices: whole local days back from today, the day N days ago included', () => {
  assert.deepEqual(SEEN_PRESETS.map(p => p[0]), ['d0', 'd1', 'd3', 'd7', 'visit']);
  assert.deepEqual(SEEN_PRESETS.map(p => p[1]), ["Aujourd'hui", 'Depuis hier', '3 derniers jours', '7 derniers jours', 'Depuis ma dernière visite']);
  assert.equal(GROUPS[0][0], 'seen');
  const d = id => ({ preset: id });
  assert.ok(pass(S_(18, 0, 0), d('d0')) && pass(S_(18, 15, 29), d('d0')) && !pass(S_(17, 23, 59), d('d0')));
  assert.ok(pass(S_(17, 0, 0), d('d1')) && !pass(S_(16, 23, 59), d('d1')));
  assert.ok(pass(S_(15, 0, 0), d('d3')) && !pass(S_(14, 23, 59), d('d3')));
  assert.ok(pass(S_(11, 0, 0), d('d7')) && !pass(S_(10, 23, 59), d('d7')));
  assert.equal(seenBounds(d('d3'), seenCtx).lo, +at(15, 0, 0));
  // the first days of a month: the days before belong to the month before
  assert.equal(seenBounds(d('d7'), { now: new Date(2026, 10, 3, 9, 0) }).lo, +new Date(2026, 9, 27));
  // a flat without a first-seen date never passes while the filter is on, and is counted for the hint "N sans date"
  const none = G({}, { firstSeen: null });
  for (const id of ['d0', 'd7', 'visit']) assert.ok(!pass(none, d(id)), id);
  assert.ok(!pass(none, { from: null, to: '2026-11-30' }) && passes(none, view({}), seenCtx));
  assert.equal(unknownCount([none, S_(18), G({}, { firstSeen: null })], 'seen', seenCtx), 2);
  // it adds up with the other filters
  assert.ok(!passes(G({ total_cost_month: 2000 }, { firstSeen: at(18) }), view({ seen: d('d0'), ranges: { cost: { max: 1500, unk: true } } }), seenCtx));
});

test('detection date, range of days "du ... au ...": both days included in local time, either end optional', () => {
  const r = { from: '2026-11-12', to: '2026-11-14' };
  assert.ok(pass(S_(12, 0, 0), r) && pass(S_(13), r) && pass(S_(14, 23, 59), r));
  assert.ok(!pass(S_(11, 23, 59), r) && !pass(S_(15, 0, 0), r));
  assert.ok(pass(G({}, { firstSeen: new Date(2026, 10, 14, 23, 59, 59, 999) }), r));
  assert.ok(pass(S_(12, 0, 0), { from: '2026-11-12', to: null }) && pass(S_(18), { from: '2026-11-12', to: null }) && !pass(S_(11, 23, 59), { from: '2026-11-12', to: null }));
  assert.ok(pass(S_(1), { from: null, to: '2026-11-14' }) && pass(S_(14, 23, 59), { from: null, to: '2026-11-14' }) && !pass(S_(15, 0, 0), { from: null, to: '2026-11-14' }));
  assert.ok(pass(S_(13, 0, 0), { from: '2026-11-13', to: '2026-11-13' }) && pass(S_(13, 23, 59), { from: '2026-11-13', to: '2026-11-13' }) && !pass(S_(14, 0, 0), { from: '2026-11-13', to: '2026-11-13' }));
  // what is stored is checked: ends put in order, impossible days and unknown choices dropped
  assert.deepEqual(cleanSeen({ from: '2026-11-14', to: '2026-11-12' }), r);
  assert.deepEqual(cleanSeen({ from: '2026-02-30', to: '2026-11-12' }), { from: null, to: '2026-11-12' });
  assert.equal(cleanSeen({ from: 'hier', to: null }), null); assert.equal(cleanSeen({ preset: 'd99' }), null); assert.equal(cleanSeen('d1'), null);
  assert.deepEqual(sanitizeView({ seen: { from: '2026-11-12', to: null, junk: 1 } }).seen, { from: '2026-11-12', to: null });
  assert.equal(dayKey(at(3, 23, 59)), '2026-11-03');
});

test('detection date: the chip of the active filter says the dates; removing it, or "Tout effacer", clears it', () => {
  const label = seen => activeFilters(view({ seen }), seenCtx).find(f => f.id === 'seen').label;
  assert.equal(label({ preset: 'd0' }), "Détectées aujourd'hui");
  assert.equal(label({ preset: 'd2' }), 'Détectées depuis le 16/11');
  assert.equal(label({ preset: 'd7' }), 'Détectées depuis le 11/11');
  assert.equal(label({ from: '2026-11-12', to: '2026-11-14' }), 'Détectées du 12/11 au 14/11');
  assert.equal(label({ from: '2026-11-16', to: null }), 'Détectées depuis le 16/11');
  assert.equal(label({ from: null, to: '2026-11-14' }), "Détectées jusqu'au 14/11");
  assert.equal(label({ from: '2026-11-14', to: '2026-11-14' }), 'Détectées le 14/11');
  assert.equal(label({ preset: 'visit' }), 'Depuis ma dernière visite (17/11 à 21:40)');
  assert.equal(seenLabel({ preset: 'visit' }, {}), 'Depuis ma dernière visite');
  assert.equal(activeFilters(view({ seen: { preset: 'd1' } }), seenCtx)[0].id, 'seen');          // first chip, as its group is the first of the sheet
  const v = sanitizeView({ seen: { preset: 'd3' }, flags: ['parking'] });
  assert.equal(lastFilter(setSeen(v, { preset: 'd1' })).id, 'seen');
  assert.equal(removeFilter(v, 'seen').seen, null); assert.deepEqual(v.flags, ['parking']);
  assert.equal(clearFilters(view({ seen: { from: '2026-11-12', to: null } })).seen, null);
  assert.equal(activeFilters(view({})).some(f => f.id === 'seen'), false);
});

test('"depuis ma dernière visite": after the reference, not at it; a first visit has nothing to compare with', () => {
  const visit = { preset: 'visit' };
  assert.ok(pass(S_(17, 21, 41), visit) && pass(S_(18), visit) && !pass(S_(17, 21, 40), visit) && !pass(S_(17, 21, 39), visit));
  assert.equal(seenBounds(visit, { ...seenCtx, baseline: null }), null);
  assert.ok(pass(S_(1), visit, { ...seenCtx, baseline: null }) && seenPasses(G({}, { firstSeen: null }), visit, { baseline: null }));
});

test('the visit record: a visit goes on while the page is seen again within 30 minutes; then the previous one becomes the reference', () => {
  const t0 = +at(17, 21, 0), min = 60000;
  assert.equal(VISIT_GAP_MS, 30 * min);
  let rec = visitStep(null, t0);
  assert.deepEqual(rec, { base: null, at: t0 });                              // very first visit: nothing is "new"
  rec = visitStep(rec, t0 + 3 * min); rec = visitStep(rec, t0 + 25 * min);    // reloads, a second tab, the periodic reload: same visit
  assert.deepEqual(rec, { base: null, at: t0 + 25 * min });
  assert.deepEqual(visitStep(rec, t0 + 50 * min), { base: null, at: t0 + 50 * min });      // 25 minutes without it: still the same
  const next = visitStep(rec, +at(18, 8, 0));                                 // back the next morning: a new visit
  assert.deepEqual(next, { base: t0 + 25 * min, at: +at(18, 8, 0) });
  assert.deepEqual(visitStep(next, +at(18, 8, 20)), { base: next.base, at: +at(18, 8, 20) });      // the reference holds for the whole visit
  assert.deepEqual(visitStep(next, +at(18, 8, 30)), { base: next.base, at: +at(18, 8, 30) });      // exactly 30 minutes: not over yet
  assert.equal(visitStep(next, +at(18, 8, 30) + 1).base, +at(18, 8, 0));                           // a moment more: over
  assert.deepEqual(visitStep({ base: 5, at: 100 }, 90), { base: 5, at: 100 });          // a clock going back never shortens a visit
  assert.deepEqual(visitStep({ base: 'x', at: 'y' }, t0), { base: null, at: t0 });      // damaged record: a first visit
  // the former storage (start of the last session only) is read as a visit that ended then
  assert.deepEqual(visitStep({ base: null, at: t0 }, +at(18, 8, 0)), { base: t0, at: +at(18, 8, 0) });
});

test('the "Nouveautés" shortcut: filter "depuis ma dernière visite" and latest first; again: the filter goes and the sort comes back', () => {
  const v = view({ sort: { key: 'cost', dir: 'asc' }, flags: ['parking'] });
  toggleNews(v);
  assert.deepEqual([v.seen, v.sort, v.newsPrev], [{ preset: 'visit' }, { key: 'firstSeen', dir: 'desc' }, { key: 'cost', dir: 'asc' }]);
  const kept = sanitizeView(JSON.parse(JSON.stringify(v)));                    // a reload in between
  assert.deepEqual([kept.seen, kept.sort, kept.newsPrev], [v.seen, v.sort, v.newsPrev]);
  toggleNews(kept);
  assert.deepEqual([kept.seen, kept.sort, kept.newsPrev, kept.flags], [null, { key: 'cost', dir: 'asc' }, null, ['parking']]);
  // removing the chip, or everything, puts the sort back too
  for (const undo of [x => removeFilter(x, 'seen'), clearFilters]) { const x = toggleNews(view({ sort: { key: 'rent', dir: 'desc' } })); undo(x); assert.deepEqual([x.seen, x.sort, x.newsPrev], [null, { key: 'rent', dir: 'desc' }, null]); }
  // a sort chosen meanwhile is kept
  const w = toggleNews(view({})); w.sort = { key: 'drive', dir: 'asc' }; toggleNews(w);
  assert.deepEqual([w.seen, w.sort, w.newsPrev], [null, { key: 'drive', dir: 'asc' }, null]);
  // another date chosen in the sheet keeps the date order until the filter is removed
  const y = toggleNews(view({})); setSeen(y, { preset: 'd3' });
  assert.deepEqual([y.sort.key, y.newsPrev], ['firstSeen', { key: 'score', dir: 'desc' }]);
  setSeen(y, null); assert.deepEqual(y.sort, { key: 'score', dir: 'desc' });
  // "depuis ma dernière visite" chosen in the sheet, without the shortcut: the shortcut then only removes it
  const z = setSeen(view({ sort: { key: 'cost', dir: 'asc' } }), { preset: 'visit' }); toggleNews(z);
  assert.deepEqual([z.seen, z.sort], [null, { key: 'cost', dir: 'asc' }]);
  assert.equal(sanitizeView({ newsPrev: { key: 'cost', dir: 'asc' } }).newsPrev, null);          // no filter: nothing to restore
});

test('a stored "Nouveautés (moins de 48 h)" chip becomes "2 derniers jours": never fewer flats than before', () => {
  const v = sanitizeView({ flags: ['fresh', 'parking'], order: ['flag:parking', 'flag:fresh'], sort: { key: 'cost', dir: 'asc' } });
  assert.deepEqual(v.seen, { preset: 'd2' }); assert.deepEqual(v.flags, ['parking']); assert.deepEqual(v.order, ['flag:parking', 'seen']);
  assert.equal(activeFilters(v, seenCtx).find(f => f.id === 'seen').label, 'Détectées depuis le 16/11');
  assert.ok(pass(S_(16, 0, 0), v.seen) && !pass(S_(15, 23, 59), v.seen));
  assert.ok(seenBounds(v.seen, seenCtx).lo <= seenCtx.now - 48 * 3.6e6);          // what was shown under 48 h still is
  assert.deepEqual(sanitizeView(JSON.parse(JSON.stringify(v))).seen, { preset: 'd2' });      // and it stays once stored in the new shape
  assert.deepEqual(sanitizeView({ flags: ['fresh'], seen: { preset: 'd7' } }).seen, { preset: 'd7' });
  assert.equal(sanitizeView({ flags: ['parking'] }).seen, null);
  assert.equal(defaultView().seen, null);
});

test('withdrawn flats: off by default, an explicit chip when shown, always sorted after the live ones', () => {
  assert.equal(defaultView().showRemoved, false);
  assert.equal(sanitizeView({}).showRemoved, false);
  const gone = G({ rent: 900, rent_cc: 900, total_cost_month: 950 }, { key: 'gone', status: 'removed' }), missing = G({}, { key: 'missing', status: 'missing' }), live = G({ rent: 1700, rent_cc: 1700, total_cost_month: 1800 }, { key: 'live' });
  assert.deepEqual(keys(filterGroups([gone, missing, live], view(), ctx)), ['missing', 'live']);             // "manquante" is not withdrawn
  assert.deepEqual(keys(filterGroups([gone, missing, live], view({ showRemoved: true }), ctx)), ['gone', 'missing', 'live']);
  assert.deepEqual(activeFilters(defaultView(), {}).map(f => f.id), []);
  assert.deepEqual(activeFilters(view({ showRemoved: true }), {}).filter(f => f.id === 'showRemoved').map(f => f.label), ['Annonces retirées affichées']);
  assert.equal(removeFilter(view({ showRemoved: true }), 'showRemoved').showRemoved, false);
  // the cheapest and best one is withdrawn: it still comes last, whatever the key and the direction
  for (const sort of [{ key: 'score', dir: 'desc' }, { key: 'cost', dir: 'asc' }, { key: 'cost', dir: 'desc' }, { key: 'firstSeen', dir: 'desc' }])
    assert.equal(keys(sortGroups([gone, live, missing], sort, ctx)).pop(), 'gone', JSON.stringify(sort));
  assert.equal(keys(sortGroups([gone, live, missing], { key: 'cost', dir: 'asc' }, ctx, { cutLast: false })).pop(), 'gone');
});
