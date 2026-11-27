// scoring.js in English: the reasons, flags and raw values of the score follow the language; the numbers do not move.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { effective, score, bandWords, destLineLabel, LIKES } from '../static/js/scoring.js';
import { listings, formulas, household } from './scoring_corpus.mjs';
import { setLang } from '../static/js/i18n.js';

const FRENCH = /[àâçéèêëîïôûùœ]|\b(loyer|pièces?|annoncés?|inconnue?|charges comprises|porte à porte|par mois|trajet|supermarché|aucune?|pas de)\b/i;
const run = () => {
  const hh = household(), out = [];
  for (const f of formulas()) { const s = effective(f, hh); for (const l of listings()) out.push(score(l, s)); }
  return out;
};

test('the score of the corpus has the same numbers in English, with English words', async () => {
  const fr = run();
  await setLang('en');
  try {
    const en = run();
    assert.equal(en.length, fr.length);
    const words = new Set();
    en.forEach((r, i) => {
      assert.equal(r.score, fr[i].score); assert.equal(r.cut, fr[i].cut);
      assert.deepEqual(r.lines.map(x => x.sub), fr[i].lines.map(x => x.sub));
      for (const text of [...r.cuts, ...r.flags, ...r.lines.map(x => x.raw)]) words.add(String(text));
    });
    assert.ok(words.size > 30);
    // household or listing text is never translated: only look at texts with no quoted listing evidence
    // (LIKES, like the other exported tables, is written once, in the language the page loaded with)
    const tables = new Set(LIKES.map(x => x[1]));
    const french = [...words].filter(w => FRENCH.test(w.replace('Foncière', '')) && !tables.has(w) && !/[«»]|:\s.+[a-zà-ÿ]{4}/.test(w));
    assert.deepEqual(french.slice(0, 5), []);
    assert.equal(bandWords({ band: 'high', ratio: 0.2 }), 'among the most exposed in the area');
    assert.equal(destLineLabel({ id: 'x', mode: 'drive', label: 'Work' }), 'Work by car');
  } finally { await setLang('fr'); }
  assert.equal(bandWords({ band: 'high', ratio: 0.2 }), 'parmi les plus exposées de la zone');
});
