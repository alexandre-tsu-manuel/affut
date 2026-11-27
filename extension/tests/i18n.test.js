// The extension's messages (_locales/fr, _locales/en) against the code: every key used by the scripts, the pages and the
// manifest exists in French AND English; every key is used; both languages have the same keys and the same
// placeholders. The scanner is the page's (web/tests/i18n_scan.mjs).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const EXT = path.join(__dirname, '..');
const read = p => fs.readFileSync(path.join(EXT, p), 'utf8');
const FR = JSON.parse(read('_locales/fr/messages.json')), EN = JSON.parse(read('_locales/en/messages.json'));
const C = require('../lib/core.js');
const SCRIPTS = ['background.js', 'content.js', 'popup.js', 'options.js', 'lib/core.js', 'lib/net.js'];
const PAGES = ['popup.html', 'options.html'];
let scan = null;
const literals = async src => { scan = scan || await import('../../web/tests/i18n_scan.mjs'); return scan.literals(src).strings.map(s => s.text); };

// The text of the first argument of every `tr(` call (up to the first comma or the closing parenthesis, at depth 0).
function trArguments(src) {
  const out = [];
  for (const m of src.matchAll(/(?<![\w$.])tr\(/g)) {
    let i = m.index + m[0].length, depth = 0, quote = null, arg = '';
    for (; i < src.length; i++) {
      const c = src[i];
      if (quote) { arg += c; if (c === '\\') arg += src[++i]; else if (c === quote) quote = null; continue; }
      if (c === '"' || c === "'" || c === '`') { quote = c; arg += c; continue; }
      if (c === '(' || c === '[' || c === '{') depth++;
      if (c === ')' || c === ']' || c === '}') { if (depth === 0) break; depth--; }
      if (c === ',' && depth === 0) break;
      arg += c;
    }
    out.push(arg);
  }
  return out;
}

async function usage() {
  const direct = [], prefixes = new Set(), named = new Set();
  const keys = new Set(Object.keys(FR));
  for (const f of SCRIPTS) {
    const src = read(f);
    for (const arg of trArguments(src)) {
      if (/^\s*[A-Za-z_$][\w$.]*\s*$/.test(arg)) continue;                    // tr(key): a variable, the keys come from a table
      if (/^\s*[A-Za-z_$][\w$.]*\s*\+/.test(arg)) continue;                    // tr(prefix + ...): plural(), its prefix is checked there
      for (const m of arg.replace(/[!=]==?\s*(['"])[^'"]*\1/g, '').matchAll(/(['"`])([A-Za-z0-9_]*)\1(\s*\+)?/g)) {
        if (m[3] || (m[2].endsWith('_') && !keys.has(m[2]))) prefixes.add(m[2]); else if (m[2]) direct.push({ file: f, key: m[2] });
      }
    }
    for (const m of src.matchAll(/\bplural\([^,()]*(?:\([^()]*\))?[^,()]*,\s*'([A-Za-z0-9_]+)'/g)) prefixes.add(m[1]);
    for (const text of await literals(src)) {
      if (keys.has(text)) named.add(text);                                      // a table of keys
      const m = /^([A-Za-z0-9]+_)\$\{\}$/.exec(text); if (m) prefixes.add(m[1]);
    }
  }
  for (const f of PAGES) {
    const src = read(f);
    for (const m of src.matchAll(/data-i18n="([^"]+)"/g)) direct.push({ file: f, key: m[1] });
    for (const m of src.matchAll(/data-i18n-attr="([^"]+)"/g)) for (const pair of m[1].split(';')) { const key = pair.split('=')[1]; if (key) direct.push({ file: f, key: key.trim() }); }
  }
  for (const m of read('manifest.json').matchAll(/__MSG_([A-Za-z0-9_]+)__/g)) direct.push({ file: 'manifest.json', key: m[1] });
  return { direct, prefixes, named };
}

test('i18n: key names are plain (letters, digits, underscore) and every message has text', () => {
  for (const [lang, cat] of [['fr', FR], ['en', EN]]) {
    for (const [k, v] of Object.entries(cat)) {
      assert.match(k, /^[A-Za-z0-9_]+$/, `${lang}: key ${k}`);
      assert.ok(v && typeof v.message === 'string' && v.message.length > 0, `${lang}: ${k} has no message`);
    }
  }
});

test('i18n: every key used by the code, the pages and the manifest exists in French and in English', async () => {
  const { direct, prefixes } = await usage();
  const missing = [];
  for (const { file, key } of direct) for (const [lang, cat] of [['fr', FR], ['en', EN]]) if (!Object.hasOwn(cat, key)) missing.push(`${lang}: ${key} (${file})`);
  for (const p of prefixes) if (![...Object.keys(FR)].some(k => k.startsWith(p))) missing.push(`no key starts with ${p}`);
  assert.deepEqual(missing, []);
  assert.ok(direct.length > 100, 'the scanner found the calls');
});

test('i18n: every key of the messages is used', async () => {
  const { direct, prefixes, named } = await usage();
  const used = new Set([...direct.map(d => d.key), ...named]);
  const unused = Object.keys(FR).filter(k => !used.has(k) && ![...prefixes].some(p => k.startsWith(p)));
  assert.deepEqual(unused, []);
});

const names = v => [...v.message.matchAll(/\$([A-Za-z0-9_@]+)\$/g)].map(m => m[1].toLowerCase()).sort();

test('i18n: French and English have the same keys and the same placeholders, each one defined', () => {
  assert.deepEqual(Object.keys(EN).sort(), Object.keys(FR).sort());
  for (const k of Object.keys(FR)) {
    assert.deepEqual([...new Set(names(EN[k]))], [...new Set(names(FR[k]))], `placeholders of ${k}`);
    for (const cat of [FR, EN]) {
      const ph = Object.keys(cat[k].placeholders || {}).map(x => x.toLowerCase());
      for (const n of names(cat[k])) assert.ok(ph.includes(n), `${k}: $${n}$ is not defined`);
      const idx = Object.values(cat[k].placeholders || {}).map(p => p.content);
      assert.ok(idx.every(c => /^\$[1-9]$/.test(c)) && new Set(idx).size === idx.length, `${k}: placeholders are distinct $1..$9`);
    }
    assert.deepEqual(Object.keys(EN[k].placeholders || {}), Object.keys(FR[k].placeholders || {}), `placeholder order of ${k}`);
  }
});

test('i18n: the manifest points at existing messages and a default locale that has a catalogue', () => {
  const m = JSON.parse(read('manifest.json'));
  assert.equal(m.default_locale, 'en');
  assert.ok(fs.existsSync(path.join(EXT, '_locales', m.default_locale, 'messages.json')));
  for (const v of [m.name, m.description, m.action.default_title]) assert.match(v, /^__MSG_[A-Za-z0-9_]+__$/);
});

test('i18n: tr() fills the placeholders in both languages and leaves no marker behind', () => {
  try {
    for (const lang of ['fr', 'en']) {
      C.setTestLang(lang);
      for (const k of Object.keys(FR)) {
        const n = Math.max(0, ...Object.values(FR[k].placeholders || {}).map(p => Number(p.content[1]))), out = C.tr(k, Array.from({ length: n }, (_, i) => 'v' + (i + 1)));
        assert.ok(out.length > 0 && !/\$[A-Za-z0-9_@]+\$/.test(out), `${lang}: ${k} -> ${out}`);
        for (const p of Object.values(FR[k].placeholders || {})) assert.ok(out.includes('v' + p.content[1]), `${lang}: ${k} drops ${p.content}`);
      }
    }
    C.setTestLang('en');
    assert.equal(C.tr('popup_idleState', ['30', ' (± 10 %)', 'Today: 3 page(s).']), 'One page every 30 s (± 10 %). Today: 3 page(s).');
    assert.equal(C.plural(1, 'n_page_'), '1 page');
    assert.equal(C.plural(0, 'n_page_'), '0 pages');
    assert.equal(C.locale(), 'en-GB');
    C.setTestLang('fr');
    assert.equal(C.plural(0, 'n_page_'), '0 page');
    assert.equal(C.tr('popup_price', '1 250'), '1 250 €');
    assert.equal(C.locale(), 'fr-FR');
  } finally { C.setTestLang('fr'); }
});

test('i18n: applyStatic fills data-i18n and data-i18n-attr with textContent and setAttribute', () => {
  const el = { dataset: { i18n: 'popup_retry' }, textContent: '' }, at = { dataset: { i18nAttr: 'title=popup_copy; aria-label=popup_details' }, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
  const doc = { querySelectorAll: sel => (sel === '[data-i18n]' ? [el] : [at]), documentElement: {} };
  C.applyStatic(doc);
  assert.equal(el.textContent, 'Réessayer');
  assert.deepEqual(at.attrs, { title: 'Copier', 'aria-label': 'Détails' });
  assert.equal(doc.documentElement.lang, 'fr');
});
