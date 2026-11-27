// "Marché" tab, the pure part (no DOM): time buckets at three granularities, nearest point for the chart readout,
// score bands, and which categories of a breakdown are drawn. Shared by the page and by the tests (node --test).

import { t, locale } from './i18n.js';

// ---- nearest point: index of the value of a sorted array closest to v (the left one on a tie); -1 when empty
export function nearest(sorted, v) {
  if (!sorted.length) return -1;
  let lo = 0, hi = sorted.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (sorted[mid] <= v) lo = mid; else hi = mid; }
  return Math.abs(sorted[hi] - v) < Math.abs(v - sorted[lo]) ? hi : lo;
}

// ---- time series. events: [{t: ISO date, new, removed}] (one per minute with something seen, from api/market).
export const GRANS = [['run', t('series.gran.run')], ['hour', t('series.gran.hour')], ['day', t('series.gran.day')]];
export const RUN_GAP_MS = 20 * 60000;          // sightings less than 20 min apart belong to one collection run
export const CAPS = { run: 60, hour: 72, day: Infinity };     // how many of the latest points a chart shows
const parse = events => (events || []).map(e => ({ t: Date.parse(e.t), new: +e.new || 0, stock: +e.initial || 0, removed: +e.removed || 0 })).filter(e => Number.isFinite(e.t)).sort((a, b) => a.t - b.t);
const floorTo = (ms, gran) => { const d = new Date(ms); return gran === 'day' ? new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() : new Date(d.getFullYear(), d.getMonth(), d.getDate(), d.getHours()).getTime(); };
const next = (ms, gran) => { const d = new Date(ms); return gran === 'day' ? new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1).getTime() : ms + 3600000; };
// Points of the series: {x, t0, t1, new, stock, removed, online}. x places the point on the time axis (ms).
//   run:  one point per collection run, at the time of its last sighting; no point when nothing was collected;
//   hour, day: one point per hour / day of the browser's time zone, from the first sighting to `now`, empty ones included.
// `new`: flats that appeared while their source was watched; `stock`: initial stock discovered in the bucket (a source
// collected for the first time, a search made wider): online, but not an arrival. `online` is the number of flats
// online at the end of the bucket.
export function buckets(events, gran, now = Date.now()) {
  const ev = parse(events), out = [];
  if (!ev.length) return out;
  if (gran === 'run') {
    for (const e of ev) {
      const last = out[out.length - 1];
      if (last && e.t - last.t1 <= RUN_GAP_MS) { last.t1 = e.t; last.x = e.t; last.new += e.new; last.stock += e.stock; last.removed += e.removed; }
      else out.push({ x: e.t, t0: e.t, t1: e.t, new: e.new, stock: e.stock, removed: e.removed });
    }
  } else {
    const end = Math.max(+now, ev[ev.length - 1].t);
    let i = 0;
    for (let t0 = floorTo(ev[0].t, gran); t0 <= end; t0 = next(t0, gran)) {
      const b = { x: t0, t0, t1: next(t0, gran), new: 0, stock: 0, removed: 0 };
      for (; i < ev.length && ev[i].t < b.t1; i++) { b.new += ev[i].new; b.stock += ev[i].stock; b.removed += ev[i].removed; }
      out.push(b);
    }
  }
  let online = 0;
  for (const b of out) { online += b.new + b.stock - b.removed; b.online = online; }
  return out;
}
// The granularities worth offering: those with at least 3 points.
export function granularities(events, now = Date.now()) { return GRANS.map(g => g[0]).filter(g => buckets(events, g, now).length >= 3); }
// The finest reading that is still a curve: per day once there are two weeks of it, per hour before.
export function defaultGran(events, now = Date.now()) {
  const ok = granularities(events, now);
  return buckets(events, 'day', now).length >= 14 && ok.includes('day') ? 'day' : ok.includes('hour') ? 'hour' : ok[0] || null;
}
export const latest = (points, gran) => (points.length > CAPS[gran] ? points.slice(-CAPS[gran]) : points);
const p2 = n => String(n).padStart(2, '0');
const dmy = d => `${p2(d.getDate())}/${p2(d.getMonth() + 1)}/${d.getFullYear()}`, hm = d => `${p2(d.getHours())}:${p2(d.getMinutes())}`;
// Exact wording of a point, local time: "12/11/2026 à 14:08" (run), "12/11/2026, de 14:00 à 15:00" (hour), "12/11/2026" (day).
export function stampLabel(b, gran) {
  const d = new Date(b.t0);
  if (gran === 'day') return dmy(d);
  if (gran === 'hour') return t('series.stamp.hour', { date: dmy(d), from: hm(d), to: hm(new Date(b.t1)) });
  return t('series.stamp.run', { date: dmy(new Date(b.t1)), time: hm(new Date(b.t1)) });
}
// Axis tick: the day for days; the hour (with the day when the axis spans several) otherwise.
export function tickLabel(x, gran, multiDay) {
  const d = new Date(x), day = `${p2(d.getDate())}/${p2(d.getMonth() + 1)}`;
  if (gran === 'day') return day;
  const h = gran === 'hour' ? t('series.tickHour', { h: String(d.getHours()) }) : hm(d);
  return multiDay ? `${day} ${h}` : h;
}
export const spansDays = points => points.length > 1 && new Date(points[0].x).toDateString() !== new Date(points[points.length - 1].x).toDateString();

// ---- score bands: ten bands of 10 points, the last one holding 100
const bandLabel = i => t('series.band', { lo: String(i * 10), hi: String(i === 9 ? 100 : i * 10 + 9) });
export const SCORE_BANDS = Array.from({ length: 10 }, (_, i) => bandLabel(i));
export function scoreBand(score) {
  if (typeof score !== 'number' || !Number.isFinite(score)) return null;
  return SCORE_BANDS[Math.min(9, Math.max(0, Math.floor(score / 10)))];
}
// The stable key of a band (its lower bound, '0' ... '90'), the same in every language, and its label in the active
// language (read when called, not at import).
export const SCORE_BAND_KEYS = Object.freeze(Array.from({ length: 10 }, (_, i) => String(i * 10)));
export function scoreBandKey(score) {
  if (typeof score !== 'number' || !Number.isFinite(score)) return null;
  return SCORE_BAND_KEYS[Math.min(9, Math.max(0, Math.floor(score / 10)))];
}
export const scoreBandLabel = key => { const i = SCORE_BAND_KEYS.indexOf(key); return i >= 0 ? bandLabel(i) : key; };

// ---- categories of a breakdown: every one is listed; which ones get a curve is a choice kept as colour slots
// (slots[i] = key or null), so a category keeps its colour when others are added or removed.
// A category has a stable `key` (a band's lower bound, a price band's code, a site's code, a town as the data writes
// it) and a `name`, its label in the active language (`label(key)`, the key itself when no label is given). The
// choice is stored by key, never by name: switching the language must not lose it.
// stats: [{key, name, n, events}] -> sorted by number of flats (then name) unless `keys` fixes the categories and
// their order (bands keep their order).
export function categoryStats(obs, of, keys = null, label = null) {
  const named = k => ({ key: k, name: label ? label(k) : k, n: 0, events: 0 });
  const by = new Map((keys || []).map(k => [k, named(k)]));
  for (const o of obs) {
    const k = of(o); if (k == null) continue;
    if (!by.has(k)) { if (keys) continue; by.set(k, named(k)); }
    const s = by.get(k); s.n++; if (o.removed) s.events++;
  }
  const out = [...by.values()];
  return keys ? out : out.sort((a, b) => b.n - a.n || String(a.name).localeCompare(String(b.name), locale()));
}
// Default choice: the `max` categories with the most data among those reaching `min` observed removals.
export function defaultSlots(stats, { min, max, size }) {
  const pick = stats.filter(s => s.events >= min).sort((a, b) => b.n - a.n).slice(0, max).map(s => s.key);
  const keys = stats.map(s => s.key).filter(k => pick.includes(k));          // in the order of the table
  return Array.from({ length: size }, (_, i) => keys[i] ?? null);
}
// Ordered categories (score bands): the slot of a band is its rank, so the ramp always reads low -> high.
export const fixedSlots = (stats, shown) => stats.map(s => (shown.includes(s.key) ? s.key : null));
// Add or remove one category. Adding takes the first free slot; a full set is left as it is.
export function toggleSlot(slots, key) {
  const i = slots.indexOf(key), out = slots.slice();
  if (i >= 0) { out[i] = null; return out; }
  const free = out.indexOf(null);
  if (free >= 0) out[free] = key;
  return out;
}
// A stored choice made valid for today's categories (a city without any flat left is dropped).
export function repairSlots(slots, stats, size) {
  if (!Array.isArray(slots)) return null;
  const keys = new Set(stats.map(s => s.key)), seen = new Set();
  return Array.from({ length: size }, (_, i) => { const k = slots[i]; if (typeof k !== 'string' || !keys.has(k) || seen.has(k)) return null; seen.add(k); return k; });
}
// A choice stored by an older page, which kept the NAMES (the labels of the language of that day): an entry that is
// the name of one of today's categories becomes its key; a key stays; anything else (a name in the other language,
// a city without any flat left, junk) is kept as it is, and is simply never drawn. Not an array: null.
export function migrateStored(list, stats) {
  if (!Array.isArray(list)) return null;
  const keys = new Set(stats.map(s => s.key)), byName = new Map(stats.map(s => [s.name, s.key]));
  return list.map(v => (typeof v !== 'string' || keys.has(v) ? v : byName.has(v) ? byName.get(v) : v));
}
// The choices of the Market page, as kept in localStorage: an object { <breakdown id>: [keys or null] }; anything
// else read back (an older format, junk) counts as no choice.
export const storedChoices = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});

// The breakdowns of the survival card: how an observation gets the KEY of its category (`of`), and the name of a key
// in the active language (`nameOf`, read when called). `keys`: the fixed categories, in their order; null: as many as the data has.
export const CITY_UNKNOWN = '~unknown';
export const BREAKDOWNS = Object.freeze({
  all: { keys: ['all'], of: () => 'all', nameOf: () => t('market.dim.all.label') },
  score: { keys: SCORE_BAND_KEYS, of: o => scoreBandKey(o.g ? o.g.result.score : null), nameOf: scoreBandLabel },
  price: { keys: ['low', 'mid1', 'mid2', 'high', 'unknown'], nameOf: k => t(`market.price.${k}`),
    of: o => { const r = o.l.rent; return typeof r !== 'number' || !Number.isFinite(r) ? 'unknown' : r < 1200 ? 'low' : r < 1500 ? 'mid1' : r < 1800 ? 'mid2' : 'high'; } },
  city: { keys: null, of: o => o.l.city || CITY_UNKNOWN, nameOf: k => (k === CITY_UNKNOWN ? t('market.dim.city.unknown') : k) },
  source: { keys: null, of: o => o.site || o.l.source || null, nameOf: k => k },     // the page names a site: market.js
});

// ---- distribution of the global score per site
// Quantile of a sorted array, linear between the two nearest values (p in 0..1); null when empty.
export function quantile(sorted, p) {
  if (!sorted.length) return null;
  const i = (sorted.length - 1) * p, lo = Math.floor(i), hi = Math.ceil(i);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (i - lo);
}
// items: [{source, score, cut, incomplete, approx}] -> one entry per source, the best median first:
//   {source, n, cut, scored, bands: [10 counts, 0-9 ... 90-100], median, q1, q3, over70, incomplete, approx}
// A flat excluded by the hard cuts has no meaningful score: it is counted in `cut` (and in n), never in the bands,
// the quartiles or `over70` (number of scored flats at 70 or more). `approx`: how many of the n are placed at the centre of their commune; `incomplete`: how many of the n are known through
// an alert e-mail only.
export function scoreDistribution(items) {
  const by = new Map();
  for (const it of items) {
    if (!by.has(it.source)) by.set(it.source, { source: it.source, n: 0, cut: 0, incomplete: 0, approx: 0, scores: [] });
    const s = by.get(it.source);
    s.n++; if (it.incomplete) s.incomplete++; if (it.approx) s.approx++;
    if (it.cut || typeof it.score !== 'number' || !Number.isFinite(it.score)) s.cut++; else s.scores.push(it.score);
  }
  const out = [...by.values()].map(s => {
    const sc = s.scores.sort((a, b) => a - b), bands = Array(10).fill(0);
    for (const v of sc) bands[Math.min(9, Math.max(0, Math.floor(v / 10)))]++;
    return { source: s.source, n: s.n, cut: s.cut, scored: sc.length, bands, median: quantile(sc, 0.5), q1: quantile(sc, 0.25), q3: quantile(sc, 0.75), over70: sc.filter(v => v >= 70).length, incomplete: s.incomplete, approx: s.approx };
  });
  return out.sort((a, b) => (a.median == null) - (b.median == null) || b.median - a.median || (a.source < b.source ? -1 : 1));
}

// ---- axis of ages (survival curve): readable graduations whatever the range, from a few hours to months
const AGE_STEPS = [1 / 24, 2 / 24, 3 / 24, 6 / 24, 12 / 24, 1, 2, 5, 7, 10, 14, 30, 60, 90, 180, 365];
// Graduations from 0 to xMax (days), at most `n` intervals, on a round step (1 h ... 12 h, 1 j, 2 j, 5 j, 7 j ...).
export function ageTicks(xMax, n = 6) {
  if (!(xMax > 0)) return [0];
  let step = AGE_STEPS.find(s => xMax / s <= n);
  if (!step) { step = 365; while (xMax / step > n) step *= 2; }
  const out = [];
  for (let k = 0; k * step <= xMax + 1e-9; k++) out.push(Math.round(k * step * 24) / 24);
  return out;
}
// An age in days as text: "0", "6 h", "1 j", "1 j 12 h", "14 j" (hours shown under 10 days only).
export function ageLabel(x) {
  if (!(x > 0)) return '0';
  const hours = Math.round(x * 24), d = Math.floor(hours / 24), hh = hours - d * 24;
  if (!hours) return t('series.age.underHour');
  if (x >= 10 || !hh) return t('series.age.days', { d: String(x >= 10 ? Math.round(x) : d) });
  return d ? t('series.age.daysHours', { d: String(d), h: String(hh) }) : t('series.age.hours', { h: String(hh) });
}
// A length of observation in days as words: "38 heures", "2,5 jours", "12 jours".
export function spanLabel(days) {
  if (!(days >= 0)) return '?';
  if (days < 2) { const hh = Math.max(1, Math.round(days * 24)); return t('series.span.hours', { n: hh }); }
  return t('series.span.days', { n: days < 10 ? Math.round(days * 10) / 10 : Math.round(days) });
}
