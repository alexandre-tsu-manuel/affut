// Translation and formatting of the page (French and English). No build step, no dependency.
//
//   t('cards.price', { n: 3, city: 'Lyon' })   the text of a key of the active language, with its parameters
//   num(v, digits) / money(v) / pct(v) / date(d, style)   numbers, euros and dates in the active locale
//   applyStatic(root)                           the texts written in the HTML (data-i18n, data-i18n-attr)
//
// The catalogues are plain modules: web/static/i18n/fr.js and en.js gather one file per area (web/static/i18n/fr/*.js),
// each a flat object { 'key': 'text' }. A key is `<area>.<name>` (the name may hold dots), a stable identifier, never
// the French text. A value is a string, or for a count an object of plural forms ({ one, other }, chosen with
// Intl.PluralRules on the parameter `n`, a number). A count written next to its noun always goes through plural forms
// ("0 pièce", "1 pièce", "2 pièces"; "0 rooms", "1 room"): web/tests/plural.test.js checks it. `{name}` in a text is
// replaced by the parameter of that name; a number parameter is written in the locale's format (grouping, at most two decimals): pass a string for a year or a code.
//
// The language is the one the server wrote in <html lang> (dash/lang.py: the member's choice, else the browser's
// language, else the installation's default). French is always loaded (the fallback of a key missing in English:
// a warning in the console names it); English only when it is the active language. In node (the tests) the language
// is French unless setLang() says otherwise.
import fr from '../i18n/fr.js';

export const LANGS = Object.freeze(['fr', 'en']);
export const LANG_NAMES = Object.freeze({ fr: 'Français', en: 'English' });   // each language in its own words
const LOCALES = { fr: 'fr-FR', en: 'en-GB' };
const CATALOGUES = { fr };

const fromPage = () => {
  const v = typeof document !== 'undefined' && document.documentElement ? String(document.documentElement.lang || '').slice(0, 2).toLowerCase() : '';
  return LANGS.includes(v) ? v : 'fr';
};
let lang = fromPage();
if (lang !== 'fr') CATALOGUES[lang] = (await import(`../i18n/${lang}.js`)).default;

export const getLang = () => lang;
export const locale = () => LOCALES[lang];

// Switch the language in place (the tests, and a page that has not drawn anything yet). The page itself reloads after
// a change of language (accountview.js): every view is drawn again from the new catalogue.
export async function setLang(next) {
  if (!LANGS.includes(next)) return lang;
  if (!CATALOGUES[next]) CATALOGUES[next] = (await import(`../i18n/${next}.js`)).default;
  lang = next;
  plural.clear(); numbers.clear();
  if (typeof document !== 'undefined' && document.documentElement) document.documentElement.lang = next;
  return lang;
}

const warned = new Set();
function warn(key, why) {
  if (warned.has(key)) return;
  warned.add(key);
  if (typeof console !== 'undefined') console.warn(`i18n: ${why}: ${key}`);
}
function lookup(cat, key) {
  const dot = key.indexOf('.');
  if (!cat || dot < 1) return undefined;
  const area = cat[key.slice(0, dot)];
  return area ? area[key.slice(dot + 1)] : undefined;
}
// The raw entry of a key (a string or an object of plural forms), with the French fallback.
export function entry(key) {
  let v = lookup(CATALOGUES[lang], key);
  if (v === undefined && lang !== 'fr') { v = lookup(CATALOGUES.fr, key); if (v !== undefined) warn(key, `missing in ${lang}`); }
  if (v === undefined) warn(key, 'unknown key');
  return v;
}
export const has = key => lookup(CATALOGUES[lang], key) !== undefined || lookup(CATALOGUES.fr, key) !== undefined;

const plural = new Map();
const pluralOf = n => { let r = plural.get(lang); if (!r) { r = new Intl.PluralRules(LOCALES[lang]); plural.set(lang, r); } return r.select(n); };
const PARAM = /\{(\w+)\}/g;
// The count that picks the plural form: the parameter `n`, a number (a plain numeric string is read too); 0 without it.
// French uses the singular for 0 and 1 (and up to 2 excluded), English only for exactly 1: Intl.PluralRules knows.
const countOf = params => {
  const n = params ? params.n : undefined;
  if (typeof n === 'number') return Number.isFinite(n) ? n : 0;
  return typeof n === 'string' && /^-?\d+(\.\d+)?$/.test(n.trim()) ? Number(n) : 0;
};
export function t(key, params) {
  let v = entry(key);
  if (v === undefined) return key;
  if (v && typeof v === 'object') {
    v = v[pluralOf(countOf(params))] ?? v.other ?? '';
  }
  if (!params) return v;
  return v.replace(PARAM, (all, name) => {
    if (!(name in params)) return all;
    const p = params[name];
    return typeof p === 'number' ? num(p, 2) : p == null ? '' : String(p);
  });
}

// ---- formatting (the active locale)
const numbers = new Map();
function nf(opts) {
  const k = lang + JSON.stringify(opts);
  let f = numbers.get(k);
  if (!f) { f = new Intl.NumberFormat(LOCALES[lang], opts); numbers.set(k, f); }
  return f;
}
const isNum = v => typeof v === 'number' && Number.isFinite(v);
// v with at most `digits` decimals ('?' when unknown)
export const num = (v, digits = 0) => (isNum(v) ? nf({ maximumFractionDigits: digits }).format(v) : '?');
// euros, whole: "1 250 €" in French (a plain space before the sign, as the page always wrote it), "€1,250" in English
export function money(v, digits = 0) {
  if (!isNum(v)) return lang === 'fr' ? '? €' : '€?';
  return lang === 'fr' ? `${num(v, digits)} €` : nf({ style: 'currency', currency: 'EUR', maximumFractionDigits: digits, minimumFractionDigits: 0 }).format(v);
}
// a share (0.42): "42 %" in French, "42%" in English
export const pct = v => (isNum(v) ? (lang === 'fr' ? `${Math.round(v * 100)} %` : `${Math.round(v * 100)}%`) : '?');
// dates: 'day' 26/11, 'date' 26/11/2026, 'long' 26 novembre 2026 / 26 November 2026, 'month' novembre 2026,
// 'time' 14:05, 'datetime' 26/11/2026 14:05
const DATE_STYLES = {
  day: { day: '2-digit', month: '2-digit' }, date: { day: '2-digit', month: '2-digit', year: 'numeric' },
  long: { day: 'numeric', month: 'long', year: 'numeric' }, month: { month: 'long', year: 'numeric' },
  dayMonth: { day: 'numeric', month: 'long' }, weekday: { weekday: 'long', day: 'numeric', month: 'long' },
  time: { hour: '2-digit', minute: '2-digit' },
  datetime: { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' },
};
export function date(d, style = 'date') {
  if (!(d instanceof Date) || isNaN(d)) return '?';
  const o = DATE_STYLES[style] || DATE_STYLES.date;
  return style === 'time' ? d.toLocaleTimeString(LOCALES[lang], o) : d.toLocaleDateString(LOCALES[lang], o);
}
// a list of words: "a, b et c" / "a, b and c"
export const list = (items, type = 'conjunction') => new Intl.ListFormat(LOCALES[lang], { style: 'long', type }).format(items.map(String));

// ---- the texts written in the HTML: <b data-i18n="page.tab.list"></b>, data-i18n-attr="aria-label=page.x;title=page.y"
export function applyStatic(root = typeof document !== 'undefined' ? document : null) {
  if (!root || !root.querySelectorAll) return;
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll('[data-i18n-attr]')) {
    for (const pair of el.dataset.i18nAttr.split(';')) {
      const [attr, key] = pair.split('=').map(s => s.trim());
      if (attr && key) el.setAttribute(attr, t(key));
    }
  }
  if (root.documentElement) root.documentElement.lang = lang;
}
