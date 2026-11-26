// Listing cards, compact rows and the detail view. Listing text comes from the web: text nodes only.
import { h, isNum, fmt0, fmt1, euro, pct, range, parseDate, ago, dayFmt, dateFmt, sourceName, debounce } from './util.js';
import { parisOption, destsOf, bandWords, costOf, rentCCOf, surfaceOf, outdoorOf, layoutChecks, roomOnlyFlag, wantedSuspect, WANTED_BADGE, employerLabel, employerCut } from './scoring.js';
import { S, STATUS_LABELS, stateOf, setStatus, setFav, addNote, deleteNote, isNew, on, profileName, initial, pubsText, priceGap, floorName, photoNotes, fullOf, photoCount, galleryExtra, looseText, enteredOfGroup, canWrite, canDeleteNote, memberClass, scorers, statusChanges } from './store.js';
import { whenWords } from './contact.js';
import { historyText, fullStamp } from './statuslog.js';                 // who put the flat in its status, and when
import { makeRing, makeContrib, openGallery, toast } from './ui.js';
import { markBox } from './duoview.js';
import { incompleteFlat, pictureOf } from './filters.js';
import { miniMap } from './mapview.js';
import { doorLine, journeyDetail, transitLabel } from './journeyview.js';        // door-to-door journeys to the main transit destination
import { destFacts, destTitle, modeWords, journeyLegs } from './dests.js';
import { journeyRows } from './journey.js';
import { dupReportButton, dupSplitButton } from './dupreview.js';      // duplicates review: the two card actions
import { compareToggle } from './compareview.js';                      // comparison of 2 to 4 flats: the "Comparer" toggle
import { ratingControl } from './ratingview.js';                       // contact rating out of 5, common to both profiles
import * as deal from './deal.js';                                     // rent or buy (lot H): price block, words
import * as customview from './customview.js';                         // custom criteria (lot H): chips and detail lines

const MODE = { walk: 'à pied', bike: 'à vélo' };
const approx = l => l.loc_basis === 'commune_centroid' || l.loc_basis === 'city_level';
const mins = v => (isNum(v) ? `${Math.round(v)} min` : '?');

// Line badges in the Île-de-France signage: RER = letter in a circle, Transilien = letter in a square,
// tram = "T2" between two rules, métro = number on a disc.
export function lineBadge(line) {
  const name = line || '?';
  let m;
  if ((m = /^RER\s+(\w)/.exec(name))) return h('span', { class: 'ln rer' + (m[1] === 'A' ? ' a' : ''), title: name, 'aria-label': name, text: m[1] });
  if ((m = /^Transilien\s+(\w)/.exec(name))) return h('span', { class: 'ln tra' + (m[1] === 'J' ? ' j' : ''), title: name, 'aria-label': name, text: m[1] });
  if ((m = /^M[ée]tro\s+(\w+)/.exec(name))) return h('span', { class: 'ln metro', title: name, 'aria-label': name, text: m[1] });
  if ((m = /^(T\d+\w?)$/.exec(name)) || (m = /^Tram(?:way)?\s+(\w+)/.exec(name))) return h('span', { class: 'ln tram', title: `Tram ${m[1]}`, 'aria-label': `Tram ${m[1]}`, text: m[1].startsWith('T') ? m[1] : 'T' + m[1] });
  return h('span', { class: 'ln oth', title: name, 'aria-label': name, text: name.split(' ').pop().slice(0, 3) });
}
// The seed's transit destination (stations model): its label, else the one hub weighed, else "Paris".
const destName = () => { const t = transitLabel(S.settings); if (t) return t; const ws = Object.entries(S.settings.paris.hubs).filter(e => e[1] > 0); return ws.length === 1 ? ws[0][0] : 'Paris'; };
// The seed's transit destination is one of the formula's (an older page, or a household that kept it).
const hasLegacyTransit = () => destsOf(S.settings).some(d => d.id === 'paris' && d.mode === 'transit');

// "Châtelet en 33 min : 11 min à pied, (A) Gare Ouest, puis (14) à Saint-Lazare"
export function transitLine(g, short = false) {
  const l = g.l, p = g.result.subs.paris;
  const door = doorLine(g, lineBadge, short);            // "Châtelet en 34 min à pied : 6 min à pied, bus 272, RER A"
  if (door) return door;
  if (!l.paris || !l.paris.complete) return h('div', { class: 'dim', text: 'Accès Paris : inconnu, hors des gares recensées' });
  if (!p.best) return h('div', {}, 'Accès Paris : ', h('strong', { text: 'aucune gare à portée' }), ' à pied ou à vélo');
  const o = p.best.option, total = h('strong', { text: `${destName()} en ${approx(l) ? 'environ ' : ''}${mins(p.best.minutes)}` });
  if (!o || !o.line) return h('div', {}, total, ` ${MODE[p.best.mode]}`);
  return h('div', {}, total, ` : ${mins(o.access)} ${MODE[o.access_mode] || MODE[p.best.mode]}, `, lineBadge(o.line), o.station || 'gare ?',
    o.transfer && !short ? [', puis ', lineBadge(o.transfer.line), `à ${o.transfer.via || 'la correspondance'}`] : (o.transfer ? ', 1 correspondance' : ''));
}
// One line per destination of the household (dests.js): "Travail en voiture : 31-34 min (en pointe, estimé)",
// "École à vélo : pas encore calculé", "Gare en transports : recalcul en cours". The seed's transit destination with
// the older data keeps its own line (transitLine). An informative destination says so.
export function destLines(g, short = false) {
  return destFacts(g.l, S.settings).map(f => {
    if (f.legacy) return transitLine(g, short);
    const mode = modeWords(f.mode) && !/voiture|transports|vélo/i.test(f.title) ? ` ${modeWords(f.mode)}` : '';
    return h('div', { class: `dest-line dest-${f.state}`, 'data-dest': f.id, title: f.state === 'stale' ? f.note : f.role === 'info' ? "Temps affiché pour information : il ne compte pas dans le score" : null },
      `${f.title}${mode} : `, h('strong', { text: f.text }), f.state === 'ok' && f.note && !short ? h('span', { class: 'dim', text: ` (${f.note})` }) : null,
      f.role === 'info' && !short ? h('span', { class: 'dim', text: ' · pour information' }) : null);
  });
}
// kept for the callers of before: the first line of the car destinations
export const driveLine = g => destLines(g).find(el => el && el.dataset && el.dataset.dest && destsOf(S.settings).some(d => d.id === el.dataset.dest && d.mode === 'drive')) || h('div', { text: 'Trajet en voiture : inconnu' });
// "82 m² · 78 utiles": the stated surface, and the effective one when it differs
export const surfaceText = l => { const s = surfaceOf(l); return s.stated == null ? (s.eff != null ? `${fmt0(s.eff)} m² utiles` : 'surface ?') : `${fmt0(s.stated)} m²${s.differs ? ` · ${fmt0(s.eff)} utiles` : ''}`; };
export const factsText = l => [surfaceText(l), isNum(l.rooms) ? `${l.rooms} pièces` : 'pièces ?',
  isNum(l.bedrooms) ? `${l.bedrooms} chambre${l.bedrooms > 1 ? 's' : ''}` : 'chambres ?'];
// rent without charges + charges shown apart only when they really add up to the rent charges included
const splitOk = l => isNum(l.rent_hc) && isNum(l.charges) && isNum(l.rent) && Math.abs(l.rent_hc + l.charges - l.rent) <= 2;
export const costText = l => { const pb = deal.priceBlock(l, S.settings, S.household); if (pb.kind === 'buy') return pb.reason === 'price' ? 'Prix ?' : pb.reason === 'rate' ? pb.price : `≈\u00a0${deal.euros(pb.total)}`;
  const c = costOf(l, S.settings); return c.total == null ? 'Coût ?' : (rentCCOf(l).estimated ? '≈\u00a0' : '') + euro(c.total); };
// THE price = the total monthly cost (rent + charges + estimated energy), with its parts beside it.
// Energy unknown: the rent charges included, and a discreet "énergie inconnue".
export function priceEl(l) {
  const pb = deal.priceBlock(l, S.settings, S.household);
  if (pb.kind === 'buy') return buyPriceEl(pb);
  const c = costOf(l, S.settings);
  if (c.total == null) return h('div', { class: 'price' }, 'Coût ?', h('small', { text: 'loyer inconnu' }));
  // rent stated without charges and no amount of charges: the charges are an estimate, said at every figure it touches
  const est = rentCCOf(l).estimated, about = est ? '≈\u00a0' : '';
  const rentPart = est ? [`loyer ${euro(l.rent_hc)} HC`, `≈ ${euro(l.rent_cc_estimate)} CC (estimé)`]
    : splitOk(l) ? [`loyer ${euro(l.rent_hc)}`, `charges ${euro(l.charges)}`]
    : c.rent == null ? [] : [c.basis === 'hc' ? `loyer ${euro(c.rent)} hors charges` : `loyer CC ${euro(c.rent)}`];
  if (c.energy == null) return h('div', { class: 'price' }, about + euro(c.total), h('small', { text: est ? 'charges estimées' : c.basis === 'hc' ? 'hors charges' : 'charges comprises' }),
    h('span', { class: 'cost-parts unknown', text: est ? `${rentPart.join(' · ')} · énergie inconnue`.replace(/ €/g, '\u00a0€') : c.basis === 'hc' ? 'charges et énergie inconnues' : 'énergie inconnue' }));
  return h('div', { class: 'price' }, about + euro(c.total), h('small', { text: c.complete ? 'par mois, tout compris' : est ? 'par mois, charges estimées' : c.basis === 'hc' ? 'par mois, charges inconnues' : 'par mois' }),
    h('span', { class: 'cost-parts' }, [...rentPart, `énergie ${euro(c.energy)}`].join(' · ').replace(/ €/g, '\u00a0€'), h('i', { class: 'est', title: "Estimation à partir du DPE, de la surface et du chauffage : voir le détail", text: 'estimé' })));
}
// A flat for sale (deal.priceBlock): the estimated monthly cost with its parts, or the price while no rate is entered.
const nb = t => String(t).replace(/ €/g, '\u00a0€');
function buyPriceEl(pb) {
  if (pb.reason === 'price') return h('div', { class: 'price' }, 'Prix ?', h('small', { text: 'prix inconnu' }));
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
  const note = h('span', { class: 'badge unknown', title: un.map(u => u.label).join(', '), text: un.length > 1 ? `${un.length} critères non évalués` : `${un[0].label} : non évalué` });
  if (box) { box.append(note); return box; }
  return h('div', { class: 'badges' }, note);
}
// "≈ 148 € (médiane de la commune, 23 annonces)": the estimated charges and what the estimate rests on.
export function chargesEstimateText(l) {
  const e = l.charges_estimate; if (!e || !isNum(e.charges)) return null;
  const basis = { commune: 'médiane de la commune', source: `médiane des annonces ${sourceName(e.of || l.source)}`, all: 'médiane de toutes les annonces' }[e.basis] || 'médiane des annonces comparables';
  return `≈ ${euro(e.charges)} (${basis}${isNum(e.n) ? `, ${fmt0(e.n)} annonce${e.n > 1 ? 's' : ''}` : ''})`;
}
export function capText(l) {
  if (!l.cap) return null;
  const hc = isNum(l.rent_hc) ? `${euro(l.rent_hc)} hors charges` : `${euro(l.rent)} charges comprises`;
  return `Plafond légal Pinel et LLI ${l.cap.year} en zone ${l.cap.zone} pour ${fmt0(l.surface)} m² : ${euro(l.cap.max_hc)} hors charges. Loyer annoncé : ${hc}. Un loyer sous le plafond est un indice, pas une preuve : seul le bailleur peut confirmer.`;
}

function badges(g) {
  const l = g.l, r = g.result, out = [], add = (text, cls = '', title) => { out.push(h('span', { class: 'badge ' + cls, title, text })); };
  for (const f of r.flags) add(f, 'warn', 'Temps estimé à moins de 5 min du seuil : à vérifier sur un vrai trajet');
  if (l.capped.kind === 'intermediate') add('logement intermédiaire', 'good', 'Loyer plafonné, sous conditions de ressources');
  else if (l.capped.kind === 'mention') add('mention Pinel ou plafonds', 'good', String(l.capped.label || ''));
  else if (r.capHint) add('loyer au plafond Pinel/LLI ?', 'info', capText(l));
  if (l.capped.kind === 'social') add('logement social ?', 'warn', 'Attribution différente du parc privé');
  if (l.parking === 'yes') add('parking', 'good');
  else if (l.parking === 'no') add('pas de parking', 'bad');
  else if (l.parking === 'optional') add('parking en option', 'info');
  else if (l.parking === 'nearby') add('parking dans la rue', '');
  else add('parking ?', 'unknown');
  const od = outdoorOf(l);
  if (od.kind) add(od.catSafe ? `${od.kind} sûr pour les chats` : `${od.kind}${od.m2 != null ? ` ${fmt0(od.m2)} m²` : ''}`, 'good', od.catSafe ? 'Extérieur en rez-de-chaussée où les chats peuvent sortir sans danger' : undefined);
  const lay = l.layout || {};
  if (lay.wc_separate === true) add('WC séparés', 'good');
  // the living room by its area ("grand séjour"; the 4 m sofa is no longer looked at, 22/11/2026)
  if (isNum(lay.living_m2)) { const lp = S.settings.layout, big = lay.living_m2 >= lp.living_full, tiny = lay.living_m2 <= lp.living_zero;
    add(`séjour de ${fmt0(lay.living_m2)} m²`, big ? 'good' : tiny ? 'warn' : '', `Séjour, cuisine ouverte comprise quand elle l'est : ${big ? 'grand' : tiny ? 'petit' : 'moyen'} (note pleine à partir de ${lp.living_full} m²)`); }
  if (l.dpe) add(`DPE ${l.dpe}`, 'ABC'.includes(l.dpe) ? 'good' : 'FG'.includes(l.dpe) ? 'bad' : ''); else add('DPE ?', 'unknown');
  if (l.summer.ac === true) add(l.summer.ac_kind === 'pac_reversible' ? 'PAC réversible' : 'climatisation', 'good');
  else add(`été ${pct(r.subs.summer.sub)}`, r.subs.summer.sub >= 0.5 ? 'good' : r.subs.summer.sub < 0.3 ? 'bad' : '', `Confort d'été : ${r.subs.summer.raw}`);
  if (l.summer.top_floor === true) add('dernier étage', 'warn');
  if (l.summer.through === true) add('traversant', 'good');
  if (l.aesthetic.parquet === 'yes') add('parquet ou stratifié', 'good', FLOOR_WORDS[l.aesthetic.floor] ? `Sol des pièces de vie : ${FLOOR_WORDS[l.aesthetic.floor]}` : undefined);
  if (l.aesthetic.renovated_or_recent === 'yes' || (isNum(l.year_built) && l.year_built >= S.settings.aesthetic.recent_year)) add(isNum(l.year_built) ? `récent (${l.year_built})` : 'récent ou rénové', 'good');
  const ar = l.area || {}, sv = bandWords((ar.safety || {}).violence);
  if (sv && sv.includes('parmi les plus calmes')) add('commune parmi les plus calmes', 'good', 'Violences aux personnes, chiffres de la commune : voir le détail');
  else if (sv && sv.includes('parmi les plus exposées')) add('commune parmi les plus exposées', 'warn', 'Violences aux personnes, chiffres de la commune : voir le détail');
  if (ar.supermarket && isNum(ar.supermarket.walk_min) && ar.supermarket.walk_min <= 5 && ar.pharmacy && isNum(ar.pharmacy.walk_min) && ar.pharmacy.walk_min <= 7) add(`commerces à ${Math.max(1, Math.round(ar.supermarket.walk_min))} min`, 'good', 'Supermarché et pharmacie à pied');
  if (wantedSuspect(l)) add(WANTED_BADGE, 'warn', l.ad_kind_reason ? `L'annonce ressemble à une recherche de logement : « ${l.ad_kind_reason} »` : "L'annonce ressemble à une recherche de logement, pas à une offre : à vérifier");
  // housing reserved through Action Logement: a discreet badge when the profile's cut lets it through (when it cuts,
  // the "exclue : …" badge below already says it, with the quoted sentence)
  if (employerLabel(l) && !employerCut(l, S.settings)) add(employerLabel(l), 'info', l.employer_scheme_reason ? `L'annonce dit : ${l.employer_scheme_reason}` : 'Logement réservé aux salariés des entreprises cotisant à Action Logement');
  if (roomOnlyFlag(l)) add('chambre en colocation ?', 'warn', l.room_only === true ? (l.room_only_reason || "Le texte indique qu'une seule chambre est louée dans une colocation") : 'Le texte parle de colocation : vérifier que le logement entier est loué');
  if (l.furnished_doubt) add('meublé ?', 'warn', 'Le texte parle de meublé alors que le site annonce une location vide');
  if (l.rent_cc_estimated) add('charges estimées', 'unknown', `Seul le loyer hors charges est annoncé. Charges estimées : ${chargesEstimateText(l) || 'montant inconnu'}`);
  else if (l.rent_basis === 'hc') add('charges ?', 'unknown', 'Seul le loyer hors charges est connu');
  if (hasLegacyTransit() && (!l.paris || !l.paris.complete)) add(`accès ${destName()} ?`, 'unknown', 'Hors de la zone couverte par les données de gares : note neutre et basse en attendant');
  if (approx(l)) add('adresse approximative', 'unknown', 'Seule la commune est connue : distances calculées depuis son centre');
  for (const x of r.likes || []) add(`${x.label} ${x.points > 0 ? '+' : '−'}${fmt1(Math.abs(x.points))}`, x.points > 0 ? 'good' : 'warn', 'Goût réglé dans les Questions : points ajoutés ou retirés à la note');
  for (const c of r.cuts) add(`exclue : ${c}`, c.length > 40 ? 'bad wrap' : 'bad');        // a quoted sentence wraps
  return out;
}

// The 4 badges that decide a first glance: exclusions and warnings first, then known facts, unknowns last.
export function keyBadges(g) {
  const all = badges(g);
  const rank = b => (b.textContent.startsWith('exclue') ? 0 : b.classList.contains('warn') ? 1 : b.classList.contains('unknown') ? 4 : b.classList.contains('info') ? 2 : 3);
  return all.map((b, i) => [rank(b), i, b]).sort((x, y) => x[0] - y[0] || x[1] - y[1]).slice(0, 4).map(x => x[2]);
}

function ageText(g) {
  if (g.status === 'removed') return `retirée le ${dayFmt(g.removedAt)}${g.firstSeen && g.removedAt ? `, restée ${ago(g.firstSeen, g.removedAt)}` : ''}`;
  const base = `vue depuis ${ago(g.firstSeen, S.now)}`;
  return g.status === 'missing' ? `${base}, introuvable au dernier passage` : base;
}
// "vue depuis 6 j": the exact detection date on hover or focus (plain text, set as an attribute: never markup), and a
// discreet dot on a flat detected since my last visit.
function ageEl(g) {
  const fresh = g.status !== 'removed' && isNew(g), d = g.firstSeen;
  const el = h('span', { class: 'age' }, fresh ? h('i', { class: 'new-dot', 'aria-hidden': 'true' }) : null, ageText(g), fresh ? h('span', { class: 'sr-only', text: ', nouvelle depuis votre dernière visite' }) : null);
  if (d) { el.setAttribute('title', `Détectée le ${dateFmt(d)} à ${d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`); el.tabIndex = 0; }
  return el;
}
function sourceLinks(g) {
  return g.members.map(m => m.url && /^https?:\/\//.test(m.url)
    ? h('a', { href: m.url, target: '_blank', rel: 'noopener noreferrer', text: sourceName(m.source) })
    : h('span', { text: `${sourceName(m.source)} (lien indisponible)` }));
}
// "Voir l'annonce": one button per site, opening the source page in a new tab; disabled text when the site gave no link.
export function sourceButtons(g) {
  const many = g.members.length > 1;
  return g.members.map(m => (m.url && /^https?:\/\//.test(m.url)
    ? h('a', { class: 'btn src', href: m.url, target: '_blank', rel: 'noopener noreferrer', text: many ? `Voir sur ${sourceName(m.source)}` : "Voir l'annonce", title: `Ouvrir l'annonce sur ${sourceName(m.source)} dans un nouvel onglet` })
    : h('span', { class: 'btn src disabled', 'aria-disabled': 'true', text: `${sourceName(m.source)} : lien indisponible` })));
}
// A flat published several times (same site or several, same price or not): the card shows the cheapest publication
// still online and says so, with the price, the site and the gap of every other one.
const PUB_STATUS = { active: 'en ligne', missing: 'introuvable au dernier passage', removed: 'retirée' };
const pubsEl = g => { const t = pubsText(g); return t ? h('div', { class: 'pubs', text: t }) : null; };
// Why the publications were put together, in plain words (evidence kept by the backend).
function dupReason(g) {
  const d = g.dup; if (!d || g.members.length < 2) return null;
  const why = { origin: "l'agrégateur indique reprendre l'autre annonce", reference: 'même référence de bien',
    photos: `${isNum(d.n_photos) ? d.n_photos : 'plusieurs'} photos identiques`, 'photos+description': 'une photo identique et des descriptions très proches',
    description: 'descriptions presque identiques', picture: "même photo dans l'alerte mail et l'annonce", decision: 'regroupées par vous' }[d.basis];
  const head = g.kind === 'lots' ? 'Lots jumeaux du même programme (étage ou numéro de lot différent), regroupés sur une carte' : 'Même bien publié plusieurs fois, regroupé sur une carte';
  return h('p', { class: 'dim', text: `${head}${why ? ` : ${why}` : ''}${d.basis && d.basis !== 'origin' ? ', même commune, même surface' : ''}. La carte affiche l'annonce en ligne la moins chère.` });
}
const firstUrl = g => { const m = g.members.find(x => x.url && /^https?:\/\//.test(x.url)); return m ? m.url : null; };
function titleEl(g) {
  const l = g.l, url = firstUrl(g);
  if (!l.title) return null;
  return url ? h('a', { class: 'title', href: url, target: '_blank', rel: 'noopener noreferrer', text: l.title, title: "Ouvrir l'annonce d'origine dans un nouvel onglet" }) : h('div', { class: 'title', text: l.title });
}

// The pictures of a listing: its photos, else the one thumbnail quoted by the alert e-mail (mail-sourced listings).
export const picsOf = l => (l.photos.length ? l.photos : pictureOf(l) ? [pictureOf(l)] : []);
const INCOMPLETE = "Fiche incomplète : la page de l'annonce n'a pas encore été relevée. Elle n'est connue que par une alerte e-mail ou une page de résultats, avec peu de renseignements et une seule image.";
export function photo(l, cls) {
  const pics = picsOf(l);
  if (!pics.length) return h('span', { class: cls || 'nophoto', text: 'Pas de photo' });
  const img = h('img', { src: pics[0], alt: `Photo de l'annonce : ${l.title || l.city || ''}`, loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
  img.addEventListener('error', () => { if (img.dataset.failed) return; img.dataset.failed = '1'; img.alt = 'Photo indisponible'; img.classList.add('broken'); });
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
  const open = h('button', { class: 'thumb-open', type: 'button', 'aria-label': n ? `Agrandir les photos (${lazy ? total : n})` : 'Pas de photo', disabled: !n }, photo(l));
  const count = n > 1 || (lazy && n && total + l.photo_loose > 1) ? h('span', { class: 'count', text: label() }) : null;
  const el = h('div', { class: 'thumb' }, open, count, isNew(g) ? h('span', { class: 'tag-new', text: 'Nouvelle' }) : null,
    incompleteFlat(g) ? h('span', { class: 'tag-partial', title: INCOMPLETE, text: 'fiche incomplète' }) : null);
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
      if (img) { delete img.dataset.failed; img.classList.remove('broken'); img.src = pics[i]; img.alt = `Photo ${i + 1} sur ${n} : ${l.title || l.city || ''}`; }
      count.textContent = label();
      el.dataset.index = i;
    };
    el.append(h('button', { class: 'ph-nav prev', type: 'button', 'aria-label': 'Photo précédente', text: '‹', onclick: () => go(-1) }),
      h('button', { class: 'ph-nav next', type: 'button', 'aria-label': 'Photo suivante', text: '›', onclick: () => go(1) }));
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
  const text = [isNum(l.rent) ? euro(l.rent) : null, isNum(l.surface) ? `${fmt0(l.surface)} m²` : null, isNum(l.rooms) ? `${l.rooms} pièces` : null, l.city].filter(Boolean).join(', ');
  if (navigator.share && window.matchMedia('(pointer: coarse)').matches) {
    try { await navigator.share({ title: 'Affût', text, url }); return; } catch (e) { if (e && e.name === 'AbortError') return; }
  }
  try { await navigator.clipboard.writeText(`${text}\n${url}`); toast('Lien copié.'); }
  catch { window.prompt('Copiez ce lien :', url); }
}
export function shareButton(g) { return h('button', { class: 'btn share', type: 'button', text: 'Partager', title: "Partager le lien court de l'annonce", onclick: () => share(g) }); }
export function stateControls(g, { temporary = false, thread = false } = {}) {
  // a viewer (or a page read with a token) sees the stars, status and notes but has no control to change them
  const ro = !canWrite();
  const fav = h('button', { class: 'fav', type: 'button', 'aria-label': 'Favori', title: 'Ajouter à mes favoris', text: '★', hidden: ro });
  const who = h('span', { class: 'who', 'aria-live': 'polite' });
  const sel = h('select', { class: 'chip-select', 'aria-label': 'Statut de suivi (partagé)', hidden: ro }, Object.entries(STATUS_LABELS).map(([v, t]) => h('option', { value: v, text: t })));
  const selRo = h('span', { class: 'chip-select status-ro', hidden: !ro });
  // "par Chloé, hier": who put the flat in its current status, and when (plain text; the full date in the title)
  const by = h('span', { class: 'status-by', hidden: true });
  const log = h('p', { class: 'status-log', hidden: true });
  const list = h('div', { class: 'thread' });
  const n = scorers().length, seenBy = n > 2 ? ' (visible par tout le foyer)' : n === 2 ? ' (visible par vous deux)' : '';
  const input = h('textarea', { class: 'notes', rows: 2, placeholder: `Ajouter une note${seenBy}`, 'aria-label': 'Nouvelle note', maxlength: 2000, hidden: ro });
  const addBtn = h('button', { class: 'btn', type: 'button', text: 'Ajouter la note', hidden: ro });
  const notes = h('div', { class: 'notes-box' }, list, input, addBtn);
  const sync = () => {
    const s = stateOf(g);
    fav.setAttribute('aria-pressed', s.favourite ? 'true' : 'false');
    who.replaceChildren(...s.favs.filter(p => p !== '*').map(p => h('i', { class: `ini ${memberClass(p)}${p === S.profile ? ' me' : ''}`, title: `Favori de ${profileName(p)}`, text: initial(p) })));
    who.setAttribute('aria-label', s.favs.length ? `Favori de ${s.favs.filter(p => p !== '*').map(profileName).join(' et ')}` : '');
    who.classList.toggle('both', s.favs.filter(p => p !== '*').length > 1);
    sel.value = s.status; sel.dataset.status = s.status; selRo.textContent = STATUS_LABELS[s.status] || s.status; selRo.dataset.status = s.status;
    const e = s.status !== 'nouveau' ? enteredOfGroup(g) : null, when = e && e.at ? whenWords(e.at, new Date()) : '';
    by.hidden = !e || (!e.profile && !when);
    by.textContent = by.hidden ? '' : [e.profile ? `par ${profileName(e.profile)}` : null, when].filter(Boolean).join(', ');
    by.className = `status-by${!by.hidden && e.profile ? ` by-member ${memberClass(e.profile)}` : ''}`;
    if (by.hidden) by.removeAttribute('title');
    else by.setAttribute('title', `${STATUS_LABELS[s.status] || s.status} depuis le ${fullStamp(e.at) || '?'}, ${e.profile ? `par ${profileName(e.profile)}` : 'auteur inconnu (changé avant que les auteurs soient notés)'}`);
    if (thread === 'full') {
      const list = statusChanges(g, 8);
      log.hidden = !list.length;
      log.replaceChildren(...(list.length ? [h('b', { text: 'Historique du statut : ' }), historyText(list, STATUS_LABELS, profileName)] : []));
    }
    if (thread) {
      const shown = thread === 'short' ? s.thread.slice(-2) : s.thread;
      list.replaceChildren(...shown.map(n => h('div', { class: 'note' }, h('div', { class: 'note-by' }, h('i', { class: `ini ${memberClass(n.profile)}`, text: n.profile ? initial(n.profile) : '?' }), h('b', { text: profileName(n.profile) }),
        h('span', { class: 'dim', text: n.at ? dateFmt(parseDate(n.at)) : '' }),
        canDeleteNote(n) ? h('button', { class: 'note-del', type: 'button', 'aria-label': 'Supprimer cette note', text: 'Supprimer', onclick: () => deleteNote(g, n.id) }) : null),
        h('div', { class: 'note-text', text: n.text }))),
        thread === 'short' && s.thread.length > 2 ? h('div', { class: 'dim', text: `${s.thread.length - 2} note${s.thread.length > 3 ? 's' : ''} plus ancienne${s.thread.length > 3 ? 's' : ''} dans le détail` }) : null);
    }
  };
  fav.addEventListener('click', () => setFav(g, !stateOf(g).favourite));
  sel.addEventListener('change', () => {
    const prev = stateOf(g).status, next = sel.value;
    setStatus(g, next);
    if (next === 'ecarte') toast('Annonce écartée.', { action: 'Annuler', onAction: () => setStatus(g, prev, { undo: true }) });
  });
  const submit = async () => { const t = input.value.trim(); if (!t) return; addBtn.disabled = true; if (await addNote(g, t)) input.value = ''; addBtn.disabled = false; };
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
  const text = h('span'), btn = h('button', { class: 'btn small stale-undo', type: 'button', text: 'Annuler' });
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
  const detailsBtn = h('button', { class: 'btn', text: 'Détail', onclick: () => ctx.openDetails(g) });
  const stale = staleNote(() => el, sc.fav);
  const body = h('div', { class: 'body' },
    h('div', { class: 'head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l),
      h('div', { class: 'facts-line' }, factsText(l).map(t => h('span', { text: t })), h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') || 'Ville ?' })), omark.el)),
    contrib.btn, contrib.legend,
    l.ai && l.ai.summary ? h('div', { class: 'ai-sum', title: 'Résumé rédigé par une IA à partir du texte et des photos', text: l.ai.summary }) : null,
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
    sortLine.replaceChildren(...(note ? [h('b', { text: 'Tri' }), note] : []));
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
const PARKING = { yes: 'oui', no: 'non', optional: 'en option ou en supplément', nearby: 'dans la rue seulement' };
export function buildFavCard(g, ctx) {
  const l = g.l, ring = makeRing(), contrib = makeContrib(ctx.unfold && ctx.unfold('fav', g.key)), omark = markBox(), sc = stateControls(g, { thread: 'short' });
  const dd = () => h('dd'), rows = { surface: dd(), trips: dd(), parking: dd(), summer: dd() };
  const flag = h('div', { class: 'badges' });
  const stale = staleNote(() => el, sc.fav);
  const el = h('article', { class: 'fcard', 'data-key': g.key }, photoBrowser(g),
    h('div', { class: 'fbody' },
      h('div', { class: 'head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l), h('div', { class: 'facts-line' }, h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') || 'Ville ?' })), omark.el)),
      contrib.btn, contrib.legend, flag, titleEl(g), pubsEl(g),
      h('dl', { class: 'cmp' }, h('dt', { text: 'Surface' }), rows.surface, h('dt', { text: 'Trajets' }), rows.trips,
        h('dt', { text: 'Parking' }), rows.parking, h('dt', { text: "Confort d'été" }), rows.summer),
      h('label', { class: 'field' }, h('span', { text: 'Statut de suivi' }), sc.sel, sc.by),
      h('div', { class: 'field' }, h('span', { text: 'Notes' }), sc.notes),
      h('div', { class: 'actions' }, sc.fav, sc.who, ratingControl(g), sourceButtons(g), shareButton(g), h('button', { class: 'btn', text: 'Détail', onclick: () => ctx.openDetails(g) }), compareToggle(g)),
      stale.el));
  const card = { el, g, setHint: stale.set };
  card.update = () => {
    const r = g.result;
    ring.set(r.score, r.cut); contrib.set(r); omark.set(g);
    el.classList.toggle('is-removed', g.status === 'removed');
    el.classList.toggle('both', stateOf(g).favs.filter(p => p !== '*').length > 1);
    flag.replaceChildren(...[g.status === 'removed' ? h('span', { class: 'badge bad', text: ageText(g) }) : g.status === 'missing' ? h('span', { class: 'badge warn', text: 'introuvable au dernier passage' }) : null,
      ...r.cuts.map(c => h('span', { class: c.length > 40 ? 'badge bad wrap' : 'badge bad', text: `exclue : ${c}` })), ...r.flags.map(f => h('span', { class: 'badge warn', text: f }))].filter(Boolean));
    flag.hidden = !flag.children.length;
    rows.surface.replaceChildren(factsText(l)[0], h('small', { text: factsText(l).slice(1).join(', ') }));
    rows.trips.replaceChildren(...destLines(g, true));
    rows.parking.replaceChildren(PARKING[l.parking] || 'inconnu', h('small', { text: `extérieur : ${r.subs.outdoor.raw}` }));
    rows.summer.replaceChildren(pct(r.subs.summer.sub), h('small', { text: r.subs.summer.raw }));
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
      h('div', { class: 't2' }, transitLine(g, true))));
  el.addEventListener('mouseenter', () => ctx.hover(g.key, true));
  el.addEventListener('mouseleave', () => ctx.hover(g.key, false));
  el.addEventListener('focus', () => ctx.hover(g.key, true));
  return el;
}

// ---- detail view
function breakdown(g) {
  const tbody = h('tbody');
  const table = h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: 'Critère et valeur' }), h('th', { class: 'num', text: 'Note' }), h('th', { class: 'num', text: 'Poids' }), h('th', { class: 'num', text: 'Points' }))), tbody);
  const rows = new Map();
  const total = h('td', { class: 'num' });
  const cutNote = h('p', { class: 'callout', hidden: true });
  const update = animate => {
    const r = g.result;
    for (const line of r.lines) {
      let row = rows.get(line.key);
      if (!row) {
        const sw = h('i', { class: 'crit-sw' }); sw.style.background = `var(--c-${line.key})`;
        row = { raw: h('span', { class: 'raw' }), opts: h('span', { class: 'raw' }), sub: h('span'), fill: h('i'), w: h('td', { class: 'num' }), c: h('td', { class: 'num' }) };
        row.fill.style.background = `var(--c-${line.key})`;
        row.tr = h('tr', {}, h('td', {}, sw, line.label, row.raw, row.opts, h('span', { class: 'bar' }, row.fill)), h('td', { class: 'num' }, row.sub), row.w, row.c);
        rows.set(line.key, row); tbody.append(row.tr);
      }
      row.raw.textContent = line.raw;
      row.opts.replaceChildren(...(line.options && line.options.length > 1 ? line.options.filter(o => o !== line.best).map(o => h('span', { class: 'opt', text: `ou ${o.label} : ${pct(o.sub)}` })) : []));
      row.sub.textContent = pct(line.sub);
      row.w.textContent = fmt1(line.weight);
      row.c.textContent = fmt1(line.contribution);
      if (animate) { row.fill.style.transform = 'scaleX(0)'; requestAnimationFrame(() => requestAnimationFrame(() => { row.fill.style.transform = `scaleX(${line.sub})`; })); }
      else row.fill.style.transform = `scaleX(${line.sub})`;
    }
    // likes and dislikes (Questions page): points on top of, or off, the weighted note
    for (const tr of tbody.querySelectorAll('tr.like-row')) tr.remove();
    for (const x of r.likes || []) tbody.append(h('tr', { class: 'like-row' }, h('td', {}, `${x.label.charAt(0).toUpperCase()}${x.label.slice(1)}`, h('span', { class: 'raw', text: 'goût, hors critères' })), h('td'), h('td'),
      h('td', { class: 'num', text: `${x.points > 0 ? '+' : '−'}${fmt1(Math.abs(x.points))}` })));
    total.textContent = fmt1(r.score);
    cutNote.textContent = r.cut ? `Exclue par les seuils : ${r.cuts.join(' ; ')}.` : '';
    cutNote.hidden = !r.cut;
  };
  table.append(h('tfoot', {}, h('tr', { class: 'total' }, h('td', { text: 'Score sur 100' }), h('td'), h('td'), total)));
  return { el: h('div', {}, h('h3', { text: 'Détail du score' }), h('div', { class: 'tbl-wrap' }, table), cutNote), update };
}
// Door-to-Paris breakdown (walk / wait / ride / transfer) for the walking and the bike option, the other
// destinations, and the other stations in reach.
function parisDetail(g) {
  const l = g.l, P = l.paris;
  if (!P) return h('p', { class: 'dim', text: 'Temps vers Paris non calculés pour cette annonce.' });
  const journeys = journeyDetail(g, lineBadge);          // computed door-to-door journeys: they replace the station tables below
  if (journeys) return journeys;
  if (!P.complete) return h('p', { class: 'callout', text: "Accès Paris inconnu : cette annonce est hors de la zone couverte par les données de gares. Sa note d'accès est neutre et basse en attendant, ni zéro ni bonne." });
  const period = S.settings.paris.period === 'peak' ? 'peak' : 'offpeak';
  const rows = ['walk', 'bike'].map(mode => [mode, parisOption(l, S.settings, mode)]).filter(r => r[1]).map(([mode, o]) => h('tr', {},
    h('td', {}, h('strong', { text: mode === 'walk' ? 'À pied' : 'À vélo' }), h('span', { class: 'raw' }, lineBadge(o.line), o.station || '?')),
    h('td', { class: 'num', text: mins(o.access) }), h('td', { class: 'num', text: mins(o.wait) }), h('td', { class: 'num', text: mins(o.ride) }),
    h('td', {}, o.transfer ? [lineBadge(o.transfer.line), `${mins(o.transfer.minutes)} via ${o.transfer.via || '?'}`] : 'directe'),
    h('td', { class: 'num' }, h('strong', { text: range(o.min) }))));
  const hub = Object.entries(S.settings.paris.hubs).filter(e => e[1] > 0).sort((a, b) => b[1] - a[1]).map(e => e[0])[0];
  const others = Object.entries(P.hubs).filter(([n]) => n !== hub).map(([n, m]) => { const o = (m.walk && m.walk[period]) || (m.bike && m.bike[period]); return o ? `${n} ${mins(o.min.mid)}${m.walk && m.walk[period] ? '' : ' à vélo'}` : null; }).filter(Boolean);
  const alt = P.stations.filter(st => !rows.length || true).slice(0, 8);
  return [
    rows.length ? h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: `Vers ${transitLabel(S.settings) || hub || 'Paris'}, ${period === 'peak' ? 'en pointe' : 'hors pointe'}` }), h('th', { class: 'num', text: 'Accès' }), h('th', { class: 'num', text: 'Attente' }), h('th', { class: 'num', text: 'Trajet' }), h('th', { text: 'Correspondance' }), h('th', { class: 'num', text: 'Total' }))), h('tbody', {}, rows)))
      : h('p', { class: 'dim', text: 'Aucune gare à portée à pied (25 min) ou à vélo (15 min).' }),
    others.length ? h('p', { class: 'dim', text: `Autres destinations : ${others.join(', ')}.` }) : null,
    alt.length ? [h('h4', { text: 'Gares à portée' }), h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: 'Gare' }), h('th', { class: 'num', text: 'À pied' }), h('th', { class: 'num', text: 'À vélo' }), h('th', { class: 'num', text: 'Attente hors pointe' }), h('th', { text: 'Direct vers' }))),
      h('tbody', {}, alt.map(st => h('tr', {}, h('td', {}, lineBadge(st.line), st.station || '?'), h('td', { class: 'num', text: range(st.walk) }), h('td', { class: 'num', text: range(st.bike) }), h('td', { class: 'num', text: mins(st.wait_offpeak) }),
        h('td', { text: st.direct.join(', ') || 'aucun des pôles' }))))))] : null,
  ];
}
// The computed journeys to the other transit destinations (detail of a listing: l.dest[id].journeys, §6.3): each
// access mode, its total and its legs; the last walk leads to the destination, named by its current label.
function destJourneys(g) {
  const all = g.l.dest && typeof g.l.dest === 'object' ? g.l.dest : {}, out = [];
  for (const d of destsOf(S.settings)) {
    const v = all[d.id];
    if (d.mode !== 'transit' || !v || v.stale || !v.journeys || (d.id === 'paris' && g.l.paris && g.l.paris.journeys)) continue;
    const p = S.settings[d.id] || {}, period = p.period === 'peak' ? 'peak' : 'offpeak', title = destTitle(d);
    const rows = journeyRows(v.journeys, period);
    if (!rows.length) continue;
    out.push(h('h4', { text: `Vers ${title}, ${period === 'peak' ? 'en pointe' : 'hors pointe'}` }),
      rows.map(r => h('details', { class: 'journey', open: r.headline }, h('summary', {}, h('strong', { text: r.label }), ` : ${mins(r.j.minutes_average ?? r.j.minutes)}`),
        h('ol', { class: 'legs' }, journeyLegs(r.j, title).map(leg => (leg.kind === 'ride'
          ? h('li', {}, leg.mode === 'bus' ? h('strong', { text: String(leg.line || 'bus') }) : lineBadge(String(leg.line || leg.mode || 'ligne')), ` ${leg.from || '?'} → ${leg.to || '?'}`, h('span', { class: 'dim', text: ` ${mins(leg.min)} à bord` }))
          : h('li', {}, `${mins(leg.min)} ${leg.kind === 'bike' ? 'à vélo' : 'à pied'}`, h('span', { class: 'dim', text: leg.to ? (leg.transfer ? ` (correspondance vers ${leg.to})` : ` jusqu'à ${leg.to}`) : '' }))))))));
  }
  return out.length ? out : null;
}
const yn = v => (v === true || v === 'yes' ? 'oui' : v === false || v === 'no' ? 'non' : 'inconnu');
function facts(g) {
  const l = g.l, rows = [];
  const add = (k, v) => { if (v != null && v !== '') rows.push(h('dt', { text: k }), h('dd', { text: String(v) })); };
  if (deal.isSale(l)) add('Prix', [isNum(l.price) ? euro(l.price) : null, deal.priceM2Of(l) != null ? deal.eurosM2(deal.priceM2Of(l)) : null,
    deal.SALE_KIND_LABEL[l.sale_kind] || null, l.new_build === true ? 'logement neuf' : null].filter(Boolean).join(', '));
  else add('Loyer', [isNum(l.rent_cc) ? `${euro(l.rent_cc)} charges comprises` : null, isNum(l.rent_hc) ? `${euro(l.rent_hc)} hors charges` : null, l.rent_cc_estimated && isNum(l.rent_cc_estimate) ? `≈ ${euro(l.rent_cc_estimate)} charges comprises (estimé)` : null, isNum(l.charges) ? `charges ${euro(l.charges)}` : l.rent_cc_estimated ? 'charges estimées' : 'charges inconnues',
    isNum(l.rent) && isNum(l.surface) && l.surface > 0 ? `${fmt1(l.rent / l.surface)} €/m²` : null].filter(Boolean).join(', '));
  add('Adresse', [l.address, l.postal_code, l.city].filter(Boolean).join(' ') + (approx(l) ? ' (position : centre de la commune)' : isNum(l.loc_precision_m) && l.loc_precision_m > 0 ? ` (position floutée à ${fmt0(l.loc_precision_m)} m près)` : ''));
  add('Étage', isNum(l.floor) ? `${l.floor === 0 ? 'rez-de-chaussée' : l.floor}${isNum(l.floors) ? ` sur ${l.floors}` : ''}, dernier étage : ${yn(l.summer.top_floor)}` : `inconnu, dernier étage : ${yn(l.summer.top_floor)}`);
  add('Ascenseur', yn(l.elevator));
  add('Parking', { yes: 'oui', no: 'non', optional: 'en option ou en supplément', nearby: 'dans la rue seulement' }[l.parking] || 'inconnu');
  add('Cave', yn(l.cellar));
  add('Extérieur', g.result.subs.outdoor.raw);
  add('Meublé', yn(l.furnished));
  add('DPE, GES', `${l.dpe || 'inconnu'}, ${l.ges || 'inconnu'}`);
  add('Climatisation', yn(l.summer.ac));
  add('Traversant, volets', `${yn(l.summer.through)}, ${yn(l.summer.shutters)}`);
  add('Exposition', l.exposure);
  add('Année de construction', l.year_built || 'inconnue');
  add('Parquet ou stratifié', (FLOOR_WORDS[l.aesthetic.floor] ? `${yn(l.aesthetic.parquet)} (${FLOOR_WORDS[l.aesthetic.floor]})` : yn(l.aesthetic.parquet)) + (l.floor_note ? `. ${l.floor_note}` : ''));
  add('Chauffage', l.heating);
  add('Disponible', l.available_at ? dateFmt(parseDate(l.available_at)) : null);
  add('Agence', l.agency);
  add('Suivi', `${ageText(g)}${g.firstSeen ? `, première détection le ${dateFmt(g.firstSeen)}` : ''}`);
  return h('dl', { class: 'facts' }, rows);
}
// The price of one publication and its gap to the one shown: the rent ones, or those of a sale (deal.pubDiff).
const pubPrice = m => (deal.isSale(m) ? (isNum(m.price) ? euro(m.price) : 'prix ?') : isNum(m.rent) ? euro(m.rent) : 'loyer ?');
const pubGap = (m, first) => { const d = deal.pubDiff(m, first); return d.kind === 'buy' ? d.text : priceGap(m, first); };
function priceHistory(g) {
  if (deal.isSale(g.l)) return saleHistory(g);
  const rows = [];
  for (const m of g.members) for (const p of m.price_history || []) rows.push([parseDate(p.at), m.source, p]);
  rows.sort((a, b) => a[0] - b[0]);
  if (!rows.length) return h('p', { class: 'dim', text: 'Aucun relevé de prix.' });
  const prev = {};
  return h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: 'Date' }), h('th', { text: 'Site' }), h('th', { class: 'num', text: 'Charges comprises' }), h('th', { class: 'num', text: 'Hors charges' }), h('th', { class: 'num', text: 'Variation' }))),
    h('tbody', {}, rows.map(([d, src, p]) => {
      const before = prev[src]; prev[src] = p;
      const delta = before && isNum(before.rent_cc) && isNum(p.rent_cc) ? p.rent_cc - before.rent_cc : null;
      return h('tr', {}, h('td', { text: dateFmt(d) }), h('td', { text: sourceName(src) }), h('td', { class: 'num', text: isNum(p.rent_cc) ? euro(p.rent_cc) : '?' }),
        h('td', { class: 'num', text: isNum(p.rent_hc) ? euro(p.rent_hc) : '?' }), h('td', { class: 'num', text: delta ? `${delta > 0 ? '+' : '−'}${euro(Math.abs(delta))}` : before ? '0 €' : 'premier relevé' }));
    }))));
}

// The price readings of a sale: one price column.
function saleHistory(g) {
  const rows = [];
  for (const m of g.members) for (const p of m.price_history || []) rows.push([parseDate(p.at), m.source, p]);
  rows.sort((a, b) => a[0] - b[0]);
  if (!rows.length) return h('p', { class: 'dim', text: 'Aucun relevé de prix.' });
  const prev = {};
  return h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { text: 'Date' }), h('th', { text: 'Site' }), h('th', { class: 'num', text: 'Prix' }), h('th', { class: 'num', text: 'Variation' }))),
    h('tbody', {}, rows.map(([d, src, p]) => {
      const before = prev[src]; prev[src] = p;
      const delta = before && isNum(before.price) && isNum(p.price) ? p.price - before.price : null;
      return h('tr', {}, h('td', { text: dateFmt(d) }), h('td', { text: sourceName(src) }), h('td', { class: 'num', text: isNum(p.price) ? euro(p.price) : '?' }),
        h('td', { class: 'num', text: delta ? `${delta > 0 ? '+' : '−'}${euro(Math.abs(delta))}` : before ? '0 €' : 'premier relevé' }));
    }))));
}

// "Le quartier": safety in words with its honest limits, what is nearby, shops. Parts not evaluated are left out.
function areaSection(g) {
  const l = g.l, ar = l.area || {}, sf = ar.safety || {}, lf = ar.life || { items: [] }, kids = [];
  const comp = c => `${bandWords(c) || 'non classé'}${isNum(c.ratio) ? ` (${fmt1(c.ratio)} fois la moyenne d'Île-de-France)` : ''}.${c.reliable === false ? ' Peu de faits enregistrés, valeur en partie estimée.' : ''}`;
  if (sf.violence || sf.property) {
    kids.push(h('h4', { text: `Sécurité : chiffres de ${sf.commune ? 'la commune de ' + sf.commune : 'la commune'}` }), h('dl', { class: 'facts' },
      sf.violence ? [h('dt', { text: 'Violences aux personnes' }), h('dd', { text: comp(sf.violence) })] : null,
      sf.property ? [h('dt', { text: 'Atteintes aux biens' }), h('dd', { text: comp(sf.property) })] : null,
      sf.sexual && isNum(sf.sexual.rate) ? [h('dt', { text: 'Violences sexuelles' }), h('dd', { text: `${fmt1(sf.sexual.rate)} faits enregistrés pour 1 000 habitants sur trois ans${isNum(sf.sexual.ratio) ? `, ${fmt1(sf.sexual.ratio)} fois la moyenne régionale` : ''}${isNum(sf.sexual.percentile) ? `, ${Math.round(sf.sexual.percentile)}e centile de la zone` : ''}${sf.sexual.estimated ? ' (valeur départementale de repli)' : ''}. Très sous-déclarées : à lire avec prudence.` })] : null),
    h('p', { class: 'callout', text: `Ces chiffres valent pour toute la commune et ne disent rien d'une rue précise. ${sf.note ? sf.note.charAt(0).toUpperCase() + sf.note.slice(1) + '. ' : ''}La délinquance enregistrée dépend des plaintes déposées (les violences sexuelles sont très sous-déclarées), et les lieux très fréquentés gonflent les taux. À compléter par une visite de jour et de nuit.` }));
    if (sf.qpv) kids.push(h('p', { class: 'dim', text: `${{ inside: 'Dans', near: 'À proximité d\'', possibly: 'Peut-être dans (position floutée)' }[sf.qpv.value] || 'Près d\''}${sf.qpv.value === 'near' ? '' : ' '}un quartier prioritaire de la politique de la ville${sf.qpv.name ? ` (${sf.qpv.name})` : ''} : périmètre socio-économique, pas une mesure de délinquance.` }));
  }
  const shops = [[ar.supermarket, 'Supermarché'], [ar.superette, 'Supérette'], [ar.organic, 'Magasin bio'], [ar.pharmacy, 'Pharmacie']].filter(x => x[0] && isNum(x[0].walk_min));
  if (shops.length) kids.push(h('h4', { text: 'Commerces' }), h('dl', { class: 'facts' }, shops.map(([s, label]) => [h('dt', { text: label }), h('dd', { text: `${Math.round(s.walk_min)} min à pied${s.name ? `, ${s.name}` : ''}${s.unverified ? ' (à vérifier)' : ''}` })])),
    h('p', { class: 'dim', text: 'Temps de marche estimés à vol d\'oiseau corrigé.' }));
  // what is around, as plain facts: it does not count in the score (owner decision), folded so it does not clutter
  const near = (lf.items || []).map(i => [h('dt', { text: i.label }), h('dd', { text: i.label.includes('marché') || i.label.includes('berges') ? 'oui' : `${i.n10}${i.n5 ? `, dont ${i.n5} à moins de 5 min` : ''}` })]);
  if (lf.park) near.push([h('dt', { text: 'Parc le plus proche' }), h('dd', { text: `${lf.park.name || 'parc'}, ${Math.round(lf.park.walk_min)} min à pied` })]);
  if (near.length) kids.push(h('details', { class: 'fold near' }, h('summary', { text: 'À moins de 10 minutes à pied (hors score)' }), h('dl', { class: 'facts' }, near)));
  return kids.length ? h('section', { class: 'area' }, h('h3', { text: 'Le quartier' }), kids) : null;
}

// Cost, effective surface and layout in the detail: the figures behind the price and behind two criteria, with how
// they were obtained. Each block is left out when there is nothing to say (today's backend gives none of them).
// The monthly cost of a sale, part by part (deal.priceBlock), or why it is not computed.
function saleCost(pb) {
  const rows = [], row = (k, v, cls) => rows.push(h('tr', { class: cls }, h('td', { text: k }), h('td', { class: 'num', text: v })));
  if (pb.price) row('Prix', pb.price);
  if (pb.priceM2) row('Prix au m²', pb.priceM2);
  for (const p of pb.parts) row(p.label.charAt(0).toUpperCase() + p.label.slice(1), p.value != null ? euro(p.value) : 'inconnu');
  if (pb.total != null) row(pb.complete ? 'Coût par mois estimé' : 'Coût par mois estimé, incomplet', `≈\u00a0${euro(pb.total)}`, 'total');
  const out = [h('h4', { text: deal.WORDS.buy.costLong }), h('div', { class: 'tbl-wrap' }, h('table', { class: 'cost-table' }, h('tbody', {}, rows)))];
  out.push(h('p', { class: 'dim', text: pb.reason ? (pb.sub || 'prix inconnu') : deal.WORDS.buy.costHelp }));
  return out;
}
const METHOD = { annonce: "le montant indiqué dans l'annonce", dpe_valeur: 'la consommation chiffrée du DPE', dpe_classe: 'la classe du DPE et la surface', periode: 'la période de construction et la surface (estimation grossière)' };
const MARK = { true: ['✓', 'yes', 'oui'], false: ['✗', 'no', 'non'], partial: ['≈', 'part', 'en partie'], null: ['?', 'unk', 'non précisé'] };      // glyph, class, word for screen readers and unknowns
function costSection(g) {
  const l = g.l, c = costOf(l, S.settings), d = l.energy_cost_detail, kids = [];
  const pb = deal.priceBlock(l, S.settings, S.household);
  if (pb.kind === 'buy') kids.push(...saleCost(pb));
  else if (c.total != null) {
    const rows = [];
    const row = (k, v, cls) => rows.push(h('tr', { class: cls }, h('td', { text: k }), h('td', { class: 'num', text: v })));
    if (rentCCOf(l).estimated) { row('Loyer hors charges', euro(l.rent_hc)); row('Charges estimées', chargesEstimateText(l) || '?', 'est-row'); row('Loyer charges comprises, estimé', `≈ ${euro(l.rent_cc_estimate)}`); }
    else if (splitOk(l)) { row('Loyer hors charges', euro(l.rent_hc)); row('Charges', euro(l.charges)); }
    else if (c.rent != null) row(c.basis === 'hc' ? 'Loyer hors charges (charges inconnues)' : 'Loyer charges comprises', euro(c.rent));
    row(c.energy != null ? 'Énergie, estimée' : 'Énergie', c.energy != null ? euro(c.energy) : 'inconnue');
    row(c.complete ? 'Coût total par mois' : rentCCOf(l).estimated ? 'Coût par mois, avec des charges estimées' : 'Coût par mois, incomplet', (rentCCOf(l).estimated ? '≈\u00a0' : '') + euro(c.total), 'total');
    kids.push(h('h4', { text: 'Coût par mois' }), h('div', { class: 'tbl-wrap' }, h('table', { class: 'cost-table' }, h('tbody', {}, rows))));
    if (d && (d.method || isNum(d.annual_used) || d.assumptions.length)) {
      const span = isNum(d.annual_low) && isNum(d.annual_high) ? `entre ${euro(d.annual_low)} et ${euro(d.annual_high)} par an` : null;
      const heat = [d.heating_energy, d.heating_collective === true ? 'collectif' : d.heating_collective === false ? 'individuel' : null,
        d.heating_in_charges === true ? 'déjà compté dans les charges' : null].filter(Boolean).join(', ');
      kids.push(h('p', { class: 'dim', id: 'energy-how', text: `Énergie estimée${d.method ? ` d'après ${METHOD[d.method]}` : ''}${isNum(d.annual_used) ? ` : ${euro(d.annual_used)} par an retenus` : ''}${span ? `, ${span}` : ''}.${heat ? ` Chauffage : ${heat}.` : ''}` }),
        d.assumptions.length ? h('ul', { class: 'ai-list assumptions' }, d.assumptions.map(a => h('li', { text: a }))) : null);
    } else if (c.energy == null) kids.push(h('p', { class: 'dim', text: "Énergie non estimée pour cette annonce : le coût affiché est le loyer seul." }));
  }
  const s = surfaceOf(l), sd = l.surface_eff_detail || [];
  if (s.eff != null && (s.differs || sd.length)) {
    const sign = v => `${v > 0 ? '+' : '−'}${fmt1(Math.abs(v))} m²`;
    kids.push(h('h4', { text: 'Surface utile' }), h('p', { id: 'surface-how', text: `${fmt0(s.eff)} m² utiles${s.stated != null ? ` pour ${fmt0(s.stated)} m² annoncés` : ''}.` }),
      sd.length ? h('dl', { class: 'facts' }, sd.map(i => [h('dt', { text: i.label + (i.assumed ? ' (supposé)' : '') }), h('dd', { text: isNum(i.m2_delta) ? sign(i.m2_delta) : '' })])) : null,
      h('p', { class: 'dim', text: "La place perdue est retirée (2e WC, moitié de l'entrée) ; les surfaces dégradées ne comptent qu'en partie (cave, loggia, chambre au-delà de deux)." }));
  }
  // read on the listing of this sheet (the full one): the list does not carry the reason behind every figure
  const checks = layoutChecks(l, S.settings);
  kids.push(h('h4', { text: 'Agencement' }), h('ul', { class: 'checks', id: 'layout-checks' }, checks.map(k => { const m = MARK[String(k.state)];
    return h('li', { class: m[1] }, h('b', { title: m[2], text: m[0] }), h('span', {}, k.label, h('small', { text: [k.state === null ? m[2] : null, k.note].filter(Boolean).join(', ') }))); })));
  const od = outdoorOf(l);
  if (od.kind || od.loggia) kids.push(h('p', { id: 'outdoor-how', class: od.catSafe ? 'cats' : '', text: `Extérieur : ${g.result.subs.outdoor.raw}${od.private ? ', privatif' : ''}${od.enclosed && !od.catSafe ? ', clos' : ''}.${od.catSafe ? ' Les chats pourraient s\'y promener sans danger.' : ''}` }));
  return h('section', { class: 'cost-sec' }, h('h3', { text: 'Coût, surface et agencement' }), kids);
}

// floor of the living areas (aesthetic.floor); parquet, laminate and wood-look vinyl count alike
const FLOOR_WORDS = { parquet: 'parquet', stratifie: 'stratifié', vinyle_bois: 'vinyle imitation bois', carrelage: 'carrelage', moquette: 'moquette', lino: 'lino', beton: 'béton', autre: 'autre sol' };
const AI_WORDS = { parquet: 'parquet', tiles: 'carrelage', lino: 'lino', carpet: 'moquette', mixed: 'sols mixtes', sizeable: 'séjour spacieux', average: 'séjour moyen', small: 'petit séjour',
  open: 'cuisine ouverte', semi_open: 'cuisine semi-ouverte', closed: 'cuisine fermée' };
// One column, in reading order: photos, description (AI summary above it), key facts, score, transport with the
// mini-map, rent history, sources, notes and status.
export function buildDetails(g) {
  const l = g.l, bd = breakdown(g), ai = l.ai;
  const pics = picsOf(l);
  const counter = h('span', { class: 'counter', text: photoCount(l, 0, pics.length) });
  const strip = h('div', { class: 'photos', tabindex: 0, 'aria-label': 'Photos, faire défiler horizontalement' }, pics.map((src, i) => {
    const img = h('img', { src, alt: `Photo ${i + 1} sur ${pics.length}`, loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' });
    const b = h('button', { class: 'ph', type: 'button', 'aria-label': `Agrandir la photo ${i + 1} sur ${pics.length}`, onclick: () => openGallery(pics, i, l.title || l.city || '', photoNotes(g), galleryExtra(g)) }, img);
    img.addEventListener('error', () => b.remove(), { once: true });
    return b;
  }));
  strip.addEventListener('scroll', () => {
    const w = strip.firstElementChild ? strip.firstElementChild.getBoundingClientRect().width + 8 : 1;
    counter.textContent = photoCount(l, Math.min(pics.length, Math.round(strip.scrollLeft / w) + 1) - 1, pics.length);
  }, { passive: true });
  const cap = g.result.capHint || l.capped.kind ? capText(l) : null;
  const ev = Object.entries(l.evidence || {});
  const EV = { parking: 'Parking', cellar: 'Cave', cooling: 'Climatisation', top_floor: 'Dernier étage', through: 'Traversant', shutters: 'Volets', rent_cap: 'Loyer plafonné', furnished: 'Meublé' };
  const sec = (title, ...kids) => h('section', {}, h('h3', { text: title }), kids);
  const aiTags = ai ? [ai.flooring, ai.living_room, ai.kitchen].map(v => AI_WORDS[v]).filter(Boolean) : [];
  const mapBox = h('div', { class: 'mini-map' });
  const badgeBox = h('div', { class: 'badges' });
  // the custom criteria of the formula, line by line, and those not evaluated yet (customview.detail); empty otherwise
  let customBox = null;
  const customFill = () => { if (customBox) customBox.remove(); customBox = customview.detail(l, g.result); if (customBox) bd.el.after(customBox); };
  const sc = stateControls(g, { temporary: true, thread: 'full' });
  const el = h('div', { class: 'details' },
    pics.length ? h('section', { class: 'gallery' }, strip, pics.length > 1 || l.photo_loose ? counter : null,
      l.photo_hidden ? h('button', { class: 'btn loose-more', type: 'button', text: `Voir aussi les ${looseText(l.photo_hidden)}`, title: "Photos d'une annonce que le serveur n'a pas pu comparer aux autres : elles peuvent les répéter",
        onclick: () => openGallery(l.photos_all, pics.length, l.title || l.city || '', photoNotes(g, true), { main: l.photo_main, hidden: 0 }) }) : null) : null,
    incompleteFlat(g) ? h('p', { class: 'dim partial-note', text: INCOMPLETE }) : null,
    h('section', { class: 'story' }, h('h3', { text: 'Description' }),
      ai && ai.summary ? h('p', { class: 'ai-text', text: ai.summary }) : null,
      ai && ai.summary ? h('p', { class: 'dim ai-by', text: "Résumé rédigé par une IA à partir du texte et des photos, à vérifier." }) : null,
      h('div', { class: 'desc', text: l.description || 'Pas de description.' })),
    sec("L'essentiel", badgeBox, aiTags.length ? h('div', { class: 'badges' }, aiTags.map(t => h('span', { class: 'badge', text: t }))) : null, facts(g),
      ai && ai.aesthetic_note ? h('p', { class: 'ai-note', text: `Esthétique${g.result.subs.aesthetic.how ? ` ${g.result.subs.aesthetic.how}` : ''}${isNum(l.aesthetic.score) ? ` ${pct(l.aesthetic.score)}` : ''}, avis de l'IA : ${ai.aesthetic_note}` }) : null,
      ai && ai.red_flags.length ? [h('h4', { text: "Points d'attention relevés par l'IA" }), h('ul', { class: 'ai-list' }, ai.red_flags.map(r => h('li', {}, h('strong', { text: r.flag }), r.evidence ? ` (${r.evidence})` : '')))] : null,
      ai && ai.questions.length ? [h('h4', { text: 'Questions à poser à la visite' }), h('ul', { class: 'ai-list' }, ai.questions.map(q => h('li', { text: q })))] : null,
      ev.length ? [h('h4', { text: 'Ce que dit le texte' }), h('dl', { class: 'facts' }, ev.map(([k, v]) => [h('dt', { text: EV[k] || k }), h('dd', { text: `« ${v} »` })]))] : null),
    costSection(g),
    h('section', {}, bd.el, cap ? h('p', { class: 'callout', text: cap }) : null),
    sec('Trajets', h('div', { class: 'transit' }, destLines(g)), isNum(l.lat) && isNum(l.lon) ? mapBox : null, hasLegacyTransit() ? parisDetail(g) : null, destJourneys(g)),
    areaSection(g),
    sec(words().history, priceHistory(g)),
    sec('Annonce d\'origine', h('div', { class: 'src-list' }, g.members.map(m => h('div', { class: 'src-row' }, sourceButtons({ members: [m] }).map(b => { if (b.tagName === 'A') b.textContent = `Voir l'annonce sur ${sourceName(m.source)}`; return b; }),
      h('span', { class: 'dim', text: [pubPrice(m), g.members.length > 1 && m !== g.members[0] ? pubGap(m, g.members[0]) : null,
        g.members.length > 1 && m === g.members[0] ? 'prix affiché' : null, g.kind === 'lots' && isNum(m.floor) ? floorName(m.floor) : null, PUB_STATUS[m.status] || null].filter(Boolean).join(', ') }), dupSplitButton(g, m)))),
      dupReason(g)),
    sec('Suivi et notes', h('div', { class: 'actions' }, sc.fav, sc.who, sc.sel, sc.by, shareButton(g)), sc.log, ratingControl(g, { full: true }), sc.notes));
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
    h('div', { class: 'sheet-head' }, ring.el, h('div', { class: 'head-txt' }, priceEl(l), h('div', { class: 'facts-line' }, factsText(l).map(t => h('span', { text: t })), h('span', { class: 'city', text: [l.city, l.postal_code].filter(Boolean).join(' ') })), omark.el)),
    contrib.btn, contrib.legend,
    titleEl(g), pubsEl(g), h('div', { class: 'actions' }, ratingControl(g), sourceButtons(g), shareButton(g), compareToggle(g), ageEl(g)),
    d.el);
  const update = animate => { ring.set(g.result.score, g.result.cut); contrib.set(g.result); omark.set(g); d.update(animate); };
  update(true);
  return { el, update, show: () => d.show(), hide: () => d.hide() };
}
