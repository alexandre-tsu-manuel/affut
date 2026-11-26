// Status history: the PURE part (no DOM, no network, no storage), shared by the page and by the tests (node --test).
// The server keeps one row per change of the shared status of a publication: {status, profile (null: unknown), at}
// (api/status-history, keyed "source:source_id" like the statuses, so the publications of one flat merge here and
// survive a regrouping).
//
// Rule: the flat's entries are its publications' entries merged in time order. "Entered status X at" = the earliest
// entry of the LAST unbroken run of entries in X (its current streak): who made that entry put the flat in X, at that
// time. A flat whose last entry is not its current status (or that never had one) has no such date (null).

import { t } from './i18n.js';

const ms = at => { const v = at ? Date.parse(at) : NaN; return Number.isFinite(v) ? v : null; };

// Merged entries of a flat, oldest first: [{status, profile, at, key}]. history: {"source:source_id": [entries]}.
export function flatLog(memberKeys, history) {
  const out = [];
  for (const k of memberKeys || []) for (const e of (history && history[k]) || []) if (e && e.status) out.push({ status: e.status, profile: e.profile || null, at: e.at || null, key: k });
  return out.map((e, i) => [e, i]).sort((a, b) => (ms(a[0].at) ?? -Infinity) - (ms(b[0].at) ?? -Infinity) || a[1] - b[1]).map(x => x[0]);
}

// {status, profile, at} of the current streak in `status` (see the rule above), or null.
export function enteredOf(memberKeys, history, status) {
  const log = flatLog(memberKeys, history);
  if (!log.length || log[log.length - 1].status !== status) return null;
  let i = log.length - 1;
  while (i > 0 && log[i - 1].status === status) i--;
  const e = log[i];
  return { status, profile: e.profile, at: e.at };
}

// The short history of the detail sheet: one line per change of the flat's status (entries of its several
// publications made together count once), oldest first, the last `max` only.
export function changes(memberKeys, history, max = 8) {
  const out = [];
  for (const e of flatLog(memberKeys, history)) if (!out.length || out[out.length - 1].status !== e.status) out.push(e);
  return out.slice(-max);
}

// Optimistic change in a history held by the page (the server does the same): a new entry, or for an undo the last
// entry dropped when it is the change being cancelled. Returns nothing; `history` is changed in place.
export function applyChange(history, key, from, to, profile, at, undo = false) {
  if (from === to) return;
  const log = (history[key] ||= []), last = log[log.length - 1], before = log[log.length - 2];
  if (undo && last && last.status === from && ((before && before.status === to) || (!before && to === 'nouveau'))) { log.pop(); if (!log.length) delete history[key]; return; }
  log.push({ status: to, profile: profile || null, at });
}

const p2 = n => String(n).padStart(2, '0');
// "20/11 14:02"
export const shortStamp = at => { const v = ms(at); if (v == null) return ''; const d = new Date(v); return `${p2(d.getDate())}/${p2(d.getMonth() + 1)} ${p2(d.getHours())}:${p2(d.getMinutes())}`; };
// "20/11/2026 à 14:02"
export const fullStamp = at => { const v = ms(at); if (v == null) return ''; const d = new Date(v); return t('statuslog.dateAt', { date: `${p2(d.getDate())}/${p2(d.getMonth() + 1)}/${d.getFullYear()}`, time: `${p2(d.getHours())}:${p2(d.getMinutes())}` }); };
// "À contacter — Chloé, 20/11 14:02 ; Contacté — Bruno, 21/11 09:10". labels: status -> words; name: profile -> name.
export function historyText(list, labels, name) {
  return list.map(e => `${labels[e.status] || e.status} — ${e.profile ? name(e.profile) : t('statuslog.unknownAuthor')}${e.at ? `, ${shortStamp(e.at)}` : ''}`).join(t('statuslog.sep'));
}
