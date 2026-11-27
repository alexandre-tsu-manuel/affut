// Plural forms of the page: a count written next to its noun goes through the plural forms of the catalogues
// ({ one, other }, chosen by Intl.PluralRules on the parameter `n`, static/js/i18n.js). French takes the singular for
// 0 and 1 ("0 pièce", "1 pièce", "2 pièces"), English for exactly 1 ("0 rooms", "1 room", "2 rooms").
//   - every plural entry, rendered with 0, 1 and 2 in both languages, takes the form the language's rule says;
//   - the keys that say a count of things read right ("1 pièce", not "1 pièces");
//   - a plain text where `{n}` or `{count}` is followed by a word that is not a unit, an invariable word or a
//     preposition fails: it must become plural forms (the heuristic reads the word after the number; a new invariable
//     word goes in SAFE, with care);
//   - the code passes `n` as a number to every plural key it calls by name.
import test from 'node:test';
import assert from 'node:assert/strict';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { walk, read } from './i18n_scan.mjs';
import fr from '../static/i18n/fr.js';
import en from '../static/i18n/en.js';
import { t, setLang } from '../static/js/i18n.js';

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..');
const flat = cat => { const out = new Map(); for (const [area, o] of Object.entries(cat)) for (const [k, v] of Object.entries(o)) out.set(`${area}.${k}`, v); return out; };
const CAT = { fr: flat(fr), en: flat(en) };
const isPlural = v => v && typeof v === 'object';
const inLang = async (lang, fn) => { try { await setLang(lang); return fn(); } finally { await setLang('fr'); } };
// every placeholder of a key filled (`n` apart), so that a text renders whole
const fill = v => Object.fromEntries([...new Set(Object.values(isPlural(v) ? v : { v }).flatMap(s => [...String(s).matchAll(/\{(\w+)\}/g)].map(m => m[1])))].map(p => [p, `<${p}>`]));

test('every plural entry takes the singular for 0 and 1 in French, for 1 only in English', async () => {
  const bad = [];
  for (const lang of ['fr', 'en']) {
    await inLang(lang, () => {
      for (const [key, v] of CAT[lang]) {
        if (!isPlural(v)) continue;
        const form = n => t(key, { ...fill(v), n });
        const want = { 0: lang === 'fr' ? 'one' : 'other', 1: 'one', 2: 'other' };
        for (const n of [0, 1, 2]) {
          const expect = (v[want[n]] ?? v.other).replace(/\{(\w+)\}/g, (all, p) => (p === 'n' ? String(n) : `<${p}>`));
          if (form(n) !== expect) bad.push(`${lang} ${key} n=${n}: ${JSON.stringify(form(n))}`);
        }
        // a numeric string counts too (an older call site), a missing n reads as 0
        if (t(key, { ...fill(v), n: '2' }) !== form(2)) bad.push(`${lang} ${key}: n='2' does not read as 2`);
      }
    });
  }
  assert.deepEqual(bad, []);
});

// [key, extra params, [fr for 0, 1, 2], [en for 0, 1, 2]]
const CASES = [
  ['cards.rooms', {}, ['0 pièce', '1 pièce', '2 pièces'], ['0 rooms', '1 room', '2 rooms']],
  ['compareview.rooms', {}, ['0 pièce', '1 pièce', '2 pièces'], ['0 rooms', '1 room', '2 rooms']],
  ['mapcluster.rooms', {}, ['0 pièce', '1 pièce', '2 pièces'], ['0 rooms', '1 room', '2 rooms']],
  ['search.rooms', {}, ['0 pièce', '1 pièce', '2 pièces'], ['0 rooms', '1 room', '2 rooms']],
  ['scoring.cut.rooms', { min: '3' }, ['0 pièce < 3', '1 pièce < 3', '2 pièces < 3'], ['0 rooms < 3', '1 room < 3', '2 rooms < 3']],
  ['app.head.listings', {}, ['0 annonce', '1 annonce', '2 annonces'], ['0 listings', '1 listing', '2 listings']],
  ['cards.unrated', {}, ['0 critère non évalué', '1 critère non évalué', '2 critères non évalués'], ['0 criteria not rated', '1 criterion not rated', '2 criteria not rated']],
  ['cards.dup.photos', {}, ['0 photo identique', '1 photo identique', '2 photos identiques'], ['0 identical photos', '1 identical photo', '2 identical photos']],
  ['compareview.gcount.same', {}, ['0 ligne identique', '1 ligne identique', '2 lignes identiques'], ['0 identical rows', '1 identical row', '2 identical rows']],
  ['compareview.gcount.rows', {}, ['0 ligne', '1 ligne', '2 lignes'], ['0 rows', '1 row', '2 rows']],
  ['compare.pub.count', {}, ['0 publication', '1 publication', '2 publications'], ['0 publications', '1 publication', '2 publications']],
  ['app.empty.cut', {}, ['0 exclue par les seuils', '1 exclue par les seuils', '2 exclues par les seuils'], ['0 excluded by the hard limits', '1 excluded by the hard limits', '2 excluded by the hard limits']],
  ['contact.daysAgo', {}, ['il y a 0 jour', 'il y a 1 jour', 'il y a 2 jours'], ['0 days ago', '1 day ago', '2 days ago']],
  ['journeyview.nearMore', {}, [' et 0 autre', ' et 1 autre', ' et 2 autres'], [' and 0 more', ' and 1 more', ' and 2 more']],
  ['assistantview.chat.steps', {}, ['0 étape', '1 étape', '2 étapes'], ['0 steps', '1 step', '2 steps']],
  ['market.c.flat', {}, ['0 appartement', '1 appartement', '2 appartements'], ['0 flats', '1 flat', '2 flats']],
  ['market.lastSeen.stale', { of: 5 }, [' (0 sur 5 pas revue depuis plus de 24 h)', ' (1 sur 5 pas revue depuis plus de 24 h)', ' (2 sur 5 pas revues depuis plus de 24 h)'],
    [' (0 of 5 not seen again for over 24 h)', ' (1 of 5 not seen again for over 24 h)', ' (2 of 5 not seen again for over 24 h)']],
  ['settingsview.state.daysLeft', {}, ['encore 0 jour', 'encore 1 jour', 'encore 2 jours'], ['0 days left', '1 day left', '2 days left']],
  ['setupview.sum.roomsMin', {}, ['0 pièce au moins', '1 pièce au moins', '2 pièces au moins'], ['0 rooms at least', '1 room at least', '2 rooms at least']],
];

test('the keys that count things read right with 0, 1 and 2, in French and in English', async () => {
  for (const [lang, col] of [['fr', 2], ['en', 3]]) {
    await inLang(lang, () => {
      for (const c of CASES) assert.deepEqual([0, 1, 2].map(n => t(c[0], { ...c[1], n })), c[col], `${lang} ${c[0]}`);
    });
  }
});

test('the texts built from several counts: each count takes its own form', async () => {
  const counts = (total, cut, discarded, removed) => t('app.empty.counts', { n: total, cut: t('app.empty.cut', { n: cut }), discarded: t('app.empty.discarded', { n: discarded }), removed: t('app.empty.removed', { n: removed }) });
  assert.equal(counts(1, 0, 1, 0), '1 annonce suivie, dont 0 exclue par les seuils, 1 écartée et 0 retirée.');
  assert.equal(counts(5, 2, 3, 0), '5 annonces suivies, dont 2 exclues par les seuils, 3 écartées et 0 retirée.');
  const diff = (n, total) => t('compareview.gcount.diff', { n, rows: t('compareview.gcount.rows', { n: total }) });
  assert.equal(diff(1, 1), '1 différence sur 1 ligne');
  assert.equal(diff(2, 7), '2 différences sur 7 lignes');
  await inLang('en', () => {
    assert.equal(counts(1, 0, 1, 0), '1 listing tracked, of which 0 excluded by the hard limits, 1 ruled out and 0 withdrawn.');
    assert.equal(counts(0, 0, 0, 0), '0 listings tracked, of which 0 excluded by the hard limits, 0 ruled out and 0 withdrawn.');
    assert.equal(diff(1, 1), '1 difference in 1 row');
    assert.equal(t('compareview.out.favs', { n: 1, names: 'Alice' }), ' (Alice has it as a favourite)');
    assert.equal(t('compareview.out.favs', { n: 2, names: 'Alice and Bruno' }), ' (Alice and Bruno have it as a favourite)');
    assert.equal(t('store.pub.times', { n: 2, also: 'x' }), 'Listed 2 times: also x');
    assert.equal(t('ui.contribLine', { label: 'Cost', n: 1, v: '1' }), 'Cost 1 point');
    assert.equal(t('ui.contribLine', { label: 'Cost', n: 1.5, v: '1.5' }), 'Cost 1.5 points');
  });
  assert.equal(t('compareview.out.favs', { n: 1, names: 'Alice' }), " (Alice l'a en favori)");
  assert.equal(t('compareview.out.favs', { n: 2, names: 'Alice et Bruno' }), " (Alice et Bruno l'ont en favori)");
  assert.equal(t('ui.contribLine', { label: 'Coût', n: 1.5, v: '1,5' }), 'Coût 1,5 point');      // French: singular under 2
});

// The word after a count that needs no plural form: units and abbreviations, invariable words, prepositions and
// conjunctions, the ordinal suffix. Anything else after `{n}` / `{count}` in a plain text is a noun or an adjective
// that agrees with the count.
const SAFE = {
  fr: new Set(['min', 'h', 'j', 'm', 'km', 'pt', 'e', 'er', 'sur', 'de', 'd', 'du', 'des', 'à', 'au', 'en', 'et', 'ou', 'par', 'pour', 'dans', 'fois', 'cas', 'sans', 'dont', 'déjà']),
  en: new Set(['min', 'h', 'd', 'm', 'km', 'pt', 'of', 'out', 'in', 'on', 'at', 'and', 'or', 'per', 'for', 'to', 'by', 'with', 'without', 'whose', 'already', 'not', 'more', 'so', 'away', 'within', 'online', 'scored']),
};
// Plain texts reviewed by hand: the number is never 0 or 1 (a constant, a bounded choice), said with the reason.
const REVIEWED = new Map([
  ['questionsview.duo.introB', 'the size of the top lists, an input bounded to 5 ... 200 (questionsview.js)'],
  ['questionsview.duo.noCommon', 'the same size, 5 ... 200'],
  ['settingsview.dest.max', 'MAX_DESTINATIONS, a constant (6, app/appart/household.py)'],
  ['questions.saying.times', 'a ratio of at least 1.75 (questions.js), written rounded: never 1'],
  ['questions.saying.timesVowel', 'the same ratio'],
]);
const AFTER_COUNT = /\{(?:n|count)\}\s?([\p{L}']+)/gu;

test('no plain text writes a count next to a noun without plural forms', () => {
  const bad = [];
  for (const lang of ['fr', 'en']) {
    for (const [key, v] of CAT[lang]) {
      if (isPlural(v) || REVIEWED.has(key)) continue;
      for (const m of String(v).matchAll(AFTER_COUNT)) {
        const word = m[1].replace(/'.*$/, '').toLowerCase();
        if (!SAFE[lang].has(word)) bad.push(`${lang} ${key}: ${JSON.stringify(v)} (« ${m[1]} » after the count)`);
      }
    }
  }
  assert.deepEqual(bad, [], 'a count next to a noun: make the entry plural forms { one, other } in both languages and pass n');
});

test('the heuristic: a count before a noun is found, units and prepositions are not', () => {
  const hits = s => [...s.matchAll(AFTER_COUNT)].map(m => m[1]).filter(w => !SAFE.fr.has(w.replace(/'.*$/, '').toLowerCase()));
  assert.deepEqual(hits('{n} pièces'), ['pièces']);
  assert.deepEqual(hits('il y a {n} jours'), ['jours']);
  assert.deepEqual(hits('{count} appartements proches'), ['appartements']);
  assert.deepEqual(hits('{n} min à pied, {n} sur 5, {n}e étage, {n} %'), []);
  assert.deepEqual(hits('Publiée {n} fois'), []);
});

// The code: a plural key called by name gets `n`, a number (not a formatted string such as fmt0(...)).
const CODE = walk(join(WEB, 'static'), p => p.endsWith('.js') && !p.replaceAll('\\', '/').includes('/static/i18n/'), WEB);
test('the code passes n, as a number, to every plural key it calls', () => {
  const plural = new Set([...CAT.fr].filter(([k, v]) => isPlural(v) || isPlural(CAT.en.get(k))).map(([k]) => k));
  const bad = [];
  for (const f of CODE) {
    const src = read(join(WEB, f));
    for (const m of src.matchAll(/(?<![\w$.])t\(\s*'([a-z][\w-]*\.[\w.-]+)'\s*(,\s*\{)?/g)) {
      if (!plural.has(m[1])) continue;
      const line = src.slice(0, m.index).split('\n').length;
      if (!m[2]) { bad.push(`${f}:${line} ${m[1]}: no parameters`); continue; }
      // the parameter object, up to its closing brace (one level of nesting is enough for these calls)
      let depth = 0, i = m.index + m[0].length - 1, end = i;
      for (; end < src.length; end++) { if (src[end] === '{') depth++; else if (src[end] === '}' && --depth === 0) break; }
      const obj = src.slice(i, end + 1), top = obj.replace(/\([^()]*\)/g, '()');
      if (!/[{,]\s*n\s*[:,}]/.test(top) && !/\.\.\./.test(top)) bad.push(`${f}:${line} ${m[1]}: no n`);
      if (/[{,]\s*n\s*:\s*(?:String\(|fmt\d?\()/.test(obj)) bad.push(`${f}:${line} ${m[1]}: n is a formatted string`);
    }
  }
  assert.deepEqual(bad, []);
});
