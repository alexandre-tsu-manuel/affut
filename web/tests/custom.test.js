// Lot H, sub-lot H1 (docs/ARCHITECTURE-H.md §11.1.4, §11.5): the custom criteria in the formula and the notes.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { effective, mergeSettings, score, criteriaOf, DEFAULTS, clone } from '../static/js/scoring.js';
import * as custom from '../static/js/custom.js';
import { situation, setCustomCriteria, rowOf, itemOf, itemsOf, hiddenQuestions, ITEM_IDS, FAMILIES } from '../static/js/questions.js';
import { listings as corpus, formulas as corpusFormulas } from './scoring_corpus.mjs';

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
  const snap = JSON.parse(readFileSync(new URL('./data/scoring-v5.json', import.meta.url), 'utf8'));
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
