// DOM and formatting helpers. Everything is built with DOM APIs: strings become text nodes, never HTML.
import { num, money, pct as pct_, date, t } from './i18n.js';

// Guard against a whole class of bug: the DOM methods turn a null / undefined / false argument into the TEXT
// "null" / "undefined". Here they skip such arguments (and flatten arrays), like h() does.
for (const name of ['replaceChildren', 'append', 'prepend']) {
  const native = Element.prototype[name];
  Element.prototype[name] = function (...kids) { return native.apply(this, kids.flat(Infinity).filter(k => k != null && k !== false)); };
}
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'hidden' || k === 'disabled' || k === 'selected') el[k] = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  add(el, children);
  return el;
}
function add(el, children) {
  for (const c of children) {
    if (c == null || c === false) continue;
    if (Array.isArray(c)) add(el, c);
    else el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
}
export const isNum = v => typeof v === 'number' && Number.isFinite(v);
// numbers, euros and dates in the active language (i18n.js)
export const fmt0 = v => num(v, 0);
export const fmt1 = v => num(v, 1);
export const euro = v => money(v);
export const pct = v => pct_(v);
export function range(r, unit = 'min') {
  if (!r || !isNum(r.mid)) return '?';
  if (isNum(r.lo) && isNum(r.hi) && Math.round(r.lo) !== Math.round(r.hi)) return `${Math.round(r.lo)}-${Math.round(r.hi)} ${unit}`;
  return `${Math.round(r.mid)} ${unit}`;
}
export function parseDate(s) { if (!s) return null; const d = new Date(s); return isNaN(d) ? null : d; }
export function ago(date_, now = new Date()) {
  if (!date_) return '?';
  const hours = (now - date_) / 3.6e6;
  if (hours < 1) return t('util.ago.underHour');
  if (hours < 24) return t('util.ago.hours', { n: Math.floor(hours) });
  return t('util.ago.days', { n: Math.floor(hours / 24) });
}
export const dayFmt = d => (d ? date(d, 'day') : '?');
export const dateFmt = d => (d ? date(d, 'date') : '?');

// Score colour: one hue (blue), light to dark with the score. Returns [background, text].
export function scoreColor(score) {
  if (!isNum(score)) return ['#c3c2b7', '#0b0b0b'];
  if (score >= 80) return ['#0d366b', '#ffffff'];
  if (score >= 65) return ['#1c5cab', '#ffffff'];
  if (score >= 50) return ['#2a78d6', '#ffffff'];
  if (score >= 35) return ['#86b6ef', '#0b0b0b'];
  return ['#cde2fb', '#0b0b0b'];
}
export const SCORE_BANDS = [[80, t('util.band.80')], [65, t('util.band.65')], [50, t('util.band.50')], [35, t('util.band.35')], [0, t('util.band.0')]];
export const SOURCE_NAMES = { bienici: "Bien'ici", inli: "in'li", cdchabitat: 'CDC Habitat', jinka: 'Jinka', leboncoin: 'Leboncoin', seloger: 'SeLoger', pap: 'PAP' };
export const sourceName = s => SOURCE_NAMES[s] || s;
export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
