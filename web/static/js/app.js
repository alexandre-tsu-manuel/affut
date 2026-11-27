// Entry point: wiring of the views. State lives in store.js, scoring in scoring.js.
import { h, fmt0, parseDate, sourceName } from './util.js';
import { S, loadAll, refreshData, rescore, visible, belongs, sorted, counts, withdrawnCount, isDirty, dirtyProfiles, saveSettings, saveView, on, isNew, stateOf, setFav, setStatus, profileName, peer, newFavsBy, otherNewFavs, scorers, canScore, canWrite, resetDraft, reloadHousehold, setLens, fullOf, serverSearch, whenWhole, searchQuery, searchSplit, serverHit } from './store.js';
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
import { applyStatic, t, list } from './i18n.js';

applyStatic(document);                              // the texts of index.html, in the page's language (i18n.js)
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
    $('sheet-body').replaceChildren(h('p', { class: 'dim sheet-wait', text: t('app.detail.loading') }));
    $('sheet-body').scrollTop = 0;
    if (push && g.code && parseHash().code !== g.code) setUrl(tab, g.code, true);
    // the mini map is released after the sheet has slid away: dropping its WebGL context can block the page for seconds
    openSheet($('sheet'), { onClose: () => { const gone = sheetContent; if (gone) setTimeout(() => gone.hide(), 350); sheetContent = null; sheetGroup = null; if (parseHash().code) setUrl(tab, null, false); } });
    $('sheet-close').focus({ preventScroll: true });
    // the list holds slim listings: the full one (description, all photos, history...) is fetched now
    let full = g, failed = false;
    try { full = await fullOf(g); } catch { failed = true; }
    if (sheetGroup !== g) return;                      // closed or replaced meanwhile
    sheetContent = buildSheetContent(full);
    $('sheet-body').replaceChildren(failed ? h('p', { class: 'callout', text: t('app.detail.failed') }) : null, sheetContent.el);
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
  $('more-btn').textContent = t('app.more', { n: shown.length - S.limit });
  const c = counts();
  empty.hidden = shown.length > 0;
  if (!shown.length) {
    let title, text, action = null;
    if (S.loadError) { title = t('app.empty.serverTitle'); text = t('app.empty.serverText', { error: S.loadError }); }
    else if (!S.db.present) { title = t('app.empty.noDbTitle'); text = t('app.empty.noDbText'); }
    else if (S.db.error) { title = t('app.empty.dbErrorTitle'); text = t('app.empty.dbErrorText', { error: S.db.error }); }
    else if (!S.groups.length && S.pending === 'loading') { title = t('app.empty.loadingTitle'); text = t('app.empty.loadingText'); }
    else if (!S.groups.length) { title = t('app.empty.noneTitle'); text = t('app.empty.noneText'); }
    else {
      // friendly dead end: say what hides everything and offer to undo the last thing done (a filter or the search)
      const act = active(), last = lastActive(), q = S.filters.text.trim();
      title = t('app.empty.noMatch');
      text = `${act.length ? t('app.empty.filters', { n: act.length, search: q ? t('app.empty.andSearch') : '' }) : ''}${t('app.empty.counts', { n: c.total, cut: t('app.empty.cut', { n: c.cut }), discarded: t('app.empty.discarded', { n: c.discarded }), removed: t('app.empty.removed', { n: c.removed }) })}`;
      const undoText = q && (lastTouched === 'text' || !last);
      action = h('div', { class: 'empty-actions' },
        undoText ? h('button', { class: 'btn primary', id: 'empty-undo', text: t('app.empty.clearSearch'), onclick: clearSearch })
          : last ? h('button', { class: 'btn primary', id: 'empty-undo', text: t('app.empty.removeLast', { label: last.label }), onclick: () => removeOne(last.id) }) : null,
        act.length + (q ? 1 : 0) > 1 ? h('button', { class: 'btn', id: 'empty-reset', text: t('app.empty.resetAll'), onclick: resetFilters }) : null);
    }
    empty.replaceChildren(ringsSvg(), h('strong', { text: title }), h('p', { text }), action);
  }
  headline();
}
function headline() {
  const c = counts(), sum = $('summary'), n = shown.length;
  if (tab === 'fav') {
    $('headline').textContent = t('app.head.favourites');
    sum.textContent = freshFavsText() + (favList().length ? t('app.head.favouritesNote') : '');
    return;
  }
  if (tab === 'questions') { $('headline').textContent = t('app.head.questions'); sum.textContent = myName() && otherName() ? t('app.head.questionsBoth', { me: myName(), other: otherName() }) : t('app.head.questionsOne'); return; }
  if (tab === 'market') { $('headline').textContent = t('app.head.market'); sum.textContent = t('app.head.marketNote'); return; }
  $('headline').textContent = S.groups.length ? `${t('app.head.listings', { n })}${n > 1 ? `, ${sortWords()}` : ''}` : t('app.head.yours');
  if (!S.groups.length && !S.pending) { sum.replaceChildren(); return; }
  // The flats no profile sees by default come in a second answer, right after the first paint (store.js): until they
  // are in, the count of the excluded ones is not known, and the line says so in its place; a failure is said too.
  const wait = S.pending === 'loading' ? h('span', { class: 'rest-note', id: 'rest-note', role: 'status', text: t('app.rest.loading') })
    : S.pending === 'failed' ? h('span', { class: 'rest-note failed', id: 'rest-note', role: 'status' }, t('app.rest.failed'),
      h('button', { id: 'rest-retry', type: 'button', text: t('app.rest.retry'), onclick: () => autoRefresh() }))
      : S.hubsPending ? h('span', { class: 'rest-note', id: 'rest-note', role: 'status', text: t('app.rest.hubs') }) : null;
  // (the flats detected since the last visit are counted by the "Nouveautés" button beside "Filtres": filtersview.js)
  const gone = listGone();
  drawMapGone(gone);
  sum.replaceChildren(h('span', {},
    S.pending ? wait : c.cut && !S.view.showCut && !searchAll() ? h('button', { id: 'show-cut', title: myName() ? t('app.cuts.title', { name: myName(), other: otherName() ? t('app.cuts.other', { name: otherName() }) : '' }) : null, text: t('app.cuts.more', { n: c.cut }), onclick: () => { S.view.showCut = true; saveView(); } }) : '', S.pending ? null : wait),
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
  const line2 = all ? [h('span', { text: t('app.search.ignored', { n: hits.length }) }),
    h('button', { type: 'button', class: 'linkish', id: 'search-filters-back', text: t('app.search.restore'), onclick: () => { S.filters.all = false; filtersChanged(); } })]
    : hidden > 0 ? [h('span', { text: t(n ? 'app.search.hiddenOther' : 'app.search.hidden', { n: hidden }) }),
      h('button', { type: 'button', class: 'linkish', id: 'search-show-all', text: t('app.search.showAll'), onclick: () => { S.filters.all = true; filtersChanged(); } })]
      : null;
  el.hidden = false;
  el.replaceChildren(
    h('div', { class: 'search-understood' }, h('span', { class: 'search-label', text: t('app.search.label') }), h('span', { id: 'search-words', text: words.join(' · ') }),
      h('button', { type: 'button', class: 'linkish search-clear', id: 'search-clear', 'aria-label': t('app.search.clearLabel'), text: t('app.search.clear'), onclick: clearSearch })),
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
  const parts = by.map((x, i) => t(i ? 'app.favNew.next' : 'app.favNew.first', { name: profileName(x.id), n: x.n }));
  return t('app.favNew.since', { list: list(parts) });
}
function favCount() {
  const n = S.groups.filter(g => stateOf(g).favourite && !isGone(g)).length, fresh = otherNewFavs();      // the withdrawn ones are not counted
  $('fav-count').textContent = n; $('fav-count').hidden = !n;
  $('tabbtn-fav').classList.toggle('news', fresh > 0);
  $('tabbtn-fav').setAttribute('aria-label', t('app.favCount', { n: String(n), fresh: fresh ? t('app.favFresh', { n: fresh }) : '' }));
}
// The choices of whose favourites: none alone in the household; "Les miens", one per other member, then "De
// quelqu'un" (with three members or more) and "En commun". Buttons up to four choices, a list beyond.
function favChoices() {
  const others = scorers().filter(m => m.id !== S.profile);
  if (!others.length) return [];
  const mine = canScore() ? t('app.fav.mine') : t('app.fav.of', { name: profileName(S.profile) });
  return [['mine', mine], ...others.map(m => [`member:${m.id}`, t('app.fav.of', { name: profileName(m.id) })]),
    ...(others.length > 1 ? [['any', t('app.fav.anyone')]] : []), ['all', others.length > 1 ? t('app.fav.everyone') : t('app.fav.common')]];
}
function favSeg() {
  const box = $('fav-who'), choices = favChoices();
  box.hidden = !choices.length;
  if (!choices.length) { box.replaceChildren(); return; }
  if (!choices.some(c => c[0] === favWho())) S.view.favWho = 'mine';
  const n = v => S.groups.filter(g => (favGone || !isGone(g)) && favBy(stateOf(g), v)).length;
  const pick = v => { S.view.favWho = v; saveView(); renderFav(false); };
  if (choices.length > 4) {
    box.replaceChildren(h('label', { class: 'fav-who-pick' }, h('span', { text: t('app.fav.label') }),
      h('select', { id: 'fav-who-select', onchange: e => pick(e.target.value) }, ...choices.map(([v, lbl]) => h('option', { value: v, selected: favWho() === v, text: `${lbl} (${n(v)})` })))));
    return;
  }
  box.replaceChildren(...choices.map(([v, lbl]) =>
    h('button', { type: 'button', role: 'tab', id: `fav-${v.replace(':', '-')}`, 'data-who': v, 'aria-selected': favWho() === v ? 'true' : 'false', text: `${lbl} (${n(v)})`, onclick: () => pick(v) })));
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
  if (!list.length) $('fav-empty').replaceChildren(ringsSvg(), h('strong', { text: nGone ? t('app.fav.noneOnline') : o ? t('app.fav.noneOf', { name: profileName(o) }) : v === 'all' ? t('app.fav.noneCommon') : t('app.fav.none') }),
    h('p', { text: nGone ? t('app.fav.textWithdrawn') : v === 'mine' && canWrite() ? t('app.fav.textMine') : v === 'all' ? t('app.fav.textAll') : t('app.fav.textOther') }),
    h('button', { class: 'btn primary', text: t('app.fav.seeListings'), onclick: () => setTab('list') }));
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
    h('div', { class: 'pk-actions' }, h('button', { class: 'btn primary', id: 'peek-open', text: t('app.peek.detail'), onclick: () => ctx.openDetails(g) }),
      h('button', { class: 'btn ghost', text: t('app.peek.close'), 'aria-label': t('app.peek.closeLabel'), onclick: () => selectOnMap(null) })));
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
function settingsChanged() {
  markDirty();
  if (!rankBase) rankBase = new Map(shown.map((g, i) => [g.key, i]));
  clearTimeout(rankTimer); rankTimer = setTimeout(() => { rankBase = null; }, 1600);
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(() => {
    rescore(); refresh(true); marketDrawn = false;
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
  const title = myName() && !S.formulaOff ? t('app.panel.titleOf', { name: myName() }) : t('app.panel.title');
  // a viewer looks through a member's formula and changes nothing: no panel
  $('panel-toggle').hidden = !canScore();
  $('panel').setAttribute('aria-label', title); $('panel').querySelector('.panel-head h2').textContent = title;
  $('panel-toggle').title = myName() && !S.formulaOff ? t('app.panel.toggleTitle', { name: myName(), other: otherName() ? t('app.panel.other', { name: otherName() }) : '' }) : '';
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
  st.textContent = t(d ? 'app.panel.dirty' : 'app.panel.saved');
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
  // #compte (« Mon compte », the address the settings page and the wizard link to): the account dialog over the current tab
  if (location.hash === ACCOUNT_HASH) { setUrl(tab, null, false); if (first) setTab(tab, false); openAccount(); return; }
  const r = parseHash();
  if (r.tab !== tab || first) setTab(r.tab, false);
  if (r.code) {
    const g = S.byCode.get(r.code);
    if (g) { if (sheetGroup !== g) ctx.openDetails(g, false); }
    // a flat of the second part of the list (excluded by every profile's cuts, or withdrawn): opened when it is in
    else if (S.pending === 'loading') whenWhole().then(() => { if (parseHash().code === r.code) applyRoute(first); });
    else if (first && S.pending === 'failed') toast(t('app.route.failed'), { error: true });
    else if (first) { toast(t('app.route.gone'), { error: true }); setUrl(r.tab, null, false); }
  } else if (sheetGroup) closeSheet($('sheet'));
}

// ---- the account menu (accountview.js): who is looking comes from the session; a viewer chooses whose formula
const accountHooks = {
  account: () => openAccount(),
  settings: () => openModule('settings', moduleCtx()),
  setup: () => openModule('setup', moduleCtx()),
  assistant: () => openModule('assistant', moduleCtx()),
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
  $('panel-pin').textContent = t(pinned ? 'app.panel.pinned' : 'app.panel.pin');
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
const since = d => { const m = Math.max(0, (Date.now() - d) / 60000); return m < 1 ? t('app.since.now') : m < 60 ? t('app.since.min', { n: Math.floor(m) }) : m < 1440 ? t('app.since.hours', { n: Math.floor(m / 60) }) : t('app.since.days', { n: Math.floor(m / 1440) }); };
// Leboncoin and SeLoger are not collected by a robot: they come in through alert e-mails and through the pages the
// Chrome extension sends. One row each (last alert, last capture, when the server says), and the way to the extension.
const FEEDS = ['leboncoin', 'seloger'];
function feedsBlock() {
  const when = (v, word) => (v === undefined ? null : t('app.feeds.when', { word, when: parseDate(v) ? since(parseDate(v)) : t('app.feeds.none') }));
  return h('div', { class: 'fr-feeds', id: 'fr-feeds' },
    ...FEEDS.map(site => { const mail = S.mail ? S.mail[site] ?? null : undefined, cap = S.captures ? S.captures[site] ?? null : undefined;
      const n = ((S.sources.find(s => s.source === site) || {}).counts || {}).active;
      return h('div', { class: 'fr-feed', 'data-site': site }, h('i', { class: 'dot ' + (parseDate(mail) || parseDate(cap) ? '' : 'late') }), h('span', { text: sourceName(site) }),
        h('span', { class: 'dim', text: n != null ? t('app.feeds.online', { n: fmt0(n) }) : '' }),
        h('span', { class: 'dim fr-feed-when', text: [when(mail, t('app.feeds.lastMail')), when(cap, t('app.feeds.lastCapture'))].filter(Boolean).join(' · ') })); }),
    h('div', { class: 'dim', text: t('app.feeds.note') }),
    h('a', { class: 'btn primary small', id: 'ext-link', href: 'static/ext/index.html', text: t('app.feeds.install') }));
}
function freshness() {
  const rows = S.sources.filter(s => !FEEDS.includes(s.source)).map(s => ({ s, at: parseDate(s.last_ok_at) }));
  const latest = rows.map(r => r.at).filter(Boolean).sort((a, b) => b - a)[0];
  const late = rows.some(r => !r.at || Date.now() - r.at > 3 * 3600e3);
  const btn = $('fresh');
  const stale = S.db && S.db.stale;
  btn.classList.toggle('late', late || !latest || !!stale); btn.classList.toggle('off', !!S.loadError);
  $('fresh-text').textContent = S.loadError ? t('app.fresh.offline') : !latest ? t('app.fresh.never') : t(late ? 'app.fresh.partial' : 'app.fresh.upToDate', { since: since(latest) });
  btn.setAttribute('aria-label', t('app.fresh.label', { text: $('fresh-text').textContent }));
  $('fresh-pop').replaceChildren(h('strong', { text: t('app.fresh.lastOk') }),
    ...rows.map(r => h('div', { class: 'fr-row' }, h('i', { class: 'dot ' + (!r.at || Date.now() - r.at > 3 * 3600e3 ? 'late' : '') }), h('span', { text: sourceName(r.s.source) }),
      h('span', { class: 'dim', text: r.at ? since(r.at) : t('app.fresh.neverOk') }), h('span', { class: 'dim', text: t('app.feeds.online', { n: fmt0((r.s.counts || {}).active || 0) }) }))),
    rows.length ? null : h('div', { class: 'dim', text: t('app.fresh.noCollection') }),
    feedsBlock(),
    stale ? h('div', { class: 'callout', text: t('app.fresh.stale', { stale }) }) : null,
    h('div', { class: 'dim', text: t('app.fresh.auto', { n: REFRESH_MS / 60000 }) }));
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
      pill.textContent = t('app.pill', { n: +pill.dataset.n });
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
  logo = mountLogo($('logo'), { variant: 'lockup', size: 34, state: 'idle', label: 'Affût' });      // i18n-ok: the product's name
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
    try { await saveSettings(); markDirty(); toast(myName() && !S.formulaOff ? t('app.saved.mine', { name: myName(), other: otherName() ? t('app.saved.otherUnchanged', { name: otherName() }) : '' }) : t('app.saved.plain')); }
    catch (e) { markDirty(); toast(t('app.saved.failed'), { error: true }); }
  });
  $('reset').addEventListener('click', () => {
    const before = clone(S.draft);
    resetDraft();
    buildPanel($('panel-body'), settingsChanged); settingsChanged();
    toast(t('app.reset.done'), { action: t('app.undo'), onAction: () => { S.draft = before; buildPanel($('panel-body'), settingsChanged); settingsChanged(); } });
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
  // another lens (a viewer) or another member to compare with, or the household read again: the panel, every card,
  // the map, the market and the counts follow at once
  on('profile', () => {
    accountUi(); panelTitle(); buildPanel($('panel-body'), settingsChanged); markDirty(); drawNotice();
    cards.clear(); favCards.clear(); syncFilters(); refresh(false); marketDrawn = false;
    if (tab === 'questions') setTab('questions', false);
    if (tab === 'market') { marketDrawn = true; renderMarket($('market')); }
  });
  window.addEventListener('popstate', () => applyRoute(false));
  window.addEventListener('hashchange', () => { if (location.hash === ACCOUNT_HASH) applyRoute(false); });
  applyRoute(true);
  favCount();                                   // the nav counter is drawn at once, not at the first change
  setPinned(store.get('appart.panelPinned') === '1');
  if (store.get('appart.panelPinned') === '1' && !isPhone() && tab === 'list') setPanel(true);
  // a household not set up yet (no destination, ...): the wizard (setupview.js) opens by itself for the owner,
  // unless it was put off in this tab; then a toast points to « Premiers réglages » in the account menu
  if (!S.loadError && S.household && S.household.setup && S.household.setup.done === false && can('settings')) introDone.then(() => setTimeout(() => maybeOpenSetup(moduleCtx()), 700));
  window.__appart = { S, map, firstRenderMs: Math.round(performance.now() - t0), cards, refresh: autoRefresh, setLens, whenWhole };
}
main();
