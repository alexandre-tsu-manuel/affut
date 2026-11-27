// Listing cards, compact rows and the detail view. Listing text comes from the web: text nodes only.
import { h, isNum, fmt0, fmt1, euro, pct, range, parseDate, ago, dayFmt, dateFmt, sourceName, debounce } from './util.js';
import { parisOption, destsOf, bandWords, costOf, rentCCOf, surfaceOf, outdoorOf, roomOnlyFlag, wantedSuspect, WANTED_BADGE, employerLabel, employerCut } from './scoring.js';
import { S, STATUS_LABELS, stateOf, setStatus, setFav, addNote, deleteNote, isNew, on, profileName, initial, pubsText, priceGap, floorName, photoNotes, fullOf, photoCount, galleryExtra, looseText, enteredOfGroup, canWrite, canDeleteNote, memberClass, scorers, statusChanges } from './store.js';
import { whenWords } from './contact.js';
import { historyText, fullStamp } from './statuslog.js';                 // who put the flat in its status, and when
import { makeRing, makeContrib, openGallery, toast, critColor } from './ui.js';
import { markBox } from './duoview.js';
import { incompleteFlat, pictureOf } from './filters.js';
import { miniMap } from './mapview.js';
import { doorLine, journeyDetail, transitLabel } from './journeyview.js';        // door-to-door journeys to the main transit destination
import { destFacts, destTitle, modeWords, journeyLegs } from './dests.js';
import { journeyRows, hubShort } from './journey.js';
import { dupReportButton, dupSplitButton } from './dupreview.js';      // duplicates review: the two card actions
import { compareToggle } from './compareview.js';                      // comparison of 2 to 4 flats: the "Comparer" toggle
import { ratingControl } from './ratingview.js';                       // contact rating out of 5, common to both profiles
import * as deal from './deal.js';                                     // rent or buy: price block, words
import * as customview from './customview.js';                         // custom criteria: chips and detail lines
import { members } from './household.js';                               // every member of the household (notes are read by all)
import { t, has, date } from './i18n.js';

const MODE = { walk: 'cards.mode.walk', bike: 'cards.mode.bike' };
const modeWord = m => (MODE[m] ? t(MODE[m]) : undefined);
// the outdoor kinds are French data values of the listing ('jardin', 'terrasse', 'balcon'): shown through a label
const outdoorWord = k => (['jardin', 'terrasse', 'balcon'].includes(k) ? t(`cards.outdoor.${k}`) : String(k));      // i18n-ok: data values
const roomsText = n => t(n === 1 ? 'cards.roomsOne' : 'cards.rooms', { n: String(n) });
const yn = v => (v === true || v === 'yes' ? t('cards.yes') : v === false || v === 'no' ? t('cards.no') : t('cards.unknown'));
const approx = l => l.loc_basis === 'commune_centroid' || l.loc_basis === 'city_level';
const mins = v => (isNum(v) ? `${Math.round(v)} min` : '?');

// Line badges by the name the timetable data gives a line: "RER X" = letter in a circle, "Transilien X" = letter in a
// square, tram = "T2" between two rules, métro = number on a disc; any other line = its short name.
export function lineBadge(line) {
  const name = line || '?';
  let m;
  if ((m = /^RER\s+(\w)/.exec(name))) return h('span', { class: 'ln rer' + (m[1] === 'A' ? ' a' : ''), title: name, 'aria-label': name, text: m[1] });
  if ((m = /^Transilien\s+(\w)/.exec(name))) return h('span', { class: 'ln tra' + (m[1] === 'J' ? ' j' : ''), title: name, 'aria-label': name, text: m[1] });
  if ((m = /^M[ée]tro\s+(\w+)/.exec(name))) return h('span', { class: 'ln metro', title: name, 'aria-label': name, text: m[1] });
  if ((m = /^(T\d+\w?)$/.exec(name)) || (m = /^Tram(?:way)?\s+(\w+)/.exec(name))) return h('span', { class: 'ln tram', title: t('cards.tram', { line: m[1] }), 'aria-label': t('cards.tram', { line: m[1] }), text: m[1].startsWith('T') ? m[1] : 'T' + m[1] });
  return h('span', { class: 'ln oth', title: name, 'aria-label': name, text: name.split(' ').pop().slice(0, 3) });
}
// The seed's transit destination (stations model): its label, else the short name of the one region hub weighed, else
// `fallback` (no region name: a region without hubs stays neutral).
const destName = (fallback = t('cards.destination')) => { const lbl = transitLabel(S.settings); if (lbl) return lbl; const ws = Object.entries(S.settings.paris.hubs || {}).filter(e => e[1] > 0); return ws.length === 1 ? hubShort(ws[0][0]) : fallback; };
// The seed's transit destination is one of the formula's (an older page, or a household that kept it).
const hasLegacyTransit = () => destsOf(S.settings).some(d => d.id === 'paris' && d.mode === 'transit');

// "Gare Centrale en 33 min : 11 min à pied, (A) Gare Ouest, puis (14) à Exemple-Nord"
export function transitLine(g, short = false) {
  const l = g.l, p = g.result.subs.paris;
  const door = doorLine(g, lineBadge, short);            // "Gare Centrale en 34 min porte à porte : 6 min à pied, bus 272, RER A"
  if (door) return door;
  if (!l.paris || !l.paris.complete) return h('div', { class: 'dim', text: t('cards.transit.outside') });
  if (!p || p.unknown) return h('div', { class: 'dim', text: t('cards.transit.notComputed') });
  if (!p.best) return h('div', {}, t('cards.transit.access'), h('strong', { text: t('cards.transit.noStation') }), t('cards.transit.walkOrBike'));
  const o = p.best.option, total = h('strong', { text: t(approx(l) ? 'cards.transit.inAbout' : 'cards.transit.in', { dest: destName(), time: mins(p.best.minutes) }) });
  if (!o || !o.line) return h('div', {}, total, ` ${modeWord(p.best.mode)}`);
  return h('div', {}, total, t('cards.transit.access2', { time: mins(o.access), mode: modeWord(o.access_mode) || modeWord(p.best.mode) }), lineBadge(o.line), o.station || t('cards.transit.station'),
    o.transfer && !short ? [t('cards.transit.then'), lineBadge(o.transfer.line), t('cards.transit.at', { via: o.transfer.via || t('cards.transit.theChange') })] : (o.transfer ? t('cards.transit.oneChange') : ''));
}
// One line per destination of the household (dests.js): "Travail en voiture : 31-34 min (en pointe, estimé)",
// "École à vélo : pas encore calculé", "Gare en transports : recalcul en cours". The seed's transit destination with
// the older data keeps its own line (transitLine). An informative destination says so.
export function destLines(g, short = false) {
  return destFacts(g.l, S.settings).map(f => {
    if (f.legacy) return transitLine(g, short);
    const mode = modeWords(f.mode) && !/voiture|transports|vélo|\bcar\b|drive|transit|transport|bike|cycl/i.test(f.title) ? ` ${modeWords(f.mode)}` : '';
    return h('div', { class: `dest-line dest-${f.state}`, 'data-dest': f.id, title: f.state === 'stale' ? f.note : f.role === 'info' ? t('cards.dest.infoTitle') : null },
      t('cards.dest.head', { title: `${f.title}${mode}` }), h('strong', { text: f.text }), f.state === 'ok' && f.note && !short ? h('span', { class: 'dim', text: ` (${f.note})` }) : null,
      f.role === 'info' && !short ? h('span', { class: 'dim', text: t('cards.dest.info') }) : null);
  });
}
// kept for the callers of before: the first line of the car destinations
export const driveLine = g => destLines(g).find(el => el && el.dataset && el.dataset.dest && destsOf(S.settings).some(d => d.id === el.dataset.dest && d.mode === 'drive')) || h('div', { text: t('cards.dest.driveUnknown') });
// "82 m²": the stated surface
export const surfaceText = l => { const s = surfaceOf(l); return s.stated == null ? t('cards.surfaceUnknown') : t('cards.m2', { v: fmt0(s.stated) }); };
export const factsText = l => [surfaceText(l), isNum(l.rooms) ? roomsText(l.rooms) : t('cards.roomsUnknown'),
  isNum(l.bedrooms) ? t('cards.bedrooms', { n: l.bedrooms }) : t('cards.bedroomsUnknown')];
// rent without charges + charges shown apart only when they really add up to the rent charges included
const splitOk = l => isNum(l.rent_hc) && isNum(l.charges) && isNum(l.rent) && Math.abs(l.rent_hc + l.charges - l.rent) <= 2;
export const costText = l => { const pb = deal.priceBlock(l, S.settings, S.household); if (pb.kind === 'buy') return pb.reason === 'price' ? t('cards.priceUnknown') : pb.reason === 'rate' ? pb.price : `≈\u00a0${deal.euros(pb.total)}`;
  const c = costOf(l, S.settings); return c.total == null ? t('cards.costUnknown') : (rentCCOf(l).estimated ? '≈\u00a0' : '') + euro(c.total); };
// THE price = the total monthly cost (rent + charges + estimated energy), with its parts beside it.
// Energy unknown: the rent charges included, and a discreet "énergie inconnue".
export function priceEl(l) {
  const pb = deal.priceBlock(l, S.settings, S.household);
  if (pb.kind === 'buy') return buyPriceEl(pb);
  const c = costOf(l, S.settings);
  if (c.total == null) return h('div', { class: 'price' }, t('cards.costUnknown'), h('small', { text: t('cards.rentUnknown') }));
  // rent stated without charges and no amount of charges: the charges are an estimate, said at every figure it touches
  const est = rentCCOf(l).estimated, about = est ? '≈\u00a0' : '';
  const rentPart = est ? [t('cards.price.rentHc', { v: euro(l.rent_hc) }), t('cards.price.ccEstimated', { v: euro(l.rent_cc_estimate) })]
    : splitOk(l) ? [t('cards.price.rent', { v: euro(l.rent_hc) }), t('cards.price.charges', { v: euro(l.charges) })]
    : c.rent == null ? [] : [c.basis === 'hc' ? t('cards.price.rentExcl', { v: euro(c.rent) }) : t('cards.price.rentCc', { v: euro(c.rent) })];
  if (c.energy == null) return h('div', { class: 'price' }, about + euro(c.total), h('small', { text: est ? t('cards.price.chargesEstimated') : c.basis === 'hc' ? t('cards.price.exclCharges') : t('cards.price.inclCharges') }),
    h('span', { class: 'cost-parts unknown', text: est ? `${rentPart.join(' · ')} · ${t('cards.price.energyUnknown')}`.replace(/ €/g, '\u00a0€') : c.basis === 'hc' ? t('cards.price.chargesEnergyUnknown') : t('cards.price.energyUnknown') }));
  return h('div', { class: 'price' }, about + euro(c.total), h('small', { text: c.complete ? t('cards.price.perMonthAll') : est ? t('cards.price.perMonthEstimated') : c.basis === 'hc' ? t('cards.price.perMonthUnknown') : t('cards.price.perMonth') }),
    h('span', { class: 'cost-parts' }, [...rentPart, t('cards.price.energy', { v: euro(c.energy) })].join(' · ').replace(/ €/g, '\u00a0€'), h('i', { class: 'est', title: t('cards.price.estimateTitle'), text: t('cards.estimated') })));
}
// A flat for sale (deal.priceBlock): the estimated monthly cost with its parts, or the price while no rate is entered.
const nb = v => String(v).replace(/ €/g, '\u00a0€');
function buyPriceEl(pb) {
  if (pb.reason === 'price') return h('div', { class: 'price' }, t('cards.priceUnknown'), h('small', { text: t('cards.priceUnknownLong') }));
  const under = pb.reason === 'rate' ? [pb.priceM2] : [pb.price, pb.priceM2];
  return h('div', { class: 'price' }, nb(pb.main), h('small', { text: under.filter(Boolean).join(' · ') || null }),
    pb.sub ? h('span', { class: 'cost-parts' + (pb.reason || !pb.complete ? ' unknown' : ''), text: nb(pb.sub) }) : null);
}
// The words of the household's kind (deal.WORDS): the rent ones are the texts the page has always shown.
export const words = () => deal.WORDS[deal.kindOf(S.household)];
// Custom criteria on a card (customview.chips) and the criteria not evaluated yet, in one quiet line: nothing at all
// without a custom criterion.
function customChips(l, r) {
  const box = customview.chips(l, r), un = r && Array.isArray(r.unrated) ? r.unrated : [];
  if (!un.length) return box;
  const note = h('span', { class: 'badge unknown', title: un.map(u => u.label).join(', '), text: un.length > 1 ? t('cards.unrated', { n: un.length }) : t('cards.unratedOne', { label: un[0].label }) });
  if (box) { box.append(note); return box; }
  return h('div', { class: 'badges' }, note);
}
// "≈ 148 € (médiane de la commune, 23 annonces)": the estimated charges and what the estimate rests on.
export function chargesEstimateText(l) {
  const e = l.charges_estimate; if (!e || !isNum(e.charges)) return null;
  const basis = ['commune', 'source', 'all'].includes(e.basis) ? t(`cards.chargesBasis.${e.basis}`, { site: sourceName(e.of || l.source) }) : t('cards.chargesBasis.other');
  return `≈ ${euro(e.charges)} (${basis}${isNum(e.n) ? `, ${t('cards.listings', { n: e.n })}` : ''})`;
}
export function capText(l) {
  if (!l.cap) return null;
  const hc = isNum(l.rent_hc) ? t('cards.exclCharges', { v: euro(l.rent_hc) }) : t('cards.inclCharges', { v: euro(l.rent) });
  return t('cards.cap', { year: String(l.cap.year), zone: String(l.cap.zone), surface: fmt0(l.surface), max: euro(l.cap.max_hc), rent: hc });
}

function badges(g) {
  const l = g.l, r = g.result, out = [], add = (text, cls = '', title) => { out.push(h('span', { class: 'badge ' + cls, title, text })); };
  for (const f of r.flags) add(f, 'warn', t('cards.badge.flagTitle'));
  // a sale has no rent cap (the API sends no `capped`): the rent-only badges below are left out for it
  const sale = deal.isSale(l), capped = (!sale && l.capped) || {};
  if (capped.kind === 'intermediate') add(t('cards.badge.intermediate'), 'good', t('cards.badge.intermediateTitle'));
  else if (capped.kind === 'mention') add(t('cards.badge.mention'), 'good', String(capped.label || ''));
  else if (!sale && r.capHint) add(t('cards.badge.capHint'), 'info', capText(l));
  if (capped.kind === 'social') add(t('cards.badge.social'), 'warn', t('cards.badge.socialTitle'));
  if (sale && deal.SALE_KIND_LABEL[l.sale_kind]) add(deal.SALE_KIND_LABEL[l.sale_kind], 'warn', l.sale_kind_reason ? t('cards.badge.saysQuoted', { quote: l.sale_kind_reason }) : t('cards.badge.saleKindTitle'));
  if (l.parking === 'yes') add(t('cards.badge.parking'), 'good');
  else if (l.parking === 'no') add(t('cards.badge.noParking'), 'bad');
  else if (l.parking === 'optional') add(t('cards.badge.parkingOptional'), 'info');
  else if (l.parking === 'nearby') add(t('cards.badge.parkingStreet'), '');
  else add(t('cards.badge.parkingUnknown'), 'unknown');
  const od = outdoorOf(l);
  if (od.kind) add(`${outdoorWord(od.kind)}${od.m2 != null ? ` ${t('cards.m2', { v: fmt0(od.m2) })}` : ''}`, 'good');
  const lay = l.layout || {};
  if (lay.wc_separate === true) add(t('cards.badge.wcSeparate'), 'good');
  // the living room by its area: a fact, no judgement
  if (isNum(lay.living_m2)) add(t('cards.badge.living', { v: fmt0(lay.living_m2) }), '');
  if (l.dpe) add(t('cards.badge.dpe', { v: String(l.dpe) }), 'ABC'.includes(l.dpe) ? 'good' : 'FG'.includes(l.dpe) ? 'bad' : ''); else add(t('cards.badge.dpeUnknown'), 'unknown');
  if (l.summer.ac === true) add(t(l.summer.ac_kind === 'pac_reversible' ? 'cards.badge.heatPump' : 'cards.badge.ac'), 'good');
  if (l.summer.top_floor === true) add(t('cards.badge.topFloor'), 'warn');
  if (l.summer.through === true) add(t('cards.badge.through'), 'good');
  if (l.renovated_or_recent === 'yes') add(t('cards.badge.recent'), '');      // a fact of the sheet (no longer a note of looks)
  const ar = l.area || {}, vio = (ar.safety || {}).violence, sv = bandWords(vio);
  // a label from the server (in the page's language) goes with its band, 1 (calmest) to 5 (most exposed)
  const edge = vio && vio.label ? Number(vio.band) : null;
  if (sv && (edge === 1 || sv === bandWords({ band: 'low' }) || sv.includes('parmi les plus calmes'))) add(t('cards.badge.calm'), 'good', t('cards.badge.safetyTitle'));      // i18n-ok: an older server label, French
  else if (sv && (edge === 5 || sv === bandWords({ band: 'high' }) || sv.includes('parmi les plus exposées'))) add(t('cards.badge.exposed'), 'warn', t('cards.badge.safetyTitle'));      // i18n-ok: an older server label, French
  if (ar.supermarket && isNum(ar.supermarket.walk_min) && ar.supermarket.walk_min <= 5 && ar.pharmacy && isNum(ar.pharmacy.walk_min) && ar.pharmacy.walk_min <= 7) add(t('cards.badge.shops', { n: String(Math.max(1, Math.round(ar.supermarket.walk_min))) }), 'good', t('cards.badge.shopsTitle'));
  if (wantedSuspect(l)) add(sale ? deal.WORDS.buy.wanted : WANTED_BADGE, 'warn', l.ad_kind_reason ? t('cards.badge.wantedQuoted', { quote: l.ad_kind_reason }) : t('cards.badge.wantedTitle'));
  // housing reserved through Action Logement: a discreet badge when the profile's cut lets it through (when it cuts,
  // the "exclue : …" badge below already says it, with the quoted sentence)
  if (employerLabel(l) && !employerCut(l, S.settings)) add(employerLabel(l), 'info', l.employer_scheme_reason ? t('cards.badge.says', { text: l.employer_scheme_reason }) : t('cards.badge.employerTitle'));
  if (roomOnlyFlag(l)) add(t('cards.badge.roomOnly'), 'warn', l.room_only === true ? (l.room_only_reason || t('cards.badge.roomOnlyTitle')) : t('cards.badge.roomOnlyMaybe'));
  if (!sale && l.furnished_doubt) add(t('cards.badge.furnished'), 'warn', t('cards.badge.furnishedTitle'));
  if (sale) { /* no rent, no rent charges: the co-ownership charges are in the price block */ }
  else if (l.rent_cc_estimated) add(t('cards.price.chargesEstimated'), 'unknown', t('cards.badge.chargesEstimatedTitle', { v: chargesEstimateText(l) || t('cards.badge.amountUnknown') }));
  else if (l.rent_basis === 'hc') add(t('cards.badge.chargesUnknown'), 'unknown', t('cards.badge.chargesUnknownTitle'));
  if (hasLegacyTransit() && (!l.paris || !l.paris.complete)) add(t('cards.badge.access', { dest: destName(t('cards.badge.byTransit')) }), 'unknown', t('cards.badge.accessTitle'));
  if (approx(l)) add(t('cards.badge.approx'), 'unknown', t('cards.badge.approxTitle'));
  for (const x of r.likes || []) add(`${x.label} ${x.points > 0 ? '+' : '−'}${fmt1(Math.abs(x.points))}`, x.points > 0 ? 'good' : 'warn', t('cards.badge.likeTitle'));
  for (const c of r.cuts) { add(t('cards.cut', { why: c }), c.length > 40 ? 'bad wrap' : 'bad'); out[out.length - 1].dataset.cut = '1'; }        // a quoted sentence wraps
  return out;
}

// The 4 badges that decide a first glance: exclusions and warnings first, then known facts, unknowns last.
export function keyBadges(g) {
  const all = badges(g);
  const rank = b => (b.dataset.cut ? 0 : b.classList.contains('warn') ? 1 : b.classList.contains('unknown') ? 4 : b.classList.contains('info') ? 2 : 3);
  return all.map((b, i) => [rank(b), i, b]).sort((x, y) => x[0] - y[0] || x[1] - y[1]).slice(0, 4).map(x => x[2]);
}

function ageText(g) {
  if (g.status === 'removed') return `${t('cards.age.removed', { day: dayFmt(g.removedAt) })}${g.firstSeen && g.removedAt ? t('cards.age.stayed', { span: ago(g.firstSeen, g.removedAt) }) : ''}`;
  const base = t('cards.age.seen', { span: ago(g.firstSeen, S.now) });
  return g.status === 'missing' ? `${base}, ${t('cards.missing')}` : base;
}
// "vue depuis 6 j": the exact detection date on hover or focus (plain text, set as an attribute: never markup), and a
// discreet dot on a flat detected since my last visit.
function ageEl(g) {
  const fresh = g.status !== 'removed' && isNew(g), d = g.firstSeen;
  const el = h('span', { class: 'age' }, fresh ? h('i', { class: 'new-dot', 'aria-hidden': 'true' }) : null, ageText(g), fresh ? h('span', { class: 'sr-only', text: t('cards.age.newSr') }) : null);
  if (d) { el.setAttribute('title', t('cards.age.detected', { date: dateFmt(d), time: date(d, 'time') })); el.tabIndex = 0; }
  return el;
}
function sourceLinks(g) {
  return g.members.map(m => m.url && /^https?:\/\//.test(m.url)
    ? h('a', { href: m.url, target: '_blank', rel: 'noopener noreferrer', text: sourceName(m.source) })
    : h('span', { text: t('cards.src.noLinkParen', { site: sourceName(m.source) }) }));
}
// "Voir l'annonce": one button per site, opening the source page in a new tab; disabled text when the site gave no link.
export function sourceButtons(g) {
  const many = g.members.length > 1;
  return g.members.map(m => (m.url && /^https?:\/\//.test(m.url)
    ? h('a', { class: 'btn src', href: m.url, target: '_blank', rel: 'noopener noreferrer', text: many ? t('cards.src.seeOn', { site: sourceName(m.source) }) : t('cards.src.see'), title: t('cards.src.openOn', { site: sourceName(m.source) }) })
    : h('span', { class: 'btn src disabled', 'aria-disabled': 'true', text: t('cards.src.noLink', { site: sourceName(m.source) }) })));
}
// A flat published several times (same site or several, same price or not): the card shows the cheapest publication
// still online and says so, with the price, the site and the gap of every other one.
const PUB_STATUS = { active: 'cards.pub.active', missing: 'cards.missing', removed: 'store.withdrawn' };
const pubStatus = st => (PUB_STATUS[st] ? t(PUB_STATUS[st]) : null);
const pubsEl = g => { const txt = pubsText(g); return txt ? h('div', { class: 'pubs', text: txt }) : null; };
// Why the publications were put together, in plain words (evidence kept by the backend).
function dupReason(g) {
  const d = g.dup; if (!d || g.members.length < 2) return null;
  const BASES = { origin: 'origin', reference: 'reference', photos: 'photos', 'photos+description': 'photosDescription', description: 'description', picture: 'picture', decision: 'decision' };
  const why = BASES[d.basis] ? (d.basis === 'photos' && !isNum(d.n_photos) ? t('cards.dup.photosSeveral') : t(`cards.dup.${BASES[d.basis]}`, { n: isNum(d.n_photos) ? String(d.n_photos) : '' })) : null;
  const head = t(g.kind === 'lots' ? 'cards.dup.headLots' : 'cards.dup.head');
  return h('p', { class: 'dim', text: `${head}${why ? t('cards.dup.why', { why }) : ''}${d.basis && d.basis !== 'origin' ? t('cards.dup.same') : ''}${t('cards.dup.tail')}` });
}
const firstUrl = g => { const m = g.members.find(x => x.url && /^https?:\/\//.test(x.url)); return m ? m.url : null; };
function titleEl(g) {
  const l = g.l, url = firstUrl(g);
  if (!l.title) return null;
  return url ? h('a', { class: 'title', href: url, target: '_blank', rel: 'noopener noreferrer', text: l.title, title: t('cards.src.openOriginal') }) : h('div', { class: 'title', text: l.title });
}

// The pictures of a listing: its photos, else the one thumbnail quoted by the alert e-mail (mail-sourced listings).
export const picsOf = l => (l.photos.length ? l.photos : pictureOf(l) ? [pictureOf(l)] : []);
const INCOMPLETE = () => t('cards.incomplete');
export function photo(l, cls) {
  const pics = picsOf(l);
  if (!pics.length) return h('span', { class: cls || 'nophoto', text: t('cards.noPhoto') });
  const img = h('img', { src: pics[0], alt: t('cards.photoAlt', { title: l.title || l.city || '' }), loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
  img.addEventListener('error', () => { if (img.dataset.failed) return; img.dataset.failed = '1'; img.alt = t('cards.photoBroken'); img.classList.add('broken'); });
  return img;
}

// Card photo: browse in place with the arrows or a horizontal swipe; one <img>, so only the shown photo loads.
// The list holds the first photos of a listing only (`photos_rest` more to come) or, for a flat published several
// times, the first photos of the publication shown (`photos_more`: a merged gallery to come). The others arrive with
// the full listing, fetched once: when the pointer reaches the photo, or at the first use of the carousel or of the
// viewer, which wait for it (`is-loading` on the thumb meanwhile). The counter says the real number from the start.
export function photoBrowser(g) {
  const l = g.l, lazy = l.photos_more || l.photos_rest > 0;
  let pics = picsOf(l), n = pics.length, total = Math.max(n, l.photo_count || 0), notes = photoNotes(g), shown = g;
  let i = 0, swiped = false, x0 = null, loaded = !lazy;
  // before the merged gallery is here, only the first photo is counted in it (the others are the publication's own)
  const label = () => (loaded || i === 0 || !l.photos_more ? photoCount(shown.l, i, n) : `${i + 1} / ${n}`);
  const open = h('button', { class: 'thumb-open', type: 'button', 'aria-label': n ? t('cards.photo.enlargeAll', { n: String(lazy ? total : n) }) : t('cards.noPhoto'), disabled: !n }, photo(l));
  const count = n > 1 || (lazy && n && total + l.photo_loose > 1) ? h('span', { class: 'count', text: label() }) : null;
  const el = h('div', { class: 'thumb' }, open, count, isNew(g) ? h('span', { class: 'tag-new', text: t('cards.new') }) : null,
    incompleteFlat(g) ? h('span', { class: 'tag-partial', title: INCOMPLETE(), text: t('cards.partial') }) : null);
  // The full listing brings every photo: the publication's own ones (same order, the carousel stays where it is), or
  // the merged gallery of a flat published several times (every different photo of every publication, and where each
  // one is from). On a failure the card keeps the photos it has, and tries again at the next use. The photos never
  // compared come last and are counted apart; those shown on request only are offered by the full-screen viewer.
  let whole = null, waiting = 0;
  const busy = d => { waiting += d; el.classList.toggle('is-loading', waiting > 0); if (waiting > 0) el.setAttribute('aria-busy', 'true'); else el.removeAttribute('aria-busy'); };
  const more = () => (whole ||= !lazy ? Promise.resolve() : fullOf(g).then(f => {
    const all = picsOf(f.l), at = f.l.photos_own_at;
    if (!all.length) return;
    let stay;
    if (f.l.photos_sources) {
      // the carousel goes on from where the photo shown is in the merged gallery; when it is not among the photos
      // browsed there (or is the first photo, but one of those never compared), from the gallery's first photo
      const j = at && at[i] != null ? at[i] : null;
      stay = j != null && j < all.length && !(i === 0 && j >= f.l.photo_main);
      i = stay ? j : 0;
    } else {
      const j = all[i] === pics[i] ? i : all.indexOf(pics[i]);      // the publication's own photos: the same ones, in the same order
      stay = j >= 0; i = stay ? j : 0;
    }
    pics = all; n = all.length; total = f.l.photo_count; notes = photoNotes(f); shown = f; loaded = true;
    const img = open.querySelector('img');
    if (img && !stay) { delete img.dataset.failed; img.classList.remove('broken'); img.src = pics[0]; }
    if (count) count.textContent = label();
  }).catch(() => { whole = null; }));
  const ready = async () => { if (loaded) return; busy(1); try { await more(); } finally { busy(-1); } };
  // fetched ahead when the pointer reaches the photo; a finger that merely scrolls past the photos of a listing does
  // not fetch them (mobile data): its first swipe or tap does (a merged gallery is fetched ahead as before)
  if (lazy) for (const ev of ['pointerenter', 'pointerdown', 'focusin']) el.addEventListener(ev, e => { if (l.photos_more || e.pointerType !== 'touch') more(); }, { passive: true });
  open.addEventListener('click', async () => { if (swiped) { swiped = false; return; } await ready(); if (n) openGallery(pics, i, l.title || l.city || '', notes, galleryExtra(shown)); });
  if (count) {
    const go = async d => {
      // a photo that is already here (the first ones of the listing) is shown at once; any other waits for the rest
      if (!loaded && !l.photos_more && i + d >= 0 && i + d < n) more(); else await ready();
      i = (i + d + n) % n;
      const img = open.querySelector('img');
      if (img) { delete img.dataset.failed; img.classList.remove('broken'); img.src = pics[i]; img.alt = t('cards.photo.nOfTitled', { i: String(i + 1), n: String(n), title: l.title || l.city || '' }); }
      count.textContent = label();
      el.dataset.index = i;
    };
    el.append(h('button', { class: 'ph-nav prev', type: 'button', 'aria-label': t('cards.photo.prev'), text: '‹', onclick: () => go(-1) }),
      h('button', { class: 'ph-nav next', type: 'button', 'aria-label': t('cards.photo.next'), text: '›', onclick: () => go(1) }));
    el.addEventListener('pointerdown', e => { x0 = e.pointerType === 'touch' ? e.clientX : null; swiped = false; });
    el.addEventListener('pointerup', e => { if (x0 === null) return; const dx = e.clientX - x0; x0 = null; if (Math.abs(dx) > 30) { swiped = true; go(dx < 0 ? 1 : -1); setTimeout(() => { swiped = false; }, 400); } });
    el.addEventListener('pointercancel', () => { x0 = null; });
  }
  return el;
}

// ---- favourite star (personal), who starred (initials), status (shared), notes thread (shared, signed)
const controls = new Set();
on('state', g => { for (const c of controls) if (c.g.key === g.key) c.sync(); });
on('profile', () => { for (const c of controls) c.sync(); });
export async function share(g) {
  const l = g.l, url = new URL(g.code ? `a/${g.code}` : './', document.baseURI).href;
  const text = [isNum(l.rent) ? euro(l.rent) : null, isNum(l.surface) ? t('cards.m2', { v: fmt0(l.surface) }) : null, isNum(l.rooms) ? roomsText(l.rooms) : null, l.city].filter(Boolean).join(', ');
  if (navigator.share && window.matchMedia('(pointer: coarse)').matches) {
    try { await navigator.share({ title: 'Affût', text, url }); return; } catch (e) { if (e && e.name === 'AbortError') return; }      // i18n-ok: the product's name
  }
  try { await navigator.clipboard.writeText(`${text}\n${url}`); toast(t('cards.share.copied')); }
  catch { window.prompt(t('cards.share.copyPrompt'), url); }
}
export function shareButton(g) { return h('button', { class: 'btn share', type: 'button', text: t('cards.share.button'), title: t('cards.share.title'), onclick: () => share(g) }); }
export function stateControls(g, { temporary = false, thread = false } = {}) {
  // a viewer (or a page read with a token) sees the stars, status and notes but has no control to change them
  const ro = !canWrite();
  const fav = h('button', { class: 'fav', type: 'button', 'aria-label': t('cards.fav.label'), title: t('cards.fav.title'), text: '★', hidden: ro });
  const who = h('span', { class: 'who', 'aria-live': 'polite' });
  const sel = h('select', { class: 'chip-select', 'aria-label': t('cards.statusLabel'), hidden: ro }, Object.entries(STATUS_LABELS).map(([v, lbl]) => h('option', { value: v, text: lbl })));
  const selRo = h('span', { class: 'chip-select status-ro', hidden: !ro });
  // "par Chloé, hier": who put the flat in its current status, and when (plain text; the full date in the title)
  const by = h('span', { class: 'status-by', hidden: true });
  const log = h('p', { class: 'status-log', hidden: true });
  const list = h('div', { class: 'thread' });
  // every member reads the notes, read-only members included: count them all, not only those who score
  const n = Math.max(members().length, scorers().length), seenBy = n > 2 ? t('cards.note.seenAll') : n === 2 ? t('cards.note.seenTwo') : '';
  const input = h('textarea', { class: 'notes', rows: 2, placeholder: t('cards.note.placeholder', { seen: seenBy }), 'aria-label': t('cards.note.new'), maxlength: 2000, hidden: ro });
  const addBtn = h('button', { class: 'btn', type: 'button', text: t('cards.note.add'), hidden: ro });
  const notes = h('div', { class: 'notes-box' }, list, input, addBtn);
  const sync = () => {
    const s = stateOf(g);
    fav.setAttribute('aria-pressed', s.favourite ? 'true' : 'false');
    who.replaceChildren(...s.favs.filter(p => p !== '*').map(p => h('i', { class: `ini ${memberClass(p)}${p === S.profile ? ' me' : ''}`, title: t('cards.fav.of', { names: profileName(p) }), text: initial(p) })));
    who.setAttribute('aria-label', s.favs.length ? t('cards.fav.of', { names: s.favs.filter(p => p !== '*').map(profileName).join(t('cards.and')) }) : '');
    who.classList.toggle('both', s.favs.filter(p => p !== '*').length > 1);
    sel.value = s.status; sel.dataset.status = s.status; selRo.textContent = STATUS_LABELS[s.status] || s.status; selRo.dataset.status = s.status;
    const e = s.status !== 'nouveau' ? enteredOfGroup(g) : null, when = e && e.at ? whenWords(e.at, new Date()) : '';
    by.hidden = !e || (!e.profile && !when);
    by.textContent = by.hidden ? '' : [e.profile ? t('cards.by', { name: profileName(e.profile) }) : null, when].filter(Boolean).join(', ');
    by.className = `status-by${!by.hidden && e.profile ? ` by-member ${memberClass(e.profile)}` : ''}`;
    if (by.hidden) by.removeAttribute('title');
    else by.setAttribute('title', t('cards.statusSince', { status: STATUS_LABELS[s.status] || s.status, at: fullStamp(e.at) || '?', by: e.profile ? t('cards.by', { name: profileName(e.profile) }) : t('cards.unknownAuthor') }));
    if (thread === 'full') {
      const list = statusChanges(g, 8);
      log.hidden = !list.length;
      log.replaceChildren(...(list.length ? [h('b', { text: t('cards.statusHistory') }), historyText(list, STATUS_LABELS, profileName)] : []));
    }
    if (thread) {
      const shown = thread === 'short' ? s.thread.slice(-2) : s.thread;
      list.replaceChildren(...shown.map(n => h('div', { class: 'note' }, h('div', { class: 'note-by' }, h('i', { class: `ini ${memberClass(n.profile)}`, text: n.profile ? initial(n.profile) : '?' }), h('b', { text: profileName(n.profile) }),
        h('span', { class: 'dim', text: n.at ? dateFmt(parseDate(n.at)) : '' }),
        canDeleteNote(n) ? h('button', { class: 'note-del', type: 'button', 'aria-label': t('cards.note.deleteLabel'), text: t('cards.note.delete'), onclick: () => deleteNote(g, n.id) }) : null),
        h('div', { class: 'note-text', text: n.text }))),
        thread === 'short' && s.thread.length > 2 ? h('div', { class: 'dim', text: t('cards.note.older', { n: s.thread.length - 2 }) }) : null);
    }
  };
  fav.addEventListener('click', () => setFav(g, !stateOf(g).favourite));
  sel.addEventListener('change', () => {
    const prev = stateOf(g).status, next = sel.value;
    setStatus(g, next);
    if (next === 'ecarte') toast(t('cards.ruledOut'), { action: t('cards.undo'), onAction: () => setStatus(g, prev, { undo: true }) });
  });
  const submit = async () => { const txt = input.value.trim(); if (!txt) return; addBtn.disabled = true; if (await addNote(g, txt)) input.value = ''; addBtn.disabled = false; };
  addBtn.addEventListener('click', submit);
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(); });
  const c = { g, sync, temporary };
  if (temporary) for (const o of controls) if (o.temporary) controls.delete(o);
  controls.add(c); sync();
  return { fav, who, sel: ro ? selRo : sel, by, log, notes };
}

// "Retiré des favoris. L'annonce garde sa place… [Annuler]": the line of a card kept in place although its flat left
// the list, or changed rank (app.js decides, listkeep.js words it). Plain text only; the card dims, its actions do not.
function staleNote(card, focusBack) {
  const text = h('span'), btn = h('button', { class: 'btn small stale-undo', type: 'button', text: t('cards.undo') });
  const el = h('div', { class: 'stale-note', role: 'status', hidden: true }, text, btn);
  let undo = null;
  btn.addEventListener('click', e => { e.stopPropagation(); const fn = undo; if (!fn) return; focusBack.focus({ preventScroll: true }); fn(); });
  const set = (hint, onUndo) => {
    const t = hint ? hint.text : '';
    if (text.textContent !== t) text.textContent = t;
    undo = hint && hint.undo && onUndo ? onUndo : null;
    el.hidden = !hint; btn.hidden = !undo;
    card().classList.toggle('is-stale', !!hint && hint.kind !== 'rank');
  };
  return { el, set };
}

// ---- card: what decides a first glance; everything else lives in the detail
export function buildCard(g, ctx) {
  // contrib: the score breakdown, open again when the card is rebuilt while the user had it open (ctx.unfold, app.js)
  const l = g.l, ring = makeRing(), contrib = makeContrib(ctx.unfold && ctx.unfold('list', g.key)), omark = markBox();       // omark: the other profile's own score, for information
  const thumb = photoBrowser(g);
  const delta = h('span', { class: 'delta', hidden: true, 'aria-hidden': 'true' });
  const badgeBox = h('div', { class: 'badges' });
  const transit = h('div', { class: 'transit' });
  const sortLine = h('div', { class: 'sort-note', hidden: true });        // what the current sort reads on this flat
  const sc = stateControls(g);
  const detailsBtn = h('button', { class: 'btn', text: t('cards.detail'), onclick: () => ctx.openDetails(g) });
  const stale = staleNote(() => el, sc.fav);
  const body = h('div', { class: 'body' },
    h('div', { class: 'head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l),
      h('div', { class: 'facts-line' }, factsText(l).map(x => h('span', { text: x })), h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') || t('cards.cityUnknown') })), omark.el)),
    contrib.btn, contrib.legend,
    l.ai && l.ai.summary ? h('div', { class: 'ai-sum', title: t('cards.ai.summaryTitle'), text: l.ai.summary }) : null,
    titleEl(g), pubsEl(g),
    sortLine, transit, badgeBox,
    h('div', { class: 'actions' }, sc.fav, sc.who, ratingControl(g), sc.sel, sc.by, sourceButtons(g), shareButton(g), detailsBtn, compareToggle(g), dupReportButton(g), ageEl(g)),
    stale.el);
  const el = h('article', { class: 'card', 'data-key': g.key }, h('div', { class: 'card-main' }, thumb, body), delta);
  // clicking the card body opens the in-app detail; links, buttons and the photo keep their own action
  body.addEventListener('click', e => { if (!e.target.closest('a, button, select, input, label, .contrib-legend')) ctx.openDetails(g); });
  el.addEventListener('mouseenter', () => ctx.hover && ctx.hover(g.key, true));
  el.addEventListener('mouseleave', () => ctx.hover && ctx.hover(g.key, false));
  const card = { el, g, setHint: stale.set };
  let chipsEl = null;
  card.update = () => {
    const r = g.result;
    ring.set(r.score, r.cut); contrib.set(r); omark.set(g);
    el.classList.toggle('is-cut', r.cut);
    el.classList.toggle('is-removed', g.status === 'removed');
    transit.replaceChildren(...destLines(g));
    badgeBox.replaceChildren(...keyBadges(g));
    if (chipsEl) chipsEl.remove();
    chipsEl = customChips(l, r); if (chipsEl) badgeBox.after(chipsEl);
    const note = ctx.sortNote ? ctx.sortNote(g) : null;
    sortLine.hidden = !note;
    sortLine.replaceChildren(...(note ? [h('b', { text: t('cards.sort') }), note] : []));
  };
  // rank change after a move of the scoring sliders: "▲ 3" / "▼ 5", and a glow when entering the top 10
  let deltaTimer = 0;
  card.showDelta = (d, enteredTop) => {
    clearTimeout(deltaTimer);
    if (d) { delta.textContent = `${d > 0 ? '▲' : '▼'} ${Math.abs(d)}`; delta.className = 'delta ' + (d > 0 ? 'up' : 'down'); delta.hidden = false; }
    el.classList.toggle('enter-top', !!enteredTop);
    deltaTimer = setTimeout(() => { delta.hidden = true; el.classList.remove('enter-top'); }, 2200);
  };
  card.update();
  return card;
}

// ---- favourite card: the same rows in the same order in every card, so a shortlist reads side by side
const PARKING = { yes: 'cards.parking.yes', no: 'cards.parking.no', optional: 'cards.parking.optional', nearby: 'cards.parking.nearby' };
const parkingWord = p => t(PARKING[p] || 'cards.unknown');
export function buildFavCard(g, ctx) {
  const l = g.l, ring = makeRing(), contrib = makeContrib(ctx.unfold && ctx.unfold('fav', g.key)), omark = markBox(), sc = stateControls(g, { thread: 'short' });
  const dd = () => h('dd'), rows = { surface: dd(), trips: dd(), parking: dd(), comfort: dd() };
  const flag = h('div', { class: 'badges' });
  const stale = staleNote(() => el, sc.fav);
  const el = h('article', { class: 'fcard', 'data-key': g.key }, photoBrowser(g),
    h('div', { class: 'fbody' },
      h('div', { class: 'head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l), h('div', { class: 'facts-line' }, h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') || t('cards.cityUnknown') })), omark.el)),
      contrib.btn, contrib.legend, flag, titleEl(g), pubsEl(g),
      h('dl', { class: 'cmp' }, h('dt', { text: t('cards.row.surface') }), rows.surface, h('dt', { text: t('cards.row.trips') }), rows.trips,
        h('dt', { text: t('cards.row.parking') }), rows.parking, h('dt', { text: t('cards.row.comfort') }), rows.comfort),
      h('label', { class: 'field' }, h('span', { text: t('cards.trackingStatus') }), sc.sel, sc.by),
      h('div', { class: 'field' }, h('span', { text: t('cards.notes') }), sc.notes),
      h('div', { class: 'actions' }, sc.fav, sc.who, ratingControl(g), sourceButtons(g), shareButton(g), h('button', { class: 'btn', text: t('cards.detail'), onclick: () => ctx.openDetails(g) }), compareToggle(g)),
      stale.el));
  const card = { el, g, setHint: stale.set };
  card.update = () => {
    const r = g.result;
    ring.set(r.score, r.cut); contrib.set(r); omark.set(g);
    el.classList.toggle('is-removed', g.status === 'removed');
    el.classList.toggle('both', stateOf(g).favs.filter(p => p !== '*').length > 1);
    flag.replaceChildren(...[g.status === 'removed' ? h('span', { class: 'badge bad', text: ageText(g) }) : g.status === 'missing' ? h('span', { class: 'badge warn', text: t('cards.missing') }) : null,
      ...r.cuts.map(c => h('span', { class: c.length > 40 ? 'badge bad wrap' : 'badge bad', text: t('cards.cut', { why: c }) })), ...r.flags.map(f => h('span', { class: 'badge warn', text: f }))].filter(Boolean));
    flag.hidden = !flag.children.length;
    rows.surface.replaceChildren(factsText(l)[0], h('small', { text: factsText(l).slice(1).join(', ') }));
    rows.trips.replaceChildren(...destLines(g, true));
    rows.parking.replaceChildren(parkingWord(l.parking), h('small', { text: t('cards.outdoorRaw', { raw: r.subs.outdoor.raw }) }));
    // comfort facts only: air conditioning, through flat, shutters, DPE (no note)
    const su = l.summer || {}, cf = [su.ac === true ? t(su.ac_kind === 'pac_reversible' ? 'cards.badge.heatPump' : 'cards.badge.ac') : su.ac === false ? t('cards.noAc') : null,
      su.through === true ? t('cards.badge.through') : null, su.shutters === true ? t('cards.shutters') : null].filter(Boolean);
    rows.comfort.replaceChildren(l.dpe ? t('cards.badge.dpe', { v: String(l.dpe) }) : t('cards.dpeUnknown'), h('small', { text: cf.join(', ') || t('cards.acUnknown') }));
  };
  card.update();
  return card;
}

// ---- compact row for the list beside the map
export function buildMini(g, ctx) {
  const l = g.l, ring = makeRing('small');
  ring.set(g.result.score, g.result.cut);
  const el = h('button', { class: 'mini', 'data-key': g.key, onclick: () => ctx.select(g.key, true) },
    ring.el, photo(l, 'ph'),
    h('div', { style: 'min-width:0' }, h('div', { class: 't1', text: costText(l) }),
      h('div', { class: 't2', text: [...factsText(l).slice(0, 2), l.city].filter(Boolean).join(', ') }),
      h('div', { class: 't2 trip' }, transitLine(g, true))));
  el.addEventListener('mouseenter', () => ctx.hover(g.key, true));
  el.addEventListener('mouseleave', () => ctx.hover(g.key, false));
  el.addEventListener('focus', () => ctx.hover(g.key, true));
  return el;
}

// ---- detail view
function breakdown(g) {
  const tbody = h('tbody');
  const table = h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: t('cards.bd.criterion') }), h('th', { class: 'num', text: t('cards.bd.rating') }), h('th', { class: 'num', text: t('cards.bd.weight') }), h('th', { class: 'num', text: t('cards.bd.points') }))), tbody);
  const rows = new Map();
  const total = h('td', { class: 'num' });
  const cutNote = h('p', { class: 'callout', hidden: true });
  const update = animate => {
    const r = g.result;
    for (const line of r.lines) {
      let row = rows.get(line.key);
      if (!row) {
        // every line has its dot: a destination or a household criterion has no --c-<key> of its own (critColor)
        const colour = critColor(line.key, S.settings), sw = h('i', { class: 'crit-sw' }); sw.style.background = colour;
        row = { raw: h('span', { class: 'raw' }), opts: h('span', { class: 'raw' }), sub: h('span'), fill: h('i'), w: h('td', { class: 'num' }), c: h('td', { class: 'num' }) };
        row.fill.style.background = colour;
        row.tr = h('tr', {}, h('td', {}, sw, line.label, row.raw, row.opts, h('span', { class: 'bar' }, row.fill)), h('td', { class: 'num' }, row.sub), row.w, row.c);
        rows.set(line.key, row); tbody.append(row.tr);
      }
      row.raw.textContent = line.raw;
      row.opts.replaceChildren(...(line.options && line.options.length > 1 ? line.options.filter(o => o !== line.best).map(o => h('span', { class: 'opt', text: t('cards.bd.or', { label: o.label, pct: pct(o.sub) }) })) : []));
      row.sub.textContent = pct(line.sub);
      row.w.textContent = fmt1(line.weight);
      row.c.textContent = fmt1(line.contribution);
      if (animate) { row.fill.style.transform = 'scaleX(0)'; requestAnimationFrame(() => requestAnimationFrame(() => { row.fill.style.transform = `scaleX(${line.sub})`; })); }
      else row.fill.style.transform = `scaleX(${line.sub})`;
    }
    // likes and dislikes (Questions page): points on top of, or off, the weighted note
    for (const tr of tbody.querySelectorAll('tr.like-row')) tr.remove();
    for (const x of r.likes || []) tbody.append(h('tr', { class: 'like-row' }, h('td', {}, `${x.label.charAt(0).toUpperCase()}${x.label.slice(1)}`, h('span', { class: 'raw', text: t('cards.bd.taste') })), h('td'), h('td'),
      h('td', { class: 'num', text: `${x.points > 0 ? '+' : '−'}${fmt1(Math.abs(x.points))}` })));
    total.textContent = fmt1(r.score);
    cutNote.textContent = r.cut ? t('cards.bd.cut', { cuts: r.cuts.join(' ; ') }) : '';
    cutNote.hidden = !r.cut;
  };
  table.append(h('tfoot', {}, h('tr', { class: 'total' }, h('td', { text: t('cards.bd.outOf100') }), h('td'), h('td'), total)));
  return { el: h('div', {}, h('h3', { text: t('cards.bd.title') }), h('div', { class: 'tbl-wrap' }, table), cutNote), update };
}
// Door-to-destination breakdown (walk / wait / ride / transfer) for the walking and the bike option, the other
// destinations, and the other stations in reach.
function parisDetail(g) {
  const l = g.l, P = l.paris;
  if (!P) return h('p', { class: 'dim', text: t('cards.pd.notComputed') });
  const journeys = journeyDetail(g, lineBadge);          // computed door-to-door journeys: they replace the station tables below
  if (journeys) return journeys;
  if (!P.complete) return h('p', { class: 'callout', text: t('cards.pd.outside') });
  const period = S.settings.paris.period === 'peak' ? 'peak' : 'offpeak';
  const rows = ['walk', 'bike'].map(mode => [mode, parisOption(l, S.settings, mode)]).filter(r => r[1]).map(([mode, o]) => h('tr', {},
    h('td', {}, h('strong', { text: t(mode === 'walk' ? 'cards.pd.walk' : 'cards.pd.bike') }), h('span', { class: 'raw' }, lineBadge(o.line), o.station || '?')),
    h('td', { class: 'num', text: mins(o.access) }), h('td', { class: 'num', text: mins(o.wait) }), h('td', { class: 'num', text: mins(o.ride) }),
    h('td', {}, o.transfer ? [lineBadge(o.transfer.line), t('cards.pd.via', { time: mins(o.transfer.minutes), via: o.transfer.via || '?' })] : t('cards.pd.direct')),
    h('td', { class: 'num' }, h('strong', { text: range(o.min) }))));
  const hub = Object.entries(S.settings.paris.hubs || {}).filter(e => e[1] > 0).sort((a, b) => b[1] - a[1]).map(e => e[0])[0];
  const others = Object.entries(P.hubs || {}).filter(([n]) => n !== hub).map(([n, m]) => { const o = m && ((m.walk && m.walk[period]) || (m.bike && m.bike[period])); return o ? t(m.walk && m.walk[period] ? 'cards.pd.other' : 'cards.pd.otherBike', { hub: hubShort(n), time: mins(o.min.mid) }) : null; }).filter(Boolean);
  const alt = (P.stations || []).filter(st => !rows.length || true).slice(0, 8);
  return [
    rows.length ? h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: t(period === 'peak' ? 'cards.pd.toPeak' : 'cards.pd.toOffpeak', { dest: transitLabel(S.settings) || (hub ? hubShort(hub) : t('cards.pd.theDestination')) }) }), h('th', { class: 'num', text: t('cards.pd.access') }), h('th', { class: 'num', text: t('cards.pd.wait') }), h('th', { class: 'num', text: t('cards.pd.ride') }), h('th', { text: t('cards.pd.transfer') }), h('th', { class: 'num', text: t('cards.pd.total') }))), h('tbody', {}, rows)))
      : h('p', { class: 'dim', text: t('cards.pd.noStation') }),
    others.length ? h('p', { class: 'dim', text: t('cards.pd.others', { list: others.join(', ') }) }) : null,
    alt.length ? [h('h4', { text: t('cards.pd.stationsInReach') }), h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: t('cards.pd.station') }), h('th', { class: 'num', text: t('cards.pd.walk') }), h('th', { class: 'num', text: t('cards.pd.bike') }), h('th', { class: 'num', text: t('cards.pd.offpeakWait') }), h('th', { text: t('cards.pd.directTo') }))),
      h('tbody', {}, alt.map(st => h('tr', {}, h('td', {}, lineBadge(st.line), st.station || '?'), h('td', { class: 'num', text: range(st.walk) }), h('td', { class: 'num', text: range(st.bike) }), h('td', { class: 'num', text: mins(st.wait_offpeak) }),
        h('td', { text: st.direct.join(', ') || t('cards.pd.noHub') }))))))] : null,
  ];
}
// The computed journeys to the other transit destinations (detail of a listing: l.dest[id].journeys, docs/ARCHITECTURE.md §6.2): each
// access mode, its total and its legs; the last walk leads to the destination, named by its current label.
function destJourneys(g) {
  const all = g.l.dest && typeof g.l.dest === 'object' ? g.l.dest : {}, out = [];
  for (const d of destsOf(S.settings)) {
    const v = all[d.id];
    if (d.mode !== 'transit' || !v || v.stale || !v.journeys || (d.id === 'paris' && g.l.paris && g.l.paris.journeys)) continue;
    const p = S.settings[d.id] || {}, period = p.period === 'peak' ? 'peak' : 'offpeak', title = destTitle(d);
    const rows = journeyRows(v.journeys, period);
    if (!rows.length) continue;
    out.push(h('h4', { text: t(period === 'peak' ? 'cards.pd.toPeak' : 'cards.pd.toOffpeak', { dest: title }) }),
      rows.map(r => h('details', { class: 'journey', open: r.headline }, h('summary', {}, h('strong', { text: r.label }), ` : ${mins(r.j.minutes_average ?? r.j.minutes)}`),
        h('ol', { class: 'legs' }, journeyLegs(r.j, title).map(leg => (leg.kind === 'ride'
          ? h('li', {}, leg.mode === 'bus' ? h('strong', { text: String(leg.line || 'bus') }) : lineBadge(String(leg.line || leg.mode || t('cards.dj.line'))), ` ${leg.from || '?'} → ${leg.to || '?'}`, h('span', { class: 'dim', text: t('cards.dj.onboard', { time: mins(leg.min) }) }))
          : h('li', {}, `${mins(leg.min)} ${modeWord(leg.kind === 'bike' ? 'bike' : 'walk')}`, h('span', { class: 'dim', text: leg.to ? t(leg.transfer ? 'cards.dj.transferTo' : 'cards.dj.until', { to: leg.to }) : '' }))))))));
  }
  return out.length ? out : null;
}
function facts(g) {
  const l = g.l, rows = [];
  const add = (k, v) => { if (v != null && v !== '') rows.push(h('dt', { text: k }), h('dd', { text: String(v) })); };
  if (deal.isSale(l)) add(t('cards.f.price'), [isNum(l.price) ? euro(l.price) : null, deal.priceM2Of(l) != null ? deal.eurosM2(deal.priceM2Of(l)) : null,
    deal.SALE_KIND_LABEL[l.sale_kind] || null, l.new_build === true ? t('cards.f.newBuild') : null].filter(Boolean).join(', '));
  else add(t('cards.f.rent'), [isNum(l.rent_cc) ? t('cards.inclCharges', { v: euro(l.rent_cc) }) : null, isNum(l.rent_hc) ? t('cards.exclCharges', { v: euro(l.rent_hc) }) : null, l.rent_cc_estimated && isNum(l.rent_cc_estimate) ? t('cards.f.ccEstimated', { v: euro(l.rent_cc_estimate) }) : null, isNum(l.charges) ? t('cards.price.charges', { v: euro(l.charges) }) : l.rent_cc_estimated ? t('cards.price.chargesEstimated') : t('cards.f.chargesUnknown'),
    isNum(l.rent) && isNum(l.surface) && l.surface > 0 ? `${fmt1(l.rent / l.surface)} €/m²` : null].filter(Boolean).join(', '));
  add(t('cards.f.address'), [l.address, l.postal_code, l.city].filter(Boolean).join(' ') + (approx(l) ? t('cards.f.centre') : isNum(l.loc_precision_m) && l.loc_precision_m > 0 ? t('cards.f.blurred', { m: fmt0(l.loc_precision_m) }) : ''));
  add(t('cards.f.floor'), (isNum(l.floor) ? `${l.floor === 0 ? t('store.floor.ground') : l.floor}${isNum(l.floors) ? t('cards.f.ofFloors', { n: String(l.floors) }) : ''}` : t('cards.unknown')) + t('cards.f.topFloor', { v: yn(l.summer.top_floor) }));
  add(t('cards.f.lift'), yn(l.elevator));
  add(t('cards.f.parking'), parkingWord(l.parking));
  add(t('cards.f.cellar'), yn(l.cellar));
  add(t('cards.f.outdoor'), g.result.subs.outdoor.raw);
  if (!deal.isSale(l)) add(t('cards.f.furnished'), yn(l.furnished));        // a rent criterion: nothing to say of a sale
  add(t('cards.f.dpeGes'), `${l.dpe || t('cards.unknown')}, ${l.ges || t('cards.unknown')}`);
  add(t('cards.f.ac'), yn(l.summer.ac));
  add(t('cards.f.throughShutters'), `${yn(l.summer.through)}, ${yn(l.summer.shutters)}`);
  add(t('cards.f.exposure'), l.exposure);
  add(t('cards.f.yearBuilt'), l.year_built || t('cards.unknownF'));
  add(t('cards.f.heating'), l.heating);
  add(t('cards.f.available'), l.available_at ? dateFmt(parseDate(l.available_at)) : null);
  add(t('cards.f.agency'), l.agency);
  add(t('cards.f.tracking'), `${ageText(g)}${g.firstSeen ? t('cards.f.firstDetected', { date: dateFmt(g.firstSeen) }) : ''}`);
  return h('dl', { class: 'facts' }, rows);
}
// The price of one publication and its gap to the one shown: the rent ones, or those of a sale (deal.pubDiff).
const pubPrice = m => (deal.isSale(m) ? (isNum(m.price) ? euro(m.price) : t('cards.priceLower')) : isNum(m.rent) ? euro(m.rent) : t('cards.rentLower'));
const pubGap = (m, first) => { const d = deal.pubDiff(m, first); return d.kind === 'buy' ? d.text : priceGap(m, first); };
function priceHistory(g) {
  if (deal.isSale(g.l)) return saleHistory(g);
  const rows = [];
  for (const m of g.members) for (const p of m.price_history || []) rows.push([parseDate(p.at), m.source, p]);
  rows.sort((a, b) => a[0] - b[0]);
  if (!rows.length) return h('p', { class: 'dim', text: t('cards.hist.none') });
  const prev = {};
  return h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: t('cards.hist.date') }), h('th', { text: t('cards.hist.site') }), h('th', { class: 'num', text: t('cards.hist.cc') }), h('th', { class: 'num', text: t('cards.hist.hc') }), h('th', { class: 'num', text: t('cards.hist.change') }))),
    h('tbody', {}, rows.map(([d, src, p]) => {
      const before = prev[src]; prev[src] = p;
      const delta = before && isNum(before.rent_cc) && isNum(p.rent_cc) ? p.rent_cc - before.rent_cc : null;
      return h('tr', {}, h('td', { text: dateFmt(d) }), h('td', { text: sourceName(src) }), h('td', { class: 'num', text: isNum(p.rent_cc) ? euro(p.rent_cc) : '?' }),
        h('td', { class: 'num', text: isNum(p.rent_hc) ? euro(p.rent_hc) : '?' }), h('td', { class: 'num', text: delta ? `${delta > 0 ? '+' : '−'}${euro(Math.abs(delta))}` : before ? '0 €' : t('cards.hist.first') }));
    }))));
}

// The price readings of a sale: one price column.
function saleHistory(g) {
  const rows = [];
  for (const m of g.members) for (const p of m.price_history || []) rows.push([parseDate(p.at), m.source, p]);
  rows.sort((a, b) => a[0] - b[0]);
  if (!rows.length) return h('p', { class: 'dim', text: t('cards.hist.none') });
  const prev = {};
  return h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: t('cards.hist.date') }), h('th', { text: t('cards.hist.site') }), h('th', { class: 'num', text: t('cards.f.price') }), h('th', { class: 'num', text: t('cards.hist.change') }))),
    h('tbody', {}, rows.map(([d, src, p]) => {
      const before = prev[src]; prev[src] = p;
      const delta = before && isNum(before.price) && isNum(p.price) ? p.price - before.price : null;
      return h('tr', {}, h('td', { text: dateFmt(d) }), h('td', { text: sourceName(src) }), h('td', { class: 'num', text: isNum(p.price) ? euro(p.price) : '?' }),
        h('td', { class: 'num', text: delta ? `${delta > 0 ? '+' : '−'}${euro(Math.abs(delta))}` : before ? '0 €' : t('cards.hist.first') }));
    }))));
}

// "Le quartier": safety in words with its honest limits, what is nearby, shops. Parts not evaluated are left out.
function areaSection(g) {
  const l = g.l, ar = l.area || {}, sf = ar.safety || {}, lf = ar.life || { items: [] }, kids = [];
  const comp = c => `${bandWords(c) || t('cards.area.unranked')}${isNum(c.ratio) ? t('cards.area.times', { v: fmt1(c.ratio) }) : ''}.${c.reliable === false ? t('cards.area.unreliable') : ''}`;
  if (sf.violence || sf.property) {
    kids.push(h('h4', { text: sf.commune ? t('cards.area.safetyOf', { name: sf.commune }) : t('cards.area.safety') }), h('dl', { class: 'facts' },
      sf.violence ? [h('dt', { text: t('cards.area.violence') }), h('dd', { text: comp(sf.violence) })] : null,
      sf.property ? [h('dt', { text: t('cards.area.property') }), h('dd', { text: comp(sf.property) })] : null,
      sf.sexual && isNum(sf.sexual.rate) ? [h('dt', { text: t('cards.area.sexual') }), h('dd', { text: `${t('cards.area.sexRate', { v: fmt1(sf.sexual.rate) })}${isNum(sf.sexual.ratio) ? t('cards.area.sexRatio', { v: fmt1(sf.sexual.ratio) }) : ''}${isNum(sf.sexual.percentile) ? t('cards.area.sexPct', { n: String(Math.round(sf.sexual.percentile)) }) : ''}${sf.sexual.estimated ? t('cards.area.sexEstimated') : ''}${t('cards.area.sexTail')}` })] : null),
    h('p', { class: 'callout', text: t('cards.area.callout', { note: sf.note ? sf.note.charAt(0).toUpperCase() + sf.note.slice(1) + '. ' : '' }) }));
    if (sf.qpv) kids.push(h('p', { class: 'dim', text: t(`cards.area.qpv.${['inside', 'near', 'possibly'].includes(sf.qpv.value) ? sf.qpv.value : 'other'}`, { name: sf.qpv.name ? ` (${sf.qpv.name})` : '' }) }));
  }
  const shops = [[ar.supermarket, t('cards.area.supermarket')], [ar.superette, t('cards.area.superette')], [ar.organic, t('cards.area.organic')], [ar.pharmacy, t('cards.area.pharmacy')]].filter(x => x[0] && isNum(x[0].walk_min));
  if (shops.length) kids.push(h('h4', { text: t('cards.area.shops') }), h('dl', { class: 'facts' }, shops.map(([s, label]) => [h('dt', { text: label }), h('dd', { text: `${t('cards.area.walk', { n: String(Math.round(s.walk_min)) })}${s.name ? `, ${s.name}` : ''}${s.unverified ? t('cards.area.unverified') : ''}` })])),
    h('p', { class: 'dim', text: t('cards.area.walkNote') }));
  // what is around, as plain facts: it does not count in the score (owner decision), folded so it does not clutter
  const near = (lf.items || []).map(i => [h('dt', { text: i.label }), h('dd', { text: (i.key ? i.key === 'market' || i.key === 'riverside_path' : i.label.includes('marché') || i.label.includes('berges')) ? t('cards.yes') : `${i.n10}${i.n5 ? t('cards.area.within5', { n: String(i.n5) }) : ''}` })]); // i18n-ok: reads the French labels the server sends
  if (lf.park) near.push([h('dt', { text: t('cards.area.nearestPark') }), h('dd', { text: t('cards.area.parkWalk', { name: lf.park.name || t('cards.area.park'), n: String(Math.round(lf.park.walk_min)) }) })]);
  if (near.length) kids.push(h('details', { class: 'fold near' }, h('summary', { text: t('cards.area.within10') }), h('dl', { class: 'facts' }, near)));
  return kids.length ? h('section', { class: 'area' }, h('h3', { text: t('cards.area.title') }), kids) : null;
}

// Cost and layout in the detail: the figures behind the price, with how they were obtained, and the layout facts. Each block is left out when there is nothing to say (today's backend gives none of them).
// The monthly cost of a sale, part by part (deal.priceBlock), or why it is not computed.
function saleCost(pb) {
  const rows = [], row = (k, v, cls) => rows.push(h('tr', { class: cls }, h('td', { text: k }), h('td', { class: 'num', text: v })));
  if (pb.price) row(t('cards.f.price'), pb.price);
  if (pb.priceM2) row(t('cards.sale.pricePerM2'), pb.priceM2);
  // the long names of the parts; an unknown part says "non précisé(e)", never 0 €
  for (const p of pb.parts) row(has(`cards.sale.long.${p.key}`) ? t(`cards.sale.long.${p.key}`) : p.label, p.value != null ? euro(p.value) : has(`cards.sale.unk.${p.key}`) ? t(`cards.sale.unk.${p.key}`) : t('cards.sale.unkDefault'), p.value != null ? null : 'unk');
  if (pb.total != null) row(t(pb.complete ? 'cards.sale.costEstimated' : 'cards.sale.costIncomplete'), `≈\u00a0${euro(pb.total)}`, 'total');
  const out = [h('h4', { text: deal.WORDS.buy.costLong }), h('div', { class: 'tbl-wrap' }, h('table', { class: 'cost-table' }, h('tbody', {}, rows)))];
  out.push(h('p', { class: 'dim', text: pb.reason ? (pb.sub || t('cards.priceUnknownLong')) : deal.WORDS.buy.costHelp }));
  return out;
}
const METHOD = { annonce: 'cards.method.annonce', dpe_valeur: 'cards.method.dpe_valeur', dpe_classe: 'cards.method.dpe_classe', periode: 'cards.method.periode' };
function costSection(g) {
  const l = g.l, c = costOf(l, S.settings), d = l.energy_cost_detail, kids = [];
  const pb = deal.priceBlock(l, S.settings, S.household);
  if (pb.kind === 'buy') kids.push(...saleCost(pb));
  else if (c.total != null) {
    const rows = [];
    const row = (k, v, cls) => rows.push(h('tr', { class: cls }, h('td', { text: k }), h('td', { class: 'num', text: v })));
    if (rentCCOf(l).estimated) { row(t('cards.cost.rentHc'), euro(l.rent_hc)); row(t('cards.cost.chargesEstimated'), chargesEstimateText(l) || '?', 'est-row'); row(t('cards.cost.rentCcEstimated'), `≈ ${euro(l.rent_cc_estimate)}`); }
    else if (splitOk(l)) { row(t('cards.cost.rentHc'), euro(l.rent_hc)); row(t('cards.cost.charges'), euro(l.charges)); }
    else if (c.rent != null) row(t(c.basis === 'hc' ? 'cards.cost.rentHcUnknown' : 'cards.cost.rentCc'), euro(c.rent));
    row(c.energy != null ? t('cards.sale.long.energy') : t('cards.cost.energy'), c.energy != null ? euro(c.energy) : t('cards.unknownF'));
    row(t(c.complete ? 'cards.cost.total' : rentCCOf(l).estimated ? 'cards.cost.totalEstimated' : 'cards.cost.totalIncomplete'), (rentCCOf(l).estimated ? '≈\u00a0' : '') + euro(c.total), 'total');
    kids.push(h('h4', { text: t('cards.cost.title') }), h('div', { class: 'tbl-wrap' }, h('table', { class: 'cost-table' }, h('tbody', {}, rows))));
    if (d && (d.method || isNum(d.annual_used) || d.assumptions.length)) {
      const span = isNum(d.annual_low) && isNum(d.annual_high) ? t('cards.energy.between', { lo: euro(d.annual_low), hi: euro(d.annual_high) }) : null;
      const heat = [d.heating_energy, d.heating_collective === true ? t('cards.energy.collective') : d.heating_collective === false ? t('cards.energy.individual') : null,
        d.heating_in_charges === true ? t('cards.energy.inCharges') : null].filter(Boolean).join(', ');
      kids.push(h('p', { class: 'dim', id: 'energy-how', text: `${t('cards.energy.est')}${d.method ? t('cards.energy.from', { method: METHOD[d.method] ? t(METHOD[d.method]) : String(d.method) }) : ''}${isNum(d.annual_used) ? t('cards.energy.used', { v: euro(d.annual_used) }) : ''}${span ? `, ${span}` : ''}.${heat ? t('cards.energy.heating', { v: heat }) : ''}` }),
        d.assumptions.length ? h('ul', { class: 'ai-list assumptions' }, d.assumptions.map(a => h('li', { text: a }))) : null);
    } else if (c.energy == null) kids.push(h('p', { class: 'dim', text: t('cards.energy.none') }));
  }
  // the layout as the listing states it (facts, no note): main bedroom and living room areas, kitchen, WC
  const y = (l.layout && typeof l.layout === 'object') ? l.layout : {}, m2 = v => (isNum(v) ? t('cards.m2', { v: fmt0(v) }) : null), yesNo = v => (v === true ? t('cards.yes') : v === false ? t('cards.no') : null);
  const lf = [[t('cards.layout.mainBedroom'), m2(y.main_bedroom_m2)], [t('cards.layout.living'), m2(y.living_m2)], [t('cards.layout.kitchenOpen'), yesNo(y.kitchen_open)], [t('cards.layout.wcSeparate'), yesNo(y.wc_separate)],
    [t('cards.layout.wcCount'), isNum(y.wc_count) ? String(y.wc_count) : null], [t('cards.layout.bedrooms'), isNum(y.bedroom_count) ? String(y.bedroom_count) : null]].filter(([, v]) => v != null);
  if (lf.length) kids.push(h('h4', { text: t('cards.layout.title') }), h('dl', { class: 'facts', id: 'layout-facts' }, lf.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])));
  const od = outdoorOf(l);
  if (od.kind || od.loggia) kids.push(h('p', { id: 'outdoor-how', text: t('cards.layout.outdoor', { raw: g.result.subs.outdoor.raw, private: od.private ? t('cards.layout.private') : '' }) }));
  return h('section', { class: 'cost-sec' }, h('h3', { text: t('cards.cost.section') }), kids);
}

const AI_WORDS = { open: 'cards.ai.open', semi_open: 'cards.ai.semi_open', closed: 'cards.ai.closed' };
// One column, in reading order: photos, description (AI summary above it), key facts, score, transport with the
// mini-map, rent history, sources, notes and status.
export function buildDetails(g) {
  const l = g.l, bd = breakdown(g), ai = l.ai;
  const pics = picsOf(l);
  const counter = h('span', { class: 'counter', text: photoCount(l, 0, pics.length) });
  const strip = h('div', { class: 'photos', tabindex: 0, 'aria-label': t('cards.photo.scroll') }, pics.map((src, i) => {
    const img = h('img', { src, alt: t('cards.photo.nOf', { i: String(i + 1), n: String(pics.length) }), loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
    const b = h('button', { class: 'ph', type: 'button', 'aria-label': t('cards.photo.enlarge', { i: String(i + 1), n: String(pics.length) }), onclick: () => openGallery(pics, i, l.title || l.city || '', photoNotes(g), galleryExtra(g)) }, img);
    img.addEventListener('error', () => b.remove(), { once: true });
    return b;
  }));
  strip.addEventListener('scroll', () => {
    const w = strip.firstElementChild ? strip.firstElementChild.getBoundingClientRect().width + 8 : 1;
    counter.textContent = photoCount(l, Math.min(pics.length, Math.round(strip.scrollLeft / w) + 1) - 1, pics.length);
  }, { passive: true });
  const cap = !deal.isSale(l) && (g.result.capHint || (l.capped && l.capped.kind)) ? capText(l) : null;
  const ev = Object.entries(l.evidence || {});
  const EV = { parking: 'cards.ev.parking', cellar: 'cards.ev.cellar', cooling: 'cards.ev.cooling', top_floor: 'cards.ev.top_floor', through: 'cards.ev.through', shutters: 'cards.ev.shutters', rent_cap: 'cards.ev.rent_cap', furnished: 'cards.ev.furnished' };
  const sec = (title, ...kids) => h('section', {}, h('h3', { text: title }), kids);
  const aiTags = ai ? [ai.kitchen].map(v => (AI_WORDS[v] ? t(AI_WORDS[v]) : null)).filter(Boolean) : [];
  const mapBox = h('div', { class: 'mini-map' });
  const badgeBox = h('div', { class: 'badges' });
  // the custom criteria of the formula, line by line, and those not evaluated yet (customview.detail); empty otherwise
  let customBox = null;
  const customFill = () => { if (customBox) customBox.remove(); customBox = customview.detail(l, g.result, S.household); if (customBox) bd.el.after(customBox); };
  const sc = stateControls(g, { temporary: true, thread: 'full' });
  const el = h('div', { class: 'details' },
    pics.length ? h('section', { class: 'gallery' }, strip, pics.length > 1 || l.photo_loose ? counter : null,
      l.photo_hidden ? h('button', { class: 'btn loose-more', type: 'button', text: t('cards.photo.seeMore', { what: looseText(l.photo_hidden) }), title: t('cards.photo.looseTitle'),
        onclick: () => openGallery(l.photos_all, pics.length, l.title || l.city || '', photoNotes(g, true), { main: l.photo_main, hidden: 0 }) }) : null) : null,
    incompleteFlat(g) ? h('p', { class: 'dim partial-note', text: INCOMPLETE() }) : null,
    h('section', { class: 'story' }, h('h3', { text: t('cards.description') }),
      ai && ai.summary ? h('p', { class: 'ai-text', text: ai.summary }) : null,
      ai && ai.summary ? h('p', { class: 'dim ai-by', text: t('cards.ai.summaryCheck') }) : null,
      h('div', { class: 'desc', text: l.description || t('cards.noDescription') })),
    sec(t('cards.essentials'), badgeBox, aiTags.length ? h('div', { class: 'badges' }, aiTags.map(x => h('span', { class: 'badge', text: x }))) : null, facts(g),
      ai && ai.red_flags.length ? [h('h4', { text: t('cards.aiFlags') }), h('ul', { class: 'ai-list' }, ai.red_flags.map(r => h('li', {}, h('strong', { text: r.flag }), r.evidence ? ` (${r.evidence})` : '')))] : null,
      ai && ai.questions.length ? [h('h4', { text: t('cards.aiQuestions') }), h('ul', { class: 'ai-list' }, ai.questions.map(q => h('li', { text: q })))] : null,
      ev.length ? [h('h4', { text: t('cards.textSays') }), h('dl', { class: 'facts' }, ev.map(([k, v]) => [h('dt', { text: EV[k] ? t(EV[k]) : k }), h('dd', { text: t('cards.quote', { text: v }) })]))] : null),
    costSection(g),
    h('section', {}, bd.el, cap ? h('p', { class: 'callout', text: cap }) : null),
    sec(t('cards.row.trips'), h('div', { class: 'transit' }, destLines(g)), isNum(l.lat) && isNum(l.lon) ? mapBox : null, hasLegacyTransit() ? parisDetail(g) : null, destJourneys(g)),
    areaSection(g),
    sec(words().history, priceHistory(g)),
    sec(t('cards.src.title'), h('div', { class: 'src-list' }, g.members.map(m => h('div', { class: 'src-row' }, sourceButtons({ members: [m] }).map(b => { if (b.tagName === 'A') b.textContent = t('cards.src.seeListingOn', { site: sourceName(m.source) }); return b; }),
      h('span', { class: 'dim', text: [pubPrice(m), g.members.length > 1 && m !== g.members[0] ? pubGap(m, g.members[0]) : null,
        g.members.length > 1 && m === g.members[0] ? t('cards.src.shown') : null, g.kind === 'lots' && isNum(m.floor) ? floorName(m.floor) : null, pubStatus(m.status)].filter(Boolean).join(', ') }), dupSplitButton(g, m)))),
      dupReason(g)),
    sec(t('cards.trackingNotes'), h('div', { class: 'actions' }, sc.fav, sc.who, sc.sel, sc.by, shareButton(g)), sc.log, ratingControl(g, { full: true }), sc.notes));
  let mm = null;
  customFill();
  return { el, update(animate) { bd.update(animate); badgeBox.replaceChildren(...badges(g)); customFill(); },
    show() { if (!mm && mapBox.isConnected) mm = miniMap(mapBox, g); },
    hide() { if (mm) { mm.destroy(); mm = null; } } };
}

// Header + details, for the sheet.
export function buildSheetContent(g) {
  const l = g.l, ring = makeRing(), contrib = makeContrib(), omark = markBox(), d = buildDetails(g);
  const el = h('div', { class: 'sheet-col' },
    h('div', { class: 'sheet-head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l), h('div', { class: 'facts-line' }, factsText(l).map(x => h('span', { text: x })), h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') })), omark.el)),
    contrib.btn, contrib.legend,
    titleEl(g), pubsEl(g), h('div', { class: 'actions' }, ratingControl(g), sourceButtons(g), shareButton(g), compareToggle(g), ageEl(g)),
    d.el);
  const update = animate => { ring.set(g.result.score, g.result.cut); contrib.set(g.result); omark.set(g); d.update(animate); };
  update(true);
  return { el, update, show: () => d.show(), hide: () => d.hide() };
}
