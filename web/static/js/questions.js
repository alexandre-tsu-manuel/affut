// "Questions": what matters to ONE profile, and the formula it implies for that profile alone (each profile has its
// own formula; nothing here ever mixes two profiles' answers). Pure module (no DOM, no network), shared by
// the page and by the tests (node --test).
//
// No answer is an amount of money. The answers are:
//   importance   a position on one scale from "Ça m'est égal" to "Indispensable" (LEVELS: 7 marks, any position in
//                between), given by a tap on a row or by dragging a chip on the frieze: two views of the same number.
//                Geometric: one mark up = twice the value (value = 2^(position/100 - 1), 0 under half a mark).
//   comparisons  "which matters more, A or B?" with five answers (A much / A a little / same / B a little / B much).
//                Each is a ratio between two values; they are fitted with the importances by regularised least
//                squares on the logarithms (fit()).
//   thresholds   for a continuous criterion (minutes, m²): the point where it stops bothering and the point where it
//                is plainly bad, optionally three points in between. They draw the curve of its note
//                (curvePoints(): note = 1 - (1 - g)^2, g = progress from the bad end to the good end).
//
// THE FORMULA (relative and mass-preserving; nothing is calibrated in euros):
//   1. the profile's answers give a value v_i >= 0 to each item (an item = "this rather than that").
//   2. (the other profile's answers play no part: its formula is derived the same way, from its answers alone.)
//   3. per criterion k, the values of its items give the shape of its note (levels, shares, curve) when there is
//      something to tell its items apart, and V_k = value of one full note of k (value of an item / the difference of
//      note it makes).
//   4. A = the criteria answered, other than the cost and those set by hand. New weight of k in A:
//          w_k = V_k / sum_A(V) x sum_A(current weights)
//      The answered criteria share between them the weight they already had. Every other weight, the cost first,
//      stays exactly as it is. With fewer than two criteria in A nothing moves.
//   5. the price against everything else is set apart, by hand: the weight of the cost (shareGroups()).
//   6. likes and dislikes (bipolar track, -4 "rédhibitoire" .. +4 "j'adore") bear on features that are not criteria
//      (ground floor without a garden, last floor, high floor, cellar). Each becomes points added to or taken from the
//      note of a listing that has the feature: points = +/- value x (sum_A weights / sum_A V), the same exchange rate as
//      the criteria (a dislike rated like "ça compte" costs what a "ça compte" thing brings). settings.likes.
// Euros only appear as a read-out (euroEquivalent()), in the two anchors of the cost curve (what total cost is
// comfortable, where it starts to hurt), and in the either/or price scenarios whose only effect is to SUGGEST a weight
// for the cost (costSuggestion()). Every number given (minutes, m², euros) is an anchor of a curve, never a ramp end.
//
// Storage: the existing answers API (one integer per profile and key), nothing to migrate:
//   iv_<row or item id> = position 0..600      pr_<a>__<b> = 1..5 (0 = passed for now)
//   tc_<criterion> / tg_<criterion> = thresholds (comfort / bother)   cp_<criterion>_<1..3> = note in % at 25/50/75 %
//   sk_cv_<criterion> = 1: curve question passed for now      mw_<criterion> = weight set by hand ("skip" = no more)
//   bp_<feature> = 16 + 4 x (like, -4..+4)      rs_<item> / rc_<item> = start gap and choices of a price scenario
//   <id of the former page> = euros, "must" or "skip": read as the nearest importance (oldPosition()), to confirm.
//
// Context of the texts: c = { me, dest } (the page passes it): `me` the member answering, `dest(id)` the household's
// destination (household.dest: {...destination, mine, who}) or a table {id: destination}. Without it the texts are
// those of a member speaking of their own trips. The household's destinations other than the seed's `drive` and
// `paris` get their own row and item (`c_<id>`, setDestinations()); the questions of a criterion turned off are
// hidden (hiddenQuestions()).
import { DEFAULTS, CRITERIA, subScores, clone, curveAt, outdoorOf, surfaceOf, layoutChecks, featuresOf, BEDROOM_FACTOR, destDefaults } from './scoring.js';
import * as custom from './custom.js';
import { kind as householdKind } from './household.js';

// ---- the destinations in the texts ---------------------------------------------------
const destOf = (c, id) => (c && c.dest ? (typeof c.dest === 'function' ? c.dest(id) : c.dest[id]) : null) || null;
const toDest = (c, id) => { const d = destOf(c, id); return d && d.label ? ` vers ${d.label}` : ''; };
const someoneElse = (c, id) => { const d = destOf(c, id); return d && !d.mine && d.who ? d.who : null; };
const forWho = (c, id) => { const w = someoneElse(c, id); return w ? ` pour ${w}` : ''; };
const placeOf = (c, id) => { const d = destOf(c, id); return d && d.label ? d.label : 'la destination'; };
const cap1 = t => t.charAt(0).toUpperCase() + t.slice(1);
const driveQ = id => c => { const w = someoneElse(c, id); return w ? `Jusqu'à combien de minutes de voiture${toDest(c, id)} ça ne dérange pas du tout ${w} ?` : `Jusqu'à combien de minutes de voiture${toDest(c, id)} ça ne te dérange pas du tout ?`; };
const driveRow = id => c => { const w = someoneElse(c, id); return w ? `Le trajet en voiture de ${w}${toDest(c, id)}` : `Ton trajet en voiture${toDest(c, id)}`; };

// ---- the importance scale --------------------------------------------------------
export const LEVELS = ["Ça m'est égal", 'Un tout petit plus', 'Un petit plus', 'Ça compte', 'Important', 'Très important', 'Indispensable'];
export const POS_MAX = 600, LEVEL_MUST = 6, NUDGE = 25;
const isNum = v => typeof v === 'number' && Number.isFinite(v);
const clampN = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const mean = xs => xs.reduce((a, b) => a + b, 0) / xs.length;
export const valueOf = pos => (isNum(pos) && pos >= 50 ? 2 ** (pos / 100 - 1) : 0);
export const positionOf = v => (v > 0 ? clampN(Math.round((Math.log2(v) + 1) * 100), 50, POS_MAX) : 0);
export const levelOf = pos => clampN(Math.round(pos / 100), 0, LEVEL_MUST);
// "Ça compte", "Ça compte, un peu plus", "Ça compte, un peu moins"
export function positionText(pos) {
  if (!isNum(pos)) return 'sans réponse';
  const l = levelOf(pos), off = pos - l * 100;
  return LEVELS[l] + (off >= 20 ? ', un peu plus' : off <= -20 ? ', un peu moins' : '');
}
// answers of the former page (euros a month, "must", "skip") as a position: 0 -> égal, 25 -> un petit plus,
// 50 -> ça compte, 100 and 150 -> important, 200 and 300 -> très important, must -> indispensable.
export const MUST = 'must', SKIP = 'skip';
const OLD_CHIPS = [[0, 0], [25, 200], [50, 300], [100, 400], [150, 400], [200, 500], [300, 500]];
export function oldPosition(v) {
  if (v === MUST) return POS_MAX;
  if (!isNum(v) || v < 0) return null;
  return OLD_CHIPS.reduce((best, c) => (Math.abs(c[0] - v) < Math.abs(best[0] - v) ? c : best))[1];
}
// the five answers of a comparison, as log-ratios value(A) / value(B): "nettement" = 3 times, "un peu" = 1.5 times
export const PAIR_ANSWERS = ['A, nettement', 'A, un peu', 'Pareil', 'B, un peu', 'B, nettement'];
export const PAIR_T = [null, Math.log(3), Math.log(1.5), 0, -Math.log(1.5), -Math.log(3)];
export const MIN_DELTA = 0.02;                              // under this difference of note an item says nothing

// ---- continuous criteria: two thresholds, a curve ---------------------------------
// comfort: where the note is full. bother: where it is zero. options: the values offered. def: what the current
// settings amount to (shown before any answer; not answering changes nothing).
export const CURVES = {
  drive: { unit: 'min', comfortQ: driveQ('drive'),
    botherQ: () => "À partir de combien de minutes c'est franchement pénible ?", comfort: [5, 10, 15, 20, 25], bother: [25, 30, 35, 40, 45], def: s => [s.drive.plateau, 40], note: 'Le matin en heure de pointe. Au-delà du maximum fixé pour la destination, les annonces sont déjà écartées.' },
  paris: { unit: 'min', comfortQ: c => `Jusqu'à combien de minutes pour rejoindre ${placeOf(c, 'paris')} c'est parfait ?`, botherQ: () => 'À partir de combien de minutes c\'est franchement trop loin ?', comfort: [15, 20, 25, 30, 35], bother: [40, 45, 50, 60, 75], def: s => [s.paris.full, s.paris.zero], note: 'De la porte au quai : marche, attente et train compris.' },
  surface: { unit: 'm²', comfortQ: () => "À partir de quelle surface des m² en plus ne t'apportent presque plus rien ?", botherQ: () => "En dessous de quelle surface c'est vraiment trop petit pour vous ?", comfort: [75, 80, 85, 90, 100, 110], bother: [55, 60, 65, 70], def: s => [s.surface.full, s.surface.zero], note: 'Surface utile du logement.' },
  supermarket: { unit: 'min', comfortQ: () => "Jusqu'à combien de minutes à pied le supermarché est « juste à côté » ?", botherQ: () => "À partir de combien de minutes à pied tu prends la voiture ?", comfort: [3, 5, 8, 10], bother: [12, 15, 20, 30], def: s => [s.supermarket.full, s.supermarket.zero], note: 'Un vrai supermarché, pas une supérette.' },
  // the cost: the second anchor is where it starts to hurt (a quarter of the note lost), so the note reaches zero as far
  // again beyond it: zero = 2 x anchor - comfort
  cost: { unit: '€', half: true, comfortQ: () => "Jusqu'à quel coût total par mois vous êtes à l'aise ?", botherQ: () => 'À partir de quel coût total tu commences à tiquer ?', comfort: [1100, 1200, 1300, 1400, 1500, 1600], bother: [1500, 1600, 1700, 1800, 1900, 2000],
    def: s => [s.cost.full, s.cost.zero], note: 'Loyer, charges et énergie estimée. Le plafond de loyer (charges comprises) reste un seuil à part.' },
  pharmacy: { unit: 'min', comfortQ: () => "Jusqu'à combien de minutes à pied la pharmacie est « juste à côté » ?", botherQ: () => "À partir de combien de minutes à pied c'est trop loin ?", comfort: [3, 5, 8, 10], bother: [12, 15, 20, 30], def: s => [s.pharmacy.full, s.pharmacy.zero], note: null },
};
export const CURVE_G = [0.25, 0.5, 0.75];
// Note at progress g (0 at the bother threshold, 1 at the comfort one): fast at first, then flattening.
export const shapeAt = g => 1 - (1 - clampN(g, 0, 1)) ** 2;
// The curve as scoring.js reads it: [[x, note], ...] by increasing x. ys: the notes at 25 / 50 / 75 % of the way
// (default: shapeAt), forced to rise.
export function curvePoints(comfort, bother, ys = null) {
  if (!isNum(comfort) || !isNum(bother) || comfort === bother) return null;
  let last = 0;
  const mid = CURVE_G.map((g, i) => { const y = ys && isNum(ys[i]) ? clampN(ys[i], 0, 1) : shapeAt(g); last = Math.max(last, y); return [bother + (comfort - bother) * g, Math.round(last * 1e4) / 1e4]; });
  const pts = [[bother, 0], ...mid, [comfort, 1]];
  return comfort > bother ? pts : pts.reverse();
}
// The thresholds in force: those of the curve when one is set, else what the usual parameters amount to.
export function thresholds(crit, settings = DEFAULTS) {
  const cv = settings[crit] ? settings[crit].curve : null;
  if (Array.isArray(cv) && cv.length >= 2 && curveAt(cv, cv[0][0]) != null) { const up = cv[0][1] < cv[cv.length - 1][1]; return { comfort: cv[up ? cv.length - 1 : 0][0], bother: cv[up ? 0 : cv.length - 1][0] }; }
  const [comfort, bother] = CURVES[crit].def(settings);
  return { comfort, bother };
}

// ---- the two situations of an item, as patches of a blank listing ----------------
const BASE = { rent: 1500, rent_basis: 'cc', surface: 75, summer: {}, capped: { kind: null }, cap: null, aesthetic: {}, area: {}, paris: null, drive: null };
const parisAt = (min, mode = 'walk') => s => { const o = { min: { mid: min, lo: min, hi: min } }, way = { offpeak: o, peak: o }, none = { offpeak: null, peak: null };
  return { paris: { complete: true, stations: [], hubs: Object.fromEntries(Object.keys(s.paris.hubs).map(hub => [hub, { walk: mode === 'walk' ? way : none, bike: mode === 'bike' ? way : none }])) } }; };
const AT = { drive: x => () => ({ drive: { mid: x, estimate: true } }), paris: x => parisAt(x), surface: x => () => ({ surface_eff: x }),
  supermarket: x => () => ({ area: { supermarket: { walk_min: x, kind: 'supermarket' } } }), pharmacy: x => () => ({ area: { pharmacy: { walk_min: x } } }) };
const span = crit => ({ a: s => AT[crit](thresholds(crit, s).bother)(s), b: s => AT[crit](thresholds(crit, s).comfort)(s) });
const out = o => ({ outdoor: { kind: null, ...o } });
const old80 = o => ({ year_built: 1980, aesthetic: { parquet: 'no', renovated_or_recent: 'no', ...o } });
const avg = o => ({ area: { safety: { violence: { ratio: 1 }, property: { ratio: 1 }, ...o } } });
const setCut = (key, patch) => ({ active: s => !!(s.cuts[key] && s.cuts[key].on && Object.entries(patch).every(([k, v]) => k === 'on' || s.cuts[key][k] === v)),
  apply: s => { Object.assign(s.cuts[key], patch, { on: true }); } });
const unit = (crit, t) => `${t.comfort} ${CURVES[crit].unit} plutôt que ${t.bother}`;

// ---- items: "this rather than that" ----------------------------------------------
// label: the better situation. vs: the worse one ("plutôt que ..."). f: share of its criterion's note the item is
// worth with the default settings; an item nobody rated follows the others of its criterion in these proportions.
const I = (id, row, crit, f, label, vs, a, b, more = {}) => ({ id, row, crit, f, label: typeof label === 'function' ? label : () => label, vs: typeof vs === 'function' ? vs : () => vs, a, b, ...more });
export const ITEMS = [
  I('c_drive', 'c_drive', 'drive', 1, c => `Un trajet en voiture court${toDest(c, 'drive')}${forWho(c, 'drive')}`, (c, t) => unit('drive', t || thresholds('drive')), span('drive').a, span('drive').b, { curve: true }),
  I('c_paris', 'p_paris', 'paris', 1, c => `Rejoindre vite ${placeOf(c, 'paris')}`, (c, t) => unit('paris', t || thresholds('paris')), span('paris').a, span('paris').b, { curve: true }),
  // Informational (the score uses the walk + bus + public-transport time, the bike is shown, never scored): the answer only sets paris.bike_factor, which no listing with a computed journey reads.
  // Kept in the pool: taking it out of itemsOf() stalls the refine batch (tried, browser check `questions`).
  I('paris_walk', 'p_paris', 'paris', 0.25, 'La gare à pied', 'la gare à vélo, à temps total égal (information : hors note)', parisAt(25, 'bike'), parisAt(25)),
  I('c_surface', 'c_surface', 'surface', 1, 'De la place', (c, t) => unit('surface', t || thresholds('surface')), span('surface').a, span('surface').b, { curve: true }),
  I('parking', 'p_parking', 'parking', 1, 'Une place de parking incluse', 'la voiture dans la rue, sans place facile', { parking: 'no' }, { parking: 'yes' }),
  I('parking_opt', 'p_parking', 'parking', 0.7, 'Une place de parking en option payante', 'aucune place possible', { parking: 'no' }, { parking: 'optional' }),
  I('parking_near', 'p_parking', 'parking', 0.2, 'Du stationnement facile dans la rue', 'aucune place possible', { parking: 'no' }, { parking: 'nearby' }),
  I('summer_cool', 'p_summer', 'summer', 0.8, 'La climatisation', "un logement qui chauffe l'été (DPE E, sans climatisation)", { dpe: 'E', summer: {} }, { dpe: 'E', summer: { ac: true } }),
  I('summer_dpe', 'p_summer', 'summer', 0.45, 'Un logement bien isolé (DPE B), sans climatisation', 'un logement mal isolé (DPE E)', { dpe: 'E', summer: {} }, { dpe: 'B', summer: {} }),
  I('summer_top', 'p_summer', 'summer', 0.25, 'Ne pas être au dernier étage sous le toit', "le dernier étage, plus chaud l'été", { dpe: 'B', summer: { top_floor: true } }, { dpe: 'B', summer: {} }),
  I('summer_through', 'p_summer', 'summer', 0.1, 'Un logement traversant', "un logement d'un seul côté, sans courant d'air", { dpe: 'E', summer: {} }, { dpe: 'E', summer: { through: true } }),
  I('outdoor_balcony', 'p_outdoor', 'outdoor', 0.5, 'Un balcon', 'aucun extérieur', out({}), out({ kind: 'balcon' })),
  I('outdoor', 'p_outdoor', 'outdoor', 0.7, "Une terrasse d'environ 10 m²", 'aucun extérieur', out({}), out({ kind: 'terrasse' })),
  I('outdoor_garden', 'p_outdoor', 'outdoor', 0.8, 'Un jardin privatif', 'aucun extérieur', out({}), out({ kind: 'jardin' })),
  I('outdoor_cats', 'p_outdoor', 'outdoor', 1, 'Un jardin clos en rez-de-chaussée, sûr pour un animal', 'aucun extérieur', out({}), out({ kind: 'jardin', ground_floor: true, enclosed: true, cat_safe: true })),
  // the bedroom (22/11/2026): only a stated area under the threshold fails it; its f is before BEDROOM_FACTOR (SHAPES.layout)
  I('layout_bedroom', 'p_bedroom', 'layout', 0.3, 'Une chambre où tient un lit double', 'une chambre vraiment trop petite', s => ({ layout: { main_bedroom_m2: s.layout.bedroom_min - 2 } }), s => ({ layout: { main_bedroom_m2: s.layout.bedroom_min + 3, bedroom_cupboard: true } })),
  I('layout_cupboard', 'p_bedroom', 'layout', 0.045, 'Un placard dans la chambre', 'une chambre sans rangement', { layout: { main_bedroom_m2: 12, bedroom_cupboard: false } }, { layout: { main_bedroom_m2: 12, bedroom_cupboard: true } }),
  I('layout_office', 'layout_office', 'layout', 0.4, 'Une vraie pièce bureau', 'le bureau dans un coin du salon', { layout: { office_room: false } }, { layout: { office_room: true } }),
  // "grand séjour" replaces the 4 m sofa (22/11/2026); the sofa's stored answers are read as its own (migrateAnswers)
  I('layout_living', 'layout_living', 'layout', 0.3, 'Un grand séjour', 'un petit séjour', s => ({ layout: { living_m2: s.layout.living_zero } }), s => ({ layout: { living_m2: s.layout.living_full } })),
  I('layout_wc', 'layout_wc', 'layout', 0.2, 'Des WC séparés', 'des WC dans la salle de bain', { layout: { wc_separate: false } }, { layout: { wc_separate: true } }),
  I('aes_parquet', 'aes_parquet', 'aesthetic', 0.25, 'Du parquet ou du stratifié', 'du carrelage ou du lino', old80({}), old80({ parquet: 'yes' })),
  I('aes_recent', 'aes_recent', 'aesthetic', 0.25, 'Un logement récent ou rénové', 'un logement des années 1980 jamais refait', old80({}), old80({ renovated_or_recent: 'yes' })),
  I('aes_old', 'aes_old', 'aesthetic', 0.15, "Un immeuble d'après 1975", "un immeuble d'avant 1975, jamais rénové", { ...old80({}), year_built: 1965 }, old80({})),
  I('capped', 'capped', 'capped', 1, 'Un loyer plafonné', 'un bail classique au même prix', { capped: { kind: null } }, { capped: { kind: 'intermediate' } }),
  I('c_supermarket', 'p_supermarket', 'supermarket', 1, 'Un supermarché à pied', (c, t) => unit('supermarket', t || thresholds('supermarket')), span('supermarket').a, span('supermarket').b, { curve: true }),
  I('supermarket_ette', 'p_supermarket', 'supermarket', 0.5, 'Une supérette à 5 min à pied', 'aucun commerce à moins de 25 min', { area: { supermarket: { walk_min: 60, kind: 'supermarket' } } }, { area: { supermarket: { walk_min: 60, kind: 'supermarket' }, superette: { walk_min: 1 } } }),
  I('c_pharmacy', 'c_pharmacy', 'pharmacy', 1, 'Une pharmacie à pied', (c, t) => unit('pharmacy', t || thresholds('pharmacy')), span('pharmacy').a, span('pharmacy').b, { curve: true }),
  I('safety_violence', 'p_safety', 'safety', 0.75, 'Deux fois moins de violences que la moyenne', 'une commune dans la moyenne de la zone', avg({}), avg({ violence: { ratio: 0.5 } })),
  I('safety_property', 'p_safety', 'safety', 0.25, 'Deux fois moins de vols et de cambriolages', 'une commune dans la moyenne de la zone', avg({}), avg({ property: { ratio: 0.5 } })),
];
// ---- rows of the overview: one tap each --------------------------------------------
// A row with several items gives its importance to each of them (in the proportions `f`) until one is rated alone.
// must: the hard filter proposed when the row is "Indispensable" (a suggestion, never applied alone).
// old: ids of the former page whose answer the row takes over.
const R = (id, group, ref, label, desc, more = {}) => ({ id, group, ref, label: typeof label === 'function' ? label : () => label, desc: typeof desc === 'function' ? desc : () => desc, ...more });
export const ROWS = [
  R('c_drive', 'Trajets', 'c_drive', driveRow('drive'), (c, t) => `${unit('drive', t.drive)}, le matin en heure de pointe`, { old: ['drive_15_25'],
    must: { text: 'Exclure les annonces à plus de 30 min de voiture', ...setCut('drive', { max: 30 }) } }),
  R('p_paris', 'Trajets', 'c_paris', c => `${cap1(placeOf(c, 'paris'))} en transports`, (c, t) => `${unit('paris', t.paris)}, de la porte au quai`, { old: ['paris_30_45'], must: { text: 'Exclure les annonces à plus de 45 min en transports', ...setCut('paris', { max: 45 }) } }),
  R('c_surface', 'Logement', 'c_surface', 'De la place', (c, t) => `${unit('surface', t.surface)} de surface utile`, { old: ['surface_10'], must: { text: 'Exclure les annonces de moins de 75 m²', ...setCut('surface', { min: 75 }) } }),
  R('p_parking', 'Logement', 'parking', 'Une place de parking', 'Une place incluse dans le loyer, plutôt que la voiture dans la rue', { old: ['parking'], must: { text: 'Exclure les annonces sans parking', ...setCut('parking', {}) } }),
  R('p_summer', 'Logement', 'summer_cool', "Un logement frais l'été", "La climatisation, plutôt qu'un logement qui chauffe (DPE E, sans climatisation)", { old: ['summer_cool'] }),
  R('p_outdoor', 'Logement', 'outdoor', 'Un extérieur', "Une terrasse d'environ 10 m², plutôt qu'aucun extérieur", { old: ['outdoor'], must: { text: 'Exclure les annonces sans extérieur', ...setCut('outdoor', {}) } }),
  R('p_bedroom', 'Logement', 'layout_bedroom', 'Une chambre principale confortable', "Un lit double et un placard, plutôt qu'une chambre vraiment trop petite. Presque toujours le cas : ce point pèse peu", { old: ['layout_bedroom'] }),
  R('layout_office', 'Logement', 'layout_office', 'Une vraie pièce bureau', "Une 2e pièce fermée où travailler toute la journée, plutôt qu'un coin du salon", { old: ['layout_office'], must: { text: 'Exclure les annonces sans pièce pour un bureau', ...setCut('office', {}) } }),
  R('layout_living', 'Logement', 'layout_living', 'Un grand séjour', "Une pièce de vie spacieuse (cuisine ouverte comprise), plutôt qu'un petit séjour", { old: ['layout_living'] }),
  R('layout_wc', 'Logement', 'layout_wc', 'Des WC séparés', 'Dans leur propre pièce, plutôt que dans la salle de bain', { old: ['layout_wc'], must: { text: 'Exclure les annonces dont les WC sont dans la salle de bain', ...setCut('wc', {}) } }),
  R('aes_parquet', 'Logement', 'aes_parquet', 'Du parquet ou du stratifié', 'Plutôt que du carrelage ou du lino', { old: ['aesthetic'] }),
  R('aes_recent', 'Logement', 'aes_recent', 'Un logement récent ou rénové', "Plutôt qu'un logement des années 1980 jamais refait", { old: ['aesthetic'] }),
  R('aes_old', 'Logement', 'aes_old', "Pas un vieil immeuble dans son jus", "Un immeuble d'après 1975, plutôt qu'un immeuble plus ancien jamais rénové"),
  R('capped', 'Logement', 'capped', 'Un loyer plafonné', "Bailleur institutionnel, loyer encadré dans la durée, plutôt qu'un bail classique au même prix", { old: ['capped'] }),
  R('p_supermarket', 'Quartier', 'c_supermarket', 'Un supermarché à pied', (c, t) => `${unit('supermarket', t.supermarket)} à pied (un vrai supermarché)`, { old: ['supermarket_5_15'], must: { text: "Exclure les annonces à plus de 15 min à pied d'un supermarché", ...setCut('supermarket', { max: 15 }) } }),
  R('c_pharmacy', 'Quartier', 'c_pharmacy', 'Une pharmacie à pied', (c, t) => `${unit('pharmacy', t.pharmacy)} à pied`, { old: ['pharmacy_5_15'] }),
  R('p_safety', 'Quartier', 'safety_violence', 'Une commune plus sûre', "Deux fois moins de violences et de vols que la moyenne de la zone, plutôt qu'une commune dans la moyenne", { old: ['safety'] }),
];
export const GROUP_NAMES = ['Trajets', 'Logement', 'Quartier'];
export const ITEM_IDS = ITEMS.map(i => i.id);
const ITEM = Object.fromEntries(ITEMS.map(i => [i.id, i])), ROW = Object.fromEntries(ROWS.map(r => [r.id, r]));
export const itemOf = id => ITEM[id] || null;
export const rowOf = id => ROW[id] || null;
export const itemsOf = rowId => ITEMS.filter(i => i.row === rowId);
const linkRows = () => { for (const r of ROWS) { r.multi = itemsOf(r.id).length > 1; r.crit = ITEM[r.ref].crit; } };
linkRows();
const critItems = k => ITEMS.filter(i => i.crit === k);
// The weighted criteria the questions know: those of scoring.js, plus the household's other destinations.
const KEYS = CRITERIA.map(c => c[0]);
const critRows = k => ROWS.filter(r => r.crit === k);

// ---- the household's destinations and criteria ------------------------------------------
// The destinations of role `score` other than the seed's `drive` and `paris`: one curve, one item and one row each
// (`c_<id>`, group Trajets), rebuilt on each call (the page calls it when api/household is read). dests: the
// household's destinations ({id, label, mode, role}).
const SEED_DESTS = ['drive', 'paris'];
export function setDestinations(dests) {
  for (const arr of [ITEMS, ROWS]) for (let i = arr.length - 1; i >= 0; i--) if (arr[i].dynamic) { delete (arr === ITEMS ? ITEM : ROW)[arr[i].id]; arr.splice(i, 1); }
  for (const k of Object.keys(CURVES)) if (CURVES[k].dynamic) { delete CURVES[k]; delete AT[k]; delete MODERATE[k]; }
  for (let i = KEYS.length - 1; i >= 0; i--) if (!CRITERIA.some(c => c[0] === KEYS[i])) KEYS.splice(i, 1);
  FAMILIES[0][1].splice(0, FAMILIES[0][1].length, ...SEED_DESTS);
  let at = ITEMS.findIndex(i => i.id === 'paris_walk') + 1, rowAt = ROWS.findIndex(r => r.id === 'p_paris') + 1;
  for (const d of Array.isArray(dests) ? dests : []) {
    if (!d || typeof d.id !== 'string' || d.role !== 'score' || SEED_DESTS.includes(d.id) || CURVES[d.id]) continue;
    const id = d.id, mode = d.mode || 'drive', transit = mode === 'transit', dd = destDefaults(mode);
    const par = s => s[id] || dd;
    const how = transit ? 'en transports' : mode === 'bike' ? 'à vélo' : 'en voiture';
    CURVES[id] = { unit: 'min', dynamic: true, comfortQ: mode === 'drive' ? driveQ(id) : c => `Jusqu'à combien de minutes ${how} pour rejoindre ${placeOf(c, id)} c'est parfait ?`,
      botherQ: () => "À partir de combien de minutes c'est franchement trop loin ?",
      comfort: transit ? [15, 20, 25, 30, 35] : [5, 10, 15, 20, 25], bother: transit ? [40, 45, 50, 60, 75] : [25, 30, 35, 40, 45],
      def: s => (mode === 'drive' ? [par(s).plateau, 40] : [par(s).full, par(s).zero]), note: transit ? 'De la porte au quai : marche, attente et train compris.' : null };
    AT[id] = x => () => ({ dest: { [id]: transit ? { mode, door: { offpeak: { min: x }, peak: { min: x } }, complete: true } : { mode, mid: x, lo: x, hi: x, estimate: false } } });
    MODERATE[id] = [transit ? 30 : 15, transit ? 45 : 30, (v, c) => `${cap1(placeOf(c, id))} en ${v} min ${how}${forWho(c, id)}`];
    const it = I('c_' + id, 'c_' + id, id, 1, c => `Rejoindre vite ${placeOf(c, id)} ${how}${forWho(c, id)}`, (c, t) => unit(id, t || thresholds(id)), span(id).a, span(id).b, { curve: true, dynamic: true, how });
    const max = transit ? 45 : 30;
    const row = R('c_' + id, 'Trajets', 'c_' + id, mode === 'drive' ? driveRow(id) : c => `${cap1(placeOf(c, id))} ${how}`, (c, t) => unit(id, t[id] || thresholds(id)),
      { dynamic: true, must: { text: `Exclure les annonces à plus de ${max} min ${how}`, ...setCut(id, { max }) } });
    ITEMS.splice(at++, 0, it); ROWS.splice(rowAt++, 0, row); ITEM[it.id] = it; ROW[row.id] = row;
    KEYS.push(id); FAMILIES[0][1].push(id);
  }
  ITEM_IDS.splice(0, ITEM_IDS.length, ...ITEMS.map(i => i.id));
  linkRows();
}
// The household's custom criteria (docs/ARCHITECTURE-H.md §11.1.4): one row and one item `<id>` each, marked `dynamic`
// and `custom`, rebuilt on each call. list: the custom criteria of the registry (household.customCriteria());
// custom.questionDefs({criteria: list}) says which get questions: [{id, label, phrase, group, polarity, itemLabel?,
// vs?, answer, mustText}]. Row: label, description = phrase, group (`Prix` under `Logement`). Item: b = {custom:
// {[id]: 1}} and a = {custom: {[id]: 0}} for `good`, the other way round for `bad`; f = 1. "Indispensable" offers the
// cut, worded by polarity ("où c'est le cas" for `bad`) and answer (scale: "trop mal notées sur ce point").
// For lot B (the questions page): after api/household, call
//   setDestinations(...); setCustomCriteria(household.customCriteria());   // rows `x_…` (group, label, phrase)
//   const hidden = hiddenQuestions(household.criteria, household.destinations);  // Set of row / item ids not to ask
// The rest of the page reads custom.js (hh: the household of api/household) and customview.js:
//   custom.filterDefs(hh)  -> [{key, label, group, options: [[value, text]], test(l, value), sortValue(l)}]
//   custom.compareRows(hh) -> [{key, label, group, value(l) -> {text, note, evidence, unknown, missing}}]
//   custom.cutDefs(hh)     -> [{key, label, group, scale, min, enabled, available, reason, text}]
//   custom.cutText(id, hh) -> "Label : écarter les annonces où …" | null
//   customview.chips(l, score(l, s)) -> node | null;  customview.detail(l, score(l, s)) -> node | null
// setDestinations() drops every dynamic entry, these too: call setCustomCriteria() after it.
export function setCustomCriteria(list) {
  for (const arr of [ITEMS, ROWS]) for (let i = arr.length - 1; i >= 0; i--) if (arr[i].custom) { delete (arr === ITEMS ? ITEM : ROW)[arr[i].id]; arr.splice(i, 1); }
  for (const [, keys] of FAMILIES) for (let i = keys.length - 1; i >= 0; i--) if (keys[i].startsWith('x_')) keys.splice(i, 1);
  for (let i = KEYS.length - 1; i >= 0; i--) if (KEYS[i].startsWith('x_')) KEYS.splice(i, 1);
  for (let i = FEATURES.length - 1; i >= 0; i--) if (FEATURES[i].custom) { delete FEATURE[FEATURES[i].id]; FEATURES.splice(i, 1); }
  for (const q of custom.questionDefs({ criteria: Array.isArray(list) ? list : [] }) || []) {
    if (!q || typeof q.id !== 'string' || !q.id.startsWith('x_') || ITEM[q.id] || ROW[q.id]) continue;
    // a criterion of mode "like" is a line of the likes track, not a weighted row (docs/ARCHITECTURE-K.md §12.2.7)
    if (q.mode === 'like') { if (!FEATURE[q.id]) { const f = { id: q.id, label: String(q.label || q.id), must: null, dynamic: true, custom: true }; FEATURES.push(f); FEATURE[q.id] = f; } continue; }
    const id = q.id, good = q.polarity !== 'bad', label = String(q.label || id);
    const group = GROUP_NAMES.includes(q.group) ? q.group : 'Logement';
    const yes = { custom: { [id]: 1 } }, no = { custom: { [id]: 0 } };
    const it = I(id, id, id, 1, q.itemLabel || label, q.vs || 'pas le cas', good ? no : yes, good ? yes : no, { dynamic: true, custom: true });
    const row = R(id, group, id, label, String(q.phrase || ''), { dynamic: true, custom: true, must: { text: String(q.mustText || "Écarter les annonces où ce n'est pas le cas"), ...setCut(id, {}) } });
    ITEMS.push(it); ROWS.push(row); ITEM[id] = it; ROW[id] = row;
    KEYS.push(id); (FAMILIES.find(f => f[0] === group) || FAMILIES[1])[1].push(id);
  }
  ITEM_IDS.splice(0, ITEM_IDS.length, ...ITEMS.map(i => i.id));
  linkRows();
}
// Question ids (rows and items) to hide: those of the criteria off or unavailable (registry entries of api/household,
// field `questions`), and those of a seed destination the household does not score.
export function hiddenQuestions(criteria, dests = null) {
  const hide = new Set();
  for (const c of Array.isArray(criteria) ? criteria : []) if (c && (c.enabled === false || c.available === false)) for (const q of c.questions || []) hide.add(q);
  if (Array.isArray(dests)) {
    const scored = new Set(dests.filter(d => d && d.role === 'score').map(d => d.id));
    if (!scored.has('drive')) hide.add('c_drive');
    if (!scored.has('paris')) for (const q of ['p_paris', 'c_paris', 'paris_walk']) hide.add(q);
  }
  for (const it of ITEMS) if (hide.has(it.row)) hide.add(it.id);
  for (const r of ROWS) if (hide.has(r.ref) && itemsOf(r.id).every(i => hide.has(i.id))) hide.add(r.id);
  return hide;
}
export const visibleRows = (hidden = new Set()) => ROWS.filter(r => !hidden.has(r.id));
export const pairKey = (a, b) => { const [x, y] = ITEM_IDS.indexOf(a) <= ITEM_IDS.indexOf(b) ? [a, b] : [b, a]; return `pr_${x}__${y}`; };

// ---- likes and dislikes -----------------------------------------------------------
// Features that are no criterion of the score, on a track from -4 to +4. feature: the key of scoring.js (featuresOf).
// must: the hard filter proposed at "rédhibitoire".
export const BIPOLAR = ['Rédhibitoire', 'Ça me gêne beaucoup', 'Ça me gêne', 'Ça me gêne un peu', "Ça m'est égal", 'Un petit plus', "J'aime", "J'aime beaucoup", "J'adore"];
export const FEATURES = [
  { id: 'ground_floor', label: 'Un rez-de-chaussée sans jardin', must: { text: 'Exclure les rez-de-chaussée sans jardin', ...setCut('ground_floor', {}) } },
  { id: 'top_floor', label: 'Le dernier étage', must: { text: 'Exclure les derniers étages', ...setCut('top_floor', {}) } },
  { id: 'high_floor', label: 'Un étage élevé (4e ou plus)', must: { text: 'Exclure les étages élevés (4e ou plus)', ...setCut('high_floor', {}) } },
  { id: 'cellar', label: 'Une cave', must: null },
  { id: 'tiles', label: 'Du carrelage dans les pièces de vie', must: null },
];
export const likeText = x => (isNum(x) ? BIPOLAR[clampN(Math.round(x), -4, 4) + 4] : 'pas encore répondu');
// -4..+4 as a signed value on the importance scale: 1 = "un petit plus" (position 200) ... 4 = "très important" (500);
// under half a mark either way it is "égal".
export const likeValue = x => (isNum(x) && Math.abs(x) >= 0.5 ? Math.sign(x) * valueOf(100 + Math.abs(x) * 100) : 0);
export const likeStored = x => 16 + Math.round(clampN(x, -4, 4) * 4);

// ---- answers stored under a former id ---------------------------------------------
// The 4 m sofa (row and item layout_sofa, 22/11/2026) became "grand séjour" (layout_living): its importance, its
// comparisons and its answer on the former page are read as those of layout_living. Applied to the answers of a
// profile when they are loaded; an answer already given under the new id wins; idempotent (nothing left to rename).
// aliases (optional) receives {new key: former key} for every key renamed or shadowed, so that the page removes the
// former key from the server the first time it writes the new one (store.js, setAnswer).
export const RENAMED = { layout_sofa: 'layout_living' };
const RENAME_RE = new RegExp(`(^|_)(${Object.keys(RENAMED).join('|')})(?=$|__)`, 'g');
export function migrateAnswers(ans, aliases = null) {
  if (!ans || typeof ans !== 'object') return ans;
  const out = {};
  for (const [k, v] of Object.entries(ans)) {
    const nk = k.replace(RENAME_RE, (m, pre, id) => pre + RENAMED[id]);
    if (nk === k || !(nk in ans)) out[nk] = v;
    if (nk !== k && aliases) aliases[nk] = k;
  }
  return out;
}

// ---- what one profile said ------------------------------------------------------
// ans: {key: {value}} as stored. items: {id: {pos, value, src}} with src 'own' (rated itself), 'row' (follows its row),
// 'old' (taken over from the former page, to confirm). pairs: [{a, b, v}] answered; skipped: keys passed for now.
export function resolve(ans) {
  const val = k => (ans && ans[k] ? ans[k].value : undefined);
  const pos = k => { const v = val('iv_' + k); return Number.isInteger(v) && v >= 0 && v <= POS_MAX ? v : null; };
  const rows = {}, items = {}, pairs = [], skipped = [], curves = {};
  for (const r of ROWS) {
    const own = pos(r.id), olds = (r.old || []).map(k => oldPosition(val(k))).filter(v => v != null);
    if (own != null) rows[r.id] = { pos: own, src: 'own' };
    else if (olds.length) rows[r.id] = { pos: olds[0], src: 'old' };
  }
  for (const it of ITEMS) {
    const row = ROW[it.row], own = row.multi ? pos(it.id) : null, up = rows[row.id], oldOwn = row.multi && it.id !== row.ref ? oldPosition(val(it.id)) : null;
    if (own != null) items[it.id] = { pos: own, value: valueOf(own), src: 'own' };
    else if (oldOwn != null && !(up && up.src === 'own')) items[it.id] = { pos: oldOwn, value: valueOf(oldOwn), src: 'old', own: true };
    else if (up) { const v = valueOf(up.pos) * it.f / ITEM[row.ref].f; items[it.id] = { pos: it.id === row.ref || !row.multi ? up.pos : positionOf(v), value: v, src: row.multi ? (up.src === 'old' ? 'old' : 'row') : up.src }; }
  }
  for (let i = 0; i < ITEMS.length; i++) for (let j = i + 1; j < ITEMS.length; j++) {
    const key = pairKey(ITEMS[i].id, ITEMS[j].id), v = val(key);
    if (Number.isInteger(v) && v >= 1 && v <= 5) pairs.push({ a: ITEMS[i].id, b: ITEMS[j].id, v, key });
    else if (v === 0) skipped.push(key);
  }
  for (const k of Object.keys(CURVES)) {
    const c = val('tc_' + k), g = val('tg_' + k);
    if (isNum(c) && isNum(g) && c !== g && !(CURVES[k].half && g <= c)) { const ys = [1, 2, 3].map(n => val(`cp_${k}_${n}`)); curves[k] = { comfort: c, bother: CURVES[k].half ? 2 * g - c : g, ys: ys.every(y => Number.isInteger(y) && y >= 0 && y <= 100) ? ys.map(y => y / 100) : null }; }
    else if (val('sk_cv_' + k) === 1) skipped.push('sk_cv_' + k);
  }
  const likes = {};
  for (const ft of FEATURES) { const v = val('bp_' + ft.id); if (Number.isInteger(v) && v >= 0 && v <= 32) likes[ft.id] = (v - 16) / 4; }
  const must = [...ROWS.filter(r => rows[r.id] && rows[r.id].pos >= POS_MAX - 49).map(r => r.id), ...FEATURES.filter(ft => likes[ft.id] <= -3.75).map(ft => ft.id)];
  return { rows, items, pairs, skipped, curves, likes, must, any: Object.keys(items).length > 0 || Object.keys(curves).length > 0 || Object.keys(likes).length > 0 };
}
// State of a row of the overview: 'none' (no answer), 'old' (taken over from the former page, to confirm),
// 'skipped' (its curve question was passed), 'refine' (rated; its curve is still the default one), 'done'.
export function rowState(ans, rowId, res = resolve(ans)) {
  const r = res.rows[rowId], k = ROW[rowId].crit, cv = ITEM[ROW[rowId].ref].curve;
  if (!r) return itemsOf(rowId).some(i => res.items[i.id]) ? 'done' : 'none';
  if (r.src === 'old') return 'old';
  if (cv && r.pos >= 50 && !res.curves[k]) return res.skipped.includes('sk_cv_' + k) ? 'skipped' : 'refine';
  return 'done';
}

// ---- fitting the values of one profile ------------------------------------------
// Solve A x = b (A symmetric positive definite, small) by Gauss elimination.
function solve(A, b) {
  const n = b.length, M = A.map((r, i) => [...r, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c; for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = c + 1; r < n; r++) { const f = M[r][c] / M[c][c]; if (f) for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k]; }
  }
  const x = new Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) { let s = M[r][n]; for (let k = r + 1; k < n; k++) s -= M[r][k] * x[k]; x[r] = s / M[r][r]; }
  return x;
}
export const FIT_PRIOR = 0.3, CONTRA = 0.45;
export const LIKE_MAX = 30;                                 // a like or a dislike never moves a note by more than this
// Least squares on x_i = ln(value_i):  sum over comparisons (x_a - x_b - t)^2  +  FIT_PRIOR x sum (x_i - ln(importance_i))^2.
// Items rated "égal" stay at 0 and out of the fit. contradictions: the comparisons that cannot hold together whatever
// the importances (fitted almost without the importances, they still miss by more than CONTRA).
export function fit(res) {
  const ids = ITEM_IDS.filter(id => res.items[id] && res.items[id].value > 0), at = Object.fromEntries(ids.map((id, i) => [id, i]));
  const pairs = res.pairs.filter(p => p.a in at && p.b in at), values = Object.fromEntries(ITEM_IDS.filter(id => res.items[id]).map(id => [id, res.items[id].value]));
  if (!pairs.length) return { values, contradictions: [], pairs: 0 };
  const run = lambda => {
    const n = ids.length, A = Array.from({ length: n }, () => new Array(n).fill(0)), b = new Array(n).fill(0);
    ids.forEach((id, i) => { A[i][i] += lambda; b[i] += lambda * Math.log(res.items[id].value); });
    for (const p of pairs) { const i = at[p.a], j = at[p.b], t = PAIR_T[p.v]; A[i][i]++; A[j][j]++; A[i][j]--; A[j][i]--; b[i] += t; b[j] -= t; }
    return solve(A, b);
  };
  const x = run(FIT_PRIOR), free = run(1e-3);
  ids.forEach((id, i) => { values[id] = Math.exp(x[i]); });
  return { values, pairs: pairs.length, contradictions: pairs.filter(p => Math.abs(free[at[p.a]] - free[at[p.b]] - PAIR_T[p.v]) > CONTRA).map(p => p.key) };
}
// Does a profile tell the items of a criterion apart (so that its answers reshape the note, not only the weight)?
const tellsApart = (res, k) => critRows(k).length > 1 || critItems(k).some(i => res.items[i.id] && (res.items[i.id].src === 'own' || res.items[i.id].own) && ROW[i.row].multi)
  || res.pairs.some(p => ITEM[p.a].crit === k && ITEM[p.b].crit === k);

// What ONE profile's answers (ans: {key: {value}}) amount to: the fitted value of each item on the profile's own scale
// (divided by their sum: only their proportions count), its likes on the same scale, the criteria whose note its
// answers reshape, the curves it drew. Never another profile's answers: each profile has its own formula.
export function valuesOf(ans) {
  const res = resolve(ans), f = fit(res), sum = Object.values(f.values).reduce((a, v) => a + v, 0), norm = sum > 0 ? sum : 1;
  const values = Object.fromEntries(ITEM_IDS.filter(id => id in f.values).map(id => [id, f.values[id] / norm]));
  const likes = Object.fromEntries(FEATURES.filter(ft => ft.id in res.likes).map(ft => [ft.id, likeValue(res.likes[ft.id]) / norm]));
  const shaped = KEYS.filter(k => k !== 'cost' && tellsApart(res, k));
  const curves = {};
  for (const k of Object.keys(CURVES)) { const c = res.curves[k]; if (c && Math.round(c.comfort) !== Math.round(c.bother)) curves[k] = { comfort: Math.round(c.comfort), bother: Math.round(c.bother), ys: c.ys || null }; }
  return { values, res, norm, shaped, curves, likes, any: res.any, contradictions: f.contradictions };
}

// Notes of the two situations of an item with the given settings: {a, b, delta}.
export function situation(q, settings = DEFAULTS) {
  const at = patch => (subScores({ ...BASE, ...(typeof patch === 'function' ? patch(settings) : patch) }, settings)[q.crit] || { sub: 0 }).sub;
  const a = at(q.a), b = at(q.b);
  return { a, b, delta: b - a };
}
// Share of the cost note that one euro a month is worth.
export const euroSlope = settings => { const t = thresholds('cost', settings), sp = t.bother - t.comfort; return sp > 0 ? 1 / sp : 0; };
// Read-out only: with these settings, what the item is worth in euros a month (its weight x the difference of note it
// makes, against what one euro does to the cost). null when the cost has no weight.
export function euroEquivalent(itemId, settings = DEFAULTS) {
  const it = ITEM[itemId], w = settings.weights, slope = euroSlope(settings);
  if (!(w.cost > 0) || !(slope > 0)) return null;
  return (Math.max(0, +w[it.crit] || 0) / w.cost) * Math.max(0, situation(it, settings).delta) / slope;
}

// Largest-remainder rounding to multiples of `step` that add up to exactly `total`.
export function roundToTotal(values, total = 100, step_ = 0.5) {
  const keys = Object.keys(values), sum = keys.reduce((a, k) => a + Math.max(0, values[k]), 0);
  if (!(sum > 0)) return Object.fromEntries(keys.map(k => [k, 0]));
  const units = Math.round(total / step_), exact = keys.map(k => Math.max(0, values[k]) / sum * units), res = exact.map(Math.floor);
  let left = units - res.reduce((a, b) => a + b, 0);
  const order = exact.map((v, i) => [v - Math.floor(v), i]).sort((x, y) => y[0] - x[0] || x[1] - y[1]);
  for (let i = 0; left > 0; i++, left--) res[order[i % order.length][1]]++;
  return Object.fromEntries(keys.map((k, i) => [k, res[i] * step_]));
}
const r4 = x => Math.round(x * 1e4) / 1e4;
const c01 = x => clampN(x, 0, 1);
// Shape of each criterion's note from the values of its items (all present). Each returns V, the value of one full
// note of the criterion, after writing the shape into `n` (the settings being built).
const SHAPES = {
  paris: (v, n) => { if (v.c_paris > 0) n.paris.bike_factor = r4(c01(1 - v.paris_walk / v.c_paris)); return v.c_paris / Math.max(MIN_DELTA, situation(ITEM.c_paris, n).delta); },
  supermarket: (v, n) => { if (v.c_supermarket > 0) n.supermarket.superette = r4(c01(v.supermarket_ette / v.c_supermarket)); return v.c_supermarket / Math.max(MIN_DELTA, situation(ITEM.c_supermarket, n).delta); },
  parking: (v, n) => { const top = v.parking > 0 ? v.parking : Math.max(v.parking_opt, v.parking_near); if (top > 0) { n.parking.optional = r4(c01(v.parking_opt / top)); n.parking.nearby = r4(c01(v.parking_near / top)); } return top; },
  outdoor: (v, n) => { const top = Math.max(v.outdoor_balcony, v.outdoor, v.outdoor_garden, v.outdoor_cats);
    if (top > 0) { n.outdoor.balcony = r4(v.outdoor_balcony / top); n.outdoor.terrace = r4(v.outdoor / top); n.outdoor.garden = r4(v.outdoor_garden / top); n.outdoor.cat_safe = r4(v.outdoor_cats / top); } return top; },
  // air conditioning is the full note; DPE E keeps its default note; the letters above E are stretched so that B sits
  // where its value puts it; last floor and through-flat are the same share of the way as their values.
  summer: (v, n) => { const d = DEFAULTS.summer.dpe, base = d.E, sp = 1 - base, top = Math.max(v.summer_cool, v.summer_dpe, v.summer_top, v.summer_through);
    if (top > 0) { const f = sp * c01(v.summer_dpe / top) / (d.B - base);
      for (const l of ['A', 'B', 'C', 'D']) n.summer.dpe[l] = r4(clampN(base + (d[l] - base) * f, base, 1));
      n.summer.top_floor = -r4(sp * c01(v.summer_top / top)); n.summer.through = r4(sp * c01(v.summer_through / top)); n.summer.max = r4(c01(Math.max(DEFAULTS.summer.max, n.summer.dpe.B + n.summer.through))); }
    return top / sp; },
  // the bedroom counts BEDROOM_FACTOR of its value (owner, 22/11/2026: it almost never fails, so it weighs little)
  layout: (v, n) => { const bed = v.layout_bedroom * BEDROOM_FACTOR, s = bed + v.layout_office + v.layout_living + v.layout_wc;
    if (s > 0) { n.layout.bedroom = r4(bed / s); n.layout.office = r4(v.layout_office / s); n.layout.living = r4(v.layout_living / s); n.layout.wc = r4(v.layout_wc / s);
      if (v.layout_bedroom > 0) n.layout.no_cupboard = r4(c01(1 - v.layout_cupboard / v.layout_bedroom)); } return s; },
  aesthetic: (v, n) => { const s = v.aes_parquet + v.aes_recent;
    if (s > 0) { n.aesthetic.parquet = r4(0.5 * v.aes_parquet / s); n.aesthetic.recent = r4(0.5 * v.aes_recent / s); n.aesthetic.old = -r4(Math.min(n.aesthetic.base, 0.5 * v.aes_old / s)); } return s / 0.5; },
  safety: (v, n) => { const s = v.safety_violence + v.safety_property; if (s > 0) n.safety.w_violence = r4(v.safety_violence / s);
    return s / Math.max(MIN_DELTA, situation({ crit: 'safety', a: avg({}), b: avg({ violence: { ratio: 0.5 }, property: { ratio: 0.5 } }) }, n).delta); },
};

// ---- from the values to the formula ---------------------------------------------
// c: what valuesOf() returns (or {values, shaped, curves}). manual: criteria whose weight was set by hand.
// Returns the new settings and what was done: answered (the criteria that share their weight), kept, single (true
// when fewer than two criteria could share: no weight moves), V (value of one full note, per answered criterion).
export function deriveWeights(c, settings = DEFAULTS, manual = []) {
  const next = clone(settings), values = c.values || {}, shaped = [], V = {}, used = {};
  // curves first: the difference of note an item makes depends on them
  for (const [k, cv] of Object.entries(c.curves || {})) { const pts = curvePoints(cv.comfort, cv.bother, cv.ys); if (pts && k in CURVES) { next[k] = { ...(next[k] || {}), curve: pts }; shaped.push(k); } }
  for (const k of KEYS) {
    if (k === 'cost') continue;
    const items = critItems(k), known = items.filter(i => isNum(values[i.id]));
    if (!known.length) continue;
    used[k] = known.map(i => i.id);
    if ((c.shaped || []).includes(k) && SHAPES[k]) {
      // items nobody rated follow the others, in the proportions of the default notes
      const scale = mean(known.map(i => values[i.id] / i.f)), v = Object.fromEntries(items.map(i => [i.id, isNum(values[i.id]) ? values[i.id] : scale * i.f]));
      V[k] = SHAPES[k](v, next); if (V[k] > 0 && !shaped.includes(k)) shaped.push(k);
    } else {
      const row = critRows(k)[0], ref = ITEM[row.ref], vr = isNum(values[ref.id]) ? values[ref.id] : mean(known.map(i => values[i.id] / i.f)) * ref.f, d = situation(ref, next).delta;
      if (d >= MIN_DELTA) V[k] = vr / d; else delete used[k];
    }
  }
  const answered = Object.keys(V).filter(k => !manual.includes(k)), cur = settings.weights, mass = answered.reduce((a, k) => a + Math.max(0, +cur[k] || 0), 0), tot = answered.reduce((a, k) => a + V[k], 0);
  const single = answered.length < 2;
  if (!single && mass > 0 && tot > 0) {
    const share = Object.fromEntries(answered.map(k => [k, V[k]]));
    const w = Number.isInteger(Math.round(mass * 2 * 1e6) / 1e6) ? roundToTotal(share, mass) : Object.fromEntries(answered.map(k => [k, V[k] / tot * mass]));
    for (const k of answered) next.weights[k] = w[k];
  }
  // likes and dislikes, at the exchange rate of the criteria: points = value x (weights of A / values of A)
  const rate = mass > 0 && tot > 0 ? mass / tot : 0, likes = {};
  if (rate > 0) for (const ft of FEATURES) if (isNum((c.likes || {})[ft.id])) { likes[ft.id] = clampN(Math.round(c.likes[ft.id] * rate * 2) / 2, -LIKE_MAX, LIKE_MAX) + 0; next.likes[ft.id] = likes[ft.id]; }
  const kept = KEYS.filter(k => k !== 'cost' && !answered.includes(k));
  return { settings: next, weights: next.weights, answered, kept, single, V, used, shaped, mass, likes, rate };
}
// Weights this profile set by hand in its summary: criteria its answers no longer move ("skip" removes the mark).
// ans: the answers of ONE profile; the other profile's marks never count.
export function manualMarks(ans) {
  return KEYS.filter(k => { const a = ans && ans['mw_' + k]; return !!a && Number.isInteger(a.value); });
}
// The formula of one profile, from its answers alone, starting from `settings` (its formula in force).
export function deriveOwn(ans, settings = DEFAULTS) { const c = valuesOf(ans); return { ...deriveWeights(c, settings, manualMarks(ans)), own: c }; }
// Same formula? (weights, curves, shapes, likes, cuts: everything that makes a score)
export const sameSettings = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// One-time step when the two profiles stop sharing a formula: `copy` is the profile's copy of the shared formula.
// A profile that answered questions gets its formula recomputed from ITS answers alone; one that did not keeps the
// copy as it is. {settings, changed}.
export function migrateFormula(copy, ans) {
  const d = deriveOwn(ans, copy);
  return d.own.any && !sameSettings(d.settings, copy) ? { settings: d.settings, changed: true } : { settings: copy, changed: false };
}

// ---- weights by hand -------------------------------------------------------------
const norm100 = w => { const t = KEYS.reduce((a, k) => a + Math.max(0, +w[k] || 0), 0) || 1; return Object.fromEntries(KEYS.map(k => [k, Math.max(0, +w[k] || 0) / t * 100])); };
// One weight set to `value` (out of 100); the others keep their proportions and share the rest.
export function setWeight(weights, key, value) {
  const w = norm100(weights), v = clampN(Math.round(value * 2) / 2, 0, 100), others = Object.fromEntries(KEYS.filter(k => k !== key).map(k => [k, w[k]]));
  const rest = Object.values(others).some(x => x > 0) ? roundToTotal(others, 100 - v) : roundToTotal(Object.fromEntries(Object.keys(others).map(k => [k, 1])), 100 - v);
  return { ...rest, [key]: v };
}
// The four families the weights add up into; "Coût" alone is the price against everything else.
export const FAMILIES = [['Trajets', ['drive', 'paris']], ['Logement', ['surface', 'layout', 'parking', 'summer', 'outdoor', 'aesthetic', 'capped']], ['Coût', ['cost']], ['Quartier', ['safety', 'supermarket', 'pharmacy']]];
export function familyShares(weights) { const w = norm100(weights); return Object.fromEntries(FAMILIES.map(([f, ks]) => [f, ks.reduce((a, k) => a + w[k], 0)])); }
// One family set to `value` points out of 100: its criteria keep their proportions inside it, the other families
// keep theirs and share the rest. The four always add up to 100.
export function shareFamilies(weights, family, value) {
  const w = norm100(weights), sh = familyShares(w), v = clampN(Math.round(value * 2) / 2, 0, 100), outSum = 100 - sh[family], res = {};
  for (const [f, ks] of FAMILIES) {
    const target = f === family ? v : outSum > 0 ? sh[f] / outSum * (100 - v) : (100 - v) / (FAMILIES.length - 1);
    for (const k of ks) res[k] = sh[f] > 0 ? w[k] / sh[f] * target : target / ks.length;
  }
  return roundToTotal(res, 100);
}

// ---- what to ask next --------------------------------------------------------------
// The questions of the "Préciser" screen for a profile, the most useful first: [{type: 'curve', crit, key} |
// {type: 'pair', a, b, key}]. usefulness = how much the things matter (value, times `spread[criterion]`: how much the
// listings in play differ on it) x how unsure their order is (1 for two things rated the same, halved per mark of
// distance; a curve never drawn counts 1). Never a pair already answered; passed questions only with `skipped`.
// Never the same type three times in a row; an item at most twice per batch.
// hidden: question ids not to ask (hiddenQuestions()).
export function nextQuestions(ans, { n = 8, spread = {}, skipped = false, row = null, hidden = null } = {}) {
  const res = resolve(ans), f0 = fit(res).values, top = Math.max(1e-9, ...Object.values(f0));
  const f = hidden && hidden.size ? Object.fromEntries(Object.entries(f0).filter(([id]) => !hidden.has(id))) : f0;
  const imp = id => (f[id] || 0) / top * (spread[ITEM[id].crit] ?? 1), done = new Set(res.pairs.map(p => p.key)), passed = new Set(res.skipped);
  const cand = [];
  for (const k of Object.keys(CURVES)) {
    const it = ITEMS.find(i => i.crit === k && i.curve), key = 'sk_cv_' + k;
    if (!it) { if (!res.curves[k] && passed.has(key) === skipped && !row && res.any) cand.push({ type: 'curve', crit: k, key, ids: [], score: 0.2 }); continue; }      // the cost: worth asking once, after what matters most
    if (res.curves[k] || !(f[it.id] > 0) || passed.has(key) !== skipped || (row && it.row !== row)) continue;
    cand.push({ type: 'curve', crit: k, key, ids: [it.id], score: imp(it.id) * 1.5 });
  }
  const ids = ITEM_IDS.filter(id => f[id] > 0);
  for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++) {
    const a = ids[i], b = ids[j], key = pairKey(a, b);
    if (done.has(key) || passed.has(key) !== skipped || (row && ITEM[a].row !== row && ITEM[b].row !== row)) continue;
    const close = 2 ** -Math.abs(Math.log2(f[a] / f[b])), same = ITEM[a].crit === ITEM[b].crit;
    cand.push({ type: 'pair', a, b, key, ids: [a, b], score: Math.sqrt(imp(a) * imp(b)) * close * (same ? 1.5 : 1) });
  }
  cand.sort((x, y) => y.score - x.score || (x.key < y.key ? -1 : 1));
  const picked = [], uses = {};
  while (picked.length < n) {
    const last = picked.slice(-2), block = last.length === 2 && last[0].type === last[1].type ? last[0].type : null;
    const free = q => !picked.includes(q) && q.ids.every(id => (uses[id] || 0) < 2);
    const q = cand.find(x => free(x) && x.type !== block) || cand.find(free);
    if (!q) break;
    picked.push(q); for (const id of q.ids) uses[id] = (uses[id] || 0) + 1;
  }
  return picked.map(({ ids: _i, ...q }) => q);
}
// "Précision de la formule" in percent: half for the rows rated, a quarter for the curves drawn (of the continuous
// criteria that count), a quarter for the comparisons (12 make it full).
export function precision(ans) {
  const res = resolve(ans), rated = ROWS.filter(r => res.rows[r.id] && res.rows[r.id].src === 'own').length;
  const cs = Object.keys(CURVES).filter(k => { const it = ITEMS.find(i => i.crit === k && i.curve); return it ? res.items[it.id] && res.items[it.id].value > 0 : true; });
  return Math.round(100 * (0.5 * rated / ROWS.length + 0.25 * (cs.length ? cs.filter(k => res.curves[k]).length / cs.length : 0) + 0.25 * Math.min(1, res.pairs.length / 12)));
}

// ---- 100 points inside a row --------------------------------------------------------
// Another view of the same numbers: the values of the items of a row as whole points adding up to 100.
export function pointsOf(values) { return roundToTotal(values, 100, 1); }
// One item set to `v` points; the others keep their proportions and share the rest (equal shares when they were all 0).
export function setPoint(points, id, v) {
  const x = clampN(Math.round(v), 0, 100), others = Object.fromEntries(Object.keys(points).filter(k => k !== id).map(k => [k, points[k]]));
  const rest = Object.values(others).some(p => p > 0) ? roundToTotal(others, 100 - x, 1) : roundToTotal(Object.fromEntries(Object.keys(others).map(k => [k, 1])), 100 - x, 1);
  return { ...rest, [id]: x };
}
// Points back to positions on the scale, the row keeping the total value it had: {item id: position}.
export function positionsOfPoints(points, total) { return Object.fromEntries(Object.entries(points).map(([id, p]) => [id, positionOf(total * p / 100)])); }

// ---- price scenarios: either/or choices that suggest the weight of the cost --------------
// "A: the better flat, `gap` euros dearer. B: the other." choices: 'A' (worth at least the gap), 'B' (at most), 'E'
// (the same to me: worth the gap, ends there). The gap starts at what the item is worth with the weights in force,
// never above START_MAX; after 'A' with no ceiling met it doubles (never past the middle of what is left up to GAP_MAX),
// else it goes to the middle of the interval. Three choices, five on demand. Someone who takes A every time is worth
// "at least" the last gap (atLeast): the scenarios never offer more than GAP_MAX euros of difference.
// Both prices always stay in a realistic band: PRICE_MIN .. the rent cut less PRICE_MARGIN (scenarioPrices()).
export const GAP_MAX = 300, GAP_STEP = 5, CHOICES = 3, CHOICES_MAX = 5, START_MIN = 20, START_MAX = 200, PRICE_MIN = 1100, PRICE_MARGIN = 50;
const round5 = x => Math.round(x / GAP_STEP - 1e-9) * GAP_STEP;
export const startGap = e => clampN(round5(isNum(e) ? e : 0), START_MIN, START_MAX);
export function bisect(start, choices = [], max = CHOICES) {
  let lo = 0, hi = GAP_MAX, loSet = false, hiSet = false, gap = startGap(start), done = false, equal = false, n = 0;
  const next = () => (loSet && hiSet ? round5((lo + hi) / 2) : loSet ? Math.min(2 * lo, round5((lo + hi) / 2)) : round5(hi / 2));
  for (const ch of choices) {
    if (done || !['A', 'B', 'E'].includes(ch) || n >= CHOICES_MAX) break;
    n++;
    if (ch === 'E') { lo = hi = gap; loSet = hiSet = true; equal = done = true; break; }
    if (ch === 'A') { lo = gap; loSet = true; } else { hi = gap; hiSet = true; }
    gap = next();
    if (gap <= lo || gap >= hi) done = true;
  }
  const room = !done && n < CHOICES_MAX, stop = done || n >= Math.max(max, Math.min(CHOICES_MAX, n > CHOICES ? n : 0));
  const atLeast = n > 0 && !equal && !hiSet;                    // A every time: no upper bound was found
  return { lo, hi, loSet, hiSet, equal, n, atLeast, done: stop, more: room && stop, gap: done ? null : gap, euros: n === 0 ? gap : equal || atLeast ? lo : (loSet && hiSet) || gap <= lo || gap >= hi ? (lo + hi) / 2 : gap };
}
const DIGIT = { A: 1, B: 2, E: 3 }, LETTER = [null, 'A', 'B', 'E'];
export const encodeChoices = choices => choices.slice(0, CHOICES_MAX).reduce((a, ch) => a * 4 + DIGIT[ch], 0);
export function decodeChoices(v) {
  const out_ = [];
  if (!Number.isInteger(v) || v <= 0) return out_;
  for (let code = v; code > 0; code = Math.floor(code / 4)) { if (!LETTER[code % 4]) return []; out_.unshift(LETTER[code % 4]); }
  return out_.length <= CHOICES_MAX ? out_ : [];
}
// The two situations of a scenario: moderate and concrete (15 against 30 minutes, not the two ends of the curve).
// {better, worse, delta}: the two texts and the difference of note between them with the given settings.
const MODERATE = { drive: [15, 30, (v, c) => `${v} min de voiture${toDest(c, 'drive')}${forWho(c, 'drive')}`], paris: [30, 45, (v, c) => `${cap1(placeOf(c, 'paris'))} en ${v} min`], surface: [80, 70, v => `${v} m² de surface utile`],
  supermarket: [5, 15, v => `Supermarché à ${v} min à pied`], pharmacy: [5, 15, v => `Pharmacie à ${v} min à pied`] };
export function scenarioOf(itemId, settings = DEFAULTS, c = null) {
  const it = ITEM[itemId], m = it.curve ? MODERATE[it.crit] : null;
  if (!m) { const vs = it.vs(c, null); return { better: it.label(c), worse: vs.charAt(0).toUpperCase() + vs.slice(1), delta: Math.max(0, situation(it, settings).delta) }; }
  const note = x => subScores({ ...BASE, ...AT[it.crit](x)(settings) }, settings)[it.crit].sub;
  return { better: m[2](m[0], c), worse: m[2](m[1], c), delta: Math.max(0, note(m[0]) - note(m[1])) };
}
// What the scenario's difference is worth in euros with the weights in force (the opening gap, before its cap).
export function scenarioEuros(itemId, settings = DEFAULTS) {
  const it = ITEM[itemId], w = settings.weights, slope = euroSlope(settings);
  return w.cost > 0 && slope > 0 ? (Math.max(0, +w[it.crit] || 0) / w.cost) * scenarioOf(itemId, settings).delta / slope : null;
}
// Prices of the two flats for a gap: centred on `base`, both inside PRICE_MIN .. rent cut - PRICE_MARGIN. {a, b}: a
// is the better flat (dearer by exactly `gap`).
export function scenarioPrices(base, gap, settings = DEFAULTS) {
  const top = (settings.cuts.rent && isNum(settings.cuts.rent.max) ? settings.cuts.rent.max : DEFAULTS.cuts.rent.max) - PRICE_MARGIN, g = clampN(gap, 0, GAP_MAX);
  const b = clampN(Math.round(((isNum(base) ? base : 1500) - g / 2) / 10) * 10, PRICE_MIN, Math.max(PRICE_MIN, top - g));
  return { a: b + g, b };
}
// The items of the scenarios: the example of each of the `n` criteria that weigh most in the formula in force.
// Lot H, buy: the price scenarios are worded in rent per month (the euro of the rent cost); a household that buys gets none.
const buying = settings => (settings && settings._kind === 'buy') || householdKind() === 'buy';
export function priceItems(settings = DEFAULTS, n = 4) {
  if (buying(settings)) return [];
  return ROWS.map(r => ({ id: r.ref, e: scenarioEuros(r.ref, settings) })).filter(x => x.e > 0)
    .sort((a, b) => b.e - a.e).filter((x, i, all) => all.findIndex(y => ITEM[y.id].crit === ITEM[x.id].crit) === i).slice(0, n).map(x => x.id);
}
// A round price for the cheaper flat of a scenario, near the median total cost of the listings in play, under the
// rent cut of the formula (`settings`, the defaults when none is given).
export function basePrice(totals, settings = DEFAULTS) {
  const xs = (totals || []).filter(isNum).sort((a, b) => a - b);
  if (!xs.length) return 1500;
  const med = xs.length % 2 ? xs[(xs.length - 1) / 2] : (xs[xs.length / 2 - 1] + xs[xs.length / 2]) / 2;
  const top = settings && settings.cuts && settings.cuts.rent && isNum(settings.cuts.rent.max) ? settings.cuts.rent.max : DEFAULTS.cuts.rent.max;
  return clampN(Math.round(med / 50) * 50, 1000, Math.max(1000, top));
}
// What the scenarios answered so far imply for the weight of the cost: for an item worth X euros to someone, the cost
// must weigh c with  c / (100 - c) = share of the item's criterion among the non-cost weights x its difference of
// note / (X x what one euro does to the cost note). The median over the scenarios this profile answered (ans: its
// answers alone). Returns {pct, n, each: [{item, euros, pct}]} or null. A suggestion only: nothing is applied here.
export function costSuggestion(ans, settings = DEFAULTS) {
  if (buying(settings)) return null;
  const w = settings.weights, rest = KEYS.filter(k => k !== 'cost').reduce((a, k) => a + Math.max(0, +w[k] || 0), 0), slope = euroSlope(settings), each = [];
  if (!(rest > 0) || !(slope > 0)) return null;
  for (const it of ITEMS) {
    const st = ans && ans['rs_' + it.id], ch = ans && ans['rc_' + it.id]; if (!st || !ch) continue;
    const choices = decodeChoices(ch.value); if (!choices.length || !isNum(st.value)) continue;
    const bi = bisect(st.value, choices, CHOICES_MAX), x = bi.euros, d = scenarioOf(it.id, settings).delta, share = Math.max(0, +w[it.crit] || 0) / rest;
    if (!(x > 0) || !(d > 0) || !(share > 0)) continue;
    const r = share * d / (slope * x);
    each.push({ item: it.id, euros: x, atLeast: bi.atLeast, pct: 100 * r / (1 + r) });
  }
  if (!each.length) return null;
  const xs = each.map(e => e.pct).sort((a, b) => a - b), med = xs.length % 2 ? xs[(xs.length - 1) / 2] : (xs[xs.length / 2 - 1] + xs[xs.length / 2]) / 2;
  // worth "at least X" means the cost weighs "at most" what X gives: said when it bears on the median
  return { pct: clampN(Math.round(med * 2) / 2, 1, 90), n: each.length, each, atMost: each.some(e => e.atLeast && e.pct >= med - 1e-9) };
}

// ---- in your own words, and reactions to real listings ---------------------------------
// Open prompts; the text is stored by the dashboard and read later by a job (app: `python -m appart answer-notes`)
// that only SUGGESTS: adjustments [{item, direction: more | less | like | dislike, strength 1..3, quote}], filters.
export const PROMPTS = ["Décris l'appartement idéal en deux phrases", "Qu'est-ce qui t'a fait fuir dans un appart visité ?", "Qu'est-ce qu'on a oublié de te demander ?", 'Autre chose à dire ?'];
// What the job may refer to: ids and labels of the items and of the features, nothing else.
export const catalog = c => [...ITEMS.map(i => ({ id: i.id, label: i.curve ? `${i.label(c)} (${i.vs(c, thresholds(i.crit))})` : `${i.label(c)} (plutôt que ${i.vs(c, null)})` })), ...FEATURES.map(f => ({ id: f.id, label: f.label }))];
const FEATURE = Object.fromEntries(FEATURES.map(f => [f.id, f]));      // setCustomCriteria keeps it in step
// The answer to store for a step on a target: {item} or {row} (importance, `steps` quarters of a mark up or down) or
// {feature} (`steps` marks toward "j'adore" or "rédhibitoire"). From what the profile said so far (res = resolve()).
export function nudgeWrite(res, target, steps) {
  if (target.feature) return { key: 'bp_' + target.feature, value: likeStored(clampN((res.likes[target.feature] ?? 0) + steps, -4, 4)) };
  const it = target.item ? ITEM[target.item] : null, row = ROW[target.row || it.row];
  // an item that is its row's example, not rated alone, moves with its row
  const own = it && row.multi && !(it.id === row.ref && !(res.items[it.id] && res.items[it.id].src === 'own'));
  const cur = own ? (res.items[it.id] ? res.items[it.id].pos : 300) : (res.rows[row.id] ? res.rows[row.id].pos : 300);
  return { key: 'iv_' + (own ? it.id : row.id), value: clampN(Math.round(cur + steps * NUDGE), 0, POS_MAX) };
}
// A suggestion of the job as a step: "more" / "like" up, "less" / "dislike" down, `strength` steps; on a feature a
// like or a dislike of that many marks. A filter = the top of the scale (the page then proposes the hard filter).
export function suggestionWrite(res, s, filter = false) {
  const up = s.direction === 'more' || s.direction === 'like', n = clampN(s.strength || 1, 1, 3);
  if (FEATURE[s.item]) return filter ? { key: 'bp_' + s.item, value: likeStored(-4) } : nudgeWrite(res, { feature: s.item }, up ? n : -n);
  if (!ITEM[s.item]) return null;
  if (filter) { const w = nudgeWrite(res, { item: s.item }, 0); return { key: w.key, value: POS_MAX }; }
  return nudgeWrite(res, { item: s.item }, up ? n : -n);
}
export function suggestionText(s, c) {
  const label = FEATURE[s.item] ? FEATURE[s.item].label : ITEM[s.item] ? ITEM[s.item].label(c) : s.item, much = ['', 'un peu', 'nettement', 'beaucoup'][clampN(s.strength || 1, 1, 3)];
  return `${label} : ${{ more: `compte ${much} plus`, less: `compte ${much} moins`, like: `te plaît ${much}`, dislike: `te gêne ${much}` }[s.direction] || ''}`;
}
// Chips of a real listing: what it has, in a few words, each pointing at an item, a row or a feature. good: whether
// it is the pleasant side of the thing (a parking space) or the other (no parking). l: a listing of the dashboard,
// r: its score() result.
// c: the context of the texts (destinations' labels).
export function chipsOf(l, r, c = null) {
  const out = [], add = (id, text, target, good) => out.push({ id, text, target, good });
  const sub = k => (r.subs[k] ? r.subs[k].sub : 0);
  if (r.subs.drive && l.drive && isNum(l.drive.mid)) add('drive', `${Math.round(l.drive.mid)} min de voiture${toDest(c, 'drive')}`, { row: 'c_drive' }, sub('drive') >= 0.5);
  if (r.subs.paris && r.subs.paris.best && isNum(r.subs.paris.best.minutes)) add('paris', `${cap1(placeOf(c, 'paris'))} en ${Math.round(r.subs.paris.best.minutes)} min`, { row: 'p_paris' }, sub('paris') >= 0.5);
  for (const it of ITEMS.filter(i => i.dynamic)) {
    const x = r.subs[it.crit], v = l.dest && l.dest[it.crit];
    const min = x && !x.unknown ? (x.best && isNum(x.best.minutes) ? x.best.minutes : v && isNum(v.mid) ? v.mid : null) : null;
    if (min != null) add(it.crit, `${cap1(placeOf(c, it.crit))} en ${Math.round(min)} min ${it.how}`, { row: it.row }, x.sub >= 0.5);
  }
  const sf = surfaceOf(l); if (sf.used != null) add('surface', `${Math.round(sf.used)} m²${sf.eff != null ? ' utiles' : ''}`, { row: 'c_surface' }, sub('surface') >= 0.5);
  if (l.parking === 'yes') add('parking', 'parking inclus', { row: 'p_parking' }, true); else if (l.parking === 'no') add('parking', 'pas de parking', { row: 'p_parking' }, false);
  const od = outdoorOf(l);
  if (od.known && od.kind) add('outdoor', od.catSafe ? `${od.kind} clos, sûr pour un animal` : od.kind, { item: od.catSafe ? 'outdoor_cats' : { balcon: 'outdoor_balcony', terrasse: 'outdoor', jardin: 'outdoor_garden' }[od.kind] }, true);
  else if (od.known) add('outdoor', 'aucun extérieur', { row: 'p_outdoor' }, false);
  if (l.summer && l.summer.ac === true) add('summer', 'climatisation', { item: 'summer_cool' }, true);
  else if (l.dpe && 'ABCDEFG'.includes(l.dpe)) add('summer', `DPE ${l.dpe}`, { item: 'summer_dpe' }, 'ABC'.includes(l.dpe));
  const lay = Object.fromEntries(layoutChecks(l, DEFAULTS).map(x => [x.key, x.state]));
  if (lay.office != null) add('office', lay.office ? 'une pièce pour un bureau' : 'pas de pièce pour un bureau', { row: 'layout_office' }, lay.office);
  const lv = layoutChecks(l, DEFAULTS).find(x => x.key === 'living');
  if (lv.m2 != null) add('living', lv.note, { row: 'layout_living' }, lv.value >= 0.5);
  if (lay.wc != null) add('wc', lay.wc ? 'WC séparés' : 'WC dans la salle de bain', { row: 'layout_wc' }, lay.wc);
  const a = l.aesthetic || {};
  if (a.parquet === 'yes') add('parquet', 'parquet ou stratifié', { row: 'aes_parquet' }, true); else if (a.parquet === 'no') add('parquet', 'ni parquet ni stratifié', { row: 'aes_parquet' }, false);
  if (a.renovated_or_recent === 'yes') add('recent', 'récent ou rénové', { row: 'aes_recent' }, true);
  const ft = featuresOf(l);
  if (ft.ground_floor) add('ground_floor', 'rez-de-chaussée', { feature: 'ground_floor' }, false);
  if (ft.top_floor) add('top_floor', 'dernier étage', { feature: 'top_floor' }, false);
  if (ft.high_floor) add('high_floor', `${l.floor}e étage`, { feature: 'high_floor' }, false);
  if (ft.cellar) add('cellar', 'cave', { feature: 'cellar' }, true);
  if (ft.tiles) add('tiles', 'carrelage dans les pièces de vie', { feature: 'tiles' }, false);
  const sm = l.area && l.area.supermarket; if (sm && isNum(sm.walk_min)) add('supermarket', `supermarché à ${Math.round(sm.walk_min)} min à pied`, { row: 'p_supermarket' }, sub('supermarket') >= 0.5);
  if (l.capped && l.capped.kind === 'intermediate') add('capped', 'loyer plafonné', { row: 'capped' }, true);
  return out;
}
// ---- how tempting a real listing is, and what that says about the formula -------------
// The person first says how much the listing tempts them, on one continuous track (APPEAL: 5 marks, 0..1), without
// seeing its score. Then, optionally, taps only the chips that counted: neutral -> 'pro' -> 'con' -> neutral.
export const APPEAL = ['Pas du tout', 'Bof', 'Pourquoi pas', 'Ça me plaît', 'Je veux la visiter'];
export const appealText = v => (isNum(v) ? APPEAL[clampN(Math.round(v * 4), 0, 4)] : 'pas encore répondu');
export const chipCycle = state => (state === 'pro' ? 'con' : state === 'con' ? null : 'pro');
// A stored note as a reaction: {key, profile, appeal, pros, cons, score, at}; null when it is not one (a listing only
// passed, a free text).
export function reactionOf(note) {
  const d = note && note.data;
  if (!note || !String(note.prompt || '').startsWith('listing:') || !d || !isNum(d.appeal) || !isNum(d.score)) return null;
  return { key: note.prompt.slice(8), profile: note.profile, appeal: clampN(d.appeal, 0, 1), pros: Array.isArray(d.pros) ? d.pros : [], cons: Array.isArray(d.cons) ? d.cons : [], score: d.score, at: note.created_at || null };
}
// How far the person is from the formula on one listing: appeal - score / 100 (both on 0..1).
export const residual = r => r.appeal - r.score / 100;
export const RESIDUAL_MIN = 0.15, STEPS_PER_REACTION = 4, STEPS_PER_TARGET = 4, STEPS_PER_SESSION = 12;
// What one reaction suggests, in quarter-marks of the scale: [{target, steps}]. Only when the residual is large AND
// chips were tapped on the side that explains it: more tempted than the formula -> the tapped pros, less -> the
// tapped cons. A pro on the pleasant side of a thing, or a con on its other side, says the thing matters MORE (the
// formula under-weighs it); the two other cases say it matters less. On a like/dislike feature: toward "j'aime"
// for a pro, toward "ça me gêne" for a con. Strength: one quarter-mark per tenth of residual, at most
// STEPS_PER_REACTION, shared between the tapped chips in the order tapped. No tap, no adjustment.
export function reactionNudges(r, chips) {
  const res = residual(r), ids = res > 0 ? r.pros : r.cons, by = Object.fromEntries((chips || []).map(c => [c.id, c]));
  const tapped = ids.map(id => by[id]).filter(Boolean);
  if (Math.abs(res) < RESIDUAL_MIN || !tapped.length) return [];
  const budget = Math.min(STEPS_PER_REACTION, Math.max(1, Math.round(Math.abs(res) * 10 - 1e-6))), out = [];       // a half goes down, the same way for both signs
  tapped.slice(0, budget).forEach((c, i) => {
    const n = Math.floor(budget / Math.min(tapped.length, budget)) + (i < budget % Math.min(tapped.length, budget) ? 1 : 0), pro = res > 0;
    out.push({ target: c.target, chip: c.id, steps: c.target.feature ? (pro ? n : -n) : (pro === c.good ? n : -n) });
  });
  return out;
}
const targetKey = t => (t.feature ? 'f:' + t.feature : t.item ? 'i:' + t.item : 'r:' + t.row);
// The reactions of a session together: [{reaction, chips}] -> [{target, steps}], opposite steps cancelling out, at most
// STEPS_PER_TARGET either way per line and STEPS_PER_SESSION in all (the largest first).
export function sessionNudges(list) {
  const sum = new Map();
  for (const x of list || []) for (const n of reactionNudges(x.reaction, x.chips)) { const k = targetKey(n.target), e = sum.get(k) || { target: n.target, steps: 0 }; e.steps += n.steps; sum.set(k, e); }
  let left = STEPS_PER_SESSION; const out = [];
  for (const e of [...sum.values()].sort((a, b) => Math.abs(b.steps) - Math.abs(a.steps))) {
    const st = Math.sign(e.steps) * Math.min(Math.abs(e.steps), STEPS_PER_TARGET, left);
    if (st) { out.push({ target: e.target, steps: st }); left -= Math.abs(st); }
  }
  return out;
}
// The answer to store for a nudge of `q` quarter-marks (importance: quarters of a mark; like/dislike: quarters too).
export const quarterWrite = (res, target, q) => nudgeWrite(res, target, target.feature ? q * 0.25 : q);
export function targetLabel(target, c) { return target.feature ? FEATURE[target.feature].label : target.item ? ITEM[target.item].label(c) : ROW[target.row].label(c); }
// What a status or a favourite already says about a listing, when there is no reaction: an implied appeal, or null.
export function implicitAppeal(status, fav) {
  if (status === 'ecarte') return 0.1;
  if (['visite_prevue', 'visite', 'candidate'].includes(status)) return 0.95;
  if (['a_contacter', 'contacte'].includes(status)) return 0.8;
  return fav ? 0.85 : null;
}
// Does the formula rank the listings as the person does? points: [{key, appeal, score}] (score: the note of the listing
// with the formula in force). pct: share of the pairs of listings that both order the same way (a tie on either side
// counts half; pairs tied on both sides are left out); null under 3 listings or without a comparable pair.
// surprises: the listings where the two are furthest apart, [{key, appeal, score, gap}] (gap = appeal - score / 100).
export function agreement(points, max = 3) {
  const ps = (points || []).filter(p => isNum(p.appeal) && isNum(p.score));
  let same = 0, pairs = 0;
  for (let i = 0; i < ps.length; i++) for (let j = i + 1; j < ps.length; j++) {
    const a = Math.sign(ps[i].appeal - ps[j].appeal), b = Math.sign(ps[i].score - ps[j].score);
    if (!a && !b) continue;
    pairs++; same += a === b ? 1 : !a || !b ? 0.5 : 0;
  }
  const surprises = ps.map(p => ({ ...p, gap: p.appeal - p.score / 100 })).filter(p => Math.abs(p.gap) >= RESIDUAL_MIN).sort((x, y) => Math.abs(y.gap) - Math.abs(x.gap) || (x.key < y.key ? -1 : 1)).slice(0, max);
  return { n: ps.length, pairs, pct: ps.length >= 3 && pairs ? Math.round(same / pairs * 100) : null, surprises };
}
// Which listings to show, a mix: the best ranked, a middling one with both strong pros and cons, the one the two
// profiles' formulas disagree most about, one already starred or set aside (to calibrate), then the best again.
// cands: [{key, score, pros, cons, diff (between the two profiles' own notes, or 0), flag ('fav' | 'out' | null)}].
// Never one already seen (a group of duplicates is one listing: one key). Returns [{key, why}].
export function pickMix(cands, seen = [], n = 5) {
  const skip = new Set(seen), left = (cands || []).filter(c => !skip.has(c.key)), out = [];
  const take = (why, list, rank) => { const c = list.filter(x => !out.some(o => o.key === x.key)).sort((a, b) => rank(b) - rank(a) || (a.key < b.key ? -1 : 1))[0]; if (c && out.length < n) out.push({ key: c.key, why }); };
  const open = left.filter(c => c.flag !== 'out'), sorted = open.map(c => c.score).sort((a, b) => a - b), q = f => (sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(f * sorted.length))] : 0);
  take('top', open, c => c.score);
  take('mixed', open.filter(c => c.score >= q(0.4) && c.score <= q(0.8) && Math.min(c.pros, c.cons) >= 2), c => Math.min(c.pros, c.cons) * 10 + c.score / 100);
  take('split', open.filter(c => c.diff > 0), c => c.diff);
  take('known', left.filter(c => c.flag), c => (c.flag === 'out' ? 1000 : 0) + c.score);
  while (out.length < n && open.some(c => !out.some(o => o.key === c.key))) take('top', open, c => c.score);
  return out;
}

// ---- the frieze --------------------------------------------------------------------
// Lanes for chips on an axis: chips: [{id, x, w}] (x = where the chip points, w = its width, same unit as `width`).
// Each chip is centred on x when it fits, pushed inside the axis otherwise, and takes the first lane where it does
// not overlap another (gap between two chips). Returns {id: {lane, left}}.
export function lanes(chips, width, gap = 6) {
  const rows = [], res = {};
  for (const c of chips.slice().sort((a, b) => a.x - b.x || (a.id < b.id ? -1 : 1))) {
    const left = clampN(c.x - c.w / 2, 0, Math.max(0, width - c.w));
    let lane = rows.findIndex(end => end + gap <= left);
    if (lane < 0) { lane = rows.length; rows.push(0); }
    rows[lane] = left + c.w; res[c.id] = { lane, left };
  }
  return res;
}

// ---- hard filters --------------------------------------------------------------------
// Hard filters to propose to ONE profile: the rows it calls indispensable (ans: its answers) and that have a filter,
// against its own formula. [{q, active}]. Never applied here.
export function mustSuggestions(ans, settings = DEFAULTS) {
  const must = resolve(ans).must;
  return [...ROWS, ...FEATURES].filter(r => r.must && must.includes(r.id)).map(q => ({ q, active: q.must.active(settings) }));
}
export function applyMust(q, settings) { const s = clone(settings); q.must.apply(s); return s; }

// ---- plain words -------------------------------------------------------------------
const low = s => s.charAt(0).toLowerCase() + s.slice(1);
// What a profile's answers say, the most important first: [{level, text, rows: [ids]}] ("Très important pour toi :
// le trajet en voiture de Bruno, une vraie pièce bureau."), then {text} lines for what its comparisons and details
// add ("Un jardin privatif compte environ 2 fois plus qu'un balcon.").
export function sayings(res, c) {
  const lines = [];
  for (let l = LEVEL_MUST; l >= 0; l--) {
    const rows = ROWS.filter(r => res.rows[r.id] && levelOf(res.rows[r.id].pos) === l);
    if (rows.length) lines.push({ level: l, rows: rows.map(r => r.id), text: `${LEVELS[l]}${l ? ' pour toi' : ''} : ${rows.map(r => low(r.label(c))).join(', ')}.` });
  }
  for (const ft of FEATURES) if (ft.id in (res.likes || {})) lines.push({ feature: ft.id, text: `${ft.label} : ${low(likeText(res.likes[ft.id]))}.` });
  const f = fit(res).values;
  for (const r of ROWS.filter(x => x.multi)) {
    const its = itemsOf(r.id).filter(i => f[i.id] > 0 && !i.curve); if (its.length < 2) continue;
    const hi = its.reduce((a, b) => (f[b.id] > f[a.id] ? b : a)), lo = its.reduce((a, b) => (f[b.id] < f[a.id] ? b : a)), ratio = f[hi.id] / f[lo.id];
    const told = its.some(i => res.items[i.id].src === 'own' || res.items[i.id].own) || res.pairs.some(p => ITEM[p.a].row === r.id && ITEM[p.b].row === r.id);
    if (told && ratio >= 1.3) lines.push({ rows: [r.id], detail: true, text: `${hi.label(c)} compte environ ${ratio >= 1.75 ? `${Math.round(ratio)} fois` : 'une fois et demie'} plus ${/^[aeiouyhéèà]/i.test(lo.label(c)) ? "qu'" : 'que '}${low(lo.label(c))}.` });
  }
  return lines;
}

// rows: [{key, before, after}] (scores with the current and with the new formula). The new top `n` with each
// listing's former rank, and the listings that leave the top.
export function rankChanges(rows, n = 10) {
  const order = f => rows.slice().sort((a, b) => b[f] - a[f] || (a.key < b.key ? -1 : 1)).map(r => r.key);
  const was = new Map(order('before').map((k, i) => [k, i + 1])), now = order('after');
  const top = now.slice(0, n).map((key, i) => ({ key, rank: i + 1, was: was.get(key), delta: was.get(key) - (i + 1), entered: was.get(key) > n }));
  const inTop = new Set(now.slice(0, n));
  const out_ = [...was].filter(([k, r]) => r <= n && !inTop.has(k)).map(([key, r]) => ({ key, was: r, rank: now.indexOf(key) + 1 }));
  return { top, out: out_, moved: top.filter(t => t.delta !== 0).length };
}
