// Contact rating (static/js/contact.js) and its place in the filters and sorts (static/js/filters.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { ratingOf, nextRating, stepRating, whenWords, ratedWords, MAX_RATING } from '../static/js/contact.js';
import { VALUES, RANGES, SORTS, sortGroups, passes, defaultView, sanitizeView, setBound, activeFilters, sortNote, dirWords } from '../static/js/filters.js';

test('the rating of a flat is the freshest rating of its publications; none: null', () => {
  const ratings = { 'a:1': { rating: 2, profile: 'p1', at: '2026-11-10T10:00:00Z' }, 'b:9': { rating: 5, profile: 'p2', at: '2026-11-12T10:00:00Z' }, 'c:3': { rating: 0, profile: 'p1', at: '2026-11-15T10:00:00Z' } };
  assert.deepEqual(ratingOf(['a:1', 'b:9'], ratings), { rating: 5, profile: 'p2', at: '2026-11-12T10:00:00Z' });
  assert.deepEqual(ratingOf(['a:1'], ratings), { rating: 2, profile: 'p1', at: '2026-11-10T10:00:00Z' });
  assert.equal(ratingOf(['c:3', 'z:0'], ratings), null);          // 0 = not rated, unknown key
  assert.equal(ratingOf(['a:1'], {}), null);
  assert.equal(ratingOf([], ratings), null);
  assert.equal(ratingOf(['a:1'], null), null);
  assert.equal(ratingOf(['x'], { x: { rating: 9, at: 't' } }).rating, MAX_RATING);
});

test('a click on the current value clears, on another sets; arrows step between 0 and 5', () => {
  assert.equal(nextRating(0, 3), 3);
  assert.equal(nextRating(3, 3), 0);
  assert.equal(nextRating(3, 5), 5);
  assert.equal(stepRating(0, 1), 1);
  assert.equal(stepRating(0, -1), 0);
  assert.equal(stepRating(5, 1), 5);
  assert.equal(stepRating(1, -1), 0);
  assert.equal(stepRating(null, 1), 1);
});

test('who rated and when, in plain words', () => {
  const now = new Date(2026, 10, 18, 9, 0);
  assert.equal(whenWords(new Date(2026, 10, 18, 1, 0).toISOString(), now), "aujourd'hui");
  assert.equal(whenWords(new Date(2026, 10, 17, 23, 0).toISOString(), now), 'hier');
  assert.equal(whenWords(new Date(2026, 10, 15, 12, 0).toISOString(), now), 'il y a 3 jours');
  assert.equal(whenWords(new Date(2026, 10, 2, 12, 0).toISOString(), now), 'le 02/11');
  assert.equal(whenWords(null, now), '');
  assert.equal(ratedWords({ rating: 4, profile: 'p1', at: new Date(2026, 10, 17, 12, 0).toISOString() }, 'Chloé', now), 'noté 4/5 par Chloé, hier');
  assert.equal(ratedWords({ rating: 2, profile: null, at: null }, null, now), 'noté 2/5');
  assert.equal(ratedWords(null, 'Chloé', now), 'pas encore notée');
});

const flat = (key, score, rating) => ({ key, l: { city: 'X' }, members: [{ source: 's' }], status: 'active', result: { score, cut: false }, rating });
const ctx = { settings: undefined, now: new Date(), stateOf: () => ({ status: 'nouveau', favourite: false }), ratingOf: g => g.rating };

test('sort by « Note »: best first, unrated last in both directions, ties by score', () => {
  const list = [flat('a', 50, null), flat('b', 40, 5), flat('c', 90, 3), flat('d', 60, 5), flat('e', 99, 0)];
  assert.ok(SORTS.some(s => s.key === 'rating' && s.dir === 'desc'));
  assert.deepEqual(sortGroups(list, { key: 'rating', dir: 'desc' }, ctx).map(g => g.key), ['d', 'b', 'c', 'e', 'a']);
  assert.deepEqual(sortGroups(list, { key: 'rating', dir: 'asc' }, ctx).map(g => g.key), ['c', 'd', 'b', 'e', 'a']);
  assert.equal(VALUES.rating(flat('z', 1, 4), {}), null);            // a context that knows no rating: unknown, never an error
  assert.equal(sortNote('rating', list[1], ctx), 'Note de contact : 5 sur 5');
  assert.equal(sortNote('rating', list[0], ctx), 'Note de contact : pas encore notée');
  assert.equal(dirWords('rating', 'desc'), 'du mieux noté au moins bien noté');
});

test('filter « Note minimale »: an unrated flat never passes; chip in words; kept by sanitizeView', () => {
  const v = defaultView();
  assert.ok(passes(flat('a', 50, null), v, ctx));
  setBound(v, 'rating', 'min', 3);
  assert.equal(v.ranges.rating.unk, false);
  assert.ok(!passes(flat('a', 50, null), v, ctx));
  assert.ok(!passes(flat('b', 50, 2), v, ctx));
  assert.ok(passes(flat('c', 50, 3), v, ctx) && passes(flat('d', 50, 5), v, ctx));
  assert.deepEqual(activeFilters(v).map(f => f.label), ['Note 3 sur 5 ou plus']);
  const kept = sanitizeView(JSON.parse(JSON.stringify(v)));
  assert.deepEqual(kept.ranges.rating, { min: 3, unk: false });
  assert.equal(sanitizeView({ ranges: { rating: { min: 9 } } }).ranges.rating.min, 5);
  assert.equal(sanitizeView({ sort: { key: 'rating', dir: 'desc' } }).sort.key, 'rating');
  const r = RANGES.find(x => x.id === 'rating');
  assert.equal(r.chip({ min: 5 }), 'Note 5 sur 5');
});
