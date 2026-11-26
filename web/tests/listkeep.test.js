// A list that stays put while its flats change state (static/js/listkeep.js): the order kept after a reload of the
// data, and what becomes of a card whose flat changed state.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { settle, fate, STALE_TAIL, openMemory } from '../static/js/listkeep.js';

test('settle: without pinned keys, the fresh order as it is', () => {
  assert.deepEqual(settle(['a', 'b', 'c'], ['c', 'a', 'd'], new Set()), ['c', 'a', 'd']);
  assert.deepEqual(settle([], ['a', 'b'], []), ['a', 'b']);
  assert.deepEqual(settle(['a', 'b'], [], new Set()), []);
});

test('settle: a pinned key that left the fresh order comes back right after the flat that preceded it', () => {
  assert.deepEqual(settle(['a', 'b', 'c', 'd'], ['a', 'c', 'd'], new Set(['b'])), ['a', 'b', 'c', 'd']);
  // its predecessor moved: it follows it
  assert.deepEqual(settle(['a', 'b', 'c', 'd'], ['c', 'd', 'a'], new Set(['b'])), ['c', 'd', 'a', 'b']);
  // its predecessor left too (not pinned): the one before that
  assert.deepEqual(settle(['a', 'x', 'b', 'c'], ['a', 'c'], new Set(['b'])), ['a', 'b', 'c']);
  // it was first: it stays first
  assert.deepEqual(settle(['b', 'a', 'c'], ['a', 'c'], new Set(['b'])), ['b', 'a', 'c']);
  // new flats of the reload take their own rank, the pinned one does not move for them
  assert.deepEqual(settle(['a', 'b', 'c'], ['n', 'a', 'm', 'c'], new Set(['b'])), ['n', 'a', 'b', 'm', 'c']);
});

test('settle: several pinned keys in a row keep their order; unpinned leavers are dropped; never a key twice', () => {
  assert.deepEqual(settle(['a', 'b', 'c', 'd', 'e'], ['a', 'e'], new Set(['b', 'c'])), ['a', 'b', 'c', 'e']);
  assert.deepEqual(settle(['a', 'b', 'c'], ['a', 'b', 'c'], new Set(['b'])), ['a', 'b', 'c']);      // pinned but still there: where the fresh order puts it
  assert.deepEqual(settle(['a', 'b'], ['a', 'a', 'b'], new Set()), ['a', 'b']);
  assert.deepEqual(settle(['a', 'b', 'c'], ['a', 'c'], ['b', 'zz']), ['a', 'b', 'c']);                // an array works, an unknown pinned key is ignored
  const prev = ['a', 'b', 'c'], fresh = ['c', 'a'];
  settle(prev, fresh, new Set(['b']));
  assert.deepEqual([prev, fresh], [['a', 'b', 'c'], ['c', 'a']]);                                     // inputs untouched
});

const st = (fav, status = 'nouveau') => ({ fav, status });

test('fate: a flat that still belongs has nothing to say, unless the list is sorted by status and its status changed', () => {
  assert.equal(fate({ ok: true, before: st(false), now: st(true) }), null);
  assert.equal(fate({ ok: true, before: st(true), now: st(true, 'visite') }), null);
  assert.equal(fate({ ok: true, before: st(true), now: st(false), favFilter: false, statusSort: true }), null);
  const f = fate({ ok: true, before: st(true), now: st(true, 'visite'), statusSort: true });
  assert.equal(f.kind, 'rank'); assert.equal(f.undo, false); assert.ok(f.text.startsWith('Statut modifié.') && f.text.endsWith(STALE_TAIL));
  assert.equal(fate({ ok: true, now: st(true, 'visite'), statusSort: true }), null);                  // former state unknown: nothing invented
});

test('fate: under « Mes favoris », a star removed keeps the card, with an undo', () => {
  const f = fate({ ok: false, before: st(true), now: st(false), favFilter: true });
  assert.deepEqual([f.kind, f.undo], ['fav', true]); assert.ok(f.text.startsWith('Retiré des favoris.'));
  // put back then removed again: same; the former state unknown: said, but nothing to undo
  assert.deepEqual(fate({ ok: false, now: st(false), favFilter: true }).undo, false);
  assert.equal(fate({ ok: false, now: st(false), favFilter: true }).kind, 'fav');
});

test('fate: another filter no longer passes (status filter): kept in place, said in general words', () => {
  const f = fate({ ok: false, before: st(false, 'contacte'), now: st(false, 'visite') });
  assert.deepEqual([f.kind, f.undo], ['filter', true]); assert.ok(f.text.startsWith('Ne correspond plus aux filtres.'));
  // under « Mes favoris » but the star is still there: the status filter is the reason
  assert.equal(fate({ ok: false, before: st(true, 'contacte'), now: st(true, 'visite'), favFilter: true }).kind, 'filter');
  // it was never a favourite of the list's snapshot: not "retiré des favoris"
  assert.equal(fate({ ok: false, before: st(false, 'contacte'), now: st(false, 'visite'), favFilter: true }).kind, 'filter');
});

test('fate: discarded just now, the card leaves (that is what was asked); already discarded before, it does not', () => {
  assert.deepEqual(fate({ ok: false, before: st(false), now: st(false, 'ecarte') }), { kind: 'gone' });
  assert.deepEqual(fate({ ok: false, before: st(true, 'visite'), now: st(true, 'ecarte'), favFilter: true }), { kind: 'gone' });
  assert.equal(fate({ ok: false, before: st(true, 'ecarte'), now: st(false, 'ecarte'), favFilter: true }).kind, 'fav');
  assert.equal(fate({ ok: true, before: st(false), now: st(false, 'ecarte') }), null);                // discarded flats are shown: it stays
});

test('fate: no markup in the words shown on the card', () => {
  for (const f of [fate({ ok: false, before: st(true), now: st(false), favFilter: true }), fate({ ok: false, before: st(false, 'a'), now: st(false, 'b') }), fate({ ok: true, before: st(true), now: st(true, 'visite'), statusSort: true })])
    assert.ok(!/[<>&]/.test(f.text), f.text);
});

// ---- withdrawn flats (every publication removed): hidden by default, shown again on request, after the live ones
test('withdrawn flats: hidden by default, counted, shown after the live ones on request; missing is not withdrawn', async () => {
  const { isGone, splitGone } = await import('../static/js/listkeep.js');
  const g = (key, status) => ({ key, status }), list = [g('a', 'removed'), g('b', 'active'), g('c', 'missing'), g('d', 'removed'), g('e', 'active')];
  assert.ok(isGone(list[0]) && !isGone(list[1]) && !isGone(list[2]) && !isGone(null));       // "manquante" stays visible
  const hid = splitGone(list);
  assert.deepEqual([hid.list.map(x => x.key), hid.hidden, hid.gone], [['b', 'c', 'e'], 2, 2]);
  const all = splitGone(list, true);
  assert.deepEqual([all.list.map(x => x.key), all.hidden, all.gone], [['b', 'c', 'e', 'a', 'd'], 0, 2]);
  assert.deepEqual(splitGone([g('b', 'active')]), { list: [g('b', 'active')], hidden: 0, gone: 0 });
});

test('withdrawn flats: the line that says so, in both states, and nothing when there is none', async () => {
  const { goneWords } = await import('../static/js/listkeep.js');
  assert.equal(goneWords(0), null);
  assert.deepEqual(goneWords(3), { text: '3 annonces retirées masquées', action: 'Afficher' });
  assert.deepEqual(goneWords(1), { text: '1 annonce retirée masquée', action: 'Afficher' });
  assert.deepEqual(goneWords(3, true), { text: '3 annonces retirées affichées', action: 'Masquer' });
  assert.deepEqual(goneWords(3, false, 'fav'), { text: '', action: 'Afficher les 3 favoris retirés' });
  assert.deepEqual(goneWords(1, false, 'fav'), { text: '', action: 'Afficher le favori retiré' });
  assert.deepEqual(goneWords(2, true, 'fav'), { text: '', action: 'Masquer les 2 favoris retirés' });
  assert.deepEqual(goneWords(2, false, 'favs'), { text: '2 favoris retirés masqués', action: 'Afficher' });
  assert.deepEqual(goneWords(1, true, 'favs'), { text: '1 favori retiré affiché', action: 'Masquer' });
});

test('fate: a flat withdrawn while the page is open keeps its place, with a line that says so, and is not undoable', async () => {
  const { WITHDRAWN_HIDE, WITHDRAWN_LAST } = await import('../static/js/listkeep.js');
  const live = { fav: true, status: 'nouveau', gone: false }, gone = { ...live, gone: true };
  // the list hides the withdrawn ones: it no longer belongs
  assert.deepEqual(fate({ ok: false, before: live, now: gone }), { kind: 'withdrawn', text: WITHDRAWN_HIDE, undo: false });
  assert.deepEqual(fate({ ok: false, before: live, now: gone, favFilter: true }), { kind: 'withdrawn', text: WITHDRAWN_HIDE, undo: false });
  assert.match(WITHDRAWN_HIDE, /^Annonce retirée — elle sera masquée au prochain rechargement/);
  // the list shows them: it still belongs, but would go after the live ones
  assert.deepEqual(fate({ ok: true, before: live, now: gone }), { kind: 'withdrawn', text: WITHDRAWN_LAST, undo: false });
  // withdrawn before the list was drawn (shown on request), or back online: nothing to say
  assert.equal(fate({ ok: true, before: gone, now: gone }), null);
  assert.equal(fate({ ok: true, before: gone, now: live }), null);
  assert.equal(fate({ ok: true, before: live, now: live }), null);
  // what the user did comes first: discarded leaves, a star removed says so
  assert.deepEqual(fate({ ok: false, before: live, now: { ...gone, status: 'ecarte' } }), { kind: 'gone' });
  assert.equal(fate({ ok: false, before: live, now: { ...gone, fav: false }, favFilter: true }).kind, 'fav');
});

// The score breakdown of a card, unfolded by the user, is remembered by flat: a card rebuilt without being asked
// (reload, regrouping, another formula) opens it again; only the user closes it.
test('openMemory: what the user unfolded is remembered by flat key until the user folds it again', () => {
  const list = openMemory(), fav = openMemory();
  assert.equal(list.is('lbc:1'), false);
  list.set('lbc:1', true);
  assert.equal(list.is('lbc:1'), true);                 // a card built again for the same flat reads it open
  assert.equal(list.is('lbc:2'), false);
  assert.equal(fav.is('lbc:1'), false);                 // each page has its own cards and its own memory
  list.set('lbc:1', true); list.set('lbc:1', false);
  assert.equal(list.is('lbc:1'), false);
  list.set('lbc:3', false);
  assert.equal(list.is('lbc:3'), false);
});
