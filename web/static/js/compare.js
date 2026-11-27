// Comparison of 2 to 4 flats, the PURE part (no DOM, no network, no storage): the selection and its limit, the
// address of a comparison, the rows of the table (one cell per flat), which cell of a row is the best or the worst,
// which rows say the same thing everywhere, and the plain-rule summary in French. Shared by the page
// (compareview.js) and by the tests (node --test tests/compare.test.js).
// A flat here is {code, g, l, r, full}: g = the group of store.js, l = its merged listing (the full one once
// fetched), r = its score result, full = the full listing is there. Unknown values read "non précisé", never a guess.
import { isNum, fmt0, fmt1, euro, pct, range, parseDate, ago, dayFmt, dateFmt, sourceName } from './util.js';
import { DEFAULTS, criteriaOf, destsOf, costOf, rentCCOf, surfaceOf, outdoorOf, parisOption, bandWords } from './scoring.js';
import { incompleteFlat, approxPosition } from './filters.js';
import { destFact, destTitle, modeWords } from './dests.js';
import { hubShort } from './journey.js';
import * as deal from './deal.js';
import * as custom from './custom.js';
import { t } from './i18n.js';

export const MAX = 4;
export const UNKNOWN = t('compare.unknown');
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
const cell = (text, v = null, more = {}) => ({ t: text, v, unknown: false, note: null, ...more });
const tri = v => (v === true || v === 'yes' ? true : v === false || v === 'no' ? false : null);
const yesNo = (v, more = {}) => { const b = tri(v); return b === null ? unk(more.note || null) : cell(b ? t('compare.yes') : t('compare.no'), b ? 1 : 0, more); };
const minutes = (v, word = '', more = {}) => (isNum(v) ? cell(`${Math.round(v)} min${word ? ' ' + word : ''}`, Math.round(v), more) : unk(more.note || null));
const cap = s => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
const splitOk = l => isNum(l.rent_hc) && isNum(l.charges) && isNum(l.rent) && Math.abs(l.rent_hc + l.charges - l.rent) <= 2;
const floorName = n => (n === 0 ? t('compare.floor.ground') : n === 1 ? t('compare.floor.first') : t('compare.floor.n', { n: String(n) }));
const signed = (v, unit) => `${v > 0 ? '+' : '−'}${fmt1(Math.abs(v))}${unit}`;
const METHOD = { annonce: 'compare.method.annonce', dpe_valeur: 'compare.method.dpeValue', dpe_classe: 'compare.method.dpeClass', periode: 'compare.method.period' };
const AI_WORDS = { open: 'compare.kitchen.open', semi_open: 'compare.kitchen.semiOpen', closed: 'compare.kitchen.closed' };
const PARKING = { yes: ['compare.parking.yes', 3], optional: ['compare.parking.optional', 2], nearby: ['compare.parking.nearby', 1], no: ['compare.parking.no', 0] };
const DPE = 'ABCDEFG';
const PUB_STATUS = { active: 'compare.pub.active', missing: 'compare.pub.missing', removed: 'compare.pub.removed' };
// The main transit destination in words: its label in the household; for the seed's destination without one, the
// short name of the one region hub the settings weigh, else "la destination".
export function destName(settings) {
  const tr = destsOf(settings).find(d => d.mode === 'transit' && d.primary);
  if (tr && tr.label) return tr.label;
  const ws = Object.entries((settings.paris && settings.paris.hubs) || {}).filter(e => e[1] > 0);
  return ws.length === 1 ? hubShort(ws[0][0]) : t('compare.theDest');
}
const WORD = { walk: 'compare.onFoot', bike: 'compare.byBike' };
const word = m => (WORD[m] ? t(WORD[m]) : '');
// "11 min à pied, RER A Gare Ouest, puis Métro 14 à Exemple-Nord": the best door-to-door route, in words.
export function routeText(o, mode) {
  if (!o || !o.line) return null;
  return `${isNum(o.access) ? `${Math.round(o.access)} min ` : ''}${word(o.access_mode) || word(mode)}, ${o.line} ${o.station || t('compare.route.station')}`
    + (o.transfer ? t('compare.route.then', { line: o.transfer.line || t('compare.route.change'), via: o.transfer.via || t('compare.route.theChange') }) : t('compare.route.direct'));
}
// Nearest station for an access mode: among the stations in reach (full listing), else the one of the route.
function stationCell(f, env, mode) {
  const P = f.l.paris;
  if (!P || !P.complete) return unk(t('compare.outsideStations'));
  const near = (P.stations || []).filter(s => s[mode] && isNum(s[mode].mid)).sort((a, b) => a[mode].mid - b[mode].mid)[0];
  if (near) return cell(`${Math.round(near[mode].mid)} min`, Math.round(near[mode].mid), { note: [near.line, near.station].filter(Boolean).join(' ') || null });
  const o = parisOption(f.l, env.settings, mode);
  if (o && isNum(o.access)) return cell(`${Math.round(o.access)} min`, Math.round(o.access), { note: [o.line, o.station].filter(Boolean).join(' ') || null });
  if (!f.full) return wait();
  return cell(t('compare.noStation'), null, { eq: 'none' });
}
const sub100 = s => Math.round((s.sub ?? 0) * 100);

// ---------------------------------------------------------------------------------------------- rows
export const GROUPS = ['cout', 'trajets', 'logement', 'agencement', 'confort', 'quartier', 'annonce', 'score'].map(id => [id, t(`compare.group.${id}`)]);
// The French names of the groups: a household's custom criterion names its group with them (custom.js)
// i18n-ok-start: group names written by the household in French
const GROUP_FR = { cout: 'Coût', trajets: 'Trajets', logement: 'Logement', agencement: 'Agencement', confort: 'Confort & énergie', quartier: 'Quartier', annonce: 'Annonce', score: 'Détail du score' };
// i18n-ok-end
// dir: 'low' = the smaller the better, 'high' = the larger the better, null = no direction (never a best or a worst).
// full: the value only comes with the full listing (fetched when the comparison opens): "…" until then.
const R = (id, group, label, dir, get, more = {}) => ({ id, group, label, dir, get, ...more });
// The seed's transit destination with the stations model (l.paris): its own rows (stations in reach).
const legacyTransit = s => destsOf(s || DEFAULTS).some(d => d.id === 'paris' && d.mode === 'transit');
// One row per destination of the formula (the household's, in its order), built for the formula of the comparison.
const DEST_ROWS = { dynamic: env => destsOf(env.settings).map(d => destRow(d)) };
function destRow(d) {
  const title = destTitle(d), mode = modeWords(d.mode) && !/voiture|transports|vélo|\bcar\b|transport|\bbike\b/i.test(title) ? ` ${modeWords(d.mode)}` : '';
  const label = d.mode === 'transit' ? t('compare.dest.transit', { title }) : d.mode === 'drive' ? t('compare.dest.drive', { title, mode }) : `${title}${mode}`;
  return R(d.id, 'trajets', label + (d.role === 'info' ? t('compare.dest.info') : ''), 'low', (f, env) => {
    const x = destFact(f.l, d, env.settings);
    // said as such, never "non précisé": the time will come (null) or is being recomputed (stale, docs/ARCHITECTURE.md §6.2)
    if (x.state === 'missing') return { ...unk(t('compare.dest.missingNote')), t: t('compare.dest.missing') };
    if (x.state === 'stale') return { ...unk(x.note), t: t('compare.dest.stale') };
    if (x.legacy) return legacyParis(f, env, d);
    if (x.state !== 'ok') return unk(x.text !== 'inconnu' && x.text !== 'unknown' ? x.text : null);      // dests.js says "unknown" in either language
    const m = Math.round(x.minutes);
    return cell(x.text, m, { strong: true, flags: x.estimate ? [t('compare.estimated')] : [], note: [d.mode === 'transit' ? x.note : null, approxPosition(f.l) ? t('compare.fromCentre') : null].filter(Boolean).join(t('compare.sep')) || null,
      eq: `${m}|${x.note || ''}` });
  });
}
// The seed's transit destination from the older data: door-to-door journey, else the stations model.
function legacyParis(f, env, d) {
  const p = f.r.subs[d.id];
  if (!f.l.paris || !f.l.paris.complete || !p) return unk(t('compare.outsideStations'));
  if (p.unknown) return unk(null);                        // no journey computed and no hub of the region weighed
  if (!p.best) return cell(t('compare.noStation'), null, { note: t('compare.noStationNote') });
  const m = Math.round(p.best.minutes);
  return cell(approxPosition(f.l) ? t('compare.aboutMin', { m: String(m) }) : `${m} min`, m, { strong: true, route: p.best.option && p.best.option.line ? { ...p.best.option, mode: p.best.mode } : null,
    note: routeText(p.best.option, p.best.mode) || word(p.best.mode), eq: `${m}|${routeText(p.best.option, p.best.mode)}` });
}
// One row per line of the formula: its note as a bar on the same scale in every column.
const CRIT_ROWS = { dynamic: env => criteriaOf(env.settings).map(([key, label]) => R(`c_${key}`, 'score', label, 'high', f => {
  const line = f.r.lines.find(x => x.key === key);
  if (!line) return unk();
  return { t: pct(line.sub), v: Math.round(line.sub * 100), unknown: false, neutral: line.unknown, bar: line.sub, crit: key, points: t('compare.pt', { v: fmt1(line.contribution) }),
    note: line.unknown ? t('compare.neutral', { unknown: UNKNOWN }) : line.raw, eq: `${Math.round(line.sub * 100)}|${line.unknown ? '?' : line.raw}` };
}, { crit: key })) };
// "12 points de plus que pour Bruno" under the other profile's score (information: the two are never combined)
const gapText = (d, env) => { const who = env.myName || t('compare.gap.you'); return d === 0 ? t('compare.gap.same', { who }) : t(d > 0 ? 'compare.gap.more' : 'compare.gap.less', { n: Math.abs(d), who }); };
export const ROWS = [
  // ---- Coût
  R('cost', 'cout', t('compare.row.cost'), 'low', (f, env) => {
    const c = costOf(f.l, env.settings), est = rentCCOf(f.l).estimated;
    if (c.total == null) return unk(t('compare.cost.rentUnknown'));
    return cell((est ? '≈ ' : '') + euro(c.total), Math.round(c.total), { strong: true, flags: [est ? t('compare.cost.chargesEst') : null, c.energy != null ? t('compare.cost.energyEst') : null].filter(Boolean),
      note: c.complete ? t('compare.cost.complete') : c.energy == null ? (est ? t('compare.cost.energyUnknown') : c.basis === 'hc' ? t('compare.cost.bothUnknown') : t('compare.cost.rentOnly')) : est ? null : c.basis === 'hc' ? t('compare.cost.chargesUnknown') : null });
  }),
  R('rent_cc', 'cout', t('compare.row.rentCC'), 'low', f => {
    const r = rentCCOf(f.l);
    if (r.value == null) return unk(isNum(f.l.rent_hc) ? t('compare.rentHCOnly') : null);
    return cell((r.estimated ? '≈ ' : '') + euro(r.value), Math.round(r.value), { flags: r.estimated ? [t('compare.estimated')] : [] });
  }),
  R('rent_hc', 'cout', t('compare.row.rentHC'), 'low', f => (isNum(f.l.rent_hc) ? cell(euro(f.l.rent_hc), Math.round(f.l.rent_hc)) : unk())),
  R('charges', 'cout', t('compare.row.charges'), 'low', f => {
    const l = f.l, e = l.charges_estimate;
    if (isNum(l.charges) && (splitOk(l) || !isNum(l.rent_hc))) return cell(euro(l.charges), Math.round(l.charges));
    if (isNum(l.charges)) return cell(euro(l.charges), Math.round(l.charges), { note: t('compare.charges.mismatch') });
    if (e && isNum(e.charges)) return cell(`≈ ${euro(e.charges)}`, Math.round(e.charges), { flags: [t('compare.estimated')],
      note: `${t(['commune', 'source', 'all'].includes(e.basis) ? `compare.charges.basis.${e.basis}` : 'compare.charges.basis.other')}${isNum(e.n) ? t('compare.charges.n', { n: e.n, count: fmt0(e.n) }) : ''}` });
    return unk();
  }),
  R('energy', 'cout', t('compare.row.energy'), 'low', f => {
    const l = f.l, d = l.energy_cost_detail;
    if (!isNum(l.energy_cost_month)) return unk();
    return cell(euro(l.energy_cost_month), Math.round(l.energy_cost_month), { flags: [t('compare.estimated')],
      note: d ? [d.method && METHOD[d.method] ? t('compare.energy.from', { how: t(METHOD[d.method]) }) : null, isNum(d.annual_low) && isNum(d.annual_high) ? t('compare.energy.year', { lo: euro(d.annual_low), hi: euro(d.annual_high) }) : null,
        d.heating_in_charges === true ? t('compare.energy.inCharges') : null].filter(Boolean).join(t('compare.sep')) || null : null });
  }),
  R('ppm', 'cout', t('compare.row.ppm'), 'low', f => {
    const r = rentCCOf(f.l), s = surfaceOf(f.l);
    if (r.value == null || !(s.used > 0)) return unk();
    const v = Math.round(r.value / s.used * 10) / 10;
    return cell(`${r.estimated ? '≈ ' : ''}${t('compare.ppmValue', { v: fmt1(v) })}`, v, { flags: r.estimated ? [t('compare.estimated')] : [], note: t('compare.ppmNote') });
  }),
  R('capped', 'cout', t('compare.row.capped'), null, f => cell(cap(f.r.subs.capped.raw))),
  // ---- Trajets
  DEST_ROWS,
  R('st_walk', 'trajets', t('compare.row.stWalk'), 'low', (f, env) => stationCell(f, env, 'walk'), { when: env => legacyTransit(env.settings) }),
  R('st_bike', 'trajets', t('compare.row.stBike'), 'low', (f, env) => stationCell(f, env, 'bike'), { when: env => legacyTransit(env.settings) }),
  // ---- Logement
  R('surface', 'logement', t('compare.row.surface'), 'high', f => (isNum(f.l.surface) ? cell(`${fmt0(f.l.surface)} m²`, Math.round(f.l.surface)) : unk())),
  R('rooms', 'logement', t('compare.row.rooms'), 'high', f => (isNum(f.l.rooms) ? cell(String(f.l.rooms), f.l.rooms) : unk())),
  R('bedrooms', 'logement', t('compare.row.bedrooms'), 'high', f => (isNum(f.l.bedrooms) ? cell(String(f.l.bedrooms), f.l.bedrooms) : unk())),
  R('floor', 'logement', t('compare.row.floor'), null, f => {
    const l = f.l, lift = tri(l.elevator), top = l.summer && l.summer.top_floor === true;
    const notes = [top ? t('compare.floor.top') : null, lift === true ? t('compare.floor.lift') : lift === false ? t('compare.floor.noLift') : f.full ? t('compare.floor.liftUnknown') : null].filter(Boolean).join(', ') || null;
    if (!isNum(l.floor)) return { ...unk(notes), eq: `?|${notes}` };
    const txt = `${cap(floorName(l.floor))}${isNum(l.floors) ? t('compare.floor.of', { n: String(l.floors) }) : ''}`;
    return cell(txt, l.floor, { note: notes, eq: `${txt}|${notes}` });
  }),
  R('parking', 'logement', t('compare.row.parking'), 'high', f => {
    const p = PARKING[f.l.parking];
    if (!p) return unk();
    return cell(t(p[0]), p[1], { note: isNum(f.l.parking_rent) ? t('compare.parking.rent', { v: euro(f.l.parking_rent) }) : null });
  }),
  R('cellar', 'logement', t('compare.row.cellar'), 'high', f => yesNo(f.l.cellar)),
  R('outdoor', 'logement', t('compare.row.outdoor'), 'high', f => {
    const od = outdoorOf(f.l);
    if (!od.known) return unk();
    if (!od.kind) return cell(od.loggia ? t('compare.outdoor.loggia') : t('compare.outdoor.none'), 0, { note: od.loggia ? t('compare.outdoor.loggiaNote') : null });
    const kind = t(`compare.outdoor.${od.kind}`);      // od.kind: 'jardin', 'terrasse' or 'balcon' (scoring.js)
    return cell(od.m2 != null ? t('compare.outdoor.m2', { kind, m2: fmt0(od.m2) }) : kind, sub100(f.r.subs.outdoor), {
      note: [od.m2 == null ? t('compare.outdoor.noM2') : null, od.ground ? t('compare.outdoor.ground') : null, od.private ? t('compare.outdoor.private') : null].filter(Boolean).join(', ') || null });
  }),
  R('furnished', 'logement', t('compare.row.furnished'), 'high', f => {
    const b = tri(f.l.furnished), doubt = f.l.furnished_doubt ? t('compare.furnishedDoubt') : null;
    return b === null ? unk(doubt) : cell(b ? t('compare.yes') : t('compare.no'), b ? 0 : 1, { note: b ? null : doubt });      // a location vide is what is looked for
  }),
  R('year', 'logement', t('compare.row.year'), null, f => (isNum(f.l.year_built) ? cell(String(f.l.year_built), f.l.year_built) : unk())),
  // ---- Agencement: facts only (the backend's layout), no note
  R('lay_bedroom', 'agencement', t('compare.row.layBedroom'), 'high', f => { const m = ((f.l && f.l.layout) || {}).main_bedroom_m2; return isNum(m) ? cell(`${fmt0(m)} m²`, Math.round(m)) : unk(); }),
  R('lay_living', 'agencement', t('compare.row.layLiving'), 'high', f => { const m = ((f.l && f.l.layout) || {}).living_m2; return isNum(m) ? cell(`${fmt0(m)} m²`, Math.round(m)) : unk(); }),
  R('lay_wc', 'agencement', t('compare.row.layWc'), 'high', f => yesNo(((f.l && f.l.layout) || {}).wc_separate)),
  R('kitchen', 'agencement', t('compare.row.kitchen'), null, f => { const v = f.l.ai && AI_WORDS[f.l.ai.kitchen]; return v ? cell(t(v), null, { note: t('compare.readByAi') }) : f.full ? unk() : wait(); }, { full: true }),
  // ---- Confort & énergie
  R('ac', 'confort', t('compare.row.ac'), 'high', f => { const su = f.l.summer || {}; return su.ac === true ? cell(su.ac_kind === 'pac_reversible' ? t('compare.acPump') : t('compare.yes'), 1) : yesNo(su.ac); }),
  R('through', 'confort', t('compare.row.through'), 'high', f => yesNo((f.l.summer || {}).through)),
  R('shutters', 'confort', t('compare.row.shutters'), 'high', f => yesNo((f.l.summer || {}).shutters)),
  R('exposure', 'confort', t('compare.row.exposure'), null, f => (f.l.exposure ? cell(String(f.l.exposure)) : f.full ? unk() : wait()), { full: true }),
  R('dpe', 'confort', t('compare.row.dpe'), 'low', f => (f.l.dpe && DPE.includes(f.l.dpe) ? cell(f.l.dpe, DPE.indexOf(f.l.dpe) + 1, { letter: 'dpe' }) : unk())),
  R('ges', 'confort', t('compare.row.ges'), 'low', f => (f.l.ges && DPE.includes(f.l.ges) ? cell(f.l.ges, DPE.indexOf(f.l.ges) + 1, { letter: 'ges' }) : f.full ? unk() : wait()), { full: true }),
  R('heating', 'confort', t('compare.row.heating'), null, f => {
    const d = f.l.energy_cost_detail;
    if (f.l.heating) return cell(String(f.l.heating));
    const txt = d ? [d.heating_energy, d.heating_collective === true ? t('compare.heating.collective') : d.heating_collective === false ? t('compare.heating.individual') : null].filter(Boolean).join(', ') : '';
    return txt ? cell(cap(txt), null, { note: t('compare.heating.note') }) : f.full ? unk() : wait();
  }, { full: true }),
  // ---- Quartier
  R('safety', 'quartier', t('compare.row.safety'), 'high', f => {
    const s = f.r.subs.safety, sf = (f.l.area || {}).safety || {};
    if (s.unknown) return unk();
    const v = bandWords(sf.violence), p = bandWords(sf.property);
    return cell(cap(v ? t('compare.safety.violence', { v }) : p ? t('compare.safety.property', { v: p }) : t('compare.safety.figures')), sub100(s), { note: [v && p ? t('compare.safety.property', { v: p }) : null, sf.commune ? t('compare.safety.commune', { name: sf.commune }) : null].filter(Boolean).join(t('compare.sep')) || null });
  }),
  ...[['supermarket', t('compare.row.supermarket')], ['pharmacy', t('compare.row.pharmacy')]].map(([key, label]) =>
    R(key, 'quartier', label, 'low', f => {
      const s = (f.l.area || {})[key];
      if (!s || !isNum(s.walk_min)) return unk();
      return minutes(Math.max(1, s.walk_min), '', { note: [s.kind === 'superette' ? t('compare.superette') : null, s.name || null, s.unverified ? t('compare.toCheck') : null].filter(Boolean).join(', ') || null });
    })),
  R('park', 'quartier', t('compare.row.park'), 'low', f => {
    const p = ((f.l.area || {}).life || {}).park;
    return p && isNum(p.walk_min) ? minutes(Math.max(1, p.walk_min), t('compare.onFoot'), { note: p.name || null }) : f.full ? unk() : wait();
  }, { full: true }),
  // ---- Annonce
  R('pubs', 'annonce', t('compare.row.pubs'), null, f => {
    const ms = f.g.members, base = ms[0], sale = deal.isSale(base);
    // a sale: its price and the gap between prices (deal.pubDiff), never a rent
    const amount = m => (sale ? (isNum(m.price) ? euro(m.price) : t('compare.pub.priceUnknown')) : isNum(m.rent) ? euro(m.rent) : t('compare.pub.rentUnknown'));
    const lines = ms.map(m => { const gap = m === base ? null : sale ? deal.pubDiff(m, base).gap : isNum(m.rent) && isNum(base.rent) ? Math.round(m.rent - base.rent) : null;
      return { text: `${t('compare.pub.line', { source: sourceName(m.source), amount: amount(m) })}${[ms.length > 1 && m === base ? t('compare.pub.shown') : null, gap === null ? null : gap === 0 ? t('compare.pub.samePrice') : `${gap > 0 ? '+' : '−'}${t('compare.pub.gap', { v: fmt0(Math.abs(gap)) })}`,
        m.status !== 'active' && PUB_STATUS[m.status] ? t(PUB_STATUS[m.status]) : null].filter(Boolean).map(x => `, ${x}`).join('')}`, url: m.url && /^https?:\/\//.test(m.url) ? m.url : null, source: sourceName(m.source) }; });
    return cell(ms.length > 1 ? t('compare.pub.count', { n: ms.length }) : sourceName(base.source), null, { links: lines, eq: lines.map(x => x.text).join('|') });
  }),
  R('online', 'annonce', t('compare.row.online'), 'high', f => {
    const g = f.g;
    if (g.status === 'removed') return cell(g.removedAt ? t('compare.online.removedOn', { date: dayFmt(g.removedAt) }) : t('compare.pub.removed'), 0);
    return g.status === 'missing' ? cell(t('compare.pub.missing'), 1) : cell(t('compare.yes'), 2);
  }),
  R('seen', 'annonce', t('compare.row.seen'), null, (f, env) => {
    const d = f.g.firstSeen, pub = parseDate(f.l.published_at);
    if (!d) return unk();
    return cell(ago(d, env.now), null, { note: [t('compare.seen.first', { date: dateFmt(d) }), pub ? t('compare.seen.published', { date: dateFmt(pub) }) : null].filter(Boolean).join(t('compare.sep')) });
  }),
  R('available', 'annonce', t('compare.row.available'), null, f => { const d = parseDate(f.l.available_at); return d ? cell(t('compare.availableOn', { date: dateFmt(d) })) : f.full ? unk() : wait(); }, { full: true }),
  R('complete', 'annonce', t('compare.row.complete'), 'high', f => (incompleteFlat(f.g) ? cell(t('compare.complete.no'), 0, { note: t('compare.complete.noNote'), warn: true }) : cell(t('compare.complete.yes'), 1))),
  R('position', 'annonce', t('compare.row.position'), 'high', f => {
    const l = f.l;
    if (approxPosition(l)) return cell(t('compare.position.approx'), 0, { note: t('compare.position.approxNote'), warn: true });
    if (!isNum(l.lat) || !isNum(l.lon)) return unk();
    return isNum(l.loc_precision_m) && l.loc_precision_m > 0 ? cell(t('compare.position.blurred', { m: fmt0(l.loc_precision_m) }), 1) : cell(t('compare.position.exact'), 2);
  }),
  R('agency', 'annonce', t('compare.row.agency'), null, f => (f.l.agency ? cell(String(f.l.agency)) : unk())),
  R('ai_summary', 'annonce', t('compare.row.aiSummary'), null, f => (f.l.ai && f.l.ai.summary ? cell(String(f.l.ai.summary), null, { long: true }) : unk())),
  R('red_flags', 'annonce', t('compare.row.redFlags'), 'low', f => {
    const ai = f.l.ai;
    if (!ai || !Array.isArray(ai.red_flags)) return f.full ? unk() : wait();
    const lines = ai.red_flags.map(r => `${r.flag}${r.evidence ? ` (${r.evidence})` : ''}`);
    return cell(lines.length ? t('compare.points', { n: lines.length }) : t('compare.none'), lines.length, { lines, eq: lines.join('|') });
  }, { full: true }),
  // ---- Détail du score: one row per criterion, the sub-score as a bar on the same scale in every column
  // the two scores on two rows, each with its own profile's formula (env.myName / env.otherName), never a blend;
  // every row below details the active profile's score only
  R('score', 'score', env => (env && env.myName && env.otherName ? t('compare.score.of', { name: env.myName }) : t('compare.score.plain')), 'high', f => cell(String(Math.round(f.r.score)), Math.round(f.r.score), { strong: true, note: f.r.cut ? t('compare.score.cutNote', { cuts: f.r.cuts.join(t('compare.sep')) }) : null, warn: f.r.cut })),
  R('score_other', 'score', env => t('compare.score.of', { name: env.otherName }), 'high', (f, env) => (!f.o ? unk()
    : f.o.cut ? cell(t('compare.score.otherCut'), 0, { lines: f.o.cuts, warn: true, eq: `x|${f.o.cuts.join('|')}` })
      : cell(String(Math.round(f.o.score)), Math.round(f.o.score), { note: isNum(f.r.score) && !f.r.cut ? gapText(Math.round(f.o.score) - Math.round(f.r.score), env) : null })), { when: env => !!(env && env.otherName) }),
  CRIT_ROWS,
  R('likes', 'score', t('compare.row.likes'), 'high', f => {
    const ls = f.r.likes || [], sum = ls.reduce((a, x) => a + x.points, 0);
    if (!ls.length) return cell(t('compare.none'), 0);
    return cell(t('compare.pt', { v: signed(sum, '') }), Math.round(sum * 10) / 10, { lines: ls.map(x => t('compare.likeLine', { label: x.label, v: signed(x.points, '') })) });
  }),
  R('cuts', 'score', t('compare.row.cuts'), 'high', f => (f.r.cut ? cell(t('compare.cuts.out'), 0, { lines: f.r.cuts, warn: true, eq: `x|${f.r.cuts.join('|')}` })
    : cell(t('compare.cuts.pass'), 1, { note: f.r.flags.length ? f.r.flags.join(', ') : null, eq: `ok|${f.r.flags.join('|')}` }))),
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
const RENT_ONLY = new Set(['cost', 'rent_cc', 'rent_hc', 'charges', 'energy', 'ppm', 'capped', 'furnished']);      // furnished: a rent criterion
const groupId = label => { const k = String(label || '').toLowerCase(); const g = GROUPS.find(([id, lab]) => id === k || lab.toLowerCase() === k || GROUP_FR[id].toLowerCase() === k); return g ? g[0] : 'logement'; };
const dealRow = d => R(d.id, d.group || 'cout', d.label, d.dir, (f, env) => {
  const v = d.get(f.l, env.settings, env.household || null) || {};
  // a bare "inconnu(e)" says nothing more than the grey « non précisé » of the cell: only a reason is kept as its note
  const why = [v.text, v.note].find(x => x && !/^(inconnue?s?|unknown)$/.test(x)) || null;
  if (v.value == null) return d.dir ? unk(why) : cell(v.text || UNKNOWN, null);
  return cell(v.text, Math.round(v.value), { note: v.note || null, strong: d.id === 'cost' });
});
// A household criterion's cell (custom.compareRows value(l, s) -> {text, note, evidence, unknown, missing}), under the
// member's settings (curve, notes): not evaluated and unknown in grey with their words; a known value with its note
// (0..100, the best one marked) or, an enum value without a note, its words alone. The evidence (untrusted text of the
// listing) is the cell's small note, drawn as text.
const customRow = d => R(d.key, groupId(d.group), d.label, 'high', (f, env) => {
  const v = d.value(f.l, env && env.settings) || {};
  const ev = v.evidence ? t('compare.quote', { text: v.evidence }) : null;
  if (v.missing) return { ...unk(null), t: v.text || UNKNOWN };
  if (v.unknown && !isNum(v.note) && v.text === custom.UNKNOWN_TEXT) return { ...unk(ev), t: v.text };
  return cell(v.text || UNKNOWN, isNum(v.note) ? Math.round(v.note * 100) : null, { note: ev });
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
const others = (n, two = 'compare.sum.theOther', many = 'compare.sum.theOthers') => t(n === 2 ? two : many);
function numeric(flats, env, { key, value, dir, minGap, scale, pro, con }) {
  const out = [], vals = flats.map(value), known = vals.map((v, i) => [v, i]).filter(x => isNum(x[0]));
  if (known.length < 2) return out;
  const w = env.settings.weights[key] ?? 3, partial = known.length < flats.length ? t('compare.sum.partial') : '';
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
  if (yes === 1) out.push({ i: vals.indexOf(true), kind: 'pro', text: n === 2 ? t('compare.sum.hasNotOther', { has }) : only, strength: w });
  if (yes === n - 1 && !proOnly) out.push({ i: vals.indexOf(false), kind: 'con', text: n === 2 ? t('compare.sum.unlikeOther', { hasNot }) : onlyNot, strength: w });
  return out;
}
// The monthly cost a flat is compared on: the rent one, or the estimated one of a sale (deal.compareRows 'cost').
function costOfKind(f, env) {
  const buy = deal.compareRows(deal.kindOf(env.household || null));
  if (!buy) return costOf(f.l, env.settings).total;
  return buy.find(r => r.id === 'cost').get(f.l, env.settings, env.household || null).value;
}
const atLeast = c => (c.n > 2 && !c.tied ? t('compare.sum.atLeast') : '');
export function summarize(flats, env) {
  const n = flats.length, found = [];
  if (n >= 2) {
    const lay = f => (f.l && f.l.layout) || {};
    const od = f => outdoorOf(f.l);
    found.push(
      ...numeric(flats, env, { key: 'cost', dir: 'low', minGap: 20, scale: 300, value: f => { const c = costOfKind(f, env); return c == null ? null : Math.round(c); },
        pro: g => t('compare.sum.cheapest', { v: fmt0(g) }), con: g => t('compare.sum.dearest', { v: fmt0(g) }) }),
      ...destsOf(env.settings).filter(d => d.role === 'score').flatMap(d => {
        const lab = d.label ? ` (${d.label})` : '', name = d.label || destName(env.settings);
        const mins = f => { const x = destFact(f.l, d, env.settings); if (x.legacy) return f.l.paris && f.l.paris.complete && f.r.subs[d.id] && f.r.subs[d.id].best ? Math.round(f.r.subs[d.id].best.minutes) : null; return x.state === 'ok' ? Math.round(x.minutes) : null; };
        if (d.mode === 'transit') return numeric(flats, env, { key: d.id, dir: 'low', minGap: 3, scale: 25, value: mins,
          pro: (g, v, c) => t('compare.sum.transitPro', { name, v, least: atLeast(c), g, others: others(c.n) }), con: (g, v, c) => t('compare.sum.transitCon', { name, g, others: others(c.n, 'compare.sum.theOther', 'compare.sum.fastest') }) });
        const how = d.mode === 'bike' ? 'bike' : 'car';
        return numeric(flats, env, { key: d.id, dir: 'low', minGap: 3, scale: 20, value: mins,
          pro: (g, v, c) => t(`compare.sum.${how}Pro`, { least: atLeast(c), g, others: others(c.n), lab }), con: (g, v, c) => t(`compare.sum.${how}Con`, { lab, g, others: others(c.n, 'compare.sum.theOther', 'compare.sum.shortest') }) });
      }),
      ...numeric(flats, env, { key: 'surface', dir: 'high', minGap: 2, scale: 15, value: f => { const s = surfaceOf(f.l).used; return s == null ? null : Math.round(s); },
        pro: (g, v, c) => t('compare.sum.biggest', { least: atLeast(c), g }), con: g => t('compare.sum.smallest', { g }) }),
      ...numeric(flats, env, { key: 'dpe', dir: 'low', minGap: 1, scale: 3, value: f => (f.l.dpe && DPE.includes(f.l.dpe) ? DPE.indexOf(f.l.dpe) + 1 : null),
        pro: (g, v) => t('compare.sum.dpeBest', { dpe: DPE[v - 1] }), con: (g, v) => t('compare.sum.dpeWorst', { dpe: DPE[v - 1] }) }),
      ...numeric(flats, env, { key: 'supermarket', dir: 'low', minGap: 4, scale: 12, value: f => { const s = (f.l.area || {}).supermarket; return s && isNum(s.walk_min) && s.kind !== 'superette' ? Math.round(s.walk_min) : null; },
        pro: (g, v) => t('compare.sum.shopNear', { v }), con: (g, v) => t('compare.sum.shopFar', { v }) }),
      ...numeric(flats, env, { key: 'safety', dir: 'high', minGap: 15, scale: 60, value: f => (f.r.subs.safety.unknown ? null : sub100(f.r.subs.safety)),
        pro: () => t('compare.sum.calmest'), con: () => t('compare.sum.mostExposed') }),
      ...unique(flats, env, { key: 'parking', value: f => (f.l.parking === 'yes' ? true : f.l.parking === 'no' ? false : null), has: t('compare.sum.parking.has'), hasNot: t('compare.sum.parking.hasNot'), only: t('compare.sum.parking.only'), onlyNot: t('compare.sum.parking.onlyNot') }),
      ...unique(flats, env, { key: 'outdoor', value: f => (od(f).known ? !!od(f).kind : null), has: t('compare.sum.outdoor.has'), hasNot: t('compare.sum.outdoor.hasNot'), only: t('compare.sum.outdoor.only'), onlyNot: t('compare.sum.outdoor.onlyNot') }),
      ...numeric(flats, env, { key: 'living', dir: 'high', minGap: 4, scale: 12, value: f => (isNum(lay(f).living_m2) ? Math.round(lay(f).living_m2) : null),
        pro: (g, v, c) => t('compare.sum.livingBig', { v, least: atLeast(c), g, others: others(c.n) }), con: (g, v) => t('compare.sum.livingSmall', { v }) }),
      ...unique(flats, env, { key: 'wc', weight: 2, value: f => (typeof lay(f).wc_separate === 'boolean' ? lay(f).wc_separate : null), has: t('compare.sum.wc.has'), hasNot: t('compare.sum.wc.hasNot'), only: t('compare.sum.wc.only'), onlyNot: t('compare.sum.wc.onlyNot') }),
      ...unique(flats, env, { key: 'cellar', weight: 2, value: f => (typeof f.l.cellar === 'boolean' ? f.l.cellar : null), has: t('compare.sum.cellar.has'), hasNot: t('compare.sum.cellar.hasNot'), only: t('compare.sum.cellar.only'), onlyNot: t('compare.sum.cellar.onlyNot') }),
      ...unique(flats, env, { key: 'ac', value: f => ((f.l.summer || {}).ac === true ? true : (f.l.summer || {}).ac === false ? false : null), has: t('compare.sum.ac.has'), only: t('compare.sum.ac.only'), proOnly: true }),
    );
    flats.forEach((f, i) => {
      if (f.r.cut) found.push({ i, kind: 'con', text: t('compare.sum.cut', { whose: env.myName ? t('compare.sum.cutsOf', { name: env.myName }) : t('compare.sum.yourCuts'), cuts: f.r.cuts.join(t('compare.sep')) }), strength: 1000 });
      if (f.g.status === 'removed') found.push({ i, kind: 'con', text: t('compare.sum.removed'), strength: 2000 });
    });
  }
  return flats.map((f, i) => {
    const mine = kind => found.filter(x => x.i === i && x.kind === kind).sort((a, b) => b.strength - a.strength).map(x => x.text);
    return { code: f.code, pros: mine('pro').slice(0, 3), cons: mine('con').slice(0, 2) };
  });
}
