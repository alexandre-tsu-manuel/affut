// Door-to-door journeys to the household's main transit destination in the cards and in the detail (DOM). Everything is built with DOM nodes
// (util.js h): a text from the data is always a text node, never markup.
import { h, isNum } from './util.js';
import { S } from './store.js';
import { doorHeadline, journeyRows, waitInfo } from './journey.js';
import { destsOf } from './scoring.js';
import { primaryDest } from './household.js';

const mins = v => (isNum(v) ? `${Math.round(v)} min` : '?');
const CENTRE = 'depuis le centre de la commune';
// The label of the main destination of a mode ('drive' | 'transit' | 'bike'): the formula's (effective), else the
// household's; null when there is none.
export function destLabelFor(mode, settings) {
  const ds = destsOf(settings || {}).filter(d => d.mode === mode);
  const d = ds.find(x => x.primary) || ds[0], hd = primaryDest(mode);
  const label = (d && d.label) || (hd && hd.label);
  return typeof label === 'string' && label.trim() ? label.trim() : null;
}
export const transitLabel = settings => destLabelFor('transit', settings);
const cap1 = t => t.charAt(0).toUpperCase() + t.slice(1);

// "Centre en 34 min porte à porte : 6 min à pied, bus 12, (A) Exemple-Gare · à vélo jusqu'à la gare : 27 min" (the total is
// the whole trip, walk and transit together; the bike time, shown when shorter, rides to the station). null: no journey.
export function doorLine(g, lineBadge, short = false) {
  const d = doorHeadline(g.l, S.settings);
  if (!d) return null;
  const total = h('strong', { class: 'door-total', text: `${cap1(transitLabel(S.settings) || 'destination')} en ${d.approx ? '≈ ' : ''}${mins(d.minutes)} porte à porte`, title: d.approx ? `Position approximative : temps calculé ${CENTRE}` : null });
  const parts = [];
  d.parts.forEach((p, i) => {
    if (i) parts.push(', ');
    if (p.line) parts.push(lineBadge(p.line), short ? '' : p.text);
    else parts.push(p.text);
  });
  const el = h('div', { class: 'door-line' }, total, parts.length ? [' : ', parts] : null);
  if (d.bike != null && !short) el.append(h('span', { class: 'door-bike', text: ` · à vélo jusqu'à la gare : ${mins(d.bike)}` }));
  if (d.approx && !short) el.append(h('span', { class: 'dim', text: ` (${CENTRE})` }));
  return el;
}

const hw = v => (isNum(v) ? `toutes les ${Math.round(v)} min` : 'aucun passage');
const every = o => (o.headway != null ? `${o.line} : ${o.unit} toutes les ${Math.round(o.headway)} min` : `${o.line} : passages trop rares pour une fréquence`);
function busHints(j) {
  const seen = new Set(), out = [];
  for (const leg of j.legs || []) {
    if (leg.kind !== 'ride' || leg.mode !== 'bus' || seen.has(leg.line)) continue;
    seen.add(leg.line);
    out.push(h('li', { text: `${leg.line} à ${leg.from} : ${hw(leg.headway_peak_min)} en pointe, ${hw(leg.headway_offpeak_min)} hors pointe${leg.last_departure ? `, dernier départ ${leg.last_departure}` : ''}.` }));
  }
  return out;
}
// "Ligne L : un train toutes les 10 min, 5 min d'attente en moyenne", then the changes.
function waitLines(j) {
  const w = waitInfo(j);
  if (!w) return null;
  const out = [h('li', { class: 'wait-first', text: w.first.shared
    ? `${every(w.first)} ; ${mins(w.first.wait)} d'attente en moyenne avant le premier départ, d'autres lignes ou arrêts servant aussi selon l'heure.`
    : `${every(w.first)}, ${mins(w.first.wait)} d'attente en moyenne.` })];
  if (w.transfer) out.push(h('li', { class: 'wait-transfer', text: `Aux correspondances : ${mins(w.transfer.wait)} d'attente en moyenne (${w.transfer.lines.map(every).join(' ; ')}).` }));
  return h('ul', { class: 'waits' }, out);
}
// One journey, leg by leg: "6 min à pied", "bus 12 Mairie → Gare (6 min)", "(A) Exemple-Gare → Centre (18 min)".
function legList(j, lineBadge) {
  const items = [];
  for (const leg of j.legs || []) {
    if (leg.kind === 'ride') items.push(h('li', {}, leg.mode === 'bus' ? h('strong', { text: leg.line }) : lineBadge(leg.line), ` ${leg.from} → ${leg.to}`, h('span', { class: 'dim', text: ` ${mins(leg.min)} à bord` })));
    else items.push(h('li', {}, `${mins(leg.min)} ${leg.kind === 'bike' ? 'à vélo' : 'à pied'}`, h('span', { class: 'dim', text: leg.transfer ? ` (correspondance vers ${leg.to})` : ` jusqu'à ${leg.to}` })));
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
  const when = period === 'peak' ? 'en pointe du matin (départs de 7 h à 9 h)' : 'hors pointe (départs de 10 h à 16 h)';
  const avg = j => (isNum(j.minutes_average) ? j.minutes_average : j.minutes), plan = j => (isNum(j.minutes_planned) ? j.minutes_planned : j.minutes);
  const total = (v, on) => (on ? h('strong', { text: mins(v) }) : h('span', { class: 'dim', text: mins(v) }));
  const body = rows.map(r => h('tr', { class: r.headline ? 'headline' : null },
    h('td', {}, h('strong', { text: r.label }), r.headline ? h('span', { class: 'tag', text: 'temps affiché' }) : null),
    h('td', { class: 'num', text: mins(r.mode === 'bike' ? r.j.access_min + r.j.walk_min : r.j.walk_min) }), h('td', { class: 'num', text: mins(r.j.wait_min) }), h('td', { class: 'num', text: mins(r.j.ride_min) }),
    h('td', { class: 'num', text: String(r.j.transfers) }), h('td', { class: 'num avg' }, total(avg(r.j), !planned)), h('td', { class: 'num plan' }, total(plan(r.j), planned))));
  const out = [
    h('div', { class: 'tbl-wrap' }, h('table', { class: 'journeys' }, h('thead', {}, h('tr', {}, h('th', { text: `Vers ${transitLabel(S.settings) || 'la destination'}, ${period === 'peak' ? 'en pointe' : 'hors pointe'}` }), h('th', { class: 'num', text: 'Marche ou vélo' }), h('th', { class: 'num', text: 'Attente moyenne' }), h('th', { class: 'num', text: 'À bord' }), h('th', { class: 'num', text: 'Changements' }),
      h('th', { class: 'num', text: 'Temps moyen' }), h('th', { class: 'num', text: 'Au bon moment' }))), h('tbody', {}, body))),
  ];
  for (const r of rows) {
    const j = r.j, shown = planned ? plan(j) : avg(j);
    const pen = j.penalty_min > 0 ? h('p', { class: 'dim', text: `Dans la note, ce trajet compte ${mins(shown + j.penalty_min)} : ${Math.round(j.penalty_min)} min ajoutées parce qu'il dépend d'un bus (retards).` }) : null;
    out.push(h('details', { class: 'journey', open: r.headline }, h('summary', {}, h('strong', { text: r.label }), ` : ${mins(avg(j))} en moyenne`, h('span', { class: 'dim', text: ` · ${mins(plan(j))} en partant au bon moment` })),
      h('p', { class: 'sum-line', text: `${mins(avg(j))} = ${mins(r.mode === 'bike' ? j.access_min + j.walk_min : j.walk_min)} ${r.mode === 'bike' ? 'de vélo et de marche' : 'de marche'} + ${mins(j.wait_min)} d'attente moyenne + ${mins(j.ride_min)} à bord.` }),
      legList(j, lineBadge), waitLines(j), busHints(j).length ? h('ul', { class: 'bus-hints' }, busHints(j)) : null,
      h('p', { class: 'dim plan-line', text: `Si tu pars au bon moment, horaires en main : ${mins(plan(j))} (par exemple départ ${j.depart}, arrivée ${j.arrive}).` }), pen));
  }
  out.push(h('p', { class: 'dim method', text: `${planned ? 'Temps affiché : en partant au bon moment, horaires en main (réglage du score). ' : ''}Temps moyen sans regarder les horaires : attente moyenne comprise. Il est calculé sur les horaires prévus ${when}, pour un départ de chez soi à n'importe quelle minute ; une ligne régulière coûte en moyenne la moitié de son intervalle, davantage si ses passages sont irréguliers.${J.approx ? ` Position approximative : trajet calculé ${CENTRE}, à vol d'oiseau jusqu'aux arrêts.` : ''}` }));
  const near = J.bus_near || [];
  if (near.length) out.push(h('p', { class: 'dim bus-near-text' }, `Bus à moins de 600 m : `, near.slice(0, 10).map((b, i) => [i ? ', ' : '', h('strong', { text: b.line }), ` (${isNum(b.headway_peak_min) ? `${Math.round(b.headway_peak_min)} min en pointe` : 'pas en pointe'})`]), near.length > 10 ? ` et ${near.length - 10} autres` : '', '.'));
  return out;
}
