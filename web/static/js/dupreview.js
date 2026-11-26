// "Doublons à vérifier": the owners confirm or reject the pairs of publications the duplicate detection is not sure
// about (api/dups/*, dash/dups.py; rule and tables in app/SCHEMA.md, "Review of the doubtful pairs").
// A view of its own behind #doublons (not a primary tab): this module draws it, adds its entry to the footer and a
// discreet counter to the header, and gives the cards their two actions (dupReportButton, dupSplitButton).
// Every text shown comes from listings or from the server: it is set with textContent (h()), never as markup.
import { h, isNum, fmt0, fmt1, euro, parseDate, dateFmt, ago, sourceName } from './util.js';
import { S, api, on, emit, refreshData, buildGroups, rescore, profileName, floorName, canWrite } from './store.js';
import { toast, openGallery, closeSheet } from './ui.js';
import * as deal from './deal.js';

// ------------------------------------------------------------------------------------------------ pure helpers
export const CLASS_ORDER = { uncertain: 0, near_miss: 1, probable: 2 };
export const caseId = c => `${c.a.id}-${c.b.id}`;

// Review order: the pairs that touch a flat still online and passing the cuts first, then the other online ones,
// then the withdrawn ones; inside, the uncertain groupings, then the near misses, then the probable groupings;
// inside a class the server's review score (highest first), then the oldest question.
// info(key) -> { pass, online } of the flat that holds the listing `key` (unknown key: neither).
export function orderCases(cases, info) {
  const impact = c => { const a = info(c.a.key) || {}, b = info(c.b.key) || {}; return (a.pass || b.pass) ? 0 : (a.online || b.online) ? 1 : 2; };
  return cases.map((c, i) => ({ c, i, k: impact(c) }))
    .sort((x, y) => x.k - y.k || (CLASS_ORDER[x.c.class] ?? 9) - (CLASS_ORDER[y.c.class] ?? 9) || (y.c.score || 0) - (x.c.score || 0)
      || String(x.c.created_at || '').localeCompare(String(y.c.created_at || '')) || x.i - y.i)
    .map(x => x.c);
}

// Word diff of two descriptions: [{ text, common }] for each side. Words are compared without case, accents nor
// punctuation; the text given back is the original one, cut into runs. Longest common subsequence, capped.
const DIFF_MAX = 700;
const wordKey = w => w.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
function words(text) {
  const out = [];
  for (const m of String(text || '').matchAll(/\S+\s*/g)) out.push({ raw: m[0], key: wordKey(m[0]) });
  return out;
}
function runs(ws, flags) {
  const out = [];
  ws.forEach((w, i) => {
    const last = out[out.length - 1], common = w.key || !last ? !!flags[i] : last.common;       // a lone ":" or "-" follows the word before it
    if (last && last.common === common) last.text += w.raw; else out.push({ text: w.raw, common });
  });
  return out;
}
export function diffWords(a, b) {
  const wa = words(a), wb = words(b), n = Math.min(wa.length, DIFF_MAX), m = Math.min(wb.length, DIFF_MAX);
  const fa = new Array(wa.length).fill(false), fb = new Array(wb.length).fill(false);
  if (n && m) {
    const w = m + 1, t = new Uint16Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
      t[i * w + j] = wa[i].key && wa[i].key === wb[j].key ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j], t[i * w + j + 1]);
    }
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (wa[i].key && wa[i].key === wb[j].key) { fa[i++] = true; fb[j++] = true; }
      else if (t[(i + 1) * w + j] >= t[i * w + j + 1]) i++; else j++;
    }
  }
  const share = fl => (fl.length ? fl.filter(Boolean).length / fl.length : 0);
  return { a: runs(wa, fa), b: runs(wb, fb), shareA: share(fa), shareB: share(fb), truncated: wa.length > DIFF_MAX || wb.length > DIFF_MAX };
}

const nb = v => (Number.isInteger(v) ? fmt0(v) : fmt1(v));
const two = (x, y, f) => `${f(x)} et ${f(y)}`;
// "Ce qui concorde / ce qui diffère", from the evidence of the server (`facts`, photos in common, description
// similarity). { same: [text], diff: [text], unknown: [text] }; nothing is said about what neither side states.
export function compareFacts(c) {
  const f = c.facts || {}, same = [], diff = [], unknown = [];
  const pair = k => (Array.isArray(f[k]) ? f[k] : [null, null]);
  if (f.same_commune === true) same.push('Même commune');
  else if (f.same_commune === false) diff.push(`Communes différentes${isNum(f.distance_m) ? `, positions à ${fmt0(f.distance_m)} m l'une de l'autre` : ''}`);
  const [sa, sb] = pair('surface');
  if (isNum(sa) && isNum(sb)) {
    const d = Math.abs(sa - sb);
    if (d <= 0.05) same.push(`Même surface (${nb(sa)} m²)`);
    else (d <= Math.max(1.5, 0.02 * Math.max(sa, sb)) ? same : diff).push(`Surfaces ${d <= Math.max(1.5, 0.02 * Math.max(sa, sb)) ? 'proches' : 'différentes'} (${two(sa, sb, nb)} m²)`);
  } else if (isNum(sa) || isNum(sb)) unknown.push("Surface inconnue d'un côté");
  const [pa, pb] = pair('rooms');
  if (isNum(pa) && isNum(pb)) (pa === pb ? same : diff).push(pa === pb ? `Même nombre de pièces (${pa})` : `Nombre de pièces différent (${pa} et ${pb})`);
  const [ea, eb] = pair('floor');
  if (isNum(ea) && isNum(eb)) (ea === eb ? same : diff).push(ea === eb ? `Même étage (${floorName(ea)})` : `Étages différents (${two(ea, eb, floorName)})`);
  else if (isNum(ea) || isNum(eb)) unknown.push(`Étage connu d'un seul côté (${floorName(isNum(ea) ? ea : eb)})`);
  const [ra, rb] = pair('rent'), pd = deal.pubDiff(c.a || {}, c.b || {}), W = deal.WORDS.buy;
  // two publications of a sale: their prices (the sides carry them), in the words of a sale
  if (pd.kind === 'buy') {
    if (pd.gap == null) { if (isNum((c.a || {}).price) || isNum((c.b || {}).price)) unknown.push("Prix inconnu d'un côté"); }
    else if (Math.abs(pd.gap) <= 1) same.push(`${W.samePubs} (${euro(c.a.price)})`);
    else diff.push(`${W.diffPubs} : ${two(c.a.price, c.b.price, euro)}, soit ${euro(Math.abs(pd.gap))} d'écart`);
  } else if (isNum(ra) && isNum(rb)) {
    const gap = Math.abs(ra - rb);
    if (gap <= 1) same.push(`Même loyer (${euro(ra)})`);
    else diff.push(`Loyers différents : ${two(ra, rb, euro)}, soit ${euro(gap)} d'écart`);
  } else if (isNum(ra) || isNum(rb)) unknown.push("Loyer inconnu d'un côté");
  const [fa, fb] = pair('reference');
  if (f.reference_match === true) same.push(`Même référence (${fa})`);
  else if (fa && fb) diff.push(`Références différentes (${fa} et ${fb})`);
  const [ga, gb] = pair('agency');
  if (ga && gb) (ga.trim().toLowerCase() === gb.trim().toLowerCase() ? same : diff).push(ga.trim().toLowerCase() === gb.trim().toLowerCase() ? `Même agence (${ga.trim()})` : 'Agences différentes');
  const n = c.n_photos, [na, nb_] = pair('photos');
  if (n > 0) same.push(n > 1 ? `${n} photos identiques` : 'Une photo identique');
  else if (na > 0 && nb_ > 0) diff.push(`Aucune photo commune (${na} et ${nb_} photos comparées)`);
  else if (Array.isArray(f.photos)) unknown.push('Photos non comparables : au moins une annonce sans photo exploitable');
  const sim = c.desc_sim;
  if (isNum(sim)) (sim >= 0.6 ? same : diff).push(`Descriptions ${sim >= 0.85 ? 'presque identiques' : sim >= 0.6 ? 'proches' : 'différentes'} (${Math.round(sim * 100)} % en commun)`);
  else if (Array.isArray(f.photos)) unknown.push('Descriptions non comparables : texte absent ou trop court');
  const ph = pair('placeholder');
  if (ph[0] || ph[1]) unknown.push(ph[0] && ph[1] ? 'Les deux annonces ne sont connues que par une alerte e-mail' : "Une des annonces n'est connue que par une alerte e-mail");
  return { same, diff, unknown };
}

const RULES = {
  'description:identical': 'Regroupées sur leur description, identique ; aucune photo à comparer.',
  description: 'Regroupées sur des descriptions très proches seulement ; aucune photo à comparer.',
  'photo+text': 'Regroupées sur une seule photo commune et des descriptions proches.',
  'photos:few': 'Regroupées sur deux photos communes, sans texte qui le confirme.',
  'new-reference': "Regroupées : même annonceur, même étage, mais deux références. Ce peut être une republication, ou deux logements du même palier.",
  'cross-commune': "Regroupées alors que les deux annonces n'indiquent pas la même commune.",
  'reference:cross-commune': "Regroupées sur la même référence, alors que les communes indiquées diffèrent.",
  'placeholder:picture': "L'alerte e-mail montre une photo de cette annonce.",
  facts: 'Même commune, même surface, loyers presque égaux, mais ni photo ni texte en commun pour le prouver.',
  'placeholder:facts': "Une annonce connue par une alerte e-mail seulement, avec les mêmes caractéristiques que l'autre.",
  'text:similar': 'Descriptions proches, mais aucune photo commune.',
  'photo:one': 'Une seule photo commune : pas assez pour regrouper.',
  'veto:reference': "Mêmes photos ou même texte, mais un annonceur, deux références et un étage inconnu : tenues pour deux logements.",
  'lots:same-floor': 'Mêmes photos ou même texte, deux numéros de lot au même étage : tenues pour deux lots.',
  'chain-guard': "La preuve existe, mais une autre annonce du groupe ne peut pas être ce logement.",
};
export const ruleText = c => RULES[c.rule || c.rule_at] || '';
export const standText = c => (c.merged === 'same' ? 'Aujourd\'hui regroupées sur une carte' : c.merged === 'lots' ? 'Aujourd\'hui regroupées comme lots jumeaux' : c.merged === 'apart' ? 'Aujourd\'hui sur deux cartes' : '');
export const DECISION_LABELS = { same: 'Même appartement', lots: 'Lots jumeaux', different: 'Différents' };
// Short code typed or pasted ("a/k3f9zq", a full short link, "#a:k3f9zq" or the code alone) -> the code, else null.
export function codeOf(text) {
  const m = String(text || '').trim().toLowerCase().match(/(?:^|[/#])a[/:]([a-z0-9]{4,16})\/?$/) || String(text || '').trim().toLowerCase().match(/^([a-z0-9]{6,8})$/);
  return m ? m[1] : null;
}

// ------------------------------------------------------------------------------------------------ state
const V = { available: null, counts: null, pending: [], decided: [], tab: 'pending', withProbable: false, index: 0, skipped: new Set(),
  undo: null, loading: false, loaded: false, error: null, full: new Map(), seq: 0, focusCase: null, busy: false,
  // speed: complete listings of the cases to come (key -> side), decisions being saved, what the list must learn on leaving
  sides: new Map(), asking: new Map(), chain: Promise.resolve(), inflight: new Set(), dirty: new Map(), reload: false, onlyClaude: false, timing: {} };
const $ = id => document.getElementById(id);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const send = (method, path, body) => api(path, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
const isOpen = () => document.body.classList.contains('view-dups');
const flatInfo = key => { const g = S.byKey.get(key); return g ? { pass: g.status !== 'removed' && !!g.result && !g.result.cut, online: g.status !== 'removed' } : null; };
const listingOf = key => { const g = S.byKey.get(key); return g ? g.members.find(m => m.key === key) || null : null; };

function queue() {
  // archived: both listings removed long ago; shown only on demand, after everything else
  const live = orderCases(V.pending.filter(c => !c.archived && (V.withProbable || c.class !== 'probable')), flatInfo);
  const list = V.withArchived ? [...live, ...orderCases(V.pending.filter(c => c.archived), flatInfo)] : live;
  return [...list.filter(c => !V.skipped.has(caseId(c))), ...list.filter(c => V.skipped.has(caseId(c)))];
}

async function fetchAll(state) {
  let out = [], counts = null;
  for (let offset = 0; ; offset += 200) {
    const r = await api(`api/dups/cases?state=${state}&offset=${offset}&limit=200`);
    out = out.concat(r.cases); counts = r.counts;
    if (out.length >= r.total || !r.cases.length) break;
  }
  return { cases: out, counts };
}
async function loadCases() {
  const seq = ++V.seq;
  V.loading = true;
  try {
    const [p, d] = await Promise.all([fetchAll('pending'), fetchAll('decided')]);
    if (seq !== V.seq) return;
    V.pending = p.cases; V.decided = d.cases; V.counts = p.counts; V.error = null; V.loaded = true;
  } catch (e) { if (seq === V.seq) V.error = e.message; }
  if (seq === V.seq) { V.loading = false; badge(); }
}
async function loadCount() {
  try { V.counts = await api('api/dups/count'); V.available = V.counts.db !== false; }
  catch (e) { if (e.status === 404) V.available = false; }        // server not restarted yet: the page stays as it was
  document.body.classList.toggle('dups-on', V.available === true);
  badge();
}
// One listing as the page shows it ("side"): from api/dups/sides (read straight from the database, a few ms), or,
// on a server that does not have it yet, from the detail endpoint (slow when the server re-reads its whole list).
const sideFromListing = l => (l ? { ...l, photos: ((l.photos || []).length ? l.photos : (safeUrl(l.thumbnail_url) ? [l.thumbnail_url] : [])).map(u => ({ src: u, thumb: null, match: u })) } : null);
async function ensureSides(keys) {
  const need = [...new Set(keys)].filter(k => !V.sides.has(k) && !V.asking.has(k));
  if (need.length) {
    const job = (async () => {
      let got = null;
      if (V.noSides !== true) {
        try { got = (await api(`api/dups/sides?keys=${encodeURIComponent(need.join('|'))}`)).sides; }
        catch (e) { if (e.status === 404) V.noSides = true; }
      }
      for (const k of need) {
        let side = got ? got[k] : undefined;
        if (side === undefined) { try { side = sideFromListing(await api(`api/listing?key=${encodeURIComponent(k)}`)); } catch { side = sideFromListing(listingOf(k)); } }
        V.sides.set(k, side || null); V.asking.delete(k);
      }
      if (V.sides.size > 400) for (const k of [...V.sides.keys()].slice(0, 100)) V.sides.delete(k);
    })();
    for (const k of need) V.asking.set(k, job);
  }
  await Promise.all(keys.map(k => V.asking.get(k)).filter(Boolean));
}
// Photos of one side for a case: the ones the two publications share first (same order on both sides), then the others.
function photosFor(side, matched) {
  const all = (side && side.photos) || [], used = new Set(), out = [];
  for (const m of matched) { const p = all.find(x => x.match === m || x.src === m) || { src: m, thumb: null, match: m }; if (!used.has(p.src)) { used.add(p.src); out.push({ ...p, same: true }); } }
  for (const p of all) if (!used.has(p.src)) { used.add(p.src); out.push(p); }
  return out;
}
const matchedOf = (c, n) => ((c.facts || {}).photo_pairs || []).filter(p => Array.isArray(p) && p[0] && p[1]).map(p => p[n]);
// The next cases are made ready while the current one is read: their listings, and their first pictures (small
// local copies when the server has them), decoded off screen.
const PRELOAD = 3, warmed = new Set();
function warm(src) {
  if (!src || warmed.has(src)) return;
  warmed.add(src);
  const img = new Image(); img.decoding = 'async'; img.referrerPolicy = 'no-referrer'; img.src = src;
  if (img.decode) img.decode().catch(() => {});
  if (warmed.size > 600) warmed.clear();
}
async function preload(list, from) {
  const next = list.slice(from, from + 1 + PRELOAD);
  await ensureSides(next.flatMap(c => [c.a.key, c.b.key]));
  for (const c of next) for (const [side, n] of [[c.a, 0], [c.b, 1]]) {
    const ph = photosFor(V.sides.get(side.key), matchedOf(c, n));
    if (ph[0]) warm(ph[0].thumb || ph[0].src);
  }
}
// A decision answers with the new group of every listing it touched: the cards regroup at once, without waiting for
// the whole list to be read again (several seconds on the real database). False when the server did not say.
function applyGroups(changed) {
  if (!Array.isArray(changed) || !S.loaded) return false;
  const by = new Map(changed.map(c => [c.key, c]));
  for (const l of S.listings) { const c = by.get(l.key); if (c) { l.dup_group = c.dup_group; l.dup = c.dup; if ('photo_count_merged' in c) for (const f of ['photo_count_merged', 'photo_count_main', 'photo_count_hidden']) l[f] = c[f]; } }
  S.groups = buildGroups(S.listings);
  S.byKey = new Map(S.groups.map(g => [g.key, g])); S.byCode = new Map();          // as store.js indexes them
  for (const g of S.groups) for (const m of g.members) { if (m.code) S.byCode.set(m.code, g); S.byKey.set(m.key, S.byKey.get(m.key) || g); }
  rescore();
  emit('state', { key: '' });                                                    // the list, the favourites and the map redraw
  return true;
}
// Fallback: the list of flats reloaded from the server.
async function refreshList() {
  if (!S.loaded) return;
  try {
    const fresh = new Set(S.freshKeys), r = await refreshData();
    for (const k of r.added) if (!fresh.has(k)) S.freshKeys.delete(k);      // a flat regrouped or split is not a new listing
    emit('state', { key: '' });                                           // the list, the favourites and the map redraw
  } catch { /* the periodic reload will do it */ }
}

// ------------------------------------------------------------------------------------------------ decisions
// A viewer (or a page read with a token) reviews nothing: the server takes the author from the session.
function needProfile() {
  if (canWrite()) return true;
  emit('error', 'Accès en lecture seule : les décisions sur les doublons sont réservées aux membres du foyer.');
  return false;
}
function outcomeToast(r, text, undo) {
  const o = r.outcome || {};
  if (o.reason === 'conflict') toast("Décision enregistrée, mais elle contredit des décisions plus récentes : elle n'est pas appliquée. Voyez « Déjà tranchés ».", { error: true, ms: 9000 });
  else if (o.reason === 'disabled') toast("Décision enregistrée. Le regroupement est en pause côté collecte : elle s'appliquera à sa reprise.", { ms: 9000 });
  else toast(text, undo ? { action: 'Annuler', onAction: undo, ms: 9000 } : {});
}
const DONE = { same: 'Regroupées : une seule carte.', lots: 'Regroupées comme lots jumeaux.', different: 'Séparées : deux cartes.' };
// What the list of flats must learn from a decision. During a review nothing is redrawn behind the page: the changes
// are kept and applied once, on leaving (never a reload of the whole list while reviewing).
function noteGroups(all) {
  if (all.length !== 1 || !Array.isArray(all[0].changed)) { V.reload = true; return; }
  for (const c of all[0].changed) V.dirty.set(c.key, c);
}
function flushGroups() {
  if (V.reload) refreshList();
  else if (V.dirty.size) applyGroups([...V.dirty.values()]);
  V.reload = false; V.dirty.clear();
}
async function afterWrite(r) {
  const all = (Array.isArray(r) ? r : [r]).filter(Boolean), last = all[all.length - 1];
  if (last && last.counts) { V.counts = last.counts; badge(); }
  noteGroups(all);
  if (!isOpen()) flushGroups();
  if (V.loaded || isOpen()) await loadCases();
  if (isOpen()) render();
}
// The answers of the review are optimistic: the next case is shown at once, the save goes on behind, one at a time.
// A save that fails puts the case back and says so.
function decideFast(c, decision, note) {
  if (!needProfile()) return;
  const id = caseId(c), by = S.me;
  V.pending = V.pending.filter(x => caseId(x) !== id); V.skipped.delete(id); V.inflight.add(id);
  const shown = { ...c, id: null, decision, decided_by: by, decided_at: new Date().toISOString(), note: note || null, class_at: c.class, rule_at: c.rule, state: 'applied', against: [] };
  V.decided = [shown, ...V.decided];
  const count = d => { if (!V.counts) return; V.counts = { ...V.counts, decided: Math.max(0, V.counts.decided + d), [c.class]: Math.max(0, (V.counts[c.class] || 0) - d) }; if (c.class !== 'probable') V.counts.to_review = Math.max(0, V.counts.to_review - d); };
  count(1);
  const saved = V.chain.then(() => send('POST', 'api/dups/decisions', { a: c.a.key, b: c.b.key, decision, note: note || null }));
  V.undo = { label: DECISION_LABELS[decision], focus: `${c.a.key}|${c.b.key}`, run: async () => { const r = await saved; return api(`api/dups/decisions/${r.decisions[0].id}`, { method: 'DELETE' }); } };
  V.chain = saved.then(r => {
    V.inflight.delete(id); shown.id = r.decisions[0].id;
    noteGroups([r]);
    const o = r.outcome || {};
    if (o.reason === 'conflict' || o.reason === 'disabled') outcomeToast(r, '');
    if (!V.inflight.size) { V.counts = r.counts; reconcile(); }
  }, e => {
    V.inflight.delete(id);
    V.decided = V.decided.filter(x => x !== shown); V.pending = [c, ...V.pending]; count(-1);
    if (V.undo && V.undo.focus === `${c.a.key}|${c.b.key}`) V.undo = null;
    V.focusCase = `${c.a.key}|${c.b.key}`;
    toast(e && e.status === 503 ? "La base est occupée par la collecte : la décision n'a pas été enregistrée, le cas est revenu dans la file." : "La décision n'a pas pu être enregistrée : le cas est revenu dans la file.", { error: true, ms: 9000 });
    if (isOpen()) { reconcile(); render(); }
  });
  toast(DONE[decision], { action: 'Annuler', onAction: undoLast, ms: 5000 });
  render();
  window.scrollTo({ top: 0, behavior: 'auto' });
}
// The queue as the server sees it, fetched behind; the case on screen stays as it is unless it is gone.
async function reconcile() {
  const seq = ++V.seq;
  try {
    const [p, d] = await Promise.all([fetchAll('pending'), fetchAll('decided')]);
    if (seq !== V.seq || V.inflight.size) return;
    const before = isOpen() && V.tab === 'pending' ? queue()[V.index] : null;
    V.pending = p.cases; V.decided = d.cases; V.counts = p.counts; badge();
    if (!isOpen()) return;
    if (V.tab !== 'pending') { if (!V.review) render(); return; }
    const list = queue(), at = before ? list.findIndex(x => caseId(x) === caseId(before)) : -1;
    if (at >= 0) { V.index = at; syncHead(list); preload(list, at); } else render();
  } catch { /* the next decision or visit will */ }
}
function syncHead(list) {
  const pos = $('dr-pos-text'), c = V.counts || {};
  if (pos) pos.textContent = `Cas ${V.index + 1} sur ${list.length}`;
  if ($('dr-tab-pending')) $('dr-tab-pending').textContent = `À vérifier (${c.to_review})`;
  if ($('dr-tab-decided')) $('dr-tab-decided').textContent = `Déjà tranchés (${c.decided})`;
}
// Decide a pair. `previous`: the decision it replaces (undo puts it back), else undo deletes the new one.
export async function decidePair(aKey, bKey, decision, note, { previous = null, quiet = false } = {}) {
  if (!needProfile() || V.busy) return null;
  V.busy = true;
  try {
    const r = await send('POST', 'api/dups/decisions', { a: aKey, b: bKey, decision, note: note || null });
    const d = r.decisions[0];
    V.undo = { label: DECISION_LABELS[decision], run: () => (previous ? send('PUT', `api/dups/decisions/${d.id}`, { decision: previous.decision, note: previous.note || '' })
      : api(`api/dups/decisions/${d.id}`, { method: 'DELETE' })), focus: `${aKey}|${bKey}` };
    if (!quiet) outcomeToast(r, DONE[decision], undoLast);
    await afterWrite(r);
    return r;
  } catch (e) {
    toast(e.status === 503 ? 'La base est occupée par la collecte. Réessayez dans un instant.' : "La décision n'a pas pu être enregistrée. Vérifiez la connexion puis réessayez.", { error: true });
    return null;
  } finally { V.busy = false; }
}
export async function undoLast() {
  const u = V.undo;
  if (!u || V.busy) return;
  V.busy = true; V.undo = null;
  try {
    await V.chain;
    const r = await u.run();
    V.focusCase = u.focus || null;
    toast('Décision annulée.');
    await afterWrite(r);
  } catch { toast("L'annulation a échoué. La décision reste visible dans « Déjà tranchés ».", { error: true }); }
  finally { V.busy = false; if (isOpen()) render(); }
}
// "Ce n'est pas le même appartement": the publication leaves its group (one `different` decision per other member).
export async function separate(key) {
  if (!needProfile() || V.busy) return;
  V.busy = true;
  try {
    const r = await send('POST', 'api/dups/separate', { key });
    const made = r.decisions, before = new Map((r.previous || []).map(p => [p.id, p]));
    V.undo = { label: 'Séparation', run: () => Promise.all(made.map(d => (before.has(d.id)
      ? send('PUT', `api/dups/decisions/${d.id}`, { decision: before.get(d.id).decision, note: before.get(d.id).note || '' })
      : api(`api/dups/decisions/${d.id}`, { method: 'DELETE' })))) };
    const sheet = $('sheet'); if (sheet) closeSheet(sheet);
    outcomeToast(r, 'Annonce séparée : elle a maintenant sa propre carte.', undoLast);
    await afterWrite(r);
  } catch (e) {
    toast(e.status === 409 ? "Cette annonce n'est plus regroupée avec une autre." : "La séparation n'a pas pu être enregistrée. Réessayez dans un instant.", { error: true });
  } finally { V.busy = false; }
}

// ------------------------------------------------------------------------------------------------ small pieces
function icon() {
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20'); svg.setAttribute('class', 'dr-ico'); svg.setAttribute('aria-hidden', 'true');
  for (const [x, y] of [[3, 3], [7, 7]]) { const r = document.createElementNS(NS, 'rect'); r.setAttribute('x', x); r.setAttribute('y', y); r.setAttribute('width', 10); r.setAttribute('height', 10); r.setAttribute('rx', 2.5); svg.append(r); }
  return svg;
}
function badge() {
  const b = $('dups-badge'), link = $('dups-link');
  const n = V.counts ? V.counts.to_review : 0;
  if (link) { link.hidden = V.available !== true; link.textContent = n ? `Doublons à vérifier (${n})` : 'Doublons à vérifier'; }
  if (!b) return;
  b.hidden = V.available !== true || !n || isOpen();
  b.querySelector('.n').textContent = n;
  b.setAttribute('aria-label', `${n} doublon${n > 1 ? 's' : ''} à vérifier`);
  b.title = `${n} cas où la détection des doublons n'est pas sûre : à confirmer ou à rejeter`;
}
const priceText = l => (deal.isSale(l) ? (isNum(l.price) ? euro(l.price) : 'prix inconnu') : isNum(l.rent) ? `${euro(l.rent)}${l.rent_basis === 'hc' ? ' hors charges' : ''}` : 'loyer inconnu');
const pubName = l => `${sourceName(l.source)}${l.origin && l.origin !== l.source ? ` (via ${sourceName(l.origin)})` : ''}`;
const shortLine = l => [pubName(l), priceText(l), isNum(l.surface) ? `${nb(l.surface)} m²` : null, l.city].filter(Boolean).join(' · ');
const safeUrl = u => (typeof u === 'string' && /^https?:\/\//.test(u) ? u : null);

// The pictures of one side, one at a time; the small copy is shown, the full picture opens in the gallery.
function carousel(l, photos, side, eager) {
  const n = photos.length;
  if (!n) return h('div', { class: 'dr-photo none' }, h('span', { text: 'Pas de photo' }));
  let i = 0;
  const img = h('img', { alt: '', decoding: 'async', loading: eager ? 'eager' : 'lazy', referrerpolicy: 'no-referrer' });
  const tag = h('span', { class: 'dr-same-tag', text: 'Photo commune' });
  const count = h('span', { class: 'dr-count' });
  const open = h('button', { class: 'dr-photo-open', type: 'button', onclick: () => openGallery(photos.map(p => p.src), i, l.title || l.city || '') }, img);
  const show = () => {
    const p = photos[i];
    img.classList.remove('broken'); img.dataset.full = p.src; img.src = p.thumb || p.src; img.alt = `Annonce ${side}, photo ${i + 1} sur ${n}`;
    open.setAttribute('aria-label', `Agrandir la photo ${i + 1} sur ${n} de l'annonce ${side}`);
    tag.hidden = !p.same; count.textContent = `${i + 1} / ${n}`; el.classList.toggle('is-same', !!p.same);
    const nx = photos[(i + 1) % n]; if (n > 1) warm(nx.thumb || nx.src);
  };
  // a small copy that cannot be read falls back to the original address, then to "indisponible"
  img.addEventListener('error', () => { const full = img.dataset.full; if (full && img.src !== new URL(full, document.baseURI).href) { img.src = full; return; } img.classList.add('broken'); img.alt = 'Photo indisponible'; });
  const go = d => { i = (i + d + n) % n; show(); };
  const el = h('div', { class: 'dr-photo' }, open, tag, n > 1 ? count : null,
    n > 1 ? h('button', { class: 'dr-nav prev', type: 'button', 'aria-label': `Photo précédente de l'annonce ${side}`, text: '‹', onclick: () => go(-1) }) : null,
    n > 1 ? h('button', { class: 'dr-nav next', type: 'button', 'aria-label': `Photo suivante de l'annonce ${side}`, text: '›', onclick: () => go(1) }) : null);
  show();
  return el;
}
const PRECISION = { exact: 'adresse exacte', blurred: 'position approximative', city_level: 'ville seulement', commune_centroid: 'ville seulement', none: 'position inconnue' };
function whereText(l) {
  const place = [l.address, [l.postal_code, l.city].filter(Boolean).join(' ')].filter(Boolean).join(', ') || 'Ville inconnue';
  const p = l.loc_basis === 'blurred' && isNum(l.loc_precision_m) ? `à ${fmt0(l.loc_precision_m)} m près` : PRECISION[l.loc_basis] || null;
  return p ? `${place} (${p})` : place;
}
function costLine(l) {
  const rent = priceText(l);
  return isNum(l.total_cost_month) && l.total_cost_complete && isNum(l.rent) && Math.round(l.total_cost_month) !== Math.round(l.rent) ? `${rent}, coût total ${euro(l.total_cost_month)}` : rent;
}
function whenText(l) {
  const pub = parseDate(l.published_at), seen = parseDate(l.first_seen);
  const t = pub ? `publiée le ${dateFmt(pub)}` : seen ? `vue depuis ${ago(seen, S.now)}` : 'date inconnue';
  return l.status === 'removed' ? `${t}, retirée` : l.status === 'missing' ? `${t}, introuvable au dernier passage` : t;
}
// The comparison table: one row per fact, the two publications side by side; a row whose values differ is marked.
function factRows(c, A, B) {
  const f = c.facts || {}, ref = Array.isArray(f.reference) ? f.reference : [null, null];
  const rows = [
    ['Site', pubName(A), pubName(B), null],
    ['Loyer', costLine(A), costLine(B), isNum(A.rent) && isNum(B.rent) ? Math.abs(A.rent - B.rent) > 1 : null],
    ['Surface', isNum(A.surface) ? `${nb(A.surface)} m²` : '—', isNum(B.surface) ? `${nb(B.surface)} m²` : '—', isNum(A.surface) && isNum(B.surface) ? Math.abs(A.surface - B.surface) > Math.max(1.5, 0.02 * Math.max(A.surface, B.surface)) : null],
    ['Pièces', isNum(A.rooms) ? String(A.rooms) : '—', isNum(B.rooms) ? String(B.rooms) : '—', isNum(A.rooms) && isNum(B.rooms) ? A.rooms !== B.rooms : null],
    ['Étage', isNum(A.floor) ? floorName(A.floor) : '—', isNum(B.floor) ? floorName(B.floor) : '—', isNum(A.floor) && isNum(B.floor) ? A.floor !== B.floor : null],
    ['Lieu', whereText(A), whereText(B), f.same_commune === false ? true : null],
    ['Agence', A.agency || '—', B.agency || '—', A.agency && B.agency ? A.agency.trim().toLowerCase() !== B.agency.trim().toLowerCase() : null],
    ['Référence', ref[0] || '—', ref[1] || '—', ref[0] && ref[1] ? f.reference_match !== true : null],
    ['Date', whenText(A), whenText(B), null],
  ];
  return rows.map(([label, a, b, differs]) => h('tr', { class: differs === true ? 'differs' : differs === false ? 'agrees' : null },
    h('th', { scope: 'row', text: label }), h('td', { text: a }), h('td', { text: b })));
}
// "Ce groupe contient aussi ..." : the other publications of a group, the two of the case left out.
function alsoText(ctx, exclude) {
  const others = ((ctx && ctx.members) || []).filter(k => !exclude.includes(k));
  if (!others.length) return null;
  const also = others.map(k => listingOf(k)).filter(Boolean).map(m => `${sourceName(m.source)} à ${isNum(m.rent) ? euro(m.rent) : 'loyer inconnu'}`);
  return `${ctx.kind === 'lots' ? 'Ce groupe de lots' : 'Ce groupe'} contient aussi : ${also.length ? also.join(', ') : `${others.length} autre${others.length > 1 ? 's' : ''} annonce${others.length > 1 ? 's' : ''}`}`;
}
function sideHead(l, side, also) {
  const url = safeUrl(l.url);
  return h('div', { class: 'dr-side-head' },
    h('div', { class: 'dr-side-name' }, h('b', { class: 'dr-letter', text: side }), h('span', { text: sourceName(l.source) })),
    url ? h('a', { class: 'dr-link', href: url, target: '_blank', rel: 'noopener noreferrer', text: "Voir l'annonce", 'aria-label': `Ouvrir l'annonce ${side} sur ${sourceName(l.source)} dans un nouvel onglet` })
      : h('span', { class: 'dim dr-link', text: 'lien indisponible' }),
    also ? h('p', { class: 'dr-also', text: also }) : null);
}
function diffBlock(A, B) {
  const da = (A.description || '').trim(), db = (B.description || '').trim();
  if (!da && !db) return h('p', { class: 'dim', text: "Aucune des deux annonces n'a de description." });
  const d = diffWords(da, db);
  const col = (side, text, parts) => h('div', { class: 'dr-desc' }, h('div', { class: 'dr-desc-head' }, h('b', { class: 'dr-letter', text: side })),
    text ? h('p', { class: 'dr-desc-text' }, parts.map(p => h('span', { class: p.common ? 'common' : 'own', text: p.text }))) : h('p', { class: 'dim', text: 'Pas de description.' }));
  return h('div', {}, h('p', { class: 'dim dr-desc-key' }, 'En gris, ce que les deux textes ont en commun ; ', h('span', { class: 'own', text: 'surligné' }), ', ce qui est propre à chacun.',
    d.truncated ? ' Textes longs : seul le début est comparé.' : ''),
    h('div', { class: 'dr-descs' }, col('A', da, d.a), col('B', db, d.b)));
}
function agreeLists(c) {
  const f = compareFacts(c);
  const list = (cls, title, items) => (items.length ? h('div', { class: `dr-agree ${cls}` }, h('h3', { text: title }), h('ul', {}, items.map(t => h('li', { text: t })))) : null);
  return h('div', { class: 'dr-agrees' }, list('same', 'Ce qui concorde', f.same), list('diff', 'Ce qui diffère', f.diff), list('unknown', "Ce qu'on ne peut pas comparer", f.unknown));
}

// ------------------------------------------------------------------------------------------------ the view
let root = null, drawn = 0;
function mount() {
  if (root) return root;
  root = h('section', { id: 'dupreview', class: 'dr', 'aria-label': 'Doublons à vérifier', hidden: true });
  document.querySelector('main').append(root);
  return root;
}
function head() {
  const c = V.counts || {}, tab = (id, text, n) => h('button', { type: 'button', role: 'tab', id: `dr-tab-${id}`, 'aria-selected': V.tab === id ? 'true' : 'false', text: `${text}${n != null ? ` (${n})` : ''}`,
    onclick: () => { location.hash = id === 'decided' ? '#doublons-tranches' : '#doublons'; } });
  return h('header', { class: 'dr-head' },
    h('a', { class: 'dr-back', href: './', text: '← Annonces', onclick: e => { e.preventDefault(); leave(); } }),
    h('h1', { text: 'Doublons à vérifier' }),
    h('p', { class: 'summary', text: "Les cas où la détection n'est pas sûre. Votre réponse fait foi, pour vous deux : elle regroupe ou sépare les annonces tout de suite, et la collecte ne la défait pas." }),
    h('div', { class: 'dr-bar' }, h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Cas à vérifier ou déjà tranchés' }, tab('pending', 'À vérifier', c.to_review), tab('decided', 'Déjà tranchés', c.decided)),
      V.tab === 'pending' && c.probable ? h('label', { class: 'chip', id: 'dr-probable' }, h('input', { type: 'checkbox', checked: V.withProbable, onchange: e => { V.withProbable = e.target.checked; V.index = 0; render(); } }),
        h('span', { text: `Aussi les regroupements probables (${c.probable})` })) : null,
      V.tab === 'pending' && c.archived ? h('label', { class: 'chip', id: 'dr-archived', title: 'Paires dont les deux annonces sont retirées depuis longtemps' }, h('input', { type: 'checkbox', checked: !!V.withArchived, onchange: e => { V.withArchived = e.target.checked; V.index = 0; render(); } }),
        h('span', { text: `Aussi les annonces retirées (${c.archived})` })) : null));
}
function emptyBox(title, text, action) { return h('div', { class: 'empty dr-empty' }, h('strong', { text: title }), h('p', { text }), action); }

function drawCase(box, c, list) {
  const mine = ++drawn;
  if (V.sides.has(c.a.key) && V.sides.has(c.b.key)) { paintCase(box, c, list); return; }      // the usual path: nothing to wait for
  box.replaceChildren(h('p', { class: 'dim dr-wait', text: 'Chargement des deux annonces' }));
  ensureSides([c.a.key, c.b.key]).then(() => { if (mine === drawn && box.isConnected) paintCase(box, c, list); });
}
function paintCase(box, c, list) {
  const A = V.sides.get(c.a.key), B = V.sides.get(c.b.key);
  if (!A || !B) { box.replaceChildren(h('p', { class: 'callout', text: "Une des deux annonces n'est plus disponible. Passez ce cas : il disparaîtra à la prochaine collecte." }), actions(c, list)); return; }
  const note = h('input', { type: 'text', id: 'dr-note', maxlength: 300, placeholder: 'Note (facultative)', 'aria-label': 'Note sur cette décision (facultative)' });
  const stand = standText(c), rule = ruleText(c);
  // the two publications already share a group: its other members are named once, under the pair
  const shared = c.a.group && c.b.group && c.a.group.label === c.b.group.label, both = [c.a.key, c.b.key];
  box.replaceChildren(
    h('div', { class: 'dr-case-head' },
      h('div', { class: 'dr-why' }, stand ? h('span', { class: `badge ${c.merged === 'apart' ? 'unknown' : 'info'}`, id: 'dr-stand', text: stand }) : null,
        c.state === 'conflict' ? h('span', { class: 'badge warn', text: 'Décision en conflit, non appliquée' }) : null,
        rule ? h('p', { id: 'dr-rule', text: rule }) : null),
      c.id != null ? null : h('div', { class: 'dr-pos' }, h('button', { class: 'btn ghost small', type: 'button', id: 'dr-prev', 'aria-label': 'Cas précédent', text: '‹', disabled: list.length < 2, onclick: () => move(-1) }),
        h('span', { id: 'dr-pos-text', 'aria-live': 'polite', text: `Cas ${V.index + 1} sur ${list.length}` }),
        h('button', { class: 'btn ghost small', type: 'button', id: 'dr-next', 'aria-label': 'Cas suivant', text: '›', disabled: list.length < 2, onclick: () => move(1) }))),
    h('div', { class: 'dr-pair' },
      h('div', { class: 'dr-side', 'data-side': 'A' }, sideHead(A, 'A', shared ? null : alsoText(c.a.group, both)), carousel(A, photosFor(A, matchedOf(c, 0)), 'A', true)),
      h('div', { class: 'dr-side', 'data-side': 'B' }, sideHead(B, 'B', shared ? null : alsoText(c.b.group, both)), carousel(B, photosFor(B, matchedOf(c, 1)), 'B', true))),
    shared && alsoText(c.a.group, both) ? h('p', { class: 'dr-also', text: alsoText(c.a.group, both) }) : null,
    h('table', { class: 'dr-facts' }, h('thead', {}, h('tr', {}, h('th', {}, h('span', { class: 'sr-only', text: 'Caractéristique' })), h('th', { scope: 'col', text: 'A' }), h('th', { scope: 'col', text: 'B' }))),
      h('tbody', {}, factRows(c, A, B))),
    agreeLists(c),
    h('details', { class: 'dr-fold', open: !window.matchMedia('(max-width: 899px)').matches }, h('summary', { text: 'Descriptions comparées' }), diffBlock(A, B)),
    actions(c, list, note));
  V.timing.drawn = performance.now(); V.timing.case = caseId(c);
}
function actions(c, list, note) {
  if (!canWrite()) return h('div', { class: 'dr-actions' }, h('p', { class: 'dim', id: 'dr-readonly', text: 'Accès en lecture seule : les décisions sur les doublons sont prises par les membres du foyer.' }));
  const act = (decision, key, sub) => h('button', { class: `dr-act ${decision}`, type: 'button', id: `dr-${decision}`, 'data-decision': decision, title: `${DECISION_LABELS[decision]} : ${sub}`,
    onclick: () => decideCase(c, decision, note ? note.value.trim() : '') },
    h('span', { class: 'dr-act-t', text: DECISION_LABELS[decision] }), h('span', { class: 'dr-act-s', text: sub }), h('kbd', { 'aria-hidden': 'true', text: key }));
  // on a phone the note field only appears when asked for: the three answers must not eat the screen
  const phone = window.matchMedia('(max-width: 899px)').matches;
  const noteBtn = note && phone ? h('button', { class: 'btn ghost small', type: 'button', id: 'dr-note-open', text: 'Ajouter une note', onclick: () => { note.hidden = false; noteBtn.remove(); note.focus(); } }) : null;
  if (noteBtn) note.hidden = true;
  return h('div', { class: 'dr-actions' },
    h('div', { class: 'dr-acts' }, act('same', '1', 'une seule carte'), act('lots', '2', 'même programme, autre logement'), act('different', '3', 'deux cartes')),
    h('div', { class: 'dr-more' }, note || null, noteBtn,
      c.id == null ? h('button', { class: 'btn ghost', type: 'button', id: 'dr-skip', disabled: list.length < 2, onclick: () => skip(c) }, 'Passer', h('kbd', { 'aria-hidden': 'true', text: 'S' })) : null,
      V.undo ? h('button', { class: 'btn ghost', type: 'button', id: 'dr-undo', text: 'Annuler la dernière décision', onclick: undoLast }) : null));
}
function move(d) { const n = queue().length; if (n < 2) return; V.index = (V.index + d + n) % n; render(); window.scrollTo({ top: 0, behavior: 'auto' }); }
function skip(c) { V.skipped.add(caseId(c)); const n = queue().length; if (V.index >= n) V.index = 0; render(); window.scrollTo({ top: 0, behavior: 'auto' }); }
async function decideCase(c, decision, note) {
  if (c.id == null) { decideFast(c, decision, note); return; }
  if (V.busy) return;
  for (const b of root.querySelectorAll('.dr-act')) b.disabled = true;
  const previous = c.id != null ? { decision: c.decision, decided_by: c.decided_by, note: c.note } : null;
  if (previous) V.review = null;
  const r = await decidePair(c.a.key, c.b.key, decision, note, { previous });
  if (!r) for (const b of root.querySelectorAll('.dr-act')) b.disabled = false;
  else window.scrollTo({ top: 0, behavior: 'auto' });
}
const byClaude = d => d.decided_by === 'claude';
const who = d => (byClaude(d) ? 'Claude' : d.decided_by ? profileName(d.decided_by) : 'inconnu');
function decidedRow(d) {
  const A = listingOf(d.a.key), B = listingOf(d.b.key);
  const line = (l, side, key) => h('div', { class: 'dr-row-pub' }, h('b', { class: 'dr-letter', text: side }), h('span', { text: l ? shortLine(l) : `Annonce absente de la base (${key})` }));
  const sel = h('select', { class: 'chip-select', 'aria-label': 'Changer la décision', 'data-decision': d.decision }, Object.entries(DECISION_LABELS).map(([v, t]) => h('option', { value: v, text: t, selected: v === d.decision })));
  sel.addEventListener('change', async () => {
    const r = await decidePair(d.a.key, d.b.key, sel.value, d.note || '', { previous: d });
    if (!r) sel.value = d.decision;
  });
  return h('li', { class: `dr-row ${d.decision}${d.state !== 'applied' ? ' off' : ''}${byClaude(d) ? ' by-claude' : ''}`, 'data-id': d.id, 'data-by': d.decided_by || '' },
    h('div', { class: 'dr-row-main' }, line(A, 'A', d.a.key), line(B, 'B', d.b.key),
      byClaude(d) ? h('span', { class: 'badge dr-claude', text: 'tranché par Claude' }) : null,
      h('p', { class: 'dim dr-row-by', text: `${DECISION_LABELS[d.decision] || d.decision}, par ${who(d)}${parseDate(d.decided_at) ? ` le ${dateFmt(parseDate(d.decided_at))}` : ''}${d.class_at ? '' : ', signalé à la main'}` }),
      d.note ? h('p', { class: 'dr-row-note', text: `« ${d.note} »` }) : null,
      d.state === 'conflict' ? h('p', { class: 'callout', text: "Non appliquée : elle contredit des décisions plus récentes (par exemple A = B et B = C, puis A ≠ C). Changez-la ou supprimez-la." }) : null,
      d.state === 'orphan' ? h('p', { class: 'callout', text: "Une des deux annonces n'est plus dans la base : la décision est gardée, sans effet." }) : null),
    h('div', { class: 'dr-row-acts' }, A && B ? sel : null,
      A && B ? h('button', { class: 'btn small', type: 'button', text: 'Revoir', 'aria-label': 'Revoir les deux annonces côte à côte', onclick: () => { V.review = d; render(); window.scrollTo({ top: 0, behavior: 'auto' }); } }) : null,
      h('button', { class: 'btn small ghost', type: 'button', text: 'Supprimer', 'aria-label': 'Supprimer cette décision : la détection décide à nouveau', onclick: () => removeDecision(d) })));
}
async function removeDecision(d) {
  if (!needProfile() || V.busy) return;
  V.busy = true;
  try {
    const r = await api(`api/dups/decisions/${d.id}`, { method: 'DELETE' });
    V.undo = { label: 'Suppression', run: () => send('POST', 'api/dups/decisions', { a: d.a.key, b: d.b.key, decision: d.decision, note: d.note || null }) };
    toast('Décision supprimée : la détection décide à nouveau pour cette paire.', { action: 'Annuler', onAction: undoLast, ms: 9000 });
    await afterWrite(r);
  } catch { toast("La suppression a échoué. Réessayez dans un instant.", { error: true }); }
  finally { V.busy = false; }
}
function render() {
  if (!root || !isOpen()) return;
  const body = h('div', { class: 'dr-body' });
  root.replaceChildren(head(), body);
  if (V.error && !V.loaded) { body.append(emptyBox('Les cas ne peuvent pas être chargés', `${V.error}. Rechargez la page dans un instant.`)); return; }
  if (!V.loaded || !S.loaded) { body.append(h('p', { class: 'dim dr-wait', text: 'Chargement des cas à vérifier' })); return; }
  if (V.tab === 'decided') {
    if (V.review) {
      const d = V.decided.find(x => x.id === V.review.id) || V.review;
      const box = h('div', { class: 'dr-case' });
      body.append(h('button', { class: 'btn small', type: 'button', id: 'dr-review-back', text: '← Toutes les décisions', onclick: () => { V.review = null; render(); } }),
        h('p', { class: 'dim', text: `Décision actuelle : ${DECISION_LABELS[d.decision]}, par ${who(d)}. Choisissez-en une autre pour la changer.` }), box);
      drawCase(box, { ...d, rule: d.rule_at, class: d.class_at }, [d]);
      return;
    }
    if (!V.decided.length) { body.append(emptyBox('Aucune décision pour le moment', 'Les cas que vous tranchez apparaissent ici, avec qui a décidé et quand. Vous pourrez y revenir sur une décision.')); return; }
    const nClaude = V.decided.filter(byClaude).length, rows = V.onlyClaude && nClaude ? V.decided.filter(byClaude) : V.decided;
    const pick = (id, on_, text) => h('button', { type: 'button', role: 'tab', id, 'aria-selected': on_ ? 'true' : 'false', text, onclick: () => { V.onlyClaude = id === 'dr-f-claude'; render(); } });
    body.append(nClaude ? h('div', { class: 'seg dr-filter', role: 'tablist', 'aria-label': 'Qui a tranché' }, pick('dr-f-all', !V.onlyClaude, `Toutes (${V.decided.length})`), pick('dr-f-claude', V.onlyClaude, `Tranchés par Claude (${nClaude})`)) : null,
      V.onlyClaude && nClaude ? h('p', { class: 'dim', text: "Cas jugés évidents par Claude, avec sa raison. Changez la décision si vous n'êtes pas d'accord : la vôtre fait foi et Claude ne peut pas revenir dessus." }) : null,
      h('ul', { class: 'dr-rows', id: 'dr-decided' }, rows.map(decidedRow)));
    return;
  }
  const list = queue(), nClaude = (V.counts && V.counts.by_claude) || 0;
  if (nClaude) body.append(h('a', { class: 'dr-claude-note', id: 'dr-claude-note', href: '#doublons-tranches', onclick: () => { V.onlyClaude = true; },
    text: `${nClaude} cas évident${nClaude > 1 ? 's' : ''} déjà tranché${nClaude > 1 ? 's' : ''} par Claude — vérifier` }));
  if (V.focusCase) {
    const [a, b] = V.focusCase.split('|'), at = list.findIndex(c => (c.a.key === a && c.b.key === b) || (c.a.key === b && c.b.key === a));
    if (at >= 0) V.index = at;
    V.focusCase = null;
  }
  if (!list.length) {
    body.append(emptyBox('Rien à vérifier', (V.counts && V.counts.probable && !V.withProbable) ? 'Tous les cas douteux sont tranchés. Les regroupements « probables » restent consultables avec la case ci-dessus.' : 'Tous les cas sont tranchés. Les prochains apparaîtront ici après une collecte.',
      V.undo ? h('button', { class: 'btn', type: 'button', id: 'dr-undo', text: 'Annuler la dernière décision', onclick: undoLast }) : h('button', { class: 'btn primary', type: 'button', text: 'Voir les annonces', onclick: leave })));
    return;
  }
  if (V.index >= list.length) V.index = 0;
  const box = h('div', { class: 'dr-case', 'data-case': caseId(list[V.index]), 'data-class': list[V.index].class });
  body.append(box);
  drawCase(box, list[V.index], list);
  preload(list, V.index);                             // the three cases after this one: listings and first pictures
}
async function storeReady() { for (let i = 0; i < 300 && !S.loaded; i++) await sleep(100); }
function route() {
  const hash = decodeURIComponent(location.hash.slice(1)), mine = hash === 'doublons' || hash === 'doublons-tranches';
  if (!mine) { if (isOpen()) { document.body.classList.remove('view-dups'); if (root) root.hidden = true; badge(); V.chain.then(flushGroups, flushGroups); } return; }
  if (V.available === false) return;
  const tab = hash === 'doublons-tranches' ? 'decided' : 'pending';
  if (tab !== V.tab) { V.tab = tab; V.review = null; }
  mount().hidden = false;
  if (!isOpen()) { document.body.classList.add('view-dups'); window.scrollTo({ top: 0, behavior: 'auto' }); if (V.loaded && S.loaded) reconcile(); else Promise.all([loadCases(), storeReady()]).then(render); }
  badge(); render();
}
function leave() { history.pushState(null, '', location.pathname + location.search); route(); window.scrollTo({ top: 0, behavior: 'auto' }); }
function keys(e) {
  if (!isOpen() || e.ctrlKey || e.metaKey || e.altKey || V.tab !== 'pending' && !V.review) return;
  if (e.target.closest && e.target.closest('input, textarea, select, [contenteditable]')) return;
  if (document.body.classList.contains('gallery-open') || document.body.classList.contains('sheet-open') || $('dr-pick')) return;
  const click = id => { const b = $(id); if (b && !b.disabled) { e.preventDefault(); b.click(); } };
  if (e.key === '1') click('dr-same'); else if (e.key === '2') click('dr-lots'); else if (e.key === '3') click('dr-different');
  else if (e.key === 's' || e.key === 'S') click('dr-skip');
  else if (e.key === 'ArrowLeft') click('dr-prev'); else if (e.key === 'ArrowRight') click('dr-next');
}

// ------------------------------------------------------------------------------------------------ actions on the cards
// "Signaler un doublon" on every card: pick the other publication by search or by short code, then say what it is.
export function dupReportButton(g) {
  if (!canWrite()) return null;                       // read-only access: no decision to take
  return h('button', { class: 'dup-act dup-report', type: 'button', text: 'Signaler un doublon', title: 'Dire que cette annonce est la même qu\'une autre déjà dans la liste',
    onclick: e => { e.stopPropagation(); openPicker(g); } });
}
// "Ce n'est pas le même appartement" for one publication of a group (in the detail).
export function dupSplitButton(g, m) {
  if (!g || !m || (g.base || g).members.length < 2 || !canWrite()) return null;
  return h('button', { class: 'dup-act dup-split', type: 'button', text: "Ce n'est pas le même appartement", title: `Sortir l'annonce ${sourceName(m.source)} de ce groupe : elle aura sa propre carte`,
    onclick: e => { e.stopPropagation(); separate(m.key); } });
}
function openPicker(g) {
  g = g.base || g;
  if (!needProfile()) return;
  const from = document.activeElement;
  let picked = null;
  const input = h('input', { type: 'search', id: 'dr-pick-q', placeholder: 'Ville, mot-clé, ou code a/k3f9zq', 'aria-label': "Chercher l'autre annonce" });
  const results = h('div', { class: 'dr-pick-list', id: 'dr-pick-list', role: 'listbox', 'aria-label': 'Annonces trouvées' });
  const note = h('input', { type: 'text', id: 'dr-pick-note', maxlength: 300, placeholder: 'Note (facultative)', 'aria-label': 'Note (facultative)' });
  const confirm = h('div', { class: 'dr-pick-confirm', hidden: true });
  const close = () => { dlg.remove(); document.removeEventListener('keydown', esc, true); if (from && from.focus) from.focus({ preventScroll: true }); };
  const esc = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  const go = async decision => { const r = await decidePair(g.members[0].key, picked.members[0].key, decision, note.value.trim()); if (r) close(); };
  const choose = o => {
    picked = o;
    confirm.replaceChildren(h('p', {}, h('b', { text: 'Annonce choisie : ' }), shortLine(o.l)),
      h('div', { class: 'dr-pick-acts' }, h('button', { class: 'btn primary', type: 'button', id: 'dr-pick-same', text: "C'est le même appartement", onclick: () => go('same') }),
        h('button', { class: 'btn', type: 'button', id: 'dr-pick-lots', text: 'Lots jumeaux', title: 'Même programme, autre logement', onclick: () => go('lots') })), note);
    confirm.hidden = false;
    for (const el of results.children) el.setAttribute('aria-selected', el.dataset.key === o.key ? 'true' : 'false');
  };
  const search = () => {
    const q = input.value.trim().toLowerCase(), code = codeOf(q), byCode = code && S.byCode.get(code);
    let found = [];
    if (byCode && byCode !== g) found = [byCode];
    else if (q.length >= 2) { const ws = q.split(/\s+/); found = S.groups.filter(o => o !== g && ws.every(w => o.search.includes(w))).slice(0, 12); }
    else {                                               // nothing typed: the flats that look like this one
      const l = g.l; found = S.groups.filter(o => o !== g && o.l.city === l.city && isNum(o.l.surface) && isNum(l.surface) && Math.abs(o.l.surface - l.surface) <= 2).slice(0, 8);
    }
    results.replaceChildren(...found.map(o => h('button', { class: 'dr-pick-item', type: 'button', role: 'option', 'data-key': o.key, 'aria-selected': 'false', onclick: () => choose(o) },
      h('span', { class: 'dr-pick-t', text: shortLine(o.l) }), h('span', { class: 'dim', text: [o.l.title, o.code ? `a/${o.code}` : null].filter(Boolean).join(' · ') }))),
      found.length ? null : h('p', { class: 'dim', text: q.length >= 2 ? 'Aucune annonce trouvée. Essayez la ville, un mot du titre ou le code court.' : 'Tapez une ville, un mot du titre, ou collez le lien court de l\'autre annonce.' }));
  };
  input.addEventListener('input', search);
  const dlg = h('div', { class: 'dr-pick', id: 'dr-pick', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'dr-pick-title', onclick: e => { if (e.target === dlg) close(); } },
    h('div', { class: 'dr-pick-box' }, h('h2', { id: 'dr-pick-title', text: 'Signaler un doublon' }),
      h('p', { class: 'dim', text: `Quelle autre annonce est le même appartement que : ${shortLine(g.l)} ?` }),
      input, results, confirm, h('button', { class: 'btn ghost', type: 'button', id: 'dr-pick-close', text: 'Fermer', onclick: close })));
  document.body.append(dlg);
  document.addEventListener('keydown', esc, true);
  search(); input.focus();
}

// ------------------------------------------------------------------------------------------------ start
function init() {
  const top = document.querySelector('header.top'), before = $('account-wrap'), foot = document.querySelector('footer.foot');
  if (top && before) top.insertBefore(h('a', { id: 'dups-badge', class: 'dups-badge', href: '#doublons', hidden: true }, icon(), h('span', { class: 'n', text: '0' })), before);
  if (foot) foot.append(h('a', { id: 'dups-link', href: '#doublons', hidden: true, text: 'Doublons à vérifier' }));
  // a primary tab closes this view (it is not one of them)
  const tabs = document.querySelector('.tabs');
  if (tabs) tabs.addEventListener('click', e => { if (isOpen() && e.target.closest('button[data-tab]')) { history.replaceState(null, '', location.pathname + location.search); route(); } }, true);
  window.addEventListener('hashchange', route);
  window.addEventListener('popstate', route);
  document.addEventListener('keydown', keys);
  on('profile', () => { if (isOpen()) render(); });
  loadCount().then(route).then(storeReady).then(() => {
    // cases are waiting: their list and the first of them are fetched while the page is idle, so the click opens at once
    if (V.available && V.counts && V.counts.to_review && !V.loaded && !V.loading) loadCases().then(() => preload(queue(), 0));
  });
  setInterval(() => { if (!document.hidden && V.available) loadCount(); }, 3 * 60 * 1000);
  window.__dups = { V, queue, render, caseId };
}
if (typeof document !== 'undefined' && document.querySelector) { try { init(); } catch (e) { console.error('dupreview', e); } }
