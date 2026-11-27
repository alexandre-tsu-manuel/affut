// Small UI pieces: score ring, toasts, sheets (side sheet on desktop, bottom sheet on a phone), FLIP re-ordering.
import { h, isNum } from './util.js';
import { CRITERIA, destsOf } from './scoring.js';
import { S } from './store.js';
import { t, num as numFmt } from './i18n.js';

export const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
export const isPhone = () => window.matchMedia('(max-width: 899px)').matches;

// ---- score ring: colour band + the number, always both
const C = 2 * Math.PI * 21;
// Brand thresholds: 45, 60, 72, 85. From 85 up the amber point ("la pépite") is added to the ring.
export const BANDS = [[85, t('ui.band.85')], [72, t('ui.band.72')], [60, t('ui.band.60')], [45, t('ui.band.45')], [0, t('ui.band.0')]];
export function bandOf(score) { return score >= 85 ? 5 : score >= 72 ? 4 : score >= 60 ? 3 : score >= 45 ? 2 : 1; }
// Top band (85 and more): the arc and the number in gold (a three-stop gradient, a soft glow), nothing added beside
// the ring. One shimmer the first time such a ring comes into view.
let ringSeq = 0, shine = null;
const shineOnce = el => {
  if (typeof IntersectionObserver === 'undefined') return;
  shine ||= new IntersectionObserver(es => { for (const e of es) if (e.isIntersecting) { e.target.classList.add('shine'); shine.unobserve(e.target); } }, { threshold: 0.6 });
  shine.observe(el);
};
export function makeRing(cls = '') {
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 52 52'); svg.setAttribute('aria-hidden', 'true');
  const gid = `ring-gold-${++ringSeq}`, defs = document.createElementNS(NS, 'defs'), grad = document.createElementNS(NS, 'linearGradient');
  grad.setAttribute('id', gid); grad.setAttribute('x1', '0'); grad.setAttribute('y1', '0'); grad.setAttribute('x2', '1'); grad.setAttribute('y2', '1');
  for (const [at, tok] of [['0', '--gold-1'], ['0.45', '--gold-3'], ['0.7', '--gold-2'], ['1', '--gold-1']]) { const st = document.createElementNS(NS, 'stop'); st.setAttribute('offset', at); st.style.stopColor = `var(${tok})`; grad.append(st); }
  defs.append(grad); svg.append(defs);
  const mk = c => { const e = document.createElementNS(NS, 'circle'); e.setAttribute('cx', 26); e.setAttribute('cy', 26); e.setAttribute('r', 21); e.setAttribute('class', c); svg.append(e); return e; };
  mk('trk'); const val = mk('val');
  val.style.strokeDasharray = C; val.style.strokeDashoffset = C;
  const num = h('b', { text: '0' });
  const el = h('div', { class: 'ring ' + cls, role: 'img' }, svg, num);
  let shown = 0, raf = 0;
  const set = (score, cut) => {
    const v = isNum(score) ? Math.round(score) : 0;
    const gold = !cut && v >= 85;
    el.classList.toggle('cut', !!cut); el.classList.toggle('gold', gold);
    if (gold && !el.classList.contains('shine')) shineOnce(el);
    el.setAttribute('aria-label', t(cut ? 'ui.ring.cut' : 'ui.ring', { n: String(v) }));
    val.style.stroke = cut ? '' : gold ? `url(#${gid})` : `var(--sc${bandOf(v)})`;
    val.style.strokeDashoffset = C * (1 - v / 100);
    cancelAnimationFrame(raf);
    if (reducedMotion() || Math.abs(v - shown) < 2) { shown = v; num.textContent = v; return; }
    const from = shown, t0 = performance.now();
    const step = now => {
      const k = Math.min(1, (now - t0) / 260);
      shown = Math.round(from + (v - from) * (1 - (1 - k) ** 3));
      num.textContent = shown;
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  };
  return { el, set };
}

// ---- toasts (with an optional action, e.g. "Annuler")
let toastBox;
export function toast(message, { action, onAction, error = false, ms = 6000 } = {}) {
  if (!toastBox) { toastBox = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' }); document.body.append(toastBox); }
  const el = h('div', { class: 'toast' + (error ? ' err' : '') }, h('span', { text: message }));
  const close = () => el.remove();
  if (action) el.append(h('button', { text: action, onclick: () => { close(); onAction && onAction(); } }));
  toastBox.append(el);
  while (toastBox.children.length > 3) toastBox.firstChild.remove();
  setTimeout(close, ms);
  return close;
}

// ---- sheets: open/close with a transition, Escape, backdrop, and swipe down on the handle (phone)
const backdrop = () => document.getElementById('backdrop');
const openSheets = new Set();
function syncBackdrop() {
  const b = backdrop(), any = openSheets.size > 0;
  document.body.classList.toggle('sheet-open', any);
  if (any) { b.hidden = false; requestAnimationFrame(() => b.classList.add('open')); }
  else { b.classList.remove('open'); setTimeout(() => { if (!openSheets.size) b.hidden = true; }, 300); }
}
export function openSheet(el, { modal = true, onClose } = {}) {
  el.hidden = false;
  el._onClose = onClose; el._modal = modal;
  el.getBoundingClientRect();                       // start the transition from the closed position
  el.classList.add('open');
  if (modal) { openSheets.add(el); syncBackdrop(); }
}
export function closeSheet(el) {
  if (!el.classList.contains('open')) return;
  el.classList.remove('open'); el.style.transform = '';
  if (openSheets.delete(el)) syncBackdrop();
  if (el._modal) setTimeout(() => { if (!el.classList.contains('open')) el.hidden = true; }, 300);
  el._onClose && el._onClose();
}
export function installSheets() {
  backdrop().addEventListener('click', () => [...openSheets].forEach(closeSheet));
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { const last = [...openSheets].pop(); if (last) closeSheet(last); } });
}
// Swipe down on the handle closes the sheet (pointer events: touch and mouse).
export function swipeToClose(sheet, handle, close) {
  let y0 = null, dy = 0;
  handle.addEventListener('pointerdown', e => { y0 = e.clientY; dy = 0; sheet.classList.add('dragging'); handle.setPointerCapture(e.pointerId); });
  handle.addEventListener('pointermove', e => { if (y0 === null) return; dy = Math.max(0, e.clientY - y0); sheet.style.transform = `translateY(${dy}px)`; });
  const end = () => {
    if (y0 === null) return;
    y0 = null; sheet.classList.remove('dragging'); sheet.style.transform = '';
    if (dy > 70) close();
  };
  handle.addEventListener('pointerup', end); handle.addEventListener('pointercancel', end);
}

// ---- FLIP: animate children of `container` from their old place to their new one (transform only)
export function flip(container, reorder) {
  if (reducedMotion()) { reorder(); return; }
  const vh = window.innerHeight, first = new Map();
  for (const el of container.children) {
    const r = el.getBoundingClientRect();
    if (r.bottom > -vh && r.top < 2 * vh) first.set(el, r.top);
  }
  reorder();
  const moves = [];
  for (const el of container.children) {
    el.classList.remove('flip'); el.style.transform = '';
  }
  for (const el of container.children) {
    const r = el.getBoundingClientRect();
    let from = first.get(el);
    if (from === undefined) { if (r.bottom < -vh || r.top > 2 * vh) continue; from = r.top + (r.top > vh / 2 ? vh : -vh) * 0.3; }
    const d = from - r.top;
    if (Math.abs(d) > 1) moves.push([el, d]);
  }
  for (const [el, d] of moves) el.style.transform = `translateY(${d}px)`;
  container.getBoundingClientRect();
  for (const [el] of moves) { el.classList.add('flip'); el.style.transform = ''; }
}

// ---- contribution bar: one segment per criterion, width = its points out of 100 (so the bar's length is the score)
export const CRIT_KEYS = CRITERIA.map(c => c[0]);
// The colour of a criterion: its own (--c-cost, …); a destination of the household takes the colour of its mode
// (settings: the effective formula, which knows the destinations).
const MODE_COLOUR = { drive: 'drive', transit: 'paris', bike: 'drive' };
// A household criterion (x_…) takes one of four colours of its own (--c-x0 … --c-x3), by its rank among the household's
// active criteria, so that two of them side by side differ (the fifth shares the first one's colour).
const CUSTOM_COLOURS = 4;
export function critColor(key, settings) {
  if (CRIT_KEYS.includes(key)) return `var(--c-${key})`;
  if (typeof key === 'string' && key.startsWith('x_')) {
    const ids = settings && Array.isArray(settings._custom) ? settings._custom.map(c => c && c.id) : [];
    let i = ids.indexOf(key);
    if (i < 0) i = [...key].reduce((a, ch) => (a * 31 + ch.charCodeAt(0)) >>> 0, 0);
    return `var(--c-x${i % CUSTOM_COLOURS})`;
  }
  const d = destsOf(settings).find(x => x.id === key);
  return `var(--c-${MODE_COLOUR[d && d.mode] || 'drive'})`;
}
const TINY = 1.5;     // a criterion bringing less than 1.5 points is drawn in the grey "autres" segment
// open: the breakdown starts unfolded (a card rebuilt while the user had it open); onToggle(open): told at each click.
// settings(): the effective formula the lines come from (the colours of the household's destinations).
export function makeContrib({ open = false, onToggle = null, settings = () => S.settings } = {}) {
  const track = h('span', { class: 'contrib-track' });
  const other = h('i', { class: 'seg other' });
  // one segment per line of the formula, made at its first appearance (the destinations are the household's)
  const segs = {}, segOf = k => { if (!segs[k]) { const i = h('i', { class: 'seg' }); i.style.background = critColor(k, settings()); other.before(i); segs[k] = i; } return segs[k]; };
  track.append(other); CRIT_KEYS.forEach(segOf);
  const legend = h('div', { class: 'contrib-legend', hidden: !open });
  const btn = h('button', { class: 'contrib', type: 'button', 'aria-expanded': open ? 'true' : 'false' }, track);
  let last = null;
  const fill = () => {
    if (legend.hidden || !last) return;
    legend.replaceChildren(...last.lines.map(l => { const sw = h('i'); sw.style.background = critColor(l.key, settings()); return h('div', { class: 'cl-row' }, sw, h('span', { class: 'cl-name', text: l.label }), h('span', { class: 'cl-raw', text: l.raw }), h('b', { text: t('ui.pt', { n: fmt(l.contribution) }) })); }));
  };
  const round = v => Math.round(v * 10) / 10 || 0, fmt = v => numFmt(round(v), 1);
  // points: the plural form follows the number as shown (rounded to a tenth)
  const pts = v => ({ n: round(v), v: fmt(v) });
  btn.addEventListener('click', () => { legend.hidden = !legend.hidden; btn.setAttribute('aria-expanded', legend.hidden ? 'false' : 'true'); fill(); if (onToggle) onToggle(!legend.hidden); });
  const set = result => {
    last = result;
    let start = 0, rest = 0; const small = [];
    for (const k of Object.keys(segs)) if (!result.lines.some(l => l.key === k)) segs[k].style.transform = 'scaleX(0)';
    for (const l of result.lines) {
      const seg = segOf(l.key);
      if (l.contribution < TINY) { seg.style.transform = `translateX(${start}%) scaleX(0)`; rest += l.contribution; if (l.contribution >= 0.05) small.push(l.label); continue; }
      const w = Math.max(0, l.contribution - 0.35);            // 0.35 % = the gap between segments
      seg.style.transform = `translateX(${start}%) scaleX(${w / 100})`;
      seg.title = t('ui.seg', { label: l.label, ...pts(l.contribution), raw: l.raw });
      start += l.contribution;
    }
    other.style.transform = `translateX(${start}%) scaleX(${Math.max(0, rest - 0.35) / 100})`;
    other.title = small.length ? t('ui.others', { names: small.join(', '), ...pts(rest) }) : '';
    track.classList.toggle('cut', !!result.cut);
    btn.setAttribute('aria-label', t('ui.contrib') + result.lines.filter(l => l.contribution >= 0.05).map(l => t('ui.contribLine', { label: l.label, ...pts(l.contribution) })).join(', '));
    fill();
  };
  return { btn, legend, set };
}

// ---- full-screen photo gallery (swipe = native scroll snap; arrows and keyboard on a desktop)
let gal = null;
// `notes`: optional, one short line per photo (or null), shown under the counter (merged gallery: "Aussi dans l'annonce …").
// `extra`: optional, merged gallery whose last photos could not be compared with the others: {main: how many come
// before them (they are counted apart, after a separator), hidden: how many more are shown on request only, all():
// {photos, notes} with those}.
export function openGallery(photos, index = 0, title = '', notes = null, extra = null) {
  if (!gal) {
    const strip = h('div', { class: 'gf-strip', tabindex: 0 }), count = h('span', { class: 'gf-count', 'aria-live': 'polite' }), thumbs = h('div', { class: 'gf-thumbs' });
    const note = h('span', { class: 'gf-note', 'aria-live': 'polite', hidden: true });
    const more = h('button', { class: 'gf-btn gf-more', type: 'button', hidden: true, onclick: () => { if (gal.more) gal.more(); } });
    const go = d => strip.scrollBy({ left: d * strip.clientWidth, behavior: reducedMotion() ? 'auto' : 'smooth' });
    const close = () => { gal.el.hidden = true; strip.replaceChildren(); thumbs.replaceChildren(); document.body.classList.remove('gallery-open'); if (gal.from) gal.from.focus({ preventScroll: true }); };
    const el = h('div', { class: 'gallery-full', role: 'dialog', 'aria-modal': 'true', 'aria-label': t('ui.gallery'), hidden: true }, strip,
      h('button', { class: 'gf-btn gf-close', 'aria-label': t('ui.galleryClose'), text: t('common.close'), onclick: close }),
      h('button', { class: 'gf-btn gf-prev', 'aria-label': t('ui.prev'), text: '‹', onclick: () => go(-1) }),
      h('button', { class: 'gf-btn gf-next', 'aria-label': t('ui.next'), text: '›', onclick: () => go(1) }), count, note, more, thumbs);
    const mark = () => {
      const i = Math.round(strip.scrollLeft / Math.max(1, strip.clientWidth));
      const len = strip.children.length, main = gal.main;
      count.textContent = main == null ? `${i + 1} / ${len}` : i < main ? `${i + 1} / ${main}` : t('ui.looseAt', { i: String(i - main + 1), n: String(len - main) });
      const text = (gal.notes && gal.notes[i]) || '';
      note.textContent = text; note.hidden = !text;
      [...thumbs.children].forEach((th, k) => { th.classList.toggle('on', k === i); if (k === i && th.scrollIntoView) th.scrollIntoView({ block: 'nearest', inline: 'nearest' }); });
    };
    strip.addEventListener('scroll', mark, { passive: true });
    el.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } else if (e.key === 'ArrowRight') go(1); else if (e.key === 'ArrowLeft') go(-1); });
    document.body.append(el);
    gal = { el, strip, count, close, thumbs, mark, moreBtn: more };
  }
  gal.from = document.activeElement;
  gal.notes = Array.isArray(notes) ? notes : null;
  gal.main = extra && extra.main > 0 && extra.main < photos.length ? extra.main : null;
  const hidden = extra && extra.hidden > 0 && extra.all ? extra.hidden : 0;
  gal.moreBtn.hidden = !hidden; gal.moreBtn.textContent = hidden ? t('ui.moreLoose', { n: hidden }) : '';
  gal.more = hidden ? () => { const from = gal.from, a = extra.all(); openGallery(a.photos, photos.length, title, a.notes, { main: extra.main, hidden: 0 }); gal.from = from; } : null;
  gal.strip.replaceChildren(...photos.map((src, i) => h('div', { class: 'gf-slide' }, h('img', { src, alt: title ? t('ui.photoOfTitled', { i: String(i + 1), n: String(photos.length), title }) : t('ui.photoOf', { i: String(i + 1), n: String(photos.length) }), loading: i === index ? 'eager' : 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' }))));
  gal.thumbs.replaceChildren(...(photos.length > 1 ? photos.map((src, i) => h('button', { class: gal.main != null && i === gal.main ? 'gf-thumb gf-loose-first' : 'gf-thumb', type: 'button', 'aria-label': t('ui.goTo', { i: String(i + 1) }), onclick: () => { gal.strip.scrollLeft = i * gal.strip.clientWidth; } },
    h('img', { src, alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' }))) : []));
  gal.el.hidden = false; document.body.classList.add('gallery-open');
  gal.strip.scrollLeft = index * gal.strip.clientWidth;
  gal.mark();
  gal.strip.focus({ preventScroll: true });
}
