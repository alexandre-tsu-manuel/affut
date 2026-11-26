// Writes tests/data/scoring-v5-core.json from tests/data/scoring-v5.json (docs/ARCHITECTURE-K.md §12.4.4): for each
// (formula, listing) of the v5 snapshot, only the notes of the lines the removal of the first household's tastes keeps:
// the destinations, cost, parking, capped, safety, supermarket and pharmacy; surface only for a listing without a
// degraded ("useful") surface; outdoor only for a listing whose outdoor is not the pet-safe kind. It also freezes the
// parameters of the v5 formula that those notes depend on (`base`), so that the continuity test (scoring.test.js) reads
// them with the v5 settings and not with the neutral defaults of v6.
//
// RUN ONCE, on commit 77728c1 (scoring.js and scoring_corpus.mjs of v5, before the removal):
//   node tests/scoring_core_extract.mjs
// It reads the v5 scoring.js to tell which listings carry a degraded surface or a pet-safe outdoor; after the removal
// that code is gone and the script cannot run again. Kept as the record of how the file was made.
import { readFileSync, writeFileSync } from 'node:fs';
import { DEFAULTS, mergeSettings, subScores, surfaceOf } from '../static/js/scoring.js';
import { listings, formulas } from './scoring_corpus.mjs';

const KEPT = ['drive', 'paris', 'cost', 'surface', 'parking', 'outdoor', 'capped', 'safety', 'supermarket', 'pharmacy'];
const snap = JSON.parse(readFileSync(new URL('./data/scoring-v5.json', import.meta.url), 'utf8'));
const ls = new Map(listings().map(l => [l.id, l])), fs = formulas();
const at = Object.fromEntries(snap.keys.map((k, i) => [k, i]));
for (const k of KEPT) if (!(k in at)) throw new Error(`line ${k} missing from the v5 snapshot`);

// per listing: the two exclusions, read with the v5 code (formula 0; they do not depend on the formula)
const degraded = new Set(), safe = new Set();
for (const l of ls.values()) {
  if (surfaceOf(l).eff != null) degraded.add(l.id);
  if (/animal/.test(subScores(l, mergeSettings({})).outdoor.raw)) safe.add(l.id);
}

const pickKeys = (o, keys) => Object.fromEntries(keys.filter(k => k in o).map(k => [k, JSON.parse(JSON.stringify(o[k]))]));
const base = {
  range: DEFAULTS.range,
  ...pickKeys(DEFAULTS, ['drive', 'paris', 'cost', 'surface', 'parking', 'capped', 'safety', 'supermarket', 'pharmacy']),
  outdoor: pickKeys(DEFAULTS.outdoor, ['balcony', 'terrace', 'garden', 'unknown']),
};
const results = snap.results.map(([fi, id, , , , , , subs]) => {
  if (!fs[fi] || !ls.has(id)) throw new Error(`formula ${fi}, listing ${id}: not in the corpus`);
  return [fi, id, KEPT.map(k => ((k === 'surface' && degraded.has(id)) || (k === 'outdoor' && safe.has(id)) ? null : subs[at[k]]))];
});
const out = { from: 'scoring-v5.json', keys: KEPT, base, excluded: { surface: [...degraded].sort((a, b) => a - b), outdoor: [...safe].sort((a, b) => a - b) }, results };
writeFileSync(new URL('./data/scoring-v5-core.json', import.meta.url), JSON.stringify(out) + '\n');
console.log(`${results.length} results, ${KEPT.length} lines, surface left out for ${degraded.size} listings, outdoor for ${safe.size}`);
