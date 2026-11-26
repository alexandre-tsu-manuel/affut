// Helpers of the translation tests (i18n.test.js, i18n_lint.test.js, extension/tests/i18n.test.js): the string literals
// of a JavaScript file (comments and regular expressions left out), and the heuristic that tells French text.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

// Every file under `dir` whose name passes `keep`, as paths relative to `base`.
export function walk(dir, keep, base) {
  const out = [];
  for (const name of readdirSync(dir).sort()) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...walk(p, keep, base));
    else if (keep(p)) out.push(relative(base, p));
  }
  return out;
}

const REGEX_BEFORE = new Set(['', '(', ',', '=', ':', '[', '!', '&', '|', '?', '{', '}', ';', '+', '-', '*', '%', '<', '>', '~', '^']);
const REGEX_WORDS = new Set(['return', 'typeof', 'case', 'in', 'of', 'new', 'delete', 'void', 'throw', 'else', 'do', 'yield', 'await']);

// The string and template literals of a source, with the line each starts on, and the comments (for the markers).
// A template literal is one entry: its text parts joined by `${}`.
export function literals(src) {
  const out = [], comments = [];
  let i = 0, line = 1, prev = '';
  const n = src.length;
  const nl = s => { for (const c of s) if (c === '\n') line++; };
  function word() { let j = i; while (j < n && /[\w$]/.test(src[j])) j++; return src.slice(i, j); }
  function str(q) {
    const at = line; let j = i + 1, text = '';
    while (j < n && src[j] !== q) {
      if (src[j] === '\\') { text += src.slice(j, j + 2); j += 2; continue; }
      if (src[j] === '\n') break;
      text += src[j]; j++;
    }
    nl(src.slice(i, j + 1)); i = j + 1;
    out.push({ line: at, text: unescape(text) });
  }
  function template() {
    const at = line; let j = i + 1, text = '';
    while (j < n && src[j] !== '`') {
      if (src[j] === '\\') { text += src.slice(j, j + 2); j += 2; continue; }
      if (src[j] === '$' && src[j + 1] === '{') {
        nl(src.slice(i, j)); i = j + 2;
        code('}');
        j = i; text += '${}';
        continue;
      }
      text += src[j]; j++;
    }
    nl(src.slice(i, j + 1)); i = j + 1;
    out.push({ line: at, text: unescape(text) });
  }
  function regex() {
    let j = i + 1, cls = false;
    while (j < n) {
      const c = src[j];
      if (c === '\\') { j += 2; continue; }
      if (c === '\n') break;
      if (cls) { if (c === ']') cls = false; }
      else if (c === '[') cls = true;
      else if (c === '/') break;
      j++;
    }
    j++;
    while (j < n && /[a-z]/i.test(src[j])) j++;
    nl(src.slice(i, j)); i = j;
  }
  // code until `stop` (a closing brace of a template substitution) at depth 0
  function code(stop) {
    let depth = 0;
    while (i < n) {
      const c = src[i];
      if (c === '\n') { line++; i++; continue; }
      if (/\s/.test(c)) { i++; continue; }
      if (c === '/' && src[i + 1] === '/') {
        let j = src.indexOf('\n', i); if (j < 0) j = n;
        comments.push({ line, text: src.slice(i + 2, j) }); i = j; continue;
      }
      if (c === '/' && src[i + 1] === '*') {
        let j = src.indexOf('*/', i + 2); if (j < 0) j = n - 2;
        comments.push({ line, text: src.slice(i + 2, j) });
        nl(src.slice(i, j + 2)); i = j + 2; continue;
      }
      if (c === '"' || c === "'") { str(c); prev = 'str'; continue; }
      if (c === '`') { template(); prev = 'str'; continue; }
      if (c === '/') {
        if (REGEX_BEFORE.has(prev) || REGEX_WORDS.has(prev)) { regex(); prev = 'regex'; continue; }
        i++; prev = '/'; continue;
      }
      if (/[\w$]/.test(c)) { const w = word(); i += w.length; prev = w; continue; }
      if (c === '{') depth++;
      if (c === '}') { if (stop === '}' && depth === 0) { i++; return; } depth--; }
      prev = c === ')' || c === ']' ? 'val' : c;
      i++;
    }
  }
  code(null);
  return { strings: out, comments };
}
function unescape(s) {
  return s.replace(/\\u\{([0-9a-f]+)\}|\\u([0-9a-f]{4})|\\x([0-9a-f]{2})|\\(.)/gi, (m, a, b, c, d) => (a || b || c ? String.fromCodePoint(parseInt(a || b || c, 16)) : d === 'n' ? '\n' : d));
}

// French text: an accented letter, or a whole word that English text does not use.
const ACCENTS = /[àâçéèêëîïôûùüÿœæÀÂÇÉÈÊËÎÏÔÛÙÜŸŒÆ]/;
export const FRENCH_WORDS = ['le', 'la', 'les', 'des', 'une', 'du', 'au', 'aux', 'pour', 'avec', 'sans', 'est', 'sont', 'pas', 'aucun',
  'aucune', 'annonce', 'annonces', 'loyer', 'vous', 'votre', 'vos', 'nous', 'dans', 'sur', 'ou', 'et', 'plus', 'moins', 'leur', 'cette',
  'ces', 'mais', 'tous', 'toutes', 'quand', 'chez', 'encore', 'jamais', 'rien', 'peut', 'fait', 'entre', 'depuis', 'foyer', 'membre',
  'membres', 'ici', 'voir', 'afficher', 'trier', 'carte', 'favoris', 'charges', 'logement', 'quartier', 'ville', 'jours', 'mois'];
const WORD = new RegExp(`(^|[^\\p{L}])(${FRENCH_WORDS.join('|')})(?![\\p{L}])`, 'iu');
export function frenchIn(text) {
  const s = String(text).replace(/\$\{\}/g, ' ');
  if (ACCENTS.test(s)) return 'accent';
  // a word list only counts in a sentence-like literal (two words at least): identifiers, codes, CSS classes, keys pass
  const m = /\s/.test(s.trim()) && s.match(WORD);
  return m ? `word "${m[2]}"` : null;
}

// Hard-coded French of a JavaScript file: [{line, text, why}]. Markers: a line holding `i18n-ok` in a comment, or a
// block between `i18n-ok-start` and `i18n-ok-end` comments, is left out (data that reads French listings, a
// language's own name...): the marker says why.
export function frenchLiterals(src) {
  const { strings, comments } = literals(src);
  const ok = new Set(), blocks = [];
  let open = null;
  for (const c of comments) {
    if (/i18n-ok-start/.test(c.text)) open = c.line;
    else if (/i18n-ok-end/.test(c.text)) { if (open != null) blocks.push([open, c.line]); open = null; }
    else if (/i18n-ok\b/.test(c.text)) ok.add(c.line);
  }
  if (open != null) blocks.push([open, Infinity]);
  const out = [];
  for (const s of strings) {
    if (ok.has(s.line) || blocks.some(([a, b]) => s.line >= a && s.line <= b)) continue;
    if (/^\s*fr-FR\s*$/.test(s.text)) { out.push({ ...s, why: 'locale written in the code (use i18n.js)' }); continue; }
    const why = frenchIn(s.text);
    if (why) out.push({ ...s, why });
  }
  return out;
}

// The visible text of an HTML file (scripts, styles, <pre>, <code> and comments left out), by line.
export function frenchHtml(src) {
  const out = [];
  const cleaned = src.replace(/<(script|style|pre|code)\b[\s\S]*?<\/\1>/gi, m => m.replace(/[^\n]/g, ' '))
    .replace(/<!--[\s\S]*?-->/g, m => m.replace(/[^\n]/g, ' '));
  const lines = cleaned.split('\n');
  lines.forEach((l, k) => {
    const attrs = [...l.matchAll(/\s(?:title|aria-label|placeholder|alt)="([^"]*)"/g)].map(m => m[1]);
    const text = l.replace(/<[^>]*>/g, ' ');
    for (const piece of [text, ...attrs]) {
      if (/\bAffût\b/.test(piece) && !frenchIn(piece.replace(/Affût/g, ''))) continue;     // the brand name
      const why = frenchIn(piece);
      if (why) out.push({ line: k + 1, text: piece.trim(), why });
    }
  });
  return out;
}

export const read = p => readFileSync(p, 'utf8');
