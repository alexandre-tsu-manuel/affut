// "Marché" tab, pure part (static/js/series.js): nearest point, time buckets, score bands, categories drawn.
process.env.TZ = 'Europe/Paris';              // buckets follow the reader's clock: fixed here
import { test } from 'node:test';
import assert from 'node:assert/strict';
const { nearest, buckets, granularities, defaultGran, latest, stampLabel, tickLabel, spansDays, CAPS, SCORE_BANDS, scoreBand, categoryStats, defaultSlots, fixedSlots, toggleSlot, repairSlots, quantile, scoreDistribution, ageTicks, ageLabel, spanLabel } = await import('../static/js/series.js');

test('nearest point of a sorted list', () => {
  assert.equal(nearest([], 3), -1);
  assert.equal(nearest([10], -5), 0);
  const xs = [0, 10, 20, 50];
  assert.deepEqual([-3, 0, 4, 5, 6, 14.9, 15.1, 34, 36, 50, 900].map(v => nearest(xs, v)), [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 3]);   // a tie goes to the left point
  const big = Array.from({ length: 1000 }, (_, i) => i * 3);
  for (const v of [0, 1, 2, 1499, 1500.4, 2996, 2999]) assert.equal(nearest(big, v), Math.min(999, Math.round(v / 3)));
});

// Paris is UTC+1 in November: 08:00Z = 09:00 local
const EV = [{ t: '2026-11-10T08:00:00Z', new: 0, initial: 40, removed: 0 }, { t: '2026-11-10T08:07:00Z', new: 5, removed: 0 },      // one run (7 min apart): the stock
  { t: '2026-11-10T11:30:00Z', new: 2, removed: 1 }, { t: '2026-11-10T23:30:00Z', new: 1, removed: 0 },                  // 00:30 local on the 11th
  { t: '2026-11-11T09:00:00Z', new: 0, removed: 3 }, { t: '2026-11-11T09:19:00Z', new: 4, removed: 0 }];
const NOW = Date.parse('2026-11-11T10:10:00Z');

test('per collection run: sightings less than 20 minutes apart are one point, at its last sighting', () => {
  const b = buckets(EV, 'run', NOW);
  assert.deepEqual(b.map(x => [x.new, x.stock, x.removed, x.online]), [[5, 40, 0, 45], [2, 0, 1, 46], [1, 0, 0, 47], [4, 0, 3, 48]]);     // the stock is online, not an arrival
  assert.equal(b[0].x, Date.parse('2026-11-10T08:07:00Z')); assert.equal(b[0].t0, Date.parse('2026-11-10T08:00:00Z'));
  assert.equal(stampLabel(b[0], 'run'), '10/11/2026 à 09:07');
  assert.equal(stampLabel(b[3], 'run'), '11/11/2026 à 10:19');
});

test('per hour: local hours, empty ones included, up to now; the running total is the number online', () => {
  const b = buckets(EV, 'hour', NOW);
  assert.equal(b.length, 27);                                                  // 09:00 on the 10th to 11:00 on the 11th
  assert.equal(new Date(b[0].x).getHours(), 9); assert.equal(b[0].t1 - b[0].t0, 3600000);
  assert.deepEqual([b[0].new, b[0].stock, b[0].online, b[1].new, b[1].stock, b[1].online], [5, 40, 45, 0, 0, 45]);
  assert.deepEqual([b[3].new, b[3].stock, b[3].removed, b[3].online], [2, 0, 1, 46]);          // 12:30 local
  assert.deepEqual([b[15].new, b[15].online], [1, 47]);                         // 00:30 local, the next day
  assert.deepEqual([b[25].new, b[25].removed, b[25].online], [4, 3, 48]);       // both sightings of 10:00-11:00
  assert.deepEqual([b[26].new, b[26].online], [0, 48]);                         // the hour in progress
  assert.equal(b.reduce((a, x) => a + x.new + x.stock - x.removed, 0), b[b.length - 1].online);
  assert.equal(stampLabel(b[3], 'hour'), '10/11/2026, de 12:00 à 13:00');
  assert.equal(stampLabel(b[14], 'hour'), '10/11/2026, de 23:00 à 00:00');
});

test('per day: local days; a sighting after midnight local time belongs to the next day', () => {
  const b = buckets(EV, 'day', NOW);
  assert.deepEqual(b.map(x => [x.new, x.stock, x.removed, x.online]), [[7, 40, 1, 46], [5, 0, 3, 48]]);
  assert.equal(stampLabel(b[1], 'day'), '11/11/2026');
  const later = buckets(EV, 'day', Date.parse('2026-11-14T12:00:00Z'));
  assert.deepEqual(later.map(x => x.online), [46, 48, 48, 48, 48]);            // days without anything keep the count
});

test('a day of 25 hours (end of summer time) is one bucket, and its hours are all there', () => {
  const ev = [{ t: '2026-10-24T10:00:00Z', new: 3, removed: 0 }, { t: '2026-10-25T00:30:00Z', new: 1, removed: 0 }, { t: '2026-10-25T01:30:00Z', new: 1, removed: 0 }, { t: '2026-10-26T10:00:00Z', new: 1, removed: 0 }];
  const days = buckets(ev, 'day', Date.parse('2026-10-26T12:00:00Z'));
  assert.deepEqual(days.map(x => x.new), [3, 2, 1]);
  assert.equal(days[1].t1 - days[1].t0, 25 * 3600000);
  assert.equal(buckets(ev, 'hour', Date.parse('2026-10-26T12:00:00Z')).reduce((a, x) => a + x.new, 0), 6);
});

test('nothing, unreadable dates, unsorted input', () => {
  assert.deepEqual(buckets([], 'hour', NOW), []); assert.deepEqual(buckets(undefined, 'run', NOW), []);
  const b = buckets([{ t: '2026-11-11T09:00:00Z', new: 1, removed: 0 }, { t: 'nope', new: 9, removed: 9 }, { t: '2026-11-10T09:00:00Z', new: 2, removed: 0 }], 'run', NOW);
  assert.deepEqual(b.map(x => [x.new, x.online]), [[2, 2], [1, 3]]);
});

test('which granularities are offered, the default one, the latest points and the axis labels', () => {
  assert.deepEqual(granularities(EV, NOW), ['run', 'hour']);                    // 2 days: not a curve per day yet
  assert.equal(defaultGran(EV, NOW), 'hour');
  assert.deepEqual(granularities(EV.slice(0, 2), Date.parse('2026-11-10T08:30:00Z')), []);
  assert.equal(defaultGran(EV.slice(0, 2), Date.parse('2026-11-10T08:30:00Z')), null);
  const month = Date.parse('2026-11-30T12:00:00Z');
  assert.deepEqual(granularities(EV, month), ['run', 'hour', 'day']); assert.equal(defaultGran(EV, month), 'day');
  const hours = buckets(EV, 'hour', month);
  assert.equal(latest(hours, 'hour').length, CAPS.hour); assert.equal(latest(hours, 'hour').at(-1), hours.at(-1));
  assert.equal(latest(buckets(EV, 'day', month), 'day').length, 21);
  const b = buckets(EV, 'hour', NOW);
  assert.equal(spansDays(b), true); assert.equal(spansDays(b.slice(0, 5)), false);
  assert.equal(tickLabel(b[0].x, 'hour', false), '9 h'); assert.equal(tickLabel(b[0].x, 'hour', true), '10/11 9 h');
  assert.equal(tickLabel(buckets(EV, 'run', NOW)[0].x, 'run', false), '09:07'); assert.equal(tickLabel(b[0].x, 'day', true), '10/11');
});

test('score bands: ten bands of 10 points, 100 in the last one', () => {
  assert.deepEqual(SCORE_BANDS, ['0 à 9', '10 à 19', '20 à 29', '30 à 39', '40 à 49', '50 à 59', '60 à 69', '70 à 79', '80 à 89', '90 à 100']);
  assert.deepEqual([0, 9, 9.99, 10, 55.5, 89.9, 90, 99, 100].map(scoreBand), ['0 à 9', '0 à 9', '0 à 9', '10 à 19', '50 à 59', '80 à 89', '90 à 100', '90 à 100', '90 à 100']);
  assert.deepEqual([null, undefined, NaN, '50'].map(scoreBand), [null, null, null, null]);
  assert.equal(scoreBand(-3), '0 à 9'); assert.equal(scoreBand(104), '90 à 100');
});

const O = (city, removed = false, score = 50) => ({ city, removed, score });
const OBS = [...Array(9).fill(0).map((_, i) => O('Trappes', i < 6)), ...Array(7).fill(0).map((_, i) => O('Chatou', i < 5)), ...Array(8).fill(0).map((_, i) => O('Bezons', i < 2)),
  ...Array(3).fill(0).map(() => O('Argenteuil', true)), O('Poissy'), O(null)];

test('every category is counted and listed, the biggest first; fixed categories keep their order, empty ones included', () => {
  const st = categoryStats(OBS, o => o.city);
  assert.deepEqual(st.map(s => [s.name, s.n, s.events]), [['Trappes', 9, 6], ['Bezons', 8, 2], ['Chatou', 7, 5], ['Argenteuil', 3, 3], ['Poissy', 1, 0]]);
  const bands = categoryStats([O('x', true, 5), O('x', false, 95), O('x', true, 100), O('x', false, null)], o => scoreBand(o.score), SCORE_BANDS);
  assert.equal(bands.length, 10); assert.deepEqual(bands.map(b => b.n), [1, 0, 0, 0, 0, 0, 0, 0, 0, 2]); assert.deepEqual(bands[9], { key: '90 à 100', name: '90 à 100', n: 2, events: 1 });
});

test('default curves: the best-documented categories that reach the minimum of removals, never more than the maximum', () => {
  const st = categoryStats(OBS, o => o.city);
  assert.deepEqual(defaultSlots(st, { min: 5, max: 6, size: 8 }), ['Trappes', 'Chatou', null, null, null, null, null, null]);
  assert.deepEqual(defaultSlots(st, { min: 2, max: 2, size: 8 }).filter(Boolean), ['Trappes', 'Bezons']);
  assert.deepEqual(defaultSlots(st, { min: 50, max: 6, size: 8 }).filter(Boolean), []);
});

test('choosing curves: a category keeps its slot (its colour) when others come and go; no more than the slots', () => {
  let s = ['Trappes', 'Chatou', null, null];
  s = toggleSlot(s, 'Poissy'); assert.deepEqual(s, ['Trappes', 'Chatou', 'Poissy', null]);
  s = toggleSlot(s, 'Trappes'); assert.deepEqual(s, [null, 'Chatou', 'Poissy', null]);          // Chatou and Poissy are not repainted
  s = toggleSlot(s, 'Bezons'); assert.deepEqual(s, ['Bezons', 'Chatou', 'Poissy', null]);
  s = toggleSlot(toggleSlot(s, 'Argenteuil'), 'Guyancourt'); assert.deepEqual(s, ['Bezons', 'Chatou', 'Poissy', 'Argenteuil']);   // full: the fifth is refused
  const st = categoryStats(OBS, o => o.city);
  assert.deepEqual(repairSlots(['Gone', 'Chatou', 'Chatou', 7], st, 4), [null, 'Chatou', null, null]);
  assert.equal(repairSlots('x', st, 4), null);
  const bands = categoryStats([], o => o, SCORE_BANDS);
  assert.deepEqual(fixedSlots(bands, ['90 à 100', '0 à 9']), ['0 à 9', null, null, null, null, null, null, null, null, '90 à 100']);   // the slot of a band is its rank
});

test('initial stock discovered later (a source added, a wider search) raises the count online without being an arrival', () => {
  const ev = [{ t: '2026-11-10T08:00:00Z', new: 0, initial: 300, removed: 0 }, { t: '2026-11-10T12:00:00Z', new: 3, initial: 0, removed: 1 },
    { t: '2026-11-11T13:45:00Z', new: 1, initial: 134, removed: 0 }, { t: '2026-11-11T16:00:00Z', new: 2, initial: 0, removed: 0 }];
  for (const gran of ['run', 'hour', 'day']) {
    const b = buckets(ev, gran, Date.parse('2026-11-11T16:30:00Z'));
    assert.equal(Math.max(...b.map(x => x.new)), gran === 'day' ? 3 : 3, gran);            // never the 134 or the 300
    assert.equal(b.reduce((a, x) => a + x.stock, 0), 434); assert.equal(b.reduce((a, x) => a + x.new, 0), 6);
    assert.equal(b.at(-1).online, 300 + 3 - 1 + 1 + 134 + 2);
  }
  assert.deepEqual(buckets([{ t: '2026-11-10T08:00:00Z', new: 2, removed: 0 }], 'run', 0).map(x => x.stock), [0]);   // an older server: no "initial"
});

test('quantiles and the distribution of the scores per site', () => {
  assert.equal(quantile([], 0.5), null); assert.equal(quantile([7], 0.25), 7);
  assert.equal(quantile([10, 20, 30, 40], 0.5), 25); assert.equal(quantile([10, 20, 30, 40], 0.25), 17.5); assert.equal(quantile([10, 20, 30, 40, 50], 0.75), 40);
  const it = (source, score, cut = false, incomplete = false, approx = false) => ({ source, score, cut, incomplete, approx });
  const rows = scoreDistribution([it('a', 0), it('a', 9.9), it('a', 10), it('a', 69.9), it('a', 70), it('a', 99), it('a', 100), it('a', 55, true), it('a', null),
    it('b', 80, false, false, true), it('b', 90, false, true, true), it('c', 30, true, true), it('d', 12), it('d', 14)]);
  assert.deepEqual(rows.map(r => r.source), ['b', 'a', 'd', 'c']);                                     // best median first; a site without any score last
  const a = rows[1];
  assert.deepEqual(a.bands, [2, 1, 0, 0, 0, 0, 1, 1, 0, 2]);                                           // 100 is in the last band, 69.9 in the 60s
  assert.deepEqual([a.n, a.cut, a.scored, a.over70, a.incomplete], [9, 2, 7, 3, 0]);                    // excluded and unscored flats are counted apart
  assert.equal(a.bands.reduce((x, y) => x + y, 0) + a.cut, a.n);
  assert.equal(a.median, 69.9); assert.equal(a.q1, (9.9 + 10) / 2); assert.equal(a.q3, (70 + 99) / 2);
  assert.deepEqual([rows[0].median, rows[0].incomplete, rows[0].approx, rows[0].over70], [85, 1, 2, 2]);       // approximate position and incomplete sheet: two separate counts
  assert.equal(a.approx, 0);
  assert.deepEqual([rows[3].n, rows[3].cut, rows[3].scored, rows[3].median, rows[3].q1, rows[3].incomplete], [1, 1, 0, null, null, 1]);
  assert.deepEqual(scoreDistribution([]), []);
});

// ---- axis of ages of the survival curve
test('graduations of an axis of ages: round steps from hours to months, never beyond the end of the axis', () => {
  assert.deepEqual(ageTicks(1.08), [0, 0.25, 0.5, 0.75, 1]);                       // a day and two hours of watch: every 6 h
  assert.deepEqual(ageTicks(1.56).map(ageLabel), ['0', '12 h', '1 j', '1 j 12 h']);
  assert.deepEqual(ageTicks(55.5), [0, 10, 20, 30, 40, 50]);
  assert.deepEqual(ageTicks(90), [0, 30, 60, 90]);
  assert.deepEqual(ageTicks(170), [0, 30, 60, 90, 120, 150]);
  assert.deepEqual(ageTicks(2348), [0, 730, 1460, 2190]);
  assert.deepEqual(ageTicks(0), [0]); assert.deepEqual(ageTicks(NaN), [0]);
  for (const x of [0.2, 0.9, 3, 6.5, 13, 29, 44, 61, 200, 5000]) { const t = ageTicks(x); assert.ok(t.length >= 3 && t.length <= 7 && t[t.length - 1] <= x && new Set(t).size === t.length, `axis to ${x}: ${t}`); }
});
test('an age and a length of observation in words', () => {
  assert.deepEqual([0, 0.01, 0.25, 1, 1.5, 2.75, 3.4, 3.99, 9.98, 14, 55.5].map(ageLabel), ['0', "moins d'1 h", '6 h', '1 j', '1 j 12 h', '2 j 18 h', '3 j 10 h', '4 j', '10 j', '14 j', '56 j']);
  assert.deepEqual([0.01, 1 / 24, 1.574, 2, 2.54, 9.96, 12.4].map(spanLabel), ['1 heure', '1 heure', '38 heures', '2 jours', '2,5 jours', '10 jours', '12 jours']);
});
