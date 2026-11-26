// Writes tests/data/scoring-v6.json: the notes of the corpus (scoring_corpus.mjs) under each stored formula, read
// through effective() with the frozen household of the corpus (household()), by scoring.js after the removal of the
// first household's tastes (docs/ARCHITECTURE-K.md §12.4.4). Run once on that version, and again only on purpose:
//   node tests/scoring_snapshot.mjs
// scoring.test.js compares effective() with the same household against these numbers, exactly. The notes of the
// version before (v5) live on in tests/data/scoring-v5-core.json, for the lines that the removal kept.
import { writeFileSync } from 'node:fs';
import { effective, score } from '../static/js/scoring.js';
import { listings, formulas, household } from './scoring_corpus.mjs';

const ls = listings(), fs = formulas(), hh = household();
const out = { household: 'scoring_corpus.mjs household()', keys: null, results: [] };
fs.forEach((f, fi) => {
  const s = effective(f, hh);
  ls.forEach(l => {
    const r = score(l, s);
    out.keys ??= r.lines.map(x => x.key);
    out.results.push([fi, l.id, r.score, r.base, r.cut ? 1 : 0, r.cuts.length, r.flags.length, r.lines.map(x => x.sub), r.lines.map(x => x.weight)]);
  });
});
writeFileSync(new URL('./data/scoring-v6.json', import.meta.url), JSON.stringify(out) + '\n');
console.log(`${out.results.length} results, ${out.results.filter(x => x[4]).length} cut, lines ${out.keys.join(' ')}`);
