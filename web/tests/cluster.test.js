// Map bubbles (static/js/cluster.js): near points merge, points of one place always do, far ones never.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cluster, project, bubbleRadius, bandShares, RADIUS, worldSize } from '../static/js/cluster.js';

const P = (key, lon, lat, score = 50, approx = false) => ({ key, lon, lat, score, approx });
// degrees of longitude for a number of screen pixels at a zoom
const px = (n, zoom) => n * 360 / worldSize(zoom);
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

test('projection: world pixels of the zoom level, 512 px tiles', () => {
  assert.equal(worldSize(0), 512); assert.equal(worldSize(11), 512 * 2048);
  const o = project(0, 0, 3); assert.equal(o.x, 2048); assert.ok(Math.abs(o.y - 2048) < 1e-9);
  assert.ok(project(2.2, 48.9, 12).y < project(2.2, 48.8, 12).y);                   // north is up
});

test('near points merge, far points do not; the bubble sits on its best flat and counts its flats', () => {
  const z = 12, pts = [P('a', 2.2, 48.9, 60), P('b', 2.2 + px(25, z), 48.9, 80), P('c', 2.2 + px(30, z), 48.9, 40), P('far', 2.2 + px(200, z), 48.9, 90)];
  const bs = cluster(pts, z);
  assert.equal(bs.length, 2);
  const m = bs.find(b => b.count === 3), f = bs.find(b => b.count === 1);
  assert.deepEqual(m.keys, ['b', 'a', 'c']); assert.equal(m.best, 80); assert.equal(m.bestKey, 'b'); assert.equal(m.id, 'c:b'); assert.equal(m.single, false); assert.equal(m.colocated, false);
  assert.equal(m.lon, pts[1].lon);                                                   // on the best flat, not on an average
  assert.deepEqual([f.id, f.single, f.colocated, f.keys], ['far', true, true, ['far']]);
  // zooming in separates them: 25 px at zoom 12 are 200 px at zoom 15
  assert.equal(cluster(pts, 15).length, 4);
  // just under and just over the radius
  assert.equal(cluster([P('a', 2.2, 48.9), P('b', 2.2 + px(RADIUS - 1, z), 48.9)], z).length, 1);
  assert.equal(cluster([P('a', 2.2, 48.9), P('b', 2.2 + px(RADIUS + 1, z), 48.9)], z).length, 2);
});

test('points at the very same place are one bubble at any zoom', () => {
  const pts = [P('x1', 2.17, 48.92, 55, true), P('x2', 2.17, 48.92, 70, true), P('x3', 2.17, 48.92, 30, true), P('y', 2.3, 48.8, 50)];
  for (const z of [5, 10, 14, 18, 22]) {
    const stack = cluster(pts, z).find(b => b.keys.includes('x1'));
    assert.ok(['x1', 'x2', 'x3'].every(k => stack.keys.includes(k)), `zoom ${z}`);
    if (z >= 10) assert.deepEqual([stack.count, stack.colocated, stack.approx, stack.best, stack.id], [3, true, true, 70, 'c:x2'], `zoom ${z}`);
  }
  // a stack of commune-level flats merged with an exact address is no longer "approximate" as a whole, nor co-located
  const mixed = cluster([...pts.slice(0, 3), P('n', 2.17 + px(10, 12), 48.92, 90, false)], 12)[0];
  assert.deepEqual([mixed.count, mixed.colocated, mixed.approx, mixed.bestKey], [4, false, false, 'n']);
  // flats without coordinates are ignored
  assert.equal(cluster([P('a', NaN, 48.9), P('b', 2.2, null), P('c', 2.2, 48.9)], 12).length, 1);
});

test('no two bubbles are closer than the radius; every flat is in exactly one bubble; the result does not depend on the order', () => {
  let seed = 3; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const pts = Array.from({ length: 1200 }, (_, i) => (i % 5 === 0 ? P('k' + i, 2.1 + (i % 7) * 0.03, 48.85 + (i % 3) * 0.04, rnd() * 100, true)       // stacks at commune centres
    : P('k' + i, 2.0 + rnd() * 0.5, 48.75 + rnd() * 0.3, rnd() * 100)));
  for (const z of [9, 11, 12.4, 14, 16]) {
    const bs = cluster(pts, z);
    for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) assert.ok(dist(bs[i], bs[j]) >= RADIUS - 1e-6, `zoom ${z}: ${bs[i].id} and ${bs[j].id} overlap`);
    assert.equal(bs.reduce((a, b) => a + b.count, 0), 1200); assert.equal(new Set(bs.flatMap(b => b.keys)).size, 1200);
    for (const b of bs) assert.ok(bubbleRadius(b.count) * 2 <= RADIUS && b.best === Math.max(...b.keys.map(k => pts[+k.slice(1)].score)));
    const again = cluster(pts.slice().reverse(), z);
    assert.deepEqual(again.map(b => [b.id, b.keys]), bs.map(b => [b.id, b.keys]), `zoom ${z}: order of the input`);
  }
  const t0 = performance.now(); for (let i = 0; i < 20; i++) cluster(pts, 11 + i * 0.1);
  assert.ok((performance.now() - t0) / 20 < 16, `clustering 1200 points takes ${((performance.now() - t0) / 20).toFixed(1)} ms`);
});

test('stable when panning: the grouping uses world positions, not the screen', () => {
  // the same points give the same bubbles wherever the map is centred (the function does not even know the centre);
  // adding a point far away does not reshuffle the others
  const z = 12, base = [P('a', 2.2, 48.9, 60), P('b', 2.2 + px(20, z), 48.9, 70), P('c', 2.2 + px(70, z), 48.9, 50), P('d', 2.2 + px(95, z), 48.9, 40)];
  const one = cluster(base, z), two = cluster([...base, P('z', 2.9, 48.5, 99)], z).filter(b => !b.keys.includes('z'));
  assert.deepEqual(two.map(b => [b.id, b.keys]), one.map(b => [b.id, b.keys]));
  assert.deepEqual(one.map(b => b.keys), [['b', 'a'], ['c', 'd']]);
});

test('size of a bubble and share of each score band', () => {
  assert.deepEqual([1, 2, 4, 9, 30, 49, 500].map(bubbleRadius), [12, 14, 15, 16, 18, 20, 20]);
  const band = s => (s >= 85 ? 5 : s >= 72 ? 4 : s >= 60 ? 3 : s >= 45 ? 2 : 1);
  assert.deepEqual(bandShares([90, 50, 50, 10], band), [[5, 0.25], [2, 0.5], [1, 0.25]]);
});
