// Rail lines of the map (static/js/raillines.js): legend order, drawn lines, station points, colours taken from the data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { lineList, byMode, lineIds, namesOfOptions, visibleIds, stationPoints, stationBadges, shortOf, lineFilter, widthExpr, opacityExpr, offsetExpr, EMPHASIS, setEmphasis, modeOf } from '../static/js/raillines.js';

const F = (id, name, mode, color = '#112233', text = '#ffffff') => ({ type: 'Feature', properties: { id, name, short: shortOf(name), mode, color, text }, geometry: { type: 'MultiLineString', coordinates: [] } });
const GJ = { type: 'FeatureCollection', features: [F('a', 'RER A', 'rer', '#eb2132'), F('j', 'Transilien J', 'transilien', '#cec73d', '#000000'), F('t2', 'T2', 'tram', '#a0006e'), F('m1', 'Métro 1', 'metro', '#ffbe00', '#000000'),
  F('bad', 'Métro 99', 'metro', 'red;x', 'url(x)'), { type: 'Feature', properties: { id: 'bus', name: 'Bus 12', mode: 'bus' } }] };
const L = lineList(GJ);

test('short names', () => {
  assert.deepEqual(['RER A', 'Transilien J', 'Métro 3bis', 'T2', 'T3a', 'TER Normandie'].map(shortOf), ['A', 'J', '3bis', 'T2', 'T3a', 'TE']);
});
test('line list: known modes only, colours from the data, anything that is not #rrggbb replaced', () => {
  assert.deepEqual(L.map(l => l.id), ['a', 'j', 't2', 'm1', 'bad']);
  assert.equal(L[0].color, '#eb2132'); assert.equal(L[1].text, '#000000');
  assert.deepEqual([L[4].color, L[4].text], ['#888888', '#ffffff']);
  assert.deepEqual(byMode(L).map(g => [g.label, g.lines.length]), [['RER', 1], ['Transilien', 1], ['Tramway', 1], ['Métro', 2]]);
});
test('lines of a flat: from its options (station line, and the rail legs of a journey, never the bus)', () => {
  const names = namesOfOptions([{ option: { line: 'RER A' } }, { option: { line: 'T2', legs: [{ mode: 'bus', line: '12' }, { mode: 'rail', line: 'Transilien J' }] } }, { option: null }, null]);
  assert.deepEqual(names, ['RER A', 'T2', 'Transilien J']);
  assert.deepEqual(lineIds([...names, 'TER Normandie'], L), ['a', 't2', 'j']);
  assert.deepEqual(EMPHASIS, []);                                        // empty until the household's region is read
  setEmphasis(['RER A', 'Transilien J', 'RER A', '', null]); assert.deepEqual(EMPHASIS, ['RER A', 'Transilien J']);
  assert.deepEqual(lineIds(EMPHASIS, L), ['a', 'j']);
});
test('drawn lines: hidden ones are left out unless highlighted', () => {
  assert.deepEqual(visibleIds(L, new Set(['m1', 'bad'])), ['a', 'j', 't2']);
  assert.deepEqual(visibleIds(L, new Set(['m1', 'bad', 'a']), ['m1']), ['j', 't2', 'm1']);
  assert.deepEqual(visibleIds(L, new Set(L.map(l => l.id))), []);
});
test('station points: only stations of a drawn line or used by a flat; the main line gives letter and colour', () => {
  const st = [{ id: 's1', name: 'Exemple-Gare', lon: 2.18, lat: 48.92, lines: ['Transilien J', 'RER A'] }, { id: 's2', name: 'Autre-Gare', lon: 2.2, lat: 48.92, lines: ['T2'] },
    { id: 's3', name: 'Étoile', lon: 2.29, lat: 48.87, lines: ['Métro 1'] }, { id: 's4', name: 'Vernon', lon: 1.4, lat: 49.1, lines: ['TER Normandie'] }];
  const all = stationPoints(st, L, ['a', 'j', 't2', 'm1'], null).map(f => f.properties);
  assert.deepEqual(all.map(p => [p.sid, p.big, p.letter, p.color, p.heavy]), [['s1', true, 'A', '#eb2132', true], ['s2', false, 'T2', '#a0006e', false], ['s3', false, '1', '#ffbe00', false]]);
  const few = stationPoints(st, L, ['j'], new Set(['s3', 's4'])).map(f => f.properties);
  assert.deepEqual(few.map(p => [p.sid, p.big, p.letter]), [['s1', true, 'J'], ['s3', true, '1'], ['s4', true, 'TE']]);
  assert.equal(stationPoints(st, L, [], null).length, 0);
  assert.deepEqual(stationBadges({ lines: ['TER Normandie', 'Métro 1', 'RER A'] }, L).map(b => [b.short, b.mode]), [['A', 'rer'], ['1', 'metro'], ['TE', 'oth']]);
});
test('map expressions', () => {
  assert.deepEqual(lineFilter(['a']), ['in', ['get', 'id'], ['literal', ['a']]]);
  const w = widthExpr(['a'], 2); assert.equal(w[0], 'interpolate'); assert.deepEqual(w[2], ['zoom']); assert.equal(w.length, 9);
  assert.equal(opacityExpr(['a'], false), 0.92); assert.deepEqual(opacityExpr(['a'], true), ['case', ['in', ['get', 'id'], ['literal', ['a']]], 1, 0.92 * 0.3]);
  assert.equal(offsetExpr()[0], 'interpolate'); assert.deepEqual(offsetExpr()[4], ['*', ['coalesce', ['get', 'slot'], 0], 0.9]);
});

test('the region\'s lines: any names, the first one known gives the station its letter', () => {
  try {
    assert.deepEqual(['RER B', 'Métro 4', 'T3a', 'Ligne L'].map(modeOf), ['rer', 'metro', 'tram', 'transilien']);
    setEmphasis(['Transilien J']);
    const st = [{ id: 's', name: 'Exemple-Gare', lat: 48.9, lon: 2.2, lines: ['RER A', 'Transilien J'] }];
    assert.equal(stationPoints(st, L, ['a', 'j'], null)[0].properties.letter, 'J');
    setEmphasis([]);
    const p = stationPoints(st, L, ['a', 'j'], null)[0].properties; assert.equal(p.letter, 'A'); assert.equal(p.big, false);
  } finally { setEmphasis(['RER A', 'Transilien J']); }
});
test('a regional train of mode "train" (the demo\'s « Train V ») is kept, after Transilien in the legend', () => {
  const gj = { type: 'FeatureCollection', features: [F('v', 'Train V', 'train', '#7a5c99'), F('j', 'Transilien J', 'transilien', '#cec73d', '#000000')] };
  const ls = lineList(gj);
  assert.deepEqual(ls.map(l => [l.id, l.mode, l.short]), [['v', 'train', 'V'], ['j', 'transilien', 'J']]);
  assert.deepEqual(byMode(ls).map(g => g.mode), ['transilien', 'train']);
  assert.equal(modeOf('Train V'), 'train');
});
