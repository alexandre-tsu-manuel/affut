// Lot H, sub-lot H2: the Réglages section « Louer ou acheter » (dealview.js), its pure parts. No DOM, no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { SECTIONS } from '../static/js/settingsview.js';
import { switchText, dealPatch, RATE_HINT, HINTS_TEXT } from '../static/js/dealview.js';

const settings = () => ({ search: { kind: 'rent', furnished: false, shared: false }, budget: { rent_max: 1500, surface_min: 60, rooms_min: 3, ppm_min: 9 },
  margins: { collect: { rent_max: 100 }, enrich: {}, estimate_min: 5 }, finance: null });
const form = (over = {}) => ({ kind: 'buy', saved: 'rent', confirmed: true, price_max: '350 000', collect_price: '10000',
  finance: { down_payment: '60 000', rate_pct: '3,6', years: '', insurance_pct: '', notary_pct: '', notary_pct_new: '' }, ...over });

test('the section is registered before « État »', () => {
  const ids = SECTIONS.map(s => s.id);
  assert.deepEqual(ids.slice(-2), ['deal', 'etat']);
  assert.equal(SECTIONS.find(s => s.id === 'deal').title, 'Louer ou acheter');
});

test('the switch says what happens (§11.2.6)', () => {
  assert.deepEqual(switchText('rent', 'rent'), []);
  const toBuy = switchText('rent', 'buy').join(' ');
  assert.match(toBuy, /Rien n'est supprimé/); assert.match(toBuy, /ne sont plus servies ni collectées/);
  assert.match(toBuy, /formules/); assert.match(toBuy, /prix maximal et le financement/);
  assert.match(switchText('buy', 'rent').join(' '), /Rien n'est supprimé/);
  assert.match(RATE_HINT, /Aucun taux n'est proposé/);
  assert.equal(HINTS_TEXT.replace(/ /g, ' '), "Champ vide : 25 ans, assurance 0,3 %, frais de notaire 7,5 % dans l'ancien et 2,5 % dans le neuf, apport 0 €.");
});

test('saving: a switch needs the confirmation; the rent settings stay as they are', () => {
  const t = settings(), before = JSON.stringify({ budget: { ...t.budget, price_max: undefined }, rent: t.margins.collect.rent_max, furnished: t.search.furnished });
  assert.deepEqual(dealPatch(settings(), form({ confirmed: false })).map(e => e.path), ['search.kind']);
  assert.deepEqual(dealPatch(t, form()), []);
  assert.equal(t.search.kind, 'buy'); assert.equal(t.budget.price_max, 350000); assert.equal(t.margins.collect.price_max, 10000);
  // empty fields take the assumptions shown; the rate never gets a default
  assert.deepEqual(t.finance, { down_payment: 60000, rate_pct: 3.6, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5 });
  assert.equal(JSON.stringify({ budget: { ...t.budget, price_max: undefined }, rent: t.margins.collect.rent_max, furnished: t.search.furnished }), before);
  const noRate = settings();
  dealPatch(noRate, form({ finance: { rate_pct: '' } }));
  assert.equal(noRate.finance.rate_pct, null);
  // errors go to their fields
  const bad = dealPatch(settings(), form({ price_max: '0', finance: { rate_pct: '25', years: '2,5' } })).map(e => e.path);
  assert.deepEqual(bad, ['budget.price_max', 'finance.rate_pct', 'finance.years']);
  // back to rent: confirmed, nothing of the purchase removed
  const back = { ...settings(), search: { kind: 'buy' }, finance: { rate_pct: 3 } };
  assert.deepEqual(dealPatch(back, form({ kind: 'rent', saved: 'buy' })), []);
  assert.equal(back.search.kind, 'rent'); assert.deepEqual(back.finance, { rate_pct: 3 });
  // the same kind again: no confirmation needed
  assert.deepEqual(dealPatch(settings(), form({ kind: 'rent', saved: 'rent', confirmed: false })), []);
});
