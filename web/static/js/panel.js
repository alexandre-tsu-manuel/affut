// Live scoring panel: every input writes into S.draft (my formula, in its stored shape: never the effective one) and
// calls onChange at once (the page scores again with the effective formula, store.js).
import { h, fmt1 } from './util.js';
import { t } from './i18n.js';
import { S, profileName, peers, canScore } from './store.js';
import { criteriaOf, groupsOf, destsOf, destDefaults, driveCurve, falling, rising, curveAt } from './scoring.js';
import { critColor } from './ui.js';
import { criteria as hhCriteria, dest as hhDest } from './household.js';
import { hubWeightInputs } from './journey.js';
import { glossElement } from './gloss.js';
import * as deal from './deal.js';
import * as custom from './custom.js';

// `path`: "a.b.c", or an array of keys when a key may hold a dot (a hub name of the region)
const keysOf = path => (Array.isArray(path) ? path : path.split('.'));
const get = path => keysOf(path).reduce((o, k) => (o == null ? o : o[k]), S.draft);
const set = (path, v) => { const ks = keysOf(path).slice(); const last = ks.pop(); ks.reduce((o, k) => (o[k] && typeof o[k] === 'object' ? o[k] : (o[k] = {})), S.draft)[last] = v; };

// the value of the effective formula (a hub weight the stored formula does not carry yet: the region's default)
const effectiveAt = path => keysOf(path).reduce((o, k) => (o == null ? o : o[k]), S.settings);
const P = (path, label, min, max, step) => ({ path, label, min, max, step });
const SPEC = {
  drive: { help: t('panel.drive.help'),
    params: [P('drive.plateau', t('panel.param.plateau'), 1, 40, 1), P('drive.exponent', t('panel.param.exponent'), 0.5, 5, 0.1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(s.drive.curve, x) ?? driveCurve(x, s.drive.plateau, s.drive.exponent) } },
  paris: { help: t('panel.paris.help'),
    params: [P('paris.full', t('panel.param.fullUpToMin'), 0, 90, 1), P('paris.zero', t('panel.param.zeroFromMin'), 10, 120, 1), P('paris.bike_factor', t('panel.param.bikeFactor'), 0, 1, 0.05), P('paris.unknown', t('panel.param.scoreAccessUnknown'), 0, 1, 0.05)],
    // one weight per hub of the region preset (journey.js hubWeightInputs); none without region hubs
    get advanced() { const ps = hubWeightInputs().map(x => P(['paris', 'hubs', x.hub], x.label, 0, 5, 0.5)); return ps.length ? ps : null; },
    curve: { x0: 0, x1: 80, unit: 'min', f: s => x => curveAt(s.paris.curve, x) ?? falling(x, s.paris.full, s.paris.zero) } },
  cost: { help: t('panel.cost.help'),
    params: [P('cost.full', t('panel.param.fullUpToEur'), 0, 3000, 50), P('cost.zero', t('panel.param.zeroFromEur'), 500, 4000, 50)],
    curve: { x0: 800, x1: 2400, unit: '€', f: s => x => curveAt(s.cost.curve, x) ?? falling(x, s.cost.full, s.cost.zero) } },
  surface: { help: t('panel.surface.help'),
    params: [P('surface.zero', t('panel.param.zeroAtM2'), 20, 150, 1), P('surface.full', t('panel.param.fullFromM2'), 30, 200, 1)],
    curve: { x0: 20, x1: 120, unit: 'm²', f: s => x => curveAt(s.surface.curve, x) ?? rising(x, s.surface.zero, s.surface.full) } },
  parking: { help: t('panel.parking.help'), params: [P('parking.unknown', t('panel.param.scoreUnknown'), 0, 1, 0.05), P('parking.optional', t('panel.param.scoreOptional'), 0, 1, 0.05), P('parking.nearby', t('panel.param.scoreStreet'), 0, 1, 0.05)] },
  outdoor: { help: t('panel.outdoor.help'),
    params: [P('outdoor.balcony', t('panel.param.balcony'), 0, 1, 0.05), P('outdoor.terrace', t('panel.param.terrace'), 0, 1, 0.05), P('outdoor.garden', t('panel.param.garden'), 0, 1, 0.05), P('outdoor.unknown', t('panel.param.scoreUnspecified'), 0, 1, 0.05)] },
  capped: { help: t('panel.capped.help'),
    params: [P('capped.hint', t('panel.param.scoreHint'), 0, 1, 0.05), P('capped.tolerance_pct', t('panel.param.tolerancePct'), 0, 20, 1)] },
  safety: { help: t('panel.safety.help'),
    params: [P('safety.good', t('panel.param.fullUpToRatio'), 0, 2, 0.1), P('safety.bad', t('panel.param.zeroFromRatio'), 0.5, 4, 0.1), P('safety.w_violence', t('panel.param.violenceShare'), 0, 1, 0.05), P('safety.unknown', t('panel.param.scoreNotRated'), 0, 1, 0.05)],
    curve: { x0: 0, x1: 2, unit: t('panel.unit.timesAverage'), f: s => x => falling(x, s.safety.good, s.safety.bad) } },
  supermarket: { help: t('panel.supermarket.help'),
    params: [P('supermarket.full', t('panel.param.fullUpToMin'), 0, 30, 1), P('supermarket.zero', t('panel.param.zeroFromMin'), 5, 60, 1), P('supermarket.superette', t('panel.param.superetteDiscount'), 0, 1, 0.05), P('supermarket.unknown', t('panel.param.scoreNotRated'), 0, 1, 0.05)],
    curve: { x0: 0, x1: 30, unit: 'min', f: s => x => curveAt(s.supermarket.curve, x) ?? falling(x, s.supermarket.full, s.supermarket.zero) } },
  pharmacy: { help: t('panel.pharmacy.help'),
    params: [P('pharmacy.full', t('panel.param.fullUpToMin'), 0, 30, 1), P('pharmacy.zero', t('panel.param.zeroFromMin'), 5, 60, 1), P('pharmacy.unknown', t('panel.param.scoreNotRated'), 0, 1, 0.05)],
    curve: { x0: 0, x1: 30, unit: 'min', f: s => x => curveAt(s.pharmacy.curve, x) ?? falling(x, s.pharmacy.full, s.pharmacy.zero) } },
};
// A destination of the household (scoring.js destsOf): the settings of its curve, by mode (docs/ARCHITECTURE.md §6.1). The seed's transit
// destination `paris` keeps its own (stations model, hubs) in SPEC.paris.
const P2 = (id, key, label, min, max, step) => P(`${id}.${key}`, label, min, max, step);
function destSpec(d) {
  const id = d.id, name = d.label || t('panel.dest.theDestination');
  const p = s => s[id] || destDefaults(d.mode);
  if (d.mode === 'transit') return { help: t('panel.help.transitTo', { name }),
    params: [P2(id, 'full', t('panel.param.fullUpToMin'), 0, 90, 1), P2(id, 'zero', t('panel.param.zeroFromMin'), 10, 120, 1), P2(id, 'unknown', t('panel.param.scoreUnknown'), 0, 1, 0.05)],
    curve: { x0: 0, x1: 80, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? falling(x, p(s).full, p(s).zero) }, transit: true };
  if (d.mode === 'bike') return { help: t('panel.help.bikeTo', { name }),
    params: [P2(id, 'full', t('panel.param.fullUpToMin'), 0, 60, 1), P2(id, 'zero', t('panel.param.zeroFromMin'), 5, 120, 1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? falling(x, p(s).full, p(s).zero) } };
  return { help: t('panel.help.driveTo', { name }),
    params: [P2(id, 'plateau', t('panel.param.plateau'), 1, 40, 1), P2(id, 'exponent', t('panel.param.exponent'), 0.5, 5, 0.1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? driveCurve(x, p(s).plateau, p(s).exponent) } };
}
// A household that buys: the cost criterion is the estimated monthly cost of a sale (scoring.js buyBranch), on the scale
// `cost_buy` {full, zero} (stored, else derived from price_max and the rate: deal.costScale), never the rent scale `cost`.
// Without a rate the note is on the price (deal.priceNote): nothing to set here then, the help says so.
function costBuySpec() {
  const cb = S.settings.cost_buy || {}, ok = Number.isFinite(cb.full) && Number.isFinite(cb.zero) && cb.zero > cb.full;
  const step = 100, x0 = ok ? Math.max(0, Math.floor(cb.full * 0.6 / step) * step) : 0, x1 = ok ? Math.ceil(cb.zero * 1.25 / step) * step : 0;
  // one of the pair edited alone would not be read (buyBranch takes a stored pair only): each input writes both
  const pair = ['cost_buy.full', 'cost_buy.zero'];
  return { help: deal.WORDS.buy.costHelp + (ok ? t('panel.help.costBuyRate') : ''),
    params: ok ? [{ ...P('cost_buy.full', t('panel.param.fullUpToEurMonth'), 0, 10000, 50), with: pair }, { ...P('cost_buy.zero', t('panel.param.zeroFromEurMonth'), 100, 15000, 50), with: pair }] : [],
    curve: ok ? { x0, x1, unit: '€', f: s => x => { const c = s.cost_buy && Number.isFinite(s.cost_buy.full) && Number.isFinite(s.cost_buy.zero) && s.cost_buy.zero > s.cost_buy.full ? s.cost_buy : cb; return curveAt(c.curve, x) ?? falling(x, c.full, c.zero); } } : null };
}
const specOf = (key, d) => (d && !(d.id === 'paris' && d.mode === 'transit') ? destSpec(d) : key === 'cost' && S.settings._kind === 'buy' ? costBuySpec() : SPEC[key]);
// "Travail", "École (le trajet de Chloé)": a destination as the panel names it
const destTitle = d => { const x = hhDest(d.id), who = x && x.who && !x.mine ? t('panel.dest.ofWho', { who: x.who }) : ''; return `${d.label || t(`panel.dest.${d.mode === 'drive' || d.mode === 'bike' ? d.mode : 'transit'}`)}${who}`; };
const CUTS = [
  ['rent', 'max', t('panel.cut.rentMax'), 50], ['surface', 'min', t('panel.cut.surfaceMin'), 1], ['rooms', 'min', t('panel.cut.roomsMin'), 1],
  ['furnished', null, t('panel.cut.furnished')], ['ppm', 'min', t('panel.cut.ppmMin'), 0.5],
  ['employer', null, t('panel.cut.employer')],
  ['employer_probable', null, t('panel.cut.employerProbable')],
];
// Off by default; the Questions page proposes them after a réponse « indispensable ».
const CUTS_MORE = [
  ['supermarket', 'max', t('panel.cut.supermarketMax'), 1], ['parking', null, t('panel.cut.parking')], ['outdoor', null, t('panel.cut.outdoor')],
  ['ground_floor', null, t('panel.cut.groundFloor')], ['top_floor', null, t('panel.cut.topFloor')], ['high_floor', null, t('panel.cut.highFloor')],
];

function numInput(p, onChange) {
  const input = h('input', { type: 'number', min: p.min, max: p.max, step: p.step, value: get(p.path) ?? effectiveAt(p.path) ?? '', id: 'p-' + keysOf(p.path).join('.').replace(/[^\w]+/g, '-'), inputmode: 'decimal' });
  input.addEventListener('input', () => {
    const v = parseFloat(input.value); if (!Number.isFinite(v)) return;
    // a pair read together (p.with): the other value is written too, from the effective formula, when not stored yet
    for (const q of p.with || []) if (q !== p.path && get(q) == null && effectiveAt(q) != null) set(q, effectiveAt(q));
    set(p.path, v); onChange();
  });
  return h('label', { class: 'param' }, h('span', { text: p.label }), input);
}
function curveSvg(c) {
  const NS = 'http://www.w3.org/2000/svg', W = 300, H = 44;
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'curve'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('aria-hidden', 'true');
  const base = document.createElementNS(NS, 'line');
  for (const [k, v] of [['x1', 0], ['x2', W], ['y1', 33], ['y2', 33]]) base.setAttribute(k, v);
  const path = document.createElementNS(NS, 'path');
  const t0 = document.createElementNS(NS, 'text'), t1 = document.createElementNS(NS, 'text');
  t0.setAttribute('x', 0); t0.setAttribute('y', 43); t0.textContent = `${c.x0} ${c.unit}`;
  t1.setAttribute('x', W); t1.setAttribute('y', 43); t1.setAttribute('text-anchor', 'end'); t1.textContent = `${c.x1} ${c.unit}`;
  svg.append(base, path, t0, t1);
  const draw = () => {
    const f = c.f(S.draft); let d = '';
    for (let i = 0; i <= 60; i++) { const x = c.x0 + (c.x1 - c.x0) * i / 60; const y = Math.max(0, Math.min(1, f(x) ?? 0)); d += `${i ? 'L' : 'M'}${(W * i / 60).toFixed(1)},${(31 - y * 28).toFixed(1)}`; }
    path.setAttribute('d', d);
  };
  draw();
  return { svg, draw };
}

// First level: one weight slider per criterion. Folded: the shape of each curve ("Réglages avancés") and the
// hard cuts ("Seuils éliminatoires"). Which folds are open survives a rebuild of the panel.
const openFolds = new Set();
function fold(cls, id, title, ...kids) {
  const d = h('details', { class: cls, id: `fold-${id}`, open: openFolds.has(id) }, h('summary', { text: title }), kids);
  d.addEventListener('toggle', () => { if (d.open) openFolds.add(id); else openFolds.delete(id); });
  return d;
}
export function buildPanel(body, onChange) {
  const redraws = [], shares = [];
  const changed = () => { for (const r of redraws) r(); onChange(); };
  // whose formula this is: the active profile's, and only it (each profile has its own; nothing here touches the other's)
  const me = canScore() && !S.formulaOff ? profileName(S.profile) : null, others = me ? peers().map(m => profileName(m.id)) : [];
  const o = others.length === 1 ? others[0] : others.length > 1 ? t('panel.otherMembers') : null;
  const kids = [
    S.formulaOff ? h('p', { class: 'callout', id: 'panel-shared', text: t('panel.formulaOff') }) : null,
    me ? h('p', { class: 'crit-help', id: 'panel-whose', text: t('panel.whose', { me }) + (o ? t(others.length > 1 ? 'panel.othersMany' : 'panel.othersOne', { name: o[0].toUpperCase() + o.slice(1) }) : '') })
      : S.formulaOff ? null : h('p', { class: 'callout', id: 'panel-whose', text: t('panel.readOnly') }),
    h('p', { class: 'crit-help', text: me ? t('panel.weightHelpMine', { me }) : t('panel.weightHelp') })];
  // the lines of the formula: the household's destinations, then the criteria it has turned on (scoring.js)
  const eff = S.settings, lines = criteriaOf(eff), LABEL = Object.fromEntries(lines), dests = destsOf(eff);
  for (const [group, keys] of groupsOf(eff)) {
   kids.push(h('h3', { class: 'crit-group', text: group }));
   for (const key of keys) {
    const d = dests.find(x => x.id === key), spec = specOf(key, d), label = d ? destTitle(d) : LABEL[key];
    if (!spec || !S.draft.weights) continue;
    if (!(key in S.draft.weights)) S.draft.weights[key] = 0;
    if (d && spec !== SPEC[key] && !S.draft[key]) S.draft[key] = destDefaults(d.mode);
    // weights derived from the Questions page can exceed 40 (the cost often does) and carry halves: the slider follows
    const top = Math.max(40, Math.ceil(S.draft.weights[key] / 10) * 10);
    const slider = h('input', { type: 'range', min: 0, max: top, step: 0.5, value: S.draft.weights[key], id: `w-${key}`, 'aria-label': t('panel.weightLabel', { label }) });
    const out = h('output', { for: `w-${key}`, text: fmt1(S.draft.weights[key]) });
    const share = h('span', { class: 'share' });
    const fill = () => slider.style.setProperty('--fill', `${(slider.value / top) * 100}%`);
    fill();
    slider.addEventListener('input', () => { S.draft.weights[key] = +slider.value; out.textContent = fmt1(+slider.value); fill(); changed(); });
    shares.push(() => { const tot = lines.reduce((a, [k]) => a + Math.max(0, +S.draft.weights[k] || 0), 0); share.textContent = tot ? t('panel.share', { n: String(Math.round(100 * S.draft.weights[key] / tot)) }) : ''; });
    const sw = h('i', { class: 'crit-sw' }); sw.style.background = critColor(key, eff);
    const adv = [h('p', { class: 'crit-help', 'data-gloss': '1', text: spec.help })];
    if (spec.curve) { const c = curveSvg(spec.curve); adv.push(c.svg); redraws.push(c.draw); }
    const params = spec.params.map(p => numInput(p, changed));
    // the period and the wait of a transit destination (the seed's `paris`: also the blurred position)
    const tkey = key === 'paris' ? 'paris' : spec.transit ? key : null;
    if (key === 'paris') {
      const sel = h('select', { id: 'p-range' }, [['pessimistic', t('panel.range.pessimistic')], ['central', t('panel.range.central')], ['optimistic', t('panel.range.optimistic')]].map(([v, txt]) => h('option', { value: v, text: txt })));
      sel.value = S.draft.range;
      sel.addEventListener('change', () => { S.draft.range = sel.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: t('panel.rangeLabel') }), sel));
    }
    if (tkey) {
      const T = S.draft[tkey];
      const per = h('select', { id: 'p-period' }, [['offpeak', t('panel.period.offpeak')], ['peak', t('panel.period.peak')], ['average', t('panel.period.average')]].map(([v, tt]) => h('option', { value: v, text: tt })));
      if (tkey !== 'paris') per.id = `p-period-${tkey}`;
      per.value = T.period || 'offpeak';
      per.addEventListener('change', () => { T.period = per.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: t('panel.periodLabel') }), per));
      const wt = h('select', { id: 'p-wait' }, [['average', t('panel.wait.average')], ['planned', t('panel.wait.planned')]].map(([v, tt]) => h('option', { value: v, text: tt })));
      if (tkey !== 'paris') wt.id = `p-wait-${tkey}`;
      wt.value = T.wait === 'planned' ? 'planned' : 'average';
      wt.addEventListener('change', () => { T.wait = wt.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: d && d.label ? t('panel.waitLabelTo', { label: d.label }) : t('panel.waitLabel') }), wt));
    }
    adv.push(h('div', { class: 'params' }, params));
    if (spec.advanced) adv.push(h('div', { class: 'params' }, spec.advanced.map(p => numInput(p, changed))));
    kids.push(h('div', { class: 'crit' }, h('div', { class: 'crit-top' }, h('label', { class: 'crit-title', for: `w-${key}` }, sw, label), share, out), slider, fold('adv', key, t('panel.advanced'), adv)));
   }
  }
  // hard cuts, folded
  const cutKids = [h('p', { class: 'crit-help', 'data-gloss': '1', text: t('panel.cutsHelp') + (o ? t(others.length > 1 ? 'panel.cutsHelpMany' : 'panel.cutsHelpOne', { me, o }) : '') })];
  // the cuts of a criterion the household turned off do not apply (scoring.js effective): not offered
  const offCuts = new Set(hhCriteria().filter(c => c && c.kind !== 'destination' && (c.enabled === false || c.available === false)).flatMap(c => (Array.isArray(c.cuts) ? c.cuts : [])));
  // one cut per destination that scores or cuts: "Travail au plus à (min)"
  const destCuts = dests.filter(d => d.role !== 'info').map(d => [d.id, 'max', t(d.mode === 'drive' ? 'panel.cut.destMaxPeak' : 'panel.cut.destMax', { title: destTitle(d) }), 1]);
  // a household that buys: the cuts of a sale (deal.cutLabels) in place of the rent ones
  const dl = deal.cutLabels(deal.kindOf(S.household)), keep = ([key]) => !dl || !dl.hide.includes(key);
  const rowsCut = [...(dl ? dl.panel : []), ...CUTS.slice(0, 5).filter(keep), ...destCuts, ...CUTS.slice(5).filter(keep), ...CUTS_MORE].filter(([key]) => !offCuts.has(key));
  for (const [key, field, label, step] of rowsCut) {
    // a destination added since the formula was saved: its cut as the household sets it (effective), else off
    const isDest = destCuts.some(x => x[0] === key);
    const base = S.draft.cuts[key] || (S.settings.cuts && S.settings.cuts[key]) || (isDest ? { on: false, max: 45 } : null);
    if (!base) continue;
    const own = () => { if (!S.draft.cuts[key]) S.draft.cuts[key] = { ...base }; return S.draft.cuts[key]; };
    if (key === CUTS_MORE[0][0]) cutKids.push(h('p', { class: 'crit-help', text: me ? t('panel.optionalCutsMine', { me }) : t('panel.optionalCuts') }));
    const cb = h('input', { type: 'checkbox', id: `cut-${key}-on`, checked: !!base.on });
    cb.addEventListener('change', () => { own().on = cb.checked; changed(); });
    let num = h('span');
    if (field) {
      num = h('input', { type: 'number', id: `cut-${key}`, step, min: 0, value: base[field], 'aria-label': label, inputmode: 'decimal' });
      num.addEventListener('input', () => { const v = parseFloat(num.value); if (Number.isFinite(v)) { own()[field] = v; changed(); } });
    }
    cutKids.push(h('div', { class: 'cutrow' }, cb, h('label', { for: `cut-${key}-on`, text: label }), num));
  }
  // the household's custom criteria (custom.cutDefs): one cut each; one not available here is shown greyed with why
  const cdefs = custom.cutDefs(S.household).filter(d => d.enabled);
  if (cdefs.length) cutKids.push(h('p', { class: 'crit-help', text: t('panel.yourCriteria') }));
  for (const d of cdefs) {
    const base = S.draft.cuts[d.key] || (S.settings.cuts && S.settings.cuts[d.key]) || (d.scale ? { on: false, min: d.min } : { on: false });
    const own = () => { if (!S.draft.cuts[d.key]) S.draft.cuts[d.key] = { ...base }; return S.draft.cuts[d.key]; };
    const cb = h('input', { type: 'checkbox', id: `cut-${d.key}-on`, checked: !!base.on && d.available, disabled: !d.available });
    cb.addEventListener('change', () => { own().on = cb.checked; changed(); });
    let num = h('span');
    if (d.scale) {
      num = h('input', { type: 'number', id: `cut-${d.key}`, step: 5, min: 0, max: 100, value: Math.round((typeof base.min === 'number' ? base.min : d.min) * 100), 'aria-label': t('panel.customMin', { label: d.label }), inputmode: 'decimal', disabled: !d.available });
      num.addEventListener('input', () => { const v = parseFloat(num.value); if (Number.isFinite(v)) { own().min = Math.min(1, Math.max(0, v / 100)); changed(); } });
    }
    cutKids.push(h('div', { class: 'cutrow' + (d.available ? '' : ' dim') }, cb, h('label', { for: `cut-${d.key}-on`, text: d.text || d.label }, d.reason ? h('small', { text: ` ${d.reason}` }) : null), num));
  }
  // the margin of an estimated drive time, per destination by car
  const margins = dests.filter(d => d.mode === 'drive' && d.role !== 'info' && S.draft.cuts[d.id]).map(d => numInput(P(`cuts.${d.id}.margin`, destCuts.length > 1 && d.label ? t('panel.marginFor', { label: d.label }) : t('panel.margin'), 0, 20, 1), changed));
  if (margins.length) cutKids.push(h('div', { class: 'params', style: 'margin-top:8px' }, margins));
  kids.push(fold('fold', 'cuts', t('panel.cuts'), cutKids));
  // likes and dislikes: points added to or taken from the note of a listing that has the feature
  kids.push(fold('fold', 'likes', t('panel.likes'), [h('p', { class: 'crit-help', text: t('panel.likesHelp') }),
    h('div', { class: 'params' }, [P('likes.ground_floor', t('panel.like.ground_floor'), -30, 30, 0.5), P('likes.top_floor', t('panel.like.top_floor'), -30, 30, 0.5), P('likes.high_floor', t('panel.like.high_floor'), -30, 30, 0.5), P('likes.cellar', t('panel.like.cellar'), -30, 30, 0.5)].map(p => numInput(p, changed)))]));
  redraws.push(() => shares.forEach(f => f()));
  shares.forEach(f => f());
  body.replaceChildren(...kids);
  body.querySelectorAll('[data-gloss]').forEach(glossElement);
}
