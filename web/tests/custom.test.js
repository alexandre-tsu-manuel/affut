// Lot H, sub-lot H1 (docs/ARCHITECTURE-H.md §11.1.4, §11.5): the custom criteria in the formula and the notes.
// Lot K, sub-lot KP (docs/ARCHITECTURE-K.md §12.2.7, §12.4.2): answers number and enum, modes like and info, criteria
// written on the server; the page's blocks (customview.js) on a small fake DOM that has no markup parser at all.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { effective, mergeSettings, score, criteriaOf, DEFAULTS, clone } from '../static/js/scoring.js';
import * as custom from '../static/js/custom.js';
import * as customview from '../static/js/customview.js';
import { situation, setCustomCriteria, rowOf, itemOf, itemsOf, hiddenQuestions, ITEM_IDS, FAMILIES, FEATURES } from '../static/js/questions.js';
import { listings as corpus, formulas as corpusFormulas } from './scoring_corpus.mjs';

// The scoring snapshot of the notes: the newest tests/data/scoring-v<N>.json (v5 today; lot K's KR2 writes v6, which
// scoring.test.js then reads too).
const SNAPSHOT = readdirSync(new URL('./data/', import.meta.url)).map(f => [f, /^scoring-v(\d+)\.json$/.exec(f)])
  .filter(x => x[1]).sort((a, b) => +b[1][1] - +a[1][1])[0][0];
const REGISTRY = JSON.parse(readFileSync(new URL('../../app/appart/data/criteria.json', import.meta.url), 'utf8')).criteria;
const DRIVE_D = { id: 'drive', label: 'Travail', lat: 48.9, lon: 2.1, mode: 'drive', members: ['p1'], max_minutes: 45, role: 'score', position: 0 };
const TRANSIT_D = { id: 'paris', label: 'Gare-Exemple', lat: 48.8, lon: 2.3, mode: 'transit', members: [], max_minutes: null, role: 'score', position: 1 };

// A registry entry of a custom criterion, as GET api/household serves it (customcrit.entries).
function crit(id, over = {}, cust = {}) {
  return {
    id, label: over.label || id.slice(2), group: 'Logement', kind: 'custom', pack: null, weight_key: id, default_weight: 4,
    parent: null, cuts: [id], questions: [id], likes: [], requires: [], features: [`custom.${id}`], prompt: null,
    enabled: true, available: true, weight: 4, ...over,
    custom: { phrase: `Phrase de ${id}`, answer: 'tri', polarity: 'good', method: 'model', cut: false, version: 'v1',
      coverage: null, unavailable_reason: null, ...cust },
  };
}
function household(customs = []) {
  const dw = { drive: 17, paris: 18 };
  for (const c of REGISTRY) if (c.weight_key) dw[c.weight_key] = c.default_weight;
  return {
    destinations: [DRIVE_D, TRANSIT_D],
    thresholds: { rent_max: 2000, surface_min: 65, rooms_min: 3, ppm_min: 9, furnished: false, max_minutes: { drive: 45 }, estimate_margin_min: 5 },
    criteria: [
      ...REGISTRY.map(c => ({ ...c, enabled: true, available: true, weight: c.weight_key ? dw[c.weight_key] : null })),
      ...[DRIVE_D, TRANSIT_D].map(d => ({ id: d.id, label: d.label, group: 'Trajets', kind: 'destination', weight_key: d.id,
        cuts: [d.id], enabled: true, available: true, weight: dw[d.id] })),
      ...customs,
    ],
    default_weights: dw,
  };
}
const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test('without a custom criterion: the notes of the snapshot, nothing unrated, no _custom', () => {
  const snap = JSON.parse(readFileSync(new URL(`./data/${SNAPSHOT}`, import.meta.url), 'utf8'));
  const ls = new Map(corpus().map(l => [l.id, l])), fs = corpusFormulas(), hh = household();
  for (const [fi, id, score0, base0, cut0] of snap.results.slice(0, 300)) {
    const s = effective(fs[fi], hh), r = score(ls.get(id), s);
    assert.equal('_custom' in s, false);
    assert.equal(r.score, score0); assert.equal(r.base, base0); assert.equal(r.cut ? 1 : 0, cut0); assert.deepEqual(r.unrated, []);
  }
});

test('a custom criterion not evaluated yet: no line, the others renormalise, unrated says so', () => {
  const ls = corpus().slice(0, 40), f = corpusFormulas()[0];
  const plain = effective(f, household()), withX = effective(f, household([crit('x_calme', { label: 'Calme' })]));
  assert.deepEqual(withX._custom, [{ id: 'x_calme', label: 'Calme', group: 'Logement', answer: 'tri', polarity: 'good' }]);
  assert.deepEqual(criteriaOf(withX).at(-1), ['x_calme', 'Calme']);
  assert.equal(withX.weights.x_calme, 4); assert.deepEqual(withX.x_calme, { unknown: 0.5 }); assert.deepEqual(withX.cuts.x_calme, { on: false });
  for (const l of ls) {
    const r0 = score(l, plain), r1 = score(l, withX);
    assert.equal(r1.score, r0.score); assert.deepEqual(r1.lines.map(x => x.key), r0.lines.map(x => x.key));
    assert.deepEqual(r1.unrated, [{ key: 'x_calme', label: 'Calme' }]);
  }
  // evaluated: the line is there, weighted 4 among the others
  const l = { ...ls[0], custom: { x_calme: 1 } }, r = score(l, withX), r0 = score(ls[0], plain);
  const line = r.lines.find(x => x.key === 'x_calme');
  assert.equal(line.sub, 1); assert.equal(line.raw, 'oui'); assert.equal(line.weight, 4); assert.deepEqual(r.unrated, []);
  const w0 = r0.lines.reduce((a, x) => a + x.weight, 0);
  near(r.base, (r0.base * w0 + 4 * 100) / (w0 + 4));
});

test('null is the neutral note, bad inverts, scale reads the degree', () => {
  const hh = household([crit('x_calme', { label: 'Calme' }), crit('x_bruit', { label: 'Bruit' }, { polarity: 'bad' }),
    crit('x_lumiere', { label: 'Lumière' }, { answer: 'scale' })]);
  const s = effective(DEFAULTS, hh), base = corpus()[0];
  const subs = c => score({ ...base, custom: c }, s).subs;
  let r = subs({ x_calme: null, x_bruit: null, x_lumiere: null });
  for (const k of ['x_calme', 'x_bruit', 'x_lumiere']) { assert.equal(r[k].sub, 0.5); assert.equal(r[k].unknown, true); assert.equal(r[k].raw, "l'annonce ne le dit pas"); }
  r = subs({ x_calme: 1, x_bruit: 1, x_lumiere: 0.75 });
  assert.equal(r.x_calme.sub, 1); assert.equal(r.x_bruit.sub, 0); assert.equal(r.x_lumiere.sub, 0.75); assert.equal(r.x_lumiere.raw, '75 %');
  r = subs({ x_calme: 0, x_bruit: 0 });
  assert.equal(r.x_calme.sub, 0); assert.equal(r.x_bruit.sub, 1); assert.equal('x_lumiere' in r, false);
  // the neutral note follows the formula
  const s2 = effective({ ...clone(DEFAULTS), x_calme: { unknown: 0.2 } }, hh);
  assert.equal(score({ ...base, custom: { x_calme: null } }, s2).subs.x_calme.sub, 0.2);
});

test('a cut only on a known unfavourable answer', () => {
  const hh = household([crit('x_calme', { label: 'Calme' }, { cut: true }), crit('x_bruit', { label: 'Bruit' }, { polarity: 'bad', cut: true }),
    crit('x_lumiere', { label: 'Lumière' }, { answer: 'scale', cut: true })]);
  const s = effective(DEFAULTS, hh), base = { ...corpus().find(l => !score(l, effective(DEFAULTS, household())).cut) };
  const cutsOf = c => score({ ...base, custom: c }, s).cuts;
  assert.deepEqual(cutsOf({}), []);
  assert.deepEqual(cutsOf({ x_calme: null, x_bruit: null, x_lumiere: null }), []);
  assert.deepEqual(cutsOf({ x_calme: 1, x_bruit: 0, x_lumiere: 0.5 }), []);
  assert.deepEqual(cutsOf({ x_calme: 0 }), ['Calme : non']);
  assert.deepEqual(cutsOf({ x_bruit: 1 }), ['Bruit : oui']);
  assert.deepEqual(cutsOf({ x_lumiere: 0.1 }), ['Lumière : 10 % < 25 %']);
  // a cut turned off in the formula: nothing
  const off = effective({ ...clone(DEFAULTS), cuts: { ...clone(DEFAULTS.cuts), x_calme: { on: false } } }, hh);
  assert.deepEqual(score({ ...base, custom: { x_calme: 0 } }, off).cuts, []);
});

test('an unavailable or disabled criterion leaves the effective formula; the stored one stays intact', () => {
  const saved = { ...clone(DEFAULTS), weights: { ...clone(DEFAULTS.weights), x_calme: 9 }, cuts: { ...clone(DEFAULTS.cuts), x_calme: { on: true } }, x_calme: { unknown: 0.3 } };
  const before = JSON.stringify(saved);
  const gone = household([crit('x_calme', { label: 'Calme', available: false }, { unavailable_reason: 'enrich_disabled' })]);
  const s = effective(saved, gone), l = { ...corpus()[0], custom: { x_calme: 0 } };
  assert.deepEqual(s._custom, []); assert.equal(criteriaOf(s).some(([k]) => k === 'x_calme'), false);
  assert.equal(s.cuts.x_calme.on, false);
  const r = score(l, s);
  assert.equal(r.lines.some(x => x.key === 'x_calme'), false); assert.deepEqual(r.cuts.filter(c => c.startsWith('Calme')), []); assert.deepEqual(r.unrated, []);
  assert.equal(JSON.stringify(saved), before);
  const disabled = effective(saved, household([crit('x_calme', { label: 'Calme', enabled: false })]));
  assert.deepEqual(disabled._custom, []);
  // back on: the formula as it was
  const back = effective(saved, household([crit('x_calme', { label: 'Calme' })]));
  assert.equal(back.weights.x_calme, 9); assert.deepEqual(back.cuts.x_calme, { on: true }); assert.deepEqual(back.x_calme, { unknown: 0.3 });
  assert.deepEqual(score(l, back).cuts.filter(c => c.startsWith('Calme')), ['Calme : non']);
  // an archived criterion's keys survive mergeSettings
  assert.equal(mergeSettings(saved).weights.x_calme, 9);
  // cutDefs lists it greyed with the reason of §11.1.7
  const [cd] = custom.cutDefs(gone);
  assert.equal(cd.available, false); assert.match(cd.reason, /enrichissement par modèle est désactivé/);
});

test('filters, comparison, cut texts and questions', () => {
  const hh = household([crit('x_calme', { label: 'Calme' }), crit('x_bruit', { label: 'Bruit' }, { polarity: 'bad', answer: 'tri' }),
    crit('x_off', { label: 'Éteint', enabled: false })]);
  const [fc, fb] = custom.filterDefs(hh);
  assert.equal(custom.filterDefs(hh).length, 2);
  assert.deepEqual(fc.options.map(o => o[0]), ['yes', 'no', 'unknown']);
  const yes = { custom: { x_calme: 1, x_bruit: 1 } }, no = { custom: { x_calme: 0 } }, unk = { custom: { x_calme: null } }, none = {};
  assert.deepEqual([yes, no, unk, none].map(l => fc.test(l, 'yes')), [true, false, false, false]);
  assert.deepEqual([yes, no, unk, none].map(l => fc.test(l, 'no')), [false, true, false, false]);
  assert.deepEqual([yes, no, unk, none].map(l => fc.test(l, 'unknown')), [false, false, true, true]);
  assert.equal(fc.test(none, ''), true);
  assert.deepEqual([yes, no, unk, none].map(fc.sortValue), [1, 0, null, null]);
  assert.equal(fb.sortValue(yes), 0);
  const rows = custom.compareRows(hh);
  assert.deepEqual(rows.map(r => r.key), ['x_calme', 'x_bruit']);
  const withDet = { custom: { x_calme: 1 }, custom_detail: { x_calme: { evidence: 'au calme' } } };
  assert.deepEqual(rows[0].value(withDet), { text: 'oui', note: 1, evidence: 'au calme', unknown: false, missing: false });
  assert.equal(rows[0].value(none).missing, true); assert.equal(rows[0].value(none).text, 'non évalué');
  assert.equal(rows[0].value(unk).unknown, true);
  assert.equal(custom.cutText('x_calme', hh), "Calme : écarter les annonces où ce n'est pas le cas");
  assert.equal(custom.cutText('x_bruit', hh), "Bruit : écarter les annonces où c'est le cas");
  assert.equal(custom.cutText('x_autre', hh), null);
  assert.equal(custom.cutDefs(hh).length, 3);
  const qs = custom.questionDefs(hh);
  assert.deepEqual(qs.map(q => q.id), ['x_calme', 'x_bruit', 'x_off']);
  assert.equal(qs[0].phrase, 'Phrase de x_calme'); assert.equal(qs[1].polarity, 'bad');
});

test('questions: a custom criterion has its row and item; situation weighs it by polarity', () => {
  const list = [crit('x_calme', { label: 'Calme' }), crit('x_bruit', { label: 'Bruit' }, { polarity: 'bad' })];
  setCustomCriteria(list);
  assert.ok(rowOf('x_calme'));
  const s = effective(DEFAULTS, household(list));
  const good = situation({ crit: 'x_calme', a: { custom: { x_calme: 0 } }, b: { custom: { x_calme: 1 } } }, s);
  assert.deepEqual([good.a, good.b], [0, 1]);
  const bad = situation({ crit: 'x_bruit', a: { custom: { x_bruit: 1 } }, b: { custom: { x_bruit: 0 } } }, s);
  assert.deepEqual([bad.a, bad.b], [0, 1]);
  // with a formula that carries no custom criterion (DEFAULTS) the known polarity still applies
  assert.equal(situation({ crit: 'x_bruit', a: { custom: { x_bruit: 1 } }, b: { custom: { x_bruit: 0 } } }).delta, 1);
  setCustomCriteria([]);
  assert.equal(rowOf('x_calme'), null);
});

test('suggestMethod: a method without model when the phrase allows it', () => {
  const m = p => custom.suggestMethod(p);
  assert.deepEqual(m('À 10 min à pied d\'une boulangerie').spec, { category: 'bakery', max_walk_min: 10 });
  assert.equal(m('Une pharmacie à moins de 5 minutes').spec.max_walk_min, 5);
  assert.equal(m('Pas au rez-de-chaussée').spec.op, '>=');
  assert.deepEqual(m('Au rez-de-chaussée').spec, { path: 'floor', op: '==', value: 0 });
  assert.deepEqual(m('DPE C ou mieux').spec, { path: 'dpe', op: '<=', value: 'C' });
  assert.equal(m('Un bon DPE').answer, 'scale');
  assert.deepEqual(m('Immeuble construit après 1990').spec, { path: 'year_built', op: '>=', value: 1990 });
  assert.deepEqual(m('Avec ascenseur').spec, { path: 'elevator', op: '==', value: true });
  assert.deepEqual(m('Sans balcon').spec, { path: 'balcony', op: '==', value: false });
  assert.equal(m('Cuisine fermée').spec.path, 'sheet.kitchen_layout');
  assert.match(m('Avec ascenseur').text, /^Ce critère peut être calculé sans modèle : /);
  const school = m('Une école à moins de 10 minutes');
  assert.equal(school.method, 'model'); assert.match(school.text, /d'après le texte de l'annonce, pas d'après une carte/);
  assert.deepEqual(m('Le quartier est calme le soir'), { method: 'model', spec: {}, answer: 'tri', text: null });
  assert.equal(m('').method, 'model');
});

test('setCustomCriteria: rows and items rebuilt on each call; the cut worded by polarity and answer', () => {
  const ids = [...ITEM_IDS], fam = JSON.stringify(FAMILIES);
  const list = [crit('x_calme', { label: 'Calme' }), crit('x_bruit', { label: 'Bruit', group: 'Quartier' }, { polarity: 'bad' }),
    crit('x_lumiere', { label: 'Lumière', group: 'Prix' }, { answer: 'scale' })];
  setCustomCriteria(list);
  setCustomCriteria(list);                                                     // twice: still one row each
  assert.deepEqual(ITEM_IDS.filter(i => i.startsWith('x_')), ['x_calme', 'x_bruit', 'x_lumiere']);
  assert.equal(rowOf('x_calme').group, 'Logement'); assert.equal(rowOf('x_bruit').group, 'Quartier');
  assert.equal(rowOf('x_lumiere').group, 'Logement');                          // Prix: asked under Logement
  assert.equal(rowOf('x_calme').desc(), 'Phrase de x_calme'); assert.equal(rowOf('x_calme').label(), 'Calme');
  assert.equal(rowOf('x_calme').must.text, "Écarter les annonces où ce n'est pas le cas");
  assert.equal(rowOf('x_bruit').must.text, "Écarter les annonces où c'est le cas");
  assert.equal(rowOf('x_lumiere').must.text, 'Écarter les annonces trop mal notées sur ce point');
  assert.deepEqual([itemOf('x_calme').a, itemOf('x_calme').b], [{ custom: { x_calme: 0 } }, { custom: { x_calme: 1 } }]);
  assert.deepEqual([itemOf('x_bruit').a, itemOf('x_bruit').b], [{ custom: { x_bruit: 1 } }, { custom: { x_bruit: 0 } }]);
  assert.equal(itemOf('x_bruit').vs(), 'le cas'); assert.deepEqual(itemsOf('x_calme').map(i => i.id), ['x_calme']);
  // an entry that is not a custom criterion (no x_ id) gets nothing; a hostile label stays plain text
  setCustomCriteria([...list, { ...crit('x_calme'), id: 'cost' }, crit('x_html', { label: '<b>Vue</b>' })]);
  assert.equal(rowOf('cost'), null); assert.equal(rowOf('x_html').label(), '<b>Vue</b>');
  setCustomCriteria([]);
  assert.deepEqual(ITEM_IDS, ids); assert.equal(JSON.stringify(FAMILIES), fam); assert.equal(itemOf('x_calme'), null);
});

test('hiddenQuestions: the questions of a custom criterion off or unavailable are not asked', () => {
  const list = [crit('x_calme', { label: 'Calme' }), crit('x_vue', { label: 'Vue', enabled: false }),
    crit('x_vis', { label: 'Vis-à-vis', available: false }, { unavailable_reason: 'enrich_disabled' })];
  setCustomCriteria(list);
  const hidden = hiddenQuestions(household(list).criteria, [DRIVE_D, TRANSIT_D]);
  assert.equal(hidden.has('x_calme'), false);
  for (const id of ['x_vue', 'x_vis']) assert.ok(hidden.has(id), id);
  assert.equal(hidden.has('c_drive'), false);
  const noSeed = hiddenQuestions(household(list).criteria, []);                // no seed destination scored
  assert.ok(noSeed.has('c_drive') && noSeed.has('c_paris') && noSeed.has('x_vue'));
  assert.equal(hiddenQuestions(null).size, 0);
  setCustomCriteria([]);
});

// ---- lot K: answer types, modes, criteria written on the server (docs/ARCHITECTURE-K.md §12.2.7) -----------------
const SEJOUR = ['x_sejour', { label: 'Grand séjour' }, { answer: 'number', unit: 'm²', curve: { zero: 18, full: 30, unknown: 0.4 }, origin: 'disk', path: 'criteria/sejour' }];
const SOL_VALUES = { parquet: 1, carrelage: 0.4, moquette: 0.2, autre: 0.5 };
const SOL = ['x_sol', { label: 'Sol' }, { answer: 'enum', values: SOL_VALUES, origin: 'disk' }];
const quiet = () => corpus().find(l => { const r = score(l, effective(DEFAULTS, household())); return !r.cut && r.score < 60; });

test('number: the default curve of criterion.toml, then the member\'s line and points; null is its unknown note', () => {
  const hh = household([crit(...SEJOUR)]);
  const s = effective(DEFAULTS, hh), base = quiet();
  assert.deepEqual(s.x_sejour, { unknown: 0.4, zero: 18, full: 30, curve: null });
  assert.deepEqual(s.cuts.x_sejour, { on: false, min: 0.25 }); assert.equal(s.weights.x_sejour, 4);
  assert.deepEqual(s._custom, [{ id: 'x_sejour', label: 'Grand séjour', group: 'Logement', answer: 'number', polarity: 'good', unit: 'm²', curve: { zero: 18, full: 30, unknown: 0.4 } }]);
  const sub = (v, f = s) => score({ ...base, custom: { x_sejour: v } }, f).subs.x_sejour;
  near(sub({ n: 24 }).sub, 0.5); assert.equal(sub({ n: 24 }).raw, '24 m²'); assert.equal(sub({ n: 23.46 }).raw, '23,5 m²');
  assert.equal(sub({ n: 10 }).sub, 0); assert.equal(sub({ n: 40 }).sub, 1); assert.equal(sub({ n: 24 }).value, 24);
  assert.equal(sub(null).sub, 0.4); assert.equal(sub(null).unknown, true); assert.equal(sub({ n: null }).unknown, true);
  const line = score({ ...base, custom: { x_sejour: { n: 24 } } }, s).lines.find(x => x.key === 'x_sejour');
  assert.equal(line.weight, 4); near(line.sub, 0.5);
  // the member's straight line, then the member's points (curve), over the default
  const mine = effective({ ...clone(DEFAULTS), x_sejour: { zero: 20, full: 25 } }, hh);
  near(sub({ n: 24 }, mine).sub, 0.8); assert.equal(sub({ n: 26 }, mine).sub, 1);
  const pts = effective({ ...clone(DEFAULTS), x_sejour: { curve: [[15, 0], [20, 0.5], [30, 1]], unknown: 0.1 } }, hh);
  near(sub({ n: 25 }, pts).sub, 0.75); assert.equal(sub(null, pts).sub, 0.1);
  // a falling curve (zero > full), and polarity bad inverts
  const fall = household([crit('x_bruit', { label: 'Bruit' }, { answer: 'number', unit: 'dB', curve: { zero: 70, full: 40 } })]);
  near(score({ ...base, custom: { x_bruit: { n: 50 } } }, effective(DEFAULTS, fall)).subs.x_bruit.sub, 2 / 3);
  const bad = household([crit(SEJOUR[0], SEJOUR[1], { ...SEJOUR[2], polarity: 'bad' })]);
  near(score({ ...base, custom: { x_sejour: { n: 21 } } }, effective(DEFAULTS, bad)).subs.x_sejour.sub, 0.75);
});

test('enum: the notes of criterion.toml, then the member\'s; a value without a note is unknown; bad inverts', () => {
  const hh = household([crit(...SOL)]);
  const s = effective(DEFAULTS, hh), base = quiet();
  assert.deepEqual(s.x_sol, { unknown: 0.5, notes: SOL_VALUES }); assert.deepEqual(s.cuts.x_sol, { on: false });
  const sub = (v, f = s) => score({ ...base, custom: { x_sol: v } }, f).subs.x_sol;
  assert.equal(sub({ c: 'carrelage' }).sub, 0.4); assert.equal(sub({ c: 'carrelage' }).raw, 'carrelage'); assert.equal(sub({ c: 'parquet' }).sub, 1);
  const beton = sub({ c: 'beton_cire' });
  assert.equal(beton.sub, 0.5); assert.equal(beton.unknown, true); assert.equal(beton.raw, 'beton cire');
  assert.equal(sub(null).unknown, true); assert.equal(sub(null).raw, "l'annonce ne le dit pas");
  const mine = effective({ ...clone(DEFAULTS), x_sol: { notes: { carrelage: 0.9 }, unknown: 0.3 } }, hh);
  assert.equal(sub({ c: 'carrelage' }, mine).sub, 0.9); assert.equal(sub({ c: 'moquette' }, mine).sub, 0.2); assert.equal(sub(null, mine).sub, 0.3);
  const bad = effective(DEFAULTS, household([crit(SOL[0], SOL[1], { ...SOL[2], polarity: 'bad' })]));
  near(sub({ c: 'carrelage' }, bad).sub, 0.6);
});

test('like: its points on top of the note, the weights and the lines untouched', () => {
  const like = crit('x_vue', { label: 'Vue dégagée' }, { mode: 'like', origin: 'disk' });
  const hh = household([like]), plain = effective(DEFAULTS, household());
  const s0 = effective(DEFAULTS, hh);
  assert.equal('x_vue' in s0.weights, false); assert.equal(s0.likes.x_vue, 0); assert.equal(criteriaOf(s0).some(([k]) => k === 'x_vue'), false);
  assert.deepEqual(s0._custom, [{ id: 'x_vue', label: 'Vue dégagée', group: 'Logement', answer: 'tri', polarity: 'good', mode: 'like' }]);
  const s = effective({ ...clone(DEFAULTS), likes: { ...clone(DEFAULTS.likes), x_vue: 12 } }, hh);
  assert.equal(mergeSettings({ likes: { x_vue: 12 } }).likes.x_vue, 12);              // kept by mergeSettings (K0)
  const base = quiet(), r0 = score(base, plain);
  const r1 = score({ ...base, custom: { x_vue: 1 } }, s);
  assert.equal(r1.base, r0.base); assert.deepEqual(r1.lines.map(x => [x.key, x.weight]), r0.lines.map(x => [x.key, x.weight]));
  assert.deepEqual(r1.likes.filter(x => x.key === 'x_vue'), [{ key: 'x_vue', label: 'Vue dégagée', points: 12 }]);
  near(r1.score, r0.score + 12);
  for (const v of [0, null, 0.2]) assert.deepEqual(score({ ...base, custom: { x_vue: v } }, s).likes, r0.likes, String(v));
  assert.deepEqual(score(base, s).likes, r0.likes);                                     // not evaluated: nothing
  assert.deepEqual(custom.likes({ custom: { x_vue: 1 } }, { ...s, likes: { x_vue: -80 } }), [{ key: 'x_vue', label: 'Vue dégagée', points: -30 }]);
  assert.deepEqual(custom.likes({ custom: { x_vue: 1 } }, plain), []);                  // a formula without the criterion
  // a line of the likes track in the questions, no weighted row
  assert.equal(custom.questionDefs(hh)[0].mode, 'like');
  setCustomCriteria([like]);
  assert.ok(FEATURES.some(f => f.id === 'x_vue')); assert.equal(rowOf('x_vue'), null);
  setCustomCriteria([]);
  assert.equal(FEATURES.some(f => f.id === 'x_vue'), false);
});

test('info: outside the note (no weight, no line, no points, no cut), still a filter, a sort and a comparison row', () => {
  const sol = crit(SOL[0], SOL[1], { ...SOL[2], mode: 'info', cut: true });
  const hh = household([sol]), plain = effective(DEFAULTS, household());
  const saved = { ...clone(DEFAULTS), cuts: { ...clone(DEFAULTS.cuts), x_sol: { on: true } }, weights: { ...clone(DEFAULTS.weights) } };
  const s = effective(saved, hh), base = quiet();
  assert.equal('x_sol' in s.weights, false); assert.equal(criteriaOf(s).some(([k]) => k === 'x_sol'), false);
  for (const v of [{ c: 'moquette' }, { c: 'parquet' }, null]) {
    const r = score({ ...base, custom: { x_sol: v } }, effective({ ...saved, x_sol: { notes: { moquette: 0 } } }, hh)), r0 = score(base, plain);
    assert.equal(r.score, r0.score); assert.equal(r.base, r0.base); assert.deepEqual(r.cuts, r0.cuts); assert.deepEqual(r.likes, r0.likes);
    assert.equal(r.lines.some(x => x.key === 'x_sol'), false);
    assert.equal(r.subs.x_sol.mode, 'info');
  }
  assert.equal(score({ ...base, custom: { x_sol: { c: 'parquet' } } }, s).subs.x_sol.raw, 'parquet');
  assert.deepEqual(custom.filterDefs(hh).map(d => [d.key, d.kind, d.mode]), [['x_sol', 'multi', 'info']]);
  assert.deepEqual(custom.compareRows(hh)[0].value({ custom: { x_sol: { c: 'parquet' } } }), { text: 'parquet', note: 1, evidence: '', unknown: false, missing: false });
  assert.deepEqual(custom.cutDefs(hh), []); assert.equal(custom.cutText('x_sol', hh), null);
  assert.deepEqual(custom.questionDefs(hh), []);
  assert.deepEqual(score(base, s).unrated, [{ key: 'x_sol', label: 'Sol' }]);
});

test('cuts only on a known value: tri and enum at note 0, scale and number under their minimal note', () => {
  const hh = household([crit(SEJOUR[0], SEJOUR[1], { ...SEJOUR[2], cut: true }), crit(SOL[0], SOL[1], { ...SOL[2], cut: true }),
    crit('x_bureau', { label: 'Bureau' }, { cut: true, origin: 'disk' })]);
  const s = effective({ ...clone(DEFAULTS), x_sol: { notes: { moquette: 0 } } }, hh), base = quiet();
  const cutsOf = c => score({ ...base, custom: c }, s).cuts;
  assert.deepEqual(cutsOf({}), []);
  assert.deepEqual(cutsOf({ x_sejour: null, x_sol: null, x_bureau: null }), []);
  assert.deepEqual(cutsOf({ x_sejour: { n: null }, x_sol: { c: 'inconnue' } }), []);
  assert.deepEqual(cutsOf({ x_sejour: { n: 29 }, x_sol: { c: 'carrelage' }, x_bureau: 1 }), []);
  assert.deepEqual(cutsOf({ x_sejour: { n: 19 } }), ['Grand séjour : 19 m² (note 8 % < 25 %)']);
  assert.deepEqual(cutsOf({ x_sol: { c: 'moquette' } }), ['Sol : moquette']);
  assert.deepEqual(cutsOf({ x_bureau: 0 }), ['Bureau : non']);
  // the member's minimal note, and a cut turned off
  const strict = effective({ ...clone(DEFAULTS), cuts: { ...clone(DEFAULTS.cuts), x_sejour: { on: true, min: 0.6 }, x_sol: { on: false } }, x_sol: { notes: { moquette: 0 } } }, hh);
  assert.deepEqual(score({ ...base, custom: { x_sejour: { n: 24 }, x_sol: { c: 'moquette' } } }, strict).cuts, ['Grand séjour : 24 m² (note 50 % < 60 %)']);
  // polarity bad: a tri criterion cuts on yes, an enum on the value noted 1
  const bad = household([crit(SOL[0], SOL[1], { ...SOL[2], cut: true, polarity: 'bad' }), crit('x_vis', { label: 'Vis-à-vis' }, { cut: true, polarity: 'bad' })]);
  const sb = effective(DEFAULTS, bad);
  assert.deepEqual(score({ ...base, custom: { x_sol: { c: 'parquet' }, x_vis: 1 } }, sb).cuts, ['Sol : parquet', 'Vis-à-vis : oui']);
  assert.deepEqual(score({ ...base, custom: { x_sol: { c: 'moquette' }, x_vis: 0 } }, sb).cuts, []);
  // the panel's cuts and their words
  assert.deepEqual(custom.cutDefs(hh).map(d => [d.key, d.scale, d.min]), [['x_sejour', true, 0.25], ['x_sol', false, null], ['x_bureau', false, null]]);
  assert.equal(custom.cutText('x_sejour', hh), 'Grand séjour : écarter les annonces trop mal notées sur ce point');
  assert.equal(custom.cutText('x_sol', hh), 'Sol : écarter les annonces dont la valeur a la note 0');
});

test('household criteria never evaluated on a listing: the notes of the household without them', () => {
  const hh = household([crit(...SEJOUR), crit(...SOL), crit('x_vue', { label: 'Vue' }, { mode: 'like' }), crit('x_info', { label: 'Info' }, { mode: 'info' })]);
  const fs = corpusFormulas(), plain = household();
  for (const l of corpus().slice(0, 60)) for (const f of fs.slice(0, 3)) {
    const r0 = score(l, effective(f, plain)), r1 = score(l, effective(f, hh));
    assert.equal(r1.score, r0.score); assert.equal(r1.base, r0.base); assert.deepEqual(r1.cuts, r0.cuts);
    assert.equal(r1.unrated.length, 4);
  }
});

test('filterDefs: three states for tri, a slider for scale and number, multiple choice for enum', () => {
  const hh = household([crit('x_calme', { label: 'Calme' }), crit('x_lum', { label: 'Lumière' }, { answer: 'scale' }), crit(...SEJOUR), crit(...SOL)]);
  const [tri, scale, num, en] = custom.filterDefs(hh);
  assert.deepEqual([tri.kind, scale.kind, num.kind, en.kind], ['tri', 'range', 'range', 'multi']);
  assert.deepEqual(tri.options.map(o => o[0]), ['yes', 'no', 'unknown']);
  // scale: in %, and still the three states of lot H
  assert.deepEqual([scale.min, scale.max, scale.step, scale.unit], [0, 100, 5, '%']);
  const lum = v => ({ custom: { x_lum: v } });
  assert.deepEqual([lum(0.8), lum(0.3), lum(null), {}].map(l => scale.test(l, { min: 50 })), [true, false, false, false]);
  assert.deepEqual([lum(0.8), lum(0.3), lum(null), {}].map(l => scale.test(l, 'yes')), [true, false, false, false]);
  assert.equal(scale.word({ min: 50, max: 80 }), 'de 50 % à 80 %');
  // number: in its unit, bounds from the curve and the listings
  assert.deepEqual([num.min, num.max, num.unit, num.step], [18, 30, 'm²', 1]);
  const sj = v => ({ custom: { x_sejour: v } });
  assert.deepEqual([sj({ n: 25 }), sj({ n: 15 }), sj(null), {}].map(l => num.test(l, { min: 20, max: 28 })), [true, false, false, false]);
  assert.deepEqual([sj({ n: 25 }), sj(null), {}].map(l => num.test(l, 'unknown')), [false, true, true]);
  assert.equal(num.test(sj(null), null), true); assert.equal(num.test({}, { min: null, max: null }), true);
  assert.deepEqual(num.normalize({ min: 30, max: 20 }), { min: 20, max: 30 }); assert.equal(num.normalize({ min: 'x' }), null);
  assert.equal(num.normalize('yes'), null); assert.equal(num.word({ min: 20 }), 'au moins 20 m²'); assert.equal(num.word({ max: 22.5 }), 'au plus 22,5 m²');
  assert.deepEqual(num.bounds([sj({ n: 42 }), { l: sj({ n: 12 }) }, sj(null)]), [12, 42]);
  assert.equal(num.valueOf(sj({ n: 25 })), 25); near(num.sortValue(sj({ n: 24 })), 0.5);
  near(num.sortValue(sj({ n: 24 }), effective({ ...clone(DEFAULTS), x_sejour: { zero: 20, full: 25 } }, hh)), 0.8);
  assert.equal(num.sortValue(sj(null)), null);
  // enum: the choices, and unknown
  assert.deepEqual(en.options.map(o => o[0]), ['parquet', 'carrelage', 'moquette', 'autre', 'unknown']);
  const so = v => ({ custom: { x_sol: v } });
  assert.deepEqual([so({ c: 'parquet' }), so({ c: 'moquette' }), so(null), {}].map(l => en.test(l, ['parquet', 'unknown'])), [true, false, true, true]);
  assert.equal(en.test(so({ c: 'moquette' }), 'moquette'), true); assert.equal(en.test(so({ c: 'moquette' }), []), true);
  assert.deepEqual(en.normalize(['parquet', 'beton', 'parquet', 3]), ['parquet']); assert.equal(en.normalize(['beton']), null);
  assert.equal(en.word(['parquet', 'unknown']), 'parquet ou inconnu ou non évalué'); assert.equal(en.sortValue(so({ c: 'carrelage' })), 0.4);
});

test('compareRows: one row per criterion, its value in words and the evidence of its questions', () => {
  const hh = household([crit(...SEJOUR), crit(...SOL), crit('x_vue', { label: 'Vue' }, { mode: 'like' })]);
  const [num, en, like] = custom.compareRows(hh);
  assert.deepEqual([num.key, en.key, like.key, like.mode], ['x_sejour', 'x_sol', 'x_vue', 'like']);
  const l = { custom: { x_sejour: { n: 24 }, x_sol: { c: 'beton' }, x_vue: 1 },
    custom_detail: { x_sejour: { evidence: '', answers: [{ id: 'a', evidence: 'séjour de 24 m²' }, { id: 'b', evidence: ' plan ' }, { id: 'c' }] } } };
  assert.deepEqual(num.value(l), { text: '24 m²', note: 0.5, evidence: 'séjour de 24 m² ; plan', unknown: false, missing: false });
  near(num.value(l, effective({ ...clone(DEFAULTS), x_sejour: { zero: 20, full: 25 } }, hh)).note, 0.8);
  assert.deepEqual(en.value(l), { text: 'beton', note: null, evidence: '', unknown: true, missing: false });
  assert.deepEqual(like.value(l).text, 'oui');
  assert.equal(num.value({ custom: { x_sejour: null } }).text, "l'annonce ne le dit pas"); assert.equal(num.value({}).missing, true);
});

test('publications of one flat: custom completed key by key, except a criterion of [merge].publications = "none"', () => {
  const hh = household([crit('x_a', {}, { merge: { publications: 'none' } }), crit('x_b'), crit('x_c')]);
  const prim = { x_a: null, x_b: 1 }, other = { x_a: { n: 3 }, x_b: 0, x_c: null, x_d: 0.2 }, third = { x_c: 0.5 };
  assert.deepEqual(custom.mergePublications([prim, other, third], hh), { x_a: null, x_b: 1, x_c: 0.5, x_d: 0.2 });
  assert.deepEqual(custom.mergePublications([prim, other, third], null), { x_a: { n: 3 }, x_b: 1, x_c: 0.5, x_d: 0.2 });
  assert.deepEqual(custom.mergePublications([undefined, other], hh), { x_b: 0, x_c: null, x_d: 0.2 });
  assert.equal(custom.mergePublications([undefined, undefined], hh), undefined);
  assert.deepEqual(prim, { x_a: null, x_b: 1 });                                      // the members are not modified
  const l = { key: 'k' };
  assert.equal(custom.fillCustom(l, [{}, {}], hh), l); assert.equal('custom' in l, false);
  custom.fillCustom(l, [{ custom: { x_b: null } }, { custom: { x_b: 1 } }], hh);
  assert.deepEqual(l.custom, { x_b: 1 });
});

test('registry entries of the disk origin: read flat, a bad curve or bad notes cleaned', () => {
  const d = custom.info(crit('x_s', { label: 'S' }, { answer: 'number', origin: 'disk', mode: 'nonsense', curve: { zero: 5, full: 5 }, unit: 3, path: 'criteria/s', error: 'criterion.toml: label manquant' }));
  assert.deepEqual([d.origin, d.mode, d.unit, d.curve, d.path, d.error], ['disk', 'weight', '', { zero: 5, full: 6, unknown: 0.5 }, 'criteria/s', 'criterion.toml: label manquant']);
  const e = custom.info(crit('x_e', {}, { answer: 'enum', values: { a: 2, b: -1, c: 'x' } }));
  assert.deepEqual(e.values, { a: 1, b: 0 }); assert.equal(e.origin, 'page'); assert.equal(e.merge, 'fill');
  assert.equal(custom.info(crit('x_t', {}, { answer: 'what' })).answer, 'tri');
});

// ---- the page's blocks, on a fake DOM without any markup parser ------------------------------------------------------
class FakeNode { constructor() { this.parentNode = null; } }
class FakeText extends FakeNode {
  constructor(t) { super(); this.data = String(t); }
  get textContent() { return this.data; }
}
class FakeElement extends FakeNode {
  constructor(tag) { super(); this.tagName = String(tag).toUpperCase(); this.attrs = new Map(); this.childNodes = []; this.listeners = {}; this.hidden = false; this.value = ''; this.checked = false; this.disabled = false; this.selected = false; }
  get className() { return this.attrs.get('class') || ''; }
  set className(v) { this.attrs.set('class', String(v)); }
  get id() { return this.attrs.get('id') || ''; }
  set id(v) { this.attrs.set('id', String(v)); }
  get title() { return this.attrs.get('title') || ''; }
  setAttribute(k, v) { this.attrs.set(String(k), String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  get children() { return this.childNodes.filter(n => n instanceof FakeElement); }
  get firstChild() { return this.childNodes[0] || null; }
  get isConnected() { return true; }
  append(...ns) { for (let n of ns) { if (!(n instanceof FakeNode)) n = new FakeText(n); n.parentNode = this; this.childNodes.push(n); } }
  replaceChildren(...ns) { this.childNodes = []; this.append(...ns.filter(n => n != null)); }
  get textContent() { return this.childNodes.map(n => n.textContent).join(''); }
  set textContent(v) { this.childNodes = []; if (v != null && v !== '') this.append(new FakeText(v)); }
  addEventListener(type, f) { (this.listeners[type] = this.listeners[type] || []).push(f); }
  focus() {}
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelectorAll(sel) { return sel === '*' ? this.all() : this.all().filter(e => sel.split(',').some(s => matches(e, s.trim()))); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
// "tag", ".class", "tag.class", "tag[attr=value]"
function matches(e, sel) {
  const m = /^([a-z0-9]*)((?:\.[\w-]+)*)(?:\[([\w-]+)(?:=([\w-]+))?\])?$/i.exec(sel);
  if (!m) return false;
  if (m[1] && e.tagName !== m[1].toUpperCase()) return false;
  const cls = e.className.split(/\s+/);
  if (m[2] && !m[2].split('.').filter(Boolean).every(c => cls.includes(c))) return false;
  if (m[3] && (e.getAttribute(m[3]) == null || (m[4] != null && e.getAttribute(m[3]) !== m[4]))) return false;
  return true;
}
function fakeDom() {
  const head = new FakeElement('head');
  globalThis.Node = FakeNode;
  globalThis.document = { head, createElement: t => new FakeElement(t), createTextNode: t => new FakeText(t),
    getElementById: id => head.all().find(e => e.id === id) || null };
  return head;
}
const ALLOWED = new Set(['SECTION', 'DIV', 'P', 'SPAN', 'UL', 'LI', 'SMALL', 'STRONG', 'CODE', 'H3', 'BUTTON']);
// No element but those the module makes, no attribute holding markup, the hostile text kept as text.
function noMarkup(root, hostile) {
  const els = [root, ...root.all()];
  assert.deepEqual(els.map(e => e.tagName).filter(t => !ALLOWED.has(t)), []);
  for (const e of els) for (const [k, v] of e.attrs) assert.doesNotMatch(v, /[<>]/, `${e.tagName}@${k}`);
  if (hostile) assert.ok(root.textContent.includes(hostile), 'the hostile text is shown as text');
}
const PWN = '<img src=x onerror=alert(1)>';

test('chips and detail: one line per criterion, its questions\' answers, hostile evidence and labels as text', () => {
  const head = fakeDom();
  const hh = household([crit(SEJOUR[0], { label: `Séjour ${PWN}` }, SEJOUR[2]), crit(SOL[0], SOL[1], { ...SOL[2], mode: 'info', asks: [{ id: 'sol', analyzer: 'photos', question: `Quel sol ? ${PWN}` }] }),
    crit('x_vue', { label: 'Vue' }, { mode: 'like' }), crit('x_cave', { label: 'Cave' })]);
  const s = effective({ ...clone(DEFAULTS), likes: { ...clone(DEFAULTS.likes), x_vue: -8 } }, hh);
  const l = { ...quiet(), custom: { x_sejour: { n: 31 }, x_sol: { c: 'parquet' }, x_vue: 1 },
    custom_detail: { x_sejour: { evidence: `séjour ${PWN} de 31 m²`, origin: 'disk', answers: [{ id: 'sejour', analyzer: 'field', known: true, value: 31, evidence: '' }] },
      x_sol: { evidence: '', origin: 'disk', answers: [{ id: 'sol', analyzer: 'photos', known: true, value: 'parquet', evidence: `photo 2 ${PWN}` }, { id: 'autre', analyzer: 'text', known: false, value: null }] } } };
  const r = score(l, s);
  const chips = customview.chips(l, r);
  assert.deepEqual(chips.children.map(c => [c.className, c.textContent]), [['badge good', `✓ séjour ${PWN}`], ['badge bad', '✗ vue'], ['badge cc-info', 'Sol : parquet']]);
  noMarkup(chips, PWN);
  const box = customview.detail(l, r, hh);
  const ps = box.children.filter(e => e.tagName === 'P');
  assert.deepEqual(ps.map(p => p.textContent), [`Séjour ${PWN} : 31 m²`, 'Sol : parquet (pour information)', 'Vue : oui (−8 points)', 'Cave : non évalué']);
  assert.equal(ps[0].title, '« séjour de 31 m² »');                                 // the hover: tags dropped
  assert.equal(ps[1].title, '« photo 2 »'); assert.equal(ps[3].className, 'dim');
  const lists = box.querySelectorAll('ul.cc-answers');
  assert.equal(lists.length, 2);
  assert.deepEqual(lists[0].children.map(li => li.textContent), ['sejour (donnée de l\'annonce) : 31']);
  assert.deepEqual(lists[1].children.map(li => li.textContent), [`Quel sol ? ${PWN} : parquet « photo 2 ${PWN} »`, "autre (texte de l'annonce) : inconnu"]);
  assert.equal(lists[1].children[1].className, 'dim');
  noMarkup(box, PWN);
  assert.ok(head.all().some(e => e.id === 'custom-css' && /\/css\/custom\.css$/.test(e.getAttribute('href'))));
  assert.equal(customview.chips(l, { subs: {} }), null); assert.equal(customview.detail(l, { lines: [], subs: {}, unrated: [] }), null);
});

test('Réglages: a criterion written on the server is listed read-only, with its folder', async () => {
  fakeDom();
  const page = crit('x_calme', { label: 'Calme' }, { method: 'keyword', method_text: 'mot-clé dans le texte', origin: 'page' });
  const disk = crit('x_bureau', { label: `Bureau ${PWN}` }, { origin: 'disk', mode: 'like', method: 'module', path: `/srv/criteria/bureau${PWN}`,
    phrase: `Une pièce fermée ${PWN}`, asks: [{ id: 'b', analyzer: 'text', question: `Un bureau ? ${PWN}` }], error: null });
  const broken = crit('x_sol', { label: 'Sol', enabled: false }, { origin: 'disk', answer: 'enum', values: SOL_VALUES, error: `criterion.toml : clé inconnue ${PWN}` });
  const calls = [];
  const api = async (method, path) => { calls.push([method, path]); return { status: 200, ok: true, data: { criteria: [page, disk, broken], limit: 8, enrich: true, revision: 3 } }; };
  const root = new FakeElement('section');
  customview.mountSettings(root, { api, me: { role: 'owner' } });
  for (let i = 0; i < 5; i++) await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(calls, [['GET', 'api/household/criteria/custom']]);
  const li = id => root.querySelector(`li[data-id=${id}]`);
  assert.deepEqual(li('x_calme').querySelectorAll('button').map(b => b.textContent), ['Modifier', 'Désactiver', 'Retirer']);
  for (const id of ['x_bureau', 'x_sol']) {
    assert.equal(li(id).querySelectorAll('button').length, 0, id);
    assert.ok(li(id).textContent.includes('défini sur le serveur'), id);
  }
  assert.ok(li('x_bureau').querySelector('code').textContent === `/srv/criteria/bureau${PWN}`);
  assert.ok(li('x_bureau').textContent.includes('des points en plus ou en moins'));
  assert.ok(li('x_sol').querySelector('.set-warn').textContent.includes('clé inconnue'));
  assert.ok(root.textContent.includes('8 critères actifs au plus (1 actuellement)'));
  assert.equal(root.querySelectorAll('button').filter(b => b.textContent === 'Ajouter un critère').length, 1);
  noMarkup(root, PWN);
});

test('custom.js and customview.js never write markup', () => {
  for (const f of ['custom.js', 'customview.js']) {
    const src = readFileSync(new URL(`../static/js/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/, f);
  }
});
