// Time-to-removal statistics (pure module, shared with the tests).
// Each observation: {days: number >= 0, removed: boolean}. Listings still online are censored at `days`.

// Kaplan-Meier estimator. Returns {n, events, steps: [{t, s, atRisk, d}], median, maxT}.
// `median` is null when the curve never goes down to 50 % (not reached within the observation window).
// Delayed entry (left truncation): an observation may carry `entry`, its age when we started to watch it (a listing
// published 12 days before our first sighting has entry = 12 and days = its age at the end). It is in the risk set only
// between `entry` and `days`: we could not have seen it leave earlier, so it says nothing about the first 12 days.
// With delayed entries, a removal at an age where fewer than `minRisk` listings are watched is not applied (one
// removal among a handful of listings of that age would cut the curve by a fifth): it is counted in `events`, not
// in the curve.
// `supported`: the age up to which at least `minRisk` of THESE observations are watched at every age (axisBound). The
// curve of a group is read up to there and no further, however many flats the other groups have: beyond, one removal
// among a handful of flats moves the curve by tens of points (readAt gives null there, "pas mesurable").
// Each step carries `lo` and `hi`, its 95 % interval (Greenwood's variance on the log(-log) scale: it stays in 0..1).
// The same estimator as kaplan_meier in dash/market.py.
export const MIN_RISK = 20;
export function kaplanMeier(obs, { minRisk = MIN_RISK } = {}) {
  const data = obs.filter(o => Number.isFinite(o.days) && o.days >= 0).slice().sort((a, b) => a.days - b.days);
  const n = data.length, delayed = data.some(o => Number.isFinite(o.entry) && o.entry > 0);
  const steps = [];
  let s = 1, i = 0, events = 0, median = null, v = 0;
  while (i < n) {
    const t = data[i].days;
    let d = 0, c = 0, j = i;
    while (j < n && data[j].days === t) { if (data[j].removed) d++; else c++; j++; }
    let atRisk = n - i;
    if (delayed && d > 0) { atRisk = 0; for (let k = i; k < n; k++) if (!(data[k].entry >= t)) atRisk++; }
    if (d > 0 && delayed && atRisk < minRisk) events += d;
    else if (d > 0) {
      s *= 1 - d / atRisk;
      events += d;
      if (atRisk > d) v += d / (atRisk * (atRisk - d));
      const [lo, hi] = interval(s, v);
      steps.push({ t, s, atRisk, d, lo, hi });
      if (median === null && s <= 0.5) median = t;
    }
    i = j;
  }
  return { n, events, steps, median, maxT: n ? data[n - 1].days : 0, supported: axisBound(data, { minRisk }).supported };
}
function interval(s, v) {
  if (!(s > 0 && s < 1)) return [s, s];
  const w = Math.exp(1.96 * Math.sqrt(v) / Math.abs(Math.log(s)));
  return [s ** w, s ** (1 / w)];
}
// The curve at age t where it can be read: {s, lo, hi}; null beyond the age this curve supports.
export function readAt(km, t) {
  if (!(t >= 0 && t <= km.supported)) return null;
  let out = { s: 1, lo: 1, hi: 1 };
  for (const st of km.steps) { if (st.t <= t) out = { s: st.s, lo: st.lo, hi: st.hi }; else break; }
  return out;
}
// The median of a curve when it is reached where the curve can be read; null otherwise.
export const medianOf = km => (km.median != null && km.median <= km.supported ? km.median : null);
// When a removed flat left: somewhere between its last confirmed sighting and the moment its removal was found (an hour
// apart on a site read every hour, days on a site read through the owner's browser). {lo, hi, mid} in ms; `mid` is
// where the estimator places the removal. Dating it at `hi` counts the flat online during days nobody saw it, after
// the flats seen online at the same passage have stopped counting (they are censored at their last sighting).
export function removalMoment(firstSeen, lastSeen, removedAt) {
  const a = +firstSeen, hi = Math.max(a, +removedAt), lo = Math.min(Math.max(Number.isFinite(+lastSeen) && lastSeen != null ? +lastSeen : hi, a), hi);
  return { lo, hi, mid: lo + (hi - lo) / 2 };
}

// Value of the survival curve at day t.
export function survivalAt(km, t) {
  let s = 1;
  for (const st of km.steps) { if (st.t <= t) s = st.s; else break; }
  return s;
}

export const MIN_EVENTS_TOTAL = 10;   // under this number of removals: no curve at all
export const MIN_EVENTS_GROUP = 5;    // under this number of removals in a group: no curve for the group

// ---- the two clocks of an observation (see market.js, observations, and dash/market.py, clocked)
// A "publication date" more than 180 days before our first sighting is the date of the record, not of the flat's
// return on the market (dash/market.py, PUBLISHED_MAX_DAYS): it is not believed.
export const PUBLISHED_MAX_DAYS = 180;
export const AXIS_CAP_DAYS = 90;      // the time axis never goes further by default
// raw: [{seen, age, ageEntry, removed, initial, dated}]; seen = days watched by us (first sighting -> removal or last
// sighting), age / ageEntry = age of the listing at that moment / at our first sighting (dated initial stock only).
//   clock 'observed': the flats that appeared while watched, timed from their first sighting
//                     (withStock: the whole initial stock too, from our first sighting: durations too short);
//   clock 'age':      the same, plus the initial stock that has a plausible publication date, timed from that date
//                     and entering at the age it had when first seen (withStock: the rest of the stock too).
// Returns copies carrying {days, entry} for kaplanMeier.
export function clocked(raw, clock, withStock = false) {
  const out = [];
  for (const o of raw) {
    if (clock === 'age' && o.dated) out.push({ ...o, days: o.age, entry: o.ageEntry });
    else if (!o.initial || withStock) out.push({ ...o, days: o.seen, entry: undefined });
  }
  return out;
}
const lowerBound = (sorted, v) => { let lo = 0, hi = sorted.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid] < v) lo = mid + 1; else hi = mid; } return lo; };
const usable = obs => obs.filter(o => Number.isFinite(o.days) && o.days >= 0);
const entryOf = o => (Number.isFinite(o.entry) && o.entry > 0 ? o.entry : 0);
// How many observations are watched at age t (in the risk set: entry < t <= days), as kaplanMeier counts them.
export function atRisk(obs, t) { let n = 0; for (const o of usable(obs)) if (o.days >= t && !(entryOf(o) >= t)) n++; return n; }
// How far the time axis may go: {supported, window, full, days}.
//   supported: the age up to which at least minRisk observations are watched at EVERY age (0 when the very first ages
//              have fewer). With delayed entries the number watched goes up and down with the age: a later age that
//              has enough again (a batch of listings published the same day) does not carry the axis over the gap;
//   window: the longest time one observation was watched (days - entry), what stands in when `supported` is 0;
//   full: the oldest age reached (what "tout afficher" draws);  days: the default right end, never beyond `cap`.
// The same rule as axis_bound in dash/market.py.
export function axisBound(obs, { minRisk = MIN_RISK, cap = AXIS_CAP_DAYS } = {}) {
  const ok = usable(obs), n = ok.length;
  const ends = ok.map(o => o.days).sort((a, b) => a - b), entries = ok.map(entryOf).sort((a, b) => a - b);
  let supported = 0;
  for (const t of [...new Set([...ends, ...entries])].sort((a, b) => a - b)) {      // the number watched is constant between two of these ages
    if (!(t > 0)) continue;
    if ((n - lowerBound(ends, t)) - (n - lowerBound(entries, t)) < minRisk) break;
    supported = t;
  }
  const window = Math.max(0, ...ok.map(o => o.days - entryOf(o))), full = n ? ends[n - 1] : 0;
  return { supported, window, full, days: Math.min(cap, supported || window) };
}
// A site's publication date is believed when it is not more than maxDays before our first sighting of the listing.
export const plausiblePublished = (pub, firstSeen, maxDays = PUBLISHED_MAX_DAYS) => !!pub && !!firstSeen && (firstSeen - pub) / 864e5 <= maxDays;
