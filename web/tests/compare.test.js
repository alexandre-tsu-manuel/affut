// Comparison of 2 to 4 flats, the pure part (static/js/compare.js): selection and its limit, the address, best and
// worst of a row, rows that say the same thing, the plain-rule summary.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { MAX, UNKNOWN, selClean, selAdd, selRemove, selReplace, selMove, encodeCompare, decodeCompare, markRow, rowEqual, buildTable, onlyDifferences, summarize, ROWS, rowsFor, GROUPS, routeText } = await import('../static/js/compare.js');
const { DEFAULTS, clone, score } = await import('../static/js/scoring.js');

const nb = s => s.replace(/[  ]/g, ' ');        // French number formatting uses narrow no-break spaces
const R = mid => ({ mid, lo: mid, hi: mid });
const opt = (min, station = 'Trappes', line = 'RER A') => ({ min: R(min), station, line, mode: 'rer', access_mode: 'walk', access: 8, wait: 5, ride: 20, transfer: null });
const paris = walk => ({ complete: true, stations: [], hubs: { 'Châtelet-les-Halles': { walk: { offpeak: opt(walk), peak: opt(walk) }, bike: { offpeak: null, peak: null } } } });
const AREA = { safety: { violence: { ratio: 0.3 }, property: { ratio: 0.4 } }, supermarket: { walk_min: 4, kind: 'supermarche' }, superette: null, pharmacy: { walk_min: 5 } };
function listing(over = {}) {
  return { key: 'x:1', source: 'x', source_id: '1', status: 'active', url: 'https://example.org/x/1', rent: 1400, rent_basis: 'cc', rent_cc: 1400, rent_hc: 1250, charges: 150, surface: 80, rooms: 4, bedrooms: 2, furnished: false,
    total_cost_month: 1500, total_cost_complete: true, energy_cost_month: 100, parking: 'yes', cellar: true, dpe: 'C', year_built: null, city: 'Trappes', detail_complete: true, has_features: true,
    lat: 48.92, lon: 2.18, loc_basis: 'address', paris: paris(30), drive: { mid: 12, lo: 12, hi: 12, method: 'valhalla+road_class', estimate: true }, area: AREA, photos: [],
    summer: { ac: null, top_floor: null, through: null, shutters: null }, capped: { kind: null }, cap: null, outdoor: { kind: 'balcon', m2: 6 }, layout: {},
    first_seen: '2026-11-10T08:00:00Z', ...over };
}
const env = () => ({ settings: clone(DEFAULTS), now: new Date('2026-11-13T12:00:00Z') });
function flat(code, over = {}, full = true) {
  const l = listing(over), e = env();
  const g = { key: l.key, code, l, members: [l], status: l.status, firstSeen: new Date(l.first_seen), removedAt: null, kind: null };
  return { code, g, base: g, l, r: score(l, e.settings), full };
}
const c = (v, more = {}) => ({ t: v == null ? UNKNOWN : String(v), v, unknown: v == null, ...more });

test('selection: four at most, a fifth is refused and can replace one', () => {
  assert.equal(MAX, 4);
  let sel = [];
  for (const code of ['aa', 'bb', 'cc', 'dd']) { const r = selAdd(sel, code); assert.ok(r.added && !r.full); sel = r.sel; }
  const fifth = selAdd(sel, 'ee');
  assert.deepEqual([fifth.added, fifth.full, fifth.sel], [false, true, sel]);
  assert.deepEqual(selAdd(sel, 'bb'), { sel, added: false, full: false });            // already there: nothing, and not "full"
  assert.deepEqual(selReplace(sel, 'bb', 'ee'), ['aa', 'ee', 'cc', 'dd']);             // same column
  assert.deepEqual(selReplace(sel, 'zz', 'ee'), sel); assert.deepEqual(selReplace(sel, 'bb', 'cc'), sel);
  assert.deepEqual(selRemove(sel, 'cc'), ['aa', 'bb', 'dd']);
  assert.deepEqual(selMove(sel, 0, 2), ['bb', 'cc', 'aa', 'dd']); assert.deepEqual(selMove(sel, 3, 2), ['aa', 'bb', 'dd', 'cc']);
  assert.equal(selMove(sel, 0, 4), sel); assert.equal(selMove(sel, -1, 2), sel);
  assert.deepEqual(selClean(['aa', 'aa', 7, null, '<b>', 'bb', 'cc', 'dd', 'ee']), ['aa', 'bb', 'cc', 'dd']);
  assert.deepEqual(selClean('aa'), []); assert.deepEqual(selClean(null), []);
});

test('address: encode and decode, hostile or foreign hashes', () => {
  assert.equal(encodeCompare(['k3f9zq', '8c3b73']), '#comparer=k3f9zq,8c3b73'); assert.equal(encodeCompare([]), '#comparer');
  assert.deepEqual(decodeCompare('#comparer=k3f9zq,8c3b73'), { codes: ['k3f9zq', '8c3b73'] });
  assert.deepEqual(decodeCompare(encodeCompare(['aa', 'bb', 'cc', 'dd'])), { codes: ['aa', 'bb', 'cc', 'dd'] });
  assert.deepEqual(decodeCompare('#comparer'), { codes: [] }); assert.deepEqual(decodeCompare('#comparer='), { codes: [] });
  assert.deepEqual(decodeCompare('#comparer=aa%2Cbb, cc'), { codes: ['aa', 'bb', 'cc'] });                      // encoded comma, stray space
  assert.deepEqual(decodeCompare('#comparer=aa,aa,bb,<img src=x>,cc,dd,ee,ff'), { codes: ['aa', 'bb', 'cc', 'dd'] });   // no repeat, no markup, four at most
  for (const h of ['', '#', '#favoris', '#a:k3f9zq', '#comparerx=aa', '#doublons', '#comparer%']) assert.equal(decodeCompare(h), null, h);
});

test('best and worst of a row: direction, ties, unknown values', () => {
  assert.deepEqual(markRow([c(1500), c(1360), c(1700)], 'low'), [null, 'best', 'worst']);
  assert.deepEqual(markRow([c(60), c(80), c(70)], 'high'), ['worst', 'best', null]);
  assert.deepEqual(markRow([c(1500), c(1360)], 'low'), [null, 'best']);                        // two flats: the other one is not "the worst"
  assert.deepEqual(markRow([c(1360), c(1360), c(1700)], 'low'), ['best', 'best', 'worst']);    // tied for the best: both
  assert.deepEqual(markRow([c(1360), c(1700), c(1700)], 'low'), ['best', null, null]);         // the worst shared: not named
  assert.deepEqual(markRow([c(1400), c(1400), c(1400)], 'low'), [null, null, null]);           // all the same
  assert.deepEqual(markRow([c(null), c(1360), c(1700), c(1500)], 'low'), [null, 'best', 'worst', null]);   // unknown: never marked, never counted
  assert.deepEqual(markRow([c(null), c(1360), c(1700)], 'low'), [null, 'best', null]);
  assert.deepEqual(markRow([c(null), c(1360), c(null)], 'low'), [null, null, null]);           // one known value: nothing to compare
  assert.deepEqual(markRow([c(null), c(null)], 'high'), [null, null]);
  assert.deepEqual(markRow([c(1), c(2), c(3)], null), [null, null, null]);                     // no direction: no mark
  assert.deepEqual(markRow([c(50, { neutral: true }), c(70), c(60), c(40)], 'high'), [null, 'best', null, 'worst']);   // a neutral note (unknown) is not a value
  assert.deepEqual(markRow([c(1, { loading: true }), c(2), c(3)], 'low'), [null, 'best', null]);
});

test('rows that say the same thing everywhere', () => {
  assert.equal(rowEqual([c('oui'), c('oui'), c('oui')]), true);
  assert.equal(rowEqual([c('oui'), c('non')]), false);
  assert.equal(rowEqual([c(null), c(null)]), true);                         // nobody says: the same
  assert.equal(rowEqual([c(null), c('oui')]), false);                       // unknown against known: a difference
  assert.equal(rowEqual([c('12 min', { eq: '12|RER A' }), c('12 min', { eq: '12|Ligne J' })]), false);   // same figure, other route
  assert.equal(rowEqual([c('…', { loading: true }), c('…', { loading: true })]), false);                 // not known yet: not "identical"
  assert.equal(rowEqual([c('oui')]), false);
});

test('table: every group, unknown values read "non précisé", differences filter', () => {
  const a = flat('aa'), b = flat('bb', { key: 'x:2', rent: 1260, rent_cc: 1260, rent_hc: 1110, total_cost_month: 1360, parking: 'no', dpe: null, cellar: null, city: 'Bezons', drive: { mid: 20, lo: 20, hi: 20, estimate: true } });
  const table = buildTable([a, b], env());
  assert.deepEqual(table.map(g => g.id), GROUPS.map(g => g[0]));
  const rows = table.flatMap(g => g.rows), row = id => rows.find(r => r.id === id);
  assert.equal(rows.length, rowsFor(env()).length - 1); assert.equal(row('score_other'), undefined); assert.equal(row('score').label, 'Score sur 100');     // no other profile: no row for its score
  // two profiles: one row per score, each with its own formula (f.r mine, f.o the other's), side by side, never combined
  const duo = { ...env(), myName: 'Bruno', otherName: 'Chloé' }, o = (score, cut = false, cuts = []) => ({ score, cut, cuts });
  const both = buildTable([{ ...a, o: o(a.r.score - 12.2) }, { ...b, o: o(40, true, ['pas de parking']) }], duo).flatMap(g => g.rows), at = id => both.find(r => r.id === id);
  assert.equal(both.length, rowsFor(env()).length); assert.equal(at('score').label, 'Score de Bruno, sur 100'); assert.equal(at('score_other').label, 'Score de Chloé, sur 100');
  assert.equal(both.indexOf(at('score_other')), both.indexOf(at('score')) + 1);
  assert.equal(at('score_other').cells[0].t, String(Math.round(a.r.score - 12.2))); assert.match(at('score_other').cells[0].note, /^1[23] points de moins que pour Bruno$/);
  assert.equal(at('score_other').cells[1].t, 'exclu par ses seuils'); assert.deepEqual(at('score_other').cells[1].lines, ['pas de parking']); assert.equal(at('score_other').cells[1].warn, true);
  assert.equal(at('score').cells[0].t, String(Math.round(a.r.score)));                              // my own score is untouched by hers
  for (const r of rows) { assert.equal(r.cells.length, 2, r.id); for (const x of r.cells) { assert.equal(typeof x.t, 'string', r.id); assert.doesNotMatch(x.t, /undefined|null|NaN/, r.id); } }
  assert.equal(nb(row('cost').cells[0].t), '1 500 €'); assert.deepEqual(row('cost').marks, [null, 'best']);
  assert.ok(row('cost').cells[0].flags.includes('énergie estimée'));
  assert.equal(row('dpe').cells[1].t, UNKNOWN); assert.equal(row('dpe').cells[1].unknown, true); assert.deepEqual(row('dpe').marks, [null, null]);
  assert.equal(row('cellar').cells[1].t, UNKNOWN); assert.equal(row('cellar').equal, false);
  assert.deepEqual(row('parking').marks, ['best', null]);
  assert.equal(row('surface').equal, true); assert.equal(row('rooms').equal, true); assert.equal(row('drive').equal, false);
  assert.equal(row('paris').label, 'Transports en commun, porte à porte');                  // the seed's destination, no label
  // full-only rows wait for the full listing instead of saying "non précisé" too early
  const slim = buildTable([flat('aa', {}, false), flat('bb', {}, false)], env()).flatMap(g => g.rows).find(r => r.id === 'ges');
  assert.ok(slim.cells.every(x => x.loading) && slim.equal === false);
  assert.equal(row('ges').cells[0].t, UNKNOWN);
  // differences only
  const diff = buildTable([a, b], env(), { onlyDiff: true }), ids = diff.flatMap(g => g.rows.map(r => r.id));
  assert.ok(ids.includes('cost') && ids.includes('parking') && !ids.includes('surface') && !ids.includes('rooms'));
  assert.deepEqual(onlyDifferences(table).flatMap(g => g.rows.map(r => r.id)), ids);
  assert.ok(diff.every(g => g.rows.length > 0 && g.rows.every(r => !r.equal)));
  for (const g of table) assert.equal(g.differing, g.rows.filter(r => !r.equal).length);
  // two identical flats: nothing differs but what names them
  const same = buildTable([flat('aa'), flat('bb')], env(), { onlyDiff: true });
  assert.deepEqual(same.flatMap(g => g.rows.map(r => r.id)), []);
});

test('summary: advantages and weaknesses relative to the others, by plain rules', () => {
  const a = flat('aa', { total_cost_month: 1360, parking: 'no' });
  const b = flat('bb', { total_cost_month: 1500 });
  const d = flat('dd', { total_cost_month: 1700, surface: 95, drive: { mid: 30, lo: 30, hi: 30, estimate: true } });
  const s = summarize([a, b, d], env()), by = Object.fromEntries(s.map(x => [x.code, x]));
  assert.deepEqual(s.map(x => x.code), ['aa', 'bb', 'dd']);
  assert.ok(by.aa.pros.map(nb).includes('le moins cher de 140 €/mois'), by.aa.pros.join(' | '));
  assert.ok(by.aa.cons.includes('seul sans parking'), by.aa.cons.join(' | '));
  assert.ok(by.dd.cons.map(nb).some(t => t === 'le plus cher : 340 €/mois de plus que le moins cher'), by.dd.cons.join(' | '));
  assert.ok(by.dd.cons.some(t => t.startsWith('trajet en voiture le plus long : 18 min de plus')), by.dd.cons.join(' | '));
  assert.ok(by.dd.pros.some(t => t.startsWith('le plus grand')), by.dd.pros.join(' | ')); assert.ok(![...by.dd.pros, ...by.dd.cons].some(t => / utiles/.test(t)));
  for (const x of s) { assert.ok(x.pros.length <= 3 && x.cons.length <= 2); for (const t of [...x.pros, ...x.cons]) assert.doesNotMatch(t, /undefined|null|NaN|[<>]/); }
  assert.deepEqual([by.bb.pros, by.bb.cons], [[], []]);                    // in the middle everywhere: nothing to say
});

test('summary: two flats, unknown values, ties, removed and excluded flats', () => {
  const two = summarize([flat('aa', { parking: 'yes', total_cost_month: 1500 }), flat('bb', { parking: 'no', total_cost_month: 1500 })], env());
  assert.deepEqual(two[0].pros, ["un parking, pas l'autre"]); assert.deepEqual(two[1].cons, ["pas de parking, contrairement à l'autre"]);
  // a fact unknown for one flat: "seul avec / seul sans" is not said; a number compares among the known ones, and says so
  const unk = summarize([flat('aa', { parking: 'yes', total_cost_month: 1300 }), flat('bb', { parking: null, total_cost_month: null, rent: null, rent_cc: null, rent_hc: null }), flat('cc', { parking: 'no', total_cost_month: 1500 })], env());
  assert.ok(!unk.some(x => [...x.pros, ...x.cons].some(t => /parking/.test(t))));
  assert.ok(unk[0].pros.map(nb).includes('le moins cher de 200 €/mois (parmi les valeurs connues)'), unk[0].pros.join(' | '));
  assert.ok(!unk[1].pros.concat(unk[1].cons).some(t => /cher/.test(t)));
  // tied for the cheapest: nobody is "le moins cher"; the dearest still is
  const tie = summarize([flat('aa', { total_cost_month: 1400 }), flat('bb', { total_cost_month: 1400 }), flat('cc', { total_cost_month: 1600 })], env());
  assert.ok(!tie[0].pros.concat(tie[1].pros).some(t => /moins cher/.test(t)));
  assert.ok(tie[2].cons.map(nb).includes('le plus cher : 200 €/mois de plus que le moins cher'));
  // gaps under the threshold are not worth a sentence
  const close = summarize([flat('aa', { total_cost_month: 1400 }), flat('bb', { total_cost_month: 1410 })], env());
  assert.deepEqual(close.map(x => [...x.pros, ...x.cons]), [[], []]);
  // a removed publication comes first among the weaknesses
  const gone = flat('bb', { total_cost_month: 1900 }); gone.g.status = 'removed';
  assert.equal(summarize([flat('aa'), gone], env())[1].cons[0], "l'annonce a été retirée");
  assert.deepEqual(summarize([flat('aa')], env()), [{ code: 'aa', pros: [], cons: [] }]);
});

test('route in words', () => {
  assert.equal(routeText({ access: 11.2, access_mode: 'walk', line: 'RER A', station: 'Trappes', transfer: { line: 'Métro 14', via: 'Auber/Saint-Lazare' } }, 'walk').startsWith('11 min à pied, RER A Trappes, puis Métro 14 à '), true);
  assert.equal(routeText({ access: 4, access_mode: 'bike', line: 'RER A', station: 'Trappes', transfer: null }, 'bike'), '4 min à vélo, RER A Trappes, direct');
  assert.equal(routeText(null, 'walk'), null);
});

test('the comparison in English: row labels, values with units, the summary', async () => {
  const { setLang } = await import('../static/js/i18n.js');
  await setLang('en');
  try {
    const E = await import('../static/js/compare.js?lang=en');      // labels are read at import: a fresh copy in English
    const a = flat('aa'), b = flat('bb', { key: 'x:2', rent: 1260, rent_cc: 1260, rent_hc: 1110, total_cost_month: 1360, parking: 'no', dpe: null, outdoor: { kind: 'terrasse', m2: null } });
    const rows = E.buildTable([a, b], env()).flatMap(g => g.rows), row = id => rows.find(r => r.id === id);
    assert.equal(E.GROUPS[0][1], 'Cost'); assert.equal(row('cost').label, 'Total cost per month'); assert.equal(row('cost').cells[0].t, '€1,500');
    assert.equal(row('outdoor').cells[0].t, 'balcony, 6 m²'); assert.equal(row('outdoor').cells[1].t, 'terrace'); assert.equal(row('dpe').cells[1].t, 'not stated');
    assert.equal(row('parking').cells[1].t, 'no'); assert.match(row('ppm').cells[0].t, /^€17\.5\/m²$/);
    const [sa, sb] = E.summarize([a, b], env());
    assert.ok(sa.pros.includes('parking, not the other'), sa.pros.join(' | ')); assert.ok(sb.pros.some(p => /^the cheapest by €140\/month/.test(p)), sb.pros.join(' | '));
  } finally { await setLang('fr'); }
});
