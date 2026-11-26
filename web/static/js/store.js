// Application state: data loading, duplicate groups, scores, filters, members, user state. No rendering here.
import { DEFAULTS, mergeSettings, score, clone, droppedSofaCut, effective, defaultsFor } from './scoring.js';
import { defaultView, sanitizeView, syncOrder, passes, sortGroups, visitStep, setLines, setKind } from './filters.js';
import { migrateFormula, migrateAnswers, setDestinations, setCustomCriteria, hiddenQuestions } from './questions.js';
import { otherResult } from './duo.js';
import { DOOR_HUB } from './journey.js';
import { parseDate, isNum, fmt0, euro, sourceName } from './util.js';
import { parseQuery, matchGroup } from './search.js';
import { ratingOf as ratingIn } from './contact.js';
import { enteredOf as enteredIn, changes as changesIn, applyChange } from './statuslog.js';
import * as deal from './deal.js';
import { setMe, setHousehold, me, can, members, memberName, memberColor, destinations, customCriteria } from './household.js';

export const STATUS_LABELS = {
  nouveau: 'Nouveau', a_contacter: 'À contacter', contacte: 'Contacté', visite_prevue: 'Visite prévue',
  visite: 'Visité', ecarte: 'Écarté', candidate: 'Candidaté',
};
export const S = {
  loaded: false, db: { present: false, error: null }, loadError: null,
  listings: [], groups: [], byKey: new Map(), byCode: new Map(), sources: [], generatedAt: null, now: new Date(),
  // sites fed by alert e-mails and by the Chrome extension: date of the last alert (mail) and of the last page sent
  // (captures) per site; undefined while the server does not say (older server, endpoint down)
  mail: undefined, captures: undefined,
  // One scoring formula per scoring member, fully independent (weights, curves, likes, hard cuts), kept on the server
  // (api/formula). formulas: as edited in this tab (the storable shape: never the effective formula); savedFormulas:
  // as stored; formulaMeta: {state, base} of the one-time move away from the former shared formula. Keys: member ids,
  // plus 'none' (the household's defaults, for a page whose lens has no formula).
  // S.draft / S.saved (defined below) are the LENS member's formula; S.settings is its EFFECTIVE formula
  // (scoring.js effective: the household's destinations and criteria applied), what every reader scores with.
  formulas: { none: clone(DEFAULTS) }, savedFormulas: { none: clone(DEFAULTS) }, formulaMeta: {}, formulaOff: false, states: {},
  // Who is looking comes from the session (GET api/me), never from a choice of this browser.
  // me: the member of the session. profile: the member whose eyes the page uses (the lens): `me` for a member who
  // scores; for a viewer, the member chosen in "Voir avec la formule de…" (the first owner by default). peer: the
  // member compared with ("l'autre"), or null (alone in the household). household / meResp: the raw answers.
  // Personal: formula, favourites, answers of the Questions page, "new since my last visit". Shared: status, notes thread.
  me: null, profile: null, peer: null, household: null, meResp: null, answers: {}, answersOff: false,
  // text: the search box (not kept). view: this member's filters and sort order, kept in this browser (filters.js);
  // it never changes a formula.
  // place: a temporary filter set from the map ("the flats of this bubble"): {keys: Set of group keys, label}
  // all: the results of the search are shown with every filter and mask ignored ("les afficher"), until it is cleared
  filters: { text: '', place: null, all: false }, view: defaultView(),
  baseline: null, limit: 40, freshKeys: new Set(), searchHit: null,
  // The list comes in parts (see "lean list" below). pending: 'loading' while the flats no member sees by default are
  // still on their way, 'failed' when they could not be read (the page says so and offers to try again), null once
  // every listing is here. hubsPending: the minutes to the other hubs are being fetched for a formula that reads them.
  pending: null, hubsPending: false,
  // Contact rating (contact.js): ONE rating out of 5 per flat, common to the household. Read from api/contact, a small
  // answer of its own; contactOff while the server has no such endpoint (not restarted yet): the page then shows none of it.
  contact: { ratings: {} }, contactOff: true,
  // Status history (statuslog.js): who put each publication in each status, and when. Read from api/status-history,
  // a small answer of its own; statusLogOff while the server has no such endpoint: author and date are then not shown.
  statusLog: {}, statusLogOff: true,
};
const readStatusLog = r => { S.statusLogOff = !r || !r.history || typeof r.history !== 'object'; S.statusLog = S.statusLogOff ? {} : r.history; };
const readContact = c => { S.contactOff = !c || !c.ratings || typeof c.ratings !== 'object'; S.contact = { ratings: S.contactOff ? {} : c.ratings }; };
// (a server without api/formula yet: the former shared formula, 'none', for everybody)
const formulaKey = (id = S.profile) => (!S.formulaOff && id && S.formulas[id] ? id : 'none');
// The keys effective() adds belong to the effective formula only: a formula given back to be kept loses them.
const EFFECTIVE_KEYS = ['_dests', '_lines', '_off'];
export function storable(f) { const out = clone(f); for (const k of EFFECTIVE_KEYS) delete out[k]; return out; }
// The effective formula of a stored-shape one, computed once per (object, change): every card reads it many times.
let formulaRev = 0;
const memo = new Map();
function effectiveOf(src) {
  if (!src) return null;
  const hit = memo.get(src);
  if (hit && hit.rev === formulaRev) return hit.out;
  const out = effective(src, S.household);
  memo.set(src, { rev: formulaRev, out });
  if (memo.size > 16) memo.delete(memo.keys().next().value);
  return out;
}
// A formula was edited in place (panel, questions): the effective one is computed again at the next read.
export const touchFormula = () => { formulaRev++; };
Object.defineProperty(S, 'draft', { enumerable: false, get: () => S.formulas[formulaKey()], set: v => { S.formulas[formulaKey()] = storable(v); touchFormula(); } });
Object.defineProperty(S, 'settings', { enumerable: true, get: () => effectiveOf(S.formulas[formulaKey()]), set: v => { S.draft = v; } });
Object.defineProperty(S, 'saved', { enumerable: true, get: () => S.savedFormulas[formulaKey()], set: v => { S.savedFormulas[formulaKey()] = v; } });
const listeners = {};
export const on = (ev, fn) => { (listeners[ev] ||= []).push(fn); };
export const emit = (ev, ...a) => { for (const fn of listeners[ev] || []) fn(...a); };
const ls = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
  del: k => { try { localStorage.removeItem(k); } catch { /* ignore */ } } };

// No session (401: never signed in, session expired, member disabled): back to the sign-in page, which brings the
// user back to where the page was (`next`: the fragment, the tab and the open listing). Once only.
let leaving = false;
export function toLogin() {
  if (leaving || typeof location === 'undefined') return;
  leaving = true;
  const next = location.hash && location.hash.length > 1 ? location.hash : '';
  location.assign(`auth/login${next ? `?next=${encodeURIComponent(next)}` : ''}`);
}
export async function api(path, opts) {
  const r = await fetch(path, opts);            // relative URL: works at / and behind /appart/
  if (r.status === 401) toLogin();
  if (!r.ok) {
    const e = new Error(`${path} : erreur ${r.status}`); e.status = r.status;
    try { e.body = await r.json(); } catch { /* not JSON */ }
    throw e;
  }
  return r.status === 204 ? null : r.json();
}
export const send = (method, path, body) => api(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

// ---- members (household.js holds the answers of api/me and api/household; these are the page's choices on top)
// Display name of a member (household.js memberName: "Auteur inconnu" for null). profileName: the former name.
export const profileName = id => memberName(id);
// The colour class of a member's marks (CSS .m0 .. .m7; .m-x for an unknown author).
export const memberClass = id => { const c = memberColor(id); return c == null ? 'm-x' : `m${((c % 8) + 8) % 8}`; };
export const initial = id => (id == null ? '?' : (memberName(id).trim()[0] || '?').toUpperCase());
// The members who score (the lens can be any of them), and those the lens can be compared with.
// (A server without api/household yet: the member of the session alone.)
export const scorers = () => { const sc = members({ scoring: true }); return sc.length || !me() || me().scoring === false ? sc : [me()]; };
export const peers = () => scorers().filter(m => m.id !== S.profile);
// The member compared with ("l'autre"): null when the lens is alone.
export const peer = () => S.peer;
const lensKey = () => `appart.lens.${S.me || 'x'}`, peerKey = () => `appart.peer.${S.me || 'x'}`;
// Who the lens is: me when I score; a viewer looks through a scoring member's formula (stored choice, else the first
// owner, else the first scoring member).
function pickLens() {
  const sc = scorers();
  if (can('score') && S.me && sc.some(m => m.id === S.me)) return S.me;
  const stored = ls.get(lensKey());
  if (sc.some(m => m.id === stored)) return stored;
  const owner = sc.find(m => m.role === 'owner');
  return (owner || sc[0] || { id: S.me }).id || null;
}
// Who the lens is compared with: the only other scoring member; with several, the one chosen (kept in this browser).
function pickPeer() {
  const ps = peers();
  if (!ps.length) return null;
  const stored = ls.get(peerKey());
  return (ps.find(m => m.id === stored) || ps[0]).id;
}
// "New since my last visit" is personal: one record {base, at} per member in this browser (filters.js, visitStep).
// at: the last time the list was loaded with the page in sight; base: the end of the previous visit, what "since my
// last visit" refers to (S.baseline). A visit ends after 30 minutes without the page being seen, so a reload or a
// second tab does not make everything old, and a tab left open starts a new visit when it is looked at again.
// `at` is written one minute early: a flat collected while the list was being read is new at the next visit rather
// than missed. A page in the background reads the reference but does not count as being seen.
// Returns true when the reference moved (a new visit just started).
const visitKey = id => `appart.visit.${id || 'x'}`;
function visitTick(id = S.me) {
  let rec = null;
  try { rec = JSON.parse(ls.get(visitKey(id)) || 'null'); } catch { /* damaged: a first visit */ }
  if (!rec) {
    // the former storage: the start of the last tab session, and (in the tab) what it was before that
    const old = `appart.lastVisit.${id || 'x'}`, ms = v => { const d = parseDate(v); return d ? +d : null; };
    let tab = null; try { tab = sessionStorage.getItem(old); } catch { /* no storage */ }
    rec = tab !== null ? { base: ms(tab), at: Date.now() } : { base: null, at: ms(ls.get(old) || ls.get('appart.lastVisit')) };
  }
  const before = S.baseline ? +S.baseline : null, next = visitStep(rec, Date.now() - 60000);
  if (typeof document === 'undefined' || !document.hidden) ls.set(visitKey(id), JSON.stringify(next));
  S.baseline = next.base ? new Date(next.base) : null;
  return (S.baseline ? +S.baseline : null) !== before;
}
// Filters and sort order: personal, one view per member in this browser. A stored view naming members (author filter,
// favourites of another member) is read against the household as it is now (filters.js sanitizeView).
const viewKey = id => `appart.view.${id || 'x'}`;
export const viewMembers = () => ({ me: S.profile, members: scorers().map(m => m.id), all: members().map(m => m.id) });
function loadView(id = S.me) { let raw = null; try { raw = JSON.parse(ls.get(viewKey(id)) || 'null'); } catch { /* damaged: defaults */ } S.view = sanitizeView(raw, viewMembers()); }
export function saveView() { syncOrder(S.view); ls.set(viewKey(S.me), JSON.stringify(S.view)); emit('view'); }
export const viewCtx = () => ({ settings: S.settings, now: S.now, baseline: S.baseline, stateOf, ratingOf: g => { const r = ratingOfGroup(g); return r ? r.rating : null; },
  enteredOf: S.statusLogOff ? null : enteredOfGroup, me: S.profile, members: scorers().map(m => m.id) });
// A viewer chooses whose formula the page shows; everything is scored again with it at once.
export function setLens(id) {
  if (can('score') || !scorers().some(m => m.id === id)) return;
  const changed = id !== S.profile;
  S.profile = id; ls.set(lensKey(), id);
  if (!peers().some(m => m.id === S.peer)) S.peer = pickPeer();
  if (changed) rescore();
  emit('profile');
}
// Choose the member the lens is compared with (several other scoring members).
export function setPeer(id) {
  if (!peers().some(m => m.id === id) || id === S.peer) return;
  S.peer = id; ls.set(peerKey(), id);
  rescore();
  emit('profile');
}
// The formula the peer's score is read with: the one stored for it (never unsaved edits of this tab), effective.
// null when there is nobody to compare with.
export const otherFormula = () => (!S.formulaOff && S.peer && S.savedFormulas[S.peer] ? effectiveOf(S.savedFormulas[S.peer]) : null);
export const peerFormula = otherFormula;
// Rename a member: myself, or anyone for an owner (PATCH api/household/members/{id}).
export async function renameMember(id, name) {
  const r = await send('PATCH', `api/household/members/${encodeURIComponent(id)}`, { name });
  const m = members().find(x => x.id === id); if (m) m.name = r.name;
  if (S.meResp && S.meResp.member && S.meResp.member.id === id) S.meResp.member.name = r.name;
  emit('profile');
  return r;
}
// Take the answers of api/me and api/household (loadAll, reloadHousehold; the tests give their own household).
export function adopt(meR, hh) {
  S.meResp = meR || null; S.household = hh || null; setMe(meR); setHousehold(hh); touchFormula();
  S.me = me() ? me().id : null;
  // what the household changes in the page (lot H): its destinations and custom criteria in the questions, the
  // questions it leaves out, the ranges, chips and sort keys of its kind (rent or buy) in the filters
  setDestinations(destinations()); setCustomCriteria(customCriteria());
  S.hiddenQuestions = hiddenQuestions(S.household ? S.household.criteria : null, S.household ? S.household.destinations : null);
  setKind(S.household);
}
// Choose the lens and the peer again (the household or the session changed).
export function seat() { S.profile = pickLens(); S.peer = pickPeer(); }
// Read the household again (after the settings page changed it): destinations, criteria, members. Everything is
// scored again with the new effective formulas.
export async function reloadHousehold() {
  const [m, hh, formula] = await Promise.all([api('api/me'), api('api/household'), api('api/formula').catch(() => null)]);
  adopt(m, hh);
  readFormulas(formula, null, { keep: true });
  seat(); loadView(S.me);
  rescore();
  emit('profile');
}

const ORDER = { active: 0, missing: 1, removed: 2 };
// How many photos a publication has, as the order of the publications of a flat has always counted them (8 at most:
// what the list used to carry). The list now holds fewer addresses than that: `photo_count` says the real number.
const photoRank = m => Math.min(8, isNum(m.photo_count) ? m.photo_count : (m.photos || []).length);
// ---- a flat published several times: what the card says about the other publications
export const floorName = n => (n === 0 ? 'rez-de-chaussée' : n === 1 ? '1er étage' : `${n}e étage`);
// Gap between a publication's rent and the one the card shows: "+70 €", "−15 €", "même prix"; null when a rent is unknown.
// Two publications of a sale: the gap of their prices (deal.pubDiff).
export function priceGap(m, base) {
  const d = deal.pubDiff(m, base);
  if (d.kind === 'buy') return d.text;
  if (!isNum(m.rent) || !isNum(base.rent)) return null;
  const gap = Math.round(m.rent - base.rent);
  return gap === 0 ? 'même prix' : `${gap > 0 ? '+' : '−'}${fmt0(Math.abs(gap))} €`;
}
// "Publiée 2 fois : aussi à 1 650 € sur Bien'ici (+70 €)". null for a flat published once.
export function pubsText(g) {
  if (g.members.length < 2) return null;
  const base = g.members[0], lots = g.kind === 'lots';
  const parts = g.members.slice(1).map(m => {
    // duplicates review: in a group of lots, a publication of the SAME flat as the one shown is said so ("même logement")
    const flat = lots && base.dup && m.dup && base.dup.flat != null && m.dup.flat != null ? (m.dup.flat === base.dup.flat ? 'même logement' : 'autre lot') : null;
    const extra = [flat, lots && isNum(m.floor) ? floorName(m.floor) : null, priceGap(m, base), m.status === 'removed' ? 'retirée' : null].filter(Boolean).join(', ');
    const p = deal.isSale(m) ? m.price : m.rent;
    return `${isNum(p) ? `à ${euro(p)} ` : ''}sur ${sourceName(m.source)}${extra ? ` (${extra})` : ''}`;
  });
  const nFlats = lots && g.dup && g.dup.n_flats && g.dup.n_flats < g.members.length ? g.dup.n_flats : null;      // several publications of one lot
  return lots ? `${nFlats || g.members.length} lots jumeaux du même programme${nFlats ? ` (${g.members.length} annonces)` : ''} : aussi ${parts.join(', ')}` : `Publiée ${g.members.length} fois : aussi ${parts.join(', ')}`;
}
const MERGED_GALLERY = new Set(['photos_merged', 'photos_pubs', 'photos_sources', 'photos_unverified', 'photos_own_at', 'photo_count_merged', 'photo_count_main', 'photo_count_hidden',
  'photos_merged_kinds', 'photos_kinds', 'plan']);      // ... and what the photos are: they go with the photos shown, never another publication's
// "Aussi dans l'annonce Bien'ici" / "Photo de l'annonce SeLoger": which publications show photo i of a merged gallery
// (shown in the full-screen viewer). null for a flat published once, or when only the publication shown has it.
// A photo the server could not compare with the others (never received: it may repeat one of them) says so: those
// come last in the gallery, and this line is their separator.
export function photoNote(g, i) {
  const src = g.l.photos_sources && g.l.photos_sources[i], own = g.members[0] && g.members[0].key;
  if (!Array.isArray(src) || !src.length) return null;
  const site = k => sourceName(String(k).split(':')[0]);
  if (Array.isArray(g.l.photos_unverified) && g.l.photos_unverified.includes(i)) return `Photos de l'annonce ${[...new Set(src.map(site))].join(', ')}, non comparées — peuvent répéter les précédentes`;
  const names = [...new Set(src.filter(k => k !== own).map(site))];
  if (!names.length) return null;
  return `${src.includes(own) ? 'Aussi dans' : 'Photo de'} l'annonce ${names.join(', ')}`;
}
// `all`: also the photos shown on request only (photos_all); else those of `photos`.
// What a photo is when it is not an ordinary photo (server: "Photo kinds"; the dwelling's floor plan comes first).
// The full listing says it for each photo (`photos_kinds`, parallel to the photos shown); the list only says that
// the gallery opens on the plan (`plan`), which is enough to name the first photo of a card not fetched yet.
const KIND_LABEL = { plan: 'Plan', plan_own: 'Plan', plan_unknown: 'Plan', plan_3d: 'Plan 3D', plan_other: 'Autre plan du programme' };
export const kindLabel = (l, i) => (Array.isArray(l.photos_kinds) ? KIND_LABEL[l.photos_kinds[i]] || null : (i === 0 && l.plan && !l.photos_more ? 'Plan' : null));
// Line shown under photo i in the full-screen viewer: what it is ("Plan"), then where it is from. null: nothing to say.
export function photoNotes(g, all = false) {
  const l = g.l;
  if (!l.photos_sources && !Array.isArray(l.photos_kinds) && !l.plan) return null;
  return ((all ? l.photos_all : l.photos) || []).map((_, i) => [kindLabel(l, i), l.photos_sources ? photoNote(g, i) : null].filter(Boolean).join(' · ') || null);
}
export const looseText = n => `${n} photo${n > 1 ? 's' : ''} non comparée${n > 1 ? 's' : ''}`;
// Counter of a merged gallery: the photos that could not be compared are counted apart ("3 / 29 + 29 non comparées",
// then "non comparée 2 / 29"). `n`: photos that can be browsed now. An ordinary gallery: "3 / 29".
export function photoCount(l, i, n) {
  if (!l.photo_loose) return `${i + 1} / ${Math.max(n, l.photo_count || 0)}`;
  return i < l.photo_main ? `${i + 1} / ${l.photo_main} + ${looseText(l.photo_loose)}` : `non comparée ${i - l.photo_main + 1} / ${l.photo_loose}`;
}
// What the full-screen viewer needs to count them apart and to offer the ones shown on request only.
export const galleryExtra = g => (g.l.photo_loose ? { main: g.l.photo_main, hidden: g.l.photo_hidden || 0, all: () => ({ photos: g.l.photos_all, notes: photoNotes(g, true) }) } : null);
const aeRank = a => (a && a.score != null ? ({ regle: 1, texte: 2, partiel: 2 })[a.basis] || 3 : 0);
// The best-documented member, its unknown fields filled from the others.
function mergeMembers(members) {
  const l = { ...members[0] };
  for (const m of members.slice(1)) {
    for (const f of Object.keys(m)) {
      if (MERGED_GALLERY.has(f)) continue;      // the merged gallery is the primary's flat's: never another lot's
      if (l[f] == null && m[f] != null) l[f] = m[f];
      else if (f === 'photos' && !l.photos.length) { l.photos = m.photos; l.photo_count = m.photo_count; l.photos_kinds = m.photos_kinds || null; l.plan = m.plan; }
      else if ((f === 'summer' || f === 'aesthetic' || f === 'capped' || f === 'outdoor' || f === 'layout') && l[f] && m[f] && typeof l[f] === 'object' && !Array.isArray(l[f])) {
        // aesthetic: a note of interior photos beats an estimate from the text, which beats the rule, whichever publication
        // has it; `basis` goes with its own score and `floor` with its own parquet answer, never another publication's
        l[f] = { ...l[f] };
        if (f === 'aesthetic' && aeRank(m[f]) > aeRank(l[f])) { l[f].score = m[f].score; if (m[f].basis) l[f].basis = m[f].basis; else delete l[f].basis; if (m[f].lots) l[f].lots = m[f].lots; else delete l[f].lots; }
        const own = f === 'aesthetic' ? { basis: l[f].score != null, lots: l[f].score != null, floor: l[f].parquet != null } : {};
        for (const sf of Object.keys(m[f] || {})) if (l[f][sf] == null && m[f][sf] != null && !own[sf]) l[f][sf] = m[f][sf];
      }
    }
  }
  // Merged gallery (server: union of the photos of every publication of the flat, one per distinct picture, best
  // copy kept): the card's photos. The full listing has it whole (`photos_merged`; `photos_sources[i]` = positions in
  // `photos_pubs` of the publications showing photo i, turned into their keys here). The list only says its size
  // (`photo_count_merged`): the card starts with the publication's own first photos and fetches the rest at the
  // first use of its carousel (`photos_more`, cards.js). Each member keeps its own `photos`.
  // The photos the server could not compare come last: `photo_main` photos before them (the counter), `photo_loose`
  // of them, of which the last `photo_hidden` are shown on request only (`photos` = without them, `photos_all` = all).
  const p = members[0];
  // A gallery without a merged one: the list holds its first photos only (`photo_count` says how many there are);
  // `photos_rest` = how many are still to fetch, with the full listing, at the first use of the carousel (cards.js).
  l.photos_sources = l.photos_unverified = l.photos_own_at = l.photos_all = null; l.photos_more = false; l.photo_main = null; l.photo_loose = l.photo_hidden = 0; l.photos_rest = 0;
  if (Array.isArray(p.photos_merged) && p.photos_merged.length) {
    const pubs = p.photos_pubs || [], all = p.photos_merged, main = isNum(p.photo_count_main) ? p.photo_count_main : all.length;
    l.photo_main = main; l.photo_loose = all.length - main; l.photo_hidden = Math.min(p.photo_count_hidden || 0, l.photo_loose);
    l.photos_all = all; l.photos = l.photo_hidden ? all.slice(0, all.length - l.photo_hidden) : all; l.photo_count = main;
    l.photos_sources = Array.isArray(p.photos_sources) ? p.photos_sources.map(s => (s || []).map(k => pubs[k]).filter(Boolean)) : null;
    l.photos_unverified = Array.isArray(p.photos_unverified) ? p.photos_unverified : null;
    l.photos_kinds = Array.isArray(p.photos_merged_kinds) ? p.photos_merged_kinds : null;      // parallel to the merged photos
    l.photos_own_at = Array.isArray(p.photos_own_at) ? p.photos_own_at : null;
  } else if (isNum(p.photo_count_merged) && p.photo_count_merged > 0) {
    l.photo_main = isNum(p.photo_count_main) ? p.photo_count_main : p.photo_count_merged; l.photo_loose = p.photo_count_merged - l.photo_main;
    l.photo_hidden = p.photo_count_hidden || 0; l.photo_count = l.photo_loose ? l.photo_main : Math.max(l.photo_main, p.photos.length); l.photos_more = true;
  } else if (Array.isArray(l.photos) && isNum(l.photo_count) && l.photo_count > l.photos.length) l.photos_rest = l.photo_count - l.photos.length;
  // The energy estimate belongs to the flat, not to a publication: when the publication shown has none, the total
  // is its own rent plus the estimate of another publication of the same flat.
  if (!l.total_cost_complete && isNum(l.rent)) {
    const m = members.find(x => x.total_cost_complete && isNum(x.energy_cost_month));
    if (m) { l.energy_cost_month = m.energy_cost_month; l.total_cost_month = Math.round(l.rent + m.energy_cost_month); l.total_cost_complete = true; if (m.energy_cost_detail) l.energy_cost_detail = m.energy_cost_detail; }
  }
  return l;
}
// The list holds a slim version of each listing. The detail needs everything (description, every photo, history,
// transit breakdown, neighbourhood figures): fetched when a detail opens, kept in memory.
const fullCache = new Map();
export async function fullOf(g) {
  const members = await Promise.all(g.members.map(async m => {
    const hit = fullCache.get(m.key);
    if (hit && hit.last_seen === m.last_seen) return hit;
    const full = await api(`api/listing?key=${encodeURIComponent(m.key)}`);
    fullCache.set(m.key, full);
    if (fullCache.size > 200) fullCache.delete(fullCache.keys().next().value);
    return full;
  }));
  // same group (score, state, key) seen through its prototype, with the full listing and members on top
  return Object.assign(Object.create(g), { l: mergeMembers(members), members, base: g });
}
// Text search also covers the descriptions, which the list does not hold: the server answers with matching keys.
// Only the free words and bare numbers of the query go there (search.js); it answers per word, and the page combines
// that with what it matches itself (an exact rent, a postal code, a reference).
let searchSeq = 0;
export async function serverSearch(q) {
  const seq = ++searchSeq, query = parseQuery(q).text;
  if (query.length < 2) { S.searchHit = null; return true; }
  try { const r = await api(`api/search?q=${encodeURIComponent(query)}`); if (seq !== searchSeq) return false; S.searchHit = { q: query, keys: new Set(r.keys), words: r.words && typeof r.words === 'object' ? new Map(Object.entries(r.words).map(([w, ks]) => [w, new Set(ks)])) : null }; return true; }
  catch { return false; }
}
// One group per duplicate set (one flat published several times, on one site or several, at one price or several).
// The merged listing takes the primary publication (the cheapest still online) and fills its unknown fields from
// the others, so a card shows everything any of the publications says, at the lowest price asked.
export function buildGroups(listings) {
  const map = new Map();
  for (const l of listings) {
    const k = l.dup_group || l.key;
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(l);
  }
  const groups = [];
  for (const [key, members] of map) {
    // the primary publication first: the backend names it (the cheapest still online); an older backend does not,
    // and the best-documented member comes first as before
    const prim = m => (m.dup && m.dup.primary ? 0 : 1);
    members.sort((a, b) => prim(a) - prim(b) || (ORDER[a.status] ?? 3) - (ORDER[b.status] ?? 3) || (photoRank(b) - photoRank(a)) || (a.key < b.key ? -1 : 1));
    const l = mergeMembers(members);
    const dup = members.length > 1 ? (members.find(m => m.dup) || {}).dup || null : null;
    const firsts = members.map(m => parseDate(m.first_seen)).filter(Boolean);
    const status = members.some(m => m.status === 'active') ? 'active' : members.some(m => m.status === 'missing') ? 'missing' : 'removed';
    const removed = members.map(m => parseDate(m.removed_at)).filter(Boolean);
    const canon = members.slice().sort((a, b) => (a.key < b.key ? -1 : 1))[0];      // stable member: carries the short code of the group
    groups.push({
      key, members, l, status, canon, code: canon.code || null,
      kind: dup ? dup.kind : 'same', dup,          // 'lots': twin lots of one programme, not one flat
      firstSeen: firsts.length ? new Date(Math.min(...firsts)) : null,
      removedAt: status === 'removed' && removed.length ? new Date(Math.max(...removed)) : null,
      search: [l.title, l.city, l.postal_code, l.description, l.agency, l.address, ...members.map(m => m.source)].filter(Boolean).join(' ').toLowerCase(),
      result: null,
    });
  }
  return groups;
}
function index() {
  S.byKey = new Map(S.groups.map(g => [g.key, g]));
  S.byCode = new Map();
  for (const g of S.groups) for (const m of g.members) { if (m.code) S.byCode.set(m.code, g); S.byKey.set(m.key, S.byKey.get(m.key) || g); }
}

// ---- the lean list (server: dash/adapter.py, "lean list"). The first answer of api/listings?v=3 is small: nulls are
// left out (`shape` lists the keys to put back), each listing has its first photos only, the minutes to the hubs of
// the older station model are not in it (`hubs: 'lazy'`), and the flats no profile sees by default come in a second
// answer (`rest: {count, tag}`), asked right after the first paint. A server that does not know the lean list answers
// with every listing in full: nothing below changes anything then. v=3 (§6.3): the listings carry `dest`, the value
// of each destination of the household (null: not computed yet). The server answers the lean list to any v at least
// its own version, so a server still at version 2 answers this request the same way (without `dest`: the page then
// reads the aliases l.drive and l.paris, scoring.js destValue).
const LIST = 'api/listings?v=3';
function fill(o, shape, path) {
  for (const k of shape[path] || []) if (!(k in o)) o[k] = null;
  for (const k of Object.keys(o)) {
    const v = o[k], p = path ? `${path}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v) && shape[p]) fill(v, shape, p);
  }
}
// Lean listings -> the listings the page has always read (every key present, null when unknown). In place.
export function inflate(data) {
  const shape = data && data.shape;
  if (!shape || !Array.isArray(data.listings)) return data;
  for (const l of data.listings) {
    fill(l, shape, '');
    if (l.key == null) l.key = `${l.source}:${l.source_id}`;
    if (!Array.isArray(l.photos)) l.photos = [];
    if (l.paris) { l.paris.hubs ||= {}; l.paris.stations ||= []; }
  }
  return data;
}
// Every listing in one go (both parts), for a reload of the data: nothing is swapped before all of it is here.
// 409 on the second part = the listings changed between the two answers: read again.
async function fetchList() {
  for (let attempt = 0; ; attempt++) {
    const data = inflate(await api(LIST));
    if (!data.rest || !data.rest.count) return data;
    try {
      const r = await api(`${LIST}&part=rest&tag=${encodeURIComponent(data.rest.tag)}`);
      data.listings = data.listings.concat(inflate({ shape: data.shape, listings: r.listings }).listings); data.rest = null;
      return data;
    } catch (e) { if (e.status !== 409 || attempt >= 2) throw e; }
  }
}
// The second part, after the first paint: its flats are added to the ones already here (their groups and cards are
// not touched), scored, and the page is told ('more') so that counts, filters, map, market and comparison see them.
// Until then S.pending says that some are missing; a failure is said too, never silent.
let partSeq = 0, gaveWay = false;
const waiters = [];
export const whenWhole = () => (S.pending === 'loading' ? new Promise(done => waiters.push(done)) : Promise.resolve());
const settled = () => { for (const done of waiters.splice(0)) done(); };
const sleep = ms => new Promise(done => setTimeout(done, ms));
export function addListings(more) {
  const have = new Set(S.listings.map(l => l.key)), fresh = more.filter(l => !have.has(l.key));
  applyHubs(fresh);
  S.listings = S.listings.concat(fresh);
  const groups = buildGroups(fresh);
  // a flat with publications in both parts (never sent that way; a regrouping made meanwhile): every group is built again
  const rebuilt = groups.some(g => S.byKey.has(g.key) || g.members.some(m => S.byKey.has(m.key)));
  if (rebuilt) { S.groups = buildGroups(S.listings); index(); rescore(); }
  else { S.groups = S.groups.concat(groups); index(); const o = otherFormula(); for (const g of groups) { g.result = score(g.l, S.settings); g.other = otherResult(g.l, o); } }
  return { added: groups.length, rebuilt };
}
async function loadRest(rest, shape) {
  const seq = ++partSeq;
  S.pending = 'loading';
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const r = await api(`${LIST}&part=rest&tag=${encodeURIComponent(rest.tag)}`);
      if (seq !== partSeq) return;                   // the data was reloaded meanwhile, in full
      const done = addListings(inflate({ shape, listings: r.listings }).listings);
      S.pending = null; settled(); emit('more', done);
      return;
    } catch (e) {
      if (seq !== partSeq) return;
      // the listings changed since the first part: app.js reloads the data, both parts (S.pending is settled by that reload)
      if (e.status === 409) { gaveWay = true; emit('stale'); return; }
      if (attempt < 2) await sleep(1200 * (attempt + 1));
      if (seq !== partSeq) return;
    }
  }
  S.pending = 'failed'; settled(); emit('more', { failed: true });      // the page says so and offers to try again (a reload of the data)
}
// ---- minutes to every hub (older station model): only read by a formula that weighs a destination other than
// Châtelet alone (the computed journeys go to Châtelet). The lean list leaves them out; they are fetched once, the
// first time such a formula scores, and put back on the listings.
let hubsLazy = false, hubsData = null, hubsJob = null, hubsRetry = 0;
const usesHubs = s => { if (!s || !s.paris) return false; const ws = Object.entries(s.paris.hubs || {}).filter(e => e[1] > 0); return !(ws.length === 1 && ws[0][0] === DOOR_HUB); };
const needHubs = () => hubsLazy && (usesHubs(S.settings) || usesHubs(otherFormula()));
function applyHubs(listings) { if (hubsData) for (const l of listings) { const hb = hubsData[l.key]; if (hb && l.paris) l.paris.hubs = hb; } }
const fetchHubs = () => api(`${LIST}&part=hubs`).then(r => r.hubs || {});
function ensureHubs() {
  return (hubsJob ||= fetchHubs().then(hb => { hubsData = hb; applyHubs(S.listings); }).finally(() => { hubsJob = null; }));
}

// Not awaited: the freshness card is redrawn when the answer comes ('feeds').
function loadCaptures() {
  api('api/capture/status').then(r => { S.captures = (r.captures && r.captures.last_by_site) || undefined; }, () => { S.captures = undefined; }).then(() => emit('feeds'));
}
// The stored formulas (api/formula), in the page's shape: one per scoring member (a member without one yet gets the
// household's defaults). keep: unsaved edits of this tab are kept (a reload of the household does not lose them).
// shared: the former shared formula (api/settings), the fallback of a page whose lens has no formula.
export function readFormulas(formula, shared, { keep = false } = {}) {
  const base = defaultsFor(S.household), drafts = keep ? S.formulas : {}, saved = S.savedFormulas;
  S.savedFormulas = { none: shared !== null ? mergeSettings(shared && shared.settings, base) : saved.none }; S.formulaMeta ||= {};
  S.formulaOff = !formula || !formula.formulas;
  for (const m of scorers()) {
    const f = (formula && formula.formulas && formula.formulas[m.id]) || {};
    S.savedFormulas[m.id] = mergeSettings(f.settings || null, base);
    S.formulaMeta[m.id] = { state: f.state || 'settled', base: f.base ? mergeSettings(f.base, base) : null, sofaCut: droppedSofaCut(f.settings) };
  }
  S.formulas = Object.fromEntries(Object.entries(S.savedFormulas).map(([k, v]) => [k,
    drafts[k] && saved[k] && JSON.stringify(drafts[k]) !== JSON.stringify(saved[k]) ? mergeSettings(drafts[k], base) : clone(v)]));
  touchFormula();
}
export async function loadAll() {
  let data = null;
  try {
    // api/me first in spirit: no session = the sign-in page (api() goes there on a 401). api/household: the members,
    // destinations, criteria; an older server without it still gets a page (the seed's two destinations).
    let meR, hh, settings, state, formula, contact, log;
    [meR, hh, data, settings, state, formula, contact, log] = await Promise.all([api('api/me'), api('api/household').catch(e => { if (e.status === 401) throw e; return null; }),
      api(LIST).then(inflate), api('api/settings').catch(() => null), api('api/state'),
      api('api/formula').catch(() => null), api('api/contact').catch(() => null), api('api/status-history').catch(() => null)]);
    adopt(meR, hh);
    // the profile chosen in this browser before the accounts is not read any more (§2.4): the session says who is here
    ls.del('appart.profile'); ls.del('appart.switchNote');
    readContact(contact); readStatusLog(log);
    S.db = data.db; S.listings = data.listings; S.sources = data.sources || []; S.generatedAt = parseDate(data.generated_at);
    S.mail = data.mail; loadCaptures();
    S.now = S.generatedAt || new Date();
    S.states = state.states || {};
    readFormulas(formula, settings || {});
    seat();
    visitTick(S.me); loadView(S.me);
    S.groups = buildGroups(S.listings); index();
    // answers of the Questions page; a server not restarted yet has no such endpoint: answers then live in this tab only
    // read through migrateAnswers: the answers of the former 4 m sofa are those of "grand séjour" (questions.js)
    try { const raw = (await api('api/answers')).answers || {}; answerAliases = {}; S.answers = Object.fromEntries(Object.entries(raw).map(([p, a]) => [p, migrateAnswers(a, (answerAliases[p] = {}))])); S.answersOff = false; }
    catch { S.answers = {}; S.answersOff = true; }
    await separateFormula();
    hubsLazy = data.hubs === 'lazy'; hubsData = null;
    if (needHubs()) await ensureHubs().catch(() => {});      // a formula that reads them: before the first score
  } catch (e) { S.loadError = e.message; S.loadStatus = e.status || null; }
  S.loaded = true;
  rescore();
  // the flats no member sees by default: asked now, merged in when they come (the first paint does not wait)
  if (!S.loadError && data && data.rest && data.rest.count) loadRest(data.rest, data.shape);
}

// Reload the listings without touching the scoring settings (saved or not). Returns the keys of the groups that
// appeared and of those whose data changed (their cards must be rebuilt).
export async function refreshData() {
  let data, state, contact, log;
  try { [data, state, contact, log] = await Promise.all([fetchList(), api('api/state'), api('api/contact').catch(() => undefined), api('api/status-history').catch(() => undefined)]); }
  catch (e) {                                        // the second part gave way to this reload, which failed: said, not silent
    if (S.pending === 'loading' && gaveWay) { S.pending = 'failed'; settled(); emit('more', { failed: true }); }
    throw e;
  }
  const lazy = data.hubs === 'lazy', hubs = lazy && (hubsData || usesHubs(S.settings) || usesHubs(otherFormula())) ? await fetchHubs().catch(() => null) : null;
  partSeq++; S.pending = null; gaveWay = false;      // every listing is in `data`: a second part still on its way is dropped
  hubsLazy = lazy; hubsData = hubs; applyHubs(data.listings);
  const before = new Map(S.groups.map(g => [g.key, JSON.stringify(g.members)]));
  S.db = data.db; S.listings = data.listings; S.sources = data.sources || []; S.generatedAt = parseDate(data.generated_at);
  S.mail = data.mail; loadCaptures();
  S.now = S.generatedAt || new Date(); S.states = state.states || {}; S.loadError = null;
  if (contact) readContact(contact);            // ratings changed by the other meanwhile (a failed read keeps what is here)
  if (log) readStatusLog(log);
  S.groups = buildGroups(S.listings); index();
  rescore(); settled();
  const added = [], changed = [];
  for (const g of S.groups) {
    const old = before.get(g.key);
    if (old === undefined) { added.push(g.key); if (before.size) S.freshKeys.add(g.key); }
    else if (old !== JSON.stringify(g.members)) changed.push(g.key);
  }
  if (visitTick() && before.size) S.freshKeys = new Set(added);      // back after a long absence: a new visit starts here
  return { added: before.size ? added : [], changed, removed: [...before.keys()].filter(k => !S.groups.some(g => g.key === k)) };
}

// A formula as the server gives it back, in the page's shape (the household's defaults under it).
const readFormula = x => mergeSettings(x, defaultsFor(S.household));
// One-time step, the first time a page loads after the formulas were separated: my formula is still the copy of the
// former shared one (state "copy"). If I answered questions it is recomputed from MY answers alone (state
// "recomputed": the page then shows the notice once, with an undo); else the copy is kept. Each member does it for
// themself (the server takes a formula from its own member only); `expect` keeps two pages from doing it twice.
async function separateFormula() {
  const p = S.me;
  if (S.formulaOff || S.answersOff || !p || !can('score')) return;
  const meta = S.formulaMeta[p]; if (!meta || meta.state !== 'copy') return;
  const m = migrateFormula(S.savedFormulas[p], S.answers[p] || {});
  try {
    const r = await send('PUT', 'api/formula', { settings: storable(m.settings), state: m.changed ? 'recomputed' : 'settled', expect: 'copy' });
    S.savedFormulas[p] = readFormula(r.settings); S.formulas[p] = clone(S.savedFormulas[p]); touchFormula();
    S.formulaMeta[p] = { state: r.state, base: r.base ? readFormula(r.base) : meta.base };
  } catch { /* tried again at the next load */ }
}
// The 4 m sofa cut of a stored formula is dropped when it is read (scoring.js, mergeSettings; 22/11/2026). The first time
// its member loads the page, the page says so once (true) and stores the formula without it, so the note never comes back.
export async function ackSofaCut() {
  const p = S.me, m = p && can('score') && !S.formulaOff ? S.formulaMeta[p] : null;
  if (!m || !m.sofaCut || m.state === 'copy') return false;
  m.sofaCut = false;
  try { const r = await send('PUT', 'api/formula', { settings: storable(S.savedFormulas[p]) }); S.savedFormulas[p] = readFormula(r.settings); } catch { /* told anyway; told again next time */ }
  return true;
}
// My one-time notice ("ta formule ne dépend plus des réponses des autres"): my formula before (the copy of the shared
// one) and now, or null when there is nothing to say.
export function formulaNotice() {
  const m = S.me && can('score') && !S.formulaOff ? S.formulaMeta[S.me] : null;
  return m && m.state === 'recomputed' && m.base ? { before: effectiveOf(m.base), after: effectiveOf(S.savedFormulas[S.me]) } : null;
}
// Close the notice: keep the recomputed formula (undo false) or go back to the copy of the shared one (undo true).
export async function settleFormula(undo = false) {
  const p = S.me, m = p && S.formulaMeta[p]; if (!m) return;
  const r = await send('PUT', 'api/formula', { settings: storable(undo && m.base ? m.base : S.savedFormulas[p]), state: 'settled' });
  S.savedFormulas[p] = readFormula(r.settings); S.formulas[p] = clone(S.savedFormulas[p]); m.state = r.state; touchFormula();
  rescore();
}

// Every flat scored with the lens member's effective formula (g.result: what is shown, sorted, filtered, coloured)
// and, for information only, with the peer's own formula (g.other: {score, cut, cuts}, or null). Never mixed.
export function rescore() {
  touchFormula();
  const s = S.settings, o = otherFormula(); setLines(s); for (const g of S.groups) { g.result = score(g.l, s); g.other = otherResult(g.l, o); }
  // a formula that weighs another hub than the computed journeys' (a slider of the panel, the peer's): the minutes to
  // the hubs are fetched once, then everything is scored again and the page told ('more'); said meanwhile (S.hubsPending)
  if (needHubs() && !hubsData && !hubsJob && Date.now() >= hubsRetry) {
    S.hubsPending = true;
    ensureHubs().then(() => { S.hubsPending = false; rescore(); emit('more', { hubs: true }); },
      () => { S.hubsPending = false; hubsRetry = Date.now() + 15000; emit('more', { hubs: true, failed: true }); });
  }
}

// ---- user state of a group = its members' states merged
// status: the freshest (shared by the household); favs: union of the members who starred any publication;
// thread: every note of every publication, oldest first. favourite: starred by the lens member (me, for a member).
export function stateOf(g) {
  let status = 'nouveau', at = '';
  const favs = new Set(), favAt = {}, notes = new Map();
  for (const m of g.members) {
    const s = S.states[m.key]; if (!s) continue;
    if (s.status && (s.updated_at || '') >= at && (s.updated_at || s.status !== 'nouveau')) { status = s.status; at = s.updated_at || ''; }
    for (const p of s.favs || (s.favourite ? ['*'] : [])) { favs.add(p); if (s.fav_at && s.fav_at[p] && (!favAt[p] || s.fav_at[p] > favAt[p])) favAt[p] = s.fav_at[p]; }
    for (const n of s.thread || (s.notes ? [{ id: 'legacy-' + m.key, profile: null, text: s.notes, at: s.updated_at }] : [])) notes.set(n.id, n);
  }
  return { status, favs: [...favs].sort(), favAt, favourite: favs.has(S.profile), thread: [...notes.values()].sort((a, b) => ((a.at || '') < (b.at || '') ? -1 : 1)) };
}
const entry = key => (S.states[key] ||= { status: 'nouveau', favs: [], fav_at: {}, thread: [], updated_at: null });
const FAIL = "L'enregistrement a échoué, la modification est annulée. Vérifiez la connexion puis réessayez.";
const READ_ONLY = 'Accès en lecture seule : cette modification est réservée aux membres du foyer.';
// May this session change shared things (status, star, note, rating)? A viewer, or a page opened with a token, may not.
export const canWrite = () => can('write');
// ... and its own formula and answers?
export const canScore = () => can('score') && !!S.me && S.profile === S.me;
const refuse = () => { emit('error', READ_ONLY); return false; };
// Optimistic writes: the page changes at once; on a failed save the change is rolled back and an error is shown.
async function optimistic(g, apply, save) {
  const before = g.members.map(m => [m.key, S.states[m.key] ? clone(S.states[m.key]) : undefined]);
  apply();
  emit('state', g);
  try { await save(); return true; }
  catch (e) {
    for (const [k, v] of before) { if (v) S.states[k] = v; else delete S.states[k]; }
    emit('state', g); emit('error', FAIL);
    return false;
  }
}
// Every publication of the flat gets the status, signed by the member of the session (the history: who, when; the
// server takes the author from the session). undo: puts back the status a change replaced; the server then drops that
// change from the history (the former one keeps its author and date) rather than recording a new one.
export function setStatus(g, status, { undo = false } = {}) {
  if (!canWrite()) return Promise.resolve(refuse());
  const now = new Date().toISOString(), author = S.me || null;
  const logBefore = g.members.map(m => [m.key, S.statusLog[m.key] ? S.statusLog[m.key].map(e => ({ ...e })) : undefined]);
  return optimistic(g, () => {
    for (const m of g.members) {
      const e = entry(m.key), from = e.status || 'nouveau';
      if (!S.statusLogOff) applyChange(S.statusLog, m.key, from, status, author, now, undo);
      e.status = status; e.updated_at = now;
    }
  }, () => Promise.all(g.members.map(m => send('PUT', 'api/state', { source: m.source, source_id: m.source_id, status, ...(undo ? { undo: true } : {}) })))
    .catch(err => { for (const [k, v] of logBefore) { if (v) S.statusLog[k] = v; else delete S.statusLog[k]; } throw err; }));
}
// {status, profile (null: unknown), at} of the moment the flat entered its current status, or null (statuslog.js).
export const enteredOfGroup = g => (S.statusLogOff ? null : enteredIn(g.members.map(m => m.key), S.statusLog, stateOf(g).status));
// The changes of a flat's status, oldest first (the detail sheet's short history); [] without the history.
export const statusChanges = (g, max) => (S.statusLogOff ? [] : changesIn(g.members.map(m => m.key), S.statusLog, max));
// My star (the member of the session; the server takes it from the session).
export function setFav(g, on_) {
  const p = S.me, now = new Date().toISOString();
  if (!p || !canWrite()) return Promise.resolve(refuse());
  return optimistic(g, () => {
    for (const m of g.members) {
      const e = entry(m.key); e.favs = (e.favs || (e.favourite ? ['*'] : [])).filter(x => x !== p); e.fav_at ||= {};
      if (on_) { e.favs.push(p); e.fav_at[p] = now; } else delete e.fav_at[p];
      e.favourite = e.favs.length > 0;
    }
  }, () => Promise.all(g.members.map(m => send('PUT', 'api/favourite', { source: m.source, source_id: m.source_id, on: on_ }))));
}
export async function addNote(g, text) {
  if (!S.me || !canWrite()) return refuse();
  const m = g.canon, tmp = { id: 'tmp-' + Date.now(), profile: S.me, text, at: new Date().toISOString() };
  let saved = null;
  const ok = await optimistic(g, () => { const e = entry(m.key); e.thread = [...(e.thread || []), tmp]; },
    async () => { saved = await send('POST', 'api/notes', { source: m.source, source_id: m.source_id, text }); });
  if (ok && saved) { const e = entry(m.key); e.thread = e.thread.map(n => (n === tmp ? saved : n)); emit('state', g); }
  return ok;
}
export function deleteNote(g, id) {
  if (!canWrite()) return Promise.resolve(refuse());
  return optimistic(g, () => { for (const m of g.members) { const e = S.states[m.key]; if (e && e.thread) e.thread = e.thread.filter(n => n.id !== id); } },
    () => api(`api/notes/${id}`, { method: 'DELETE' }));
}
// May I delete this note: mine, or any for an owner (the server's policy `author`).
export const canDeleteNote = n => canWrite() && typeof n.id === 'number' && (n.profile === S.me || can('settings'));

// ---- contact rating: the shared rating of a flat
// {rating, profile (who set it last), at} or null. Shared by the household; the freshest of the flat's publications.
export const ratingOfGroup = g => (S.contactOff ? null : ratingIn(g.members.map(m => m.key), S.contact.ratings));
const refs = g => g.members.map(m => ({ source: m.source, source_id: m.source_id }));
// Set (1..5) or clear (0) the rating of a flat, for the household. Shown at once, on the card where it is ('state'
// with the flat: nothing is rebuilt); rolled back with an error when the save fails. restore: {at} of the rating an
// undo puts back (it comes back with its date; the server signs it with the member of the session).
export async function setRating(g, rating, restore = null) {
  if (S.contactOff) return false;
  if (!S.me || !canWrite()) return refuse();
  const before = g.members.map(m => [m.key, S.contact.ratings[m.key]]), at = (restore && restore.at) || new Date().toISOString();
  for (const m of g.members) { if (rating) S.contact.ratings[m.key] = { rating, profile: S.me, at }; else delete S.contact.ratings[m.key]; }
  emit('state', g);
  try { await send('PUT', 'api/contact/rating', { items: refs(g), rating, ...(restore && restore.at && rating ? { at: restore.at } : {}) }); return true; }
  catch {
    for (const [k, v] of before) { if (v) S.contact.ratings[k] = v; else delete S.contact.ratings[k]; }
    emit('state', g); emit('error', FAIL);
    return false;
  }
}
// Unsaved changes of my formula in this tab (a viewer's lens is never edited).
export const isDirty = () => JSON.stringify(S.draft) !== JSON.stringify(S.saved);
export const dirtyProfiles = () => Object.keys(S.formulas).filter(k => k !== 'none' && JSON.stringify(S.formulas[k]) !== JSON.stringify(S.savedFormulas[k]));
// Store my formula, and only it (the server takes the member from the session): another member's formula is never
// written from here. Always the stored shape, never the effective formula (its `_` keys, its criteria turned off).
async function putFormula(settings) {
  if (!canScore()) throw new Error('lecture seule');
  // a server without api/formula yet: the former shared formula, written where it always was
  if (S.formulaOff) return readFormula((await send('PUT', 'api/settings', { settings: storable(settings) })).settings);
  const r = await send('PUT', 'api/formula', { settings: storable(settings) });
  if (S.formulaMeta[S.me]) S.formulaMeta[S.me].state = r.state;
  return readFormula(r.settings);
}
export async function saveSettings() {
  S.saved = await putFormula(S.draft);
}
// Back to the household's defaults (not saved yet).
export function resetDraft() { S.draft = defaultsFor(S.household); }
let answerAliases = {};        // {member: {new key: former key}} of the answers renamed at load (migrateAnswers)
// My answer to a question: shown at once, saved behind; rolled back with an error when the save fails.
export async function setAnswer(question, value) {
  const p = S.me; if (!p || !canScore()) return refuse();
  const mine = (S.answers[p] ||= {}), before = mine[question];
  if (value == null) delete mine[question]; else mine[question] = { value, at: new Date().toISOString() };
  if (S.answersOff) return true;
  try {
    await send('PUT', 'api/answers', { question, value });
    // the first write of an answer read under a former id removes that former key, so it never comes back on a reload
    const old = answerAliases[p] && answerAliases[p][question];
    if (old) { delete answerAliases[p][question]; send('PUT', 'api/answers', { question: old, value: null }).catch(() => {}); }
    return true;
  }
  catch { if (before) mine[question] = before; else delete mine[question]; emit('error', FAIL); return false; }
}
// Replace my formula (weights, curves, likes, cuts) and save it. `next`: the stored shape (S.draft and a change);
// an effective formula given here loses its `_` keys. The other members' formulas are untouched.
export async function applySettings(next) {
  S.draft = clone(next); rescore();
  S.saved = await putFormula(S.draft);
}

export const isNew = g => S.freshKeys.has(g.key) || !!(S.baseline && g.firstSeen && g.firstSeen > S.baseline);
// Favourites the other members added since my last visit: [{id, n}] of those who added some.
export function newFavsBy() {
  if (!S.baseline) return [];
  return members().filter(m => m.id !== S.profile).map(m => ({ id: m.id, n: S.groups.filter(g => { const t = stateOf(g).favAt[m.id]; return g.status !== 'removed' && t && parseDate(t) > S.baseline; }).length })).filter(x => x.n);
}
export const otherNewFavs = () => newFavsBy().reduce((a, x) => a + x.n, 0);

// ---- filters
export function counts() {
  const c = { total: S.groups.length, cut: 0, removed: 0, discarded: 0, fresh: 0 };
  for (const g of S.groups) {
    if (g.status === 'removed') { c.removed++; continue; }
    if (g.result.cut) c.cut++;
    if (stateOf(g).status === 'ecarte') c.discarded++;
    if (isNew(g)) c.fresh++;
  }
  return c;
}
// The search box as understood (search.js), parsed once per text typed.
let parsed = { text: null, q: null };
export function searchQuery() { if (parsed.text !== S.filters.text) parsed = { text: S.filters.text, q: parseQuery(S.filters.text) }; return parsed.q; }
// what api/search answered for the free words and numbers of this query ({keys, words}), or null
export const serverHit = q => (S.searchHit && S.searchHit.q === q.text ? S.searchHit : null);
// Flats passing the view's filters and the search box, whatever the order. With S.filters.all and a search, the
// filters, the map's place and the masks (withdrawn, discarded, cut) are ignored: every result of the search.
function matcher(view = S.view) {
  const q = searchQuery(), keys = serverHit(q), ctx = viewCtx();
  const place = S.filters.place, all = S.filters.all && q.terms.length > 0;
  return g => (all || (passes(g, view, ctx) && (!place || place.keys.has(g.key)))) && matchGroup(g, q, keys);
}
// Every flat the search finds, filters and masks ignored (null without a search), and how many of them are shown.
export function searchSplit() {
  const q = searchQuery(); if (!q.terms.length) return null;
  const keys = serverHit(q), hits = S.groups.filter(g => matchGroup(g, q, keys)), m = matcher();
  return { q, hits, shown: hits.filter(m).length };
}
export function filtered() { return S.groups.filter(matcher()); }
// How many withdrawn flats (every publication removed) pass the other filters and the search: the ones the switch
// "Afficher les retirées" hides (or shows, when it is on).
export function withdrawnCount() { const m = matcher({ ...S.view, showRemoved: true }); return S.groups.filter(g => g.status === 'removed' && m(g)).length; }
// How many flats the "Nouveautés" shortcut shows: first detected since my last visit, the other filters kept.
export const newsCount = () => (S.baseline ? S.groups.filter(matcher({ ...S.view, seen: { preset: 'visit' } })).length : 0);
// Does this one flat pass them now? (a card kept in place after a change of its state: app.js)
export const belongs = g => matcher()(g);
export const sorted = (list, opts) => sortGroups(list, S.view.sort, viewCtx(), opts);
export const visible = () => sorted(filtered());
