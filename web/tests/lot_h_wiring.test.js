// Lot H wired into the page (docs/ARCHITECTURE-H.md §11.4): filters, comparison, search and the cuts of the duo read
// deal.js and custom.js. A household that rents without custom criterion sees exactly what it saw before.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const F = await import('../static/js/filters.js');
const { rowsFor } = await import('../static/js/compare.js');
const { parseQuery, matchGroup, describe } = await import('../static/js/search.js');
const { cutsOf } = await import('../static/js/duo.js');
const H = await import('../static/js/household.js');
const { DEFAULTS, clone } = await import('../static/js/scoring.js');

const BUY = { search: { kind: 'buy' }, finance: { rate_pct: 3.6, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5, down_payment: 60000 } };
const CUSTOM = { criteria: [{ id: 'x_calme', kind: 'custom', label: 'Calme', group: 'Logement', enabled: true, available: true, custom: { answer: 'tri', polarity: 'good' } }] };
const ids = a => a.map(x => x.id || x.key);
const env = hh => ({ settings: clone(DEFAULTS), now: new Date('2026-11-13T12:00:00Z'), household: hh });

test('filters: renting without custom criterion keeps the lists; buying swaps the price ranges, chips and sorts, and back', () => {
  F.setKind(null);
  const r0 = ids(F.RANGES), f0 = ids(F.FLAGS), s0 = ids(F.SORTS);
  assert.deepEqual(F.CUSTOM, []);
  F.setKind({ search: { kind: 'rent' }, criteria: [] });
  assert.deepEqual([ids(F.RANGES), ids(F.FLAGS), ids(F.SORTS)], [r0, f0, s0]);
  F.setKind(BUY);
  assert.deepEqual(ids(F.RANGES).slice(0, 3), ['cost', 'price', 'price_m2']);
  assert.ok(!ids(F.RANGES).includes('rent') && !ids(F.RANGES).includes('ppm') && !ids(F.FLAGS).includes('capped'));
  assert.ok(ids(F.FLAGS).includes('new_build') && ids(F.SORTS).includes('price') && !ids(F.SORTS).includes('rent'));
  const g = { l: { deal: 'buy', price: 349000, surface: 70, condo_fees_year: 1800, energy_cost_month: 96, property_tax_year: 1200 }, members: [], result: { score: 50 } };
  const ctx = { settings: null, stateOf: () => ({ status: 'nouveau' }) };
  const view = F.sanitizeView({ ranges: { price: { max: 300000 }, rent: { max: 1000 } } });
  assert.deepEqual(Object.keys(view.ranges), ['price']);                // a rent range is dropped while the household buys
  assert.equal(F.passes(g, view, ctx), false);
  assert.equal(F.passes(g, F.sanitizeView({ ranges: { price: { max: 350000 } } }), ctx), true);
  assert.equal(F.sortNote('price', g, ctx), 'Prix : 349 000 €');
  F.setKind(null);
  assert.deepEqual([ids(F.RANGES), ids(F.FLAGS), ids(F.SORTS)], [r0, f0, s0]);
});

test('filters: a three-state filter per custom criterion, kept in view.custom', () => {
  F.setKind(CUSTOM);
  assert.deepEqual(F.CUSTOM.map(d => d.key), ['x_calme']);
  const ctx = { stateOf: () => ({ status: 'nouveau' }) };
  const yes = { l: { custom: { x_calme: 1 } }, members: [] }, no = { l: { custom: { x_calme: 0 } }, members: [] }, none = { l: {}, members: [] };
  const v = F.setCustom(F.defaultView(), 'x_calme', 'yes');
  assert.deepEqual(v.custom, { x_calme: 'yes' });
  assert.deepEqual([yes, no, none].map(g => F.passes(g, v, ctx)), [true, false, false]);
  assert.deepEqual(F.activeFilters(v).map(f => [f.id, f.group, f.label]), [['custom:x_calme', 'logement', 'Calme : oui']]);
  F.setCustom(v, 'x_calme', 'unknown');
  assert.deepEqual([yes, no, none].map(g => F.passes(g, v, ctx)), [false, false, true]);
  assert.deepEqual(F.sanitizeView(JSON.parse(JSON.stringify(v))).custom, { x_calme: 'unknown' });
  F.removeFilter(v, 'custom:x_calme');
  assert.equal(v.custom, undefined);
  assert.equal('custom' in F.sanitizeView({ custom: { x_calme: 'maybe', calme: 'yes' } }), false);
  F.setKind(null);
  assert.equal('custom' in F.defaultView(), false);
});

test('comparison: the rent rows without household; the cost rows of a sale; one row per custom criterion', () => {
  const rent = ids(rowsFor(env(null)));
  assert.deepEqual(ids(rowsFor(env({ search: { kind: 'rent' }, criteria: [] }))), rent);
  const buy = ids(rowsFor(env(BUY)));
  for (const k of ['price', 'price_m2', 'loan', 'insurance', 'fees']) assert.ok(buy.includes(k), k);
  for (const k of ['rent_cc', 'rent_hc', 'charges', 'ppm', 'capped']) assert.ok(!buy.includes(k), k);
  const rows = rowsFor(env(CUSTOM)), row = rows.find(r => r.id === 'x_calme');
  assert.equal(rows.length, rent.length + 1);
  assert.equal(row.group, 'logement');
  assert.deepEqual([row.get({ l: { custom: { x_calme: 1 } } }).t, row.get({ l: {} }).unknown], ['oui', true]);
  const cost = rowsFor(env(BUY)).find(r => r.id === 'cost').get({ l: { deal: 'buy', price: 349000, condo_fees_year: 1800, energy_cost_month: 96 } }, env(BUY));
  assert.equal(cost.v, 1920);
});

test('search: a bare number is the price of a sale, the rent of a rental', () => {
  const sale = { key: 's', l: { deal: 'buy', price: 349000, city: 'Valmont-sur-Seine' }, members: [] };
  const flat = { key: 'r', l: { rent: 1450, rent_cc: 1450, city: 'Valmont-sur-Seine' }, members: [] };
  const q = parseQuery('349000');
  assert.equal(matchGroup(sale, q), true); assert.equal(matchGroup(flat, q), false);
  assert.equal(matchGroup(flat, parseQuery("1450")), true); assert.equal(matchGroup(sale, parseQuery("1450")), false);
  H.setHousehold(null);
  assert.ok(describe(parseQuery('1450 €'), [flat]).some(s => s.startsWith('loyer = ')));
  H.setHousehold({ search: { kind: 'buy' } });
  assert.ok(describe(parseQuery('349000 €'), [sale]).some(s => s.startsWith('prix = ')));
  H.setHousehold(null);
});

test('duo: the cuts of a sale and of a custom criterion in words; renting, the words of before', () => {
  H.setHousehold(null);
  const s = clone(DEFAULTS); s.cuts.rent = { on: true, max: 1500 };
  const before = cutsOf(s).map(c => c.key);
  assert.ok(before.includes('rent'));
  H.setHousehold({ search: { kind: 'buy' } });
  const b = clone(DEFAULTS); b.cuts.rent = { on: true, max: 1500 }; b.cuts.price = { on: true, max: 400000 };
  const words = Object.fromEntries(cutsOf(b).map(c => [c.key, c.text]));
  assert.equal(words.rent, undefined);
  assert.equal(words.price, "prix d'au plus 400 000 €");
  H.setHousehold(CUSTOM);
  const c = clone(DEFAULTS); c.cuts.x_calme = { on: true };
  assert.equal(Object.fromEntries(cutsOf(c).map(x => [x.key, x.text])).x_calme, "Calme : écarter les annonces où ce n'est pas le cas");
  H.setHousehold(null);
});
