// Lot K, integration of KP (docs/ARCHITECTURE-K.md §12.2.7): the household criteria wired into the page modules that
// call custom.js — the filters (range and multi values, the sort on the criterion's note), the comparison (the cell of
// value(l, s)), the merge of the publications of one flat (store.mergeMembers) and the "indispensable" filters of the
// questions, worded from the household's budget rather than from any one household's numbers. Pure logic, no DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { effective, DEFAULTS, clone } from '../static/js/scoring.js';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const F = await import('../static/js/filters.js');
const { S, buildGroups } = await import('../static/js/store.js');
const { rowsFor } = await import('../static/js/compare.js');
const Q = await import('../static/js/questions.js');

// A registry entry of a household criterion, as GET api/household serves it (customcrit.entries).
const crit = (id, label, cust = {}) => ({
  id, label, group: 'Logement', kind: 'custom', weight_key: id, default_weight: 4, cuts: [id], questions: [id], likes: [],
  enabled: true, available: true, weight: 4,
  custom: { phrase: `Phrase de ${id}`, answer: 'tri', polarity: 'good', method: 'model', cut: false, ...cust },
});
const SEJOUR = crit('x_sejour', 'Grand séjour', { answer: 'number', unit: 'm²', curve: { zero: 18, full: 30, unknown: 0.4 }, origin: 'disk' });
const SOL = crit('x_sol', 'Sol', { answer: 'enum', values: { parquet: 1, carrelage: 0.4, moquette: 0.2 }, origin: 'disk' });
const INFO = crit('x_info', 'Info', { mode: 'info' });
const CALME = crit('x_calme', 'Calme');
const household = (criteria = [SEJOUR, SOL, INFO, CALME], thresholds = {}) => ({ destinations: [], thresholds, criteria });
const G = (key, custom, more = {}) => { const l = { key, custom, ...more }; return { key, l, members: [l], status: 'active', result: null }; };
const ctxOf = settings => ({ settings, stateOf: () => ({ status: 'nouveau' }) });

test('filters: a range or a multi value of a household criterion is taken, cleaned, worded, kept and applied', () => {
  const hh = household();
  F.setKind(hh);
  try {
    const v = F.defaultView();
    F.setCustom(v, 'x_sejour', { min: 28, max: 20 });
    F.setCustom(v, 'x_sol', ['parquet', 'unknown', 'beton', 'parquet']);
    F.setCustom(v, 'x_calme', 'yes');
    assert.deepEqual(v.custom, { x_sejour: { min: 20, max: 28 }, x_sol: ['parquet', 'unknown'], x_calme: 'yes' });
    const labels = Object.fromEntries(F.activeFilters(v).filter(f => f.id.startsWith('custom:')).map(f => [f.id, f.label]));
    assert.deepEqual(labels, { 'custom:x_sejour': 'Grand séjour : de 20 m² à 28 m²', 'custom:x_sol': 'Sol : parquet ou inconnu ou non évalué', 'custom:x_calme': 'Calme : oui' });
    // a value the criterion's kind does not take removes the filter
    const w = F.defaultView();
    F.setCustom(w, 'x_sejour', 'yes'); F.setCustom(w, 'x_sol', ['beton']); F.setCustom(w, 'x_calme', { min: 2 });
    assert.equal(w.custom, undefined);
    // kept from one visit to the next (sanitizeView), the bad ones dropped
    const back = F.sanitizeView(JSON.parse(JSON.stringify({ ...v, custom: { ...v.custom, x_info: 'maybe', bad: 'yes', X_up: 'yes' } })));
    assert.deepEqual(back.custom, v.custom);
    // applied to the flats: range on the number, choices on the enum (unknown and not evaluated together)
    const ctx = ctxOf(effective(DEFAULTS, hh));
    const pass = (custom, view) => F.passes(G('a', custom), view, ctx);
    const only = (key, value) => { const x = F.defaultView(); F.setCustom(x, key, value); return x; };
    const range = only('x_sejour', { min: 20, max: 28 });
    assert.deepEqual([{ x_sejour: { n: 24 } }, { x_sejour: { n: 31 } }, { x_sejour: null }, {}].map(c => pass(c, range)), [true, false, false, false]);
    const multi = only('x_sol', ['parquet', 'unknown']);
    assert.deepEqual([{ x_sol: { c: 'parquet' } }, { x_sol: { c: 'moquette' } }, { x_sol: null }, {}].map(c => pass(c, multi)), [true, false, true, true]);
    assert.equal(F.removeFilter(multi, 'custom:x_sol').custom, undefined);
  } finally { F.setKind(null); }
});

test('filters: a filter of a criterion the household does not have now keeps its shape until the criterion is back', () => {
  F.setKind(null);
  const raw = { custom: { x_sejour: { min: 20, max: null }, x_sol: ['parquet'], x_calme: 'no', x_bad: { min: 'x' }, x_worse: [3] } };
  const v = F.sanitizeView(raw);
  assert.deepEqual(v.custom, { x_sejour: { min: 20, max: null }, x_sol: ['parquet'], x_calme: 'no' });
  assert.deepEqual(F.activeFilters(v).filter(f => f.id.startsWith('custom:')), []);      // not shown while gone
  F.setKind(household());
  try { assert.equal(F.activeFilters(v).filter(f => f.id.startsWith('custom:')).length, 3); } finally { F.setKind(null); }
});

test('sort: every household criterion is a sort key on its note under the member\'s formula (sortValue), unknown last', () => {
  const hh = household();
  F.setKind(hh);
  try {
    const plain = effective(DEFAULTS, hh);
    F.setLines(plain);
    const keys = F.sortChoices().map(s => s.key);
    for (const k of ['c:x_sejour', 'c:x_sol', 'c:x_calme', 'c:x_info']) assert.equal(keys.filter(x => x === k).length, 1, k);
    assert.equal(F.sortDef('c:x_info').label, 'Info');
    const gs = [G('a', { x_sejour: { n: 20 } }), G('b', { x_sejour: { n: 28 } }), G('c', { x_sejour: null }), G('d', {})];
    const order = s => F.sortGroups(gs, { key: 'c:x_sejour', dir: 'desc' }, ctxOf(s)).map(g => g.key);
    assert.deepEqual(order(plain), ['b', 'a', 'c', 'd']);
    // a member whose curve falls (the smaller the better): the same flats in the other order, the unknown ones still last
    const small = effective({ ...clone(DEFAULTS), x_sejour: { zero: 30, full: 18 } }, hh);
    assert.deepEqual(order(small), ['a', 'b', 'c', 'd']);
    assert.deepEqual(F.sortGroups(gs, { key: 'c:x_sejour', dir: 'asc' }, ctxOf(small)).map(g => g.key), ['b', 'a', 'c', 'd']);
    // the same value as custom.filterDefs' sortValue, for a criterion of mode info too
    const d = F.CUSTOM.find(x => x.key === 'x_sejour');
    assert.equal(F.valueOf('c:x_sejour', gs[0], ctxOf(small)), d.sortValue(gs[0].l, small));
    assert.equal(F.valueOf('c:x_info', G('i', { x_info: 1 }), ctxOf(plain)), 1);
    assert.equal(F.valueOf('c:x_info', G('i', { x_info: null }), ctxOf(plain)), null);
    // an enum: the member's notes
    const sol = [G('p', { x_sol: { c: 'moquette' } }), G('q', { x_sol: { c: 'parquet' } }), G('r', { x_sol: { c: 'carrelage' } })];
    assert.deepEqual(F.sortGroups(sol, { key: 'c:x_sol', dir: 'desc' }, ctxOf(plain)).map(g => g.key), ['q', 'r', 'p']);
  } finally { F.setKind(null); F.setLines(DEFAULTS); }
});

test('compare: the row of a household criterion reads value(l, s) under the member\'s formula, with its evidence as text', () => {
  const hh = household();
  const small = effective({ ...clone(DEFAULTS), x_sejour: { zero: 30, full: 18 } }, hh);
  const env = { settings: small, household: hh };
  const row = id => rowsFor(env).find(r => r.id === id);
  assert.ok(row('x_sejour') && row('x_sol') && row('x_info') && row('x_calme'));
  const l = { custom: { x_sejour: { n: 24 }, x_sol: { c: 'beton' }, x_calme: null },
    custom_detail: { x_sejour: { evidence: 'séjour <b>de 24 m²</b>' }, x_calme: { evidence: 'rue passante' } } };
  const num = row('x_sejour').get({ l }, env);
  assert.deepEqual([num.t, num.v, num.unknown, num.note], ['24 m²', 50, false, '« séjour <b>de 24 m²</b> »']);    // drawn as text by compareview
  assert.equal(row('x_sejour').get({ l }, { settings: effective(DEFAULTS, hh), household: hh }).v, 50);
  assert.equal(row('x_sejour').get({ l: { custom: { x_sejour: { n: 21 } } } }, env).v, 75);
  const en = row('x_sol').get({ l }, env);                  // a value without a note: its words, no bar
  assert.deepEqual([en.t, en.v, en.unknown], ['beton', null, false]);
  const unk = row('x_calme').get({ l }, env);
  assert.deepEqual([unk.t, unk.v, unk.unknown, unk.note], ["l'annonce ne le dit pas", null, true, '« rue passante »']);
  const miss = row('x_info').get({ l }, env);
  assert.deepEqual([miss.t, miss.v, miss.unknown], ['non évalué', null, true]);
});

test('store: the merged listing of a flat published several times completes l.custom from the other publications', () => {
  const hh = household([SEJOUR, crit('x_solo', 'Seul', { merge: { publications: 'none' } }), CALME]);
  const L = (key, o) => ({ key, source: key.split(':')[0], source_id: key.split(':')[1], status: 'active', rent: 1500, photos: [], dup_group: 'dup-1',
    first_seen: '2026-11-10T08:00:00Z', last_seen: '2026-11-12T08:00:00Z', removed_at: null, summer: {}, capped: {}, ...o });
  const before = S.household;
  S.household = hh;
  try {
    const [g] = buildGroups([
      L('pap:1', { rent: 1400, dup: { kind: 'same', primary: true }, custom: { x_sejour: null, x_solo: null } }),
      L('seloger:2', { dup: { kind: 'same', primary: false }, custom: { x_sejour: { n: 26 }, x_solo: 1, x_calme: 0 } })]);
    assert.equal(g.l.rent, 1400);
    assert.deepEqual(g.l.custom, { x_sejour: { n: 26 }, x_solo: null, x_calme: 0 });
    assert.deepEqual(g.members[0].custom, { x_sejour: null, x_solo: null });         // each publication keeps its own
    // no publication with `custom`: nothing added
    const [h] = buildGroups([L('pap:3', { dup_group: null, dup: null })]);
    assert.equal(h.l.custom, undefined);
  } finally { S.household = before; }
});

test('questions: the "indispensable" filters say the member\'s own limit, the surface one from the household budget', () => {
  const at = (row, s) => Q.rowOf(row).must.textFor(s);
  const budget = effective({}, household([], { surface_min: 52 }));          // a member who has not set the surface yet
  assert.equal(at('c_surface', budget), 'Exclure les annonces de moins de 52 m²');
  assert.equal(Q.applyMust(Q.rowOf('c_surface'), effective({}, household([], {}))).cuts.surface.min, 40);
  assert.equal(Q.rowOf('c_surface').must.active(budget), true);                      // the budget's cut is already that one
  assert.equal(at('c_surface', DEFAULTS), 'Exclure les annonces de moins de 40 m²');
  // the member's own curve (what they answered) moves it
  const answered = { ...clone(DEFAULTS), surface: { ...DEFAULTS.surface, curve: [[35, 0], [60, 0.5], [90, 1]] } };
  assert.equal(at('c_surface', answered), 'Exclure les annonces de moins de 35 m²');
  assert.equal(Q.applyMust(Q.rowOf('c_surface'), answered).cuts.surface.min, 35);
  assert.equal(at('c_drive', DEFAULTS), 'Exclure les annonces à plus de 40 min de voiture');
  assert.equal(at('p_paris', DEFAULTS), 'Exclure les annonces à plus de 60 min en transports');
  assert.equal(at('p_supermarket', DEFAULTS), "Exclure les annonces à plus de 20 min à pied d'un supermarché");
  // the words without a formula carry no number at all
  for (const r of Q.ROWS.filter(x => x.must && x.must.textFor)) assert.ok(!/\d/.test(r.must.text), r.must.text);
});
