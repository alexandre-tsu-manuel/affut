// Entry point: wiring of the views. State lives in store.js, scoring in scoring.js.
import { h, fmt0, parseDate, sourceName } from './util.js';
import { S, loadAll, refreshData, rescore, visible, belongs, sorted, counts, withdrawnCount, isDirty, dirtyProfiles, saveSettings, saveView, on, isNew, stateOf, setFav, setStatus, profileName, peer, newFavsBy, otherNewFavs, scorers, canScore, canWrite, resetDraft, reloadHousehold, setLens, fullOf, serverSearch, whenWhole, ackSofaCut, searchQuery, searchSplit, serverHit } from './store.js';
import { describe, namesOneAd } from './search.js';
import { clone } from './scoring.js';
import { settle, fate, CONTROLS, isGone, goneWords, openMemory } from './listkeep.js';
import { initFilters, syncFilters, sortControl, sortWords, sortNoteOf, active, lastActive, removeOne, resetFilters as clearViewFilters } from './filtersview.js';
import { buildCard, buildFavCard, buildMini, buildSheetContent, photo, factsText, destLines, costText } from './cards.js';
import { buildPanel } from './panel.js';
import { installTips } from './gloss.js';
import { toast, openSheet, closeSheet, installSheets, swipeToClose, flip, isPhone, makeRing } from './ui.js';
import { createMap } from './mapview.js';
import { clusterPanel } from './mapcluster.js';
import { renderMarket } from './market.js';
import { renderQuestions } from './questionsview.js';
import { noticeEl, myName, otherName } from './duoview.js';
import { mountLogo } from '../brand/logo.js';
import { drawMenu, bindMenu, openAccount, openModule, maybeOpenSetup, ACCOUNT_HASH } from './accountview.js';
import { can } from './household.js';

const $ = id => document.getElementById(id);
const REFRESH_MS = 3 * 60 * 1000;
const cards = new Map(), favCards = new Map();
let tab = 'list', shown = [], sheetContent = null, sheetGroup = null, mapSel = null, marketDrawn = false, logo = null;
// The tab and the open listing live in the URL: #favoris, #carte:k3f9zq ... (a short link a/<code> lands on #a:<code>)
const TABS = ['list', 'fav', 'questions', 'map', 'market'], SLUG = { list: 'annonces', fav: 'favoris', questions: 'questions', map: 'carte', market: 'marche' };
const parseHash = () => { const [a, code] = decodeURIComponent(location.hash.slice(1)).split(':'); const t = Object.keys(SLUG).find(k => SLUG[k] === a); return { tab: t || 'list', code: code || null }; };
const urlFor = (t, code) => (t === 'list' && !code ? location.pathname + location.search : `#${code && t === 'list' ? 'a' : SLUG[t]}${code ? ':' + code : ''}`);
const setUrl = (t, code, push) => { try { history[push ? 'pushState' : 'replaceState'](null, '', urlFor(t, code)); } catch { /* ignore */ } };

// ---- detail: always in the sheet (side sheet on a desktop, bottom sheet on a phone)
const ctx = {
  async openDetails(g, push = true) {
    g = g.base || g;
    if (sheetContent) sheetContent.hide();
    sheetContent = null; sheetGroup = g;
    $('sheet-body').replaceChildren(h('p', { class: 'dim sheet-wait', text: 'Chargement du détail' }));
    $('sheet-body').scrollTop = 0;
    if (push && g.code && parseHash().code !== g.code) setUrl(tab, g.code, true);
    openSheet($('sheet'), { onClose: () => { if (sheetContent) sheetContent.hide(); sheetContent = null; sheetGroup = null; if (parseHash().code) setUrl(tab, null, false); } });
    $('sheet-close').focus({ preventScroll: true });
    // the list holds slim listings: the full one (description, all photos, history...) is fetched now
    let full = g, failed = false;
    try { full = await fullOf(g); } catch { failed = true; }
    if (sheetGroup !== g) return;                      // closed or replaced meanwhile
    sheetContent = buildSheetContent(full);
    $('sheet-body').replaceChildren(failed ? h('p', { class: 'callout', text: "Le détail complet n'a pas pu être chargé (description, toutes les photos, historique). Vérifiez la connexion puis rouvrez la fiche." }) : null, sheetContent.el);
    sheetContent.show();
  },
  hover(key, on_) { if (tab === 'map') map.hover(on_ ? key : null); },
  sortNote: g => sortNoteOf(g),
  select(key, fly) { selectOnMap(key, fly); },
  // the score breakdown of a card, as the user left it: a card rebuilt without being asked (reload, regrouping,
  // another formula) opens it again, with the new figures. page: 'list' or 'fav' (each page has its own cards).
  unfold: (page, key) => ({ open: unfolded[page].is(key), onToggle: open => unfolded[page].set(key, open) }),
};
const unfolded = { list: openMemory(), fav: openMemory() };
const cardOf = g => { let c = cards.get(g.key); if (!c || c.g !== g) { c = buildCard(g, ctx); cards.set(g.key, c); } return c; };

// ---- lists that stay put (the list of flats, the favourites page)
// A star, a status, a duplicate reported, the periodic reload never rebuild a list nor move the page: the card
// concerned is updated where it is. Only an explicit change (sort, filters, search, profile, page) draws a list
// again in full. Between two of those the order is the one last drawn: a flat that no longer passes the filters
// keeps its place, dimmed, with a line that says why and offers to undo ("pinned"); one discarded leaves at once.
const snap = g => { const s = stateOf(g); return { fav: !!s.favourite, status: s.status, gone: isGone(g) }; };
// "3 annonces retirées masquées — Afficher": the one discreet line of a page that hides withdrawn flats (plain text).
function goneLine(el, words, id, onToggle) {
  el.hidden = !words;
  el.replaceChildren(...(words ? [words.text ? `${words.text} — ` : null, h('button', { type: 'button', id, text: words.action, onclick: onToggle })] : []));
  return el;
}
function keeper({ fresh, ok, favOnly }) {
  const K = { list: [], seen: new Map(), pinned: new Set() };
  // keepPlaces: after a reload of the data (new group objects): the fresh order, the pinned flats put back in place
  K.compute = keepPlaces => {
    let next = fresh();
    if (!keepPlaces) { K.pinned.clear(); K.seen = new Map(); K.list = next; }
    else {
      const old = K.seen;
      // a flat withdrawn while the page is open never leaves (nor jumps to the end) under the user's finger: it keeps
      // its place, dimmed, with a line that says so, until the list is drawn again in full
      const left = new Set(K.list.map(g => g.key).filter(k => isGone(S.byKey.get(k)) && old.has(k) && !old.get(k).gone));
      for (const k of left) K.pinned.add(k);
      if (left.size) next = next.filter(g => !left.has(g.key));
      const has = new Set(next);
      for (const k of [...K.pinned]) { const g = S.byKey.get(k); if (!g || g.key !== k || has.has(g)) K.pinned.delete(k); }
      K.list = settle(K.list.map(g => g.key), next.map(g => g.key), K.pinned).map(k => S.byKey.get(k));
      K.seen = new Map([...K.pinned].filter(k => old.has(k)).map(k => [k, old.get(k)]));
    }
    for (const g of K.list) if (!K.seen.has(g.key)) K.seen.set(g.key, snap(g));
    return K.list;
  };
  K.fate = g => {
    const f = fate({ ok: ok(g), before: K.seen.get(g.key), now: snap(g), favFilter: favOnly(), statusSort: S.view.sort.key === 'status' || S.view.sort.key === 'statusAt' });
    if (f && (f.kind === 'fav' || f.kind === 'filter' || f.kind === 'withdrawn')) K.pinned.add(g.key); else K.pinned.delete(g.key);
    return f;
  };
  K.undo = g => () => { const was = K.seen.get(g.key), now = snap(g); if (!was) return; if (was.fav !== now.fav) setFav(g, was.fav); if (was.status !== now.status) setStatus(g, was.status, { undo: true }); };
  // one flat changed state: true when the list itself must be drawn again (the flat comes in, or leaves at once)
  K.touch = g => {
    const i = K.list.indexOf(g);
    if (i < 0) return ok(g) ? 'in' : null;
    const f = K.fate(g);
    if (f && f.kind === 'gone') { K.list.splice(i, 1); K.seen.delete(g.key); return 'out'; }
    return 'same';
  };
  return K;
}
// The children of a list set to `els` by touching only what differs: no node is taken out and put back (the page
// would shrink for an instant and the browser would clamp the scroll), an unchanged list costs no DOM operation.
function syncChildren(box, els) {
  const want = new Set(els);
  for (const el of [...box.children]) if (!want.has(el)) el.remove();
  let cur = box.firstElementChild;
  for (const el of els) { if (el === cur) cur = cur.nextElementSibling; else box.insertBefore(el, cur); }
}
// Run `draw` (cards rebuilt, list recomputed) without moving what the user looks at: the first visible card stays at
// the same place on screen (the next ones are tried when it is gone), the focus and a note being typed are given back.
function keepView(draw) {
  const box = tab === 'fav' ? $('fav-cards') : tab === 'list' ? $('cards') : null, marks = [];
  if (box) for (const el of box.children) { const r = el.getBoundingClientRect(); if (r.bottom > 60 && r.height) { marks.push([el.dataset.key, r.top]); if (marks.length > 7) break; } }
  const a = document.activeElement, card = box && a && box.contains(a) ? a.closest('[data-key]') : null;
  const focus = card ? { key: card.dataset.key, i: [...card.querySelectorAll(CONTROLS)].indexOf(a), value: 'value' in a && a.tagName !== 'SELECT' ? a.value : null } : null;
  const mapTop = $('map-list').scrollTop;
  draw();
  const find = key => box && [...box.children].find(el => el.dataset.key === key);
  for (const [key, top] of marks) { const el = find(key); if (el) { const d = el.getBoundingClientRect().top - top; if (Math.abs(d) >= 1) window.scrollBy({ top: d, behavior: 'instant' }); break; } }
  if (focus && focus.i >= 0 && !(document.activeElement && box.contains(document.activeElement))) {
    const el = find(focus.key), to = el && el.querySelectorAll(CONTROLS)[focus.i];
    if (to) { if (focus.value && !to.value && to.tagName === 'TEXTAREA') to.value = focus.value; to.focus({ preventScroll: true }); }
  }
  if ($('map-list').scrollTop !== mapTop) $('map-list').scrollTop = mapTop;
}

// ---- list
const keptList = keeper({ fresh: visible, ok: belongs, favOnly: () => S.view.flags.includes('fav') });
function renderList(animate, keepPlaces = false) { shown = keptList.compute(keepPlaces); drawList(animate); }
// The cards of `shown` as it stands (never recomputed here). only: the one flat that changed, the others are not touched.
function drawList(animate, only = null) {
  const box = $('cards'), empty = $('empty');
  const slice = shown.slice(0, S.limit);
  const els = slice.map(g => { const c = cardOf(g); if (!only || only === g) { c.update(); c.setHint(keptList.fate(g), keptList.undo(g)); } return c.el; });
  const reorder = () => { syncChildren(box, els); };
  if (animate && box.children.length && !box.querySelector('.skeleton')) flip(box, reorder); else reorder();
  $('more').hidden = shown.length <= S.limit;
  $('more-btn').textContent = `Afficher plus (${fmt0(shown.length - S.limit)} restantes)`;
  const c = counts();
  empty.hidden = shown.length > 0;
  if (!shown.length) {
    let title, text, action = null;
    if (S.loadError) { title = 'Le serveur ne répond pas'; text = `${S.loadError}. Rechargez la page ; si l'erreur persiste, vérifiez que le serveur du tableau de bord tourne.`; }
    else if (!S.db.present) { title = 'Pas encore de base de données'; text = "La collecte n'a pas encore tourné : aucune annonce à afficher. Lancez une collecte, puis rechargez cette page."; }
    else if (S.db.error) { title = 'La base ne peut pas être lue'; text = `${S.db.error}. Vérifiez la collecte puis rechargez.`; }
    else if (!S.groups.length && S.pending === 'loading') { title = 'Chargement des annonces'; text = 'Les annonces arrivent.'; }
    else if (!S.groups.length) { title = 'Aucune annonce pour le moment'; text = 'La base existe mais ne contient encore aucune annonce. Elles apparaîtront ici après la prochaine collecte.'; }
    else {
      // friendly dead end: say what hides everything and offer to undo the last thing done (a filter or the search)
      const act = active(), last = lastActive(), q = S.filters.text.trim();
      title = 'Aucun appartement ne correspond';
      text = `${act.length ? `${act.length} filtre${act.length > 1 ? 's' : ''} actif${act.length > 1 ? 's' : ''}${q ? ' et une recherche' : ''} : rien ne passe pour le moment. ` : ''}${fmt0(c.total)} annonces suivies, dont ${fmt0(c.cut)} exclues par les seuils, ${fmt0(c.discarded)} écartées et ${fmt0(c.removed)} retirées.`;
      const undoText = q && (lastTouched === 'text' || !last);
      action = h('div', { class: 'empty-actions' },
        undoText ? h('button', { class: 'btn primary', id: 'empty-undo', text: 'Effacer la recherche', onclick: clearSearch })
          : last ? h('button', { class: 'btn primary', id: 'empty-undo', text: `Retirer le dernier filtre : ${last.label}`, onclick: () => removeOne(last.id) }) : null,
        act.length + (q ? 1 : 0) > 1 ? h('button', { class: 'btn', id: 'empty-reset', text: 'Tout réinitialiser', onclick: resetFilters }) : null);
    }
    empty.replaceChildren(ringsSvg(), h('strong', { text: title }), h('p', { text }), action);
  }
  headline();
}
function headline() {
  const c = counts(), sum = $('summary'), n = shown.length, s = n > 1 ? 's' : '';
  if (tab === 'fav') {
    $('headline').textContent = 'Favoris';
    sum.textContent = freshFavsText() + (favList().length ? 'Mêmes lignes dans chaque fiche, pour comparer côte à côte.' : '');
    return;
  }
  if (tab === 'questions') { $('headline').textContent = 'Questions'; sum.textContent = myName() && otherName() ? `Ce qui compte pour toi, ${myName()} : tes réponses règlent ton score et ton classement, pas ceux de ${otherName()}. Aucun montant à donner.` : 'Ce qui compte pour toi, pour régler ton score et ton classement des annonces. Aucun montant à donner.'; return; }
  if (tab === 'market') { $('headline').textContent = 'Le marché'; sum.textContent = 'Combien d\'annonces sont en ligne, combien arrivent, combien de temps elles restent.'; return; }
  $('headline').textContent = S.groups.length ? `${fmt0(n)} annonce${s}${n > 1 ? `, ${sortWords()}` : ''}` : 'Vos annonces';
  if (!S.groups.length && !S.pending) { sum.replaceChildren(); return; }
  // The flats no profile sees by default come in a second answer, right after the first paint (store.js): until they
  // are in, the count of the excluded ones is not known, and the line says so in its place; a failure is said too.
  const wait = S.pending === 'loading' ? h('span', { class: 'rest-note', id: 'rest-note', role: 'status', text: 'Chargement du reste des annonces…' })
    : S.pending === 'failed' ? h('span', { class: 'rest-note failed', id: 'rest-note', role: 'status' }, "Le reste des annonces n'a pas pu être chargé : les comptes et les filtres sont incomplets. ",
      h('button', { id: 'rest-retry', type: 'button', text: 'Réessayer', onclick: () => autoRefresh() }))
      : S.hubsPending ? h('span', { class: 'rest-note', id: 'rest-note', role: 'status', text: 'Chargement des temps vers les autres gares…' }) : null;
  // (the flats detected since the last visit are counted by the "Nouveautés" button beside "Filtres": filtersview.js)
  const gone = listGone();
  drawMapGone(gone);
  sum.replaceChildren(h('span', {},
    S.pending ? wait : c.cut && !S.view.showCut && !searchAll() ? h('button', { id: 'show-cut', title: myName() ? `Les seuils éliminatoires de ${myName()}, réglés dans « Réglages du score »${otherName() ? ` ; ${otherName()} a les siens` : ''}` : null, text: `${fmt0(c.cut)} autre${c.cut > 1 ? 's' : ''} exclue${c.cut > 1 ? 's' : ''} par vos seuils`, onclick: () => { S.view.showCut = true; saveView(); } }) : '', S.pending ? null : wait),
  gone ? goneLine(h('span', { class: 'gone-line', id: 'gone-line' }), gone, 'gone-toggle', toggleRemoved) : null);
}
// Withdrawn flats on the list and on the map: the switch "Afficher les retirées" of the filters (off by default),
// also reachable from this line; on, it shows as the chip "Annonces retirées affichées".
const listGone = () => (S.pending === 'loading' || searchAll() ? null : goneWords(withdrawnCount(), S.view.showRemoved));
const searchAll = () => S.filters.all && searchQuery().terms.length > 0;
// Under the search box, discreetly: how the query was understood ("loyer = 1 450 € · ville : Chatou"), a button
// to clear it, and the results the filters or the masks (withdrawn, discarded, cut) hide, with the way to see them.
// Plain text nodes only (h() and textContent): nothing typed is ever read as HTML.
function drawSearchNote() {
  const el = $('search-note'); if (!el) return;
  const split = searchSplit();
  if (!split) { el.hidden = true; el.replaceChildren(); return; }
  const { q, hits, shown: n } = split, hidden = hits.length - n, all = searchAll();
  const words = describe(q, S.groups, serverHit(q));
  const line2 = all ? [h('span', { text: `Filtres et masquages ignorés : ${fmt0(hits.length)} résultat${hits.length > 1 ? 's' : ''} de la recherche. ` }),
    h('button', { type: 'button', class: 'linkish', id: 'search-filters-back', text: 'rétablir les filtres', onclick: () => { S.filters.all = false; filtersChanged(); } })]
    : hidden > 0 ? [h('span', { text: `${fmt0(hidden)} ${n ? 'autre' : ''}${n && hidden > 1 ? 's' : ''}${n ? ' ' : ''}résultat${hidden > 1 ? 's' : ''} masqué${hidden > 1 ? 's' : ''} par les filtres. ` }),
      h('button', { type: 'button', class: 'linkish', id: 'search-show-all', text: 'les afficher', onclick: () => { S.filters.all = true; filtersChanged(); } })]
      : null;
  el.hidden = false;
  el.replaceChildren(
    h('div', { class: 'search-understood' }, h('span', { class: 'search-label', text: 'Recherche : ' }), h('span', { id: 'search-words', text: words.join(' · ') }),
      h('button', { type: 'button', class: 'linkish search-clear', id: 'search-clear', 'aria-label': 'Effacer la recherche', text: 'Effacer', onclick: clearSearch })),
    line2 ? h('div', { class: 'search-hidden', id: 'search-hidden' }, line2) : null);
}
function toggleRemoved() { S.view.showRemoved = !S.view.showRemoved; saveView(); }
function drawMapGone(words) {
  let el = $('map-gone');
  if (!el) { el = h('p', { class: 'gone-line map-gone', id: 'map-gone', hidden: true }); document.querySelector('.map-wrap').append(el); }
  goneLine(el, words, 'map-gone-toggle', toggleRemoved);
}

// ---- favourites: a page of its own, every starred listing still online, to compare a shortlist. The withdrawn ones
// (every publication removed) are hidden until asked for, on this page view only (favGone: never stored); they keep
// their star, rating, status and notes, and come back by themselves when the ad is online again.
let favGone = false;
// Whose favourites the page shows (view.favWho, kept with the filters): 'mine' (the lens member's), 'member:<id>'
// (another member's), 'any' (anyone's), 'all' (starred by every member who scores).
const favWho = () => S.view.favWho || 'mine';
const favBy = (s, v) => (v === 'any' ? s.favs.some(p => p !== '*') : v === 'all' ? scorers().every(m => s.favs.includes(m.id))
  : v.startsWith('member:') ? s.favs.includes(v.slice(7)) : s.favourite);
const favIn = g => favBy(stateOf(g), favWho());
const favOk = g => favIn(g) && (favGone || !isGone(g));
const favFresh = () => sorted(S.groups.filter(favOk), { cutLast: false });           // same "Trier par" as the list; a shortlist is never split by the cuts
const keptFav = keeper({ fresh: favFresh, ok: favOk, favOnly: () => favWho() === 'mine' || favWho() === 'all' });
const favList = () => keptFav.list;                  // as drawn: a star removed here keeps its card until the page is drawn again
// "Bruno a ajouté 2 favoris, Alice 1 favori depuis votre dernière visite."
function freshFavsText() {
  const by = newFavsBy(); if (!by.length) return '';
  const parts = by.map((x, i) => `${profileName(x.id)}${i ? '' : ' a ajouté'} ${x.n} favori${x.n > 1 ? 's' : ''}`);
  return `${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} et ${parts[parts.length - 1]}` : parts[0]} depuis votre dernière visite. `;
}
function favCount() {
  const n = S.groups.filter(g => stateOf(g).favourite && !isGone(g)).length, fresh = otherNewFavs();      // the withdrawn ones are not counted
  $('fav-count').textContent = n; $('fav-count').hidden = !n;
  $('tabbtn-fav').classList.toggle('news', fresh > 0);
  $('tabbtn-fav').setAttribute('aria-label', `Favoris, ${n}${fresh ? `, ${fresh} nouveau${fresh > 1 ? 'x' : ''} des autres membres` : ''}`);
}
// The choices of whose favourites: none alone in the household; "Les miens", one per other member, then "De
// quelqu'un" (with three members or more) and "En commun". Buttons up to four choices, a list beyond.
function favChoices() {
  const others = scorers().filter(m => m.id !== S.profile);
  if (!others.length) return [];
  const mine = canScore() ? 'Les miens' : `Ceux de ${profileName(S.profile)}`;
  return [['mine', mine], ...others.map(m => [`member:${m.id}`, `Ceux de ${profileName(m.id)}`]),
    ...(others.length > 1 ? [['any', "De quelqu'un"]] : []), ['all', others.length > 1 ? 'De tout le monde' : 'En commun']];
}
function favSeg() {
  const box = $('fav-who'), choices = favChoices();
  box.hidden = !choices.length;
  if (!choices.length) { box.replaceChildren(); return; }
  if (!choices.some(c => c[0] === favWho())) S.view.favWho = 'mine';
  const n = v => S.groups.filter(g => (favGone || !isGone(g)) && favBy(stateOf(g), v)).length;
  const pick = v => { S.view.favWho = v; saveView(); renderFav(false); };
  if (choices.length > 4) {
    box.replaceChildren(h('label', { class: 'fav-who-pick' }, h('span', { text: 'Favoris : ' }),
      h('select', { id: 'fav-who-select', onchange: e => pick(e.target.value) }, ...choices.map(([v, t]) => h('option', { value: v, selected: favWho() === v, text: `${t} (${n(v)})` })))));
    return;
  }
  box.replaceChildren(...choices.map(([v, t]) =>
    h('button', { type: 'button', role: 'tab', id: `fav-${v.replace(':', '-')}`, 'data-who': v, 'aria-selected': favWho() === v ? 'true' : 'false', text: `${t} (${n(v)})`, onclick: () => pick(v) })));
}
function renderFav(animate, keepPlaces = false) { keptFav.compute(keepPlaces); drawFav(animate); }
function drawFav(animate, only = null) {
  const list = favList(), box = $('fav-cards');
  const els = list.map(g => { let c = favCards.get(g.key); if (!c || c.g !== g) { c = buildFavCard(g, ctx); favCards.set(g.key, c); } if (!only || only === g) { c.update(); c.setHint(keptFav.fate(g), keptFav.undo(g)); } return c.el; });
  if (animate && box.children.length) flip(box, () => syncChildren(box, els)); else syncChildren(box, els);
  favSeg();
  $('fav-sort-wrap').hidden = list.length < 2;
  $('fav-empty').hidden = list.length > 0;
  const v = favWho(), o = v.startsWith('member:') ? v.slice(7) : null, nGone = S.pending === 'loading' ? 0 : S.groups.filter(g => favIn(g) && isGone(g)).length;
  let line = $('fav-gone');
  if (!line) { line = h('p', { class: 'gone-line fav-gone', id: 'fav-gone', hidden: true }); $('fav-empty').after(line); }
  goneLine(line, goneWords(nGone, favGone, 'fav'), 'fav-gone-toggle', () => { favGone = !favGone; renderFav(false); });
  if (!list.length) $('fav-empty').replaceChildren(ringsSvg(), h('strong', { text: nGone ? 'Aucun favori encore en ligne' : o ? `${profileName(o)} n'a pas encore de favori` : v === 'all' ? 'Aucun favori en commun pour le moment' : 'Aucun favori pour le moment' }),
    h('p', { text: nGone ? "Les annonces de ces favoris ont été retirées par les sites. Rien n'est perdu : étoile, note, statut et notes sont gardés, et le favori revient ici si l'annonce est remise en ligne." : v === 'mine' && canWrite() ? "Touchez l'étoile d'une annonce pour la garder ici. Vous pourrez alors comparer votre sélection côte à côte, suivre où vous en êtes et noter vos impressions." : v === 'all' ? "Les annonces que tout le monde a marquées d'une étoile apparaîtront ici, mises en avant." : "Les annonces marquées d'une étoile apparaîtront ici." }),
    h('button', { class: 'btn primary', text: 'Voir les annonces', onclick: () => setTab('list') }));
  headline();
}
function ringsSvg() {
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'rings'); svg.setAttribute('viewBox', '0 0 400 400'); svg.setAttribute('aria-hidden', 'true');
  for (const r of [30, 62, 94, 126, 158, 190]) { const c = document.createElementNS(NS, 'circle'); c.setAttribute('cx', 200); c.setAttribute('cy', 200); c.setAttribute('r', r); svg.append(c); }
  return svg;
}
// A change of the view (filters or sort order): saved by saveView(), which emits 'view'.
let lastTouched = 'view', viewRaf = 0;
// The whole filtered set is sorted, then cut into batches of 40 ("Afficher plus"): a new sort or filter starts
// again from the first batch, at the top of the list.
function filtersChanged() {
  S.limit = 40;
  cancelAnimationFrame(viewRaf);
  viewRaf = requestAnimationFrame(() => {
    const box = tab === 'fav' ? $('fav-cards') : tab === 'list' ? $('cards') : null, away = box && box.getBoundingClientRect().top < 0;
    refresh(!away);
    if (tab === 'map') { $('map-list').scrollTop = 0; mapCard.close(false); }       // other flats, other bubbles: the open card is stale
    if (away && !$('fsheet').classList.contains('open')) window.scrollTo({ top: Math.max(0, window.scrollY + $('filters').getBoundingClientRect().top - 80), behavior: 'auto' });
  });
}
function clearSearch() { S.filters.text = ''; S.filters.all = false; $('f-text').value = ''; S.searchHit = null; lastTouched = 'view'; syncFilters(); filtersChanged(); }
function resetFilters() { S.filters.text = ''; S.filters.all = false; $('f-text').value = ''; S.searchHit = null; clearViewFilters(); }

// ---- map
const map = createMap({
  onHover(key) { for (const el of $('map-list').children) el.classList.toggle('hl', el.dataset.key === key); },
  onSelect(key) { selectOnMap(key, false); },
  // a merged bubble: the flats of that place in a floating card (a second click on the same bubble closes it)
  onCluster(b) {
    if (!b.viaKeyboard && (mapCard.justClosed(b.id) || (mapCard.open && mapCard.id === b.id))) { mapCard.close(false); return; }
    selectOnMap(null);
    mapCard.show(b, b.keys.map(k => S.byKey.get(k)).filter(Boolean));
  },
});
const mapCard = clusterPanel(document.querySelector('.map-wrap'), {
  onOpen: g => ctx.openDetails(g),
  // "voir dans la liste": the list page with these flats only, as a temporary filter shown as a chip
  onList(groups, label) { S.filters.place = { keys: new Set(groups.map(g => g.key)), label }; setTab('list'); syncFilters(); filtersChanged(); },
});
function renderMapList() {
  const box = $('map-list'), top = box.scrollTop;
  box.replaceChildren(...shown.slice(0, 150).map(g => { const el = buildMini(g, ctx); el.classList.toggle('sel', g.key === mapSel); return el; }));
  box.scrollTop = top;                                 // filtersChanged() sends it back to the top, nothing else does
}
function selectOnMap(key, fly) {
  mapSel = key; map.select(key, fly);
  const peek = $('map-peek'), g = key && S.byKey.get(key);
  for (const el of $('map-list').children) { const is = el.dataset.key === key; el.classList.toggle('sel', is); if (is && !fly) { const b = $('map-list'); b.scrollTo({ top: el.offsetTop - b.offsetTop - 8, behavior: 'smooth' }); } }
  if (!g) { peek.hidden = true; return; }
  const ring = makeRing('small'); ring.set(g.result.score, g.result.cut);
  peek.replaceChildren(photo(g.l, 'ph'),
    h('div', { style: 'min-width:0' }, h('div', { class: 't1' }, ring.el, costText(g.l)),
      h('div', { class: 't2', text: [...factsText(g.l), g.l.city].filter(Boolean).join(', ') }), h('div', { class: 't2' }, destLines(g, true)[0] || null)),
    h('div', { class: 'pk-actions' }, h('button', { class: 'btn primary', id: 'peek-open', text: 'Détail', onclick: () => ctx.openDetails(g) }),
      h('button', { class: 'btn ghost', text: 'Fermer', 'aria-label': 'Fermer l\'aperçu', onclick: () => selectOnMap(null) })));
  peek.hidden = false;
}

// ---- refresh after any change of settings, filters or state
// keepPlaces: the data was reloaded or regrouped, nothing was asked: the lists keep their place (keeper, above).
function refresh(animate, keepPlaces = false) {
  favCount();
  drawSearchNote();
  if (tab === 'list') renderList(animate, keepPlaces);
  else if (tab === 'fav') renderFav(animate, keepPlaces);
  else if (tab === 'questions') { /* the question in progress is not redrawn under the user's finger */ }
  else { shown = keptList.compute(keepPlaces); if (tab === 'map') drawMap(); }
  if (sheetContent) sheetContent.update(false);
}
function drawMap() { drawMapGone(listGone()); renderMapList(); map.update(shown); if (mapSel && !shown.some(g => g.key === mapSel)) selectOnMap(null); }
// A star, a status, a note (store.js emits 'state' with the flat): its card is updated where it is; the list is not
// rebuilt, the batches shown and the scroll position do not change, the focus stays on the control used.
// Without a flat (duplicates regrouped: every group is a new object): cards are rebuilt, the view is kept.
function stateChanged(ev) {
  favCount();
  if (tab === 'market' || tab === 'questions') return;
  const g = ev && ev.key ? S.byKey.get(ev.key) : null;
  if (!g) { keepView(() => refresh(false, true)); return; }
  if (tab === 'fav') { const t = keptFav.touch(g); if (t === 'in') keepView(() => renderFav(false, true)); else if (t) drawFav(false, g); else { favSeg(); headline(); } }
  else {
    const t = keptList.touch(g);
    if (t === 'in') keepView(() => refresh(false, true));
    else if (tab === 'list') { if (t) drawList(false, g); else headline(); }
    else if (t === 'out') drawMap();
  }
  if (sheetContent) sheetContent.update(false);
}
// Rank deltas are measured against the order before the first move of a burst of slider changes.
let raf = 0, rankBase = null, rankTimer = 0;
let livingShown = null;
function settingsChanged() {
  markDirty();
  if (!rankBase) rankBase = new Map(shown.map((g, i) => [g.key, i]));
  clearTimeout(rankTimer); rankTimer = setTimeout(() => { rankBase = null; }, 1600);
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(() => {
    rescore(); refresh(true); marketDrawn = false;
    if (S.settings.layout.living_full !== livingShown) { livingShown = S.settings.layout.living_full; syncFilters(); }      // the "Grand séjour (≥ N m²)" chip
    if (tab !== 'list' || !rankBase) return;
    shown.slice(0, S.limit).forEach((g, i) => {
      const before = rankBase.get(g.key), card = cards.get(g.key);
      if (!card) return;
      if (before === undefined) { if (i < 10) card.showDelta(0, true); }
      else if (before !== i) card.showDelta(before - i, i < 10 && before >= 10);
    });
  });
}
// The panel edits the active profile's formula, and says whose it is.
function panelTitle() {
  const t = myName() && !S.formulaOff ? `Réglages du score de ${myName()}` : 'Réglages du score';
  // a viewer looks through a member's formula and changes nothing: no panel
  $('panel-toggle').hidden = !canScore();
  $('panel').setAttribute('aria-label', t); $('panel').querySelector('.panel-head h2').textContent = t;
  $('panel-toggle').title = myName() && !S.formulaOff ? `La formule de ${myName()} : poids, courbes, seuils éliminatoires${otherName() ? `. ${otherName()} a la sienne.` : ''}` : '';
}
// One-time notice above the list: the active profile's formula no longer depends on the other's answers.
function drawNotice() {
  let box = $('formula-notice-box');
  if (!box) { box = h('div', { id: 'formula-notice-box' }); $('filters').before(box); }
  const redraw = () => { buildPanel($('panel-body'), settingsChanged); markDirty(); cards.clear(); favCards.clear(); refresh(false); marketDrawn = false; drawNotice(); if (tab === 'questions') setTab('questions', false); };
  box.replaceChildren(noticeEl({ describe: g => [costText(g.l), ...factsText(g.l).slice(0, 1), g.l.city].filter(Boolean).join(', '), openDetails: g => ctx.openDetails(g), done: redraw, toast }));
}
function markDirty() {
  const d = isDirty(), st = $('panel-state');
  st.textContent = d ? 'Modifications non enregistrées' : 'Réglages enregistrés';
  st.classList.toggle('dirty', d);
  $('save').disabled = !d;
  $('panel-toggle').classList.toggle('dirty', d);
}

// ---- tabs
function positionIndicator() {
  const b = document.querySelector(`.tabs button[data-tab="${tab}"]`), ind = document.querySelector('.tab-ind');
  ind.style.width = b.offsetWidth + 'px'; ind.style.transform = `translateX(${b.offsetLeft}px)`;
}
function setTab(name, push = true) {
  if (push && name !== tab) setUrl(name, null, true);
  tab = name;
  document.body.classList.remove(...TABS.map(t => 'view-' + t)); document.body.classList.add('view-' + name);
  for (const b of document.querySelectorAll('.tabs button')) { const on_ = b.dataset.tab === name; b.setAttribute('aria-selected', on_); b.tabIndex = on_ ? 0 : -1; }
  for (const n of TABS) $('tab-' + n).hidden = n !== name;
  positionIndicator();
  if (isPhone() || name === 'market' || name === 'fav' || name === 'questions') setPanel(false);
  if (name === 'questions') renderQuestions($('questions'), { openDetails: g => ctx.openDetails(g),
    settingsApplied: () => { rescore(); buildPanel($('panel-body'), settingsChanged); markDirty(); cards.clear(); favCards.clear(); refresh(false); marketDrawn = false; } });
  if (name === 'list') renderList(false);
  if (name === 'fav') renderFav(false);
  headline();
  if (name === 'map') { shown = keptList.compute(false); renderMapList(); map.show(shown); }
  if (name === 'market' && !marketDrawn) { marketDrawn = true; renderMarket($('market')); }
}
// Route = what the URL says: used on load and on back / forward.
function applyRoute(first) {
  // #compte (« Mon compte », the address lot G's pages link to): the account dialog over the current tab
  if (location.hash === ACCOUNT_HASH) { setUrl(tab, null, false); if (first) setTab(tab, false); openAccount(); return; }
  const r = parseHash();
  if (r.tab !== tab || first) setTab(r.tab, false);
  if (r.code) {
    const g = S.byCode.get(r.code);
    if (g) { if (sheetGroup !== g) ctx.openDetails(g, false); }
    // a flat of the second part of the list (excluded by every profile's cuts, or withdrawn): opened when it is in
    else if (S.pending === 'loading') whenWhole().then(() => { if (parseHash().code === r.code) applyRoute(first); });
    else if (first && S.pending === 'failed') toast("Cette annonce n'a pas pu être chargée : le reste des annonces n'est pas arrivé. Vérifiez la connexion puis rechargez la page.", { error: true });
    else if (first) { toast("Cette annonce n'est plus dans la base : elle a été retirée depuis longtemps, ou le lien est incomplet.", { error: true }); setUrl(r.tab, null, false); }
  } else if (sheetGroup) closeSheet($('sheet'));
}

// ---- the account menu (accountview.js): who is looking comes from the session; a viewer chooses whose formula
const accountHooks = {
  account: () => openAccount(),
  settings: () => openModule('settings', moduleCtx()),
  setup: () => openModule('setup', moduleCtx()),
};
const moduleCtx = () => ({ household: S.household, me: S.meResp, reload: async () => { await reloadHousehold(); } });
function accountUi() { drawMenu(accountHooks); document.body.classList.toggle('read-only', !canWrite()); }

// ---- scoring panel: closed by default; a side drawer beside the list (desktop) or a bottom sheet (phone);
// "Épingler" keeps it open on this browser.
const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } } };
function setPanel(open) {
  const panel = $('panel');
  if (open) openSheet(panel, { modal: false }); else closeSheet(panel);
  document.body.classList.toggle('panel-open', open);
  if (open && isPhone() && tab === 'list') $('cards').scrollIntoView({ block: 'start' });      // the top of the ranking stays visible above the sheet
  $('panel-toggle').setAttribute('aria-expanded', open ? 'true' : 'false');
  requestAnimationFrame(positionIndicator);
}
function setPinned(pinned) {
  store.set('appart.panelPinned', pinned ? '1' : '0');
  $('panel-pin').setAttribute('aria-pressed', pinned ? 'true' : 'false');
  $('panel-pin').textContent = pinned ? 'Épinglé' : 'Épingler';
}

function bindFilters() {
  let searchTimer = 0;      // the descriptions are searched on the server, a moment after typing stops
  $('f-text').addEventListener('input', () => {
    clearTimeout(searchTimer); const q = $('f-text').value;
    searchTimer = setTimeout(async () => { if (await serverSearch(q)) { syncFilters(); refresh(true); } }, 250);
    S.filters.text = q; lastTouched = 'text';
    // "les afficher" lasts as long as there is a search; a pasted link or a short code names one ad: it is found
    // even when the filters or the masks hide it (withdrawn, discarded, cut)
    const sq = searchQuery();
    if (!sq.terms.length) S.filters.all = false;
    else if (namesOneAd(sq) && !S.filters.all) { const sp = searchSplit(); if (sp.hits.length && !sp.shown) S.filters.all = true; }
    syncFilters(); filtersChanged();
  });
  $('sort-main').append(sortControl('sort-key', 'sort-dir'));
  $('fav-sort-wrap').append(sortControl('fav-sort', 'fav-sort-dir'));
  initFilters();
  on('view', () => { lastTouched = 'view'; syncFilters(); filtersChanged(); });
}

// ---- freshness indicator: a dot and "à jour il y a 12 min"; per-source details in a popover
const since = d => { const m = Math.max(0, (Date.now() - d) / 60000); return m < 1 ? "à l'instant" : m < 60 ? `il y a ${Math.floor(m)} min` : m < 1440 ? `il y a ${Math.floor(m / 60)} h` : `il y a ${Math.floor(m / 1440)} j`; };
// Leboncoin and SeLoger are not collected by a robot: they come in through alert e-mails and through the pages the
// Chrome extension sends. One row each (last alert, last capture, when the server says), and the way to the extension.
const FEEDS = ['leboncoin', 'seloger'];
function feedsBlock() {
  const when = (v, word) => (v === undefined ? null : `${word} : ${parseDate(v) ? since(parseDate(v)) : "aucune pour l'instant"}`);
  return h('div', { class: 'fr-feeds', id: 'fr-feeds' },
    ...FEEDS.map(site => { const mail = S.mail ? S.mail[site] ?? null : undefined, cap = S.captures ? S.captures[site] ?? null : undefined;
      const n = ((S.sources.find(s => s.source === site) || {}).counts || {}).active;
      return h('div', { class: 'fr-feed', 'data-site': site }, h('i', { class: 'dot ' + (parseDate(mail) || parseDate(cap) ? '' : 'late') }), h('span', { text: sourceName(site) }),
        h('span', { class: 'dim', text: n != null ? `${fmt0(n)} en ligne` : '' }),
        h('span', { class: 'dim fr-feed-when', text: [when(mail, 'dernière alerte mail'), when(cap, 'dernière capture')].filter(Boolean).join(' · ') })); }),
    h('div', { class: 'dim', text: "Ces deux sites n'ont pas de robot : ils arrivent par les alertes e-mail et par l'extension Chrome." }),
    h('a', { class: 'btn primary small', id: 'ext-link', href: 'static/ext/index.html', text: "Installer l'extension Chrome" }));
}
function freshness() {
  const rows = S.sources.filter(s => !FEEDS.includes(s.source)).map(s => ({ s, at: parseDate(s.last_ok_at) }));
  const latest = rows.map(r => r.at).filter(Boolean).sort((a, b) => b - a)[0];
  const late = rows.some(r => !r.at || Date.now() - r.at > 3 * 3600e3);
  const btn = $('fresh');
  const stale = S.db && S.db.stale;
  btn.classList.toggle('late', late || !latest || !!stale); btn.classList.toggle('off', !!S.loadError);
  $('fresh-text').textContent = S.loadError ? 'hors ligne' : !latest ? 'pas encore de collecte' : `${late ? 'collecte partielle, ' : 'à jour '}${since(latest)}`;
  btn.setAttribute('aria-label', `Fraîcheur des données : ${$('fresh-text').textContent}. Afficher le détail par site.`);
  $('fresh-pop').replaceChildren(h('strong', { text: 'Dernière collecte réussie par site' }),
    ...rows.map(r => h('div', { class: 'fr-row' }, h('i', { class: 'dot ' + (!r.at || Date.now() - r.at > 3 * 3600e3 ? 'late' : '') }), h('span', { text: sourceName(r.s.source) }),
      h('span', { class: 'dim', text: r.at ? since(r.at) : 'jamais' }), h('span', { class: 'dim', text: `${fmt0((r.s.counts || {}).active || 0)} en ligne` }))),
    rows.length ? null : h('div', { class: 'dim', text: 'Aucune collecte enregistrée.' }),
    feedsBlock(),
    stale ? h('div', { class: 'callout', text: `La base n'a pas pu être relue à l'instant (${stale}). Les annonces affichées sont celles de la dernière lecture réussie.` }) : null,
    h('div', { class: 'dim', text: `Cette page se met à jour toute seule toutes les ${REFRESH_MS / 60000} minutes.` }));
}

// ---- periodic reload: keeps the scroll position and any unsaved slider change
let refreshing = false, lastRefresh = Date.now();
async function autoRefresh() {
  if (refreshing || !S.loaded) return { skipped: true };
  refreshing = true; lastRefresh = Date.now();
  if (logo) logo.setState('loading');
  let r = { added: [], changed: [], removed: [] };
  try {
    r = await refreshData();
    // groups are new objects after a reload: every card is rebuilt, the first visible one stays where it is on screen,
    // the batches shown, the focus and the cards kept in place stay too
    keepView(() => { cards.clear(); favCards.clear(); refresh(false, true); syncFilters(); marketDrawn = false; });
    if (r.added.length) {
      const n = r.added.length, pill = $('new-pill');
      pill.dataset.n = String((+pill.dataset.n || 0) + n);
      pill.textContent = `${pill.dataset.n} nouvelle${+pill.dataset.n > 1 ? 's' : ''} annonce${+pill.dataset.n > 1 ? 's' : ''}`;
      pill.hidden = false;
    }
  } catch (e) { S.loadError = e.message; }
  freshness();
  const top5 = new Set(visible().slice(0, 5).map(g => g.key));
  if (logo) logo.setState(r.added.some(k => top5.has(k)) ? 'alert' : 'idle');
  refreshing = false;
  return r;
}

async function main() {
  installTips($('tip')); installSheets();
  for (const b of document.querySelectorAll('.tabs button')) b.addEventListener('click', () => setTab(b.dataset.tab));
  document.querySelector('.tabs').addEventListener('keydown', e => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const next = TABS[(TABS.indexOf(tab) + (e.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length];
    setTab(next); document.querySelector(`.tabs button[data-tab="${next}"]`).focus();
  });
  positionIndicator(); window.addEventListener('resize', positionIndicator);
  new ResizeObserver(positionIndicator).observe(document.querySelector('.tabs'));
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(positionIndicator);

  // Loading: the big logo, centred. First visit of a browser session: it plays its intro (its own duration,
  // nothing more), then its loading loop if the data is still coming. Later loads: only as long as the fetch
  // takes. Then the mark travels to its place in the header.
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let firstVisit = false;
  try { firstVisit = !sessionStorage.getItem('appart.intro'); sessionStorage.setItem('appart.intro', '1'); } catch { /* ignore */ }
  const splash = $('splash'), holder = $('splash-logo');
  $('logo').classList.add('hold');
  logo = mountLogo($('logo'), { variant: 'lockup', size: 34, state: 'idle', label: 'Affût' });
  const big = mountLogo(holder, { variant: 'lockup', size: isPhone() ? 64 : 112, state: 'loading', interactive: false });
  let introDone = Promise.resolve();
  if (firstVisit && !reduced) { big.setState('intro'); introDone = new Promise(done => setTimeout(done, 1650)); }
  const t0 = performance.now();
  await loadAll();
  window.__dataReadyMs = Math.round(performance.now());
  document.body.classList.remove('loading');
  introDone.then(() => {
    const from = holder.getBoundingClientRect(), to = $('logo').getBoundingClientRect();
    holder.style.transform = `translate(${to.left - from.left}px, ${to.top - from.top}px) scale(${to.height / from.height})`;
    splash.classList.add('out');
    window.__introEndMs = Math.round(performance.now());
    setTimeout(() => { $('logo').classList.remove('hold'); splash.hidden = true; big.destroy(); logo.setState(S.groups.some(isNew) ? 'alert' : 'idle'); }, reduced ? 0 : 540);
  });
  bindFilters(); freshness();
  buildPanel($('panel-body'), settingsChanged);
  markDirty();

  const panel = $('panel');
  $('panel-toggle').addEventListener('click', () => setPanel(!panel.classList.contains('open')));
  $('panel-close').addEventListener('click', () => { setPinned(false); setPanel(false); });
  $('panel-pin').addEventListener('click', () => setPinned($('panel-pin').getAttribute('aria-pressed') !== 'true'));
  swipeToClose(panel, panel.querySelector('.grab'), () => setPanel(false));
  $('sheet-close').addEventListener('click', () => closeSheet($('sheet')));
  swipeToClose($('sheet'), $('sheet-grab'), () => closeSheet($('sheet')));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && panel.classList.contains('open') && !$('sheet').classList.contains('open') && !document.body.classList.contains('gallery-open')) setPanel(false); });

  $('save').addEventListener('click', async () => {
    $('save').disabled = true;
    try { await saveSettings(); markDirty(); toast(myName() && !S.formulaOff ? `Réglages de ${myName()} enregistrés.${otherName() ? ` Ceux de ${otherName()} ne changent pas.` : ''}` : 'Réglages enregistrés.'); }
    catch (e) { markDirty(); toast("L'enregistrement des réglages a échoué. Vérifiez la connexion puis réessayez.", { error: true }); }
  });
  $('reset').addEventListener('click', () => {
    const before = clone(S.draft);
    resetDraft();
    buildPanel($('panel-body'), settingsChanged); settingsChanged();
    toast('Réglages remis aux valeurs par défaut. Ils ne sont pas encore enregistrés.', { action: 'Annuler', onAction: () => { S.draft = before; buildPanel($('panel-body'), settingsChanged); settingsChanged(); } });
  });
  window.addEventListener('beforeunload', e => { if (dirtyProfiles().length) { e.preventDefault(); e.returnValue = ''; } });

  // freshness popover, new-listings pill, periodic reload
  const pop = $('fresh-pop');
  $('fresh').addEventListener('click', e => { e.stopPropagation(); pop.hidden = !pop.hidden; $('fresh').setAttribute('aria-expanded', pop.hidden ? 'false' : 'true'); });
  document.addEventListener('click', e => { if (!pop.hidden && !pop.contains(e.target)) { pop.hidden = true; $('fresh').setAttribute('aria-expanded', 'false'); } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !pop.hidden) { pop.hidden = true; $('fresh').setAttribute('aria-expanded', 'false'); } });
  $('new-pill').addEventListener('click', () => { $('new-pill').hidden = true; $('new-pill').dataset.n = '0'; if (tab !== 'list') setTab('list'); window.scrollTo({ top: 0, behavior: reduced ? 'auto' : 'smooth' }); });
  setInterval(freshness, 30000);
  setInterval(() => { if (!document.hidden) autoRefresh(); }, REFRESH_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - lastRefresh > REFRESH_MS) autoRefresh(); });

  on('state', stateChanged);
  on('error', msg => toast(msg, { error: true }));
  on('open-details', g => ctx.openDetails(g, false));      // comparison (compareview.js): the detail opens over it, its address stays
  on('feeds', freshness);
  // The rest of the listings came in (or the minutes to the other hubs, for a formula that reads them): new flats
  // are added to the lists where the sort puts them, nothing already on screen moves; counts, filters, map and
  // market follow. ev.rebuilt: every group is a new object (as after a reload). ev.failed: only the line that says so.
  on('more', ev => {
    keepView(() => { if (ev && ev.rebuilt) { cards.clear(); favCards.clear(); } refresh(!!(ev && ev.hubs), true); syncFilters(); });
    if (tab === 'market' && ev && ev.hubs) renderMarket($('market')); else if (tab !== 'market') marketDrawn = false;      // (the market page waits for the whole list by itself)
    if (tab === 'questions' || tab === 'market') headline();
  });
  on('stale', () => autoRefresh());
  $('more-btn').addEventListener('click', () => { S.limit += 40; drawList(false); });      // the next batch of the same list: nothing above it moves

  // account, URL routing
  bindMenu(); accountUi(); panelTitle(); drawNotice();
  // a formula that excluded the flats where the 4 m sofa does not fit: that cut no longer exists (22/11/2026), said once
  const sofaCutNote = () => ackSofaCut().then(told => { if (told) toast(`Le seuil éliminatoire « canapé de 4 m »${myName() ? ` de ${myName()}` : ''} n'existe plus : il a été retiré de ${myName() ? 'sa' : 'la'} formule. L'agencement note maintenant la taille du séjour.`, { ms: 12000 }); }).catch(() => {});
  sofaCutNote();
  // another lens (a viewer) or another member to compare with, or the household read again: the panel, every card,
  // the map, the market and the counts follow at once
  on('profile', () => {
    accountUi(); panelTitle(); buildPanel($('panel-body'), settingsChanged); markDirty(); drawNotice();
    cards.clear(); favCards.clear(); syncFilters(); refresh(false); marketDrawn = false;
    if (tab === 'questions') setTab('questions', false);
    if (tab === 'market') { marketDrawn = true; renderMarket($('market')); }
    sofaCutNote();
  });
  window.addEventListener('popstate', () => applyRoute(false));
  window.addEventListener('hashchange', () => { if (location.hash === ACCOUNT_HASH) applyRoute(false); });
  applyRoute(true);
  favCount();                                   // the nav counter is drawn at once, not at the first change
  setPinned(store.get('appart.panelPinned') === '1');
  if (store.get('appart.panelPinned') === '1' && !isPhone() && tab === 'list') setPanel(true);
  // a household not set up yet (no destination, ...): the wizard (lot G, setupview.js) opens by itself for the owner,
  // unless it was put off in this tab; then a toast points to « Premiers réglages » in the account menu
  if (!S.loadError && S.household && S.household.setup && S.household.setup.done === false && can('settings')) introDone.then(() => setTimeout(() => maybeOpenSetup(moduleCtx()), 700));
  window.__appart = { S, map, firstRenderMs: Math.round(performance.now() - t0), cards, refresh: autoRefresh, setLens, whenWhole };
}
main();
