// Door-to-door journeys to the household's main transit destination in the cards and in the detail (DOM). Everything is built with DOM nodes
// (util.js h): a text from the data is always a text node, never markup.
import { h, isNum } from './util.js';
import { S } from './store.js';
import { doorHeadline, journeyRows, waitInfo } from './journey.js';
import { destsOf } from './scoring.js';
import { primaryDest } from './household.js';
import { t } from './i18n.js';

const mins = v => (isNum(v) ? `${Math.round(v)} min` : '?');
const CENTRE = () => t('journeyview.centre');
// The label of the main destination of a mode ('drive' | 'transit' | 'bike'): the formula's (effective), else the
// household's; null when there is none.
export function destLabelFor(mode, settings) {
  const ds = destsOf(settings || {}).filter(d => d.mode === mode);
  const d = ds.find(x => x.primary) || ds[0], hd = primaryDest(mode);
  const label = (d && d.label) || (hd && hd.label);
  return typeof label === 'string' && label.trim() ? label.trim() : null;
}
export const transitLabel = settings => destLabelFor('transit', settings);
const cap1 = s => s.charAt(0).toUpperCase() + s.slice(1);

// "Centre en 34 min porte à porte : 6 min à pied, bus 12, (A) Exemple-Gare · à vélo jusqu'à la gare : 27 min" (the total is
// the whole trip, walk and transit together; the bike time, shown when shorter, rides to the station). null: no journey.
export function doorLine(g, lineBadge, short = false) {
  const d = doorHeadline(g.l, S.settings);
  if (!d) return null;
  const total = h('strong', { class: 'door-total', text: t('journeyview.door', { dest: cap1(transitLabel(S.settings) || t('journeyview.destination')), time: `${d.approx ? '≈ ' : ''}${mins(d.minutes)}` }), title: d.approx ? t('journeyview.approxTitle', { centre: CENTRE() }) : null });
  const parts = [];
  d.parts.forEach((p, i) => {
    if (i) parts.push(', ');
    if (p.line) parts.push(lineBadge(p.line), short ? '' : p.text);
    else parts.push(p.text);
  });
  const el = h('div', { class: 'door-line' }, total, parts.length ? [' : ', parts] : null);
  if (d.bike != null && !short) el.append(h('span', { class: 'door-bike', text: t('journeyview.bikeToStation', { time: mins(d.bike) }) }));
  if (d.approx && !short) el.append(h('span', { class: 'dim', text: ` (${CENTRE()})` }));
  return el;
}

const hw = v => (isNum(v) ? t('journeyview.every', { n: String(Math.round(v)) }) : t('journeyview.none'));
const every = o => (o.headway != null ? t('journeyview.lineEvery', { line: o.line, unit: o.unit, n: String(Math.round(o.headway)) }) : t('journeyview.lineRare', { line: o.line }));
function busHints(j) {
  const seen = new Set(), out = [];
  for (const leg of j.legs || []) {
    if (leg.kind !== 'ride' || leg.mode !== 'bus' || seen.has(leg.line)) continue;
    seen.add(leg.line);
    out.push(h('li', { text: t(leg.last_departure ? 'journeyview.busLast' : 'journeyview.bus', { line: leg.line, from: leg.from, peak: hw(leg.headway_peak_min), offpeak: hw(leg.headway_offpeak_min), last: leg.last_departure || '' }) }));
  }
  return out;
}
// "Ligne L : un train toutes les 10 min, 5 min d'attente en moyenne", then the changes.
function waitLines(j) {
  const w = waitInfo(j);
  if (!w) return null;
  const out = [h('li', { class: 'wait-first', text: w.first.shared
    ? t('journeyview.waitShared', { every: every(w.first), wait: mins(w.first.wait) })
    : t('journeyview.wait', { every: every(w.first), wait: mins(w.first.wait) }) })];
  if (w.transfer) out.push(h('li', { class: 'wait-transfer', text: t('journeyview.transfers', { wait: mins(w.transfer.wait), lines: w.transfer.lines.map(every).join(t('journeyview.sep')) }) }));
  return h('ul', { class: 'waits' }, out);
}
// One journey, leg by leg: "6 min à pied", "bus 12 Mairie → Gare (6 min)", "(A) Exemple-Gare → Centre (18 min)".
function legList(j, lineBadge) {
  const items = [];
  for (const leg of j.legs || []) {
    if (leg.kind === 'ride') items.push(h('li', {}, leg.mode === 'bus' ? h('strong', { text: leg.line }) : lineBadge(leg.line), ` ${leg.from} → ${leg.to}`, h('span', { class: 'dim', text: t('journeyview.onBoard', { time: mins(leg.min) }) })));
    else items.push(h('li', {}, t(leg.kind === 'bike' ? 'journeyview.byBike' : 'journeyview.onFoot', { time: mins(leg.min) }), h('span', { class: 'dim', text: t(leg.transfer ? 'journeyview.transferTo' : 'journeyview.upTo', { to: leg.to }) })));
  }
  return h('ol', { class: 'legs' }, items);
}
// Detail: the journeys of each access mode for the period of the settings. null: nothing computed (older model shown).
// Two totals per journey: "temps moyen" (average wait of every line included: leaving without looking at a timetable)
// and "au bon moment" (the first leg timed with the timetable in hand). The setting paris.wait says which one is the
// time displayed on the cards and scored.
export function journeyDetail(g, lineBadge) {
  const l = g.l, J = l.paris && l.paris.journeys;
  if (!J) return null;
  const period = S.settings.paris.period === 'peak' ? 'peak' : 'offpeak', planned = S.settings.paris.wait === 'planned';
  const rows = journeyRows(J, period);
  if (!rows.length) return null;
  const when = t(period === 'peak' ? 'journeyview.when.peak' : 'journeyview.when.offpeak');
  const avg = j => (isNum(j.minutes_average) ? j.minutes_average : j.minutes), plan = j => (isNum(j.minutes_planned) ? j.minutes_planned : j.minutes);
  const total = (v, on) => (on ? h('strong', { text: mins(v) }) : h('span', { class: 'dim', text: mins(v) }));
  const body = rows.map(r => h('tr', { class: r.headline ? 'headline' : null },
    h('td', {}, h('strong', { text: r.label }), r.headline ? h('span', { class: 'tag', text: t('journeyview.shownTime') }) : null),
    h('td', { class: 'num', text: mins(r.mode === 'bike' ? r.j.access_min + r.j.walk_min : r.j.walk_min) }), h('td', { class: 'num', text: mins(r.j.wait_min) }), h('td', { class: 'num', text: mins(r.j.ride_min) }),
    h('td', { class: 'num', text: String(r.j.transfers) }), h('td', { class: 'num avg' }, total(avg(r.j), !planned)), h('td', { class: 'num plan' }, total(plan(r.j), planned))));
  const out = [
    h('div', { class: 'tbl-wrap' }, h('table', { class: 'journeys' }, h('thead', {}, h('tr', {}, h('th', { text: t(period === 'peak' ? 'journeyview.head.peak' : 'journeyview.head.offpeak', { dest: transitLabel(S.settings) || t('journeyview.theDestination') }) }), h('th', { class: 'num', text: t('journeyview.col.walk') }), h('th', { class: 'num', text: t('journeyview.col.wait') }), h('th', { class: 'num', text: t('journeyview.col.ride') }), h('th', { class: 'num', text: t('journeyview.col.changes') }),
      h('th', { class: 'num', text: t('journeyview.col.average') }), h('th', { class: 'num', text: t('journeyview.col.planned') }))), h('tbody', {}, body))),
  ];
  for (const r of rows) {
    const j = r.j, shown = planned ? plan(j) : avg(j);
    const pen = j.penalty_min > 0 ? h('p', { class: 'dim', text: t('journeyview.penalty', { total: mins(shown + j.penalty_min), n: String(Math.round(j.penalty_min)) }) }) : null;
    out.push(h('details', { class: 'journey', open: r.headline }, h('summary', {}, h('strong', { text: r.label }), t('journeyview.sumAvg', { time: mins(avg(j)) }), h('span', { class: 'dim', text: t('journeyview.sumPlan', { time: mins(plan(j)) }) })),
      h('p', { class: 'sum-line', text: t(r.mode === 'bike' ? 'journeyview.sumBike' : 'journeyview.sumWalk', { total: mins(avg(j)), walk: mins(r.mode === 'bike' ? j.access_min + j.walk_min : j.walk_min), wait: mins(j.wait_min), ride: mins(j.ride_min) }) }),
      legList(j, lineBadge), waitLines(j), busHints(j).length ? h('ul', { class: 'bus-hints' }, busHints(j)) : null,
      h('p', { class: 'dim plan-line', text: t('journeyview.planLine', { time: mins(plan(j)), depart: j.depart, arrive: j.arrive }) }), pen));
  }
  out.push(h('p', { class: 'dim method', text: `${planned ? t('journeyview.method.planned') : ''}${t('journeyview.method', { when })}${J.approx ? t('journeyview.method.approx', { centre: CENTRE() }) : ''}` }));
  const near = J.bus_near || [];
  if (near.length) out.push(h('p', { class: 'dim bus-near-text' }, t('journeyview.near'), near.slice(0, 10).map((b, i) => [i ? ', ' : '', h('strong', { text: b.line }), ` (${isNum(b.headway_peak_min) ? t('journeyview.nearPeak', { n: String(Math.round(b.headway_peak_min)) }) : t('journeyview.nearNoPeak')})`]), near.length > 10 ? t('journeyview.nearMore', { n: near.length - 10 }) : '', '.'));
  return out;
}
