// Réglages page and first-run wizard (lot G): the pure helpers, the sections table, the server calls, and a check
// that no text is ever inserted as HTML.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parseNum, matchPath, preview, plainMessage, statusMessage, SECTIONS, registerSection, makeApi, makeCtx,
  CRITERION_TEXT, AUTOPILOT_TEXT } from '../static/js/settingsview.js';
import { shouldOpen, putOff, isPutOff, summary, STEPS } from '../static/js/setupview.js';

test('numbers typed in French', () => {
  assert.deepEqual(parseNum(' 1 800 '), { value: 1800 });
  assert.deepEqual(parseNum('65,5'), { value: 65.5 });
  assert.deepEqual(parseNum(''), { value: null });
  assert.equal(parseNum('', { required: true }).error, 'Valeur obligatoire.');
  assert.equal(parseNum('abc').error, 'Un nombre est attendu.');
  assert.equal(parseNum('2,5', { int: true }).error, 'Un nombre entier est attendu.');
  assert.equal(parseNum('0', { min: 1 }).error, 'Au moins 1.');
  assert.equal(parseNum('400', { max: 300 }).error, 'Au plus 300.');
  assert.deepEqual(parseNum('-10'), { value: -10 });
});

test('an error goes to the deepest field that holds its path', () => {
  const paths = ['search.zone', 'search.zone.minutes', 'budget.rent_max', 'members'];
  assert.equal(matchPath(paths, 'search.zone.minutes'), 'search.zone.minutes');
  assert.equal(matchPath(paths, 'search.zone.destination'), 'search.zone');
  assert.equal(matchPath(paths, 'search.zone'), 'search.zone');
  assert.equal(matchPath(paths, 'members.0'), 'members');
  assert.equal(matchPath(paths, 'budget.rent'), null);                 // a dot boundary, not a text prefix
  assert.equal(matchPath(paths, ''), null);
});

test('plain words for the server messages', () => {
  assert.equal(plainMessage('doit être supérieur ou égal à 1'), 'Doit être supérieur ou égal à 1.');
  assert.equal(plainMessage('valeur invalide'), "Cette valeur n'est pas acceptée.");
  assert.equal(plainMessage('doit être de type entier ou vide'), 'Un nombre entier est attendu.');
  assert.match(statusMessage(403), /propriétaire/);
  assert.match(statusMessage(0), /injoignable/);
  assert.equal(statusMessage(409, { detail: 'zone_anchor', message: 'Changez la zone.' }), 'Changez la zone.');
});

test('threshold preview: budget plus each usage margin, none for display', () => {
  const p = preview({ budget: { rent_max: 1500, surface_min: 60, rooms_min: null }, margins: { collect: { rent_max: 100, surface_min: -5, max_minutes: 10 }, enrich: { rent_max: 50 } } });
  assert.deepEqual(p.collect, { rent_max: 1600, surface_min: 55, rooms_min: null, max_minutes_extra: 10 });
  assert.deepEqual(p.enrich, { rent_max: 1550, surface_min: 60, rooms_min: null });
  assert.deepEqual(p.display, { rent_max: 1500, surface_min: 60, rooms_min: null });
});

test('sections: a table another lot extends', () => {
  const ids = SECTIONS.map(s => s.id);
  assert.deepEqual(ids, ['foyer', 'recherche', 'destinations', 'criteres', 'poids', 'sources', 'parcours', 'etat']);
  for (const s of SECTIONS) assert.equal(typeof s.render, 'function');
  registerSection({ id: 'essai', title: 'Essai', render() {} }, { before: 'etat' });
  assert.deepEqual(SECTIONS.map(s => s.id).slice(-2), ['essai', 'etat']);
  registerSection({ id: 'essai', title: 'Essai 2', render() {} });     // the same id replaces it, at the end
  assert.equal(SECTIONS.at(-1).title, 'Essai 2');
  SECTIONS.pop();
  assert.throws(() => registerSection({ id: 'x' }));
  for (const id of ['parking', 'energy_cost', 'rent_cap', 'employer_reserved']) assert.ok(CRITERION_TEXT[id]);
  for (const id of ['office', 'pets']) assert.equal(CRITERION_TEXT[id], undefined, id);      // tastes of the first household, removed (lot K)
  assert.match(AUTOPILOT_TEXT, /^Je déclare disposer de l'autorisation de ce site/);
});

function fakeServer() {
  const calls = [];
  let rev = 4, settings = { name: 'Foyer', setup: { done: false }, budget: { rent_max: 1000 } };
  const fetchImpl = async (path, init) => {
    calls.push({ path, method: init.method, ifMatch: init.headers['If-Match'], body: init.body && JSON.parse(init.body) });
    const json = (status, data) => ({ status, ok: status < 300, json: async () => data });
    if (path === 'api/household/settings' && init.method === 'GET') return json(200, { settings, revision: rev });
    if (path === 'api/household/settings' && init.method === 'PUT') {
      if (init.headers['If-Match'] !== `"${rev}"`) return json(409, { detail: 'stale', revision: rev });
      settings = JSON.parse(init.body); rev += 1;
      return json(200, { settings, revision: rev, jobs: [] });
    }
    if (path === 'api/household') return json(200, { setup: { done: settings.setup.done }, members: [], destinations: [] });
    return json(404, { detail: 'not found' });
  };
  return { calls, fetchImpl, bump: () => { rev += 1; settings = { ...settings, name: 'Autre nom' }; } };
}

test('a stale revision: read again, the same change applied on top, sent once more', async () => {
  const srv = fakeServer();
  const ctx = await makeCtx({ api: makeApi(srv.fetchImpl) });
  assert.equal(await ctx.loadSettings(), true);
  srv.bump();                                                           // someone else wrote meanwhile
  const r = await ctx.saveSettings(s => { s.budget.rent_max = 1200; return []; });
  assert.equal(r.ok, true);
  const puts = srv.calls.filter(c => c.method === 'PUT');
  assert.deepEqual(puts.map(c => c.ifMatch), ['"4"', '"5"']);
  assert.equal(puts[1].body.name, 'Autre nom');                         // the other write is kept
  assert.equal(ctx.settings.budget.rent_max, 1200);
  assert.equal(ctx.revision, 6);
  const bad = await ctx.saveSettings(() => [{ path: 'name', message: 'x' }]);
  assert.equal(bad.ok, false);
  assert.equal(srv.calls.filter(c => c.method === 'PUT').length, 2);  // a client-side error sends nothing
});

test('the server unreachable is an answer, not an exception', async () => {
  const api = makeApi(async () => { throw new TypeError('network'); });
  assert.deepEqual(await api('GET', 'api/household/settings'), { status: 0, ok: false, data: null });
});

test('wizard: opened only when needed, can be put off', () => {
  const mem = new Map();
  const store = { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  const owner = { capabilities: { settings: true } }, member = { capabilities: { settings: false } };
  assert.equal(shouldOpen({ setup: { done: false } }, owner, store), true);
  assert.equal(shouldOpen({ setup: { done: true } }, owner, store), false);
  assert.equal(shouldOpen({ setup: { done: false } }, member, store), false);
  assert.equal(shouldOpen(null, owner, store), false);
  putOff(store);
  assert.equal(isPutOff(store), true);
  assert.equal(shouldOpen({ setup: { done: false } }, owner, store), false);
  const broken = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };
  assert.equal(isPutOff(broken), false);
  putOff(broken);                                                       // never throws
  assert.equal(STEPS.length, 5);
});

test('wizard summary', () => {
  const s = { name: 'Notre foyer', search: { zone: { kind: 'isochrone', destination: 'd_aaaaaaaa', minutes: 40 }, furnished: true, shared: false },
    budget: { rent_max: 1500, surface_min: 50, rooms_min: 2 }, criteria: { enabled: ['energy_cost'] } };
  const rows = Object.fromEntries(summary(s, [{ id: 'd_aaaaaaaa', label: 'Travail', mode: 'transit' }]));
  assert.equal(rows.Zone, '40 min autour de « Travail »');
  assert.equal(rows.Budget, '1500 € / mois au plus, 50 m² au moins, 2 pièces au moins · meublés acceptés');
  assert.equal(rows.Destinations, 'Travail (transports en commun)');
  s.search.zone = null;
  assert.match(Object.fromEntries(summary(s, [])).Zone, /Pas encore définie/);
});

test('no text inserted as HTML in the lot G modules', () => {
  for (const f of ['settingsview.js', 'setupview.js']) {
    const src = readFileSync(new URL(`../static/js/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/, f);
  }
});
