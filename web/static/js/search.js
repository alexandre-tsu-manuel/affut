// The search box: a query cut into terms, every term must match (AND). Pure functions, no DOM, no state.
//   "1450", "1450€", "1 450 €"  rent EXACTLY (rent with charges, without charges, or the price of any publication of
//                               the flat); a bare number is also a postal code (5 digits) or a reference, exactly
//   "80m2", "80 m²"             surface (rounded) equal to 80
//   "3 pièces", "3p", "3 rooms" number of rooms (the French and the English words)
//   "80 sqm"                    surface, the English way
//   "https://…/annonce/…"       the ad behind a pasted link (its id taken from the address, or the address itself)
//   "#a:k3f9zq", "a:k3f9zq"     the dashboard's own short code
//   any other word              free text (title, city, agency, address, site; the descriptions are searched on the
//                               server, api/search), word start of a commune, or a reference (site id, advertiser's
//                               reference, short code: from 4 letters or digits a part of it is enough when it holds a digit)
// Case, accents, hyphens and apostrophes do not count ("st germain" finds Saint-Germain-en-Laye).
import * as deal from './deal.js';
import { kind as householdKind } from './household.js';
import { t, num as numFmt, money, getLang } from './i18n.js';

// Text as compared: lower case, no accents, every run of other signs turned into one space (dash/adapter.py `fold`).
export function foldText(s) {
  return String(s ?? '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/œ/g, 'oe').replace(/æ/g, 'ae')
    .replace(/[^0-9a-z]+/g, ' ').trim();
}
// Letters and digits only: how references are compared ("BCK8-E50-6WO" = "bck8e506wo").
export const squash = s => foldText(s).replace(/ /g, '');
const SAINT = { st: '(?:st|saint)', ste: '(?:ste|sainte)' };
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// euros as the search line says them (French: non-breaking spaces in the number and before the sign)
const euros = v => (getLang() === 'fr' ? `${numFmt(v, 2).replace(/[\u202f\u00a0]/g, '\u00a0')}\u00a0€` : money(v, 2));

// Glue what people type with spaces inside one value: "1 450 €" -> "1450€", "80 m²" -> "80m2", "3 pièces" -> "3p".
function glue(raw) {
  let s = ` ${String(raw ?? '').replace(/[  ]/g, ' ')} `;
  for (let i = 0; i < 3; i++) s = s.replace(/([^\d.,])(\d{1,3}) (\d{3})(?=[^\d]|$)/g, '$1$2$3');       // thousands separated by a space
  s = s.replace(/(\d) *(?:€|eur|euros?)(?=\s|$)/gi, '$1€').replace(/(^|\s)€ *(\d+(?:[.,]\d+)?)(?=\s|$)/g, '$1$2€');
  s = s.replace(/(\d) *(?:m2|m²|m|sqm|sq\.? ?m)(?=\s|$)/gi, '$1m2');
  s = s.replace(/(\d) *(?:p|pi[eè]ces?|pi[eè]ce|rooms?)(?=\s|$)/gi, '$1p');
  return s.trim();
}
const URLISH = /^(?:https?:\/\/|www\.)|^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:fr|com|net|immo)\//i;
// A stored or pasted address, compared without scheme, "www.", query, fragment and final slash.
export function urlKey(u) {
  try { const x = new URL(/^https?:\/\//i.test(u) ? u : `https://${u}`); return `${x.hostname.replace(/^www\./, '')}${x.pathname.replace(/\/+$/, '')}`.toLowerCase(); }
  catch { return null; }
}
function urlTerm(raw) {
  let x; try { x = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`); } catch { return null; }
  const segs = x.pathname.split('/').filter(Boolean), last = (segs[segs.length - 1] || '').replace(/\.html?$/i, '').toLowerCase();
  const ids = new Set([last, ...[...x.searchParams.values()].map(v => v.toLowerCase())].filter(v => v.length >= 3));
  return { kind: 'url', raw, url: urlKey(raw), last, ids };
}
function wordTerm(raw) {
  const parts = foldText(raw).split(' ').filter(Boolean);
  if (!parts.length) return null;
  const body = parts.map(p => SAINT[p] || esc(p)).join(' ');
  return { kind: 'word', raw, re: new RegExp(body), start: new RegExp(`(?:^| )${body}`), compact: parts.join(''), digit: /\d/.test(raw) };
}

// Terms the text may satisfy, so also sent to the server for the descriptions: words and bare numbers.
const soft = term => term.kind === 'word' || term.kind === 'number';
// "1 450 €  sartrou" -> {terms: [...], text: the words sent to the server for the descriptions ("sartrou")}
export function parseQuery(raw) {
  const terms = [];
  for (const tok of glue(raw).split(/\s+/).filter(Boolean)) {
    let m;
    if (URLISH.test(tok)) { const term = urlTerm(tok); if (term) { terms.push(term); continue; } }
    if ((m = tok.match(/^#?a[:/]([a-z0-9]{3,16})$/i))) { terms.push({ kind: 'code', raw: tok, code: m[1].toLowerCase() }); continue; }
    if ((m = tok.match(/^(\d+(?:[.,]\d{1,2})?)(€?)$/))) {
      const value = Number(m[1].replace(',', '.')), digits = /^\d+$/.test(m[1]) ? m[1] : null;
      terms.push(m[2] || !digits ? { kind: 'rent', raw: tok, value } : { kind: 'number', raw: tok, value, digits, inText: new RegExp(`(?:^| )${digits}(?![0-9])`) });
      continue;
    }
    if ((m = tok.match(/^(\d+(?:[.,]\d+)?)m2$/i))) { terms.push({ kind: 'surface', raw: tok, value: Math.round(Number(m[1].replace(',', '.'))) }); continue; }
    if ((m = tok.match(/^(\d{1,2})p$/i))) { terms.push({ kind: 'rooms', raw: tok, value: Number(m[1]) }); continue; }
    const w = wordTerm(tok); if (w) terms.push(w);
  }
  return { raw: String(raw ?? ''), terms, text: terms.filter(soft).map(term => term.raw).join(' ') };
}

// What a flat can be found by, built once per group object (a reload of the data makes new groups).
const INDEX = new WeakMap();
const num = v => (typeof v === 'number' && Number.isFinite(v) ? v : null);
export function indexOf(g) {
  let ix = INDEX.get(g);
  if (ix) return ix;
  const l = g.l || {}, ms = g.members && g.members.length ? g.members : [l];
  const prices = [], surfaces = new Set(), rooms = new Set(), postals = new Set(), refs = new Set(), urls = new Set(), ids = new Set(), codes = new Set(), cities = new Map();
  const texts = [l.title, l.city, l.postal_code, l.agency, l.address, l.description];
  for (const m of [l, ...ms]) {
    // stated rents only: with charges, without, the asked rent; never the estimated total cost nor an estimated rent
    for (const v of [m.rent, m.rent_cc, m.rent_hc]) if (num(v) != null && !prices.includes(v)) prices.push(v);
    if (num(m.surface) != null) surfaces.add(Math.round(m.surface));
    if (num(m.rooms) != null) rooms.add(m.rooms);
    if (m.postal_code) postals.add(String(m.postal_code).trim());
    if (m.city) cities.set(foldText(m.city), m.city);
    for (const r of [m.source_id, m.ref, m.origin_id, m.code]) { const s = squash(r); if (s) refs.add(s); }
    if (m.source_id) ids.add(String(m.source_id).toLowerCase());
    if (m.code) codes.add(String(m.code).toLowerCase());
    if (m.url) { const k = urlKey(m.url); if (k) urls.add(k); }
    if (m !== l) texts.push(m.source, m.title, m.city, m.agency, m.address);
  }
  if (g.code) codes.add(String(g.code).toLowerCase());
  // a flat for sale: its price matches a bare number (deal.matchNumber); a rental keeps the rent rule above
  ix = { pubs: [l, ...ms], prices, surfaces, rooms, postals, refs: [...refs], urls, ids, codes, cities, hay: foldText(texts.filter(Boolean).join(' ')) };
  ix.numHay = numText(ix.hay);
  INDEX.set(g, ix);
  return ix;
}

// Folded text without thousands separators ("1 450" -> "1450"): numbers are compared whole (dash/adapter.py num_text).
export const numText = s => s.replace(/(?<![0-9])[0-9]{1,3}(?: [0-9]{3})+(?![0-9])/g, m => m.replace(/ /g, ''));
const samePrice = (p, v) => (Number.isInteger(v) ? Math.round(p) === v : Math.abs(p - v) < 0.005);
const priceHit = (ix, v) => ix.prices.some(p => samePrice(p, v)) || (ix.pubs || []).some(m => deal.matchNumber(m, v) === true);
// "loyer" or "prix": the word of the household's kind (deal.WORDS)
const priceWord = () => deal.WORDS[householdKind()].searchTerm;
// The ways one term matches one flat: [] = it does not. Kinds: rent, postal, ref, surface, rooms, url, code, city, text.
export function termKinds(term, ix) {
  const out = [];
  switch (term.kind) {
    case 'rent': if (priceHit(ix, term.value)) out.push('rent'); break;
    case 'number':
      if (term.digits.length === 5 && ix.postals.has(term.digits)) out.push('postal');
      if (priceHit(ix, term.value)) out.push('rent');
      if (ix.refs.includes(term.digits)) out.push('ref');        // an id made of digits: exact, never a part of it
      if (term.inText.test(ix.numHay)) out.push('text');          // a whole number of the text: "90 m2", not "1900"
      break;
    case 'surface': if (ix.surfaces.has(term.value)) out.push('surface'); break;
    case 'rooms': if (ix.rooms.has(term.value)) out.push('rooms'); break;
    case 'code': if (ix.codes.has(term.code)) out.push('code'); break;
    case 'url':
      if ((term.url && ix.urls.has(term.url)) || [...ix.ids].some(id => term.ids.has(id) || (term.last.length > id.length && term.last.endsWith(`-${id}`)))) out.push('url');
      break;
    case 'word': {
      for (const c of ix.cities.keys()) if (term.start.test(c)) { out.push('city'); break; }
      if (term.re.test(ix.hay)) out.push('text');
      const c = term.compact;
      if (ix.codes.has(c) || (c.length >= 4 && ix.refs.some(r => (term.digit ? r.includes(c) : r === c)))) out.push('ref');
      break;
    }
  }
  return out;
}
// Does the flat match every term? server: what api/search answered for `q.text` (null while unknown): `words`, a Map
// {word or number of the query: Set of publication keys whose text (descriptions included) holds it}; an older server
// gives only `keys` (the publications holding every word). The text completes what the page matches itself.
export function matchGroup(g, q, server = null) {
  if (!q || !q.terms.length) return true;
  const ix = indexOf(g), ms = g.members || [];
  let rest = false;
  for (const term of q.terms) {
    if (termKinds(term, ix).length) continue;
    if (!soft(term)) return false;
    if (server && server.words) { const ks = server.words.get(term.raw); if (ks && ms.some(m => ks.has(m.key))) continue; return false; }
    rest = true;
  }
  return !rest || !!(server && server.keys && q.text && ms.some(m => server.keys.has(m.key)));
}
// How the query was understood, in words, from what it really matches among `groups` (every flat, filters ignored):
// ["loyer = 1 450 €", "ville : Chatou", "référence"]. A word found nowhere stays a free text.
export function describe(q, groups, server = null) {
  if (!q || !q.terms.length) return [];
  const kinds = q.terms.map(() => new Set()), towns = new Map();         // towns: folded name -> [name, flats]
  for (const g of groups) {
    const ix = indexOf(g);
    for (const [f, name] of ix.cities) { const e = towns.get(f) || [name, 0]; e[1]++; towns.set(f, e); }
    q.terms.forEach((term, i) => { for (const x of termKinds(term, ix)) kinds[i].add(x); });
  }
  if (server && server.words) q.terms.forEach((term, i) => { const ks = server.words.get(term.raw); if (soft(term) && ks && ks.size) kinds[i].add('text'); });
  const townsOf = term => [...towns].filter(([f]) => term.start.test(f)).map(([, e]) => e).sort((a, b) => b[1] - a[1]).map(([n]) => n);
  const townSay = names => t('search.town', { names: `${names.slice(0, 2).join(', ')}${names.length > 2 ? '…' : ''}` });
  const out = [], push = s => { if (s && !out.includes(s)) out.push(s); };
  let words = [];
  const flush = () => { if (words.length) push(t('search.text', { words: words.join(' ') })); words = []; };
  for (let i = 0; i < q.terms.length; i++) {
    const term = q.terms[i], k = kinds[i];
    if (term.kind === 'word') {
      // several words in a row that name a commune together ("st germain", "le vésinet"): said once
      let j = i; while (j + 1 < q.terms.length && q.terms[j + 1].kind === 'word') j++;
      let run = null;
      for (; j > i && !run; j--) { const names = townsOf(wordTerm(q.terms.slice(i, j + 1).map(x => x.raw).join(' '))); if (names.length) run = { names, end: j }; }
      if (run) { flush(); push(townSay(run.names)); i = run.end; continue; }
      if (!k.has('city') && !k.has('ref')) { words.push(term.raw); continue; }
    }
    flush();
    const say = [];
    if (term.kind === 'rent') say.push(t('search.price', { word: priceWord(), price: euros(term.value) }));
    else if (term.kind === 'number') {
      if (k.has('postal')) say.push(t('search.postal', { code: term.digits }));
      if (k.has('rent') || !k.size) say.push(t('search.price', { word: priceWord(), price: euros(term.value) }));
      if (k.has('ref')) say.push(t('search.ref', { ref: term.digits }));
      if ((k.has('text') && !k.has('postal')) || !k.size) say.push(t('search.inText', { number: term.digits }));
    }
    else if (term.kind === 'surface') say.push(t('search.surface', { n: String(term.value) }));
    else if (term.kind === 'rooms') say.push(t('search.rooms', { n: term.value }));
    else if (term.kind === 'url') say.push(t('search.link'));
    else if (term.kind === 'code') say.push(t('search.code', { code: term.code }));
    else {
      if (k.has('city')) say.push(townSay(townsOf(term)));
      if (k.has('ref')) say.push(t('search.refWord', { ref: term.raw }));
    }
    push(say.join(t('search.or')));
  }
  flush();
  return out;
}
// A query that names one ad (a pasted link, a short code): it is shown even when filters or masks would hide it.
export const namesOneAd = q => !!q && q.terms.length > 0 && q.terms.every(term => term.kind === 'url' || term.kind === 'code');
