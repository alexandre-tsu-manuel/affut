// No hard-coded French in the page's scripts, the login pages and the extension: every visible text goes through the
// catalogues (web/static/i18n/*, extension/_locales/*). Heuristic (i18n_scan.mjs): a string literal with an accented
// letter, or a sentence with a French word; regular expressions and comments are not looked at. Data that READS
// French (the patterns and keyword lists that parse French listings) stays as it is, marked in its file with an
// `i18n-ok` comment on the line or an `i18n-ok-start` / `i18n-ok-end` block, the comment saying why.
import test from 'node:test';
import assert from 'node:assert/strict';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { walk, read, frenchLiterals, frenchHtml } from './i18n_scan.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
// Files whose translation is still to do: allowed to hold French until they leave this list (empty when the page is
// fully translated). A listed file that holds no French any more fails the test: take it off the list.
const PENDING = new Set([
  'extension/background.js',
  'extension/content.js',
  'extension/lib/config.builtin.js',
  'extension/lib/core.js',
  'extension/lib/net.js',
  'extension/options.html',
  'extension/options.js',
  'extension/popup.html',
  'extension/popup.js',
  'web/static/brand/logo.js',
  'web/static/ext/index.html',
  'web/static/js/accountview.js',
  'web/static/js/app.js',
  'web/static/js/assistantview.js',
  'web/static/js/cards.js',
  'web/static/js/charts.js',
  'web/static/js/compare.js',
  'web/static/js/compareview.js',
  'web/static/js/contact.js',
  'web/static/js/custom.js',
  'web/static/js/customview.js',
  'web/static/js/deal.js',
  'web/static/js/dealview.js',
  'web/static/js/dests.js',
  'web/static/js/duo.js',
  'web/static/js/duoview.js',
  'web/static/js/dupreview.js',
  'web/static/js/filters.js',
  'web/static/js/filtersview.js',
  'web/static/js/gloss.js',
  'web/static/js/journey.js',
  'web/static/js/journeyview.js',
  'web/static/js/listkeep.js',
  'web/static/js/mapcluster.js',
  'web/static/js/mapview.js',
  'web/static/js/market.js',
  'web/static/js/panel.js',
  'web/static/js/questions.js',
  'web/static/js/questionsview.js',
  'web/static/js/raillines.js',
  'web/static/js/ratingview.js',
  'web/static/js/scoring.js',
  'web/static/js/search.js',
  'web/static/js/series.js',
  'web/static/js/settingsview.js',
  'web/static/js/setupview.js',
  'web/static/js/statuslog.js',
  'web/static/js/store.js',
  'web/static/js/ui.js',
]);
// The modules that own the language: the names of the languages in their own words, the locales.
const OWNERS = new Set(['web/static/js/i18n.js']);

const rel = p => p.replaceAll('\\', '/');
const SCRIPTS = [
  ...walk(join(ROOT, 'web/static'), p => p.endsWith('.js') && !rel(p).includes('/static/i18n/') && !rel(p).includes('/static/brand/index'), ROOT),
  ...walk(join(ROOT, 'extension'), p => p.endsWith('.js') && !/\/extension\/(tests|tools|_locales|dist)\//.test(rel(p)), ROOT),
].map(rel).filter(f => !OWNERS.has(f));
const PAGES = [
  ...walk(join(ROOT, 'web/static'), p => p.endsWith('.html') && !rel(p).includes('/static/brand/'), ROOT),
  ...walk(join(ROOT, 'extension'), p => p.endsWith('.html') && !/\/extension\/(tests|dist)\//.test(rel(p)), ROOT),
].map(rel);

const show = hits => hits.slice(0, 12).map(h => `  ${h.file}:${h.line} (${h.why}) ${JSON.stringify(h.text).slice(0, 90)}`).join('\n');

test('no hard-coded French in the scripts of the page and of the extension', () => {
  const hits = [];
  for (const f of SCRIPTS) if (!PENDING.has(f)) for (const h of frenchLiterals(read(join(ROOT, f)))) hits.push({ file: f, ...h });
  assert.equal(hits.length, 0, `French text outside the catalogues (put it in web/static/i18n or extension/_locales, or mark data that reads French listings with i18n-ok):\n${show(hits)}`);
});

test('no hard-coded French in the HTML pages', () => {
  const hits = [];
  for (const f of PAGES) if (!PENDING.has(f)) for (const h of frenchHtml(read(join(ROOT, f)))) hits.push({ file: f, ...h });
  assert.equal(hits.length, 0, `French text in an HTML page (use data-i18n / data-i18n-attr, or the extension's messages):\n${show(hits)}`);
});

test('the list of files still to translate only names files that still hold French', () => {
  const all = new Set([...SCRIPTS, ...PAGES]);
  for (const f of PENDING) {
    assert.ok(all.has(f), `${f} is listed as pending but is not scanned (renamed? removed?)`);
    const hits = f.endsWith('.html') ? frenchHtml(read(join(ROOT, f))) : frenchLiterals(read(join(ROOT, f)));
    assert.ok(hits.length > 0, `${f} holds no French any more: take it off PENDING`);
  }
});

test('the heuristic: French sentences and accents are found, code and markers are not', () => {
  const src = [
    "const a = 'Aucune annonce';",
    'const b = `Loyer ${x} par mois`;',
    "const c = 'cards.price', d = 'is-active', e = /loyer|charges comprises/i;",
    "// la phrase d'un commentaire",
    "const f = 'Charges comprises'; // i18n-ok: the words of a listing",
    '// i18n-ok-start: patterns that read French listings',
    "const g = ['meublé', 'non meublé'];",
    '// i18n-ok-end',
    "const h = x / 2, k = 'Écarté';",
  ].join('\n');
  assert.deepEqual(frenchLiterals(src).map(h => h.line), [1, 2, 9]);
  assert.deepEqual(frenchHtml('<p>Les annonces</p>\n<p data-i18n="x"></p>\n<button aria-label="Fermer la fiche">x</button>\n<code>la clé</code>').map(h => h.line), [1, 3]);
});
