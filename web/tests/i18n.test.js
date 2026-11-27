// The catalogues of the page (web/static/i18n/fr.js, en.js) against the code: every key used exists in both
// languages, every key of the catalogues is used, both have the same keys and the same placeholders; and i18n.js
// itself (interpolation, plural forms, fallback, formats).
import test from 'node:test';
import assert from 'node:assert/strict';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { walk, read, literals } from './i18n_scan.mjs';
import fr from '../static/i18n/fr.js';
import en from '../static/i18n/en.js';
import * as i18n from '../static/js/i18n.js';

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..');
const rel = p => p.replaceAll('\\', '/');
const CODE = walk(join(WEB, 'static'), p => p.endsWith('.js') && !rel(p).endsWith('/js/i18n.js') && !rel(p).includes('/static/i18n/') && !rel(p).includes('/static/brand/index'), WEB).map(rel);
const HTML = walk(join(WEB, 'static'), p => p.endsWith('.html') && !rel(p).includes('/static/brand/'), WEB).map(rel);

const flat = cat => { const out = new Map(); for (const [area, o] of Object.entries(cat)) for (const [k, v] of Object.entries(o)) out.set(`${area}.${k}`, v); return out; };
const FR = flat(fr), EN = flat(en);
const forms = v => (v && typeof v === 'object' ? Object.values(v) : [v]);
const params = v => new Set(forms(v).flatMap(s => [...String(s).matchAll(/\{(\w+)\}/g)].map(m => m[1])));

// What the code uses: t('a.b') / entry('a.b') / has('a.b') (must exist), t(`a.b.${x}`) (a prefix: its keys are used),
// any other literal equal to a key (a table of keys), data-i18n / data-i18n-attr in the HTML (must exist).
function usage() {
  const direct = [], prefixes = new Set(), named = new Set();
  for (const f of CODE) {
    const src = read(join(WEB, f));
    for (const m of src.matchAll(/(?<![\w$.])(?:t|entry|has)\(\s*(['"])([a-z][\w-]*\.[\w.-]+)\1/g)) direct.push({ file: f, key: m[2] });
    for (const m of src.matchAll(/(?<![\w$.])(?:t|entry|has)\(\s*`([a-z][\w-]*\.[\w.-]*)\$\{/g)) prefixes.add(m[1]);
    for (const s of literals(src).strings) if (FR.has(s.text)) named.add(s.text);
    for (const s of literals(src).strings) { const i = s.text.indexOf('${}'); if (i > 3 && /^[a-z][\w-]*\.[\w.-]*$/.test(s.text.slice(0, i))) prefixes.add(s.text.slice(0, i)); }
  }
  for (const f of HTML) {
    const src = read(join(WEB, f));
    for (const m of src.matchAll(/data-i18n="([^"]+)"/g)) direct.push({ file: f, key: m[1] });
    for (const m of src.matchAll(/data-i18n-attr="([^"]+)"/g)) for (const pair of m[1].split(';')) { const key = pair.split('=')[1]; if (key) direct.push({ file: f, key: key.trim() }); }
  }
  return { direct, prefixes, named };
}

test('every key used by the page exists in French and in English', () => {
  const { direct } = usage();
  const missing = direct.filter(u => !FR.has(u.key) || !EN.has(u.key)).map(u => `${u.file}: ${u.key} (${FR.has(u.key) ? '' : 'fr '}${EN.has(u.key) ? '' : 'en'})`);
  assert.deepEqual([...new Set(missing)], []);
});

test('every key of the catalogues is used by the page', () => {
  const { direct, prefixes, named } = usage();
  const used = new Set(direct.map(u => u.key));
  const unused = [...FR.keys()].filter(k => !used.has(k) && !named.has(k) && ![...prefixes].some(p => k.startsWith(p)));
  assert.deepEqual(unused, []);
});

test('French and English have the same keys and the same placeholders', () => {
  assert.deepEqual([...EN.keys()].filter(k => !FR.has(k)), [], 'keys only in English');
  assert.deepEqual([...FR.keys()].filter(k => !EN.has(k)), [], 'keys missing in English');
  const bad = [];
  for (const [k, v] of FR) {
    const a = [...params(v)].sort().join(','), b = [...params(EN.get(k))].sort().join(',');
    if (a !== b) bad.push(`${k}: fr {${a}} en {${b}}`);
    for (const x of [v, EN.get(k)]) if (x && typeof x === 'object' && typeof x.other !== 'string') bad.push(`${k}: a plural entry without "other"`);
    if (typeof v !== 'string' && (typeof v !== 'object' || v === null)) bad.push(`${k}: neither a text nor plural forms`);
  }
  assert.deepEqual(bad, []);
});

test('the areas of the catalogues are the same files in both languages', () => {
  assert.deepEqual(Object.keys(fr).sort(), Object.keys(en).sort());
});

test('i18n.js: parameters, plural forms, French fallback, formats', async () => {
  assert.equal(i18n.getLang(), 'fr');
  assert.equal(i18n.t('auth.continueWith', { provider: 'GitHub' }), 'Continuer avec GitHub');
  assert.equal(i18n.t('util.ago.days', { n: 3 }), '3 j');
  assert.equal(i18n.money(1250), `${new Intl.NumberFormat('fr-FR').format(1250)} €`);
  assert.equal(i18n.pct(0.42), '42 %');
  assert.equal(i18n.t('no.such.key'), 'no.such.key');
  await i18n.setLang('en');
  try {
    assert.equal(i18n.getLang(), 'en');
    assert.equal(i18n.t('auth.continueWith', { provider: 'GitHub' }), 'Continue with GitHub');
    assert.equal(i18n.t('util.ago.days', { n: 1 }), '1 day');
    assert.equal(i18n.t('util.ago.days', { n: 4 }), '4 days');
    assert.equal(i18n.money(1250), '€1,250');
    assert.equal(i18n.num(1234.5, 1), '1,234.5');
    assert.equal(i18n.pct(0.42), '42%');
    assert.equal(i18n.date(new Date(2026, 10, 26), 'date'), '26/11/2026');
    assert.equal(i18n.date(new Date(2026, 10, 26), 'long'), '26 November 2026');
    assert.equal(i18n.t('util.band.80'), '80 and over');
  } finally {
    await i18n.setLang('fr');
  }
  assert.equal(i18n.date(new Date(2026, 10, 26), 'long'), '26 novembre 2026');
});
