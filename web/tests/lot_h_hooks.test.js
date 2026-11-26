// Lot H, sub-lot H0 (docs/ARCHITECTURE-H.md §11.4): the hooks of the page towards custom.js and deal.js are neutral
// while the household rents and has no custom criterion, and deal.js already computes the monthly cost of §11.2.3.
import test from 'node:test';
import assert from 'node:assert/strict';
import { effective, mergeSettings, score, DEFAULTS } from '../static/js/scoring.js';
import { ITEM_IDS, FAMILIES, rowOf, setCustomCriteria } from '../static/js/questions.js';
import * as custom from '../static/js/custom.js';
import { kindOf, monthlyPayment, buyCost, WORDS } from '../static/js/deal.js';
import * as H from '../static/js/household.js';
import { listings as corpus, formulas as corpusFormulas } from './scoring_corpus.mjs';

test('deal.js: kind, monthly payment and the vector of §11.2.3', () => {
  assert.equal(kindOf(null), 'rent'); assert.equal(kindOf({}), 'rent');
  assert.equal(kindOf({ search: { kind: 'buy' } }), 'buy'); assert.equal(kindOf({ search: { kind: 'lease' } }), 'rent');
  assert.equal(monthlyPayment(315175, 3.6, 25), 1594.79);
  assert.equal(monthlyPayment(120000, 0, 20), 500);
  assert.equal(monthlyPayment(0, 3.6, 25), 0);
  const fin = { down_payment: 60000, rate_pct: 3.6, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5 };
  const c = buyCost({ price: 349000, condo_fees_year: 1800, energy_cost_month: 96 }, fin, null);
  assert.deepEqual([c.fees, c.capital, c.loan, c.insurance, c.total, c.complete], [26175, 315175, 1594.79, 78.79, 1919.59, false]);
  assert.deepEqual(c.missing, ['property_tax']);
  assert.equal(buyCost({ price: 349000 }, { ...fin, rate_pct: null }, null).total, null);
  assert.equal(buyCost({ price: 349000 }, null, null).total, null);
  const off = buyCost({ price: 349000, condo_fees_year: 1800, energy_cost_month: 96 }, fin, { _off: ['energy_cost'] });
  assert.equal(off.energy, null); assert.deepEqual(off.missing, ['property_tax']);
  assert.ok(WORDS.rent && WORDS.buy);
});

test('custom.js delivered neutral: no custom criterion leaves formula and notes as they are', () => {
  const hh = { criteria: [{ id: 'cost', kind: 'base', weight_key: 'cost', enabled: true, available: true }] };
  assert.deepEqual(custom.customOf(hh), []);
  assert.deepEqual(custom.customOf({ criteria: [{ id: 'x_calme', kind: 'custom' }] }).map(c => c.id), ['x_calme']);
  assert.equal(custom.keepKey('x_calme'), true); assert.equal(custom.keepKey('d_k3f9zq2m'), false);
  assert.deepEqual(custom.questionDefs(hh), []); assert.deepEqual(custom.filterDefs(hh), []); assert.equal(custom.cutText('x_calme', hh), null);
  const ls = corpus(), fs = corpusFormulas();
  for (const f of fs.slice(0, 3)) {
    const s = mergeSettings(f);
    for (const l of ls.slice(0, 20)) assert.deepEqual(score(l, s).unrated, []);
  }
  // an archived custom criterion's keys of a stored formula are kept, like those of an archived destination
  const kept = mergeSettings({ ...DEFAULTS, x_calme: { unknown: 0.5 }, weights: { ...DEFAULTS.weights, x_calme: 4 } });
  assert.deepEqual(kept.x_calme, { unknown: 0.5 }); assert.equal(kept.weights.x_calme, 4);
  const s = effective(DEFAULTS, hh);
  assert.equal('_custom' in s, false);
});

test('questions.js: setCustomCriteria without questions changes nothing; household accessors', () => {
  const before = [...ITEM_IDS], fam = JSON.stringify(FAMILIES);
  setCustomCriteria([{ id: 'x_calme', kind: 'custom', label: 'Calme' }]);
  setCustomCriteria([]);
  assert.deepEqual(ITEM_IDS, before); assert.equal(JSON.stringify(FAMILIES), fam); assert.equal(rowOf('x_calme'), null);
  H.setHousehold({ criteria: [{ id: 'cost', kind: 'base' }, { id: 'x_calme', kind: 'custom' }] });
  assert.equal(H.kind(), 'rent'); assert.equal(H.finance(), null); assert.deepEqual(H.sources(), []);
  assert.deepEqual(H.customCriteria().map(c => c.id), ['x_calme']);
  H.setHousehold({ search: { kind: 'buy' }, finance: { rate_pct: 3.6 }, sources: [{ id: 'bienici', enabled: true, supported: true }] });
  assert.equal(H.kind(), 'buy'); assert.equal(H.finance().rate_pct, 3.6); assert.equal(H.sources()[0].id, 'bienici');
});
