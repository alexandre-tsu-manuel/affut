// Status history (static/js/statuslog.js) and the filters / sort that read it (static/js/filters.js): who put a flat in
// its status, since when; duplicates merged; unknown last; the sort label; saved views of before.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { flatLog, enteredOf, changes, applyChange, historyText } from '../static/js/statuslog.js';
import { statusByChoices, cleanFavWho, defaultView, sanitizeView, passes, sortGroups, sortLabel, sortNote, activeFilters, removeFilter, dirWords, SORTS, cleanSince, sinceLabel, syncOrder } from '../static/js/filters.js';

const H = {
  'bienici:a': [{ status: 'a_contacter', profile: 'p1', at: '2026-11-20T13:02:00Z' }, { status: 'contacte', profile: 'p2', at: '2026-11-21T08:10:00Z' }],
  // a duplicate publication of the same flat, put in "contacte" a few seconds later (one click on the group)
  'jinka:a2': [{ status: 'contacte', profile: 'p2', at: '2026-11-21T08:10:02Z' }],
  'bienici:b': [{ status: 'a_contacter', profile: null, at: '2026-11-18T12:00:00Z' }],
  'bienici:c': [{ status: 'a_contacter', profile: 'p1', at: '2026-11-19T09:00:00Z' }],
};

test('the moment a flat entered its current status: earliest entry of its last run, publications merged', () => {
  assert.deepEqual(enteredOf(['bienici:a', 'jinka:a2'], H, 'contacte'), { status: 'contacte', profile: 'p2', at: '2026-11-21T08:10:00Z' });
  // the same status set twice in a row (another publication, later): the first one counts
  const twice = { x: [{ status: 'a_contacter', profile: 'p1', at: '2026-11-10T00:00:00Z' }], y: [{ status: 'a_contacter', profile: 'p2', at: '2026-11-12T00:00:00Z' }] };
  assert.equal(enteredOf(['x', 'y'], twice, 'a_contacter').profile, 'p1');
  // a run broken by another status: only the last streak counts
  const back = { x: [{ status: 'a_contacter', profile: 'p1', at: '2026-11-10T00:00:00Z' }, { status: 'ecarte', profile: 'p2', at: '2026-11-11T00:00:00Z' }, { status: 'a_contacter', profile: 'p2', at: '2026-11-12T00:00:00Z' }] };
  assert.deepEqual(enteredOf(['x'], back, 'a_contacter'), { status: 'a_contacter', profile: 'p2', at: '2026-11-12T00:00:00Z' });
  // no entry, or a history that does not end with the current status: unknown
  assert.equal(enteredOf(['zzz'], H, 'nouveau'), null);
  assert.equal(enteredOf(['bienici:a'], H, 'visite'), null);
  assert.equal(flatLog(['bienici:a', 'jinka:a2'], H).length, 3);
});

test('the short history: one line per change, publications made together counted once', () => {
  const list = changes(['bienici:a', 'jinka:a2'], H);
  assert.deepEqual(list.map(e => e.status), ['a_contacter', 'contacte']);
  const text = historyText(list, { a_contacter: 'À contacter', contacte: 'Contacté' }, p => ({ p1: 'Chloé', p2: 'Bruno' }[p]));
  assert.match(text, /^À contacter — Chloé, \d\d\/11 \d\d:02 ; Contacté — Bruno, \d\d\/11 \d\d:10$/);
  assert.equal(historyText(changes(['bienici:b'], H), { a_contacter: 'À contacter' }, () => 'x').startsWith('À contacter — auteur inconnu, '), true);
});

test('optimistic change and undo, as the server does', () => {
  const h = { k: [{ status: 'a_contacter', profile: 'p1', at: '1' }] };
  applyChange(h, 'k', 'a_contacter', 'ecarte', 'p2', '2');
  assert.deepEqual(h.k.map(e => e.status), ['a_contacter', 'ecarte']);
  applyChange(h, 'k', 'ecarte', 'a_contacter', 'p2', '3', true);           // undo: the change is dropped, the former streak kept
  assert.deepEqual(h.k, [{ status: 'a_contacter', profile: 'p1', at: '1' }]);
  applyChange(h, 'n', 'nouveau', 'ecarte', 'p2', '4'); applyChange(h, 'n', 'ecarte', 'nouveau', 'p2', '5', true);
  assert.ok(!('n' in h));
  applyChange(h, 'k', 'a_contacter', 'a_contacter', 'p2', '6');            // no change: nothing
  assert.equal(h.k.length, 1);
});

// ---- filters and sort
const st = { a: 'contacte', b: 'a_contacter', c: 'a_contacter', d: 'nouveau' };
const mem = { a: ['bienici:a', 'jinka:a2'], b: ['bienici:b'], c: ['bienici:c'], d: ['bienici:d'] };
const G = k => ({ key: k, l: {}, members: mem[k].map(key => ({ key, source: key.split(':')[0] })), status: 'active', result: { score: { a: 50, b: 60, c: 70, d: 80 }[k], cut: false } });
const NOW = new Date('2026-11-21T12:00:00Z');
const ctx = { now: NOW, stateOf: g => ({ status: st[g.key], favourite: false }), enteredOf: g => enteredOf(mem[g.key], H, st[g.key]) };
const flats = ['a', 'b', 'c', 'd'].map(G);
const keep = (view, c = ctx) => flats.filter(g => passes(g, { ...defaultView(), ...view }, c)).map(g => g.key);

test('filter by status, by who put it there, since when', () => {
  assert.deepEqual(keep({ statuses: ['a_contacter'] }), ['b', 'c']);
  assert.deepEqual(keep({ statuses: ['a_contacter'], statusBy: 'p1' }), ['c']);
  assert.deepEqual(keep({ statuses: ['a_contacter'], statusBy: 'unknown' }), ['b']);
  assert.deepEqual(keep({ statusBy: 'p2' }), ['a']);                         // without a status filter: the current status
  assert.deepEqual(keep({ statusBy: 'unknown' }), ['b']);                    // never given a status (d): not "unknown"
  assert.deepEqual(keep({ statusSince: { from: '2026-11-19' } }), ['a', 'c']);
  assert.deepEqual(keep({ statusSince: { preset: 'd0' } }), ['a']);
  assert.deepEqual(keep({ statusSince: { from: '2026-11-18', to: '2026-11-18' } }), ['b']);
  // without the history (older server): these two are ignored, never hiding everything
  assert.deepEqual(keep({ statusBy: 'p1', statusSince: { preset: 'd0' } }, { ...ctx, enteredOf: null }), ['a', 'b', 'c', 'd']);
});

test('sort by the date of passage: most recent first, unknown last in both directions; label with one status', () => {
  const key = list => list.map(g => g.key);
  assert.deepEqual(key(sortGroups(flats, { key: 'statusAt', dir: 'desc' }, ctx)), ['a', 'c', 'b', 'd']);
  assert.deepEqual(key(sortGroups(flats, { key: 'statusAt', dir: 'asc' }, ctx)), ['b', 'c', 'a', 'd']);
  assert.equal(SORTS.find(s => s.key === 'statusAt').dir, 'desc');
  assert.equal(dirWords('statusAt', 'desc'), 'du plus récent au plus ancien');
  const labels = { a_contacter: 'À contacter', contacte: 'Contacté' };
  assert.equal(sortLabel('statusAt', defaultView(), labels), 'Date de passage au statut');
  assert.equal(sortLabel('statusAt', { ...defaultView(), statuses: ['a_contacter'] }, labels), 'Date de passage en « À contacter »');
  assert.equal(sortLabel('statusAt', { ...defaultView(), statuses: ['a_contacter', 'contacte'] }, labels), 'Date de passage au statut');
  const names = { status: s => labels[s] || s, profile: p => ({ p1: 'Chloé', p2: 'Bruno' }[p]) };
  assert.match(sortNote('statusAt', flats[2], ctx, names), /^Passage en « À contacter » : 19\/11 à \d\d:00, par Chloé$/);
  assert.equal(sortNote('statusAt', flats[3], ctx, names), 'Passage en « nouveau » : date inconnue');
});

test('chips: "Statut : À contacter", "par Chloé", "passé à ce statut depuis le 20/11"; removable one by one', () => {
  const v = { ...defaultView(), statuses: ['a_contacter'], statusBy: 'p1', statusSince: { from: '2026-11-20' } };
  syncOrder(v);
  const names = { status: s => ({ a_contacter: 'À contacter' }[s]), profile: p => ({ p1: 'Chloé' }[p]), now: NOW };
  assert.deepEqual(activeFilters(v, names).map(f => f.label), ['Statut : À contacter', 'par Chloé', 'passé à ce statut depuis le 20/11']);
  assert.equal(sinceLabel({ preset: 'd3' }, { now: NOW }), 'passé à ce statut depuis le 18/11');
  assert.equal(sinceLabel({ preset: 'd0' }, { now: NOW }), "passé à ce statut aujourd'hui");
  assert.deepEqual(activeFilters(v, { ...names, logOff: true }).map(f => f.label), ['Statut : À contacter']);      // older server: not shown
  removeFilter(v, 'statusBy'); removeFilter(v, 'statusSince');
  assert.equal(v.statusBy, null); assert.equal(v.statusSince, null); assert.deepEqual(v.statuses, ['a_contacter']);
});

test('saved views: one of before (v1) keeps its statuses and gets the new keys; bad values dropped; round trip', () => {
  const old = { v: 1, sort: { key: 'status', dir: 'asc' }, statuses: ['a_contacter', 'contacte'], hideDiscarded: true, order: ['status:a_contacter'] };
  const v = sanitizeView(old);
  assert.deepEqual(v.statuses, ['a_contacter', 'contacte']); assert.equal(v.statusBy, null); assert.equal(v.statusSince, null);
  assert.deepEqual(v.sort, { key: 'status', dir: 'asc' }); assert.equal(v.v, 2);
  // the author filter is read against the household as it is now: a member who left (or never was) is dropped
  const w = sanitizeView({ statusBy: 'p7', statusSince: { preset: 'visit' }, sort: { key: 'statusAt', dir: 'asc' } }, { all: ['m_alice00000', 'p2'] });
  assert.equal(w.statusBy, null); assert.equal(w.statusSince, null); assert.deepEqual(w.sort, { key: 'statusAt', dir: 'asc' });
  const x = sanitizeView({ statusBy: 'unknown', statusSince: { from: '2026-11-22', to: '2026-11-20' } });
  assert.equal(x.statusBy, 'unknown'); assert.deepEqual(x.statusSince, { from: '2026-11-20', to: '2026-11-22' });
  assert.deepEqual(sanitizeView(JSON.parse(JSON.stringify(x))), x);
  assert.deepEqual(cleanSince({ preset: 'd7' }), { preset: 'd7' });
});

// ---- 1, 2 and 4 members: the author filter offers the members of the household, the favourites view converts
const A = 'm_alice00000', B = 'm_bruno00000', C = 'm_chloe00000', D = 'm_david00000';
test('author filter: one choice per member of the household (1, 2, 4 members, a viewer included), then "auteur inconnu"', () => {
  assert.deepEqual(statusByChoices([A]), [A, 'unknown']);
  assert.deepEqual(statusByChoices([A, B]), [A, B, 'unknown']);
  assert.deepEqual(statusByChoices([A, B, C, D]), [A, B, C, D, 'unknown']);
  const four = { me: A, members: [A, B, C], all: [A, B, C, D] };
  assert.equal(sanitizeView({ statusBy: D }, four).statusBy, D);                         // a viewer may have set a status before
  assert.equal(sanitizeView({ statusBy: 'm_gone000000' }, four).statusBy, null);
  assert.equal(sanitizeView({ statusBy: 'unknown' }, four).statusBy, 'unknown');
  assert.equal(sanitizeView({ statusBy: '<b>' }).statusBy, null);                         // no household yet: a well-formed id only
  const names = { status: s => s, profile: p => ({ [C]: 'Chloé' }[p]), now: NOW };
  assert.deepEqual(activeFilters({ ...defaultView(), statusBy: C }, names).map(f => f.label), ['par Chloé']);
});

test('stored views of before: "l\'autre" becomes the other member with two, "n\'importe qui" with more or alone; "les deux" = everyone', () => {
  const two = { me: A, members: [A, B], all: [A, B] }, four = { me: A, members: [A, B, C], all: [A, B, C, D] }, one = { me: A, members: [A], all: [A] };
  assert.equal(cleanFavWho('other', two), `member:${B}`);
  assert.equal(cleanFavWho('other', four), 'any'); assert.equal(cleanFavWho('other', one), 'any');
  assert.equal(cleanFavWho('both', four), 'all'); assert.equal(cleanFavWho('mine', four), 'mine');
  assert.equal(cleanFavWho(`member:${C}`, four), `member:${C}`);
  assert.equal(cleanFavWho(`member:${D}`, four), 'mine');                                  // a viewer stars nothing
  assert.equal(cleanFavWho(`member:${A}`, four), 'mine');                                  // myself: "mes favoris"
  assert.equal(cleanFavWho('nonsense', four), 'mine');
  // read from the former key `favView` too, kept under `favWho`, round trip
  const v = sanitizeView({ favView: 'other' }, two); assert.equal(v.favWho, `member:${B}`);
  assert.deepEqual(sanitizeView(JSON.parse(JSON.stringify(v)), two), v);
  assert.equal(sanitizeView({ favWho: `member:${C}` }, two).favWho, 'mine');              // Chloé left: back to mine
});
