// The household's destinations on a flat, in words (docs/ARCHITECTURE.md §6.3). Pure: no DOM, no store, so the
// cards, the comparison and the filters say the same thing and the tests read it directly.
//   l.dest[id]: car and bike {mode, mid, lo, hi, estimate}; transit {mode, door, complete}; null = not computed yet;
//   {stale: true} = being recomputed (shown as such, neither scored nor cutting: scoring.js destValue).
// The seed's transit destination `paris` with the older data (l.paris: stations, hubs) is drawn by journeyview.js
// and cards.js as before (`legacy`).
import { destsOf, destValue, destDefaults } from './scoring.js';
import { doorFrom } from './journey.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const MODE_WORDS = { drive: 'en voiture', transit: 'en transports', bike: 'à vélo' };
const FALLBACK = { drive: 'Trajet en voiture', transit: 'Transports en commun', bike: 'Trajet à vélo' };
// "Travail", else "Trajet en voiture" when the household gave no label (the seed's destinations).
export const destTitle = d => (d && typeof d.label === 'string' && d.label.trim() ? d.label.trim() : FALLBACK[d && d.mode] || 'Destination');
export const modeWords = mode => MODE_WORDS[mode] || '';
const range = v => (isNum(v.lo) && isNum(v.hi) && Math.round(v.lo) !== Math.round(v.hi) ? `${Math.round(v.lo)}-${Math.round(v.hi)} min` : `${Math.round(v.mid)} min`);

// The door-to-door minutes of a transit value for the formula's period and wait (the destination's own settings).
export function transitMinutes(v, s, id) {
  if (!v || !v.door) return null;
  const p = (s && s[id]) || (s && id === 'paris' && s.paris) || destDefaults('transit');
  const d = doorFrom(v.door, p);
  return d && isNum(d.min) ? { min: d.min, via: d.via || '', bike: d.bike, bus: d.bus } : null;
}

// One destination on one flat: {id, mode, role, title, state, minutes, text, note, estimate, legacy}.
// state: 'ok' | 'missing' (pas encore calculé) | 'stale' (recalcul en cours) | 'unknown' (nothing known) | 'legacy'.
export function destFact(l, d, s) {
  const base = { id: d.id, mode: d.mode, role: d.role || 'score', title: destTitle(d), minutes: null, estimate: false, note: null, legacy: false };
  const v = destValue(l, d);
  if (v && v.missing) return { ...base, state: 'missing', text: 'pas encore calculé' };
  if (v && v.stale) return { ...base, state: 'stale', text: 'recalcul en cours', note: "temps affiché à titre d'information : ni noté ni éliminatoire en attendant" };
  if (!v) return { ...base, state: 'unknown', text: 'inconnu' };
  if (v.legacy) return { ...base, state: 'legacy', legacy: true, text: null };
  if (d.mode === 'transit' || v.door) {
    const t = transitMinutes(v, s, d.id);
    if (!t) return { ...base, state: 'unknown', text: v.complete === false ? 'hors de la zone couverte' : 'inconnu' };
    return { ...base, state: 'ok', minutes: t.min, text: `${Math.round(t.min)} min`, note: t.via || null };
  }
  if (!isNum(v.mid)) return { ...base, state: 'unknown', text: 'inconnu' };
  return { ...base, state: 'ok', minutes: v.mid, estimate: !!v.estimate, text: range(v), note: d.mode === 'drive' ? `en pointe${v.estimate ? ', estimé' : ''}` : v.estimate ? 'estimé' : null };
}
// Every destination of the formula (scored, cut-only and informative ones), in the household's order.
export const destFacts = (l, s) => destsOf(s).map(d => destFact(l, d, s));
// "Travail en voiture : 31-34 min en pointe, estimé" (one line, for a title or a plain-text list)
export function factLine(f) {
  return `${f.title}${modeWords(f.mode) && !/voiture|transports|vélo/i.test(f.title) ? ` ${modeWords(f.mode)}` : ''} : ${f.text}${f.state === 'ok' && f.note ? ` (${f.note})` : ''}`;
}
// The legs of a computed journey with the destination named at the end (§6.2: the last walk carries to_dest, the
// label is never in the data): [{kind, mode, line, from, to, min}] with `to` filled in.
export function journeyLegs(j, title) {
  const legs = Array.isArray(j && j.legs) ? j.legs : [];
  return legs.map(leg => (leg && leg.to_dest ? { ...leg, to: title } : leg));
}
