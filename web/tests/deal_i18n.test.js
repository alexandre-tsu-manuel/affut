// deal.js in English: the words of a sale and the rent/buy words follow the active language, and French stays as it was.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as deal from '../static/js/deal.js';
import { setLang } from '../static/js/i18n.js';

const fin = { rate_pct: 3.5, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5, down_payment: 20000 };
const s = { _kind: 'buy', _finance: fin, _priceMax: 400000 };
const flat = { deal: 'buy', price: 349000, surface: 70, condo_fees_year: 1800, property_tax_year: 1200, energy_cost_month: 96 };

test('deal.js speaks English after setLang("en"), and French again after setLang("fr")', async () => {
  await setLang('en');
  try {
    assert.equal(deal.euros(1250), '€1,250');
    assert.equal(deal.eurosM2(4986), '€4,986/m²');
    assert.equal(deal.pct(7.5), '7.5%');
    const b = deal.priceBlock(flat, s);
    assert.equal(b.main, '≈ €2,213 a month');
    assert.match(b.sub, /^monthly repayment €1,778 · insurance €89 · co-ownership charges €150 · energy €96 · property tax €100$/);
    assert.equal(deal.priceBlock({ deal: 'buy', price: 1 }, { _kind: 'buy', _finance: null }).sub, 'loan rate not entered: monthly cost not calculated');
    assert.equal(deal.cutLabels('buy').text.price({ max: 350000 }), 'price of at most €350,000');
    assert.equal(deal.pubDiff({ deal: 'buy', price: 5 }, { deal: 'buy', price: 5 }).text, 'same price');
    assert.equal(deal.SALE_KIND_LABEL.occupied, 'sold with a tenant');
    assert.deepEqual(deal.compareRows('buy').map(r => r.label).slice(0, 3), ['Estimated monthly cost', 'Price', 'Price per m²']);
    assert.equal(deal.sortDefs('buy').sorts[0].group, 'values');
    assert.equal(deal.WORDS.rent.priceCC, 'Rent incl. charges');
    assert.equal(deal.WORDS.buy.mapRange('€1', '€2'), '€1 to €2');
    for (const kind of ['rent', 'buy']) for (const v of Object.values(deal.WORDS[kind])) {
      const text = typeof v === 'function' ? v('a', 'b') : v;
      assert.doesNotMatch(text, /[àâçéèêëîïôûù]|\b(le|la|les|des|du|par|mois|prix|loyer)\b/i, `${kind}: ${text}`);
    }
  } finally { await setLang('fr'); }
  assert.equal(deal.euros(1250), '1 250 €');
  assert.equal(deal.priceBlock(flat, s).main, '≈ 2 213 € par mois');
  assert.equal(deal.WORDS.rent.priceCC, 'Loyer CC');
});
