// The household as the page knows it: the ONLY access of the page to members, destinations, thresholds and criteria
// (docs/ARCHITECTURE.md §4.1). store.js loads GET api/me and GET api/household and hands them over with setMe /
// setHousehold; every other module only reads, through the functions below. Pure: no DOM, no network, no storage.
import { t, list } from './i18n.js';

let meResp = null;        // GET api/me: { member, via, provider, email, capabilities, token }
let hh = null;            // GET api/household: { revision, name, members, destinations, thresholds, criteria, ... }

export function setMe(resp) { meResp = resp || null; }
export function setHousehold(resp) { hh = resp || null; }

// The current member { id, name, role, color, scoring }, or null before api/me (or without an actor).
export function me() { return (meResp && meResp.member) || null; }

// A capability flag of api/me: 'write' | 'score' | 'settings' | 'invite'. The page reads these, never the role.
export function can(cap) { return !!(meResp && meResp.capabilities && meResp.capabilities[cap]); }

const allMembers = () => (hh && Array.isArray(hh.members) ? hh.members : []);
const memberById = id => allMembers().find(m => m.id === id) || null;

// Active members, in the server's order; { scoring: true }: only those who score (no viewers).
export function members({ scoring = false } = {}) {
  return allMembers().filter(m => m.active !== false && (!scoring || m.scoring !== false));
}

// The other scoring members (everyone but the current member).
export function others() {
  const mine = me();
  return members({ scoring: true }).filter(m => !mine || m.id !== mine.id);
}

// Display name of an author: null / undefined = "Auteur inconnu" (rows written before the members existed); a
// disabled member keeps its name; an id the household does not know is shown as it is.
export function memberName(id) {
  if (id === null || id === undefined || id === '') return t('household.unknownAuthor');
  const m = memberById(id);
  return (m && m.name) || String(id);
}

// Rank 0..7 of the member's colour (CSS .m0 .. .m7), or null for an unknown author.
export function memberColor(id) {
  const m = id === null || id === undefined ? null : memberById(id);
  return m && Number.isInteger(m.color) ? m.color : null;
}

// Non-archived destinations, in position order (as served).
export function destinations() { return hh && Array.isArray(hh.destinations) ? hh.destinations : []; }

// "Alice", "Alice et Bruno", "Alice, Bruno et Chloé" ("Alice, Bruno and Chloé" in English).
function names(items) {
  if (items.length <= 1) return items.join('');
  return list(items);
}

// One destination with two derived fields, or null: `mine` = the current member makes this trip (members [] = the
// whole household), `who` = first names of the members concerned, or null for the whole household.
export function dest(id) {
  const d = destinations().find(x => x.id === id);
  if (!d) return null;
  const ids = Array.isArray(d.members) ? d.members : [];
  const m = me();
  return { ...d, mine: ids.length ? !!(m && ids.includes(m.id)) : !!m, who: ids.length ? names(ids.map(memberName)) : null };
}

export function destLabel(id) {
  const d = destinations().find(x => x.id === id);
  return d ? d.label : null;
}

// The first destination of a mode ('drive' | 'transit' | 'bike'), scoring or cutting ones before 'info', or null.
export function primaryDest(mode) {
  const of = destinations().filter(d => d.mode === mode);
  return of.find(d => d.role !== 'info') || of[0] || null;
}

// The destinations that carry a weight in a formula (role 'score').
export function scoredDests() { return destinations().filter(d => d.role === 'score'); }

// Thresholds of usage "display" (§5.3): the default cuts of a formula. null before api/household.
export function thresholds() { return (hh && hh.thresholds) || null; }

// The resolved criteria registry (§8.1), destination criteria included.
export function criteria() { return hh && Array.isArray(hh.criteria) ? hh.criteria : []; }

// Whether a criterion applies: enabled and available. Before api/household everything applies (the page of before);
// an id the registry does not know does not.
export function criterionOn(id) {
  if (!hh || !Array.isArray(hh.criteria)) return true;
  const c = hh.criteria.find(x => x.id === id);
  return !!c && c.enabled !== false && c.available !== false;
}

// { id, label, timezone, packs, map: { center, zoom, emphasis_lines } }, or null.
export function region() { return (hh && hh.region) || null; }

// Rent or buy (docs/ARCHITECTURE.md §10): 'rent' | 'buy'; 'rent' before api/household and for a household that
// never chose.
export function kind() { return hh && hh.search && hh.search.kind === 'buy' ? 'buy' : 'rent'; }

// The household's loan settings in buy (§5.3: down_payment, rate_pct, years, insurance_pct, notary_pct,
// notary_pct_new), or null.
export function finance() { return (hh && hh.finance && typeof hh.finance === 'object') ? hh.finance : null; }

// The custom criteria of the registry (kind 'custom', §8.1), in their order: [] while there is none.
export function customCriteria() { return criteria().filter(c => c && c.kind === 'custom'); }

// The sources of the installation and whether each collects the household's kind: [{id, enabled, supported, reason?}].
export function sources() { return hh && Array.isArray(hh.sources) ? hh.sources : []; }
