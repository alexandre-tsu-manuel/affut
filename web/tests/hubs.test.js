// Hubs of the region preset (older station model, docs/ARCHITECTURE.md §6.2): names and weights come from GET
// api/household `region.hubs` only (journey.js regionHubs). With them: the formula defaults, the door hub and the panel's
// weight inputs. Without them: neutral, no hub name anywhere, no exception.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { setHousehold } = await import('../static/js/household.js');
const { DEFAULTS, defaultsFor, effective, mergeSettings, score, subScores, hardCuts, clone } = await import('../static/js/scoring.js');
const { regionHubs, doorHub, hubShort, hubWeightInputs, usesHubModel, doorOf } = await import('../static/js/journey.js');
const { transitMinutes, named } = await import('../static/js/filters.js');
const { destName, buildTable } = await import('../static/js/compare.js');
const Q = await import('../static/js/questions.js');
const { IDF_HUBS, IDF_REGION } = await import('./scoring_corpus.mjs');

const IDF_NAMES = /Châtelet|Chatelet|Défense|Defense|Étoile|Etoile|Saint-Lazare|Gare du Nord|Île-de-France|Ile-de-France|\bParis\b/;
const opt = m => ({ min: { mid: m, lo: m, hi: m }, line: 'Ligne L', station: 'Exemple-Gare' });
const hubData = m => ({ walk: { offpeak: opt(m), peak: opt(m) }, bike: { offpeak: null, peak: null } });
const DOOR = { offpeak: { min: 40, via: '10 min à pied, Ligne L Exemple-Gare' }, peak: { min: 44 } };
const listing = (paris, over = {}) => ({ key: 'k', rent: 1200, rent_basis: 'cc', surface: 60, rooms: 3, paris, drive: { mid: 20, lo: 20, hi: 20 }, area: {}, capped: {}, ...over });
const DEST = { id: 'paris', label: '', mode: 'transit', role: 'score', position: 0, members: [] };      // the seed's transit destination, no label
const HUBS_ONLY = () => ({ complete: true, stations: [], hubs: Object.fromEntries(IDF_HUBS.map(x => [x.name, hubData(30)])) });

test('region with hubs: the defaults, the door hub and the panel inputs come from region.hubs', () => {
  setHousehold({ region: IDF_REGION });
  const hh = { region: IDF_REGION, destinations: [DEST] };
  const d = defaultsFor(hh);
  assert.deepEqual(Object.entries(d.paris.hubs), IDF_HUBS.map(x => [x.name, x.weight]));                // the preset's order and weights
  assert.equal(doorHub(), 'Châtelet-les-Halles'); assert.equal(effective({}, hh)._doorHub, 'Châtelet-les-Halles');
  assert.equal(hubShort('Auber/Saint-Lazare'), 'Saint-Lazare'); assert.equal(hubShort('Inconnu'), 'Inconnu');
  assert.deepEqual(hubWeightInputs().map(x => x.label), ['Poids de La Défense', "Poids d'Étoile", 'Poids de Saint-Lazare', 'Poids de Châtelet', 'Poids de Gare du Nord']);
  assert.deepEqual(hubWeightInputs().map(x => x.hub), IDF_HUBS.map(x => x.name));
  // without `short`: the name; a weight that is not a positive number: 0; a nameless or repeated hub: left out
  const raw = regionHubs({ hubs: [{ name: 'Gare A', weight: 2 }, { name: 'Gare B', weight: -1, short: '' }, { weight: 3 }, { name: 'Gare A', weight: 9 }, null] });
  assert.deepEqual(raw, [{ name: 'Gare A', weight: 2, short: 'Gare A' }, { name: 'Gare B', weight: 0, short: 'Gare B' }]);
  assert.equal(doorHub(raw), 'Gare A'); assert.equal(doorHub(regionHubs({ hubs: [{ name: 'X', weight: 0 }] })), null);
  // a stored weight of a hub the region knows is applied; a hub it does not know is dropped
  const s = effective({ paris: { hubs: { 'Gare du Nord': 2, 'Châtelet-les-Halles': 0, 'Hub disparu': 4 } } }, hh);
  assert.equal(s.paris.hubs['Gare du Nord'], 2); assert.equal(s.paris.hubs['Châtelet-les-Halles'], 0); assert.ok(!('Hub disparu' in s.paris.hubs));
  // the computed journey stands for the door hub alone; another hub weighed: the station model
  assert.equal(usesHubModel(effective({}, hh)), false); assert.equal(usesHubModel(s), true);
  const l = listing({ ...HUBS_ONLY(), door: DOOR });
  assert.equal(doorOf(l, effective({}, hh)).min, 40); assert.equal(doorOf(l, s), null);
  assert.match(subScores(l, effective({}, hh)).paris.raw, /^Châtelet en 40 min porte à porte/);
  assert.match(subScores(l, s).paris.raw, /^Gare du Nord en 30 min à pied/);
  assert.equal(transitMinutes(listing(HUBS_ONLY())), 30);                                          // no journey: the door hub's minutes
  assert.equal(destName(effective({}, hh)), 'Châtelet');             // the one hub weighed, short
  // the panel builds its hub inputs from the region (no hub name of its own)
  const panel = readFileSync(new URL('../static/js/panel.js', import.meta.url), 'utf8');
  assert.match(panel, /hubWeightInputs\(\)/); assert.ok(!IDF_NAMES.test(panel));
});

for (const [what, hh] of [['no household', null], ['no region', { region: null, destinations: [DEST] }], ['a region without hubs', { region: { id: 'x', hubs: [] }, destinations: [DEST] }], ['hubs: null', { region: { hubs: null }, destinations: [DEST] }]]) {
  test(`neutral with ${what}: no hub, no hub input, no region name, no exception`, () => {
    setHousehold(hh);
    assert.deepEqual(regionHubs(), []); assert.equal(doorHub(), null); assert.deepEqual(hubWeightInputs(), []);
    assert.deepEqual(DEFAULTS.paris.hubs, {}); assert.deepEqual(defaultsFor(hh).paris.hubs, {});
    assert.ok(!IDF_NAMES.test(JSON.stringify(DEFAULTS))); assert.ok(!IDF_NAMES.test(JSON.stringify(defaultsFor(hh || {}))));
    const s = effective({}, hh), withDoor = listing({ complete: true, stations: [], hubs: {}, door: DOOR });
    // the journey scores
    const r = score(withDoor, s);
    assert.equal(r.subs.paris.best.minutes, 40); assert.match(r.subs.paris.raw, /^(Destination|Gare) en 40 min porte à porte/);
    assert.equal(transitMinutes(withDoor, s), 40);
    // no journey: unknown, never "no station in reach" and never cut, even with minutes to hubs in the listing
    const bare = listing(HUBS_ONLY()), cut = clone(s); cut.cuts.paris = { on: true, max: 20 };
    const p = subScores(bare, s).paris;
    assert.equal(p.unknown, true); assert.equal(p.sub, s.paris.unknown); assert.equal(hardCuts(bare, cut).cuts.length, 0);
    assert.equal(transitMinutes(bare, s), null);
    // a stored formula of an installation that had hubs loads without them
    assert.deepEqual(effective({ paris: { hubs: { 'Châtelet-les-Halles': 1, 'La Défense': 0 } } }, hh).paris.hubs, {});
    assert.deepEqual(mergeSettings({ paris: { hubs: { 'Châtelet-les-Halles': 1 } } }).paris.hubs, {});
    // words: no region name
    assert.equal(named('Temps vers {transports}', {}), 'Temps en transports'); assert.equal(named('{transports}', {}), 'Transports');
    assert.equal(destName(mergeSettings({})), 'la destination');
    for (const l of [withDoor, bare, listing(null), listing({ complete: false, hubs: {}, stations: [] })]) {
      const rr = score(l, s);
      assert.ok(Number.isFinite(rr.score)); assert.ok(!IDF_NAMES.test(JSON.stringify(rr.lines.map(x => x.raw))));
    }
    // comparison table and the Questions page: built without exception, the transit question still has a difference
    const env = { settings: s, now: new Date('2026-11-17T10:00:00Z') }, rs = [withDoor, bare].map(l => score(l, s));
    const flats = [withDoor, bare].map((l, i) => ({ code: `c${i}`, l, r: rs[i], o: null, full: true, failed: false, g: { l, members: [l], result: rs[i], status: 'active' }, base: { l, members: [l], result: rs[i], status: 'active' } }));
    assert.ok(buildTable(flats, env).length > 0);
    assert.ok(Q.situation(Q.itemOf('c_paris'), mergeSettings({})).delta > 0);
    assert.ok(Q.hiddenQuestions([], null).has('paris_walk'));                                    // the bike is never scored without hubs
  });
}

test('the page carries no hub or line name of a region of its own', () => {
  const dir = new URL('../static/js/', import.meta.url);
  for (const f of readdirSync(dir).filter(n => n.endsWith('.js'))) {
    const src = readFileSync(new URL(f, dir), 'utf8');
    assert.ok(!/Châtelet|Défense|Charles de Gaulle|Saint-Lazare|Gare du Nord|Île-de-France|DOOR_HUB|HUB_SHORT|MAIN_HUB/.test(src), f);
  }
});
