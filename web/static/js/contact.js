// Contact rating: the PURE part (no DOM, no network, no storage), shared by the page and by the tests (node --test).
// ONE rating out of 5 per flat, common to both profiles (either may set, change or clear it; the last write wins and
// says who and when).

const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const MAX_RATING = 5;

// ---- the rating of a flat = the freshest rating of its publications (so duplicates merge and survive a regrouping).
// ratings: {"source:source_id": {rating, profile, at}}. Returns {rating, profile, at} or null (not rated).
export function ratingOf(memberKeys, ratings) {
  let best = null;
  for (const k of memberKeys || []) {
    const r = ratings && ratings[k];
    if (!r || !(r.rating >= 1)) continue;
    if (!best || (r.at || '') > (best.at || '')) best = r;
  }
  return best ? { rating: Math.min(MAX_RATING, Math.round(best.rating)), profile: best.profile || null, at: best.at || null } : null;
}
// What a click on step n does: the current value clears, any other value sets.
export const nextRating = (current, n) => (n === current ? 0 : Math.max(0, Math.min(MAX_RATING, n)));
// Arrow keys inside the control: one step up or down, 0 (not rated) at the bottom.
export const stepRating = (current, delta) => Math.max(0, Math.min(MAX_RATING, (current || 0) + delta));

// "noté 4/5 par Chloé, hier" (the discreet line that makes a change by the other visible)
export function whenWords(at, now = new Date()) {
  const d = at ? new Date(at) : null;
  if (!d || isNaN(d)) return '';
  const day = x => Date.UTC(x.getFullYear(), x.getMonth(), x.getDate()) / 864e5, n = day(now) - day(d);
  if (n <= 0) return "aujourd'hui";
  if (n === 1) return 'hier';
  if (n < 7) return `il y a ${n} jours`;
  const p = v => String(v).padStart(2, '0');
  return `le ${p(d.getDate())}/${p(d.getMonth() + 1)}`;
}
export function ratedWords(r, name, now = new Date()) {
  if (!r || !(r.rating >= 1)) return 'pas encore notée';
  return [`noté ${r.rating}/${MAX_RATING}`, name ? `par ${name}` : null].filter(Boolean).join(' ') + (whenWords(r.at, now) ? `, ${whenWords(r.at, now)}` : '');
}
