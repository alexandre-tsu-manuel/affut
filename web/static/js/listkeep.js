// A list that stays put while its flats change state: the PURE part (no DOM, no network, no storage).
// A star, a status, a reload of the data never rebuild the list nor move the page: only an explicit change of sort,
// filters, search or profile draws it again from the top (app.js). Between two of those, a card whose flat no longer
// passes the filters keeps its place ("pinned"), dimmed, with a line that says why and offers to undo.

export const STALE_TAIL = "L'annonce garde sa place jusqu'au prochain tri, filtre ou changement de page.";

// The order to show after a reload of the data: the fresh order, plus the pinned keys (no longer in it) put back
// right after the nearest flat that preceded them and is still there. Keys only; never twice the same key.
//   prev: keys in the order shown so far; fresh: keys in the new order; pinned: Set (or array) of keys to keep.
export function settle(prev, fresh, pinned) {
  const keep = new Set(pinned), out = [...new Set(fresh)], has = new Set(out);
  let after = null;                                   // last key of `prev` that is in `out`
  for (const k of prev) {
    if (has.has(k)) { after = k; continue; }
    if (!keep.has(k)) continue;
    out.splice(after === null ? 0 : out.indexOf(after) + 1, 0, k);
    has.add(k); after = k;
  }
  return out;
}

// What becomes of a card after a change of its flat's state.
//   ok: the flat still passes the list's filters; before / now: {fav, status} when the list was last drawn in full
//   and now; favFilter: the list only shows my favourites; statusSort: the list is sorted by status.
//   before / now may carry `gone` (the flat is withdrawn: all its publications removed): a flat withdrawn while the
//   page is open gives {kind: 'withdrawn'}; it keeps its place, dimmed, whether the list hides the withdrawn or not.
// null: nothing to say. {kind: 'gone'}: discarded by the user just now, the card leaves (that is what was asked).
// {kind: 'fav' | 'filter', text, undo}: it no longer belongs but keeps its place, dimmed (undo: its former state is
// known and differs). {kind: 'rank', text}: it still belongs but its rank changed with its status; it keeps its place.
export function fate({ ok, before = null, now, favFilter = false, statusSort = false }) {
  const moved = !!before && (before.fav !== now.fav || before.status !== now.status);
  const withdrawn = !!now.gone && !!before && !before.gone;      // every publication was removed since the list was drawn
  if (!ok) {
    if (now.status === 'ecarte' && before && before.status !== 'ecarte') return { kind: 'gone' };
    if (favFilter && !now.fav && (!before || before.fav)) return { kind: 'fav', text: `Retiré des favoris. ${STALE_TAIL}`, undo: moved };
    if (withdrawn) return { kind: 'withdrawn', text: WITHDRAWN_HIDE, undo: false };
    return { kind: 'filter', text: `Ne correspond plus aux filtres. ${STALE_TAIL}`, undo: moved };
  }
  if (withdrawn) return { kind: 'withdrawn', text: WITHDRAWN_LAST, undo: false };
  if (statusSort && before && before.status !== now.status) return { kind: 'rank', text: `Statut modifié. ${STALE_TAIL}`, undo: false };
  return null;
}

// ---- withdrawn flats (every publication removed; "missing" at the last walk is NOT withdrawn): hidden by default
// wherever flats are browsed, shown again on request, after the live ones. Nothing is deleted: star, rating, status
// and notes stay with the flat and come back with it when the ad is online again.
export const WITHDRAWN_HIDE = 'Annonce retirée — elle sera masquée au prochain rechargement.';
export const WITHDRAWN_LAST = 'Annonce retirée — elle sera classée après les annonces en ligne au prochain tri.';
export const isGone = g => !!g && g.status === 'removed';
// What a page lists: {list, hidden}. show false: the live flats, `hidden` withdrawn ones left out. show true: all of
// them, the withdrawn after the live ones (each part keeps its order), hidden 0.
export function splitGone(list, show = false) {
  const live = list.filter(g => !isGone(g)), gone = list.filter(isGone);
  return show ? { list: [...live, ...gone], hidden: 0, gone: gone.length } : { list: live, hidden: gone.length, gone: gone.length };
}
// The line that says so: {text, action}. n: how many withdrawn; shown: they are on the page now. kind 'fav': the
// favourites page, where the button carries the whole sentence (text is empty). null when there is none.
export function goneWords(n, shown = false, kind = 'list') {
  if (!n) return null;
  const s = n > 1 ? 's' : '';
  if (kind === 'fav') return { text: '', action: `${shown ? 'Masquer' : 'Afficher'} ${n > 1 ? `les ${n} favoris retirés` : 'le favori retiré'}` };
  const what = kind === 'favs' ? `favori${s} retiré${s}` : `annonce${s} retirée${s}`, e = kind === 'favs' ? '' : 'e';
  return { text: `${n} ${what} ${shown ? `affiché${e}${s}` : `masqué${e}${s}`}`, action: shown ? 'Masquer' : 'Afficher' };
}

// ---- what the user unfolded on a card (the score breakdown): remembered by flat, not by DOM node. A card is rebuilt
// without anybody asking (the periodic reload, the rest of the listings, duplicates regrouped, another formula: the
// groups are new objects); it comes back as the user left it. Only a click of the user opens or closes.
// One memory per page (the list, the favourites): {is(key), set(key, open)}.
export function openMemory() {
  const open = new Set();
  return { is: key => open.has(key), set(key, on) { if (on) open.add(key); else open.delete(key); } };
}

// The controls of a card, in document order: the focus is given back by rank after a card was rebuilt (app.js).
export const CONTROLS = 'button, a[href], select, textarea, input';
