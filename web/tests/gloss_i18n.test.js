// The glossary in both languages. Owner rule: a hover never shows raw markup. Definitions mention other terms ON PURPOSE
// (the wrapper makes one pass over the plain text and never rescans what it inserted), so this test wraps a text holding
// every term, in French and in English, and checks with checkGloss that no attribute holds markup and no term tag sits
// inside another. It also checks that the English terms are the words the English texts use, so the hovers show up.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { gloss, checkGloss, setGlossary, GLOSSARY, baseGlossary, packGlossary, buyGlossary } from '../static/js/gloss.js';
import { readFileSync, readdirSync } from 'node:fs';
import { setLang } from '../static/js/i18n.js';
import fr from '../static/i18n/fr.js';
import en from '../static/i18n/en.js';

const region = { packs: ['fr'], map: { emphasis_lines: ['RER A', '<b>Bus 7</b>', 'CC'] } };

function checkLanguage(lang) {
  for (const kind of ['rent', 'buy']) {
    const g = { ...setGlossary(region, kind) };
    const terms = Object.keys(g);
    assert.ok(terms.length >= (kind === 'buy' ? 12 : 10), `${lang} ${kind}: ${terms.length} terms`);
    const text = terms.join(', ') + '. Then, again: ' + terms.slice().reverse().join(' / ') + '.';
    const html = gloss(text, g);
    assert.ok(checkGloss(html));
    // every term of the text is wrapped, twice
    assert.equal((html.match(/<abbr /g) || []).length, terms.length * 2, `${lang} ${kind}`);
    // no attribute value holds markup, no tag in another (checkGloss), and a hover is its definition as plain text
    for (const m of html.matchAll(/data-tip="([^"]*)"/g)) assert.doesNotMatch(m[1], /[<>]/);
    for (const m of html.matchAll(/<abbr[^>]*>([^<]*)<\/abbr>/g)) assert.ok(terms.includes(m[1].replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&')), m[1]);
    // the definitions do mention other terms (the point of the test)
    assert.ok(Object.entries(g).filter(([k, d]) => terms.some(o => o !== k && d.includes(o))).length >= (kind === 'buy' ? 5 : 3), `${lang} ${kind}: definitions mention other terms`);
    // the definition of a term the page quotes inside a longer text is still escaped
    assert.match(gloss('A <b>x</b> ' + terms[0], g), /^A &lt;b&gt;x&lt;\/b&gt; <abbr /);
  }
  setGlossary(null);
}

test('French glossary: every term wrapped in one pass, no markup in a hover, no term in another', () => {
  checkLanguage('fr');
  assert.ok('CC' in GLOSSARY && 'DPE' in GLOSSARY && !('VEFA' in GLOSSARY));
});

test('English glossary: the same checks, with the English terms', async () => {
  await setLang('en');
  try {
    checkLanguage('en');
    const rent = { ...setGlossary({ packs: ['fr'] }, 'rent') };
    for (const k of ['incl. charges', 'excl. charges', 'dual-aspect', 'censored', 'Kaplan-Meier', 'median', 'hard limits', 'DPE', 'LLI', 'Pinel']) assert.ok(k in rent, k);
    assert.ok(!('CC' in rent) && !('seuils' in rent));
    const buy = { ...setGlossary({ packs: ['fr'] }, 'buy') };
    for (const k of ['notary fees', 'VEFA', 'down payment', 'monthly repayment', 'borrower insurance', 'property tax', 'co-ownership', 'viager', 'bare ownership']) assert.ok(k in buy, k);
    assert.ok(!('incl. charges' in buy) && !('LLI' in buy) && 'DPE' in buy);
    // a term of the English text is wrapped, a French one is not
    assert.match(gloss('The rent incl. charges is under the median', rent), /<abbr[^>]*>incl\. charges<\/abbr>.*<abbr[^>]*>median<\/abbr>/);
    assert.doesNotMatch(gloss('Loyer CC et médiane', rent), /<abbr/);
    setGlossary(null);
  } finally { await setLang('fr'); }
  setGlossary(null);
  assert.ok('CC' in GLOSSARY && 'DPE' in GLOSSARY);
});

// The English terms must be words the English page uses, or the hover never shows. A term is checked against every
// English text of the catalogues (other than the glossary's own), unless it is a word of the domain that the texts
// quote as it is.
const DOMAIN = new Set(['DPE', 'LLI', 'Pinel', 'VEFA', 'viager', 'Kaplan-Meier']);
// While a module that says the term is still written in French (not yet translated), its English text does not exist
// yet: the French term is then still in its code, and the check waits (it bites once every module is translated).
const JS = new URL('../static/js/', import.meta.url);
const CODE = readdirSync(JS).filter(f => f.endsWith('.js')).map(f => readFileSync(new URL(f, JS), 'utf8')).join('\n');
// (the stem: market.js says « censurés » where the term is « censurées »)
const frenchTermIn = (set, id) => { const term = fr.gloss[`${set}.${id}.term`]; return CODE.includes(term) || CODE.includes(term.slice(0, 6)); };
test('every English glossary term occurs in an English text of the page (or is a domain word)', () => {
  const texts = [];
  for (const [area, o] of Object.entries(en)) if (area !== 'gloss') for (const v of Object.values(o)) texts.push(...(v && typeof v === 'object' ? Object.values(v) : [v]).map(String));
  const all = texts.join('\n');
  const missing = [];
  for (const [set, ids] of [['base', ['cc', 'hc', 'dualAspect', 'censored', 'kaplanMeier', 'median', 'hardLimits']], ['pack.fr', ['dpe', 'lli', 'pinel']], ['buy', ['notaryFees', 'vefa', 'downPayment', 'monthlyRepayment', 'borrowerInsurance', 'propertyTax', 'coOwnership', 'viager', 'bareOwnership']]]) {
    for (const id of ids) {
      const term = en.gloss[`${set}.${id}.term`];
      assert.ok(term, `${set}.${id}`);
      if (DOMAIN.has(term)) continue;
      const re = new RegExp('(^|[^\\p{L}\\p{N}_])' + term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\p{L}\\p{N}_])', 'u');
      if (!re.test(all) && !frenchTermIn(set, id)) missing.push(term);
    }
  }
  assert.deepEqual(missing, []);
  // and the French glossary has the same terms, one for one
  assert.deepEqual(Object.keys(fr.gloss).sort(), Object.keys(en.gloss).sort());
});

// panel.js glosses its help texts (data-gloss): in English they hold the English terms exactly.
test('the glossed help texts of the panel hold the glossary terms of their language', () => {
  const has = (cat, key, term) => assert.ok(new RegExp('(^|[^\\p{L}])' + term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\p{L}])', 'u').test(cat.panel[key]), `${key}: ${term}`);
  for (const [cat, terms] of [[en, { 'cost.help': 'incl. charges', 'cutsHelp': 'hard limits', 'capped.help': 'LLI' }], [fr, { 'cost.help': 'CC', 'cutsHelp': 'seuils', 'capped.help': 'LLI' }]]) {
    for (const [key, term] of Object.entries(terms)) has(cat, key, term);
  }
  has(en, 'capped.help', 'Pinel'); has(fr, 'capped.help', 'Pinel');
});
