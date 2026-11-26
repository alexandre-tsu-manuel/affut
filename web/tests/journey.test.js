// Door-to-door journeys (static/js/journey.js) and their use by the seed's transit criterion `paris` (static/js/scoring.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { doorOf, viaParts, linesOfVia, doorHeadline, decodePath, journeyFeatures, shownJourney, journeyRows, doorOption, waitInfo } from '../static/js/journey.js';
import { DEFAULTS as NEUTRAL, defaultsFor, parisOptions, subScores, mergeSettings } from '../static/js/scoring.js';
import { transitMinutes } from '../static/js/filters.js';
import { setHousehold } from '../static/js/household.js';
import { IDF_REGION } from './scoring_corpus.mjs';

// An installation whose region preset has the idf hubs: its door hub is Châtelet-les-Halles (weight 1).
setHousehold({ region: IDF_REGION });
const DEFAULTS = defaultsFor({ region: IDF_REGION });

const P = (min, over = {}) => ({ min, via: '6 min à pied, RER A Exemple-Gare', ...over });
const L = (door, extra = {}) => ({ paris: { complete: true, hubs: {}, stations: [], door, ...extra } });
const S = (over = {}) => ({ ...DEFAULTS, paris: { ...DEFAULTS.paris, ...over } });

test('defaults: on foot by default, the bus penalty counts, the bike factor is kept', () => {
  assert.equal(DEFAULTS.paris.access, 'walk'); assert.equal(DEFAULTS.paris.bus_penalty, true); assert.equal(typeof DEFAULTS.paris.bike_factor, 'number');
});
test('doorOf: the period of the settings, the off-peak text when the peak has none, null when another destination weighs', () => {
  const l = L({ offpeak: P(34), peak: P(36, { via: undefined }) });
  assert.deepEqual(doorOf(l, S()), { min: 34, scored: 34, avg: 34, plan: 34, wait: 'average', bus: 0, bike: null, via: '6 min à pied, RER A Exemple-Gare' });      // absent keys filled
  assert.equal(doorOf(l, S({ period: 'peak' })).min, 36); assert.equal(doorOf(l, S({ period: 'peak' })).via, '6 min à pied, RER A Exemple-Gare');
  assert.equal(doorOf(l, S({ period: 'average' })).min, 35);
  assert.equal(doorOf(l, S({ hubs: { 'Châtelet-les-Halles': 1, 'La Défense': 1 } })), null);
  assert.equal(doorOf(l, S({ hubs: { 'Châtelet-les-Halles': 0, 'La Défense': 1 } })), null);
  assert.equal(doorOf(L(null), S()), null); assert.equal(doorOf({ paris: null }, S()), null);
  assert.equal(doorOf(L({ offpeak: null, peak: P(40) }), S()), null);
  assert.equal(doorOf(L({ offpeak: null, peak: P(40) }), S({ period: 'average' })).min, 40);
});
test('setting paris.wait: the average-wait time by default, the planned one on request; the bus penalty follows', () => {
  assert.equal(DEFAULTS.paris.wait, 'average');
  const l = L({ offpeak: P(42, { plan: 35, scored: 45, bus: 1, bike: 30 }), peak: P(38, { plan: 36 }) });
  const a = doorOf(l, S()), p = doorOf(l, S({ wait: 'planned' }));
  assert.deepEqual([a.min, a.scored, a.bike, a.avg, a.plan, a.wait], [42, 45, 30, 42, 35, 'average']);
  assert.deepEqual([p.min, p.scored, p.bike, p.avg, p.plan, p.wait], [35, 38, 30, 42, 35, 'planned']);      // the bike time of the list is the average one
  assert.equal(doorOf(l, S({ wait: 'planned', period: 'average' })).min, 35.5);
  const s = S({ full: 20, zero: 60 });
  assert.deepEqual(parisOptions(l, s).map(o => [o.minutes, o.label]), [[42, '42 min porte à porte avec bus']]);
  assert.deepEqual(parisOptions(l, S({ full: 20, zero: 60, wait: 'planned' })).map(o => [o.minutes, o.sub]), [[35, 1 - 18 / 40]]);
  assert.equal(transitMinutes(l, S()), 42); assert.equal(transitMinutes(l, S({ wait: 'planned' })), 35);
  assert.equal(doorHeadline(l, S({ wait: 'planned' })).minutes, 35);
});
test('waits in words: the first boarding and the changes', () => {
  const j = { wait_first_min: 11, margin_min: 1, wait_transfer_min: 3.4, legs: [{ kind: 'walk' }, { kind: 'ride', mode: 'bus', line: 'bus 6304', headway_min: 20, wait_avg_min: 10 }, { kind: 'walk', transfer: true },
    { kind: 'ride', mode: 'rer', line: 'RER A', headway_min: 6.7, wait_avg_min: 3.6 }] };
  assert.deepEqual(waitInfo(j), { first: { line: 'bus 6304', unit: 'un bus', headway: 20, wait: 10, shared: false }, transfer: { wait: 3.4, lines: [{ line: 'RER A', unit: 'un train', headway: 6.7 }] } });
  assert.equal(waitInfo({ ...j, wait_first_min: 5.2 }).first.shared, true);          // other lines or stops shorten the wait
  assert.equal(waitInfo({ wait_first_min: 6, margin_min: 1, legs: [{ kind: 'ride', mode: 'metro', line: 'Métro 14', headway_min: null, wait_avg_min: null }] }).transfer, null);
  assert.equal(waitInfo({ legs: [] }), null); assert.equal(waitInfo(null), null);
});
test('via text: walk, bus, rail lines with their station', () => {
  assert.deepEqual(viaParts('8 min à pied, bus 12, RER A Exemple-Gare - Autre-Gare, Métro 14'), [{ text: '8 min à pied' }, { text: 'bus 12', bus: '12' }, { line: 'RER A', text: 'Exemple-Gare - Autre-Gare' }, { line: 'Métro 14', text: '' }]);
  assert.deepEqual(linesOfVia('2 min à pied, T2 Exemple-Pont, RER A, Transilien J, Métro 3bis, TER'), ['T2', 'RER A', 'Transilien J', 'Métro 3bis', 'TER']);
  assert.deepEqual(viaParts(''), []); assert.deepEqual(viaParts(null), []);
});
test('scoring: the walk + bus + transit time is the note; the bus penalty lowers it; the bike time is never scored', () => {
  const s = S({ full: 20, zero: 60 });
  const plain = parisOptions(L({ offpeak: P(40, { bike: 28 }), peak: null }), s);
  assert.deepEqual(plain.map(o => [o.mode, o.minutes, o.sub, o.label]), [['walk', 40, 0.5, '40 min porte à porte']]);
  const bus = parisOptions(L({ offpeak: P(40, { scored: 46, bus: 1 }), peak: null }), s);
  assert.equal(bus[0].minutes, 40); assert.ok(Math.abs(bus[0].sub - 0.35) < 1e-9); assert.equal(bus[0].label, '40 min porte à porte avec bus');
  assert.equal(parisOptions(L({ offpeak: P(40, { scored: 46, bus: 1 }), peak: null }), S({ full: 20, zero: 60, bus_penalty: false }))[0].sub, 0.5);
  // whatever the bike time, the bike factor or an old 'walk_bike' formula: one option, the same note, the same score
  const ref = subScores({ ...L({ offpeak: P(40), peak: null }), drive: null }, s).paris.sub;
  for (const bike of [5, 28, 39, 90]) for (const over of [{}, { access: 'walk_bike' }, { bike_factor: 1 }, { access: 'walk_bike', bike_factor: 1 }]) {
    const st = S({ full: 20, zero: 60, ...over }), l = L({ offpeak: P(40, { bike }), peak: null });
    assert.deepEqual(parisOptions(l, st).map(o => [o.mode, o.minutes]), [['walk', 40]]);
    assert.equal(subScores({ ...l, drive: null }, st).paris.sub, ref);
    assert.equal(transitMinutes(l, st), 40);                                    // the filter and the sort too
  }
  assert.equal(mergeSettings({ paris: { access: 'walk_bike', wait: 'planned' } }).paris.access, 'walk');      // a stored formula is reset on load
  assert.equal(mergeSettings({ paris: { access: 'walk_bike', wait: 'planned' } }).paris.wait, 'planned');
  assert.equal(plain[0].option.line, 'RER A'); assert.deepEqual(plain[0].option.legs, [{ line: 'RER A', mode: 'rail' }]);
  assert.equal(doorHeadline(L({ offpeak: P(40, { bike: 28 }), peak: null }), s).bike, 28);      // ... but still shown
  const r = subScores({ ...L({ offpeak: P(40, { bike: 28 }), peak: null }), drive: null }, s).paris;
  assert.equal(r.best.mode, 'walk'); assert.equal(r.best.minutes, 40); assert.match(r.raw, /Châtelet en 40 min porte à porte/);
  // outside the station dataset but with a computed journey: known, not "inconnu"
  const out = subScores({ paris: { complete: false, hubs: {}, stations: [], door: { offpeak: P(50), peak: null } }, drive: null }, s).paris;
  assert.equal(out.unknown, undefined); assert.equal(out.best.minutes, 50);
});
test('scoring: without a computed journey, the older station model is used unchanged', () => {
  const opt = m => ({ min: { lo: m, mid: m, hi: m }, line: 'RER A', station: 'Exemple-Gare' });
  const l = { paris: { complete: true, stations: [], hubs: { 'Châtelet-les-Halles': { walk: { offpeak: opt(40), peak: opt(40) }, bike: { offpeak: opt(28), peak: opt(28) } } } }, drive: null };
  assert.deepEqual(parisOptions(l, S()).map(o => [o.mode, o.minutes]), [['walk', 40], ['bike', 28]]);
  assert.equal(transitMinutes(l, S()), 28);
});
test('filter and sort value: the walk-based headline when there is one', () => {
  assert.equal(transitMinutes(L({ offpeak: P(34, { bike: 20 }), peak: P(38) }), S()), 34);
  assert.equal(transitMinutes(L({ offpeak: P(34), peak: P(38) }), S({ period: 'peak' })), 38);
  assert.equal(transitMinutes({ paris: { complete: false, hubs: {}, stations: [], door: { offpeak: P(50), peak: null } } }, S()), 50);
  assert.equal(transitMinutes({ paris: null }, S()), null);
});
test('headline of a card: the bike only when it is faster, the approximate position carried', () => {
  assert.deepEqual(doorHeadline(L({ approx: true, offpeak: P(34, { bike: 27.2, bus: 1, via: '6 min à pied, bus 12, RER A' }), peak: null }), S()),
    { minutes: 34, approx: true, bus: 1, bike: 27.2, parts: [{ text: '6 min à pied' }, { text: 'bus 12', bus: '12' }, { line: 'RER A', text: '' }] });
  assert.equal(doorHeadline(L({ offpeak: P(34, { bike: 34.3 }), peak: null }), S()).bike, null);
  assert.equal(doorHeadline(L({ offpeak: P(34, { bike: 40 }), peak: null }), S()).approx, false);
  assert.equal(doorHeadline(L(null), S()), null);
});
test('paths and map features', () => {
  assert.deepEqual(decodePath('_p~iF~ps|U_ulLnnqC_mqNvxq`@'), [[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]]);
  assert.deepEqual(decodePath(''), []); assert.deepEqual(decodePath(undefined), []);
  const j = { legs: [{ kind: 'walk', path: '_p~iF~ps|U_ulLnnqC' }, { kind: 'ride', mode: 'bus', short: '12', color: '#82c8e6', from: 'A', to: 'B', path: '_p~iF~ps|U_ulLnnqC_mqNvxq`@' },
    { kind: 'walk', transfer: true, path: '_p~iF~ps|U' }, { kind: 'ride', mode: 'rer', line: 'RER A', short: 'A', color: 'red;}', from: 'B', to: 'C', path: '_p~iF~ps|U_ulLnnqC' }] };
  const fs = journeyFeatures(j);
  assert.deepEqual(fs.map(f => f.properties.kind), ['walk', 'bus', 'stop', 'stop', 'rail', 'stop', 'stop']);
  assert.equal(fs[1].properties.color, '#82c8e6'); assert.equal(fs[4].properties.color, '#888888');          // not a colour: grey
  assert.deepEqual(journeyFeatures(null), []);
});
test('detail rows and the journey drawn', () => {
  const J = (minutes, bus_legs = 0) => ({ minutes, bus_legs, legs: [] });
  const journeys = { headline: { offpeak: { mode: 'walk_only' }, peak: { mode: 'walk_no_bus' } },
    walk_only: { offpeak: J(40, 1), peak: J(41, 1) }, walk_no_bus: { offpeak: J(47), peak: J(43) }, bike: { offpeak: J(30), peak: null } };
  assert.deepEqual(journeyRows(journeys, 'offpeak').map(r => [r.mode, r.label, r.headline]), [['walk_only', 'À pied, bus possibles', true], ['walk_no_bus', 'À pied, sans bus', false], ['bike', 'À vélo jusqu\'à la gare', false]]);
  assert.deepEqual(journeyRows(journeys, 'peak').map(r => [r.mode, r.headline]), [['walk_only', false], ['walk_no_bus', true]]);
  const same = { headline: { offpeak: { mode: 'walk_no_bus' } }, walk_only: { offpeak: J(30) }, walk_no_bus: { offpeak: J(30) }, bike: { offpeak: null } };
  assert.deepEqual(journeyRows(same, 'offpeak').map(r => [r.mode, r.label, r.headline]), [['walk_only', 'À pied', true]]);      // one row when no bus is involved
  assert.equal(shownJourney(journeys, 'offpeak').minutes, 40); assert.equal(shownJourney(journeys, 'peak').minutes, 43);
  assert.equal(shownJourney(journeys, 'average', 'bike').minutes, 30); assert.equal(shownJourney(null, 'peak'), null);
  assert.deepEqual(journeyRows(null, 'peak'), []);
  assert.equal(doorOption(P(34, { bike: 20 }), 'bike').min.mid, 20);
  const o = doorOption({ min: 40, bike: null, via: '8 min à pied, bus 12, RER A Exemple-Gare, Métro 14' }, 'walk');
  assert.deepEqual([o.line, o.station, o.access, o.transfer, o.access_mode], ['RER A', 'Exemple-Gare', 8, { line: 'Métro 14', via: null }, 'walk']);
  assert.equal(doorOption({ min: 22, via: '1 min à pied, RER A Exemple-Gare' }, 'walk').transfer, null);
});
