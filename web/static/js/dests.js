// The household's destinations on a flat, in words (docs/ARCHITECTURE.md §6.2). Pure: no DOM, no store, so the
// cards, the comparison and the filters say the same thing and the tests read it directly.
//   l.dest[id]: car and bike {mode, mid, lo, hi, estimate}; transit {mode, door, complete}; null = not computed yet;
//   {stale: true} = being recomputed (shown as such, neither scored nor cutting: scoring.js destValue).
// The seed's transit destination `paris` with the older data (l.paris: stations, hubs) is drawn by journeyview.js
// and cards.js as before (`legacy`).
import { destsOf, destValue, destDefaults } from './scoring.js';
import { doorFrom } from './journey.js';
import { t } from './i18n.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const MODES = ['drive', 'transit', 'bike'];
// "Travail", else "Trajet en voiture" when the household gave no label (the seed's destinations).
export const destTitle = d => (d && typeof d.label === 'string' && d.label.trim() ? d.label.trim() : (d && MODES.includes(d.mode) ? t(`dests.fallback.${d.mode}`) : t('dests.destination')));
export const modeWords = mode => (MODES.includes(mode) ? t(`dests.mode.${mode}`) : '');
const range = v => (isNum(v.lo) && isNum(v.hi) && Math.round(v.lo) !== Math.round(v.hi) ? `${Math.round(v.lo)}-${Math.round(v.hi)} min` : `${Math.round(v.mid)} min`);

// The door-to-door minutes of a transit value for the formula's period and wait (the destination's own settings).
export function transitMinutes(v, s, id) {
  if (!v || !v.door) return null;
  const p = (s && s[id]) || (s && id === 'paris' && s.paris) || destDefaults('transit');
  const d = doorFrom(v.door, p);
  return d && isNum(d.min) ? { min: d.min, via: d.via || '', bike: d.bike, bus: d.bus } : null;
}

// One destination on one flat: {id, mode, role, title, state, minutes, text, note, estimate, legacy}.
// state: 'ok' | 'missing' (not computed yet) | 'stale' (being recomputed) | 'unknown' (nothing known) | 'legacy'.
export function destFact(l, d, s) {
  const base = { id: d.id, mode: d.mode, role: d.role || 'score', title: destTitle(d), minutes: null, estimate: false, note: null, legacy: false };
  const v = destValue(l, d);
  if (v && v.missing) return { ...base, state: 'missing', text: t('dests.missing') };
  if (v && v.stale) return { ...base, state: 'stale', text: t('dests.stale'), note: t('dests.staleNote') };
  if (!v) return { ...base, state: 'unknown', text: t('dests.unknown') };
  if (v.legacy) return { ...base, state: 'legacy', legacy: true, text: null };
  if (d.mode === 'transit' || v.door) {
    const tm = transitMinutes(v, s, d.id);
    if (!tm) return { ...base, state: 'unknown', text: t(v.complete === false ? 'dests.outside' : 'dests.unknown') };
    return { ...base, state: 'ok', minutes: tm.min, text: `${Math.round(tm.min)} min`, note: tm.via || null };
  }
  if (!isNum(v.mid)) return { ...base, state: 'unknown', text: t('dests.unknown') };
  return { ...base, state: 'ok', minutes: v.mid, estimate: !!v.estimate, text: range(v), note: d.mode === 'drive' ? t(v.estimate ? 'dests.peakEstimated' : 'dests.peak') : v.estimate ? t('dests.estimated') : null };
}
// Every destination of the formula (scored, cut-only and informative ones), in the household's order.
export const destFacts = (l, s) => destsOf(s).map(d => destFact(l, d, s));
// "Travail en voiture : 31-34 min en pointe, estimé" (one line, for a title or a plain-text list)
export function factLine(f) {
  // a title that already names the mode (French or English words) is not followed by it again
  const title = `${f.title}${modeWords(f.mode) && !/voiture|transports|vélo|\bcar\b|drive|transit|transport|bike|cycl/i.test(f.title) ? ` ${modeWords(f.mode)}` : ''}`;
  return t('dests.line', { title, text: `${f.text}${f.state === 'ok' && f.note ? ` (${f.note})` : ''}` });
}
// The legs of a computed journey with the destination named at the end (§6.2: the last walk carries to_dest, the
// label is never in the data): [{kind, mode, line, from, to, min}] with `to` filled in.
export function journeyLegs(j, title) {
  const legs = Array.isArray(j && j.legs) ? j.legs : [];
  return legs.map(leg => (leg && leg.to_dest ? { ...leg, to: title } : leg));
}
