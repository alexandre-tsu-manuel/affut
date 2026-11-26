// The floating card of a merged bubble of the map: the flats at that place, in the current sort order.
// Beside the bubble on a desktop (it flips and shifts to stay on the map, an arrow points to the bubble); a bottom
// sheet on a phone. One card at a time. Escape or a click outside closes; the focus stays inside and goes back.
import { h, isNum, fmt0 } from './util.js';
import { S, stateOf, setFav, sorted, on } from './store.js';
import * as deal from './deal.js';
import { surfaceOf } from './scoring.js';
import { makeRing } from './ui.js';
import { photo, costText } from './cards.js';
import { compareToggle } from './compareview.js';      // comparison of 2 to 4 flats: the "Comparer" toggle of a row

const MAX_ROWS = 50;
const isSheet = () => window.matchMedia('(max-width: 600px)').matches;
const approx = l => l.loc_basis === 'commune_centroid' || l.loc_basis === 'city_level';

// host: the positioned box around the map. onOpen(g): detail of a flat. onList(groups, label): show them in the list.
export function clusterPanel(host, { onOpen, onList }) {
  const arrow = h('i', { class: 'mc-arrow', 'aria-hidden': 'true' }), title = h('h3', { id: 'mc-title' }), note = h('p', { class: 'mc-note', hidden: true });
  const list = h('div', { class: 'mc-list', role: 'list' }), foot = h('div', { class: 'mc-foot' });
  const closeBtn = h('button', { class: 'btn ghost small', type: 'button', id: 'mc-close', 'aria-label': 'Fermer la liste de ce point', text: 'Fermer' });
  const el = h('div', { class: 'mc', id: 'map-cluster', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'mc-title', hidden: true }, arrow,
    h('div', { class: 'mc-head' }, title, closeBtn), note, list, foot);
  host.append(el);
  let from = null, current = null, stars = [], closed = { id: null, at: 0 };
  const close = (refocus = true) => {
    if (el.hidden) return;
    el.hidden = true; current = null; stars = [];
    if (refocus && from && from.isConnected) from.focus({ preventScroll: true });
    from = null;
  };
  closeBtn.addEventListener('click', () => close());
  // once that click (or tap: the map cancels the click event of a touch) is over, the next one opens the card again
  for (const ev of ['click', 'pointerup']) document.addEventListener(ev, () => setTimeout(() => { closed.id = null; }, ev === 'click' ? 0 : 60), true);
  document.addEventListener('pointerdown', e => { if (!el.hidden && !el.contains(e.target)) { closed = { id: current, at: performance.now() }; close(false); } }, true);
  el.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.stopPropagation(); close(); return; }
    if (e.key !== 'Tab') return;
    const f = [...el.querySelectorAll('button:not([disabled])')].filter(b => b.offsetParent !== null);       // the focus stays in the card
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  on('state', () => { for (const s of stars) s(); });
  function row(g) {
    const l = g.l, sf = surfaceOf(l), ring = makeRing('small');
    ring.set(g.result.score, g.result.cut);
    const facts = [sf.used != null ? `${fmt0(sf.used)} m²${sf.eff != null ? ' utiles' : ''}` : 'surface ?', isNum(l.rooms) ? `${l.rooms} pièce${l.rooms > 1 ? 's' : ''}` : null].filter(Boolean).join(' · ');
    // a flat for sale: its price and, the rate entered, its monthly cost (deal.mapBubble)
    const mb = deal.mapBubble(l, S.settings, S.household);
    const price = mb.kind === 'buy' ? [mb.text, mb.monthly].filter(Boolean).join(', ') : `${costText(l)}${isNum(l.total_cost_month) ? ' par mois' : ''}`;
    const open = h('button', { type: 'button', class: 'mc-open', 'data-key': g.key, onclick: () => { close(false); onOpen(g); } }, photo(l, 'ph'),
      h('span', { class: 'mc-txt' }, h('b', { text: price }), h('span', { text: facts }),
        h('span', { class: 'mc-city', text: l.city || 'Ville ?' }), approx(l) ? h('span', { class: 'mc-approx', text: 'position approximative (centre de la commune)' }) : null), ring.el);
    const star = h('button', { type: 'button', class: 'fav', text: '★' });
    const sync = () => { const f = stateOf(g).favourite; star.setAttribute('aria-pressed', f ? 'true' : 'false'); star.setAttribute('aria-label', f ? 'Retirer de mes favoris' : 'Ajouter à mes favoris'); };
    star.addEventListener('click', () => setFav(g, !stateOf(g).favourite));
    stars.push(sync); sync();
    return h('div', { class: 'mc-row', role: 'listitem' }, open, compareToggle(g, { compact: true }), star);
  }
  function place(b) {
    const sheet = isSheet();
    (sheet ? document.body : host).append(el);          // a phone: a sheet of the page, not of the map box
    el.classList.toggle('mc-sheet', sheet);
    el.style.left = el.style.top = ''; el.classList.remove('left');
    if (sheet) return;
    // beside the bubble: on its right, or on its left when there is no room; shifted up or down to stay on the map
    const W = host.clientWidth, H = host.clientHeight, w = el.offsetWidth, hgt = el.offsetHeight, gap = b.r + 14;
    const left = b.x + gap + w <= W - 8 || b.x - gap - w < 8;
    const x = left ? Math.min(W - w - 8, b.x + gap) : b.x - gap - w, y = Math.max(8, Math.min(H - hgt - 8, b.y - hgt / 2));
    el.classList.toggle('left', !left);
    el.style.left = `${Math.max(8, x)}px`; el.style.top = `${y}px`;
    arrow.style.top = `${Math.max(14, Math.min(hgt - 14, b.y - y))}px`;
  }
  return {
    get open() { return !el.hidden; }, get id() { return current; },
    // the click that closes the card (a click outside it) may be a click on its own bubble: that one must not reopen it
    justClosed: id => closed.id === id && performance.now() - closed.at < 700,
    close,
    // b: {id, x, y, r, colocated, approx, canZoom, zoom()}; groups: the flats of the bubble
    show(b, groups) {
      from = document.activeElement; current = b.id; stars = [];
      const all = sorted(groups), n = all.length, shown = all.slice(0, MAX_ROWS);
      title.textContent = `${fmt0(n)} appartements ${b.colocated ? 'au même endroit' : 'proches'}`;
      note.hidden = !b.approx;
      note.textContent = b.approx ? "Position approximative : ces annonces ne donnent que leur commune, elles sont placées en son centre. Ce n'est pas une adresse." : '';
      list.replaceChildren(...shown.map(row));
      const label = `${fmt0(n)} appartements d'un point de la carte`;
      foot.replaceChildren(
        b.canZoom ? h('button', { class: 'btn', type: 'button', id: 'mc-zoom', text: 'Zoomer ici', onclick: () => { close(false); b.zoom(); } }) : null,
        h('button', { class: 'btn', type: 'button', id: 'mc-list', text: n > MAX_ROWS ? `Voir les ${fmt0(n)} dans la liste` : 'Voir dans la liste', onclick: () => { close(false); onList(all, label); } }),
        n > MAX_ROWS ? h('span', { class: 'dim', text: `Les ${MAX_ROWS} premiers selon le tri en cours.` }) : null);
      el.hidden = false; list.scrollTop = 0;
      place(b);
      (list.querySelector('.mc-open') || closeBtn).focus({ preventScroll: true });
    },
  };
}
