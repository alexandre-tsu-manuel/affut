// The Questions page in English: every question text of the pool (rows, items, thresholds, scenarios, likes, reactions)
// has an English text, none is missing from the catalogue, and none is the French one.
import test from 'node:test';
import assert from 'node:assert/strict';
import { defaultsFor } from '../static/js/scoring.js';
import * as Q from '../static/js/questions.js';
import { setHousehold } from '../static/js/household.js';
import * as i18n from '../static/js/i18n.js';
import { IDF_REGION } from './scoring_corpus.mjs';

setHousehold({ region: IDF_REGION });
const DEFAULTS = Object.freeze(defaultsFor({ region: IDF_REGION }));
const DESTS = { drive: { id: 'drive', label: 'Exemple-Ville', mode: 'drive', role: 'score', mine: false, who: 'Bruno' },
  paris: { id: 'paris', label: 'le centre', mode: 'transit', role: 'score', mine: true, who: 'Alice' } };
const C = { me: 'alice', dest: id => DESTS[id] || null };
const TH = Object.fromEntries(Object.keys(Q.CURVES).map(k => [k, Q.thresholds(k, DEFAULTS)]));

// every text a member reads while answering, by a readable name
function texts() {
  const out = {};
  for (const r of Q.ROWS) { out[`row ${r.id}`] = r.label(C); out[`row ${r.id} desc`] = r.desc(C, TH); }
  for (const it of Q.ITEMS) {
    out[`item ${it.id}`] = it.label(C); out[`item ${it.id} vs`] = it.vs(C, TH[it.crit]);
    const sc = Q.scenarioOf(it.id, DEFAULTS, C); out[`scenario ${it.id} better`] = sc.better; out[`scenario ${it.id} worse`] = sc.worse;
  }
  for (const [k, cv] of Object.entries(Q.CURVES)) {
    out[`curve ${k} comfort`] = cv.comfortQ(C); out[`curve ${k} bother`] = cv.botherQ(C);
    if (cv.note) out[`curve ${k} note`] = cv.note;
  }
  for (const f of Q.FEATURES) out[`feature ${f.id}`] = f.label;
  for (let x = -4; x <= 4; x++) out[`like ${x}`] = Q.likeText(x);
  out['like none'] = Q.likeText(null);
  for (const p of [null, 0, 100, 250, 300, 380, 600]) out[`position ${p}`] = Q.positionText(p);
  for (let i = 0; i < 4; i++) out[`prompt ${i}`] = i18n.t(`questions.prompt.${i}`);
  for (let i = 1; i <= 5; i++) out[`pair ${i}`] = i18n.t(`questions.pair.${i}`);
  for (let i = 0; i <= 4; i++) out[`appeal ${i}`] = Q.appealText(i / 4);
  for (const g of Q.GROUP_NAMES) out[`group ${g}`] = Q.groupName(g);
  for (const [f] of Q.FAMILIES) out[`family ${f}`] = Q.groupName(f);
  return out;
}

test('the question list in English: every text exists, none is missing from the catalogue, none is the French one', async () => {
  const warnings = [], warn = console.warn;
  const french = texts();
  console.warn = (...a) => { warnings.push(a.join(' ')); };
  try {
    await i18n.setLang('en');
    const english = texts();
    assert.deepEqual(Object.keys(english), Object.keys(french));
    assert.ok(Object.keys(english).length > 100, 'the pool is rendered');
    for (const [name, text] of Object.entries(english)) {
      assert.equal(typeof text, 'string', name);
      assert.ok(text.trim(), `${name}: empty`);
      assert.ok(!/^questions\./.test(text), `${name}: a key shows through: ${text}`);
      assert.ok(!/[éèêàùçôîû«»]/.test(text), `${name}: French left in "${text}"`);
      if (/[a-z]{3}/i.test(french[name])) assert.notEqual(text, french[name], `${name}: same as French "${text}"`);
    }
    assert.deepEqual(warnings, [], 'no key missing or unknown in English');
  } finally { console.warn = warn; await i18n.setLang('fr'); }
});

test('the question list in French stays what it was: the same calls give French texts', () => {
  const french = texts();
  assert.equal(Q.ROWS[0].label(C), french['row c_drive']);
  for (const [name, text] of Object.entries(french)) assert.ok(text.trim() && !/^questions\./.test(text), name);
});
