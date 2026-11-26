// Writes tests/data/scoring-v5.json: the notes of the corpus (scoring_corpus.mjs) under each stored formula, computed
// by scoring.js as it was before the household (criteria registry, destinations). Run once, on that version:
//   node tests/scoring_snapshot.mjs
// scoring.test.js compares effective() with the seed household against these numbers, exactly.
import { writeFileSync } from 'node:fs';
import { mergeSettings, score } from '../static/js/scoring.js';
import { listings, formulas } from './scoring_corpus.mjs';

const ls = listings(), fs = formulas();
const out = { keys: null, results: [] };
fs.forEach((f, fi) => {
  const s = mergeSettings(f);
  ls.forEach(l => {
    const r = score(l, s);
    out.keys ??= r.lines.map(x => x.key);
    out.results.push([fi, l.id, r.score, r.base, r.cut ? 1 : 0, r.cuts.length, r.flags.length, r.lines.map(x => x.sub), r.lines.map(x => x.weight)]);
  });
});
writeFileSync(new URL('./data/scoring-v5.json', import.meta.url), JSON.stringify(out) + '\n');
console.log(`${out.results.length} results, ${out.results.filter(x => x[4]).length} cut`);
