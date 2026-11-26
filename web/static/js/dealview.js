// Réglages, section « Louer ou acheter » (lot H, sub-lot H2, docs/ARCHITECTURE-H.md §11.2.1 and §11.2.6).
// Loaded by settingsview.js mount() (one dynamic import); registers itself before the section « État ».
// The choice of the kind, with a confirmation at the switch that says what happens; in buy, the price budget, its
// collection margin and the financing (no default rate). Every text goes through textContent / setAttribute.
// The pure parts (switchText, dealPatch) are tested under node (web/tests/dealview.test.js).
import { registerSection, el, add, field, numInput, parseNum, SOURCE_TEXT } from './settingsview.js';
import { FINANCE_HINTS, SALE_UNVALIDATED, SALE_SITE_TEXT } from './deal.js';

export const KIND_TEXT = { rent: 'Louer', buy: 'Acheter' };
// What a switch does (§11.2.6), said before it is saved: nothing is deleted, the listings of the other kind are no
// longer served nor collected, the formulas keep their settings, the budget and the financing must be entered.
export function switchText(from, to) {
  if (from === to) return [];
  if (to === 'buy') return [
    "Rien n'est supprimé : annonces, notes, favoris, destinations et formules restent en place.",
    'Les annonces à louer ne sont plus servies ni collectées tant que le foyer achète ; elles reviennent si le foyer repasse à « Louer ».',
    "Les formules des membres gardent leurs réglages : ceux qui ne servent qu'à louer sont mis de côté et reviennent tels quels.",
    'Saisissez le prix maximal et le financement ci-dessous : sans taux d’emprunt, le coût par mois ne peut pas être estimé et la note se fait sur le prix.',
  ];
  return [
    "Rien n'est supprimé : le prix maximal et le financement restent enregistrés.",
    'Les annonces à vendre ne sont plus servies ni collectées tant que le foyer loue ; elles reviennent si le foyer repasse à « Acheter ».',
    "Les formules retrouvent leurs réglages d'avant, tels qu'ils étaient.",
  ];
}
export const RATE_HINT = "Aucun taux n'est proposé : un taux deviné ferait passer chaque coût par mois pour exact. Sans taux, la note du coût se fait sur le prix (100 % à la moitié du prix maximal, 0 % au prix maximal).";
const fr = v => String(v).replace('.', ',');
export const HINTS_TEXT = `Champ vide : ${FINANCE_HINTS.years} ans, assurance ${fr(FINANCE_HINTS.insurance_pct)} %, frais de notaire ${fr(FINANCE_HINTS.notary_pct)} % dans l'ancien et ${fr(FINANCE_HINTS.notary_pct_new)} % dans le neuf, apport ${FINANCE_HINTS.down_payment} €.`;
// The financing fields: [key, label, unit, parseNum options, placeholder].
const FIN = [
  ['down_payment', 'Apport', '€', { min: 0 }],
  ['rate_pct', "Taux d'emprunt", '% par an', { min: 0, max: 20 }],
  ['years', 'Durée du prêt', 'ans', { int: true, min: 1, max: 40 }],
  ['insurance_pct', 'Assurance emprunteur', '% par an', { min: 0, max: 5 }],
  ['notary_pct', "Frais de notaire dans l'ancien", '% du prix', { min: 0, max: 20 }],
  ['notary_pct_new', 'Frais de notaire dans le neuf', '% du prix', { min: 0, max: 20 }],
];

// The typed form into a settings copy `t`: {kind, saved (the kind stored), confirmed, price_max, collect_price,
// finance: {key: text}} -> errors [{path, message}]. A switch needs `confirmed`. In buy, an empty financing field takes
// the assumption shown (FINANCE_HINTS), except the rate, which stays null. The fields of the other kind are untouched.
export function dealPatch(t, form) {
  const errs = [], kind = form.kind === 'buy' ? 'buy' : 'rent';
  if (kind !== (form.saved === 'buy' ? 'buy' : 'rent') && !form.confirmed) errs.push({ path: 'search.kind', message: 'Cochez la case pour confirmer le changement.' });
  t.search ||= {};
  t.search.kind = kind;
  if (kind !== 'buy') return errs;
  const num = (path, text, opts, set) => { const r = parseNum(text, opts); if (r.error) errs.push({ path, message: r.error }); else set(r.value); };
  t.budget ||= {}; t.margins ||= {}; t.margins.collect ||= {};
  num('budget.price_max', form.price_max, { int: true, min: 1 }, v => { t.budget.price_max = v; });
  num('margins.collect.price_max', form.collect_price, {}, v => { if (v == null) delete t.margins.collect.price_max; else t.margins.collect.price_max = v; });
  const fin = {};
  for (const [key, , , opts] of FIN) num(`finance.${key}`, (form.finance || {})[key], opts, v => { fin[key] = v ?? (key === 'rate_pct' ? null : FINANCE_HINTS[key]); });
  t.finance = fin;
  return errs;
}

registerSection({
  id: 'deal', title: 'Louer ou acheter',
  intro: 'Le foyer cherche un logement à louer ou à acheter. Le choix décide des annonces collectées et montrées, et de la façon de compter le coût.',
  render(ctx, body) {
    const s = ctx.settings || {}, saved = s.search && s.search.kind === 'buy' ? 'buy' : 'rent';
    const radios = ['rent', 'buy'].map(k => el('input', { type: 'radio', name: 'deal_kind', value: k, checked: k === saved }));
    const choice = el('div', { class: 'set-field wide', 'data-path': 'search.kind' },
      el('span', { class: 'set-label', text: 'Le foyer veut' }),
      el('div', { class: 'set-chips', role: 'radiogroup', 'aria-label': 'Le foyer veut' }, radios.map(r => el('label', { class: 'set-check' }, r, el('span', { text: KIND_TEXT[r.value] })))),
      el('p', { class: 'set-err', hidden: true }));
    const confirmBox = el('input', { type: 'checkbox', name: 'deal_confirm' });
    const warnList = el('ul', { class: 'set-list' });
    const warn = el('div', { class: 'set-warn', hidden: true }, warnList, el('label', { class: 'set-check' }, confirmBox, el('span', { text: 'J’ai compris, changer à l’enregistrement' })));
    const b = s.budget || {}, mc = (s.margins && s.margins.collect) || {}, f = s.finance || {};
    const price = numInput(b.price_max, { name: 'price_max', inputmode: 'numeric' }), collect = numInput(mc.price_max, { name: 'm_collect_price' });
    const fin = Object.fromEntries(FIN.map(([key]) => [key, numInput(key === 'rate_pct' ? f.rate_pct : f[key], { name: 'fin_' + key, placeholder: key === 'rate_pct' ? '' : fr(FINANCE_HINTS[key]) })]));
    const buyBox = el('div', { class: 'set-body' },
      el('h3', { text: 'Budget' }),
      el('div', { class: 'set-grid' },
        field('Prix maximal', price, { path: 'budget.price_max', unit: '€', hint: 'Prix affiché, frais de notaire non compris. Vide : pas de plafond.' }),
        field('Collecte : prix en plus', collect, { path: 'margins.collect.price_max', unit: '€', hint: 'La collecte garde un peu plus large que le prix maximal. Vide : aucune marge.' })),
      el('h3', { text: 'Financement' }),
      el('div', { class: 'set-grid' }, FIN.map(([key, label, unit]) => field(label, fin[key], { path: `finance.${key}`, unit, hint: key === 'rate_pct' ? RATE_HINT : null }))),
      el('p', { class: 'set-hint', text: HINTS_TEXT }),
      sourcesBlock(ctx, saved));
    const sync = () => {
      const kind = radios.find(r => r.checked)?.value || saved;
      const lines = switchText(saved, kind);
      warnList.replaceChildren(...lines.map(t => el('li', { text: t })));
      warn.hidden = !lines.length;
      if (!lines.length) confirmBox.checked = false;
      buyBox.hidden = kind !== 'buy';
    };
    for (const r of radios) r.addEventListener('change', sync);
    add(body, choice, warn, buyBox);
    sync();
    body._apply = t => dealPatch(t, { kind: radios.find(r => r.checked)?.value || saved, saved, confirmed: confirmBox.checked,
      price_max: price.value, collect_price: collect.value, finance: Object.fromEntries(Object.entries(fin).map(([k, i]) => [k, i.value])) });
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
}, { before: 'etat' });

// The sources of the household (api/household `sources`, computed for the kind SAVED): which ones collect in buy.
function sourcesBlock(ctx, saved) {
  const list = (ctx.household && Array.isArray(ctx.household.sources)) ? ctx.household.sources : [];
  if (saved !== 'buy') return el('p', { class: 'set-hint', text: 'La liste des sources qui collectent des ventes s’affiche une fois « Acheter » enregistré.' });
  if (!list.length) return null;
  return [el('h3', { text: 'Sources en achat' }), el('ul', { class: 'set-list' }, list.map(x => el('li', {},
    el('span', { text: SOURCE_TEXT[x.id] || x.id }),
    x.supported === false ? el('span', { class: 'set-badge', text: 'location seulement dans cette version' })
      : el('span', { class: 'set-badge ' + (x.enabled ? 'good' : ''), text: x.enabled ? 'active' : 'inactive' }),
    x.supported !== false && SALE_UNVALIDATED.includes(x.id) ? el('span', { class: 'set-badge warn', text: saleBadge(x) }) : null)))];
}

// "vente : non validée", with the sites of mail / captures whose sale rules are still hypotheses (api/household).
export function saleBadge(x) {
  const sites = Array.isArray(x && x.sale_unvalidated) ? x.sale_unvalidated.map(s => SALE_SITE_TEXT[s] || String(s)) : [];
  return 'vente : non validée' + (sites.length ? ' (' + sites.join(', ') + ')' : '');
}
