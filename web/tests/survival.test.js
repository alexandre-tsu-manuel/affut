// Time online, pure part (static/js/survival.js): the two clocks of an observation, how many flats are watched at an
// age, how far the time axis may go, and which publication dates are believed. Same rules as dash/market.py.
import { test } from 'node:test';
import assert from 'node:assert/strict';
const { kaplanMeier, survivalAt, readAt, medianOf, removalMoment, clocked, atRisk, axisBound, plausiblePublished, MIN_RISK, PUBLISHED_MAX_DAYS, AXIS_CAP_DAYS } = await import('../static/js/survival.js');
const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} ≈ ${b}`);

test('a publication date more than 180 days before the first sighting is not believed', () => {
  const first = new Date('2026-11-12T22:48:00Z');
  assert.equal(PUBLISHED_MAX_DAYS, 180);
  assert.equal(plausiblePublished(new Date('2020-06-08T15:54:00Z'), first), false);          // 2 348 days: the record, not the flat
  assert.equal(plausiblePublished(new Date('2026-05-13T21:51:04Z'), first), false);          // 183 days
  assert.equal(plausiblePublished(new Date('2026-05-20T00:00:00Z'), first), true);           // 177 days
  assert.equal(plausiblePublished(new Date('2026-11-12T10:00:00Z'), first), true);
  assert.equal(plausiblePublished(null, first), false); assert.equal(plausiblePublished(new Date('2026-01-01'), first, 365), true);
});

test('the two clocks: time watched by us by default, age of the listing on request; undated stock only when asked', () => {
  const raw = [{ id: 'new', seen: 0.8, age: null, ageEntry: null, removed: true, initial: false, dated: false },
    { id: 'dated', seen: 1.5, age: 31.5, ageEntry: 30, removed: false, initial: true, dated: true },
    { id: 'undated', seen: 1.5, age: null, ageEntry: null, removed: true, initial: true, dated: false, undated: true },
    { id: 'implausible', seen: 1.2, age: null, ageEntry: null, removed: false, initial: true, dated: false, undated: true, implausible: true }];
  const pick = (clock, stock) => clocked(raw, clock, stock).map(o => [o.id, o.days, o.entry]);
  assert.deepEqual(pick('observed'), [['new', 0.8, undefined]]);
  assert.deepEqual(pick('observed', true), [['new', 0.8, undefined], ['dated', 1.5, undefined], ['undated', 1.5, undefined], ['implausible', 1.2, undefined]]);
  assert.deepEqual(pick('age'), [['new', 0.8, undefined], ['dated', 31.5, 30]]);
  assert.deepEqual(pick('age', true), [['new', 0.8, undefined], ['dated', 31.5, 30], ['undated', 1.5, undefined], ['implausible', 1.2, undefined]]);
  assert.ok(clocked(raw, 'observed', true).every(o => o.days <= 1.5), 'no clock of ours runs longer than the watch');
  assert.equal(raw[1].days, undefined, 'the raw observations are left as they are');
});

test('the axis stops where fewer than 20 flats are watched: two days of watch never draw 2 348 days', () => {
  // two days of watch: 10 flats that appeared at the start, a stock of every age (10 flats per day of age up to 59 days)
  // and three records dated years ago
  const fresh10 = Array(10).fill({ days: 2, removed: false });
  const stock = skip => { const out = []; for (let age = 0; age < 60; age++) if (!skip.includes(age)) for (let k = 0; k < 10; k++) out.push({ days: age + 2, entry: age, removed: false }); return out; };
  const old = [{ days: 2348, entry: 2346 }, { days: 1400, entry: 1398 }, { days: 500, entry: 498 }];
  const all = [...fresh10, ...stock([]), ...old], b = axisBound(all);
  assert.deepEqual([b.supported, b.window, b.days, b.full], [60, 2, 60, 2348]);               // 20 flats at each age up to 60 days, 10 at 61
  assert.equal(axisBound(all, { cap: 30 }).days, 30);
  assert.equal(axisBound(all, { minRisk: 10 }).supported, 61);
  assert.equal(atRisk(all, 60), 20); assert.equal(atRisk(all, 61), 10); assert.equal(atRisk(all, 2347), 1); assert.equal(atRisk(all, 1), 20);
  // a gap in the ages stops the axis: the ages beyond that have 20 flats again do not carry it further
  assert.equal(axisBound([...fresh10, ...stock([30, 31]), ...old]).days, 30);
  // nothing supported at all: the axis is the length of the watch, never the age of the oldest record
  const none = axisBound([...stock([]), ...old]);
  assert.deepEqual([none.supported, none.days, none.full], [0, 2, 2348]);
  // flats watched from their first day
  const fresh = [...Array(30).fill(1), ...Array(25).fill(3), ...Array(19).fill(8)].map(d => ({ days: d, removed: false }));
  assert.deepEqual(axisBound(fresh), { supported: 3, window: 8, full: 8, days: 3 });
  assert.equal(axisBound([...fresh, { days: 8 }]).supported, 8);
  assert.deepEqual(axisBound(Array(40).fill({ days: 200 })), { supported: 200, window: 200, full: 200, days: AXIS_CAP_DAYS });
  assert.deepEqual(axisBound([]), { supported: 0, window: 0, full: 0, days: 0 });
  assert.equal(axisBound(Array(30).fill({ days: 5, entry: 5 })).supported, 0);                // not at risk at its entry age
  assert.equal(axisBound(Array(30).fill({ days: 7, entry: 5 })).supported, 0);                // nobody watched before 5 days
  assert.equal(MIN_RISK, 20); assert.equal(AXIS_CAP_DAYS, 90);
});

test('the number watched at an age is the one Kaplan-Meier divides by', () => {
  const obs = [];
  for (let i = 0; i < 40; i++) obs.push({ days: 1 + i * 0.1, removed: i % 4 === 0 });               // watched from their first day
  for (let i = 0; i < 40; i++) obs.push({ days: 12 + i * 0.05, entry: 10 + i * 0.05, removed: i % 5 === 0 });   // 10 to 12 days old when first seen
  const km = kaplanMeier(obs);
  assert.ok(km.steps.length > 5);
  for (const st of km.steps) assert.equal(atRisk(obs, st.t), st.atRisk, `at ${st.t}`);
  // watched from day 0 to 4.9, then nobody until the stock enters at 10 days: the axis stops at the gap
  const b = axisBound(obs);
  assert.ok(b.supported > 2.9 && b.supported < 3.1 && atRisk(obs, b.supported) >= MIN_RISK && atRisk(obs, b.supported + 0.05) < MIN_RISK);
  near(survivalAt(km, 0), 1);
});

// ---- each curve is read only where at least 20 of ITS observations are watched (the same cases as tests/test_market.py)
const many = (n, o) => Array.from({ length: n }, () => ({ ...o }));
test('the minimum at risk applies to each curve, not to the total: a small group stops where it has fewer than 20', () => {
  const big = [...many(60, { days: 6, removed: false }), ...many(6, { days: 1, removed: true })];
  // a small site: 31 flats, 20 still watched at 2 days, 2 at 3 days, and a removal among those 2
  const small = [...many(6, { days: 0.5, removed: true }), ...many(5, { days: 1.5, removed: false }), ...many(18, { days: 2, removed: false }), { days: 3, removed: true }, { days: 5, removed: false }];
  assert.equal(axisBound([...big, ...small]).supported, 6);
  const km = kaplanMeier(small);
  assert.equal(km.supported, 2); assert.equal(km.median, 3); assert.equal(medianOf(km), null);       // the raw curve halves at 3 days, on 2 flats
  near(readAt(km, 2).s, 25 / 31); assert.equal(readAt(km, 3), null); assert.equal(readAt(km, 4), null);
  assert.ok(readAt(km, 1).lo < 25 / 31 && readAt(km, 1).hi > 25 / 31 && readAt(km, 1).lo > 0.6 && readAt(km, 1).hi < 0.92);
  near(readAt(kaplanMeier(big), 4).s, 60 / 66); assert.equal(readAt(kaplanMeier(big), 7), null);
  assert.equal(kaplanMeier(small.slice(0, 15)).supported, 0); assert.equal(readAt(kaplanMeier(small.slice(0, 15)), 0.1), null);
  assert.deepEqual(readAt(km, 0.2), { s: 1, lo: 1, hi: 1 }); assert.equal(kaplanMeier([]).supported, 0);
  const half = kaplanMeier([...many(30, { days: 1, removed: true }), ...many(30, { days: 4, removed: false })]);
  assert.equal(medianOf(half), 1);                                                                    // reached where 60 are watched
});

test('Greenwood interval on the log(-log) scale', () => {
  const st = kaplanMeier([...many(10, { days: 1, removed: true }), ...many(90, { days: 3, removed: false })]).steps[0];
  near(st.s, 0.9); near(st.lo, 0.8221, 2e-3); near(st.hi, 0.9449, 2e-3);
  const dead = kaplanMeier(many(25, { days: 1, removed: true })).steps[0];
  assert.deepEqual([dead.s, dead.lo, dead.hi], [0, 0, 0]);
});

test('a removal is placed in the middle of the interval between the last sighting and its discovery', () => {
  const H = 36e5, t0 = Date.UTC(2026, 10, 12);
  assert.deepEqual(removalMoment(t0 + 24 * H, t0 + 38 * H, t0 + 134 * H), { lo: t0 + 38 * H, hi: t0 + 134 * H, mid: t0 + 86 * H });
  assert.equal(removalMoment(t0, t0 + 47 * H, t0 + 48 * H).mid, t0 + 47.5 * H);                    // a site read every hour: half an hour
  assert.equal(removalMoment(t0, null, t0 + 10 * H).mid, t0 + 10 * H);                              // no sighting known: the discovery
  assert.equal(removalMoment(t0, t0 + 99 * H, t0 + 10 * H).mid, t0 + 10 * H);                       // a sighting after the removal is ignored
  assert.equal(removalMoment(t0 + 5 * H, t0, t0 + 10 * H).lo, t0 + 5 * H);                          // never before our first sighting
  // the owner's alarm in small: 34 flats seen at the day-6 walk, 6 found gone half an hour after it, last seen at day 1
  const first = t0 + 2 * H, alive = many(34, { days: (144 - 2) / 24, removed: false });
  const naive = kaplanMeier([...alive, ...many(6, { days: (144.5 - 2) / 24, removed: true })]);
  assert.equal(naive.steps[0].atRisk, 6); assert.equal(naive.steps[0].s, 0);                       // dated at the discovery: the curve dives to 0 on 6 flats
  const mid = (removalMoment(first, t0 + 24 * H, t0 + 144.5 * H).mid - first) / 864e5;
  const fair = kaplanMeier([...alive, ...many(6, { days: mid, removed: true })]);
  assert.equal(fair.steps[0].atRisk, 40); near(fair.steps[0].s, 0.85);
});
