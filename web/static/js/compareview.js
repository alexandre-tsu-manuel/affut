// Comparison of 2 to 4 flats: the "Comparer" toggle of the cards, the floating tray, the page behind #comparer
// (a view of its own, like "Doublons à vérifier": while it is open the list, the hero and the scoring panel are hidden)
// and the shortcut of the favourites page. The rules live in compare.js (pure, tested with node); this file only draws.
// The selection is personal: one list of short codes per profile in this browser. A comparison is shared by its
// address (#comparer=<code>,<code>...), which works whatever the filters of the person who opens it.
// Everything is built with DOM APIs: listing text becomes text nodes, never HTML. cards.js imports this module and
// this module imports cards.js: nothing from cards.js is used before the page is running.
import { h, isNum, fmt0, dayFmt } from './util.js';
import { isGone, splitGone, goneWords } from './listkeep.js';
import { S, on, emit, stateOf, setFav, setStatus, fullOf, profileName, peer, initial, STATUS_LABELS, whenWhole, scorers, canWrite, memberClass } from './store.js';
import { surfaceOf } from './scoring.js';
import { makeRing, toast, critColor } from './ui.js';
import { menuSelect } from './menu.js';
import { pictureOf } from './filters.js';
import { photoBrowser, lineBadge, costText } from './cards.js';
import { MAX, LETTERS, selClean, selAdd, selRemove, selReplace, selMove, encodeCompare, decodeCompare, buildTable, summarize } from './compare.js';

const $ = id => document.getElementById(id);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } } };
const NS = 'http://www.w3.org/2000/svg';
function icon(d, cls = 'cmp-ico') {
  const svg = document.createElementNS(NS, 'svg'); svg.setAttribute('class', cls); svg.setAttribute('viewBox', '0 0 20 20'); svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); svg.append(p);
  return svg;
}
const ICO = { cols: 'M3.5 4.5h5v11h-5zM11.5 4.5h5v11h-5z', link: 'M8.5 11.5l3-3M9 6.5l1.2-1.2a3 3 0 014.5 4.5L13.5 11M11 13.5l-1.2 1.2a3 3 0 01-4.5-4.5L6.5 9', print: 'M6 7V3.5h8V7M6 14H4V8h12v6h-2M6 11.5h8v5H6z',
  grip: 'M7 5h.01M7 10h.01M7 15h.01M13 5h.01M13 10h.01M13 15h.01' };
const base = g => g.base || g;
const shortOf = g => { const l = g.l, s = surfaceOf(l).used; return [costText(l), s != null ? `${fmt0(s)} m²` : null, l.city || null].filter(Boolean).join(', '); };
function thumb(g, cls = 'cmp-th') {
  const src = pictureOf(g.l);
  if (!src) return h('span', { class: cls + ' none', 'aria-hidden': 'true' });
  const img = h('img', { class: cls, src, alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
  img.addEventListener('error', () => img.classList.add('none'), { once: true });
  return img;
}

// ------------------------------------------------------------------------------------------------ selection
let sel = [], selFor = null;
const selKey = () => `appart.compare.${S.me || 'x'}`;
// My selection: read once per member, when the data is there (the member is known then).
function cur() {
  const who = S.loaded ? (S.me || 'x') : null;
  if (who && selFor !== who) { selFor = who; try { sel = selClean(JSON.parse(store.get(selKey()) || '[]')); } catch { sel = []; } }
  return sel;
}
function save(next) { cur(); sel = selClean(next); store.set(selKey(), JSON.stringify(sel)); sync(); }
const groupOf = code => S.byCode.get(code) || null;
// by key, not by object: a reload of the data builds new groups, and a button drawn before it must keep working
const sameFlat = (a, b) => !!a && !!b && (a === b || a.key === b.key);
const has = g => cur().some(c => sameFlat(groupOf(c), base(g)));
// The flats of a list of codes that are still in the base, one column per flat.
function groupsOf(codes) { const out = []; for (const c of codes) { const g = groupOf(c); if (g && !out.includes(g)) out.push(g); } return out; }

// "Comparer": the toggle of a card, of the detail and of a row of the map. Its name does not change, its pressed state does.
export function compareToggle(g, { compact = false } = {}) {
  g = base(g);
  if (!g.code) return null;
  const b = h('button', { class: 'cmp-tog' + (compact ? ' compact' : ''), type: 'button', 'data-cmp': g.key, 'aria-label': compact ? 'Comparer' : null }, icon(ICO.cols), compact ? null : h('span', { text: 'Comparer' }));
  b.addEventListener('click', e => { e.stopPropagation(); toggle(g); });
  paint(b, g);
  return b;
}
function paint(b, g) {
  const on_ = has(g);
  b.setAttribute('aria-pressed', on_ ? 'true' : 'false');
  b.title = on_ ? 'Retirer de la comparaison' : `Ajouter à la comparaison (${MAX} appartements au plus)`;
}
function toggle(g) {
  g = S.byKey.get(base(g).key) || base(g);
  if (has(g)) { save(cur().filter(c => !sameFlat(groupOf(c), g))); return; }
  const r = selAdd(cur(), g.code);
  if (r.full) { askReplace(g); return; }
  save(r.sel);
}
// Everything that shows the selection follows it: the toggles on the page, the tray, the comparison when it is mine.
function sync() {
  for (const b of document.querySelectorAll('.cmp-tog[data-cmp]')) { const g = S.byKey.get(b.dataset.cmp); if (g) paint(b, g); }
  drawTray(); favButton();
  if (isOpen() && V.own) { V.codes = cur().slice(); setUrl(); queue(); }
}

// ------------------------------------------------------------------------------------------------ dialogs
// A small modal: focus kept inside, Escape or a click on the veil closes, the focus goes back where it was.
function dialog(id, title, build) {
  const from = document.activeElement;
  const box = h('div', { class: 'cmp-dlg-box' }, h('h2', { id: `${id}-title`, text: title }));
  const el = h('div', { class: 'cmp-dlg', id, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': `${id}-title` }, box);
  const close = () => { document.removeEventListener('keydown', keys, true); el.remove(); if (from && from.isConnected) from.focus({ preventScroll: true }); };
  function keys(e) {
    if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); close(); return; }
    if (e.key !== 'Tab') return;
    const f = [...el.querySelectorAll('button:not([disabled]), a[href]')];
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  }
  el.addEventListener('click', e => { if (e.target === el) close(); });
  document.addEventListener('keydown', keys, true);
  build(box, close);
  document.body.append(el);
  (box.querySelector('[data-first]') || box.querySelector('button')).focus({ preventScroll: true });
  return close;
}
const flatLine = g => h('span', { class: 'cmp-pick-txt' }, h('b', { text: costText(g.l) }), h('span', { text: [surfaceOf(g.l).used != null ? `${fmt0(surfaceOf(g.l).used)} m²` : null, isNum(g.l.rooms) ? `${g.l.rooms} pièces` : null, g.l.city, isGone(g) ? `retirée le ${dayFmt(g.removedAt)}` : null].filter(Boolean).join(' · ') }));
// A 5th flat: the limit is said, and one of the four can give its place.
function askReplace(g) {
  dialog('cmp-replace', `${MAX} appartements au plus`, (box, close) => {
    box.append(h('p', { text: `La comparaison est déjà pleine : au-delà de ${MAX} colonnes, on ne compare plus grand-chose. Lequel doit laisser sa place à : ${shortOf(g)} ?` }),
      h('div', { class: 'cmp-pick-list' }, groupsOf(cur()).map((o, i) => h('button', { class: 'cmp-pick', type: 'button', 'data-code': o.code, 'data-first': i ? null : '1',
        onclick: () => { const old = cur().find(c => sameFlat(groupOf(c), o)); save(selReplace(cur(), old, g.code)); close(); toast('Appartement remplacé dans la comparaison.', { action: 'Annuler', onAction: () => save(selReplace(cur(), g.code, old)) }); } },
        thumb(o), flatLine(o), h('span', { class: 'cmp-pick-act', text: 'Remplacer' })))),
      h('button', { class: 'btn ghost', type: 'button', id: 'cmp-replace-cancel', text: 'Ne rien changer', onclick: close }));
  });
}
// More favourites than columns: which ones to compare (the four best scores are ticked to start with).
// shown: the withdrawn favourites are in `favs` (after the live ones); they are left out unless asked for, here.
function pickFavourites(favs, shown = false) {
  const picked = new Set(favs.slice(0, MAX).map(g => g.code));
  dialog('cmp-favpick', 'Quels favoris comparer ?', (box, close) => {
    const hint = h('p', { class: 'cmp-pick-hint', role: 'status', 'aria-live': 'polite' });
    const go = h('button', { class: 'btn primary', type: 'button', id: 'cmp-favpick-go', onclick: () => { close(); useSelection(favs.filter(g => picked.has(g.code)).map(g => g.code)); } });
    const rows = favs.map((g, i) => { const ring = makeRing('small'); ring.set(g.result.score, g.result.cut);
      const b = h('button', { class: 'cmp-pick' + (isGone(g) ? ' is-removed' : ''), type: 'button', role: 'checkbox', 'data-code': g.code, 'data-first': i ? null : '1' }, h('i', { class: 'cmp-box', 'aria-hidden': 'true' }), thumb(g), flatLine(g), ring.el);
      b.addEventListener('click', () => {
        if (picked.has(g.code)) picked.delete(g.code);
        else if (picked.size >= MAX) { hint.textContent = `${MAX} au plus : décochez-en un pour en choisir un autre.`; b.classList.remove('nope'); b.getBoundingClientRect(); b.classList.add('nope'); return; }
        else picked.add(g.code);
        paintAll();
      });
      return b; });
    function paintAll() {
      for (const b of rows) b.setAttribute('aria-checked', picked.has(b.dataset.code) ? 'true' : 'false');
      hint.textContent = picked.size < 2 ? 'Choisissez-en au moins deux.' : `${picked.size} sur ${MAX} choisis.`;
      go.textContent = `Comparer (${picked.size})`; go.disabled = picked.size < 2;
    }
    paintAll();
    const w = goneWords(allFavs().filter(isGone).length, shown, 'favs');
    const gone = w ? h('p', { class: 'gone-line', id: 'cmp-favpick-gone' }, `${w.text} — `, h('button', { type: 'button', id: 'cmp-favpick-gone-toggle', text: w.action,
      onclick: () => { close(); pickFavourites(shown ? myFavs() : splitGone(allFavs(), true).list, !shown); } })) : null;
    box.append(h('p', { text: `Vous avez ${favs.length} favoris, la comparaison en montre ${MAX} au plus.` }), h('div', { class: 'cmp-pick-list' }, rows), hint, gone,
      h('div', { class: 'cmp-dlg-acts' }, go, h('button', { class: 'btn ghost', type: 'button', text: 'Annuler', onclick: close })));
  });
}
// A whole new selection (the favourites): it replaces mine, with a way back.
function useSelection(codes) {
  const before = cur().slice();
  save(codes);
  if (before.length && before.join() !== codes.join()) toast('Votre sélection à comparer a été remplacée par ces favoris.', { action: 'Annuler', onAction: () => save(before) });
  go(codes);
}
const allFavs = () => S.groups.filter(g => stateOf(g).favourite).sort((a, b) => (a.result.cut - b.result.cut) || (b.result.score - a.result.score));
const myFavs = () => allFavs().filter(g => !isGone(g));      // the withdrawn favourites are left out, unless asked for in the picker
function compareFavourites() {
  const favs = myFavs(), w = goneWords(allFavs().length - favs.length, false, 'favs');
  if (favs.length > MAX) pickFavourites(favs);
  else if (favs.length >= 2) {
    useSelection(favs.map(g => g.code));
    if (w) toast(`${w.text} dans cette comparaison.`, { action: w.action, onAction: () => pickFavourites(splitGone(allFavs(), true).list, true) });
  }
}
// The shortcut of the favourites page, beside the sort control; only with two favourites or more.
function favButton() {
  const bar = $('fav-bar'); if (!bar || !S.loaded) return;
  let b = $('cmp-favs');
  if (!b) { b = h('button', { class: 'btn cmp-favs', type: 'button', id: 'cmp-favs', onclick: compareFavourites }, icon(ICO.cols), h('span', { text: 'Comparer mes favoris' })); bar.append(b); }
  b.hidden = myFavs().length < 2;
}

// ------------------------------------------------------------------------------------------------ tray
let trayEl = null, trayCodes = [];
function drawTray() {
  if (!S.loaded) return;
  const groups = groupsOf(cur()), n = groups.length;
  if (!trayEl) {
    trayEl = h('aside', { class: 'cmp-tray', id: 'cmp-tray', 'aria-label': 'Appartements à comparer', hidden: true });
    document.body.append(trayEl);
  }
  const show = n > 0 && !isOpen();
  document.body.classList.toggle('cmp-tray-on', show);
  if (!show) { trayEl.hidden = true; trayEl.classList.remove('in'); trayCodes = groups.map(g => g.code); return; }
  const chips = groups.map(g => { const b = h('button', { class: 'cmp-chip' + (trayCodes.includes(g.code) ? '' : ' new'), type: 'button', 'data-code': g.code, title: `Retirer de la comparaison : ${shortOf(g)}`, 'aria-label': `Retirer de la comparaison : ${shortOf(g)}`,
    onclick: () => toggle(g) }, thumb(g), h('i', { 'aria-hidden': 'true', text: '×' })); return b; });
  for (let i = n; i < Math.min(MAX, Math.max(2, n + 1)); i++) chips.push(h('span', { class: 'cmp-chip empty', 'aria-hidden': 'true' }));
  const goBtn = h('button', { class: 'btn primary cmp-go', type: 'button', id: 'cmp-go', disabled: n < 2, title: n < 2 ? 'Ajoutez au moins un deuxième appartement' : null, text: `Comparer (${n})`, onclick: () => go(cur()) });
  trayEl.replaceChildren(h('div', { class: 'cmp-chips' }, chips), goBtn,
    h('button', { class: 'cmp-clear', type: 'button', id: 'cmp-clear', text: 'vider', 'aria-label': 'Vider la comparaison',
      onclick: () => { const before = cur().slice(); save([]); toast('Comparaison vidée.', { action: 'Annuler', onAction: () => save(before) }); } }),
    h('span', { class: 'sr-only', role: 'status', 'aria-live': 'polite', text: `${n} appartement${n > 1 ? 's' : ''} à comparer sur ${MAX} au plus.${n < 2 ? ' Ajoutez-en un autre pour comparer.' : ''}` }));
  trayCodes = groups.map(g => g.code);
  if (trayEl.hidden) { trayEl.hidden = false; trayEl.getBoundingClientRect(); }
  trayEl.classList.add('in');
}

// ------------------------------------------------------------------------------------------------ the page
// V.codes: the columns shown. V.own: they are my selection (changes are kept); else a comparison received by its
// address, shown without touching mine.
const V = { codes: [], own: false /* until route() has read the address */, onlyDiff: false, closed: new Set(), longOpen: new Set(), internal: false, animate: false };
try { V.closed = new Set(JSON.parse(store.get('appart.compare.closed') || '[]')); } catch { /* none folded */ }
V.onlyDiff = store.get('appart.compare.diff') === '1';
let root = null, scroller = null, raf = 0;
const fulls = new Map(), photos = new Map();
const isOpen = () => document.body.classList.contains('view-compare');
const setUrl = () => { try { history.replaceState(history.state, '', encodeCompare(V.codes)); } catch { /* ignore */ } };
function go(codes) { V.internal = true; location.hash = encodeCompare(codes); }
function mount() {
  if (root) return root;
  root = h('section', { id: 'compare', class: 'cmpv', 'aria-label': 'Comparaison', hidden: true });
  document.querySelector('main').append(root);
  return root;
}
async function storeReady() { for (let i = 0; i < 300 && !S.loaded; i++) await sleep(100); }
function route() {
  const r = decodeCompare(location.hash);
  if (!r) {
    if (isOpen()) { document.body.classList.remove('view-compare'); if (root) root.hidden = true; V.internal = false; drawTray(); }
    return;
  }
  const opening = !isOpen();
  mount().hidden = false;
  document.body.classList.add('view-compare');
  if (opening) { window.scrollTo({ top: 0, behavior: 'auto' }); V.animate = true; }
  if (!S.loaded) { root.replaceChildren(h('p', { class: 'dim cmp-wait', text: 'Chargement de la comparaison' })); storeReady().then(route); return; }
  const mine = cur();
  // a flat of the link, or of my selection, may be in the second part of the list (excluded by every profile's cuts,
  // withdrawn): nothing is decided, and above all no selection is rewritten, before every listing is in
  if (S.pending === 'loading' && [...r.codes, ...mine].some(c => !groupOf(c))) {
    root.replaceChildren(h('p', { class: 'dim cmp-wait', role: 'status', text: 'Chargement du reste des annonces…' })); whenWhole().then(route); return;
  }
  if (!r.codes.length) { V.codes = mine.slice(); V.own = true; if (V.codes.length) setUrl(); }
  else {
    const known = groupsOf(r.codes).map(g => g.code), mineNow = groupsOf(mine).map(g => g.code);
    V.codes = r.codes;
    if (!mineNow.length && known.length) { save(known); V.own = true; }      // nothing of my own to lose: the link becomes my selection
    else { V.own = known.length === mineNow.length && known.every(c => mineNow.includes(c)); if (V.own && known.join() !== mineNow.join()) save(known); }
  }
  drawTray();
  render();
}
function leave() {
  if (V.internal && history.length > 1) { history.back(); return; }
  history.pushState(null, '', location.pathname + location.search); route(); window.scrollTo({ top: 0, behavior: 'auto' });
}
// A change of the columns made on the page: kept in my selection when the comparison is mine, in the address always.
function setCodes(next) {
  V.codes = next;
  if (V.own) save(next); else { setUrl(); render(); }
}
const queue = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(render); };

// One flat per column: the list holds slim listings, the full one is fetched once and the table is redrawn.
function flatsNow() {
  return groupsOf(V.codes).map(g => {
    let f = fulls.get(g.key);
    if (!f) { f = { g: null, full: null, failed: false }; fulls.set(g.key, f); }
    // a reload of the data builds new groups: the full listing is fetched again, the one already shown stays meanwhile
    if (f.g !== g) { f.g = g; fullOf(g).then(full => { if (f.g === g) { f.full = full; f.failed = false; } }, () => { if (f.g === g) f.failed = !f.full; }).then(queue); }
    const shown = f.full || g;
    return { code: g.code, g: shown, base: g, l: shown.l, r: g.result, o: g.other || null, full: !!f.full || f.failed, failed: f.failed };
  });
}
function photoOf(g) {
  let p = photos.get(g.key);
  if (!p || p.g !== g) { p = { g, el: photoBrowser(g) }; photos.set(g.key, p); }
  return p.el;
}
async function copyLink() {
  const url = new URL(encodeCompare(groupsOf(V.codes).map(g => g.code)), location.href).href;
  try { await navigator.clipboard.writeText(url); toast('Lien de la comparaison copié.'); }
  catch { window.prompt('Copiez ce lien :', url); }
}
function setStatusOf(g, next) {
  const prev = stateOf(g).status;
  if (next === prev) return;
  setStatus(g, next);
  if (next === 'ecarte') {
    const o = stateOf(g).favs.filter(p => p !== '*' && p !== S.profile);
    toast(`Annonce écartée${scorers().length > 2 ? ' pour tout le foyer' : scorers().length === 2 ? ' pour vous deux' : ''}${o.length ? ` (${o.map(profileName).join(', ')} ${o.length > 1 ? "l'ont" : "l'a"} en favori)` : ''}.`, { action: 'Annuler', onAction: () => setStatus(g, prev, { undo: true }) });
  }
}
const FURTHER = ['contacte', 'visite_prevue', 'visite', 'candidate'];

function render() {
  if (!isOpen() || !S.loaded) return;
  const flats = flatsNow(), n = flats.length, missing = V.codes.length - n;
  const focusKey = document.activeElement && root.contains(document.activeElement) ? document.activeElement.dataset.fk : null;
  const keep = scroller ? [scroller.scrollLeft, scroller.scrollTop] : [0, 0];
  const pageY = window.scrollY;      // the page is rebuilt below: for an instant it is empty and the browser clamps the scroll
  const o = peer(), env = { settings: S.settings, household: S.household, now: S.now, myName: S.profile ? profileName(S.profile) : null, otherName: o && S.profile && !S.formulaOff ? profileName(o) : null };
  const short = flats.map(f => shortOf(f.base));
  const kids = [];
  // ---- head
  const diffBtn = h('button', { class: 'cmp-switch', type: 'button', role: 'switch', id: 'cmp-diff', 'data-fk': 'diff', 'aria-checked': V.onlyDiff ? 'true' : 'false',
    onclick: () => { V.onlyDiff = !V.onlyDiff; store.set('appart.compare.diff', V.onlyDiff ? '1' : '0'); render(); } }, h('i', { 'aria-hidden': 'true' }), h('span', { text: 'Ne montrer que les différences' }));
  kids.push(h('header', { class: 'cmp-head' },
    h('a', { class: 'cmp-back', href: './', text: '← Retour', onclick: e => { e.preventDefault(); leave(); } }),
    h('h1', { text: n >= 2 ? `${n} appartements côte à côte` : 'Comparer des appartements' }),
    h('p', { class: 'summary', text: n >= 2 ? 'Une colonne par appartement, les mêmes lignes pour tous. Le meilleur de chaque ligne est coché ; une valeur que l\'annonce ne donne pas est « non précisé », jamais devinée.' : '' }),
    n >= 2 ? h('div', { class: 'cmp-bar' }, diffBtn,
      h('button', { class: 'btn small', type: 'button', id: 'cmp-copy', 'data-fk': 'copy', onclick: copyLink }, icon(ICO.link), h('span', { text: 'Copier le lien' })),
      h('button', { class: 'btn small', type: 'button', id: 'cmp-print', 'data-fk': 'print', onclick: () => window.print() }, icon(ICO.print), h('span', { text: 'Imprimer' }))) : null));
  if (!V.own && n) kids.push(h('div', { class: 'callout cmp-shared', id: 'cmp-shared' }, h('span', { text: `Comparaison reçue par lien. Votre propre sélection (${groupsOf(cur()).length} appartement${groupsOf(cur()).length > 1 ? 's' : ''}) n'est pas modifiée.` }),
    h('span', { class: 'cmp-shared-acts' }, h('button', { class: 'btn small', type: 'button', id: 'cmp-adopt', text: 'En faire ma sélection', onclick: () => { V.own = true; save(flats.map(f => f.code)); } }),
      h('button', { class: 'btn small ghost', type: 'button', id: 'cmp-mine', text: 'Voir la mienne', onclick: () => go(cur()) }))));
  if (missing > 0) kids.push(h('p', { class: 'callout cmp-missing', text: `${missing} appartement${missing > 1 ? 's' : ''} de cette comparaison ${missing > 1 ? 'ne sont' : "n'est"} plus dans la base (retiré${missing > 1 ? 's' : ''} depuis longtemps, ou lien incomplet).` }));
  if (flats.some(f => f.failed)) kids.push(h('p', { class: 'callout', text: "Le détail complet d'une annonce n'a pas pu être chargé : certaines lignes restent « non précisé ». Vérifiez la connexion puis rechargez." }));
  if (n < 2) {
    kids.push(h('div', { class: 'empty cmp-empty', id: 'cmp-empty' }, h('strong', { text: n ? 'Il en faut au moins deux' : 'Rien à comparer pour le moment' }),
      h('p', { text: n ? `Un seul appartement est sélectionné (${short[0]}). Ajoutez-en un autre avec le bouton « Comparer » de sa carte.` : `Touchez « Comparer » sur les cartes des appartements qui vous intéressent (${MAX} au plus), puis ouvrez la comparaison depuis la barre qui apparaît en bas de l'écran.` }),
      h('div', { class: 'empty-actions' }, h('button', { class: 'btn primary', type: 'button', text: 'Voir les annonces', onclick: () => { history.pushState(null, '', location.pathname + location.search); route(); } }),
        myFavs().length >= 2 ? h('button', { class: 'btn', type: 'button', text: 'Comparer mes favoris', onclick: compareFavourites }) : null)));
    scroller = null;
    root.replaceChildren(...kids);
    return;
  }
  // ---- summary: what sets each flat apart from the others
  const sum = summarize(flats, env);
  kids.push(h('section', { class: 'cmp-sum', 'aria-labelledby': 'cmp-sum-title' }, h('div', { class: 'cmp-sum-grid', style: `--n:${n}` },
    h('div', { class: 'cmp-sum-intro' }, h('h2', { id: 'cmp-sum-title', text: 'En bref' }),
      h('p', { class: 'dim cmp-sum-note', text: `Ce qui distingue chacun des autres, dans l'ordre de ce qui pèse le plus dans ${env.myName ? `la formule de ${env.myName}` : 'les réglages du score'}.` })),
    flats.map((f, i) => h('article', { class: 'cmp-sum-card', 'data-code': f.code, style: `--i:${i}` },
      h('h3', {}, h('span', { class: 'cmp-letter', text: LETTERS[i] }), h('span', { text: `${f.l.city || 'Ville ?'}, ${costText(f.l)}` })),
      sum[i].pros.length ? h('ul', { class: 'cmp-pros', 'aria-label': 'Avantages' }, sum[i].pros.map(t => h('li', { text: t }))) : null,
      sum[i].cons.length ? h('ul', { class: 'cmp-cons', 'aria-label': 'Faiblesses' }, sum[i].cons.map(t => h('li', { text: t }))) : null,
      sum[i].pros.length || sum[i].cons.length ? null : h('p', { class: 'dim', text: 'Rien ne le distingue nettement des autres.' }))))));

  // ---- table
  const table = buildTable(flats, env), hidden = table.reduce((a, g) => a + g.total - g.differing, 0);
  const col = i => ({ 'data-col': i });
  const move = (i, to) => setCodes(selMove(flats.map(f => f.code), i, to));
  const idCell = (f, i) => {
    const g = f.base, st = stateOf(g), ring = makeRing('small'); ring.set(g.result.score, g.result.cut);
    const fav = h('button', { class: 'fav', type: 'button', 'data-fk': `fav:${f.code}`, 'aria-pressed': st.favourite ? 'true' : 'false', 'aria-label': `Favori : ${short[i]}`, title: st.favourite ? 'Retirer de mes favoris' : 'Ajouter à mes favoris', text: '★', onclick: () => setFav(g, !stateOf(g).favourite) });
    const grip = h('span', { class: 'cmp-grip', draggable: 'true', title: 'Glisser pour changer l\'ordre des colonnes', 'aria-hidden': 'true' }, icon(ICO.grip));
    grip.addEventListener('dragstart', e => { drag = i; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', f.code); const th = grip.closest('th'); if (th && e.dataTransfer.setDragImage) e.dataTransfer.setDragImage(th, 20, 20); root.classList.add('dragging'); });
    grip.addEventListener('dragend', () => { drag = null; root.classList.remove('dragging'); for (const c of root.querySelectorAll('.drop')) c.classList.remove('drop'); });
    return h('th', { scope: 'col', class: 'cmp-id', id: `cmp-col-${i}`, ...col(i), 'data-code': f.code }, h('div', { class: 'cmp-id-top' }, h('span', { class: 'cmp-letter', text: LETTERS[i] }), grip,
      h('button', { class: 'cmp-mini', type: 'button', 'data-fk': `left:${f.code}`, disabled: i === 0, 'aria-label': `Déplacer vers la gauche : ${short[i]}`, title: 'Déplacer vers la gauche', text: '‹', onclick: () => move(i, i - 1) }),
      h('button', { class: 'cmp-mini', type: 'button', 'data-fk': `right:${f.code}`, disabled: i === n - 1, 'aria-label': `Déplacer vers la droite : ${short[i]}`, title: 'Déplacer vers la droite', text: '›', onclick: () => move(i, i + 1) }),
      h('button', { class: 'cmp-mini cmp-remove', type: 'button', 'aria-label': `Retirer de la comparaison : ${short[i]}`, title: 'Retirer de la comparaison', text: '×', onclick: () => setCodes(selRemove(flats.map(x => x.code), f.code)) })),
      h('div', { class: 'cmp-id-main' }, ring.el, h('div', { class: 'cmp-id-txt' }, h('b', { class: 'cmp-price', text: costText(f.l) }), h('small', { text: 'par mois' }), h('span', { class: 'cmp-city', text: [f.l.city, f.l.postal_code].filter(Boolean).join(' ') || 'Ville ?' })), fav));
  };
  const head = h('thead', {},
    h('tr', { class: 'cmp-photos' }, h('td', { class: 'cmp-corner' }), flats.map((f, i) => h('td', { ...col(i) }, photoOf(f.base)))),
    h('tr', { class: 'cmp-ids' }, h('th', { scope: 'col', class: 'cmp-corner' }, h('span', { class: 'sr-only', text: 'Critère' })), flats.map(idCell)));
  // decision rows: where the two of you stand on each flat; they use the favourites and the shared status, nothing else
  const rowH = (text, sub) => h('th', { scope: 'row' }, h('span', { class: 'cmp-label', text }), sub ? h('small', { text: sub }) : null);
  const firstUrl = g => { const m = g.members.find(x => x.url && /^https?:\/\//.test(x.url)); return m ? m.url : null; };
  const decide = h('tbody', { class: 'cmp-decide' },
    h('tr', { 'data-row': 'links' }, rowH('Fiche'), flats.map((f, i) => h('td', { ...col(i) }, h('div', { class: 'cmp-acts' },
      h('button', { class: 'btn small', type: 'button', 'data-fk': `detail:${f.code}`, 'aria-label': `Détail : ${short[i]}`, text: 'Détail', onclick: () => emit('open-details', f.base) }),
      firstUrl(f.base) ? h('a', { class: 'btn small', href: firstUrl(f.base), target: '_blank', rel: 'noopener noreferrer', 'aria-label': `Voir l'annonce d'origine dans un nouvel onglet : ${short[i]}`, text: 'Annonce ↗' }) : h('span', { class: 'dim', text: 'lien indisponible' }))))),
    !canWrite() ? null : h('tr', { 'data-row': 'verdict' }, rowH('Votre avis', S.me ? profileName(S.me) : null), flats.map((f, i) => {
      const g = f.base, st = stateOf(g);
      const v = (key, glyph, text, pressed, title, act) => h('button', { class: `cmp-v ${key}`, type: 'button', 'data-fk': `${key}:${f.code}`, 'aria-pressed': pressed ? 'true' : 'false', title, onclick: act }, h('span', { 'aria-hidden': 'true', text: glyph }), h('span', { text }));
      return h('td', { ...col(i) }, h('div', { class: 'cmp-verdict', role: 'group', 'aria-label': `Votre avis : ${short[i]}` },
        v('like', '👍', 'Me plaît', st.favourite, 'Dans mes favoris (personnel)', () => setFav(g, !stateOf(g).favourite)),
        v('visit', '👀', 'À visiter', st.status === 'a_contacter' || FURTHER.includes(st.status) && st.status !== 'candidate' && st.status !== 'visite', 'Statut partagé « À contacter », et dans mes favoris', () => {
          const s = stateOf(g);
          if (s.status === 'a_contacter') { setStatusOf(g, 'nouveau'); return; }
          if (FURTHER.includes(s.status)) { toast(`Vous en êtes déjà plus loin : statut « ${STATUS_LABELS[s.status]} ».`); return; }
          if (!s.favourite) setFav(g, true);
          setStatusOf(g, 'a_contacter');
        }),
        v('out', '👎', 'Écarter', st.status === 'ecarte', `Statut partagé « Écarté » : sort de la liste${scorers().length > 1 ? ' pour tout le foyer' : ''}`, () => setStatusOf(g, stateOf(g).status === 'ecarte' ? 'nouveau' : 'ecarte'))));
    })),
    h('tr', { 'data-row': 'status' }, rowH('Statut', 'partagé'), flats.map((f, i) => h('td', { ...col(i) }, !canWrite() ? h('span', { class: 'cmp-status-ro', text: STATUS_LABELS[stateOf(f.base).status] || stateOf(f.base).status }) : menuSelect({ id: `cmp-status-${i}`, name: `Statut de suivi, partagé : ${short[i]}`, cls: 'cmp-status',
      groups: [{ label: null, options: Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label })) }], value: stateOf(f.base).status, onChange: v => setStatusOf(f.base, v) }).el))),
    scorers().length < 2 ? null : h('tr', { 'data-row': 'favs' }, rowH('Favoris', 'de chacun'), flats.map((f, i) => { const favs = stateOf(f.base).favs;
      return h('td', { ...col(i) }, h('div', { class: 'cmp-favs-who' }, scorers().map(p => h('span', { class: 'cmp-who' + (favs.includes(p.id) ? ' on' : '') }, h('i', { class: `ini ${memberClass(p.id)}${p.id === S.profile ? ' me' : ''}`, 'aria-hidden': 'true', text: initial(p.id) }),
        h('span', { text: `${profileName(p.id)} : ${favs.includes(p.id) ? '★ favori' : 'non'}` }))))); })));

  const bodies = table.map(grp => {
    const open = !V.closed.has(grp.id), rows = V.onlyDiff ? grp.rows.filter(r => !r.equal) : grp.rows;
    const gh = h('tr', { class: 'cmp-ghead' }, h('th', { scope: 'rowgroup', colspan: n + 1 }, h('div', { class: 'cmp-gh' },
      h('button', { type: 'button', class: 'cmp-fold', id: `cmp-g-${grp.id}`, 'data-fk': `g:${grp.id}`, 'aria-expanded': open ? 'true' : 'false',
        onclick: () => { if (V.closed.has(grp.id)) V.closed.delete(grp.id); else V.closed.add(grp.id); store.set('appart.compare.closed', JSON.stringify([...V.closed])); render(); } },
        h('i', { class: 'cmp-caret', 'aria-hidden': 'true' }), h('span', { text: grp.label })),
      h('span', { class: 'cmp-gcount', text: grp.differing ? `${grp.differing} différence${grp.differing > 1 ? 's' : ''} sur ${grp.total} lignes` : `${grp.total} lignes identiques` }))));
    return h('tbody', { class: 'cmp-group' + (open ? '' : ' closed'), 'data-group': grp.id }, gh,
      rows.length ? rows.map(r => rowEl(r, flats)) : h('tr', { class: 'cmp-none' }, h('th', { scope: 'row', colspan: n + 1 }, h('span', { class: 'dim', text: 'Aucune différence dans ce groupe.' }))));
  });
  const tbl = h('table', { class: 'cmp-table', style: `--n:${n}` }, h('caption', { class: 'sr-only', text: `Comparaison de ${n} appartements : ${short.join(' ; ')}` }),
    h('colgroup', {}, h('col', { class: 'cmp-c0' }), flats.map(() => h('col', { class: 'cmp-c' }))), head, decide, bodies);
  // drag a column by its handle onto another column
  tbl.addEventListener('dragover', e => { const c = e.target.closest('[data-col]'); if (drag === null || !c) return; e.preventDefault(); e.dataTransfer.dropEffect = 'move';
    for (const x of tbl.querySelectorAll('.drop')) if (x.dataset.col !== c.dataset.col) x.classList.remove('drop');
    if (+c.dataset.col !== drag) for (const x of tbl.querySelectorAll(`[data-col="${c.dataset.col}"]`)) x.classList.add('drop'); });
  tbl.addEventListener('drop', e => { const c = e.target.closest('[data-col]'); if (drag === null || !c) return; e.preventDefault(); const from = drag; drag = null; root.classList.remove('dragging'); if (+c.dataset.col !== from) move(from, +c.dataset.col); });
  if (!scroller) { scroller = h('div', { class: 'cmp-scroll', id: 'cmp-scroll', tabindex: 0, role: 'region', 'aria-label': 'Tableau comparatif' }); scroller.addEventListener('scroll', pagerSync, { passive: true }); }
  scroller.replaceChildren(tbl);
  const pager = n > 2 ? h('nav', { class: 'cmp-pager', id: 'cmp-pager', 'aria-label': 'Colonnes affichées, deux par deux' },
    h('button', { class: 'cmp-mini', type: 'button', id: 'cmp-pg-prev', 'data-fk': 'pg-prev', 'aria-label': 'Les deux appartements précédents', text: '‹', onclick: () => pageBy(-1) }),
    h('span', { class: 'cmp-pg-dots' }, flats.map((f, i) => h('i', { class: 'cmp-pg-dot', 'data-i': i, text: LETTERS[i] }))), h('span', { class: 'cmp-pg-label', id: 'cmp-pg-label', 'aria-live': 'polite' }),
    h('button', { class: 'cmp-mini', type: 'button', id: 'cmp-pg-next', 'data-fk': 'pg-next', 'aria-label': 'Les deux appartements suivants', text: '›', onclick: () => pageBy(1) })) : null;
  kids.push(V.onlyDiff ? h('p', { class: 'dim cmp-hidden-note', id: 'cmp-hidden-note', text: hidden ? `${hidden} ligne${hidden > 1 ? 's' : ''} identique${hidden > 1 ? 's' : ''} masquée${hidden > 1 ? 's' : ''}.` : 'Aucune ligne identique à masquer.' }) : null, pager, scroller);
  root.classList.toggle('only-diff', V.onlyDiff);
  root.replaceChildren(...kids);
  scroller.scrollLeft = keep[0]; scroller.scrollTop = keep[1];
  if (!V.animate && Math.abs(window.scrollY - pageY) >= 1) window.scrollTo({ top: pageY, behavior: 'instant' });      // a redraw (star, status, column moved) never moves the page; opening goes to the top (route)
  pagerSync();
  if (focusKey) { const el = root.querySelector(`[data-fk="${focusKey}"]`); if (el && !el.disabled) el.focus({ preventScroll: true }); }
  // the bars grow once, when the page opens; a later redraw sets them at once
  const bars = [...root.querySelectorAll('.cmp-bar-fill')];
  if (V.animate) { V.animate = false; root.classList.add('enter'); requestAnimationFrame(() => requestAnimationFrame(() => { for (const b of bars) b.style.transform = `scaleX(${b.dataset.v})`; })); setTimeout(() => root && root.classList.remove('enter'), 900); }
  else for (const b of bars) b.style.transform = `scaleX(${b.dataset.v})`;
  for (const k of photos.keys()) if (!flats.some(f => f.base.key === k)) photos.delete(k);
  for (const k of fulls.keys()) if (!flats.some(f => f.base.key === k)) fulls.delete(k);
}
let drag = null;

// One row of the table. Every text is a text node; a mark is said in words for a screen reader.
function rowEl(r, flats) {
  const long = r.cells.some(c => c.long), openLong = V.longOpen.has(r.id);
  const th = h('th', { scope: 'row' }, r.crit ? (() => { const sw = h('i', { class: 'crit-sw', 'aria-hidden': 'true' }); sw.style.background = critColor(r.crit, S.settings); return sw; })() : null, h('span', { class: 'cmp-label', text: r.label }),
    r.crit ? h('small', { text: `poids ${String(Math.round((S.settings.weights[r.crit] || 0) * 10) / 10).replace('.', ',')}` }) : null,
    long ? h('button', { class: 'cmp-more', type: 'button', 'data-fk': `more:${r.id}`, 'aria-expanded': openLong ? 'true' : 'false', text: openLong ? 'réduire' : 'tout lire', onclick: () => { if (openLong) V.longOpen.delete(r.id); else V.longOpen.add(r.id); render(); } }) : null);
  return h('tr', { 'data-row': r.id, class: [r.equal ? 'equal' : '', long && !openLong ? 'clamp' : ''].filter(Boolean).join(' ') || null }, th, r.cells.map((c, i) => cellEl(c, r.marks[i], i)));
}
function routeEl(o) {
  const mode = { walk: 'à pied', bike: 'à vélo' }[o.access_mode || o.mode] || '';
  return h('small', { class: 'cmp-route' }, `${isNum(o.access) ? `${Math.round(o.access)} min ` : ''}${mode}, `, lineBadge(o.line), o.station || 'gare ?',
    o.transfer ? [', puis ', lineBadge(o.transfer.line), `à ${o.transfer.via || 'la correspondance'}`] : ', direct');
}
function cellEl(c, mark, i) {
  const cls = ['cmp-td', mark, c.unknown ? 'unk' : '', c.loading ? 'loading' : '', c.warn ? 'warn' : '', c.long ? 'long' : ''].filter(Boolean).join(' ');
  const val = h('span', { class: 'cmp-val' + (c.strong ? ' strong' : '') + (c.letter ? ' cmp-dpe' : '') },
    c.check === true ? h('b', { class: 'cmp-yes', 'aria-hidden': 'true', text: '✓ ' }) : c.check === false ? h('b', { class: 'cmp-no', 'aria-hidden': 'true', text: '✗ ' }) : null, c.t);
  if (c.letter) val.dataset.l = c.t;
  let bar = null;
  if (isNum(c.bar)) { const fill = h('i', { class: 'cmp-bar-fill', 'data-v': Math.max(0, Math.min(1, c.bar)).toFixed(3) }); fill.style.background = critColor(c.crit, S.settings); bar = h('span', { class: 'cmp-barline' + (c.neutral ? ' neutral' : ''), 'aria-hidden': 'true' }, fill); }
  return h('td', { class: cls, 'data-col': i },
    h('div', { class: 'cmp-cell' }, h('div', { class: 'cmp-main' }, val,
      mark === 'best' ? [h('span', { class: 'cmp-mark', 'aria-hidden': 'true', text: '✓' }), h('span', { class: 'sr-only', text: ', le meilleur' })] : mark === 'worst' ? [h('span', { class: 'cmp-mark', 'aria-hidden': 'true', text: '▾' }), h('span', { class: 'sr-only', text: ', le moins bon' })] : null,
      c.points ? h('span', { class: 'cmp-points', text: c.points }) : null,
      (c.flags || []).map(f => h('i', { class: 'cmp-flag' + (f.includes('chats') ? ' cats' : ''), text: f }))),
    bar,
    c.route ? routeEl(c.route) : c.note ? h('small', { class: 'cmp-note', text: c.note }) : null,
    c.lines && c.lines.length ? h('ul', { class: 'cmp-lines' }, c.lines.map(t => h('li', { text: t }))) : null,
    c.links ? h('ul', { class: 'cmp-lines cmp-links' }, c.links.map(x => h('li', {}, x.url ? h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer', title: `Ouvrir l'annonce sur ${x.source} dans un nouvel onglet`, text: x.text }) : x.text))) : null));
}

// ---- phone: two columns at a time; the pager jumps from pair to pair, a swipe moves column by column
function colWidth() { const c = scroller && scroller.querySelector('th.cmp-id'); return c ? c.getBoundingClientRect().width : 0; }
function pageBy(d) {
  const w = colWidth(); if (!w) return;
  const first = Math.round(scroller.scrollLeft / w), n = scroller.querySelectorAll('th.cmp-id').length;
  const next = Math.max(0, Math.min(n - 2, d > 0 ? first + 2 : first - 2));
  scroller.scrollTo({ left: next * w, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}
function pagerSync() {
  const p = root && root.querySelector('#cmp-pager'); if (!p || !scroller) return;
  const w = colWidth(), n = scroller.querySelectorAll('th.cmp-id').length; if (!w) return;
  const first = Math.max(0, Math.min(n - 2, Math.round(scroller.scrollLeft / w)));
  p.querySelectorAll('.cmp-pg-dot').forEach((d, i) => d.classList.toggle('on', i === first || i === first + 1));
  $('cmp-pg-label').textContent = `${LETTERS[first]} et ${LETTERS[first + 1]} sur ${n}`;
  $('cmp-pg-prev').disabled = first === 0; $('cmp-pg-next').disabled = first >= n - 2;
}

// ------------------------------------------------------------------------------------------------ start
function init() {
  // a primary tab closes this view (it is not one of them)
  const tabs = document.querySelector('.tabs');
  if (tabs) tabs.addEventListener('click', e => { if (isOpen() && e.target.closest('button[data-tab]')) { history.replaceState(null, '', location.pathname + location.search); route(); } }, true);
  window.addEventListener('hashchange', route);
  window.addEventListener('popstate', route);
  // printing: always on the light palette, whatever the theme of the screen
  const html = document.documentElement; let themeBefore;
  window.addEventListener('beforeprint', () => { if (!isOpen()) return; themeBefore = html.getAttribute('data-theme'); html.setAttribute('data-theme', 'light'); });
  window.addEventListener('afterprint', () => { if (themeBefore === undefined) return; if (themeBefore === null) html.removeAttribute('data-theme'); else html.setAttribute('data-theme', themeBefore); themeBefore = undefined; });
  on('state', () => { favButton(); if (isOpen()) queue(); });
  on('feeds', () => { if (S.loaded) sync(); });
  on('more', () => { if (S.loaded) sync(); });                      // the rest of the listings came in: flats of my selection among them                     // after a reload of the data: the other profile's stars, new groups
  if (tabs) tabs.addEventListener('click', () => setTimeout(favButton));
  on('profile', () => { selFor = null; sync(); if (isOpen()) route(); });
  route();
  storeReady().then(() => { sync(); window.__compare = { V, selection: () => cur().slice(), save, route }; });
}
if (typeof document !== 'undefined' && document.querySelector) { try { init(); } catch (e) { console.error('compare', e); } }
