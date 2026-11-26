// Contract of the criteria registry (docs/ARCHITECTURE.md §7): every weight_key, cut, question and like of
// app/appart/data/criteria.json exists in scoring.js and questions.js, and none of those two files is an orphan.
// The seed's destinations (`drive`, `paris`) are criteria of kind "destination", generated, not in the registry.
// Lot K (docs/ARCHITECTURE-K.md §12.4.1, §12.4.2): the page no longer has the first household's tastes, and the registry
// loses them in the sub-lot KR1 (backend). Until then the registry may list criteria, cuts, questions and likes the page
// does not have: the page side is checked strictly (nothing of the page outside the registry), the registry side is
// checked strictly for every criterion the page knows, and the rest is listed by a `todo` test that passes once the
// registry is stripped.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DEFAULTS, CRITERIA, effective, isOff } from '../static/js/scoring.js';
import * as Q from '../static/js/questions.js';

const REG = JSON.parse(readFileSync(new URL('../../app/appart/data/criteria.json', import.meta.url), 'utf8')).criteria;
const SEED_DESTS = ['drive', 'paris'];
const DEST_QUESTIONS = ['c_drive', 'c_paris', 'p_paris', 'paris_walk'];
const all = f => REG.flatMap(c => c[f] || []);
const PAGE_QUESTIONS = new Set([...Q.ROWS.map(r => r.id), ...Q.ITEMS.map(i => i.id)]);
// a criterion of the registry the page has every part of: its weight, its cuts, its questions and its likes
const known = c => (!c.weight_key || c.weight_key in DEFAULTS.weights) && (c.cuts || []).every(k => k in DEFAULTS.cuts)
  && (c.questions || []).every(q => PAGE_QUESTIONS.has(q)) && (c.likes || []).every(k => k in DEFAULTS.likes);
const KNOWN = REG.filter(known), UNKNOWN = REG.filter(c => !known(c));
const allOf = (rows, f) => rows.flatMap(c => c[f] || []);

test('the registry: stable ids, known kinds and groups, no destination inside', () => {
  const ids = REG.map(c => c.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const c of REG) {
    assert.match(c.id, /^[a-z][a-z0-9_]*$/); assert.ok(!c.id.startsWith('d_'), c.id);
    assert.ok(['base', 'optional'].includes(c.kind), c.id);
    assert.ok(!SEED_DESTS.includes(c.id), c.id);
    if (c.parent) assert.ok(ids.includes(c.parent) && REG.find(p => p.id === c.parent).weight_key, `${c.id}: parent ${c.parent}`);
    for (const r of c.requires || []) assert.ok(['enrich', 'routing', 'journeys', 'context'].includes(r), `${c.id}: ${r}`);
  }
  // a cut, a question or a like belongs to one criterion only
  for (const f of ['cuts', 'questions', 'likes']) { const xs = all(f); assert.equal(new Set(xs).size, xs.length, f); }
});

test('weight keys: every one the page knows is a criterion of scoring.js, every criterion of scoring.js is a weight key or a destination', () => {
  const keys = REG.map(c => c.weight_key).filter(Boolean), crit = CRITERIA.map(c => c[0]);
  for (const k of KNOWN.map(c => c.weight_key).filter(Boolean)) { assert.ok(crit.includes(k), k); assert.ok(k in DEFAULTS.weights, k); }
  for (const k of crit) assert.ok(keys.includes(k) || SEED_DESTS.includes(k), `orphan weight ${k}`);
  for (const k of Object.keys(DEFAULTS.weights)) assert.ok(keys.includes(k) || SEED_DESTS.includes(k), `orphan default weight ${k}`);
  // the base lines the page scores are all in the registry
  for (const k of ['cost', 'surface', 'outdoor', 'safety', 'supermarket', 'pharmacy', 'parking', 'capped']) assert.ok(keys.includes(k), k);
});

test('cuts: every cut of the registry the page knows is a cut of the defaults, and no cut of the defaults is an orphan', () => {
  const cuts = all('cuts');
  for (const k of allOf(KNOWN, 'cuts')) assert.ok(k in DEFAULTS.cuts, k);
  for (const k of Object.keys(DEFAULTS.cuts)) assert.ok(cuts.includes(k) || SEED_DESTS.includes(k), `orphan cut ${k}`);
});

test('questions and likes: every one of a known criterion exists in questions.js, and every question there belongs to a criterion or a destination', () => {
  const qs = all('questions'), likes = all('likes');
  for (const q of allOf(KNOWN, 'questions')) assert.ok(PAGE_QUESTIONS.has(q), `unknown question ${q}`);
  for (const id of PAGE_QUESTIONS) assert.ok(qs.includes(id) || DEST_QUESTIONS.includes(id), `orphan question ${id}`);
  const feats = Q.FEATURES.map(f => f.id);
  for (const k of likes.filter(x => feats.includes(x) || x in DEFAULTS.likes)) { assert.ok(feats.includes(k), `unknown like ${k}`); assert.ok(k in DEFAULTS.likes, k); }
  for (const k of feats) assert.ok(likes.includes(k), `orphan like ${k}`);
  for (const k of Object.keys(DEFAULTS.likes)) assert.ok(likes.includes(k), `orphan default like ${k}`);
  // the questions of a criterion follow its weight: an item of a weighted criterion scores on that criterion (or on its parent)
  for (const c of KNOWN.filter(x => (x.questions || []).length)) {
    const wk = c.weight_key || (c.parent && REG.find(p => p.id === c.parent).weight_key);
    for (const q of c.questions) { const it = Q.itemOf(q) || Q.itemOf(Q.rowOf(q) ? Q.rowOf(q).ref : ''); if (wk && it) assert.equal(it.crit, wk, `${c.id}: ${q}`); }
  }
});

test('no orphan in the registry: every criterion, cut, question and like it lists exists on the page', { todo: UNKNOWN.length ? `the registry still lists ${UNKNOWN.map(c => c.id).join(', ')} (stripped by KR1)` : false }, () => {
  assert.deepEqual(UNKNOWN.map(c => c.id), []);
  const qs = all('questions'), likes = all('likes'), cuts = all('cuts');
  for (const q of qs) assert.ok(PAGE_QUESTIONS.has(q), `unknown question ${q}`);
  for (const k of likes) assert.ok(k in DEFAULTS.likes, `unknown like ${k}`);
  for (const k of cuts) assert.ok(k in DEFAULTS.cuts, `unknown cut ${k}`);
});

test('each optional criterion turned off really changes the effective formula, and only its own parts', () => {
  const hh = off => ({ destinations: [{ id: 'drive', mode: 'drive', role: 'score' }, { id: 'paris', mode: 'transit', role: 'score' }], thresholds: {},
    default_weights: { drive: 17, paris: 18 }, criteria: REG.map(c => ({ ...c, enabled: !off.includes(c.id), available: true, params: c.params || {} })) });
  const on = effective({}, hh([]));
  const known = allOf(KNOWN, 'questions');
  for (const c of KNOWN.filter(x => x.kind === 'optional')) {
    const s = effective({}, hh([c.id]));
    assert.ok(isOff(s, c.id), c.id);
    if (c.weight_key) assert.ok(!s._lines.some(([k]) => k === c.weight_key) && on._lines.some(([k]) => k === c.weight_key), c.id);
    for (const k of c.cuts || []) assert.equal(s.cuts[k].on, false, `${c.id}: ${k}`);
    const hidden = Q.hiddenQuestions(hh([c.id]).criteria);
    for (const q of c.questions || []) assert.ok(hidden.has(q), `${c.id}: ${q}`);
    for (const q of known.filter(x => !(c.questions || []).includes(x))) assert.ok(!hidden.has(q), `${c.id} hides ${q}`);
  }
  assert.ok(KNOWN.filter(x => x.kind === 'optional').length >= 4);
});
