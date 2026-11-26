// Cross-check of the lean list with the page's own code (run by tests/test_lean.py; node tests/lean_check.mjs file.json).
// Input: {legacy: [...slim listings], first: {answer of ?v=2}, rest: [...], hubs: {...}, formulas: [stored settings] | null}.
// 1. inflate(first + rest) + hubs is the slim list the page used to get, but for the trims the lean list documents;
// 2. grouped and scored with each formula, both give the same cards (members, order, score, cuts, publications text);
// 3. every flat of the second part is withdrawn, or excluded by the hard cuts of EVERY formula (the server's guess
//    is checked against scoring.js, which stays the only place where a cut is decided).
import fs from 'node:fs';

globalThis.Element ??= class {};
const { inflate, buildGroups, pubsText } = await import('../static/js/store.js');
const { DEFAULTS, mergeSettings, score, hardCuts } = await import('../static/js/scoring.js');
const { incompleteFlat, realPhotos } = await import('../static/js/filters.js');

const d = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const errors = [], err = m => { if (errors.length < 25) errors.push(m); };
const first = inflate(d.first).listings, rest = inflate({ shape: d.first.shape, listings: d.rest }).listings, all = [...first, ...rest];
for (const l of all) if (d.hubs[l.key] && l.paris) l.paris.hubs = d.hubs[l.key];
if (new Set(all.map(l => l.key)).size !== all.length) err('a listing is in both parts');
const byKey = new Map(all.map(l => [l.key, l]));
if (byKey.size !== d.legacy.length) err(`listings: ${byKey.size} lean, ${d.legacy.length} slim`);

// same value, a missing key and null being the same thing
const same = (a, b) => {
  if (a == null && b == null) return true;
  if (typeof a !== typeof b || a == null || b == null) return false;
  if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((x, i) => same(x, b[i]));
  if (typeof a === 'object') return [...new Set([...Object.keys(a), ...Object.keys(b)])].every(k => same(a[k], b[k]));
  return a === b;
};
const shown = new Map();                       // group -> the publication its card shows, when the server names exactly one
for (const l of d.legacy) if (l.dup_group && l.dup && l.dup.primary) shown.set(l.dup_group, shown.has(l.dup_group) ? null : l);
const tight = new Set(d.legacy.filter(l => l.layout && l.layout.living_fits_sofa === false).map(l => l.dup_group || l.key));      // flats whose sofa does not fit, for one publication at least
let trimmed = { photos: 0, thumbnail: 0, reason: 0, summary: 0, hubs: 0 };
for (const o of d.legacy) {
  const l = byKey.get(o.key); if (!l) { err(`${o.key}: missing`); continue; }
  const want = { ...o }; delete want.slim;
  if (o.photos.length > 3) { want.photos = o.photos.slice(0, 3); trimmed.photos++; }
  if (o.thumbnail_url && o.photos.length && !want.photos.includes(o.thumbnail_url)) { want.thumbnail_url = null; trimmed.thumbnail++; }
  if (o.layout && o.layout.living_reason && !tight.has(o.dup_group || o.key)) { want.layout = { ...o.layout, living_reason: null }; trimmed.reason++; }
  if (o.drive) { want.drive = { ...o.drive }; delete want.drive.method; delete want.drive.loc_basis; }
  const p = o.dup_group ? shown.get(o.dup_group) : null;
  if (p && p !== o && p.ai && p.ai.summary && o.ai) { want.ai = null; trimmed.summary++; }
  if (o.paris && o.paris.door && d.hubs[o.key]) trimmed.hubs++;
  if (o.paris && o.paris.door && d.first.hubs === 'lazy' && !d.hubs[o.key] && Object.keys(o.paris.hubs || {}).length) err(`${o.key}: hubs neither in the listing nor in the hubs part`);
  for (const k of new Set([...Object.keys(want), ...Object.keys(l)])) if (!same(want[k], l[k])) err(`${o.key}.${k}: ${JSON.stringify(l[k])} instead of ${JSON.stringify(want[k])}`);
  if (l.photo_count !== o.photo_count || l.photos.length !== Math.min(3, o.photos.length)) err(`${o.key}: photos ${l.photos.length} / ${l.photo_count}`);
}

const formulas = [mergeSettings(null), ...(d.formulas || []).map(f => mergeSettings(f))];
const G0 = buildGroups(d.legacy), G1 = buildGroups(all), g1 = new Map(G1.map(g => [g.key, g]));
if (G0.length !== G1.length) err(`groups: ${G1.length} lean, ${G0.length} slim`);
for (const a of G0) {
  const b = g1.get(a.key); if (!b) { err(`group ${a.key}: missing`); continue; }
  if (a.members.map(m => m.key).join() !== b.members.map(m => m.key).join()) err(`group ${a.key}: members ${b.members.map(m => m.key)} instead of ${a.members.map(m => m.key)}`);
  if (a.status !== b.status || a.code !== b.code || pubsText(a) !== pubsText(b) || (a.l.ai && a.l.ai.summary) !== (b.l.ai && b.l.ai.summary)) err(`group ${a.key}: card differs`);
  if (incompleteFlat(a) !== incompleteFlat(b) || (realPhotos(a.l).length > 0) !== (realPhotos(b.l).length > 0) || !!a.l.plan !== !!b.l.plan) err(`group ${a.key}: flags differ`);
  // the counter of the card: the real number of photos from the start. A merged gallery to come is counted by the
  // server (main + never compared); the slim list could say more while it held more of the publication's own photos
  // than the merged gallery has (one of them twice): the lean list says the gallery's own count at once.
  const total = g => (g.l.photos_more ? `${g.l.photo_main}+${g.l.photo_loose}+${g.l.photo_hidden}` : String(Math.max(g.l.photo_count || 0, g.l.photos.length)));
  if (a.l.photos[0] !== b.l.photos[0] || a.l.photos_more !== b.l.photos_more || total(a) !== total(b)) err(`group ${a.key}: first photo or count differs`);
  if (b.l.photos_more ? b.l.photos_rest !== 0 || (!b.l.photo_loose && b.l.photo_count !== Math.max(b.l.photo_main, b.l.photos.length)) : b.l.photos_rest !== Math.max(0, (b.l.photo_count || 0) - b.l.photos.length)) err(`group ${a.key}: photos left to fetch`);
  for (const [i, s] of formulas.entries()) {
    const ra = score(a.l, s), rb = score(b.l, s);
    if (ra.score !== rb.score || ra.cuts.join('|') !== rb.cuts.join('|') || ra.flags.join('|') !== rb.flags.join('|')) err(`group ${a.key}, formula ${i}: ${rb.score} [${rb.cuts}] instead of ${ra.score} [${ra.cuts}]`);
    // the words of the score breakdown (shown in the detail, which keeps the result scored on the list); the one
    // text the list no longer carries is the reason of a sofa that fits or is unknown: the detail and the comparison
    // read it on the full listing (cards.js, compare.js)
    for (const k of Object.keys(ra.subs)) if (ra.subs[k].raw !== rb.subs[k].raw || ra.subs[k].sub !== rb.subs[k].sub) err(`group ${a.key}, formula ${i}: ${k} « ${rb.subs[k].raw} » instead of « ${ra.subs[k].raw} »`);
    const notes = r => (r.subs.layout.checks || []).map(c => (c.key === 'sofa' && c.state !== false ? String(c.note || '').split(', ')[0].replace(/^(?!\d+ m²$).*$/, '') : c.note || '')).join('|');
    if (notes(ra) !== notes(rb)) err(`group ${a.key}, formula ${i}: layout notes « ${notes(rb)} » instead of « ${notes(ra)} »`);
  }
}
// the second part: whole flats, withdrawn or excluded for every stored formula
const late = new Set(rest.map(l => l.key));
let cut = 0, removed = 0;
for (const g of G1) {
  const n = g.members.filter(m => late.has(m.key)).length;
  if (!n) continue;
  if (n !== g.members.length) { err(`group ${g.key}: split between the two parts`); continue; }
  if (g.status === 'removed') { removed++; continue; }
  if (!d.formulas || !d.formulas.length) { err(`group ${g.key}: deferred without a stored formula`); continue; }
  const free = (d.formulas || []).findIndex(f => !hardCuts(g.l, mergeSettings(f)).cuts.length);
  if (free >= 0) err(`group ${g.key}: deferred, but formula ${free} does not exclude it`); else cut++;
}
console.log(JSON.stringify({ ok: !errors.length, listings: all.length, groups: G1.length, first: first.length, rest: rest.length, deferred: { removed, cut }, trimmed, errors }));
process.exit(errors.length ? 1 : 0);
