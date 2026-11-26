// Renting or buying (docs/ARCHITECTURE.md §10): what deal.js gives the page for a SALE, the words by kind, and the
// glossary of a household that buys. Pure functions only: no DOM, no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as deal from '../static/js/deal.js';
import { gloss, checkGloss, setGlossary, BUY_GLOSSARY, GLOSSARY } from '../static/js/gloss.js';

const FIN = { down_payment: 60000, rate_pct: 3.6, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5 };
const HH = { search: { kind: 'buy' }, finance: FIN, thresholds: { price_max: 350000 } };
const sale = (over = {}) => ({ deal: 'buy', price: 349000, surface: 70, condo_fees_year: 1800, energy_cost_month: 96, sale_kind: 'standard', ...over });
const rental = { rent: 1400, rent_basis: 'cc', surface: 70 };
const plain = s => String(s).replace(/[  ]/g, ' ');
const RENT_WORDS = /loyer|locat|meubl/i;

test('the vector of §10.2: 1 919,59 €, incomplete, the property tax missing; in words', () => {
  const c = deal.buyCost(sale(), FIN, null);
  assert.equal(c.total, 1919.59); assert.equal(c.complete, false); assert.deepEqual(c.missing, ['property_tax']);
  const pb = deal.priceBlock(sale(), null, HH);
  assert.equal(pb.kind, 'buy');
  assert.equal(plain(pb.main), '≈ 1 920 € par mois');
  assert.equal(plain(pb.sub), 'mensualité 1 595 € · assurance 79 € · charges copro 150 € · énergie 96 € · taxe foncière non précisée');
  assert.equal(plain(pb.price), '349 000 €'); assert.equal(plain(pb.priceM2), '4 986 €/m²');
  // French numbers: no-break spaces only, never a plain space inside a number or before the unit
  for (const t of [pb.main, pb.sub, pb.price]) { assert.doesNotMatch(t, /\d \d|\d €/); }
  assert.match(pb.main, /1 920 €/);
  // the effective formula carries the finance and the criterion energy_cost off drops the energy part
  const off = deal.priceBlock(sale(), { _finance: FIN, _off: ['energy_cost'] }, null);
  assert.ok(!off.parts.some(p => p.key === 'energy')); assert.equal(off.total, 1823.59);
  assert.deepEqual(deal.priceBlock(rental, null, HH), { kind: 'rent' });
});

test('zero rate, finance absent, price unknown', () => {
  const zero = deal.buyCost(sale({ condo_fees_year: null, energy_cost_month: null }), { ...FIN, rate_pct: 0 }, null);
  assert.equal(zero.loan, Math.round(315175 / 300 * 100) / 100); assert.equal(zero.total, Math.round((315175 / 300 + 315175 * 0.3 / 1200) * 100) / 100);
  const none = deal.priceBlock(sale(), null, { finance: null });
  assert.equal(none.total, null); assert.equal(plain(none.main), '349 000 €'); assert.equal(none.reason, 'rate');
  assert.match(none.sub, /taux d'emprunt non saisi/);
  const noRate = deal.priceBlock(sale(), { _finance: { ...FIN, rate_pct: null } }, null);
  assert.equal(noRate.reason, 'rate');
  const unknown = deal.priceBlock(sale({ price: null }), null, HH);
  assert.equal(unknown.main, 'prix inconnu'); assert.equal(unknown.reason, 'price');
});

test('the price fallback and the default scale of the monthly cost', () => {
  assert.equal(deal.priceNote(175000, 350000), 1); assert.equal(deal.priceNote(100000, 350000), 1);
  assert.equal(deal.priceNote(262500, 350000), 0.5); assert.equal(deal.priceNote(350000, 350000), 0); assert.equal(deal.priceNote(400000, 350000), 0);
  assert.equal(deal.priceNote(300000, null), null); assert.equal(deal.priceNote(null, 350000), null);
  const sc = deal.costScale(FIN, 350000), at = deal.buyCost({ price: 350000 }, FIN, null).total;
  assert.equal(sc.zero, Math.round(at)); assert.equal(sc.full, Math.round(sc.zero / 2));
  assert.equal(deal.costScale({ ...FIN, rate_pct: null }, 350000), null); assert.equal(deal.costScale(FIN, null), null);
  assert.match(deal.WORDS.buy.rateMissing, /^noté sur le prix : taux d'emprunt non saisi$/);
});

test('lot B: comparison rows, filters, sorts', () => {
  assert.equal(deal.compareRows('rent'), null); assert.equal(deal.filterDefs('rent'), null); assert.equal(deal.sortDefs('rent'), null); assert.equal(deal.cutLabels('rent'), null);
  const rows = deal.compareRows('buy');
  assert.deepEqual(rows.map(r => r.id), ['cost', 'price', 'price_m2', 'loan', 'insurance', 'condo', 'tax', 'energy', 'fees', 'sale_kind']);
  for (const r of rows) assert.equal(r.group, 'cout');
  const get = id => rows.find(r => r.id === id).get(sale(), { _finance: FIN }, null);
  assert.equal(get('cost').value, 1919.59); assert.equal(plain(get('cost').text), '≈ 1 920 €'); assert.equal(get('cost').note, 'sans la taxe foncière');
  assert.equal(get('price').value, 349000); assert.equal(get('price_m2').value, 4986); assert.equal(get('condo').value, 150);
  assert.equal(get('tax').value, null); assert.equal(get('tax').text, 'inconnu'); assert.equal(get('fees').value, 26175);
  assert.equal(get('sale_kind').text, 'vente classique');
  assert.equal(rows[0].get(sale(), { _finance: null }, null).text, "taux d'emprunt non saisi");
  const f = deal.filterDefs('buy');
  assert.deepEqual(f.ranges.map(r => r.id), ['cost', 'price', 'price_m2']); assert.deepEqual(f.hide, ['cost', 'rent', 'ppm', 'capped']);
  assert.equal(f.ranges[1].value(sale()), 349000); assert.equal(f.ranges[0].value(sale(), null, HH), 1919.59);
  assert.equal(f.flags.find(x => x.id === 'new_build').tri(sale({ new_build: true })), true);
  assert.equal(f.flags.find(x => x.id === 'plain_sale').tri(sale({ sale_kind: 'viager' })), false);
  const so = deal.sortDefs('buy');
  assert.deepEqual(so.sorts.map(x => x.key), ['cost', 'price', 'price_m2']); assert.equal(so.sorts[2].value(sale()), 4986);
});

test('lot B: search number, cuts, gap between publications, map bubble', () => {
  assert.equal(deal.matchNumber(sale(), 349000), true); assert.equal(deal.matchNumber(sale(), 1400), false);
  assert.equal(deal.matchNumber(rental, 1400), null);
  const cl = deal.cutLabels('buy');
  assert.deepEqual(cl.panel.map(c => c[0]), ['price', 'price_m2', 'sale_kind']);
  assert.deepEqual(cl.hide, ['rent', 'furnished', 'ppm', 'employer', 'employer_probable']);
  assert.equal(plain(cl.text.price({ on: true, max: 350000 })), "prix d'au plus 350 000 €");
  assert.equal(plain(cl.text.price_m2({ on: true, max: 5000 })), 'au plus 5 000 €/m²');
  assert.deepEqual(deal.pubDiff(rental, rental), { kind: 'rent' });
  assert.equal(plain(deal.pubDiff(sale({ price: 354000 }), sale()).text), '+5 000 €');
  assert.equal(plain(deal.pubDiff(sale({ price: 334000 }), sale()).text), '−15 000 €');
  assert.equal(deal.pubDiff(sale(), sale()).text, 'même prix'); assert.equal(deal.pubDiff(sale({ price: null }), sale()).text, null);
  const mb = deal.mapBubble(sale(), null, HH);
  assert.equal(mb.value, 349000); assert.equal(plain(mb.text), '349 000 €'); assert.equal(plain(mb.monthly), '≈ 1 920 € par mois');
  assert.equal(deal.mapBubble(sale(), null, {}).monthly, null); assert.deepEqual(deal.mapBubble(rental, null, HH), { kind: 'rent' });
  assert.deepEqual(deal.SALE_UNVALIDATED, ['bienici', 'jinka', 'mail', 'captures']);
});

test('no label of the buy side speaks of rent', () => {
  const texts = [];
  const collect = v => { if (typeof v === 'string') texts.push(v); else if (typeof v === 'function' && v.length === 2) texts.push(v('300 000 €', '400 000 €')); };
  Object.values(deal.WORDS.buy).forEach(collect);
  const ls = [sale(), sale({ price: null }), sale({ sale_kind: 'viager' }), sale({ condo_fees_year: null, energy_cost_month: null })];
  for (const s of [{ _finance: FIN }, { _finance: null }]) for (const r of deal.compareRows('buy')) { texts.push(r.label); for (const l of ls) { const c = r.get(l, s, null); texts.push(c.text, c.note || ''); } }
  const f = deal.filterDefs('buy'); for (const r of f.ranges) texts.push(r.label, r.short, r.hint || ''); for (const x of f.flags) texts.push(x.label);
  for (const x of deal.sortDefs('buy').sorts) texts.push(x.label);
  const cl = deal.cutLabels('buy'); for (const c of cl.panel) texts.push(c[2]); for (const fn of Object.values(cl.text)) texts.push(fn({ on: true, max: 1000 }));
  for (const l of ls) for (const hh of [HH, {}]) { const pb = deal.priceBlock(l, null, hh); texts.push(pb.main, pb.sub || ''); const mb = deal.mapBubble(l, null, hh); texts.push(mb.text, mb.monthly || ''); }
  texts.push(...Object.values(deal.SALE_KIND_LABEL), ...Object.keys(BUY_GLOSSARY), ...Object.values(BUY_GLOSSARY));
  assert.ok(texts.length > 80);
  for (const t of texts) assert.doesNotMatch(t, RENT_WORDS, t);
});

test('glossary of a household that buys: its terms, one pass, nothing nested, no markup in a hover', () => {
  try {
    const g = setGlossary({ packs: ['fr'], map: { emphasis_lines: ['RER A'] } }, 'buy');
    for (const k of ['CC', 'HC', 'LLI', 'Pinel']) assert.ok(!(k in g), k);
    for (const k of Object.keys(BUY_GLOSSARY)) assert.equal(g[k], BUY_GLOSSARY[k]);
    assert.ok('DPE' in g && 'RER A' in g);
    // definitions cite other terms of the glossary (VEFA, apport, viager, nue-propriété, taxe foncière...)
    assert.ok(Object.values(BUY_GLOSSARY).filter(d => Object.keys(BUY_GLOSSARY).some(k => d.includes(k))).length >= 5);
    const html = gloss(Object.keys(g).join(' ; ') + ' ; ' + Object.values(g).join(' ') + ' <b>x</b>', g);
    assert.ok(checkGloss(html)); assert.ok(!html.includes('<b>'));
    for (const m of html.matchAll(/data-tip="([^"]*)"/g)) assert.ok(!m[1].includes('<'), m[1]);
    assert.doesNotMatch(html, /<abbr[^>]*>(?:(?!<\/abbr>).)*<abbr/s);
    const one = gloss('Les frais de notaire en VEFA, la taxe foncière et la copropriété.', g);
    assert.equal((one.match(/<abbr /g) || []).length, 4);
    // rent: as before
    const rent = setGlossary({ packs: ['fr'] });
    assert.ok('CC' in rent && 'Pinel' in rent && !('VEFA' in rent));
  } finally { setGlossary(null); }
  assert.ok('CC' in GLOSSARY && !('VEFA' in GLOSSARY));
});

test('no text inserted as HTML in deal.js and dealview.js', () => {
  for (const f of ['deal.js', 'dealview.js']) {
    const src = readFileSync(new URL(`../static/js/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/, f);
  }
});
