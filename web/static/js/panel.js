// Live scoring panel: every input writes into S.draft (my formula, in its stored shape: never the effective one) and
// calls onChange at once (the page scores again with the effective formula, store.js).
import { h, fmt1 } from './util.js';
import { S, profileName, peers, canScore } from './store.js';
import { criteriaOf, groupsOf, destsOf, destDefaults, driveCurve, falling, rising, curveAt } from './scoring.js';
import { critColor } from './ui.js';
import { criteria as hhCriteria, dest as hhDest } from './household.js';
import { glossElement } from './gloss.js';
import * as deal from './deal.js';
import * as custom from './custom.js';

const get = path => path.split('.').reduce((o, k) => (o == null ? o : o[k]), S.draft);
const set = (path, v) => { const ks = path.split('.'); const last = ks.pop(); ks.reduce((o, k) => o[k], S.draft)[last] = v; };

const P = (path, label, min, max, step) => ({ path, label, min, max, step });
const SPEC = {
  drive: { help: "Note = (plateau / temps) puissance exposant, plafonnée à 100 %. Le temps est une estimation en heure de pointe.",
    params: [P('drive.plateau', 'Plateau, en minutes', 1, 40, 1), P('drive.exponent', 'Exposant', 0.5, 5, 0.1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(s.drive.curve, x) ?? driveCurve(x, s.drive.plateau, s.drive.exponent) } },
  paris: { help: "Temps de porte à porte vers Paris, toutes lignes confondues : marche ou vélo jusqu'à la gare, attente, trajet, correspondance. 100 % en dessous du premier temps, 0 % au second. L'option à vélo compte avec une décote.",
    params: [P('paris.full', '100 % jusqu\'à (min)', 0, 90, 1), P('paris.zero', '0 % à partir de (min)', 10, 120, 1), P('paris.bike_factor', 'Décote du vélo ou de la trottinette', 0, 1, 0.05), P('paris.unknown', 'Note si accès inconnu', 0, 1, 0.05)],
    advanced: [P('paris.hubs.Châtelet-les-Halles', 'Poids de Châtelet', 0, 5, 0.5), P('paris.hubs.La Défense', 'Poids de La Défense', 0, 5, 0.5), P('paris.hubs.Charles de Gaulle-Étoile', "Poids d'Étoile", 0, 5, 0.5),
      P('paris.hubs.Auber/Saint-Lazare', 'Poids de Saint-Lazare, Auber', 0, 5, 0.5), P('paris.hubs.Gare du Nord', 'Poids de Gare du Nord', 0, 5, 0.5)],
    curve: { x0: 0, x1: 80, unit: 'min', f: s => x => curveAt(s.paris.curve, x) ?? falling(x, s.paris.full, s.paris.zero) } },
  cost: { help: "Coût total par mois : loyer, charges et énergie estimée (le loyer CC seul quand l'énergie est inconnue). 100 % en dessous du premier montant, 0 % au second. Entre les deux, chaque euro pèse autant : c'est la monnaie des Questions.",
    params: [P('cost.full', '100 % jusqu\'à (€)', 0, 3000, 50), P('cost.zero', '0 % à partir de (€)', 500, 4000, 50)],
    curve: { x0: 800, x1: 2400, unit: '€', f: s => x => curveAt(s.cost.curve, x) ?? falling(x, s.cost.full, s.cost.zero) } },
  surface: { help: "Surface utile : la surface annoncée moins les espaces perdus ou dégradés (2e WC, entrée, cave, loggia, chambre en trop). À défaut, la surface annoncée. 0 % à la première surface, 100 % à la seconde et au-delà.",
    params: [P('surface.zero', '0 % à (m²)', 20, 150, 1), P('surface.full', '100 % à partir de (m²)', 30, 200, 1)],
    curve: { x0: 50, x1: 100, unit: 'm²', f: s => x => curveAt(s.surface.curve, x) ?? rising(x, s.surface.zero, s.surface.full) } },
  layout: { help: "Quatre points, chacun avec sa part : une chambre pour deux (comptée comme bonne, sauf si sa surface annoncée est sous le minimum ; un placard connu est un petit bonus), une deuxième pièce pour un bureau, un grand séjour (note selon sa surface, cuisine ouverte comprise : la courbe ci-dessous), des WC séparés. Un point non précisé compte pour une note neutre, jamais comme un non.",
    params: [P('layout.bedroom', 'Part de la chambre', 0, 1, 0.05), P('layout.office', 'Part du bureau', 0, 1, 0.05), P('layout.living', 'Part du grand séjour', 0, 1, 0.05), P('layout.wc', 'Part des WC séparés', 0, 1, 0.05),
      P('layout.bedroom_min', 'Chambre trop petite sous (m²)', 0, 20, 0.5), P('layout.living_zero', 'Séjour : 0 % à (m²)', 0, 60, 1), P('layout.living_full', 'Séjour : 100 % à partir de (m²)', 0, 80, 1),
      P('layout.unknown', 'Note d\'un point non précisé', 0, 1, 0.05), P('layout.no_cupboard', 'Chambre sans placard connu', 0, 1, 0.05)],
    curve: { x0: 10, x1: 40, unit: 'm²', f: s => x => rising(x, s.layout.living_zero, s.layout.living_full) } },
  parking: { help: 'Oui 100 %, non 0 %.', params: [P('parking.unknown', 'Note si inconnu', 0, 1, 0.05), P('parking.optional', 'Note si en option', 0, 1, 0.05), P('parking.nearby', 'Note si rue seulement', 0, 1, 0.05)] },
  outdoor: { help: "Un petit plus. Aucun extérieur 0 %. Une loggia seule ne compte pas ici : elle est dans la surface. La note maximale va à un extérieur en rez-de-chaussée où les chats peuvent sortir sans danger.",
    params: [P('outdoor.balcony', 'Balcon', 0, 1, 0.05), P('outdoor.terrace', 'Terrasse', 0, 1, 0.05), P('outdoor.garden', 'Jardin', 0, 1, 0.05), P('outdoor.cat_safe', 'Sûr pour les chats', 0, 1, 0.05), P('outdoor.unknown', 'Note si non précisé', 0, 1, 0.05)] },
  summer: { help: "Climatisation ou pompe à chaleur réversible : 100 %. Sinon la note part du DPE, corrigée par l'étage, le caractère traversant et les volets.",
    params: [P('summer.top_floor', 'Dernier étage', -1, 0, 0.05), P('summer.through', 'Traversant', 0, 1, 0.05), P('summer.shutters', 'Volets', 0, 1, 0.05), P('summer.max', 'Maximum sans climatisation', 0, 1, 0.05)],
    advanced: ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'unknown'].map(k => P(`summer.dpe.${k}`, k === 'unknown' ? 'DPE inconnu' : `DPE ${k}`, 0, 1, 0.05)) },
  capped: { help: 'Logement intermédiaire (LLI) ou mention Pinel dans le texte : 100 %. Loyer sous le plafond légal sans mention : note partielle.',
    params: [P('capped.hint', 'Note si simple indice', 0, 1, 0.05), P('capped.tolerance_pct', 'Tolérance au-dessus du plafond (%)', 0, 20, 1)] },
  aesthetic: { help: "Note des photos de l'intérieur quand il y en a. Sans photo de l'intérieur : note estimée d'après le texte, l'année de construction et le DPE (indiquée comme estimée). Les réglages ci-dessous ne servent que si aucune estimation n'existe : base, plus parquet ou stratifié, plus immeuble récent ou rénové, moins immeuble ancien non rénové.",
    params: [P('aesthetic.base', 'Base', 0, 1, 0.05), P('aesthetic.parquet', 'Parquet ou stratifié', 0, 1, 0.05), P('aesthetic.recent', 'Récent ou rénové', 0, 1, 0.05), P('aesthetic.old', 'Ancien non rénové', -1, 0, 0.05),
      P('aesthetic.recent_year', 'Récent à partir de', 1950, 2030, 1), P('aesthetic.old_year', 'Ancien avant', 1900, 2020, 1)] },
  safety: { help: "Chiffres officiels à l'échelle de la commune, rapportés à la moyenne d'Île-de-France (1 = moyenne). Ils ne disent rien d'une rue précise.",
    params: [P('safety.good', '100 % jusqu\'au rapport', 0, 2, 0.1), P('safety.bad', '0 % à partir du rapport', 0.5, 4, 0.1), P('safety.w_violence', 'Part des violences aux personnes', 0, 1, 0.05), P('safety.unknown', 'Note si non évalué', 0, 1, 0.05)],
    curve: { x0: 0, x1: 2, unit: 'x la moyenne', f: s => x => falling(x, s.safety.good, s.safety.bad) } },
  supermarket: { help: 'Un vrai supermarché à pied : 100 % en dessous du premier temps, 0 % au second. Une supérette compte avec une décote.',
    params: [P('supermarket.full', '100 % jusqu\'à (min)', 0, 30, 1), P('supermarket.zero', '0 % à partir de (min)', 5, 60, 1), P('supermarket.superette', 'Décote de la supérette', 0, 1, 0.05), P('supermarket.unknown', 'Note si non évalué', 0, 1, 0.05)],
    curve: { x0: 0, x1: 30, unit: 'min', f: s => x => curveAt(s.supermarket.curve, x) ?? falling(x, s.supermarket.full, s.supermarket.zero) } },
  pharmacy: { help: 'Pharmacie à pied : 100 % en dessous du premier temps, 0 % au second.',
    params: [P('pharmacy.full', '100 % jusqu\'à (min)', 0, 30, 1), P('pharmacy.zero', '0 % à partir de (min)', 5, 60, 1), P('pharmacy.unknown', 'Note si non évalué', 0, 1, 0.05)],
    curve: { x0: 0, x1: 30, unit: 'min', f: s => x => curveAt(s.pharmacy.curve, x) ?? falling(x, s.pharmacy.full, s.pharmacy.zero) } },
};
// A destination of the household (scoring.js destsOf): the settings of its curve, by mode (§6.4). The seed's transit
// destination `paris` keeps its own (stations model, hubs) in SPEC.paris.
const P2 = (id, key, label, min, max, step) => P(`${id}.${key}`, label, min, max, step);
function destSpec(d) {
  const id = d.id, name = d.label || (d.mode === 'drive' ? 'la destination' : 'la destination');
  const p = s => s[id] || destDefaults(d.mode);
  if (d.mode === 'transit') return { help: `Temps de porte à porte vers ${name} : marche ou vélo jusqu'à l'arrêt, attente, trajet, correspondances. 100 % en dessous du premier temps, 0 % au second.`,
    params: [P2(id, 'full', '100 % jusqu\'à (min)', 0, 90, 1), P2(id, 'zero', '0 % à partir de (min)', 10, 120, 1), P2(id, 'unknown', 'Note si inconnu', 0, 1, 0.05)],
    curve: { x0: 0, x1: 80, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? falling(x, p(s).full, p(s).zero) }, transit: true };
  if (d.mode === 'bike') return { help: `Temps à vélo jusqu'à ${name}. 100 % en dessous du premier temps, 0 % au second.`,
    params: [P2(id, 'full', '100 % jusqu\'à (min)', 0, 60, 1), P2(id, 'zero', '0 % à partir de (min)', 5, 120, 1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? falling(x, p(s).full, p(s).zero) } };
  return { help: `Note = (plateau / temps) puissance exposant, plafonnée à 100 %. Le temps jusqu'à ${name} est une estimation en heure de pointe.`,
    params: [P2(id, 'plateau', 'Plateau, en minutes', 1, 40, 1), P2(id, 'exponent', 'Exposant', 0.5, 5, 0.1)],
    curve: { x0: 0, x1: 60, unit: 'min', f: s => x => curveAt(p(s).curve, x) ?? driveCurve(x, p(s).plateau, p(s).exponent) } };
}
const specOf = (key, d) => (d && !(d.id === 'paris' && d.mode === 'transit') ? destSpec(d) : SPEC[key]);
// "Travail", "École (le trajet de Chloé)": a destination as the panel names it
const destTitle = d => { const x = hhDest(d.id), who = x && x.who && !x.mine ? ` (trajet de ${x.who})` : ''; return `${d.label || (d.mode === 'drive' ? 'Trajet en voiture' : d.mode === 'bike' ? 'Trajet à vélo' : 'Transports en commun')}${who}`; };
const CUTS = [
  ['rent', 'max', 'Loyer CC maximum (€)', 50], ['surface', 'min', 'Surface annoncée minimum (m²)', 1], ['rooms', 'min', 'Nombre de pièces minimum', 1],
  ['furnished', null, 'Exclure les meublés'], ['ppm', 'min', 'Loyer au m² minimum (écarte les chambres en colocation)', 0.5],
  ['employer', null, 'Logements réservés Action Logement (salariés d\'entreprises cotisantes)'],
  ['employer_probable', null, '…et les logements au barème Foncière Logement (probable)'],
];
// Off by default; the Questions page proposes them after a réponse « indispensable ».
const CUTS_MORE = [
  ['supermarket', 'max', 'Supermarché à pied au plus à (min)', 1], ['parking', null, 'Exclure sans parking'], ['outdoor', null, 'Exclure sans extérieur'],
  ['wc', null, 'Exclure si les WC sont dans la salle de bain'], ['office', null, 'Exclure sans pièce pour un bureau'],
  ['ground_floor', null, 'Exclure les rez-de-chaussée sans jardin'], ['top_floor', null, 'Exclure les derniers étages'], ['high_floor', null, 'Exclure les étages élevés (4e ou plus)'],
];

function numInput(p, onChange) {
  const input = h('input', { type: 'number', min: p.min, max: p.max, step: p.step, value: get(p.path), id: 'p-' + p.path.replace(/[^\w]+/g, '-'), inputmode: 'decimal' });
  input.addEventListener('input', () => { const v = parseFloat(input.value); if (Number.isFinite(v)) { set(p.path, v); onChange(); } });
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
  const o = others.length === 1 ? others[0] : others.length > 1 ? 'les autres membres' : null;
  const kids = [
    S.formulaOff ? h('p', { class: 'callout', id: 'panel-shared', text: "Le serveur n'a pas encore été redémarré : en attendant, ces réglages sont encore les mêmes pour tous les membres. Après le redémarrage, chacun aura sa propre formule." }) : null,
    me ? h('p', { class: 'crit-help', id: 'panel-whose', text: `Ces réglages sont ceux de ${me}, et de ${me} seulement : poids, courbes, goûts et seuils éliminatoires.${o ? ` ${o[0].toUpperCase() + o.slice(1)} ${others.length > 1 ? 'ont' : 'a'} les leurs, que rien ici ne modifie.`.replace(' a les leurs', ' a les siens') : ''}` })
      : S.formulaOff ? null : h('p', { class: 'callout', id: 'panel-whose', text: 'Accès en lecture seule : cette formule est celle d\'un membre du foyer, elle ne se modifie pas d\'ici.' }),
    h('p', { class: 'crit-help', text: `Le poids dit combien un critère compte dans ${me ? 'ce' : 'le'} score. La liste se reclasse pendant le réglage. Les réponses ${me ? `de ${me} ` : ''}dans l'onglet Questions règlent aussi ces poids.` })];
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
    const slider = h('input', { type: 'range', min: 0, max: top, step: 0.5, value: S.draft.weights[key], id: `w-${key}`, 'aria-label': `Poids du critère ${label}` });
    const out = h('output', { for: `w-${key}`, text: fmt1(S.draft.weights[key]) });
    const share = h('span', { class: 'share' });
    const fill = () => slider.style.setProperty('--fill', `${(slider.value / top) * 100}%`);
    fill();
    slider.addEventListener('input', () => { S.draft.weights[key] = +slider.value; out.textContent = fmt1(+slider.value); fill(); changed(); });
    shares.push(() => { const tot = lines.reduce((a, [k]) => a + Math.max(0, +S.draft.weights[k] || 0), 0); share.textContent = tot ? `${Math.round(100 * S.draft.weights[key] / tot)} %` : ''; });
    const sw = h('i', { class: 'crit-sw' }); sw.style.background = critColor(key, eff);
    const adv = [h('p', { class: 'crit-help', 'data-gloss': '1', text: spec.help })];
    if (spec.curve) { const c = curveSvg(spec.curve); adv.push(c.svg); redraws.push(c.draw); }
    const params = spec.params.map(p => numInput(p, changed));
    // the period and the wait of a transit destination (the seed's `paris`: also the blurred position)
    const tkey = key === 'paris' ? 'paris' : spec.transit ? key : null;
    if (key === 'paris') {
      const sel = h('select', { id: 'p-range' }, [['pessimistic', 'Pessimiste (haut de la fourchette)'], ['central', 'Central'], ['optimistic', 'Optimiste']].map(([v, t]) => h('option', { value: v, text: t })));
      sel.value = S.draft.range;
      sel.addEventListener('change', () => { S.draft.range = sel.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: 'Quand la position est floutée, compter le temps' }), sel));
    }
    if (tkey) {
      const T = S.draft[tkey];
      const per = h('select', { id: 'p-period' }, [['offpeak', 'Hors pointe (télétravail, sorties)'], ['peak', 'En heure de pointe'], ['average', 'Moyenne des deux horaires']].map(([v, tt]) => h('option', { value: v, text: tt })));
      if (tkey !== 'paris') per.id = `p-period-${tkey}`;
      per.value = T.period || 'offpeak';
      per.addEventListener('change', () => { T.period = per.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: 'Horaire pris en compte' }), per));
      const wt = h('select', { id: 'p-wait' }, [['average', 'Temps moyen, sans regarder les horaires (attente moyenne comprise)'], ['planned', 'En partant au bon moment, horaires en main']].map(([v, tt]) => h('option', { value: v, text: tt })));
      if (tkey !== 'paris') wt.id = `p-wait-${tkey}`;
      wt.value = T.wait === 'planned' ? 'planned' : 'average';
      wt.addEventListener('change', () => { T.wait = wt.value; changed(); });
      params.push(h('label', { class: 'param', style: 'grid-column:1/-1' }, h('span', { text: `Temps de trajet ${d && d.label ? `vers ${d.label} ` : ''}affiché et noté` }), wt));
    }
    adv.push(h('div', { class: 'params' }, params));
    if (spec.advanced) adv.push(h('div', { class: 'params' }, spec.advanced.map(p => numInput(p, changed))));
    kids.push(h('div', { class: 'crit' }, h('div', { class: 'crit-top' }, h('label', { class: 'crit-title', for: `w-${key}` }, sw, label), share, out), slider, fold('adv', key, 'Réglages avancés', adv)));
   }
  }
  // hard cuts, folded
  const cutKids = [h('p', { class: 'crit-help', 'data-gloss': '1', text: `Les seuils excluent une annonce quel que soit son score. Une valeur inconnue ne déclenche jamais une exclusion.${o ? ` Ce sont les seuils de ${me} : une annonce qu'ils excluent reste visible pour ${o}, sauf si ${others.length > 1 ? 'leurs' : 'ses'} propres seuils l'excluent aussi.` : ''}` })];
  // the cuts of a criterion the household turned off do not apply (scoring.js effective): not offered
  const offCuts = new Set(hhCriteria().filter(c => c && c.kind !== 'destination' && (c.enabled === false || c.available === false)).flatMap(c => (Array.isArray(c.cuts) ? c.cuts : [])));
  // one cut per destination that scores or cuts: "Travail au plus à (min)"
  const destCuts = dests.filter(d => d.role !== 'info').map(d => [d.id, 'max', `${destTitle(d)} : au plus à (min)${d.mode === 'drive' ? ', en pointe' : ''}`, 1]);
  // a household that buys: the cuts of a sale (deal.cutLabels) in place of the rent ones
  const dl = deal.cutLabels(deal.kindOf(S.household)), keep = ([key]) => !dl || !dl.hide.includes(key);
  const rowsCut = [...(dl ? dl.panel : []), ...CUTS.slice(0, 5).filter(keep), ...destCuts, ...CUTS.slice(5).filter(keep), ...CUTS_MORE].filter(([key]) => !offCuts.has(key));
  for (const [key, field, label, step] of rowsCut) {
    // a destination added since the formula was saved: its cut as the household sets it (effective), else off
    const isDest = destCuts.some(x => x[0] === key);
    const base = S.draft.cuts[key] || (S.settings.cuts && S.settings.cuts[key]) || (isDest ? { on: false, max: 45 } : null);
    if (!base) continue;
    const own = () => { if (!S.draft.cuts[key]) S.draft.cuts[key] = { ...base }; return S.draft.cuts[key]; };
    if (key === CUTS_MORE[0][0]) cutKids.push(h('p', { class: 'crit-help', text: `Filtres facultatifs, proposés par les Questions quand une réponse${me ? ` de ${me}` : ''} est « indispensable » :` }));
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
  if (cdefs.length) cutKids.push(h('p', { class: 'crit-help', text: 'Vos critères :' }));
  for (const d of cdefs) {
    const base = S.draft.cuts[d.key] || (S.settings.cuts && S.settings.cuts[d.key]) || (d.scale ? { on: false, min: d.min } : { on: false });
    const own = () => { if (!S.draft.cuts[d.key]) S.draft.cuts[d.key] = { ...base }; return S.draft.cuts[d.key]; };
    const cb = h('input', { type: 'checkbox', id: `cut-${d.key}-on`, checked: !!base.on && d.available, disabled: !d.available });
    cb.addEventListener('change', () => { own().on = cb.checked; changed(); });
    let num = h('span');
    if (d.scale) {
      num = h('input', { type: 'number', id: `cut-${d.key}`, step: 5, min: 0, max: 100, value: Math.round((typeof base.min === 'number' ? base.min : d.min) * 100), 'aria-label': `${d.label} : note minimale (%)`, inputmode: 'decimal', disabled: !d.available });
      num.addEventListener('input', () => { const v = parseFloat(num.value); if (Number.isFinite(v)) { own().min = Math.min(1, Math.max(0, v / 100)); changed(); } });
    }
    cutKids.push(h('div', { class: 'cutrow' + (d.available ? '' : ' dim') }, cb, h('label', { for: `cut-${d.key}-on`, text: d.text || d.label }, d.reason ? h('small', { text: ` ${d.reason}` }) : null), num));
  }
  // the margin of an estimated drive time, per destination by car
  const margins = dests.filter(d => d.mode === 'drive' && d.role !== 'info' && S.draft.cuts[d.id]).map(d => numInput(P(`cuts.${d.id}.margin`, `Marge du « trajet incertain »${destCuts.length > 1 && d.label ? ` (${d.label})` : ''} (min)`, 0, 20, 1), changed));
  if (margins.length) cutKids.push(h('div', { class: 'params', style: 'margin-top:8px' }, margins));
  kids.push(fold('fold', 'cuts', 'Seuils éliminatoires', cutKids));
  // likes and dislikes: points added to or taken from the note of a listing that has the feature
  kids.push(fold('fold', 'likes', 'Goûts : bonus et malus', [h('p', { class: 'crit-help', text: "Points ajoutés à la note d'une annonce qui a ce trait, retirés quand ils sont négatifs. 0 : sans effet. Les Questions (« Ce qui te plaît ou te gêne ») les règlent ; ils se retouchent ici." }),
    h('div', { class: 'params' }, [P('likes.ground_floor', 'Rez-de-chaussée sans jardin', -30, 30, 0.5), P('likes.top_floor', 'Dernier étage', -30, 30, 0.5), P('likes.high_floor', 'Étage élevé (4e ou plus)', -30, 30, 0.5), P('likes.cellar', 'Cave', -30, 30, 0.5), P('likes.tiles', 'Carrelage dans les pièces de vie', -30, 30, 0.5)].map(p => numInput(p, changed)))]));
  redraws.push(() => shares.forEach(f => f()));
  shares.forEach(f => f());
  body.replaceChildren(...kids);
  body.querySelectorAll('[data-gloss]').forEach(glossElement);
}
