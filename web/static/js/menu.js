// A brand-styled replacement for a native <select>: a button showing the current choice, opening a listbox
// (a popover under the button on a desktop, a bottom sheet with 44 px rows on a phone). The native popup list
// cannot be styled and ignored the dark theme. Keyboard: Up / Down, Home / End, type-ahead, Enter or Space to choose,
// Escape or Tab to close; the focus goes back to the button. Every label is a text node.
import { h } from './util.js';

const norm = s => String(s).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
const isSheet = () => window.matchMedia('(max-width: 600px)').matches;
let openMenu = null;                  // one menu open at a time
if (typeof document !== 'undefined') {
  document.addEventListener('pointerdown', e => { if (openMenu && !openMenu.root.contains(e.target)) openMenu.close(false); }, true);
  window.addEventListener('resize', () => { if (openMenu) openMenu.close(false); });
}

// groups: [{label, options: [{value, label}]}] (label null: no heading). Returns {el, button, value, set(value)}.
// `label` is the caption shown before the value ("Trier par"); `name` is what a screen reader hears.
export function menuSelect({ id, label = null, name, groups, value, onChange, cls = '' }) {
  const options = groups.flatMap(g => g.options);
  const labelOf = v => (options.find(o => o.value === v) || options[0]).label;
  let current = options.some(o => o.value === value) ? value : options[0].value, active = 0, typed = '', typedAt = 0;
  const valueEl = h('span', { class: 'msel-value', text: labelOf(current) });
  const button = h('button', { type: 'button', class: 'msel-btn', id, 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-controls': `${id}-list`, 'data-value': current },
    label ? h('span', { class: 'msel-label', text: label }) : null, valueEl, h('i', { class: 'msel-caret', 'aria-hidden': 'true' }));
  const items = [];
  const list = h('div', { class: 'msel-list', id: `${id}-list`, role: 'listbox', tabindex: -1, 'aria-label': name || label || '' }, groups.map((g, gi) => {
    const kids = g.options.map(o => { const el = h('div', { class: 'msel-opt', role: 'option', id: `${id}-opt-${items.length}`, 'data-value': o.value, 'data-search': o.search || null, 'aria-selected': 'false' }, h('span', { text: o.label }), h('i', { class: 'msel-tick', 'aria-hidden': 'true' })); items.push(el); return el; });
    return g.label ? h('div', { role: 'group', 'aria-labelledby': `${id}-g${gi}` }, h('div', { class: 'msel-group', id: `${id}-g${gi}`, text: g.label }), kids) : kids;
  }));
  const pop = h('div', { class: 'msel-pop', hidden: true }, h('div', { class: 'msel-title', 'aria-hidden': 'true', text: name || label || '' }), list);
  const scrim = h('div', { class: 'msel-scrim', hidden: true });
  const root = h('div', { class: `msel ${cls}`.trim() }, button, scrim, pop);
  const say = () => { button.setAttribute('aria-label', `${name || label || ''} : ${labelOf(current)}`); };
  const mark = () => { items.forEach(el => el.setAttribute('aria-selected', el.dataset.value === current ? 'true' : 'false')); valueEl.textContent = labelOf(current); button.dataset.value = current; say(); };
  const setActive = (i, scroll = true) => {
    active = Math.max(0, Math.min(items.length - 1, i));
    items.forEach((el, k) => el.classList.toggle('active', k === active));
    list.setAttribute('aria-activedescendant', items[active].id);
    if (scroll && items[active].scrollIntoView) items[active].scrollIntoView({ block: 'nearest' });
  };
  const me = { root, close };
  function close(refocus) {
    if (pop.hidden) return;
    pop.classList.remove('open'); scrim.classList.remove('open'); pop.hidden = true; scrim.hidden = true;
    button.setAttribute('aria-expanded', 'false'); root.classList.remove('is-open');
    if (openMenu === me) openMenu = null;
    if (refocus) button.focus({ preventScroll: true });
  }
  function open() {
    if (openMenu && openMenu !== me) openMenu.close(false);
    openMenu = me; typed = ''; typedAt = 0;
    const sheet = isSheet();
    pop.classList.toggle('sheet', sheet); scrim.hidden = !sheet; pop.hidden = false;
    pop.classList.remove('up', 'right'); pop.style.maxHeight = '';
    if (!sheet) {
      // under the button; above it when there is more room there; right-aligned when it would leave the window
      const b = button.getBoundingClientRect(), below = window.innerHeight - b.bottom - 12, above = b.top - 12, want = Math.min(pop.scrollHeight, 440);
      const up = below < Math.min(want, 220) && above > below;
      pop.classList.toggle('up', up); pop.style.maxHeight = `${Math.max(160, Math.min(440, up ? above : below))}px`;
      if (b.left + pop.offsetWidth > window.innerWidth - 8) pop.classList.add('right');
    }
    pop.getBoundingClientRect();                     // start the transition from the closed state
    pop.classList.add('open'); scrim.classList.add('open'); root.classList.add('is-open');
    button.setAttribute('aria-expanded', 'true');
    setActive(Math.max(0, items.findIndex(el => el.dataset.value === current)));
    list.focus({ preventScroll: true });
  }
  const choose = v => { const changed = v !== current; current = v; mark(); close(true); if (changed && onChange) onChange(v); };
  button.addEventListener('click', () => (pop.hidden ? open() : close(true)));
  button.addEventListener('keydown', e => { if (pop.hidden && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); open(); } });
  scrim.addEventListener('click', () => close(true));
  list.addEventListener('click', e => { const o = e.target.closest('.msel-opt'); if (o) choose(o.dataset.value); });
  list.addEventListener('pointermove', e => { const o = e.target.closest('.msel-opt'); if (o && e.pointerType === 'mouse') setActive(items.indexOf(o), false); });
  list.addEventListener('keydown', e => {
    const k = e.key;
    if (k.length > 1) { typed = ''; typedAt = 0; }          // an arrow, Home, End... ends the word being typed
    if (k === 'ArrowDown') setActive(active + 1); else if (k === 'ArrowUp') setActive(active - 1);
    else if (k === 'Home' || k === 'PageUp') setActive(0); else if (k === 'End' || k === 'PageDown') setActive(items.length - 1);
    else if (k === 'Enter' || (k === ' ' && Date.now() - typedAt > 700)) choose(items[active].dataset.value);
    else if (k === 'Escape') { e.stopPropagation(); close(true); }
    else if (k === 'Tab') { close(true); return; }
    else if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      // type-ahead: the letters typed within a moment; the same letter again goes to the next match
      const now = Date.now(); typed = now - typedAt > 700 ? k : typed + k; typedAt = now;
      const q = norm(typed), same = [...q].every(c => c === q[0]), from = same ? active + 1 : active;
      const order = items.map((_, i) => (from + i) % items.length);
      const hit = order.find(i => [items[i].textContent, items[i].dataset.search || ''].some(t => norm(t).startsWith(same ? q[0] : q)));
      if (hit !== undefined) setActive(hit);
    } else return;
    e.preventDefault();
  });
  list.addEventListener('blur', () => setTimeout(() => { if (!pop.hidden && !root.contains(document.activeElement)) close(false); }, 0));
  mark();
  return { el: root, button, get value() { return current; }, set(v) { if (options.some(o => o.value === v) && v !== current) { current = v; mark(); } } };
}
