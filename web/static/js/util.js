// DOM and formatting helpers. Everything is built with DOM APIs: strings become text nodes, never HTML.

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
const nf0 = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
export const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const fmt0 = v => (isNum(v) ? nf0.format(v) : '?');
export const fmt1 = v => (isNum(v) ? nf1.format(v) : '?');
export const euro = v => (isNum(v) ? nf0.format(v) + ' €' : '? €');
export const pct = v => (isNum(v) ? Math.round(v * 100) + ' %' : '?');
export function range(r, unit = 'min') {
  if (!r || !isNum(r.mid)) return '?';
  if (isNum(r.lo) && isNum(r.hi) && Math.round(r.lo) !== Math.round(r.hi)) return `${Math.round(r.lo)}-${Math.round(r.hi)} ${unit}`;
  return `${Math.round(r.mid)} ${unit}`;
}
export function parseDate(s) { if (!s) return null; const d = new Date(s); return isNaN(d) ? null : d; }
export function ago(date, now = new Date()) {
  if (!date) return '?';
  const hours = (now - date) / 3.6e6;
  if (hours < 1) return "moins d'1 h";
  if (hours < 24) return `${Math.floor(hours)} h`;
  return `${Math.floor(hours / 24)} j`;
}
export const dayFmt = d => (d ? d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' }) : '?');
export const dateFmt = d => (d ? d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric' }) : '?');

// Score colour: one hue (blue), light to dark with the score. Returns [background, text].
export function scoreColor(score) {
  if (!isNum(score)) return ['#c3c2b7', '#0b0b0b'];
  if (score >= 80) return ['#0d366b', '#ffffff'];
  if (score >= 65) return ['#1c5cab', '#ffffff'];
  if (score >= 50) return ['#2a78d6', '#ffffff'];
  if (score >= 35) return ['#86b6ef', '#0b0b0b'];
  return ['#cde2fb', '#0b0b0b'];
}
export const SCORE_BANDS = [[80, '80 et plus'], [65, '65 à 79'], [50, '50 à 64'], [35, '35 à 49'], [0, 'moins de 35']];
export const SOURCE_NAMES = { bienici: "Bien'ici", inli: "in'li", cdchabitat: 'CDC Habitat', jinka: 'Jinka', leboncoin: 'Leboncoin', seloger: 'SeLoger', pap: 'PAP' };
export const sourceName = s => SOURCE_NAMES[s] || s;
export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
