// Map bubbles: flats too close on the screen are merged into one bubble (pure module, shared with the tests).
// Points at exactly the same place (flats known by their commune only, twin lots at one address) always form one
// bubble, at any zoom: zooming can never separate them.
// The grouping works in "world pixels" of the zoom level (Web Mercator, 512 px tiles as MapLibre), so it does not
// depend on where the map is panned: moving the map never reshuffles the bubbles.

export const RADIUS = 40;                 // two bubble centres are never closer than this, in screen pixels
export const worldSize = zoom => 512 * 2 ** zoom;
export function project(lon, lat, zoom) {
  const s = worldSize(zoom), y = Math.max(-85.051129, Math.min(85.051129, lat)) * Math.PI / 180;
  return { x: (lon + 180) / 360 * s, y: (0.5 - Math.log(Math.tan(Math.PI / 4 + y / 2)) / (2 * Math.PI)) * s };
}
const placeKey = p => `${p.lon.toFixed(6)},${p.lat.toFixed(6)}`;

// points: [{key, lon, lat, score, approx?}] -> bubbles, each {id, lon, lat, x, y, keys, count, best, bestKey, colocated,
// approx, single}.
//   - `keys` are sorted by score (best first, then key); the bubble sits on its best flat;
//   - `colocated`: every flat of the bubble is at the same place (zooming will not split it);
//   - `approx`: every flat of the bubble is placed at the centre of its commune (not an address).
// Deterministic: the same points and zoom always give the same bubbles, whatever the order of the input.
export function cluster(points, zoom, radius = RADIUS) {
  const order = (a, b) => b.score - a.score || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0);
  // 1. stacks: the points of one place
  const stacks = new Map();
  for (const p of points) {
    if (!Number.isFinite(p.lon) || !Number.isFinite(p.lat)) continue;
    const k = placeKey(p);
    if (!stacks.has(k)) stacks.set(k, { ...project(p.lon, p.lat, zoom), lon: p.lon, lat: p.lat, pts: [] });
    stacks.get(k).pts.push(p);
  }
  const list = [...stacks.values()];
  for (const s of list) { s.pts.sort(order); s.top = s.pts[0]; }
  list.sort((a, b) => order(a.top, b.top));
  // 2. greedy merge, the best flats first: a stack becomes the seed of a bubble and takes every free stack within
  //    `radius`. A seed is by construction farther than `radius` from every earlier seed: bubbles never overlap.
  const cell = radius, grid = new Map(), at = (cx, cy) => `${cx}:${cy}`;
  for (const s of list) { s.cx = Math.floor(s.x / cell); s.cy = Math.floor(s.y / cell); const k = at(s.cx, s.cy); if (!grid.has(k)) grid.set(k, []); grid.get(k).push(s); }
  const out = [], r2 = radius * radius;
  for (const seed of list) {
    if (seed.taken) continue;
    seed.taken = true;
    const members = [seed];
    for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) {
      for (const s of grid.get(at(seed.cx + dx, seed.cy + dy)) || []) {
        if (s.taken || (s.x - seed.x) ** 2 + (s.y - seed.y) ** 2 >= r2) continue;
        s.taken = true; members.push(s);
      }
    }
    const pts = members.flatMap(m => m.pts).sort(order);
    out.push({ id: pts.length === 1 ? pts[0].key : `c:${pts[0].key}`, lon: seed.lon, lat: seed.lat, x: seed.x, y: seed.y, keys: pts.map(p => p.key), count: pts.length,
      best: pts[0].score, bestKey: pts[0].key, single: pts.length === 1, colocated: members.length === 1, approx: pts.every(p => !!p.approx) });
  }
  return out;
}
// Radius of a bubble on the screen: a single flat keeps its 12 px; a merged bubble grows with its count, up to 20 px
// (two bubbles 40 px apart never overlap).
export const bubbleRadius = count => (count <= 1 ? 12 : Math.min(20, 13 + Math.round(Math.sqrt(count))));
// Share of each score band among the flats of a bubble, for the ring around a merged bubble: [[band, share], ...].
export function bandShares(scores, bandOf) {
  const n = {}; for (const s of scores) { const b = bandOf(s); n[b] = (n[b] || 0) + 1; }
  return Object.keys(n).map(Number).sort((a, b) => b - a).map(b => [b, n[b] / scores.length]);
}
