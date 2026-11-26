// Comparison of 2 to 4 flats, the PURE part (no DOM, no network, no storage): the selection and its limit, the
// address of a comparison, the rows of the table (one cell per flat), which cell of a row is the best or the worst,
// which rows say the same thing everywhere, and the plain-rule summary in French. Shared by the page
// (compareview.js) and by the tests (node --test tests/compare.test.js).
// A flat here is {code, g, l, r, full}: g = the group of store.js, l = its merged listing (the full one once
// fetched), r = its score result, full = the full listing is there. Unknown values read "non précisé", never a guess.
import { isNum, fmt0, fmt1, euro, pct, range, parseDate, ago, dayFmt, dateFmt, sourceName } from './util.js';
import { DEFAULTS, criteriaOf, destsOf, costOf, rentCCOf, surfaceOf, outdoorOf, layoutChecks, parisOption, bandWords } from './scoring.js';
import { incompleteFlat, approxPosition } from './filters.js';
import { destFact, destTitle, modeWords } from './dests.js';
import * as deal from './deal.js';
import * as custom from './custom.js';

export const MAX = 4;
export const UNKNOWN = 'non précisé';
export const LETTERS = ['A', 'B', 'C', 'D'];

// ---------------------------------------------------------------------------------------------- selection
const CODE = /^[A-Za-z0-9_-]{2,24}$/;
// A stored or received list of short codes, cleaned: strings that look like codes, no repeat, MAX at most.
export function selClean(raw, max = MAX) {
  const out = [];
  for (const c of Array.isArray(raw) ? raw : []) if (typeof c === 'string' && CODE.test(c) && !out.includes(c) && out.length < max) out.push(c);
  return out;
}
// {sel, added, full}: a 5th flat is not added (full: true), the caller then offers to replace one.
export function selAdd(sel, code, max = MAX) {
  if (sel.includes(code)) return { sel, added: false, full: false };
  if (sel.length >= max) return { sel, added: false, full: true };
  return { sel: [...sel, code], added: true, full: false };
}
export const selRemove = (sel, code) => sel.filter(c => c !== code);
// The flat `out` gives its place to `code` (same column).
export const selReplace = (sel, out, code) => (sel.includes(code) || !sel.includes(out) ? sel : sel.map(c => (c === out ? code : c)));
// Column `from` moved to the place `to` (both 0-based); out of range: unchanged.
export function selMove(sel, from, to) {
  if (from === to || from < 0 || to < 0 || from >= sel.length || to >= sel.length) return sel;
  const out = sel.slice(), [c] = out.splice(from, 1);
  out.splice(to, 0, c);
  return out;
}

// ---------------------------------------------------------------------------------------------- address
// "#comparer=k3f9zq,8c3b73": the short codes of the flats, in column order. "#comparer" alone: my own selection.
export const encodeCompare = codes => (codes && codes.length ? `#comparer=${codes.join(',')}` : '#comparer');
// null when the hash is not a comparison; else {codes} (cleaned; empty for "#comparer" alone).
export function decodeCompare(hash) {
  let s = String(hash || '').replace(/^#/, '');
  try { s = decodeURIComponent(s); } catch { /* kept as it is */ }
  if (s !== 'comparer' && !s.startsWith('comparer=')) return null;
  return { codes: selClean(s.slice('comparer='.length).split(',').map(c => c.trim())) };
}

// ---------------------------------------------------------------------------------------------- cells
// A cell: {t: text, v: comparable number or null, unknown, note, lines: [], flags: [], eq: what "same everywhere"
// compares (default: the text)...}. v is rounded like the text, so two flats that read the same tie.
const unk = (note = null) => ({ t: UNKNOWN, v: null, unknown: true, note });
const wait = () => ({ t: '…', v: null, unknown: true, loading: true, note: null });
const cell = (t, v = null, more = {}) => ({ t, v, unknown: false, note: null, ...more });
const tri = v => (v === true || v === 'yes' ? true : v === false || v === 'no' ? false : null);
const yesNo = (v, more = {}) => { const b = tri(v); return b === null ? unk(more.note || null) : cell(b ? 'oui' : 'non', b ? 1 : 0, more); };
const minutes = (v, word = '', more = {}) => (isNum(v) ? cell(`${Math.round(v)} min${word ? ' ' + word : ''}`, Math.round(v), more) : unk(more.note || null));
const cap = s => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
const splitOk = l => isNum(l.rent_hc) && isNum(l.charges) && isNum(l.rent) && Math.abs(l.rent_hc + l.charges - l.rent) <= 2;
const floorName = n => (n === 0 ? 'rez-de-chaussée' : n === 1 ? '1er étage' : `${n}e étage`);
const signed = (v, unit) => `${v > 0 ? '+' : '−'}${fmt1(Math.abs(v))}${unit}`;
const METHOD = { annonce: "montant de l'annonce", dpe_valeur: 'consommation chiffrée du DPE', dpe_classe: 'classe du DPE et surface', periode: 'période de construction et surface' };
const AI_WORDS = { parquet: 'parquet', tiles: 'carrelage', lino: 'lino', carpet: 'moquette', mixed: 'sols mixtes', sizeable: 'spacieux', average: 'moyen', small: 'petit',
  open: 'ouverte', semi_open: 'semi-ouverte', closed: 'fermée' };
const PARKING = { yes: ['oui', 3], optional: ['en option ou en supplément', 2], nearby: ['dans la rue seulement', 1], no: ['non', 0] };
const DPE = 'ABCDEFG';
const PUB_STATUS = { active: 'en ligne', missing: 'introuvable au dernier passage', removed: 'retirée' };
// The main transit destination in words: its label in the household; for the seed's destination without one, the
// one hub the settings weigh, else "Paris".
export function destName(settings) {
  const t = destsOf(settings).find(d => d.mode === 'transit' && d.primary);
  if (t && t.label) return t.label;
  const ws = Object.entries((settings.paris && settings.paris.hubs) || {}).filter(e => e[1] > 0);
  return ws.length === 1 ? ws[0][0] : 'Paris';
}
const WORD = { walk: 'à pied', bike: 'à vélo' };
// "11 min à pied, RER A Gare Ouest, puis Métro 14 à Saint-Lazare": the best door-to-door route, in words.
export function routeText(o, mode) {
  if (!o || !o.line) return null;
  return `${isNum(o.access) ? `${Math.round(o.access)} min ` : ''}${WORD[o.access_mode] || WORD[mode] || ''}, ${o.line} ${o.station || 'gare ?'}`
    + (o.transfer ? `, puis ${o.transfer.line || 'correspondance'} à ${o.transfer.via || 'la correspondance'}` : ', direct');
}
// Nearest station for an access mode: among the stations in reach (full listing), else the one of the route.
function stationCell(f, env, mode) {
  const P = f.l.paris;
  if (!P || !P.complete) return unk('hors des gares recensées');
  const near = (P.stations || []).filter(s => s[mode] && isNum(s[mode].mid)).sort((a, b) => a[mode].mid - b[mode].mid)[0];
  if (near) return cell(`${Math.round(near[mode].mid)} min`, Math.round(near[mode].mid), { note: [near.line, near.station].filter(Boolean).join(' ') || null });
  const o = parisOption(f.l, env.settings, mode);
  if (o && isNum(o.access)) return cell(`${Math.round(o.access)} min`, Math.round(o.access), { note: [o.line, o.station].filter(Boolean).join(' ') || null });
  if (!f.full) return wait();
  return cell('aucune gare à portée', null, { eq: 'none' });
}
const sub100 = s => Math.round((s.sub ?? 0) * 100);

// ---------------------------------------------------------------------------------------------- rows
export const GROUPS = [['cout', 'Coût'], ['trajets', 'Trajets'], ['logement', 'Logement'], ['agencement', 'Agencement'], ['confort', 'Confort & énergie'],
  ['quartier', 'Quartier'], ['annonce', 'Annonce'], ['score', 'Détail du score']];
// dir: 'low' = the smaller the better, 'high' = the larger the better, null = no direction (never a best or a worst).
// full: the value only comes with the full listing (fetched when the comparison opens): "…" until then.
const R = (id, group, label, dir, get, more = {}) => ({ id, group, label, dir, get, ...more });
// The seed's transit destination with the stations model (l.paris): its own rows (stations in reach).
const legacyTransit = s => destsOf(s || DEFAULTS).some(d => d.id === 'paris' && d.mode === 'transit');
// One row per destination of the formula (the household's, in its order), built for the formula of the comparison.
const DEST_ROWS = { dynamic: env => destsOf(env.settings).map(d => destRow(d)) };
function destRow(d) {
  const title = destTitle(d), mode = modeWords(d.mode) && !/voiture|transports|vélo/i.test(title) ? ` ${modeWords(d.mode)}` : '';
  const label = d.mode === 'transit' ? `${title}, porte à porte` : d.mode === 'drive' ? `${title}${mode}, en heure de pointe` : `${title}${mode}`;
  return R(d.id, 'trajets', label + (d.role === 'info' ? ' (pour information)' : ''), 'low', (f, env) => {
    const x = destFact(f.l, d, env.settings);
    // said as such, never "non précisé": the time will come (null) or is being recomputed (stale, §6.3)
    if (x.state === 'missing') return { ...unk('le serveur calcule les trajets des nouvelles destinations'), t: 'pas encore calculé' };
    if (x.state === 'stale') return { ...unk(x.note), t: 'recalcul en cours' };
    if (x.legacy) return legacyParis(f, env, d);
    if (x.state !== 'ok') return unk(x.text !== 'inconnu' ? x.text : null);
    const m = Math.round(x.minutes);
    return cell(x.text, m, { strong: true, flags: x.estimate ? ['estimé'] : [], note: [d.mode === 'transit' ? x.note : null, approxPosition(f.l) ? 'depuis le centre de la commune' : null].filter(Boolean).join(' ; ') || null,
      eq: `${m}|${x.note || ''}` });
  });
}
// The seed's transit destination from the older data: door-to-door journey, else the stations model.
function legacyParis(f, env, d) {
  const p = f.r.subs[d.id];
  if (!f.l.paris || !f.l.paris.complete || !p) return unk('hors des gares recensées');
  if (!p.best) return cell('aucune gare à portée', null, { note: 'ni à pied, ni à vélo' });
  const m = Math.round(p.best.minutes);
  return cell(`${approxPosition(f.l) ? 'environ ' : ''}${m} min`, m, { strong: true, route: p.best.option && p.best.option.line ? { ...p.best.option, mode: p.best.mode } : null,
    note: routeText(p.best.option, p.best.mode) || WORD[p.best.mode], eq: `${m}|${routeText(p.best.option, p.best.mode)}` });
}
// One row per line of the formula: its note as a bar on the same scale in every column.
const CRIT_ROWS = { dynamic: env => criteriaOf(env.settings).map(([key, label]) => R(`c_${key}`, 'score', label, 'high', f => {
  const line = f.r.lines.find(x => x.key === key);
  if (!line) return unk();
  return { t: pct(line.sub), v: Math.round(line.sub * 100), unknown: false, neutral: line.unknown, bar: line.sub, crit: key, points: `${fmt1(line.contribution)} pt`,
    note: line.unknown ? `${UNKNOWN} : note neutre` : line.raw, eq: `${Math.round(line.sub * 100)}|${line.unknown ? '?' : line.raw}` };
}, { crit: key })) };
// "12 points de plus que pour Bruno" under the other profile's score (information: the two are never combined)
const gapText = (d, env) => (d === 0 ? `comme pour ${env.myName || 'vous'}` : `${Math.abs(d)} point${Math.abs(d) > 1 ? 's' : ''} de ${d > 0 ? 'plus' : 'moins'} que pour ${env.myName || 'vous'}`);
export const ROWS = [
  // ---- Coût
  R('cost', 'cout', 'Coût total par mois', 'low', (f, env) => {
    const c = costOf(f.l, env.settings), est = rentCCOf(f.l).estimated;
    if (c.total == null) return unk('loyer inconnu');
    return cell((est ? '≈ ' : '') + euro(c.total), Math.round(c.total), { strong: true, flags: [est ? 'charges estimées' : null, c.energy != null ? 'énergie estimée' : null].filter(Boolean),
      note: c.complete ? 'loyer, charges et énergie' : c.energy == null ? (est ? 'énergie inconnue' : c.basis === 'hc' ? 'charges et énergie inconnues' : 'énergie inconnue : loyer seul') : est ? null : c.basis === 'hc' ? 'charges inconnues' : null });
  }),
  R('rent_cc', 'cout', 'Loyer charges comprises', 'low', f => {
    const r = rentCCOf(f.l);
    if (r.value == null) return unk(isNum(f.l.rent_hc) ? 'seul le loyer hors charges est annoncé' : null);
    return cell((r.estimated ? '≈ ' : '') + euro(r.value), Math.round(r.value), { flags: r.estimated ? ['estimé'] : [] });
  }),
  R('rent_hc', 'cout', 'Loyer hors charges', 'low', f => (isNum(f.l.rent_hc) ? cell(euro(f.l.rent_hc), Math.round(f.l.rent_hc)) : unk())),
  R('charges', 'cout', 'Charges', 'low', f => {
    const l = f.l, e = l.charges_estimate;
    if (isNum(l.charges) && (splitOk(l) || !isNum(l.rent_hc))) return cell(euro(l.charges), Math.round(l.charges));
    if (isNum(l.charges)) return cell(euro(l.charges), Math.round(l.charges), { note: 'ne tombe pas juste avec les deux loyers annoncés' });
    if (e && isNum(e.charges)) return cell(`≈ ${euro(e.charges)}`, Math.round(e.charges), { flags: ['estimé'],
      note: `${{ commune: 'médiane de la commune', source: 'médiane des annonces du même site', all: 'médiane de toutes les annonces' }[e.basis] || 'médiane des annonces comparables'}${isNum(e.n) ? `, ${fmt0(e.n)} annonce${e.n > 1 ? 's' : ''}` : ''}` });
    return unk();
  }),
  R('energy', 'cout', 'Énergie par mois', 'low', f => {
    const l = f.l, d = l.energy_cost_detail;
    if (!isNum(l.energy_cost_month)) return unk();
    return cell(euro(l.energy_cost_month), Math.round(l.energy_cost_month), { flags: ['estimé'],
      note: d ? [d.method && METHOD[d.method] ? `d'après ${METHOD[d.method]}` : null, isNum(d.annual_low) && isNum(d.annual_high) ? `${euro(d.annual_low)} à ${euro(d.annual_high)} par an` : null,
        d.heating_in_charges === true ? 'chauffage déjà dans les charges' : null].filter(Boolean).join(' ; ') || null : null });
  }),
  R('ppm', 'cout', 'Loyer au m² utile', 'low', f => {
    const r = rentCCOf(f.l), s = surfaceOf(f.l);
    if (r.value == null || !(s.used > 0)) return unk();
    const v = Math.round(r.value / s.used * 10) / 10;
    return cell(`${r.estimated ? '≈ ' : ''}${fmt1(v)} €/m²`, v, { flags: r.estimated ? ['estimé'] : [], note: s.eff == null ? 'sur la surface annoncée' : null });
  }),
  R('capped', 'cout', 'Loyer plafonné', null, f => cell(cap(f.r.subs.capped.raw))),
  // ---- Trajets
  DEST_ROWS,
  R('st_walk', 'trajets', 'Gare à pied', 'low', (f, env) => stationCell(f, env, 'walk'), { when: env => legacyTransit(env.settings) }),
  R('st_bike', 'trajets', 'Gare à vélo', 'low', (f, env) => stationCell(f, env, 'bike'), { when: env => legacyTransit(env.settings) }),
  // ---- Logement
  R('surface', 'logement', 'Surface annoncée', 'high', f => (isNum(f.l.surface) ? cell(`${fmt0(f.l.surface)} m²`, Math.round(f.l.surface)) : unk())),
  R('surface_eff', 'logement', 'Surface utile', 'high', f => {
    const s = surfaceOf(f.l), d = f.l.surface_eff_detail;
    if (s.eff == null) return unk();
    return cell(`${fmt0(s.eff)} m²`, Math.round(s.eff), { strong: true, lines: Array.isArray(d) ? d.map(i => `${isNum(i.m2_delta) ? signed(i.m2_delta, ' m²') + ' : ' : ''}${i.label}${i.assumed ? ' (supposé)' : ''}`) : [],
      note: s.stated != null && !s.differs ? 'comme la surface annoncée' : null });
  }),
  R('rooms', 'logement', 'Pièces', 'high', f => (isNum(f.l.rooms) ? cell(String(f.l.rooms), f.l.rooms) : unk())),
  R('bedrooms', 'logement', 'Chambres', 'high', f => (isNum(f.l.bedrooms) ? cell(String(f.l.bedrooms), f.l.bedrooms) : unk())),
  R('floor', 'logement', 'Étage et ascenseur', null, f => {
    const l = f.l, lift = tri(l.elevator), top = l.summer && l.summer.top_floor === true;
    const notes = [top ? 'dernier étage' : null, lift === true ? 'avec ascenseur' : lift === false ? 'sans ascenseur' : f.full ? 'ascenseur non précisé' : null].filter(Boolean).join(', ') || null;
    if (!isNum(l.floor)) return { ...unk(notes), eq: `?|${notes}` };
    const t = `${cap(floorName(l.floor))}${isNum(l.floors) ? ` sur ${l.floors}` : ''}`;
    return cell(t, l.floor, { note: notes, eq: `${t}|${notes}` });
  }),
  R('parking', 'logement', 'Parking', 'high', f => {
    const p = PARKING[f.l.parking];
    if (!p) return unk();
    return cell(p[0], p[1], { note: isNum(f.l.parking_rent) ? `${euro(f.l.parking_rent)} par mois en plus` : null });
  }),
  R('cellar', 'logement', 'Cave', 'high', f => yesNo(f.l.cellar)),
  R('outdoor', 'logement', 'Extérieur', 'high', f => {
    const od = outdoorOf(f.l);
    if (!od.known) return unk();
    if (!od.kind) return cell(od.loggia ? 'loggia seule' : 'aucun mentionné', 0, { note: od.loggia ? 'comptée dans la surface' : null });
    return cell(`${od.kind}${od.m2 != null ? ` de ${fmt0(od.m2)} m²` : ''}`, sub100(f.r.subs.outdoor), { flags: od.catSafe ? ['sûr pour les chats'] : [],
      note: [od.m2 == null ? 'surface non précisée' : null, od.ground ? 'en rez-de-chaussée' : null, od.private ? 'privatif' : null, od.enclosed && !od.catSafe ? 'clos' : null].filter(Boolean).join(', ') || null });
  }),
  R('furnished', 'logement', 'Meublé', 'high', f => {
    const b = tri(f.l.furnished), doubt = f.l.furnished_doubt ? 'le texte parle pourtant de meublé' : null;
    return b === null ? unk(doubt) : cell(b ? 'oui' : 'non', b ? 0 : 1, { note: b ? null : doubt });      // a location vide is what is looked for
  }),
  R('year', 'logement', 'Année de construction', null, f => (isNum(f.l.year_built) ? cell(String(f.l.year_built), f.l.year_built) : unk())),
  // ---- Agencement
  ...[['bedroom', 'Chambre pour deux'], ['office', 'Pièce pour un bureau'], ['wc', 'WC séparés']].map(([key, label]) =>
    R(`lay_${key}`, 'agencement', label, 'high', (f, env) => {
      const k = (f.r.subs.layout.checks || []).find(c => c.key === key);
      // the words beside the answer: from the full listing once it is here (the list does not carry every reason)
      const whole = f.full && f.l && f.l.layout ? layoutChecks(f.l, env.settings).find(c => c.key === key) : null, note = whole ? whole.note : k ? k.note : null;
      if (!k || k.state === null) return unk(note);
      return cell(k.state ? 'oui' : 'non', k.state ? 1 : 0, { note, check: k.state });
    })),
  // the living room by its area (the 4 m sofa is no longer looked at, 22/11/2026)
  R('lay_living', 'agencement', 'Surface du séjour', 'high', f => { const m = ((f.l && f.l.layout) || {}).living_m2; return isNum(m) ? cell(`${fmt0(m)} m²`, Math.round(m)) : unk(); }),
  R('kitchen', 'agencement', 'Cuisine', null, f => { const v = f.l.ai && AI_WORDS[f.l.ai.kitchen]; return v ? cell(v, null, { note: "lu par l'IA" }) : f.full ? unk() : wait(); }, { full: true }),
  R('living', 'agencement', 'Séjour', null, f => { const v = f.l.ai && AI_WORDS[f.l.ai.living_room]; return v ? cell(v, null, { note: "lu par l'IA" }) : f.full ? unk() : wait(); }, { full: true }),
  R('flooring', 'agencement', 'Sols', null, f => {
    const v = f.l.ai && AI_WORDS[f.l.ai.flooring], pq = f.l.aesthetic ? tri(f.l.aesthetic.parquet) : null;
    return v ? cell(v, null, { note: "lu par l'IA" }) : pq !== null ? cell(pq ? 'parquet' : 'pas de parquet') : f.full ? unk() : wait();
  }, { full: true }),
  // ---- Confort & énergie
  R('summer', 'confort', "Confort d'été", 'high', f => {
    const s = f.r.subs.summer;
    return s.unknown ? unk(s.raw) : cell(pct(s.sub), sub100(s), { note: s.raw });
  }),
  R('ac', 'confort', 'Climatisation', 'high', f => { const su = f.l.summer || {}; return su.ac === true ? cell(su.ac_kind === 'pac_reversible' ? 'oui, PAC réversible' : 'oui', 1) : yesNo(su.ac); }),
  R('through', 'confort', 'Traversant', 'high', f => yesNo((f.l.summer || {}).through)),
  R('shutters', 'confort', 'Volets', 'high', f => yesNo((f.l.summer || {}).shutters)),
  R('exposure', 'confort', 'Exposition', null, f => (f.l.exposure ? cell(String(f.l.exposure)) : f.full ? unk() : wait()), { full: true }),
  R('dpe', 'confort', 'DPE (énergie)', 'low', f => (f.l.dpe && DPE.includes(f.l.dpe) ? cell(f.l.dpe, DPE.indexOf(f.l.dpe) + 1, { letter: 'dpe' }) : unk())),
  R('ges', 'confort', 'GES (climat)', 'low', f => (f.l.ges && DPE.includes(f.l.ges) ? cell(f.l.ges, DPE.indexOf(f.l.ges) + 1, { letter: 'ges' }) : f.full ? unk() : wait()), { full: true }),
  R('heating', 'confort', 'Chauffage', null, f => {
    const d = f.l.energy_cost_detail;
    if (f.l.heating) return cell(String(f.l.heating));
    const t = d ? [d.heating_energy, d.heating_collective === true ? 'collectif' : d.heating_collective === false ? 'individuel' : null].filter(Boolean).join(', ') : '';
    return t ? cell(cap(t), null, { note: "d'après l'estimation d'énergie" }) : f.full ? unk() : wait();
  }, { full: true }),
  // ---- Quartier
  R('safety', 'quartier', 'Sécurité (chiffres de la commune)', 'high', f => {
    const s = f.r.subs.safety, sf = (f.l.area || {}).safety || {};
    if (s.unknown) return unk();
    const v = bandWords(sf.violence), p = bandWords(sf.property);
    return cell(cap(v ? `violences : ${v}` : p ? `atteintes aux biens : ${p}` : 'chiffres de la commune'), sub100(s), { note: [v && p ? `atteintes aux biens : ${p}` : null, sf.commune ? `commune de ${sf.commune}` : null].filter(Boolean).join(' ; ') || null });
  }),
  ...[['supermarket', 'Supermarché à pied'], ['pharmacy', 'Pharmacie à pied']].map(([key, label]) =>
    R(key, 'quartier', label, 'low', f => {
      const s = (f.l.area || {})[key];
      if (!s || !isNum(s.walk_min)) return unk();
      return minutes(Math.max(1, s.walk_min), '', { note: [s.kind === 'superette' ? 'supérette' : null, s.name || null, s.unverified ? 'à vérifier' : null].filter(Boolean).join(', ') || null });
    })),
  R('park', 'quartier', 'Parc le plus proche', 'low', f => {
    const p = ((f.l.area || {}).life || {}).park;
    return p && isNum(p.walk_min) ? minutes(Math.max(1, p.walk_min), 'à pied', { note: p.name || null }) : f.full ? unk() : wait();
  }, { full: true }),
  // ---- Annonce
  R('pubs', 'annonce', 'Sources et prix', null, f => {
    const ms = f.g.members, base = ms[0];
    const lines = ms.map(m => { const gap = m !== base && isNum(m.rent) && isNum(base.rent) ? Math.round(m.rent - base.rent) : null;
      return { text: `${sourceName(m.source)} : ${isNum(m.rent) ? euro(m.rent) : 'loyer ?'}${[ms.length > 1 && m === base ? 'prix affiché' : null, gap === null ? null : gap === 0 ? 'même prix' : `${gap > 0 ? '+' : '−'}${fmt0(Math.abs(gap))} €`,
        m.status !== 'active' ? PUB_STATUS[m.status] || null : null].filter(Boolean).map(x => `, ${x}`).join('')}`, url: m.url && /^https?:\/\//.test(m.url) ? m.url : null, source: sourceName(m.source) }; });
    return cell(ms.length > 1 ? `${ms.length} publications` : sourceName(base.source), null, { links: lines, eq: lines.map(x => x.text).join('|') });
  }),
  R('online', 'annonce', 'En ligne', 'high', f => {
    const g = f.g;
    if (g.status === 'removed') return cell(`retirée${g.removedAt ? ` le ${dayFmt(g.removedAt)}` : ''}`, 0);
    return g.status === 'missing' ? cell('introuvable au dernier passage', 1) : cell('oui', 2);
  }),
  R('seen', 'annonce', 'Suivie depuis', null, (f, env) => {
    const d = f.g.firstSeen, pub = parseDate(f.l.published_at);
    if (!d) return unk();
    return cell(ago(d, env.now), null, { note: [`première détection le ${dateFmt(d)}`, pub ? `mise en ligne le ${dateFmt(pub)}` : null].filter(Boolean).join(' ; ') });
  }),
  R('available', 'annonce', 'Disponible', null, f => { const d = parseDate(f.l.available_at); return d ? cell(`le ${dateFmt(d)}`) : f.full ? unk() : wait(); }, { full: true }),
  R('complete', 'annonce', 'Fiche', 'high', f => (incompleteFlat(f.g) ? cell('fiche incomplète', 0, { note: "la page de l'annonce n'a pas encore été relevée", warn: true }) : cell('complète', 1))),
  R('position', 'annonce', 'Position', 'high', f => {
    const l = f.l;
    if (approxPosition(l)) return cell('position approximative', 0, { note: 'seule la commune est connue : trajets calculés depuis son centre', warn: true });
    if (!isNum(l.lat) || !isNum(l.lon)) return unk();
    return isNum(l.loc_precision_m) && l.loc_precision_m > 0 ? cell(`floutée à ${fmt0(l.loc_precision_m)} m près`, 1) : cell('précise', 2);
  }),
  R('agency', 'annonce', 'Agence', null, f => (f.l.agency ? cell(String(f.l.agency)) : unk())),
  R('ai_summary', 'annonce', "Résumé de l'IA", null, f => (f.l.ai && f.l.ai.summary ? cell(String(f.l.ai.summary), null, { long: true }) : unk())),
  R('aesthetic', 'annonce', "Esthétique, avis de l'IA", 'high', f => {
    const a = f.l.aesthetic || {}, note = f.l.ai && f.l.ai.aesthetic_note ? String(f.l.ai.aesthetic_note) : null;
    if (isNum(a.score)) return cell(pct(a.score), Math.round(a.score * 100), { note, long: !!note });
    return note ? cell(note, null, { long: true }) : f.full ? unk() : wait();
  }, { full: true }),
  R('red_flags', 'annonce', "Points d'attention relevés par l'IA", 'low', f => {
    const ai = f.l.ai;
    if (!ai || !Array.isArray(ai.red_flags)) return f.full ? unk() : wait();
    const lines = ai.red_flags.map(r => `${r.flag}${r.evidence ? ` (${r.evidence})` : ''}`);
    return cell(lines.length ? `${lines.length} point${lines.length > 1 ? 's' : ''}` : 'aucun', lines.length, { lines, eq: lines.join('|') });
  }, { full: true }),
  // ---- Détail du score: one row per criterion, the sub-score as a bar on the same scale in every column
  // the two scores on two rows, each with its own profile's formula (env.myName / env.otherName), never a blend;
  // every row below details the active profile's score only
  R('score', 'score', env => (env && env.myName && env.otherName ? `Score de ${env.myName}, sur 100` : 'Score sur 100'), 'high', f => cell(String(Math.round(f.r.score)), Math.round(f.r.score), { strong: true, note: f.r.cut ? `exclue par les seuils : ${f.r.cuts.join(' ; ')}` : null, warn: f.r.cut })),
  R('score_other', 'score', env => `Score de ${env.otherName}, sur 100`, 'high', (f, env) => (!f.o ? unk()
    : f.o.cut ? cell('exclu par ses seuils', 0, { lines: f.o.cuts, warn: true, eq: `x|${f.o.cuts.join('|')}` })
      : cell(String(Math.round(f.o.score)), Math.round(f.o.score), { note: isNum(f.r.score) && !f.r.cut ? gapText(Math.round(f.o.score) - Math.round(f.r.score), env) : null })), { when: env => !!(env && env.otherName) }),
  CRIT_ROWS,
  R('likes', 'score', 'Goûts : bonus et malus', 'high', f => {
    const ls = f.r.likes || [], sum = ls.reduce((a, x) => a + x.points, 0);
    if (!ls.length) return cell('aucun', 0);
    return cell(`${signed(sum, '')} pt`, Math.round(sum * 10) / 10, { lines: ls.map(x => `${x.label} : ${signed(x.points, '')}`) });
  }),
  R('cuts', 'score', 'Seuils éliminatoires', 'high', f => (f.r.cut ? cell('exclue', 0, { lines: f.r.cuts, warn: true, eq: `x|${f.r.cuts.join('|')}` })
    : cell('passe', 1, { note: f.r.flags.length ? f.r.flags.join(', ') : null, eq: `ok|${f.r.flags.join('|')}` }))),
];

// ---------------------------------------------------------------------------------------------- best, worst, equal
// One mark per cell: 'best', 'worst' or null. Unknown (or neutral, or still loading) cells are never marked and
// never count. Nothing is marked when fewer than two values are known or when they are all the same; flats tied
// for the best all get it; the worst is only named when one flat alone holds it among three known values or more
// (with two, it is the other one; shared by several, red everywhere would say nothing).
export function markRow(cells, dir) {
  const out = cells.map(() => null);
  if (!dir) return out;
  const known = cells.map((c, i) => [c, i]).filter(([c]) => c && !c.unknown && !c.neutral && !c.loading && isNum(c.v));
  if (known.length < 2) return out;
  const vals = known.map(([c]) => c.v), lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo === hi) return out;
  const best = dir === 'low' ? lo : hi, worst = dir === 'low' ? hi : lo, lone = vals.filter(v => v === worst).length === 1;
  for (const [c, i] of known) out[i] = c.v === best ? 'best' : c.v === worst && lone && known.length >= 3 ? 'worst' : null;
  return out;
}
const eqKey = c => (c.loading ? null : c.eq ?? c.t);
// Every flat says the same thing (all unknown counts as the same): the row is muted, and hidden by "différences".
export function rowEqual(cells) {
  if (cells.length < 2 || cells.some(c => c.loading)) return false;
  return cells.every(c => eqKey(c) === eqKey(cells[0]));
}
// The table: [{id, label, rows: [{id, label, dir, cells, marks, equal, crit}], total, differing}], one entry per
// group that has rows. onlyDiff: the rows that say the same thing in every column are left out.
// The rows for a formula: the destinations and the lines of the formula are those of the household.
// env.household (optional): a household that buys gets the cost rows of deal.compareRows in place of the rent ones;
// its custom criteria (custom.compareRows) get one row each at the end of their group. A household that rents without
// custom criterion: the rows above, unchanged.
const RENT_ONLY = new Set(['cost', 'rent_cc', 'rent_hc', 'charges', 'energy', 'ppm', 'capped']);
const groupId = label => { const k = String(label || '').toLowerCase(); const g = GROUPS.find(([id, lab]) => id === k || lab.toLowerCase() === k); return g ? g[0] : 'logement'; };
const dealRow = d => R(d.id, d.group || 'cout', d.label, d.dir, (f, env) => {
  const v = d.get(f.l, env.settings, env.household || null) || {};
  if (v.value == null) return d.dir ? unk(v.text || v.note || null) : cell(v.text || UNKNOWN, null);
  return cell(v.text, Math.round(v.value), { note: v.note || null, strong: d.id === 'cost' });
});
const customRow = d => R(d.key, groupId(d.group), d.label, 'high', f => {
  const v = d.value(f.l) || {};
  if (v.missing || v.unknown) return unk(v.text || null);
  return cell(v.text, isNum(v.note) ? Math.round(v.note * 100) : null, { note: v.evidence ? `« ${v.evidence} »` : null });
});
export const rowsFor = env => {
  const hh = (env && env.household) || null, buy = deal.compareRows(deal.kindOf(hh));
  let rows = ROWS;
  if (buy) { const at = ROWS.findIndex(r => r.id === 'cost'); rows = [...ROWS.slice(0, at), ...buy.map(dealRow), ...ROWS.slice(at).filter(r => r.dynamic || !RENT_ONLY.has(r.id))]; }
  const out = rows.flatMap(row => (row.dynamic ? row.dynamic(env) : [row]));
  for (const d of custom.compareRows(hh)) out.push(customRow(d));
  return out;
};
export function buildTable(flats, env, { onlyDiff = false } = {}) {
  const rows = rowsFor(env).filter(row => !row.when || row.when(env)).map(row => {
    const cells = flats.map(f => row.get(f, env));
    return { id: row.id, group: row.group, label: typeof row.label === 'function' ? row.label(env) : row.label, dir: row.dir, crit: row.crit || null, cells, marks: markRow(cells, row.dir), equal: rowEqual(cells) };
  });
  return GROUPS.map(([id, label]) => {
    const all = rows.filter(r => r.group === id), differing = all.filter(r => !r.equal).length;
    return { id, label, rows: onlyDiff ? all.filter(r => !r.equal) : all, total: all.length, differing };
  }).filter(g => g.rows.length);
}
export const onlyDifferences = groups => groups.map(g => ({ ...g, rows: g.rows.filter(r => !r.equal) })).filter(g => g.rows.length);

// ---------------------------------------------------------------------------------------------- summary
// For each flat, its 2-3 strongest advantages and 1-2 weaknesses RELATIVE TO THE OTHERS, by plain rules.
// A rule only speaks about known values; "seul avec / seul sans" needs the fact known for every flat.
// Strength = the weight of the criterion in the current formula x how large the gap is: what matters most comes first.
const others = (n, two = "l'autre", many = 'les autres') => (n === 2 ? two : many);
function numeric(flats, env, { key, value, dir, minGap, scale, pro, con }) {
  const out = [], vals = flats.map(value), known = vals.map((v, i) => [v, i]).filter(x => isNum(x[0]));
  if (known.length < 2) return out;
  const w = env.settings.weights[key] ?? 3, partial = known.length < flats.length ? ' (parmi les valeurs connues)' : '';
  const sorted = known.slice().sort((a, b) => (dir === 'low' ? a[0] - b[0] : b[0] - a[0]));
  const [bv, bi] = sorted[0], [wv, wi] = sorted[sorted.length - 1];
  const gapBest = Math.abs(sorted[1][0] - bv), gapWorst = Math.abs(wv - bv);
  const ctx = { n: known.length, tied: sorted.slice(1).every(x => x[0] === sorted[1][0]) };
  if (gapBest >= minGap && pro) out.push({ i: bi, kind: 'pro', text: pro(gapBest, bv, ctx) + partial, strength: w * Math.min(1, gapBest / scale) });
  if (gapWorst >= minGap && con && Math.abs(wv - sorted[sorted.length - 2][0]) > 0) out.push({ i: wi, kind: 'con', text: con(gapWorst, wv, ctx) + partial, strength: w * Math.min(1, gapWorst / scale) });
  return out;
}
function unique(flats, env, { key, weight, value, has, hasNot, only, onlyNot, proOnly = false }) {
  const vals = flats.map(value), n = flats.length;
  if (vals.some(v => v !== true && v !== false)) return [];
  const yes = vals.filter(Boolean).length, w = weight ?? env.settings.weights[key] ?? 3, out = [];
  if (yes === 1) out.push({ i: vals.indexOf(true), kind: 'pro', text: n === 2 ? `${has}, pas l'autre` : only, strength: w });
  if (yes === n - 1 && !proOnly) out.push({ i: vals.indexOf(false), kind: 'con', text: n === 2 ? `${hasNot}, contrairement à l'autre` : onlyNot, strength: w });
  return out;
}
// The monthly cost a flat is compared on: the rent one, or the estimated one of a sale (deal.compareRows 'cost').
function costOfKind(f, env) {
  const buy = deal.compareRows(deal.kindOf(env.household || null));
  if (!buy) return costOf(f.l, env.settings).total;
  return buy.find(r => r.id === 'cost').get(f.l, env.settings, env.household || null).value;
}
const atLeast = c => (c.n > 2 && !c.tied ? 'au moins ' : '');
export function summarize(flats, env) {
  const n = flats.length, found = [];
  if (n >= 2) {
    const lay = (f, key) => { const k = (f.r.subs.layout.checks || []).find(c => c.key === key); return k ? k.state : null; };
    const od = f => outdoorOf(f.l);
    found.push(
      ...numeric(flats, env, { key: 'cost', dir: 'low', minGap: 20, scale: 300, value: f => { const c = costOfKind(f, env); return c == null ? null : Math.round(c); },
        pro: g => `le moins cher de ${fmt0(g)} €/mois`, con: g => `le plus cher : ${fmt0(g)} €/mois de plus que le moins cher` }),
      ...destsOf(env.settings).filter(d => d.role === 'score').flatMap(d => {
        const lab = d.label ? ` (${d.label})` : '', name = d.label || destName(env.settings);
        const mins = f => { const x = destFact(f.l, d, env.settings); if (x.legacy) return f.l.paris && f.l.paris.complete && f.r.subs[d.id] && f.r.subs[d.id].best ? Math.round(f.r.subs[d.id].best.minutes) : null; return x.state === 'ok' ? Math.round(x.minutes) : null; };
        if (d.mode === 'transit') return numeric(flats, env, { key: d.id, dir: 'low', minGap: 3, scale: 25, value: mins,
          pro: (g, v, c) => `${name} en ${v} min, ${atLeast(c)}${g} min de moins que ${others(c.n)}`, con: (g, v, c) => `le plus loin de ${name} : ${g} min de plus que ${others(c.n, "l'autre", 'le plus rapide')}` });
        const how = d.mode === 'bike' ? 'vélo' : 'voiture';
        return numeric(flats, env, { key: d.id, dir: 'low', minGap: 3, scale: 20, value: mins,
          pro: (g, v, c) => `${atLeast(c)}${g} min de ${how} de moins que ${others(c.n)}${lab}`, con: (g, v, c) => `trajet en ${how} le plus long${lab} : ${g} min de plus que ${others(c.n, "l'autre", 'le plus court')}` });
      }),
      ...numeric(flats, env, { key: 'surface', dir: 'high', minGap: 2, scale: 15, value: f => { const s = surfaceOf(f.l).used; return s == null ? null : Math.round(s); },
        pro: (g, v, c) => `le plus grand : ${atLeast(c)}${g} m² utiles de plus`, con: g => `le plus petit : ${g} m² utiles de moins que le plus grand` }),
      ...numeric(flats, env, { key: 'summer', dir: 'low', minGap: 1, scale: 3, value: f => (f.l.dpe && DPE.includes(f.l.dpe) ? DPE.indexOf(f.l.dpe) + 1 : null),
        pro: (g, v) => `meilleur DPE (${DPE[v - 1]})`, con: (g, v) => `moins bon DPE (${DPE[v - 1]})` }),
      ...numeric(flats, env, { key: 'supermarket', dir: 'low', minGap: 4, scale: 12, value: f => { const s = (f.l.area || {}).supermarket; return s && isNum(s.walk_min) && s.kind !== 'superette' ? Math.round(s.walk_min) : null; },
        pro: (g, v) => `supermarché le plus proche (${v} min à pied)`, con: (g, v) => `supermarché le plus loin (${v} min à pied)` }),
      ...numeric(flats, env, { key: 'safety', dir: 'high', minGap: 15, scale: 60, value: f => (f.r.subs.safety.unknown ? null : sub100(f.r.subs.safety)),
        pro: () => 'commune la plus calme', con: () => 'commune la plus exposée' }),
      ...unique(flats, env, { key: 'parking', value: f => (f.l.parking === 'yes' ? true : f.l.parking === 'no' ? false : null), has: 'un parking', hasNot: 'pas de parking', only: 'seul avec parking', onlyNot: 'seul sans parking' }),
      ...unique(flats, env, { key: 'outdoor', value: f => (od(f).known ? !!od(f).kind : null), has: 'un extérieur', hasNot: "pas d'extérieur", only: 'seul avec un extérieur', onlyNot: 'seul sans extérieur' }),
      ...unique(flats, env, { key: 'outdoor', value: f => (od(f).known ? od(f).catSafe : null), has: 'un extérieur sûr pour les chats', only: 'seul extérieur sûr pour les chats', proOnly: true }),
      ...numeric(flats, env, { key: 'layout', dir: 'high', minGap: 4, scale: 12, value: f => { const m = ((f.l && f.l.layout) || {}).living_m2; return isNum(m) ? Math.round(m) : null; },
        pro: (g, v, c) => `le plus grand séjour (${v} m²), ${atLeast(c)}${g} m² de plus que ${others(c.n)}`, con: (g, v) => `le plus petit séjour (${v} m²)` }),
      ...unique(flats, env, { key: 'layout', weight: (env.settings.weights.layout ?? 3) * 0.7, value: f => lay(f, 'office'), has: 'une pièce pour un bureau', hasNot: 'pas de pièce pour un bureau',
        only: 'seul avec une pièce pour un bureau', onlyNot: 'seul sans pièce pour un bureau' }),
      ...unique(flats, env, { key: 'layout', weight: (env.settings.weights.layout ?? 3) * 0.5, value: f => lay(f, 'wc'), has: 'des WC séparés', hasNot: 'pas de WC séparés', only: 'seul avec WC séparés', onlyNot: 'seul sans WC séparés' }),
      ...unique(flats, env, { key: 'cellar', weight: 2, value: f => (typeof f.l.cellar === 'boolean' ? f.l.cellar : null), has: 'une cave', hasNot: 'pas de cave', only: 'seul avec cave', onlyNot: 'seul sans cave' }),
      ...unique(flats, env, { key: 'summer', value: f => ((f.l.summer || {}).ac === true ? true : (f.l.summer || {}).ac === false ? false : null), has: 'la climatisation', only: 'seul avec climatisation', proOnly: true }),
    );
    flats.forEach((f, i) => {
      if (f.r.cut) found.push({ i, kind: 'con', text: `exclu par ${env.myName ? `les seuils de ${env.myName}` : 'vos seuils'} : ${f.r.cuts.join(' ; ')}`, strength: 1000 });
      if (f.g.status === 'removed') found.push({ i, kind: 'con', text: "l'annonce a été retirée", strength: 2000 });
    });
  }
  return flats.map((f, i) => {
    const mine = kind => found.filter(x => x.i === i && x.kind === kind).sort((a, b) => b.strength - a.strength).map(x => x.text);
    return { code: f.code, pros: mine('pro').slice(0, 3), cons: mine('con').slice(0, 2) };
  });
}
