// Réglages, section « Louer ou acheter » (docs/ARCHITECTURE.md §10.1 and §10.3).
// Loaded by settingsview.js mount() (one dynamic import); registers itself before the section « État ».
// The choice of the kind, with a confirmation at the switch that says what happens; in buy, the price budget, its
// collection margin and the financing (no default rate). Every text goes through textContent / setAttribute.
// The pure parts (switchText, dealPatch) are tested under node (web/tests/dealview.test.js).
import { registerSection, el, add, field, numInput, parseNum, SOURCE_TEXT } from './settingsview.js';
import { FINANCE_HINTS, SALE_UNVALIDATED, SALE_SITE_TEXT } from './deal.js';
import { t, num, money } from './i18n.js';

export const kindText = k => t(k === 'buy' ? 'dealview.kind.buy' : 'dealview.kind.rent');
// What a switch does (§10.1), said before it is saved: nothing is deleted, the listings of the other kind are no
// longer served nor collected, the formulas keep their settings, the budget and the financing must be entered.
export function switchText(from, to) {
  if (from === to) return [];
  if (to === 'buy') return ['toBuy1', 'toBuy2', 'toBuy3', 'toBuy4'].map(k => t(`dealview.switch.${k}`));
  return ['toRent1', 'toRent2', 'toRent3'].map(k => t(`dealview.switch.${k}`));
}
export const rateHint = () => t('dealview.rateHint');
export const hintsText = () => t('dealview.hints', { years: String(FINANCE_HINTS.years), insurance: num(FINANCE_HINTS.insurance_pct, 2), notary: num(FINANCE_HINTS.notary_pct, 2),
  notaryNew: num(FINANCE_HINTS.notary_pct_new, 2), down: money(FINANCE_HINTS.down_payment) });
// The financing fields: [key, label, unit, parseNum options, placeholder].
const FIN_OPTS = [
  ['down_payment', '€', { min: 0 }],
  ['rate_pct', 'perYear', { min: 0, max: 20 }],
  ['years', 'years', { int: true, min: 1, max: 40 }],
  ['insurance_pct', 'perYear', { min: 0, max: 5 }],
  ['notary_pct', 'ofPrice', { min: 0, max: 20 }],
  ['notary_pct_new', 'ofPrice', { min: 0, max: 20 }],
];
const finFields = () => FIN_OPTS.map(([key, unit, opts]) => [key, t(`dealview.fin.${key}`), unit === '€' ? '€' : t(`dealview.unit.${unit}`), opts]);

// The typed form into a settings copy `settings`: {kind, saved (the kind stored), confirmed, price_max, collect_price,
// finance: {key: text}} -> errors [{path, message}]. A switch needs `confirmed`. In buy, an empty financing field takes
// the assumption shown (FINANCE_HINTS), except the rate, which stays null. The fields of the other kind are untouched.
export function dealPatch(settings, form) {
  const errs = [], kind = form.kind === 'buy' ? 'buy' : 'rent';
  if (kind !== (form.saved === 'buy' ? 'buy' : 'rent') && !form.confirmed) errs.push({ path: 'search.kind', message: t('dealview.confirmNeeded') });
  settings.search ||= {};
  settings.search.kind = kind;
  if (kind !== 'buy') return errs;
  const num = (path, text, opts, set) => { const r = parseNum(text, opts); if (r.error) errs.push({ path, message: r.error }); else set(r.value); };
  settings.budget ||= {}; settings.margins ||= {}; settings.margins.collect ||= {};
  num('budget.price_max', form.price_max, { int: true, min: 1 }, v => { settings.budget.price_max = v; });
  num('margins.collect.price_max', form.collect_price, {}, v => { if (v == null) delete settings.margins.collect.price_max; else settings.margins.collect.price_max = v; });
  const fin = {};
  for (const [key, , opts] of FIN_OPTS) num(`finance.${key}`, (form.finance || {})[key], opts, v => { fin[key] = v ?? (key === 'rate_pct' ? null : FINANCE_HINTS[key]); });
  settings.finance = fin;
  return errs;
}

registerSection({
  id: 'deal', title: t('dealview.title'),
  intro: t('dealview.intro'),
  render(ctx, body) {
    const s = ctx.settings || {}, saved = s.search && s.search.kind === 'buy' ? 'buy' : 'rent';
    const radios = ['rent', 'buy'].map(k => el('input', { type: 'radio', name: 'deal_kind', value: k, checked: k === saved }));
    const choice = el('div', { class: 'set-field wide', 'data-path': 'search.kind' },
      el('span', { class: 'set-label', text: t('dealview.wants') }),
      el('div', { class: 'set-chips', role: 'radiogroup', 'aria-label': t('dealview.wants') }, radios.map(r => el('label', { class: 'set-check' }, r, el('span', { text: kindText(r.value) })))),
      el('p', { class: 'set-err', hidden: true }));
    const confirmBox = el('input', { type: 'checkbox', name: 'deal_confirm' });
    const warnList = el('ul', { class: 'set-list' });
    const warn = el('div', { class: 'set-warn', hidden: true }, warnList, el('label', { class: 'set-check' }, confirmBox, el('span', { text: t('dealview.understood') })));
    const b = s.budget || {}, mc = (s.margins && s.margins.collect) || {}, f = s.finance || {};
    const price = numInput(b.price_max, { name: 'price_max', inputmode: 'numeric' }), collect = numInput(mc.price_max, { name: 'm_collect_price' });
    const fin = Object.fromEntries(FIN_OPTS.map(([key]) => [key, numInput(key === 'rate_pct' ? f.rate_pct : f[key], { name: 'fin_' + key, placeholder: key === 'rate_pct' ? '' : num(FINANCE_HINTS[key], 2) })]));
    const buyBox = el('div', { class: 'set-body' },
      el('h3', { text: t('dealview.budget') }),
      el('div', { class: 'set-grid' },
        field(t('dealview.priceMax'), price, { path: 'budget.price_max', unit: '€', hint: t('dealview.priceMaxHint') }),
        field(t('dealview.collect'), collect, { path: 'margins.collect.price_max', unit: '€', hint: t('dealview.collectHint') })),
      el('h3', { text: t('dealview.financing') }),
      el('div', { class: 'set-grid' }, finFields().map(([key, label, unit]) => field(label, fin[key], { path: `finance.${key}`, unit, hint: key === 'rate_pct' ? rateHint() : null }))),
      el('p', { class: 'set-hint', text: hintsText() }),
      sourcesBlock(ctx, saved));
    const sync = () => {
      const kind = radios.find(r => r.checked)?.value || saved;
      const lines = switchText(saved, kind);
      warnList.replaceChildren(...lines.map(line => el('li', { text: line })));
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
  if (saved !== 'buy') return el('p', { class: 'set-hint', text: t('dealview.sourcesLater') });
  if (!list.length) return null;
  return [el('h3', { text: t('dealview.sources') }), el('ul', { class: 'set-list' }, list.map(x => el('li', {},
    el('span', { text: SOURCE_TEXT[x.id] || x.id }),
    x.supported === false ? el('span', { class: 'set-badge', text: t('dealview.rentOnly') })
      : el('span', { class: 'set-badge ' + (x.enabled ? 'good' : ''), text: x.enabled ? t('dealview.active') : t('dealview.inactive') }),
    x.supported !== false && SALE_UNVALIDATED.includes(x.id) ? el('span', { class: 'set-badge warn', text: saleBadge(x) }) : null)))];
}

// "vente : non validée", with the sites of mail / captures whose sale rules are still hypotheses (api/household).
export function saleBadge(x) {
  const sites = Array.isArray(x && x.sale_unvalidated) ? x.sale_unvalidated.map(s => SALE_SITE_TEXT[s] || String(s)) : [];
  return t('dealview.saleUnvalidated') + (sites.length ? ' (' + sites.join(', ') + ')' : '');
}
