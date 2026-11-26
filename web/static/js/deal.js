// Rent or buy in the page (docs/ARCHITECTURE.md §10.2): pure, no DOM, no network. It delivers kindOf,
// monthlyPayment and buyCost (the formula of §10.2, which the household's settings drive: changing the rate needs no
// recomputation on the server), and WORDS, wired into the cards, the comparison and the scoring.

// The kind a household searches: 'rent' | 'buy' (GET api/household `search.kind`; absent = 'rent').
export const kindOf = hh => (hh && hh.search && hh.search.kind === 'buy' ? 'buy' : 'rent');

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const cents = x => Math.round(x * 100) / 100;

// Monthly payment of a fixed-rate loan, to the cent: capital × r / (1 − (1 + r)^−n), r = ratePct / 1200, n = years × 12;
// capital / n at a zero rate; 0 for a capital of 0 or less. Same numbers as appart/deal.py monthly_payment.
export function monthlyPayment(capital, ratePct, years) { return cents(payment(capital, ratePct, years)); }
function payment(capital, ratePct, years) {               // unrounded: buyCost rounds the total only
  const n = Math.round(years * 12);
  if (!(n > 0)) throw new RangeError('years must be positive');
  if (!(capital > 0)) return 0;
  const r = ratePct / 1200;
  return r === 0 ? capital / n : capital * r / (1 - (1 + r) ** -n);
}

// Estimated monthly cost of a flat for sale (§10.2): {total, price, fees, capital, loan, insurance, condo, tax, energy,
// complete, missing}. An unknown part counts 0 and is named in `missing`; without `finance` or its rate, total is null.
// `s`: the effective formula; with the criterion energy_cost off (s._off), the energy part is left out.
export function buyCost(l, finance, s) {
  const price = l && isNum(l.price) ? l.price : null;
  const f = finance && typeof finance === 'object' ? finance : null;
  const out = { total: null, price, fees: null, capital: null, loan: null, insurance: null, condo: null, tax: null, energy: null, complete: false, missing: [] };
  if (price == null || !f || !isNum(f.rate_pct) || !isNum(f.years) || f.years <= 0) return out;
  const pct = l.new_build === true ? f.notary_pct_new : f.notary_pct;
  out.fees = cents(price * (isNum(pct) ? pct : 0) / 100);
  out.capital = Math.max(0, cents(price + out.fees - (isNum(f.down_payment) ? f.down_payment : 0)));
  const loan = payment(out.capital, f.rate_pct, f.years), insurance = out.capital * (isNum(f.insurance_pct) ? f.insurance_pct : 0) / 1200;
  out.loan = cents(loan); out.insurance = cents(insurance);
  const part = (v, name) => { if (isNum(v)) return v; out.missing.push(name); return 0; };
  const condo = isNum(l.condo_fees_year) ? l.condo_fees_year / 12 : null, tax = isNum(l.property_tax_year) ? l.property_tax_year / 12 : null;
  out.condo = condo == null ? null : cents(condo); out.tax = tax == null ? null : cents(tax);
  const energyOn = !(s && Array.isArray(s._off) && s._off.includes('energy_cost'));
  out.energy = energyOn && isNum(l.energy_cost_month) ? l.energy_cost_month : null;
  let total = loan + insurance + part(condo, 'condo_fees') + part(tax, 'property_tax');
  if (energyOn) total += part(out.energy, 'energy');
  out.total = cents(total);
  out.complete = out.missing.length === 0;
  return out;
}

// ---- words, numbers and descriptors of a SALE for the page --------------------------------------------------------
// Everything below is pure (no DOM) and reads only its arguments. `s` is the effective formula of scoring.js
// (effective(saved, hh)): in buy it carries `_kind` 'buy', `_finance` (hh.finance) and `_priceMax` (thresholds.price_max).
// `hh` is GET api/household, read only when `s` has no `_finance`. In rent, or for a rental, every function below
// returns `{kind: 'rent'}` or null: the caller keeps its own code, so an installation that rents sees no change.
//
// What the page calls (shapes in the comment of each function):
//   priceBlock(l, s, hh)   cards, detail: the main figure "≈ 1 920 € par mois" and its parts on one line
//   compareRows(kind)      compare.js: the rows of the group 'cout' in buy (replace the rent rows cost … capped)
//   filterDefs(kind)       filters.js: ranges and flags of the group 'prix' in buy, and the rent ids to hide
//   sortDefs(kind)         filters.js SORTS: the sorts of the group 'Valeurs' in buy, and the rent keys to hide
//   matchNumber(l, n)      search.js: a bare number is the price of a sale ("349000", "349 000 €")
//   cutLabels(kind)        panel.js CUTS and duo.js CUT_TEXT in buy, and the rent cuts to hide
//   pubDiff(a, primary)    store.js priceGap / dupreview.js: the gap between two publications of a sale
//   mapBubble(l, s, hh)    mapview.js, mapcluster.js: what a bubble says of a sale
//   WORDS[kind]            every other text that changes by kind (rent values = the texts of the page today)

export const isSale = l => !!l && l.deal === 'buy';
// Sale kinds cut by s.cuts.sale_kind (scoring.js hardCuts); 'standard' and null are a plain sale and always pass.
export const SALE_KIND_LABEL = { viager: 'viager', occupied: 'vendu loué', bare_ownership: 'nue-propriété', auction: 'vente aux enchères', share: 'vente de parts' };
// Sources whose sales are collected but not checked yet: the mirror of SALE_VALIDATED in app/appart/sources/bienici.py
// and app/appart/sale_rules.py (a source listed there once its sales are validated leaves this list). Shown as
// "vente : non validée" in Réglages; for mail and captures, api/household names the sites (`sale_unvalidated`).
export const SALE_UNVALIDATED = ['bienici', 'jinka', 'mail', 'captures'];
export const SALE_SITE_TEXT = { leboncoin: 'Leboncoin', seloger: 'SeLoger', pap: 'PAP' };
// The assumptions shown when the household has not entered its own (Réglages, Financement). No default RATE: a rate
// guessed by the tool would make every monthly cost look exact while it is not.
export const FINANCE_HINTS = Object.freeze({ years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5, down_payment: 0 });

// French numbers: thousands grouped by a narrow no-break space (Intl fr-FR), a no-break space before the unit.
const nf0 = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
export const num0 = v => nf0.format(Math.round(v));
export const euros = v => `${num0(v)} €`;
export const eurosM2 = v => `${num0(v)} €/m²`;
export const pct = v => `${nf1.format(v)} %`;

const financeOf = (s, hh) => (s && '_finance' in s ? s._finance : hh && hh.finance) || null;
const priceMaxOf = (s, hh) => {
  const t = s && isNum(s._priceMax) ? s._priceMax : hh && hh.thresholds && hh.thresholds.price_max;
  return isNum(t) && t > 0 ? t : null;
};
// Price per m² of a sale: the server's, else price / stated surface; null when unknown.
export const priceM2Of = l => (isNum(l.price_m2) ? l.price_m2 : isNum(l.price) && isNum(l.surface) && l.surface > 0 ? Math.round(l.price / l.surface) : null);

// The default scale of the criterion "Coût par mois estimé" (§10.2): 0 at the monthly cost of a flat bought at
// price_max (loan and insurance only: its other parts are unknown), 100 % at half of it. null without rate or price_max.
export function costScale(finance, priceMax) {
  if (!isNum(priceMax) || priceMax <= 0) return null;
  const c = buyCost({ price: priceMax }, finance, null);
  if (c.total == null) return null;
  const zero = Math.round(c.total);
  return { full: Math.round(zero / 2), zero };
}
// Note of a sale on its PRICE while the rate is not entered: 1 at half of price_max, 0 at price_max, straight between.
export function priceNote(price, priceMax) {
  if (!isNum(price) || !isNum(priceMax) || priceMax <= 0) return null;
  const full = priceMax / 2;
  return price <= full ? 1 : price >= priceMax ? 0 : (priceMax - price) / (priceMax - full);
}

// The parts of a monthly cost in words: [{key, label, value, text, unknown}], value null for an unknown part (`unknown`:
// its words then, "taxe foncière non précisée").
// An unknown part reads "non précisé(e)", the word the comparison uses for a value the listing does not give.
const PARTS = [['loan', 'mensualité', null], ['insurance', 'assurance', null], ['condo', 'charges copro', 'charges copro non précisées'],
  ['energy', 'énergie', 'énergie non précisée'], ['tax', 'taxe foncière', 'taxe foncière non précisée']];
export function costParts(c, s) {
  const energyOn = !(s && Array.isArray(s._off) && s._off.includes('energy_cost'));
  return PARTS.filter(([k]) => k !== 'energy' || energyOn).map(([key, label, unknown]) => {
    const v = c[key];
    return { key, label, value: isNum(v) ? v : null, text: isNum(v) ? `${label} ${euros(v)}` : unknown || `${label} non précisé` };
  });
}

// Cards and detail. Rental (or no sale): {kind: 'rent'}, keep the rent code. Sale:
//   {kind: 'buy', main, sub, parts, price, priceM2, total, complete, missing, reason}
//   main  "≈ 1 920 € par mois" (rate entered), else the price "349 000 €", else "prix inconnu"
//   sub   "mensualité 1 595 € · assurance 79 € · charges copro 150 € · énergie 96 € · taxe foncière non précisée", or the reason
//         of a missing monthly cost ("taux d'emprunt non saisi : coût par mois non calculé"); null when nothing to add
//   price "349 000 €" | null, priceM2 "4 986 €/m²" | null; total: the number behind main (null without rate)
export function priceBlock(l, s, hh) {
  if (!isSale(l)) return { kind: 'rent' };
  const c = buyCost(l, financeOf(s, hh), s);
  const out = { kind: 'buy', main: null, sub: null, parts: [], price: isNum(l.price) ? euros(l.price) : null,
    priceM2: priceM2Of(l) != null ? eurosM2(priceM2Of(l)) : null, total: c.total, complete: c.complete, missing: c.missing, reason: null };
  if (c.price == null) { out.main = 'prix inconnu'; out.reason = 'price'; return out; }
  if (c.total == null) { out.main = out.price; out.sub = "taux d'emprunt non saisi : coût par mois non calculé"; out.reason = 'rate'; return out; }
  out.parts = costParts(c, s);
  out.main = `≈ ${euros(c.total)} par mois`;
  out.sub = out.parts.map(p => p.text).join(' · ');
  return out;
}

// One value of a sale as the comparison and the filters read it: {value: number | null, text, note?}.
const cell = (v, text, note) => (isNum(v) ? { value: v, text, ...(note ? { note } : {}) } : { value: null, text: note || 'inconnu' });
const costCell = (l, s, hh) => {
  const c = buyCost(l, financeOf(s, hh), s);
  if (c.price == null) return cell(null, null, 'prix inconnu');
  if (c.total == null) return cell(null, null, "taux d'emprunt non saisi");
  return cell(c.total, `≈ ${euros(c.total)}`, c.complete ? null : `sans ${c.missing.map(m => ({ condo_fees: 'les charges', property_tax: 'la taxe foncière', energy: "l'énergie" })[m] || m).join(', ')}`);
};
const partCell = key => (l, s, hh) => {
  const c = buyCost(l, financeOf(s, hh), s);
  if (c.total == null) return cell(null, null, c.price == null ? 'prix inconnu' : "taux d'emprunt non saisi");
  return isNum(c[key]) ? cell(c[key], euros(c[key])) : cell(null, null, 'inconnu');
};
const perMonth = field => l => (isNum(l[field]) ? cell(l[field] / 12, euros(l[field] / 12)) : cell(null, null, 'inconnu'));

// compare.js in buy: [{id, group: 'cout', label, dir: 'low' | null, get(l, s, hh) -> {value, text, note?}}]; value null
// = unknown (show `text` as the note). These rows replace the rent rows cost, rent_cc, rent_hc, charges, energy, ppm,
// capped. Rent: null (keep the rent rows).
export function compareRows(kind) {
  if (kind !== 'buy') return null;
  const R = (id, label, dir, get) => ({ id, group: 'cout', label, dir, get });
  return [
    R('cost', 'Coût par mois estimé', 'low', costCell),
    R('price', 'Prix', 'low', l => cell(isNum(l.price) ? l.price : null, isNum(l.price) ? euros(l.price) : null)),
    R('price_m2', 'Prix au m²', 'low', l => { const v = priceM2Of(l); return cell(v, v != null ? eurosM2(v) : null); }),
    R('loan', 'Mensualité du prêt', 'low', partCell('loan')),
    R('insurance', 'Assurance emprunteur', 'low', partCell('insurance')),
    R('condo', 'Charges de copropriété par mois', 'low', perMonth('condo_fees_year')),
    R('tax', 'Taxe foncière par mois', 'low', perMonth('property_tax_year')),
    R('energy', 'Énergie par mois', 'low', l => (isNum(l.energy_cost_month) ? cell(l.energy_cost_month, euros(l.energy_cost_month)) : cell(null, null, 'inconnue'))),
    R('fees', 'Frais de notaire', 'low', partCell('fees')),
    R('sale_kind', 'Type de vente', null, l => ({ value: null, text: SALE_KIND_LABEL[l.sale_kind] || (l.sale_kind === 'standard' ? 'vente classique' : 'non précisé') })),
  ];
}

// filters.js in buy: {ranges, flags, hide}. ranges: the shape of filters.js R() plus value(l, s, hh) -> number | null;
// flags: {id, group, label, tri(l) -> true | false | null}; hide: the rent ids of RANGES, FLAGS to leave out. Rent: null.
export function filterDefs(kind) {
  if (kind !== 'buy') return null;
  const R = (id, label, short, unit, lo, hi, step, value, more = {}) => ({ id, group: 'prix', label, short, unit, lo, hi, step, bounds: ['max'], digits: 0, value, ...more });
  return {
    ranges: [
      R('cost', 'Coût par mois estimé', 'Coût par mois', '€', 500, 5000, 50, (l, s, hh) => costCell(l, s, hh).value, { hint: 'mensualité, assurance, charges, énergie et taxe foncière' }),
      R('price', 'Prix', 'Prix', '€', 50000, 1500000, 5000, l => (isNum(l.price) ? l.price : null)),
      R('price_m2', 'Prix au m²', 'Prix au m²', '€/m²', 1000, 15000, 100, priceM2Of, { hint: 'prix divisé par la surface annoncée' }),
    ],
    flags: [
      { id: 'new_build', group: 'prix', label: 'Logement neuf', tri: l => (typeof l.new_build === 'boolean' ? l.new_build : null) },
      { id: 'plain_sale', group: 'prix', label: 'Vente classique', exact: true, tri: l => (l.sale_kind == null ? null : l.sale_kind === 'standard') },
    ],
    hide: ['cost', 'rent', 'ppm', 'capped'],          // 'cost' is replaced by the range above, same id
  };
}

// filters.js SORTS in buy: {sorts: [{key, label, dir, group: 'Valeurs', value(l, s, hh)}], hide: rent keys}. Rent: null.
export function sortDefs(kind) {
  if (kind !== 'buy') return null;
  const S = (key, label, value) => ({ key, label, dir: 'asc', group: 'Valeurs', value });
  return {
    sorts: [S('cost', 'Coût par mois estimé', (l, s, hh) => costCell(l, s, hh).value), S('price', 'Prix', l => (isNum(l.price) ? l.price : null)), S('price_m2', 'Prix au m²', priceM2Of)],
    hide: ['cost', 'rent', 'ppm'],
  };
}

// search.js: does the bare number n (already parsed: "349 000 €" -> 349000) match this listing. A sale: its price,
// exactly (an integer is compared rounded). A rental: null (keep the rent rule). Term name for the chips: WORDS.buy.searchTerm.
export function matchNumber(l, n) {
  if (!isSale(l)) return null;
  if (!isNum(n) || !isNum(l.price)) return false;
  return Number.isInteger(n) ? Math.round(l.price) === n : Math.abs(l.price - n) < 0.005;
}

// panel.js and duo.js in buy: {panel: [[key, field, label, step?]] (the shape of panel.js CUTS, the cuts that replace the
// rent ones), text: {key: cut -> words} (duo.js CUT_TEXT entries), hide: rent cut keys to leave out}. Rent: null.
export function cutLabels(kind) {
  if (kind !== 'buy') return null;
  return {
    panel: [['price', 'max', 'Prix maximum (€)', 5000], ['price_m2', 'max', 'Prix au m² maximum (€/m²)', 100],
      ['sale_kind', null, 'Exclure viager, vendu loué, nue-propriété, enchères et ventes de parts']],
    text: { price: c => `prix d'au plus ${euros(c.max)}`, price_m2: c => `au plus ${eurosM2(c.max)}`, sale_kind: () => 'ventes classiques seulement' },
    hide: ['rent', 'furnished', 'ppm', 'employer', 'employer_probable'],
  };
}

// Gap between the prices of two publications of the same flat (a = another publication, primary = the one shown).
// Two rentals: {kind: 'rent'} (keep store.js priceGap). Otherwise {kind: 'buy', gap, text}: "+5 000 €", "−15 000 €",
// "même prix"; gap and text null when a price is unknown.
export function pubDiff(a, primary) {
  if (!isSale(a) && !isSale(primary)) return { kind: 'rent' };
  const pa = a && isNum(a.price) ? a.price : null, pb = primary && isNum(primary.price) ? primary.price : null;
  if (pa == null || pb == null) return { kind: 'buy', gap: null, text: null };
  const gap = Math.round(pa - pb);
  return { kind: 'buy', gap, text: gap === 0 ? 'même prix' : `${gap > 0 ? '+' : '−'}${euros(Math.abs(gap))}` };
}

// mapview.js / mapcluster.js: what a bubble says of a sale. Rental: {kind: 'rent'}. Sale: {kind: 'buy', value, text,
// monthly}: value = the price (the number a group's range is made of), text "349 000 €" | "prix inconnu", monthly
// "≈ 1 920 € par mois" | null (rate not entered). A group: "de 300 000 € à 420 000 €" with WORDS.buy.mapRange.
export function mapBubble(l, s, hh) {
  if (!isSale(l)) return { kind: 'rent' };
  const c = buyCost(l, financeOf(s, hh), s);
  return { kind: 'buy', value: c.price, text: c.price != null ? euros(c.price) : 'prix inconnu', monthly: c.total != null ? `≈ ${euros(c.total)} par mois` : null };
}

// The words that differ by kind. The rent values are the texts the page shows today, word for word.
export const WORDS = {
  rent: {
    kind: 'rent', choice: 'Louer', price: 'Loyer', priceCC: 'Loyer CC', cost: 'Coût total', costLong: 'Coût total par mois',
    perMonth: 'par mois', ppm: 'Loyer au m²', budget: 'Loyer maximal (€)', unknownPrice: 'coût inconnu',
    samePrice: 'même prix', samePubs: 'Même loyer', diffPubs: 'Loyers différents', history: 'Historique du loyer',
    searchTerm: 'loyer', wanted: 'demande de location ?', listings: 'appartements', mapRange: (lo, hi) => `de ${lo} à ${hi}`,
  },
  buy: {
    kind: 'buy', choice: 'Acheter', price: 'Prix', priceCC: 'Prix', cost: 'Coût par mois estimé', costLong: 'Coût par mois estimé',
    perMonth: 'par mois', ppm: 'Prix au m²', budget: 'Prix maximal (€)', unknownPrice: 'prix inconnu',
    samePrice: 'même prix', samePubs: 'Même prix', diffPubs: 'Prix différents', history: 'Historique du prix',
    searchTerm: 'prix', wanted: "demande d'achat ?", listings: 'appartements', mapRange: (lo, hi) => `de ${lo} à ${hi}`,
    costHelp: "Coût par mois estimé : mensualité du prêt, assurance emprunteur, charges de copropriété, énergie estimée et taxe foncière. Sans taux d'emprunt saisi, la note se fait sur le prix : 100 % à la moitié du prix maximal, 0 % au prix maximal.",
    rateMissing: "noté sur le prix : taux d'emprunt non saisi",
  },
};
