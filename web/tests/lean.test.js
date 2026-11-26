// The lean list (api/listings?v=3, v=2 answers still read, dash/adapter.py): nulls put back, first photos only (the others fetched at the first
// use of a carousel), the second part of the listings merged in after the first paint, the minutes to the hubs on demand.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { S, inflate, buildGroups, photoCount, fullOf, loadAll, refreshData, rescore, whenWhole, on, counts } = await import('../static/js/store.js');
const { DEFAULTS, clone, score, layoutChecks } = await import('../static/js/scoring.js');
const { buildTable } = await import('../static/js/compare.js');

const SHAPE = { '': ['source', 'source_id', 'title', 'rent', 'rent_basis', 'rent_cc', 'rent_hc', 'surface', 'rooms', 'furnished', 'status', 'first_seen', 'last_seen', 'removed_at', 'dup_group', 'dup', 'photos', 'photo_count',
  'photo_count_merged', 'thumbnail_url', 'detail_complete', 'outdoor', 'layout', 'summer', 'aesthetic', 'capped', 'cap', 'area', 'drive', 'paris', 'ai', 'code', 'total_cost_month', 'total_cost_complete', 'energy_cost_month'],
  outdoor: ['kind', 'm2', 'cat_safe'], layout: ['living_m2', 'living_fits_sofa', 'living_reason', 'wc_separate'], summer: ['ac', 'ac_kind', 'top_floor', 'through', 'shutters'],
  aesthetic: ['score', 'parquet', 'renovated_or_recent'], capped: ['kind', 'label', 'category'], area: ['safety', 'supermarket', 'pharmacy'], 'area.safety': ['violence', 'property'],
  'area.safety.violence': ['ratio', 'band', 'label', 'reliable'], drive: ['mid', 'lo', 'hi', 'estimate'], ai: ['summary'], dup: ['kind', 'primary', 'n'] };
// one lean listing: what the server sends (no null, no `key`)
const lean = (source, id, o = {}) => ({ source, source_id: id, status: 'active', rent: 1500, rent_basis: 'cc', rent_cc: 1500, surface: 70, rooms: 3, first_seen: '2026-11-10T08:00:00Z', last_seen: '2026-11-12T08:00:00Z',
  photos: [], photo_count: 0, summer: {}, aesthetic: { score: 0.5 }, capped: { category: 'unknown' }, area: { safety: {} }, code: `c${source}${id}`, total_cost_complete: false, ...o });
const DOOR = { complete: true, door: { offpeak: { min: 40, via: '10 min à pied, RER A Trappes' }, peak: { min: 42 } } };
const HUBS = n => Object.fromEntries(Object.keys(DEFAULTS.paris.hubs).map(hub => [hub, { walk: { offpeak: { min: { mid: n, lo: n - 2, hi: n + 2 } }, peak: { min: { mid: n + 1, lo: n - 1, hi: n + 3 } } }, bike: { offpeak: null, peak: null } }]));

test('inflate: every key the page reads is back, null when the server left it out, at every depth', () => {
  const d = inflate({ v: 2, shape: SHAPE, listings: [lean('bienici', 'b1', { outdoor: { kind: 'balcon' }, area: { safety: { violence: { ratio: 0.4, band: 1 } }, supermarket: null }, paris: clone(DOOR) })] });
  const l = d.listings[0];
  assert.equal(l.key, 'bienici:b1');
  for (const k of SHAPE['']) assert.ok(k in l, k);
  assert.equal(l.title, null); assert.equal(l.detail_complete, null); assert.equal(l.dup_group, null); assert.equal(l.furnished, null); assert.equal(l.cap, null); assert.equal(l.layout, null);
  assert.deepEqual(l.outdoor, { kind: 'balcon', m2: null, cat_safe: null });                                    // "looked at, nothing more known" stays an object
  assert.deepEqual(l.summer, { ac: null, ac_kind: null, top_floor: null, through: null, shutters: null });
  assert.deepEqual(l.area, { safety: { violence: { ratio: 0.4, band: 1, label: null, reliable: null }, property: null }, supermarket: null, pharmacy: null });
  assert.deepEqual(l.paris.hubs, {}); assert.deepEqual(l.paris.stations, []); assert.equal(l.paris.door.offpeak.min, 40);      // the journey object is sent as it is
  assert.deepEqual(l.photos, []); assert.equal(l.rent, 1500); assert.equal(l.total_cost_complete, false);
});

test('inflate: an answer of a server that does not know the lean list is left untouched', () => {
  const full = { key: 'x:1', source: 'x', source_id: '1', photos: ['a'], paris: null, slim: true };
  const d = inflate({ listings: [full], count: 1 });
  assert.deepEqual(d.listings[0], { key: 'x:1', source: 'x', source_id: '1', photos: ['a'], paris: null, slim: true });
  assert.equal(inflate(null), null);
});

test('photos: the list holds the first ones, the count is right from the start, the full listing brings the others', async () => {
  const P = n => Array.from({ length: n }, (_, i) => `https://img.example/p${i}.jpg`);
  const [l] = inflate({ shape: SHAPE, listings: [lean('inli', 'i1', { photos: P(3), photo_count: 11 })] }).listings;
  const [g] = buildGroups([l]);
  assert.equal(g.l.photos.length, 3); assert.equal(g.l.photos_rest, 8); assert.equal(g.l.photos_more, false);
  assert.equal(photoCount(g.l, 0, 3), '1 / 11'); assert.equal(photoCount(g.l, 2, 3), '3 / 11');
  // nothing more to fetch: a listing with as many photos as it says, and one without any
  const few = buildGroups(inflate({ shape: SHAPE, listings: [lean('inli', 'i2', { photos: P(2), photo_count: 2 }), lean('inli', 'i3')] }).listings);
  assert.deepEqual(few.map(x => x.l.photos_rest), [0, 0]);
  // a merged gallery to come is counted its own way (as before), not twice
  const [m] = buildGroups(inflate({ shape: SHAPE, listings: [lean('inli', 'i4', { photos: P(3), photo_count: 9, photo_count_merged: 14, dup_group: 'dup-1', dup: { kind: 'same', primary: true, n: 2 } }),
    lean('bienici', 'b4', { photos: P(3), photo_count: 7, dup_group: 'dup-1', dup: { kind: 'same', primary: false, n: 2 } })] }).listings);
  assert.equal(m.l.photos_more, true); assert.equal(m.l.photos_rest, 0); assert.equal(m.l.photo_count, 14);
  // the full listing (api/listing): every photo, in the same order, nothing left to fetch
  const calls = [];
  globalThis.fetch = async path => { calls.push(path); return { ok: true, status: 200, json: async () => ({ ...l, photos: P(11), photo_count: 11, description: 'x' }) }; };
  const f = await fullOf(g);
  assert.deepEqual(calls, ['api/listing?key=inli%3Ai1']);
  assert.equal(f.l.photos.length, 11); assert.equal(f.l.photos_rest, 0); assert.deepEqual(f.l.photos.slice(0, 3), g.l.photos);
  assert.equal(photoCount(f.l, 4, 11), '5 / 11');
});

test('publications of a flat keep the order they had when the list carried 8 photo addresses', () => {
  const ls = inflate({ shape: SHAPE, listings: [lean('a', '1', { photos: ['x', 'y', 'z'], photo_count: 4, dup_group: 'd' }), lean('b', '1', { photos: ['x', 'y', 'z'], photo_count: 9, dup_group: 'd' }),
    lean('c', '1', { photos: ['x', 'y', 'z'], photo_count: 30, dup_group: 'd' })] }).listings;
  // no primary named: the best-documented first; 9 and 30 photos both counted 8 (a tie, by key), 4 after them
  assert.deepEqual(buildGroups(ls)[0].members.map(m => m.key), ['b:1', 'c:1', 'a:1']);
});

// ---- the page loading from a stub server
// signed in as Bruno, in a household of two scoring members (docs/ARCHITECTURE.md §4.1, §4.2)
const MEMBERS = [{ id: 'm_alice', name: 'Alice', role: 'owner', color: 0, scoring: true, active: true }, { id: 'm_bruno', name: 'Bruno', role: 'member', color: 1, scoring: true, active: true }];
const ME = { member: MEMBERS[1], via: 'session', capabilities: { write: true, score: true, settings: false, invite: false }, token: null };
const HOUSEHOLD = () => ({ revision: 1, name: 'Foyer test', members: clone(MEMBERS), destinations: [{ id: 'drive', label: 'Travail', mode: 'drive', role: 'score', position: 0, members: [] },
  { id: 'paris', label: 'Gare', mode: 'transit', role: 'score', position: 1, members: [] }], criteria: [], thresholds: {}, default_weights: {}, setup: { done: true, missing: [] } });
function server({ first, rest = null, tag = 't1', hubs = null, formulas = null, restStatus = 200, listStatus = 200 }) {
  const calls = [], state = { rest, tag, restStatus, listStatus, first };
  const json = (status, body) => ({ ok: status < 400, status, json: async () => body });
  globalThis.fetch = async (path, opts) => {
    calls.push(`${(opts && opts.method) || 'GET'} ${path}`);
    if (path === 'api/listings?v=3') return json(state.listStatus, { db: { present: true, error: null }, sources: [], generated_at: '2026-11-17T10:00:00Z', count: state.first.length + (state.rest || []).length, v: 2, shape: SHAPE,
      rest: state.rest ? { count: state.rest.length, tag: state.tag } : null, hubs: hubs ? 'lazy' : null, listings: clone(state.first) });
    if (path.startsWith('api/listings?v=3&part=rest')) return path.endsWith(`tag=${state.tag}`) && state.restStatus === 200 ? json(200, { v: 2, part: 'rest', tag: state.tag, listings: clone(state.rest) }) : json(state.restStatus === 200 ? 409 : state.restStatus, { stale: true });
    if (path === 'api/listings?v=3&part=hubs') return json(200, { v: 2, part: 'hubs', hubs });
    if (path === 'api/settings') return json(200, { settings: null });
    if (path === 'api/state') return json(200, { states: {} });
    if (path === 'api/me') return json(200, ME);
    if (path === 'api/household') return json(200, HOUSEHOLD());
    if (path === 'api/formula') return json(200, { formulas: formulas || { m_alice: { settings: null, state: 'settled' }, m_bruno: { settings: null, state: 'settled' } } });
    if (path === 'api/answers') return json(200, { answers: {} });
    return json(404, {});
  };
  return { calls, state };
}
const FIRST = () => [lean('bienici', 'b1', { paris: clone(DOOR) }), lean('inli', 'i1', { rent: 1400, rent_cc: 1400, paris: clone(DOOR) })];
const REST = () => [lean('pap', 'p1', { status: 'removed', removed_at: '2026-11-15T08:00:00Z', paris: clone(DOOR) }), lean('seloger', 's1', { furnished: true, paris: clone(DOOR) }),
  lean('seloger', 's2', { rent: 3000, rent_cc: 3000, dup_group: 'dup-9', paris: clone(DOOR) }), lean('pap', 'p2', { rent: 3100, rent_cc: 3100, dup_group: 'dup-9', paris: clone(DOOR) })];

test('second part: merged in after the first paint; counts, codes and groups then see every listing, the first groups are untouched', async () => {
  const srv = server({ first: FIRST(), rest: REST() });
  const events = []; on('more', ev => events.push(ev));
  await loadAll();
  // first paint: the listings of the first part, scored; the page knows some are still to come
  assert.equal(S.loadError, null); assert.equal(S.groups.length, 2); assert.equal(S.pending, 'loading');
  const before = S.groups.slice(), b1 = S.byKey.get('bienici:b1');
  assert.ok(b1.result && typeof b1.result.score === 'number');
  assert.equal(S.byCode.get('cpapp1'), undefined);
  await whenWhole();
  assert.equal(S.pending, null); assert.deepEqual(events, [{ added: 3, rebuilt: false }]);
  assert.equal(S.listings.length, 6); assert.equal(S.groups.length, 5);
  assert.ok(S.groups[0] === before[0] && S.groups[1] === before[1] && S.byKey.get('bienici:b1') === b1);          // same objects: their cards stay
  const dup = S.byKey.get('dup-9');
  assert.deepEqual(dup.members.map(m => m.key).sort(), ['pap:p2', 'seloger:s2']); assert.ok(dup.result.cut);      // scored like the others
  assert.equal(S.byCode.get('cpapp1').key, 'pap:p1'); assert.equal(S.byKey.get('seloger:s2'), dup);
  assert.deepEqual(counts(), { total: 5, cut: 2, removed: 1, discarded: 0, fresh: 0 });
  assert.equal(S.byKey.get('pap:p1').l.furnished, null);                                                          // inflated with the shape of the first part
  assert.deepEqual(srv.calls.filter(c => c.includes('api/listings')), ['GET api/listings?v=3', 'GET api/listings?v=3&part=rest&tag=t1']);
  await whenWhole();                                // nothing pending: resolves at once
});

test('a reload of the data reads both parts before swapping anything', async () => {
  const srv = server({ first: FIRST(), rest: REST() });
  await loadAll(); await whenWhole();
  srv.state.first = [...FIRST(), lean('bienici', 'b7', { paris: clone(DOOR) })]; srv.state.tag = 't2'; srv.calls.length = 0;
  const r = await refreshData();
  assert.equal(S.listings.length, 7); assert.equal(S.pending, null); assert.deepEqual(r.added, ['bienici:b7']); assert.deepEqual(r.removed, []);
  assert.deepEqual(srv.calls.filter(c => c.includes('api/listings')), ['GET api/listings?v=3', 'GET api/listings?v=3&part=rest&tag=t2']);
});

test('second part gone stale (the listings changed between the two answers): the page reloads everything, nothing is half there', async () => {
  const srv = server({ first: FIRST(), rest: REST(), tag: 'old' });
  let stale = 0; on('stale', () => { stale++; });
  const p = loadAll();
  srv.state.tag = 'new';                             // the listings change before the second part is asked: the server answers 409
  await p; await new Promise(done => setTimeout(done, 20));
  assert.equal(stale, 1); assert.equal(S.pending, 'loading'); assert.equal(S.listings.length, 2);      // still said to be incomplete
  await refreshData();                               // what app.js does on 'stale': both parts again
  assert.equal(S.pending, null); assert.equal(S.listings.length, 6);
});

test('second part that cannot be read: said, never silent; a later reload settles it', async () => {
  const srv = server({ first: FIRST(), rest: REST(), tag: 'gone' });
  const p = loadAll(); srv.state.tag = 'other'; await p; await new Promise(done => setTimeout(done, 20));      // stale: gives way to a reload ...
  srv.state.listStatus = 500;
  const events = []; on('more', ev => events.push(ev));
  await assert.rejects(refreshData());                                                                         // ... which fails
  assert.equal(S.pending, 'failed'); assert.deepEqual(events, [{ failed: true }]);
  await whenWhole();                                 // waiters are released on a failure too
  srv.state.listStatus = 200;
  await refreshData();
  assert.equal(S.pending, null); assert.equal(S.listings.length, 6);
});

test('second part unreachable (network): tried three times, then said with a way to try again; never a silent half list', async t => {
  const srv = server({ first: FIRST(), rest: REST(), restStatus: 503 });
  const events = []; let stale = 0; on('more', ev => events.push(ev)); on('stale', () => { stale++; });
  t.mock.timers.enable({ apis: ['setTimeout'] });
  await loadAll();
  assert.equal(S.pending, 'loading');
  for (let i = 0; i < 6 && S.pending === 'loading'; i++) { for (let k = 0; k < 20; k++) await Promise.resolve(); t.mock.timers.tick(3000); }
  for (let k = 0; k < 20; k++) await Promise.resolve();
  t.mock.timers.reset();
  assert.equal(S.pending, 'failed'); assert.deepEqual(events, [{ failed: true }]); assert.equal(stale, 0);
  assert.equal(srv.calls.filter(c => c.includes('part=rest')).length, 3);
  assert.equal(S.groups.length, 2);                  // the first part stays usable
  srv.state.restStatus = 200;
  await refreshData();                               // "Réessayer" (app.js): a reload of the data, both parts
  assert.equal(S.pending, null); assert.equal(S.listings.length, 6);
});

test('a server that does not know the lean list: every listing in the one answer, nothing pending, no second request', async () => {
  const calls = [];
  const old = [{ key: 'x:1', ...lean('x', '1', { photos: ['a', 'b'], photo_count: 12, paris: { complete: true, hubs: HUBS(30), stations: [], door: DOOR.door } }), title: null, dup_group: null, dup: null, furnished: null, removed_at: null }];
  globalThis.fetch = async path => { calls.push(path); const body = path.startsWith('api/listings') ? { db: { present: true, error: null }, sources: [], generated_at: '2026-11-17T10:00:00Z', count: 1, listings: old }
    : path === 'api/settings' ? { settings: null } : path === 'api/state' ? { states: {} } : path === 'api/answers' ? { answers: {} } : path === 'api/me' ? ME : path === 'api/household' ? HOUSEHOLD() : path === 'api/formula' ? { formulas: {} } : null;
    return { ok: !!body, status: body ? 200 : 404, json: async () => body }; };
  await loadAll();
  assert.equal(S.loadError, null); assert.equal(S.pending, null); assert.equal(S.groups.length, 1);
  assert.equal(S.groups[0].l.photos_rest, 10);                                 // its further photos are fetched like the others
  assert.equal(calls.filter(c => c.startsWith('api/listings')).length, 1);
  S.draft.paris.hubs['La Défense'] = 1; rescore();                          // the hubs are in the listings already: nothing asked
  assert.equal(calls.filter(c => c.startsWith('api/listings')).length, 1); assert.equal(S.hubsPending, false);
  assert.ok(S.groups[0].result.subs.paris.best);
});

test('minutes to the hubs: asked only by a formula that weighs another hub than Châtelet, before it scores', async () => {
  const hubs = { 'bienici:b1': HUBS(30), 'inli:i1': HUBS(50), 'pap:p1': HUBS(20) };
  // 1. every formula is Châtelet-only: never fetched, the computed journey scores
  let srv = server({ first: FIRST(), rest: REST(), hubs });
  await loadAll(); await whenWhole();
  assert.ok(!srv.calls.some(c => c.includes('part=hubs')));
  assert.equal(S.byKey.get('bienici:b1').result.subs.paris.best.minutes, 40);
  // 2. a slider of the panel gives weight to La Défense: fetched once, everything scored again, the page told
  const events = []; on('more', ev => events.push(ev));
  S.draft.paris.hubs['La Défense'] = 2; rescore();
  assert.equal(S.hubsPending, true);
  rescore(); rescore();                                                           // (a burst of slider moves: one request)
  await new Promise(done => setTimeout(done, 20));
  assert.equal(S.hubsPending, false); assert.deepEqual(events, [{ hubs: true }]);
  assert.equal(srv.calls.filter(c => c.includes('part=hubs')).length, 1);
  const best = S.byKey.get('bienici:b1').result.subs.paris.best;
  assert.equal(best.mode, 'walk'); assert.equal(Math.round(best.minutes), 32);    // pessimistic end of 30 (lo 28, hi 32), both hubs alike
  assert.equal(Math.round(S.byKey.get('pap:p1').result.subs.paris.best.minutes), 22);      // a listing of the second part too
  // 3. my stored formula weighs another hub: fetched with the first load, before the first score
  const f = clone(DEFAULTS); f.paris.hubs = { ...f.paris.hubs, 'Châtelet-les-Halles': 0, 'Gare du Nord': 1 };
  srv = server({ first: FIRST(), hubs, formulas: { m_alice: { settings: clone(DEFAULTS), state: 'settled' }, m_bruno: { settings: f, state: 'settled' } } });
  await loadAll();
  assert.equal(srv.calls.filter(c => c.includes('part=hubs')).length, 1); assert.equal(S.hubsPending, false);
  assert.equal(Math.round(S.byKey.get('inli:i1').result.subs.paris.best.minutes), 52);
  // ... and again with every reload of the data, before the swap
  srv.calls.length = 0;
  await refreshData();
  assert.equal(srv.calls.filter(c => c.includes('part=hubs')).length, 1);
  assert.equal(Math.round(S.byKey.get('inli:i1').result.subs.paris.best.minutes), 52);
});

test('the living room is scored and compared from the list: its area travels in it, the reason of the former 4 m sofa is not read', () => {
  const [slim] = inflate({ shape: SHAPE, listings: [lean('inli', 'i1', { layout: { living_m2: 29, living_fits_sofa: true, wc_separate: true }, paris: clone(DOOR) })] }).listings;      // as the lean list sends it
  const full = { ...slim, layout: { ...slim.layout, living_reason: 'mur de 4,6 m sans ouverture' } };
  const r = score(slim, DEFAULTS), liv = r.subs.layout.checks.find(c => c.key === 'living');
  assert.equal(liv.note, 'séjour de 29 m²'); assert.equal(liv.state, 'partial'); assert.equal(r.subs.layout.checks.some(c => c.key === 'sofa'), false);
  assert.equal(layoutChecks(full, DEFAULTS).find(c => c.key === 'living').note, 'séjour de 29 m²');
  const env = { settings: DEFAULTS, now: new Date('2026-11-17T10:00:00Z') };
  const rows = fl => buildTable(fl, env).flatMap(g => g.rows);
  const flat = (l, whole) => ({ code: 'c1', l, r, o: null, full: whole, failed: false, g: { l, members: [l], result: r, status: 'active' }, base: { l: slim, members: [slim], result: r, status: 'active' } });
  const other = flat({ ...slim, layout: { living_fits_sofa: false, living_reason: 'salon de 9 m²' } }, false);
  const t = rows([flat(slim, false), other]);
  assert.equal(t.some(x => x.id === 'lay_sofa'), false);
  const cells = t.find(x => x.id === 'lay_living').cells; assert.equal(cells[0].t, '29 m²'); assert.equal(cells[0].v, 29); assert.equal(cells[1].unknown, true);
});
