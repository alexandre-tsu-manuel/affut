import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { effective, defaultsFor, destDefaults, criteriaOf, groupsOf, isOff, DEFAULTS as NEUTRAL, CRITERIA, clone, mergeSettings, falling, rising, driveCurve, pick, capHint, hardCuts, subScores, score, rank, parisMinutes, GROUPS, bandWords, costOf, surfaceOf, outdoorOf, roomOnlyFlag, clamp, featuresOf, LIKES, COST_FULL, COST_ZERO, SURFACE_FULL, DEST_WEIGHT } from '../static/js/scoring.js';
import { kaplanMeier, survivalAt } from '../static/js/survival.js';
import { listings as corpus, formulas as corpusFormulas, household as corpusHousehold, IDF_HUBS, IDF_REGION } from './scoring_corpus.mjs';
import { setHousehold } from '../static/js/household.js';
import { regionHubs, doorHub } from '../static/js/journey.js';

// An installation whose region preset provides the idf hubs (scoring_corpus.mjs IDF_REGION): the notes of the station
// model below are those of such an installation. DEFAULTS here = the neutral defaults with the hubs of that region;
// the household loaded in the page (household.js) has the same region, for the door hub and the short hub names.
setHousehold({ region: IDF_REGION });
const DEFAULTS = Object.freeze(defaultsFor({ region: IDF_REGION }));
import * as await_km from '../static/js/survival.js';
import { gloss, checkGloss, GLOSSARY, setGlossary, BASE_GLOSSARY } from '../static/js/gloss.js';

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);
// a note of a snapshot (data/scoring-v*.json): equal to 1e-12, not to the last bit, since Math.pow may differ by one ulp
// from one engine to another (V8 of Node.js 24 against 22); a real change of a note moves it far more than that
const sameNote = (a, b, where) => (typeof a === 'number' && typeof b === 'number'
  ? assert.ok(Math.abs(a - b) <= 1e-12 * Math.max(1, Math.abs(b)), `${where}: ${a} != ${b}`) : assert.equal(a, b, where));
const sameNotes = (xs, ys, where) => { assert.equal(xs.length, ys.length, where); xs.forEach((x, i) => sameNote(x, ys[i], where)); };
const R = (mid, lo = mid, hi = mid) => ({ mid, lo, hi });
const opt = (min, station = 'Exemple-Gare', line = 'RER A') => (min == null ? null : { min: typeof min === 'number' ? R(min) : min, station, line, mode: 'rer', access: 8, wait: 5, ride: 20, transfer: null });
// the seed's transit destination, station model of the region's hubs: walk and bike options, off-peak and peak (peak 4 min faster)
const paris = (walk, bike, hub = 'Châtelet-les-Halles') => ({ complete: true, stations: [], hubs: { [hub]: {
  walk: { offpeak: opt(walk), peak: opt(walk == null ? null : typeof walk === 'number' ? walk - 4 : walk) }, bike: { offpeak: opt(bike), peak: opt(bike == null ? null : typeof bike === 'number' ? bike - 4 : bike) } } } });
function listing(over = {}) {
  return {
    key: 'k', rent: 1400, rent_basis: 'cc', rent_hc: 1250, surface: 80, rooms: 4, bedrooms: 2, furnished: false,
    parking: 'yes', cellar: true, dpe: 'C', year_built: null,
    paris: paris(24, 20),
    drive: { mid: 10, lo: 10, hi: 10, method: 'valhalla+road_class', estimate: true },
    summer: { ac: null, top_floor: null, through: null, shutters: null }, capped: { kind: null }, cap: null, ...over,
  };
}
const S = () => clone(DEFAULTS);
// A formula with a budget of its own (cost 1100 to 2200 €, surface 62 to 80 m², rent, surface and rooms cuts on): the
// numbers of the tests below, set explicitly instead of read from the neutral defaults.
const T = () => mergeSettings({ cost: { full: 1100, zero: 2200 }, surface: { zero: 62, full: 80 },
  cuts: { rent: { on: true, max: 2000 }, surface: { on: true, min: 65 }, rooms: { on: true, min: 3 } } }, DEFAULTS);
const T0 = T();
const AREA = { safety: { violence: { ratio: 0.3 }, property: { ratio: 0.4 } }, supermarket: { walk_min: 4, kind: 'supermarket' }, superette: null, pharmacy: { walk_min: 5 } };
const sub = (l, key, s = T0) => subScores(l, s)[key].sub;

test('defaults: neutral round numbers, the same weight for every line, the cuts of a budget off without one', () => {
  assert.deepEqual(DEFAULTS.weights, { drive: 10, paris: 10, cost: 10, surface: 10, parking: 10, outdoor: 10, capped: 10, safety: 10, supermarket: 10, pharmacy: 10 });
  assert.deepEqual(Object.keys(DEFAULTS.weights).sort(), CRITERIA.map(c => c[0]).sort());
  assert.deepEqual([DEFAULTS.cost.full, DEFAULTS.cost.zero, DEFAULTS.surface.zero, DEFAULTS.surface.full], [1000, 2000, 40, 80]);
  assert.deepEqual(DEFAULTS.cuts.rent, { on: false, max: 1500 }); assert.deepEqual(DEFAULTS.cuts.surface, { on: false, min: 40 }); assert.deepEqual(DEFAULTS.cuts.rooms, { on: false, min: 2 });
  assert.equal(DEFAULTS.cuts.drive.max, 45); assert.equal(DEFAULTS.cuts.drive.margin, 5); assert.equal(DEFAULTS.range, 'pessimistic'); assert.equal(DEFAULTS.version, 6);
  assert.deepEqual(CRITERIA.map(c => c[1]), ['Trajet en voiture', 'Transports en commun', 'Coût total', 'Surface', 'Parking', 'Extérieur', 'Loyer plafonné', 'Sécurité', 'Supermarché', 'Pharmacie']);
  assert.deepEqual(GROUPS.map(g => g[0]), ['Trajets', 'Logement', 'Prix', 'Quartier']); assert.deepEqual(GROUPS.flatMap(g => g[1]).sort(), CRITERIA.map(c => c[0]).sort());
  for (const gone of ['rent', 'bedrooms', 'cellar', 'life', 'layout', 'summer']) assert.ok(!(gone in DEFAULTS.weights) && !CRITERIA.some(c => c[0] === gone), gone);
  for (const gone of ['wc', 'office', 'sofa']) assert.equal(DEFAULTS.cuts[gone], undefined, gone);
  for (const gone of ['layout', 'summer']) assert.equal(DEFAULTS[gone], undefined, gone);
  for (const k of ['paris', 'parking', 'outdoor', 'supermarket']) assert.equal(DEFAULTS.cuts[k].on, false, `optional cut ${k} is off by default`);
  assert.deepEqual(Object.keys(DEFAULTS.likes), LIKES.map(x => x[0])); assert.deepEqual(Object.keys(featuresOf(listing())), LIKES.map(x => x[0]));
  assert.deepEqual(LIKES.map(x => x[0]), ['ground_floor', 'top_floor', 'high_floor', 'cellar']);
});
test('curves at their breakpoints', () => {
  assert.equal(falling(8, 8, 25), 1); assert.equal(falling(25, 8, 25), 0); near(falling(16.5, 8, 25), 0.5); assert.equal(falling(0, 8, 25), 1); assert.equal(falling(99, 8, 25), 0);
  assert.equal(rising(65, 65, 80), 0); assert.equal(rising(80, 65, 80), 1); near(rising(72.5, 65, 80), 0.5); assert.equal(rising(120, 65, 80), 1);
  assert.equal(falling(null, 1, 2), null); assert.equal(rising(undefined, 1, 2), null);
});

test('trajet voiture: min(1, (plateau / t)^exposant), 30 min much worse than twice 15 min', () => {
  assert.equal(driveCurve(5, 10, 2), 1); assert.equal(driveCurve(10, 10, 2), 1);
  near(driveCurve(15, 10, 2), 4 / 9); near(driveCurve(20, 10, 2), 0.25); near(driveCurve(30, 10, 2), 1 / 9); near(driveCurve(45, 10, 2), (10 / 45) ** 2);
  assert.ok(driveCurve(30, 10, 2) < driveCurve(15, 10, 2) / 2);
  near(sub(listing({ drive: { mid: 20, estimate: true } }), 'drive'), 0.25);
  assert.equal(sub(listing({ drive: null }), 'drive'), 0);
});

test('transports (graine, modèle des pôles): door-to-hub minutes off-peak, 1 at 25 min or less, 0 at 60', () => {
  const at = m => sub(listing({ paris: paris(m, null) }), 'paris');
  assert.equal(at(20), 1); assert.equal(at(25), 1); near(at(42.5), 0.5); assert.equal(at(60), 0); assert.equal(at(75), 0);
  assert.equal(DEFAULTS.paris.full, 25); assert.equal(DEFAULTS.paris.zero, 60); assert.equal(DEFAULTS.paris.period, 'offpeak'); assert.equal(DEFAULTS.paris.bike_factor, 0.75);
  assert.deepEqual(Object.entries(DEFAULTS.paris.hubs).filter(e => e[1] > 0), [['Châtelet-les-Halles', 1]]);      // the region's weights
  assert.deepEqual(NEUTRAL.paris.hubs, {});                                                                     // none of its own
});
test('transports (graine, modèle des pôles): the bike option counts x 0.75, the better of walk and bike wins', () => {
  near(sub(listing({ paris: paris(null, 25) }), 'paris'), 0.75);                       // bike only
  near(sub(listing({ paris: paris(42.5, 25) }), 'paris'), 0.75);                       // walk 0.5 < bike 0.75
  near(sub(listing({ paris: paris(32, 25) }), 'paris'), 0.8);                          // walk 0.8 > bike 0.75
  const p = subScores(listing({ paris: paris(42.5, 25) }), DEFAULTS).paris;
  assert.equal(p.best.mode, 'bike'); assert.equal(p.options.length, 2); assert.match(p.raw, /Châtelet en 25 min à vélo/);
  const s = S(); s.paris.bike_factor = 0.4; assert.equal(subScores(listing({ paris: paris(42.5, 25) }), s).paris.best.mode, 'walk');
});
test('transports (graine, modèle des pôles): unknown (outside the station dataset) is neutral-low 0.3, never zero and never good', () => {
  const u = subScores(listing({ paris: { complete: false, hubs: paris(20, 15).hubs, stations: [] } }), DEFAULTS).paris;
  near(u.sub, 0.3); assert.ok(u.unknown); assert.match(u.raw, /inconnu/);
  near(sub(listing({ paris: null }), 'paris'), 0.3);
  const none = subScores(listing({ paris: paris(null, null) }), DEFAULTS).paris;      // dataset complete, no station in reach: a real zero
  assert.equal(none.sub, 0); assert.ok(!none.unknown);
});
test('transports (graine, modèle des pôles): pessimistic end of the range by default; off-peak, peak or average', () => {
  const l = listing({ paris: paris({ mid: 40, lo: 30, hi: 46 }, null) });
  const s = S();
  near(sub(l, 'paris', s), 14 / 35);
  s.range = 'central'; near(sub(l, 'paris', s), 20 / 35);
  s.range = 'optimistic'; near(sub(l, 'paris', s), 30 / 35);
  const l2 = listing({ paris: paris(45, null) }), s2 = S();                            // 45 off-peak, 41 peak
  near(sub(l2, 'paris', s2), 15 / 35);
  s2.paris.period = 'peak'; near(sub(l2, 'paris', s2), 19 / 35);
  s2.paris.period = 'average'; near(sub(l2, 'paris', s2), 17 / 35);
  assert.equal(pick({ mid: 9, lo: null, hi: null }, 'pessimistic'), 9);                // city-level position: only the central value
});
test('transports (graine, modèle des pôles): destination weights are recomputed from the per-destination times; breakpoints editable', () => {
  const l = listing({ paris: { complete: true, stations: [], hubs: { ...paris(45, null).hubs, ...paris(25, null, 'La Défense').hubs } } });
  const s = S();
  near(parisMinutes(l, s, 'walk'), 45);
  s.paris.hubs['La Défense'] = 1; near(parisMinutes(l, s, 'walk'), 35); near(sub(l, 'paris', s), 25 / 35);
  s.paris.hubs['Châtelet-les-Halles'] = 0; assert.equal(sub(l, 'paris', s), 1);
  s.paris.hubs['Gare du Nord'] = 1; assert.equal(parisMinutes(l, s, 'walk'), null);   // a weighted destination that cannot be reached
  const e = S(); e.paris.full = 30; e.paris.zero = 50; near(sub(listing({ paris: paris(40, null) }), 'paris', e), 0.5);
});
test('coût total: the total monthly cost (rent + charges + estimated energy), 1 at full or less, 0 at zero; falls back on the rent CC', () => {
  const at = (o) => subScores(listing(o), T0).cost;
  near(at({ rent: 1450, total_cost_month: 1650, energy_cost_month: 200, total_cost_complete: true }).sub, 0.5);
  assert.match(at({ rent: 1450, total_cost_month: 1650, energy_cost_month: 200 }).raw, /1650 € par mois, dont énergie estimée 200 €/);
  near(at({ rent: 1650 }).sub, 0.5); assert.match(at({ rent: 1650 }).raw, /1650 € charges comprises, énergie inconnue/); assert.ok(at({ rent: 1650 }).incomplete);
  near(at({ rent: 1450, energy_cost_month: 200 }).sub, 0.5);                        // no total from the backend: rent + energy
  assert.equal(at({ rent: 1000 }).sub, 1); assert.equal(at({ rent: 2200 }).sub, 0); assert.equal(at({ rent: 900, total_cost_month: 2300 }).sub, 0);
  assert.equal(at({ rent: null }).sub, 0); assert.ok(at({ rent: null }).unknown);
  assert.match(at({ rent: 1300, rent_basis: 'hc' }).raw, /hors charges, charges et énergie inconnues/);
  assert.deepEqual(costOf(listing({ rent: 1450, energy_cost_month: 120, total_cost_month: 1570, total_cost_complete: true })), { total: 1570, rent: 1450, energy: 120, basis: 'cc', complete: true });
  assert.equal(costOf(listing({ rent: 1450, energy_cost_month: 120, total_cost_month: 1570, total_cost_complete: false })).complete, false);
  assert.equal(costOf(listing({ rent: 1450 })).complete, false); assert.equal(costOf(listing({ rent: 1450 })).total, 1450);
  near(subScores(listing({ rent: 1500 }), DEFAULTS).cost.sub, 0.5);                     // the neutral fallback: 1000 to 2000 €
});
test('the rent cut stays on the rent charges included, never on the total cost', () => {
  assert.equal(hardCuts(listing({ rent: 1950, total_cost_month: 2150, energy_cost_month: 200 }), T0).cuts.length, 0);
  assert.equal(hardCuts(listing({ rent: 2050, total_cost_month: 2050 }), T0).cuts.length, 1);
  assert.equal(hardCuts(listing({ rent: 2050 }), DEFAULTS).cuts.length, 0);                // no budget: the rent cut is off
});
test('surface: the stated one; 0 at zero and below, 1 at full and above; the cut on the stated surface too', () => {
  const at = v => sub(listing({ surface: v }), 'surface');
  assert.equal(at(62), 0); assert.equal(at(80), 1); near(at(71), 0.5); assert.equal(at(95), 1); assert.equal(at(50), 0);
  near(sub(listing({ surface: 60 }), 'surface', DEFAULTS), 0.5);                         // the neutral fallback: 40 to 80 m²
  assert.equal(subScores(listing({ surface: 82 }), DEFAULTS).surface.raw, '82 m² annoncés');
  assert.deepEqual(surfaceOf(listing({ surface: 82 })), { stated: 82, used: 82 });
  assert.equal(hardCuts(listing({ surface: 65 }), T0).cuts.length, 0); assert.equal(hardCuts(listing({ surface: 64 }), T0).cuts.length, 1);
  const s = T(); s.surface.curve = [[50, 0], [70, 0.8], [90, 1]]; near(sub(listing({ surface: 60 }), 'surface', s), 0.4);
  const u = subScores(listing({ surface: null }), DEFAULTS).surface; assert.equal(u.unknown, true); assert.equal(u.sub, 0); assert.equal(u.raw, 'inconnue');
});
test('extérieur: none 0, balcony 0.5, terrace 0.7, garden 0.8; a loggia alone is not an exterior; unknown is neutral-low', () => {
  const out = (outdoor, o = {}) => subScores(listing({ outdoor, ...o }), DEFAULTS).outdoor;
  assert.equal(out({ kind: null }).sub, 0); assert.equal(out({ kind: 'balcon' }).sub, 0.5); assert.equal(out({ kind: 'terrasse' }).sub, 0.7); assert.equal(out({ kind: 'jardin' }).sub, 0.8);
  const g = out({ kind: 'jardin', m2: 40, ground_floor: true, private: true }); assert.equal(g.sub, 0.8); assert.equal(g.raw, 'jardin de 40 m²');
  const loggia = out({ kind: 'loggia', m2: 6 }); assert.equal(loggia.sub, 0); assert.match(loggia.raw, /loggia seule, comptée dans la surface/);
  const u = out(null); near(u.sub, 0.2); assert.ok(u.unknown); assert.equal(u.raw, 'non précisé');
  assert.equal(out(null, { terrace: true }).sub, 0.7); assert.equal(out(null, { balcony: true }).sub, 0.5); assert.equal(out(null, { balcony: false, terrace: false }).sub, 0);   // the listing's own fields meanwhile
  assert.equal(out(undefined, { balcony: false }).unknown, true);
  // what an older payload says beyond the kind, the size, the floor and who uses it is not read
  assert.deepEqual(outdoorOf(listing({ outdoor: { kind: 'balcon', m2: 4, private: true, enclosed: true } })), { known: true, kind: 'balcon', loggia: false, m2: 4, ground: false, private: true });
  const s = S(); s.outdoor.garden = 0.6; assert.equal(subScores(listing({ outdoor: { kind: 'jardin' } }), s).outdoor.sub, 0.6);
});
test('parking: yes / optional / nearby / unknown / no', () => {
  assert.equal(sub(listing({ parking: 'yes' }), 'parking'), 1); assert.equal(sub(listing({ parking: null }), 'parking'), 0.4); assert.equal(sub(listing({ parking: 'no' }), 'parking'), 0);
  assert.equal(sub(listing({ parking: 'optional' }), 'parking'), 0.7); assert.equal(sub(listing({ parking: 'nearby' }), 'parking'), 0.2);
  assert.equal(subScores(listing({ parking: null }), DEFAULTS).parking.raw, 'inconnu');
});
test('"chambre en colocation ?" badge: room_only decides; a mere mention only counts while room_only is unknown', () => {
  assert.equal(roomOnlyFlag({ room_only: true, flat_sharing: 'no' }), true);
  assert.equal(roomOnlyFlag({ room_only: true, flat_sharing: null }), true);
  assert.equal(roomOnlyFlag({ room_only: null, flat_sharing: 'yes' }), true); assert.equal(roomOnlyFlag({ flat_sharing: 'yes' }), true);
  assert.equal(roomOnlyFlag({ room_only: null, flat_sharing: 'no' }), false); assert.equal(roomOnlyFlag({ room_only: null, flat_sharing: null }), false); assert.equal(roomOnlyFlag({}), false);
  assert.equal(roomOnlyFlag({ room_only: false, flat_sharing: 'yes' }), false);      // "idéal pour une famille ou une colocation": the whole dwelling is rented
});
test('loyer plafonné and the cap hint (+3 %)', () => {
  const cap = { zone: 'A', max_hc: 1100.8 };
  assert.equal(sub(listing({ capped: { kind: 'intermediate' } }), 'capped'), 1);
  assert.equal(sub(listing({ capped: { kind: 'mention' } }), 'capped'), 1);
  assert.equal(sub(listing({ cap, rent_hc: 1100 }), 'capped'), 0.5);
  assert.equal(capHint(listing({ cap, rent_hc: 1133 }), DEFAULTS), true);     // 1100.8 * 1.03 = 1133.8
  assert.equal(capHint(listing({ cap, rent_hc: 1134 }), DEFAULTS), false);
  assert.equal(sub(listing({ cap, rent_hc: 1300 }), 'capped'), 0);
  assert.equal(capHint(listing({ cap, rent_hc: null, rent: 1120, rent_basis: 'cc' }), DEFAULTS), true);   // CC under the cap implies HC under it
  assert.equal(capHint(listing({ cap, rent_hc: null, rent: 1300, rent_basis: 'cc' }), DEFAULTS), false);
  assert.equal(capHint(listing({ cap: null, rent_hc: 500 }), DEFAULTS), false);
  assert.equal(sub(listing({ capped: { kind: 'social' } }), 'capped'), 0);
});
test('sécurité: commune ratios to the regional average, violence 0.75 and property 0.25, words not numbers', () => {
  const sf = (v, p) => subScores(listing({ area: { safety: { violence: v == null ? null : { ratio: v }, property: p == null ? null : { ratio: p } } } }), DEFAULTS).safety;
  assert.equal(sf(0.4, 0.4).sub, 1); assert.equal(sf(1.4, 1.4).sub, 0); near(sf(0.9, 0.9).sub, 0.5); assert.equal(sf(0.2, 0.1).sub, 1); assert.equal(sf(3, 3).sub, 0);
  near(sf(0.4, 1.4).sub, 0.75); near(sf(1.4, 0.4).sub, 0.25);                       // violence weighs three times property
  near(sf(0.9, null).sub, 0.5); near(sf(null, 0.65).sub, 0.75);                     // only one composite known
  const u = sf(null, null); near(u.sub, 0.5); assert.equal(u.raw, 'non évalué'); assert.ok(u.unknown);
  assert.match(sf(0.5, 1.3).raw, /violences : parmi les plus calmes de la zone ; atteintes aux biens : parmi les plus exposées de la zone/);
  assert.ok(!/\d/.test(sf(0.5, 1.3).raw), 'no pseudo-precise number in the card text');
  assert.equal(bandWords({ band: 'high', ratio: 0.2 }), 'parmi les plus exposées de la zone'); assert.equal(bandWords({ band: null, ratio: 1 }), 'dans la moyenne de la zone'); assert.equal(bandWords(null), null);
  assert.equal(subScores(listing(), DEFAULTS).safety.raw, 'non évalué');             // field absent altogether
});
test('vie de quartier is not a criterion any more: neighbourhood liveliness never changes the score', () => {
  const quiet = score(listing({ area: { ...AREA, life: { quartier: 0, commune: 0, items: [] } } }), DEFAULTS), lively = score(listing({ area: { ...AREA, life: { quartier: 1, commune: 1, items: [] } } }), DEFAULTS);
  assert.equal(quiet.score, lively.score); assert.ok(!quiet.lines.some(l => /quartier/i.test(l.label))); assert.equal(quiet.subs.life, undefined);
});
test('supermarché and pharmacie: 1 within 5 min on foot, 0 at 20; a supérette counts half', () => {
  const sm = (a, o = {}) => subScores(listing({ area: { supermarket: a == null ? null : { walk_min: a, kind: 'supermarket' }, ...o } }), DEFAULTS).supermarket;
  assert.equal(sm(3).sub, 1); assert.equal(sm(5).sub, 1); near(sm(12.5).sub, 0.5); assert.equal(sm(20).sub, 0); assert.equal(sm(40).sub, 0);
  near(sm(null, { superette: { walk_min: 4 } }).sub, 0.5); assert.match(sm(null, { superette: { walk_min: 4 } }).raw, /supérette à 4 min/);
  near(sm(17, { superette: { walk_min: 3 } }).sub, 0.5);                            // far supermarket 0.2 < near supérette 0.5
  near(sm(8, { superette: { walk_min: 3 } }).sub, 0.8); assert.match(sm(8).raw, /supermarché à 8 min à pied/);
  near(subScores(listing({ area: { supermarket: { walk_min: 5, kind: 'superette' } } }), DEFAULTS).supermarket.sub, 0.5);
  const u = sm(null); near(u.sub, 0.5); assert.equal(u.raw, 'non évalué');
  const ph = m => subScores(listing({ area: { pharmacy: m == null ? null : { walk_min: m } } }), DEFAULTS).pharmacy;
  assert.equal(ph(5).sub, 1); near(ph(12.5).sub, 0.5); assert.equal(ph(20).sub, 0); near(ph(null).sub, 0.5); assert.equal(ph(null).raw, 'non évalué');
});

test('hard cuts, each one and each switch', () => {
  const cuts = (o, s = T0) => hardCuts(listing(o), s).cuts.length;
  assert.equal(cuts({}), 0);
  assert.equal(cuts({ rent: 2000 }), 0); assert.equal(cuts({ rent: 2001 }), 1);
  assert.equal(cuts({ surface: 65 }), 0); assert.equal(cuts({ surface: 64 }), 1);
  assert.equal(cuts({ rooms: 3 }), 0); assert.equal(cuts({ rooms: 2 }), 1);
  assert.equal(cuts({ furnished: true }), 1); assert.equal(cuts({ furnished: false }), 0);
  assert.equal(cuts({ rent: 2500, surface: 40, rooms: 1, furnished: true, drive: { mid: 80, estimate: true } }), 5);
  assert.equal(cuts({ rent: 2500, surface: 40, rooms: 1 }, DEFAULTS), 0);              // no budget: no rent, surface or rooms cut
  // the optional cuts: off by default, and an unknown value never cuts
  const worst = { parking: 'no', outdoor: { kind: null }, layout: { wc_separate: false, living_m2: 12 }, paris: paris(50, null), area: { supermarket: { walk_min: 18, kind: 'supermarket' } } };
  assert.equal(cuts(worst), 0);
  for (const k of ['paris', 'parking', 'outdoor', 'supermarket']) {
    const s = T(); s.cuts[k].on = true;
    assert.equal(cuts(worst, s), 1, k); assert.equal(cuts({ parking: null, outdoor: null, layout: null, paris: null, area: {}, bedrooms: null }, s), 0, `${k}: unknown`);
  }
  // a cut of an older formula (separate WC, a room for an office) is not read
  assert.equal(cuts(worst, mergeSettings({ cuts: { wc: { on: true }, office: { on: true } } })), 0);
  { const s = T(); s.cuts.paris.on = true; assert.equal(cuts({ paris: paris(44, null) }, s), 0); assert.equal(cuts({ paris: paris(null, null) }, s), 1); }
  { const s = T(); s.cuts.outdoor.on = true; assert.equal(cuts({ outdoor: { kind: 'loggia' } }, s), 1); assert.equal(cuts({ outdoor: { kind: 'balcon' } }, s), 0); }
  assert.equal(cuts({ rent: 690, surface: 80 }), 1); assert.equal(cuts({ rent: 720, surface: 80 }), 0);        // under 9 €/m²: a room, not a flat
  { const s = T(); s.cuts.ppm.on = false; assert.equal(cuts({ rent: 690, surface: 80 }, s), 0); }
  for (const k of ['rent', 'surface', 'rooms', 'furnished', 'drive']) {
    const s = T(); s.cuts[k].on = false;
    assert.equal(cuts({ rent: 2500, surface: 40, rooms: 1, furnished: true, drive: { mid: 80, estimate: true } }, s), 4, k);
  }
  const s = T(); s.cuts.rent.max = 1300; assert.equal(cuts({}, s), 1);
});
test('unknown values never cut', () => {
  const r = score(listing({ rent: null, surface: null, rooms: null, furnished: null, drive: null, paris: null, bedrooms: null, parking: null, cellar: null, dpe: null, outdoor: null, layout: null, energy_cost_month: null, total_cost_month: null }), DEFAULTS);
  assert.equal(r.cut, false); assert.deepEqual(r.flags, []);
  assert.ok(r.score > 0 && r.score < 30);
});
test('driving cut at 45 min: an estimate within 5 min is kept and flagged "trajet incertain"', () => {
  const d = (mid, estimate = true) => hardCuts(listing({ drive: { mid, estimate } }), DEFAULTS);
  assert.deepEqual(d(30), { cuts: [], flags: [] });
  assert.deepEqual(d(39.9), { cuts: [], flags: [] });
  assert.deepEqual(d(40), { cuts: [], flags: ['trajet incertain'] });
  assert.deepEqual(d(45), { cuts: [], flags: ['trajet incertain'] });
  assert.deepEqual(d(48), { cuts: [], flags: ['trajet incertain'] });
  assert.deepEqual(d(50), { cuts: [], flags: ['trajet incertain'] });
  assert.equal(d(50.1).cuts.length, 1); assert.deepEqual(d(50.1).flags, []);
  assert.equal(d(46, false).cuts.length, 1);                       // a measured time gets no tolerance
  assert.deepEqual(d(44, false), { cuts: [], flags: [] });
  const s = S(); s.cuts.drive.max = 30;
  assert.deepEqual(hardCuts(listing({ drive: { mid: 33, estimate: true } }), s).flags, ['trajet incertain']);
  assert.equal(hardCuts(listing({ drive: { mid: 36, estimate: true } }), s).cuts.length, 1);
});

test('score is the weighted mean on 0-100, with one breakdown line per criterion', () => {
  const r = score(listing(), DEFAULTS);
  assert.equal(r.lines.length, 10); assert.deepEqual(r.lines.map(x => x.key), CRITERIA.map(c => c[0]));
  near(r.lines.reduce((a, l) => a + l.contribution, 0), r.score);
  // drive 1, paris 1, cost (1400 CC on 1000 to 2000) 0.6, surface 1, parking 1, outdoor unknown 0.2, capped 0,
  // the three neighbourhood criteria not evaluated: neutral 0.5; every weight 10
  const expected = 10 * (1 + 1 + 0.6 + 1 + 1 + 0.2 + 0 + 3 * 0.5);
  near(r.score, expected);
  const pl = r.lines.find(l => l.key === 'paris');
  near(pl.contribution, 10); assert.equal(pl.weight, 10); assert.equal(pl.sub, 1); assert.match(pl.raw, /Châtelet en 24 min à pied/);
  const best = score(listing({ rent: 900, capped: { kind: 'intermediate' }, area: AREA, outdoor: { kind: 'jardin', ground_floor: true } }), DEFAULTS);
  near(best.score, 100 - 10 * (1 - DEFAULTS.outdoor.garden));                          // a garden is the best exterior, 0.8
  const s = S(); s.weights.outdoor = 0; near(score(listing({ rent: 900, capped: { kind: 'intermediate' }, area: AREA }), s).score, 100);
  for (const k of Object.keys(s.weights)) s.weights[k] = 0;
  assert.equal(score(listing(), s).score, 0);
});
test('every new backend field null (today) or filled: the score is defined either way, and filling them moves it', () => {
  const bare = score(listing({ energy_cost_month: null, total_cost_month: null, total_cost_complete: null, outdoor: null, layout: null }), DEFAULTS);
  assert.ok(Number.isFinite(bare.score) && !bare.cut); near(bare.score, score(listing(), DEFAULTS).score);
  const full = score(listing({ energy_cost_month: 130, total_cost_month: 1530, total_cost_complete: true, outdoor: { kind: 'balcon', m2: 5 },
    layout: { main_bedroom_m2: 12, living_m2: 25, wc_separate: true, wc_count: 1, bedroom_count: 2 } }), DEFAULTS);
  assert.ok(Number.isFinite(full.score) && full.score !== bare.score);
  assert.ok(full.subs.cost.sub < bare.subs.cost.sub && full.subs.outdoor.sub > bare.subs.outdoor.sub);
  near(full.subs.surface.sub, bare.subs.surface.sub);                                     // the layout facts are shown, never scored
});
test('changing a weight changes the order', () => {
  const cheapFar = listing({ key: 'cheap-far', rent: 1000, drive: { mid: 30, estimate: true } });
  const dearNear = listing({ key: 'dear-near', rent: 1800, drive: { mid: 8, estimate: true } });
  const order = s => rank([cheapFar, dearNear].map(l => ({ key: l.key, result: score(l, s) }))).map(x => x.key);
  const s = S(); s.weights.cost = 40; s.weights.drive = 5;
  assert.deepEqual(order(s), ['cheap-far', 'dear-near']);
  s.weights.cost = 5; s.weights.drive = 40;
  assert.deepEqual(order(s), ['dear-near', 'cheap-far']);
});
test('rank: cut listings last, ties stable by key', () => {
  const items = [{ key: 'b', result: { cut: false, score: 50 } }, { key: 'a', result: { cut: false, score: 50 } }, { key: 'c', result: { cut: true, score: 99 } }, { key: 'd', result: { cut: false, score: 70 } }];
  assert.deepEqual(rank(items).map(i => i.key), ['d', 'a', 'b', 'c']);
});
test('saved settings are merged over the defaults; the weights of an older formula are dropped', () => {
  const m = mergeSettings({ weights: { drive: 33, unknown_key: 9 }, cuts: { drive: { max: 40 } }, range: 'central', cost: { full: 'x' } });
  assert.equal(m.weights.drive, 33); assert.equal(m.weights.surface, 10); assert.equal(m.cuts.drive.max, 40); assert.equal(m.cuts.drive.on, true);
  assert.equal(m.range, 'central'); assert.equal(m.cost.full, 1000); assert.equal(m.weights.unknown_key, undefined);
  assert.deepEqual(mergeSettings(null), clone(NEUTRAL)); assert.deepEqual(mergeSettings(null, DEFAULTS), clone(DEFAULTS));
  // what the live database held in version 2, with Loyer / Chambres / Cave
  const old = mergeSettings({ version: 2, weights: { drive: 20, paris: 20, rent: 20, surface: 8, bedrooms: 5, parking: 8, cellar: 2, summer: 10, capped: 2 }, cuts: { rent: { on: true, max: 1900 } }, rent: { full: 1000, zero: 2000 } });
  assert.deepEqual(old.weights, DEFAULTS.weights); assert.equal(old.cuts.rent.max, 1900); assert.equal(old.version, DEFAULTS.version); assert.equal(old.cuts.parking.on, false);
  assert.equal(mergeSettings({ version: 4, weights: { cost: 44.5 } }).weights.cost, 44.5);
});
test('a formula stored before the removal of the tastes loads: its removed lines, likes, cuts and settings are ignored, never rewritten', () => {
  // two stored formulas of that time (Alice, Bruno)
  const alice = { version: 5, weights: { drive: 17, cost: 17, layout: 15, summer: 7, parking: 6 }, likes: { cellar: 2, tiles: -4 },
    layout: { bedroom: 0.3, office: 0.3, living: 0.2, wc: 0.2, unknown: 0.5 }, summer: { top_floor: -0.4 },
    cuts: { wc: { on: true }, office: { on: true }, sofa: { on: true }, rent: { on: true, max: 1700 } }, outdoor: { garden: 0.6, enclosed: 1 } };
  const bruno = { version: 4, weights: { layout: 0 }, layout: { bedroom: 0, office: 0, sofa: 0, wc: 1 } };
  const frozen = JSON.stringify(alice);
  const m = mergeSettings(alice);
  assert.equal(JSON.stringify(alice), frozen);                                           // the stored formula is not modified
  assert.deepEqual(Object.keys(m.weights).sort(), Object.keys(DEFAULTS.weights).sort());
  assert.equal(m.weights.drive, 17); assert.equal(m.weights.parking, 6); assert.equal(m.likes.cellar, 2); assert.equal(m.likes.tiles, undefined);
  assert.equal(m.layout, undefined); assert.equal(m.summer, undefined); assert.equal(m.outdoor.garden, 0.6); assert.equal(m.outdoor.enclosed, undefined);
  for (const k of ['wc', 'office', 'sofa']) assert.equal(m.cuts[k], undefined, k);
  assert.deepEqual(m.cuts.rent, { on: true, max: 1700 }); assert.equal(m.version, DEFAULTS.version);
  assert.deepEqual(mergeSettings(m), m);                                                  // idempotent
  const l = listing({ layout: { living_m2: 12, wc_separate: false }, floor: 2 });
  for (const f of [alice, bruno]) {
    const r = score(l, mergeSettings(f));
    assert.ok(Number.isFinite(r.score)); assert.ok(!r.lines.some(x => ['layout', 'summer'].includes(x.key))); assert.equal(r.cuts.length, 0);
  }
  // through a household too: the same lines, nothing taken from the old keys
  const e = effective(alice, seedHousehold());
  assert.ok(!criteriaOf(e).some(c => ['layout', 'summer'].includes(c[0]))); assert.equal(e.cuts.wc, undefined);
});
test('Kaplan-Meier: still-online listings are censored, not counted as removed', () => {
  const km = kaplanMeier([{ days: 2, removed: true }, { days: 3, removed: false }, { days: 4, removed: true }, { days: 5, removed: false }, { days: 6, removed: false }]);
  assert.equal(km.n, 5); assert.equal(km.events, 2);
  near(km.steps[0].s, 0.8); near(km.steps[1].s, 0.8 * (1 - 1 / 3));
  assert.equal(km.median, null);                                   // never reaches 50 %
  near(survivalAt(km, 1), 1); near(survivalAt(km, 2), 0.8); near(survivalAt(km, 10), 0.8 * 2 / 3);
  const naive = kaplanMeier([2, 3, 4, 5, 6].map(d => ({ days: d, removed: true })));
  assert.equal(naive.median, 4);
  assert.equal(kaplanMeier([{ days: 9, removed: false }]).steps.length, 0);
  assert.equal(kaplanMeier([]).n, 0);
});

test('hover definitions: one pass, nothing nested, no markup in attributes', () => {
  const g = { 'usp': 'Polymarket US, where the desk works.', 'the desk': 'Our program on usp; it earns rewards.', 'rewards': 'What usp pays <b>the desk</b> & "more".' };
  const html = gloss('What the desk earns depends on what usp pays: rewards. Not <b> markup & "quotes".', g);
  assert.ok(checkGloss(html)); assert.equal((html.match(/<abbr /g) || []).length, 3); assert.ok(!html.includes('<b>'));
  // the dashboard's own glossary: definitions mention other terms (DPE, LLI, Pinel, CC, censurées...)
  const text = Object.keys(GLOSSARY).join(', ') + '. Le DPE compte, le LLI suit le barème Pinel, loyer CC et HC.';
  const own = gloss(text, GLOSSARY);
  assert.ok(checkGloss(own));
  assert.ok(Object.values(GLOSSARY).some(d => Object.keys(GLOSSARY).some(k => d.includes(k))), 'definitions must mention other terms');
  assert.equal((own.match(/<abbr /g) || []).length, Object.keys(GLOSSARY).length + 5);
  assert.throws(() => checkGloss('<abbr data-tip="x <abbr class=">y</abbr>'));
  assert.throws(() => checkGloss('<abbr data-tip="a">x <abbr data-tip="b">y</abbr></abbr>'));
});

test('the glossary of the household: generic terms, the packs of its region, the lines it puts forward', () => {
  try {
    // no pack: no French scheme; the region's lines, a line named like a term never replaces it, markup escaped
    const g = setGlossary({ packs: [], map: { emphasis_lines: ['Ligne L', 'Ligne L Nord', 'CC', '<b>Bus 7</b>', '', null] } });
    assert.ok(!('DPE' in g) && !('Pinel' in g)); assert.equal(g.CC, BASE_GLOSSARY.CC); assert.ok('Ligne L' in g && 'Ligne L Nord' in g && '<b>Bus 7</b>' in g);
    const html = gloss('Par la Ligne L Nord puis la Ligne L, loyer CC et HC, <b>Bus 7</b> ; seuils et médiane.', g);
    assert.ok(checkGloss(html)); assert.equal((html.match(/<abbr /g) || []).length, 7); assert.ok(!html.includes('<b>'));
    assert.ok(html.includes('>Ligne L Nord</abbr>'));                     // the longest term first
    // the `fr` pack: its terms, whose definitions cite each other (LLI, Pinel, HC, CC)
    const fr = setGlossary({ packs: ['fr'], map: { emphasis_lines: ['RER A'] } });
    assert.ok('DPE' in fr && 'LLI' in fr && 'RER A' in fr);
    const all = gloss(Object.keys(fr).join(' ; ') + ' ; ' + Object.values(fr).join(' '), fr);
    assert.ok(checkGloss(all));
    for (const m of all.matchAll(/data-tip="([^"]*)"/g)) assert.ok(!m[1].includes('<'));
    for (const d of Object.values(fr)) assert.ok(!/Châtelet|La Défense|Auber|ligne J/i.test(d), d);
  } finally { setGlossary(null); }
  assert.ok('DPE' in GLOSSARY && !('RER A' in GLOSSARY));               // until the household is read: generic + fr
});

test('Kaplan-Meier with delayed entry: a listing already 10 days old when first seen says nothing about its first 10 days', () => {
  const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} vs ${b}`);
  const { MIN_RISK } = await_km;
  // ten listings watched from day 0, six more first seen at the age of 10 days
  const fresh = [1, 2, 3].map(d => ({ days: d, removed: true })).concat(Array(7).fill(0).map(() => ({ days: 20, removed: false })));
  const old = [12, 14].map(d => ({ days: d, removed: true, entry: 10 })).concat([30, 30, 30, 30].map(d => ({ days: d, removed: false, entry: 10 })));
  const km = kaplanMeier([...fresh, ...old], { minRisk: 5 });
  assert.deepEqual(km.steps.map(st => [st.t, st.atRisk]), [[1, 10], [2, 9], [3, 8], [12, 13], [14, 12]]);       // the old ones are not at risk before day 10
  near(survivalAt(km, 3), 0.7); near(survivalAt(km, 12), 0.7 * 12 / 13); near(survivalAt(km, 14), 0.7 * 12 / 13 * 11 / 12);
  // counted from their first sighting instead (entry forgotten), the same listings would look twice as fragile early on
  const biased = kaplanMeier([...fresh, ...old.map(o => ({ days: o.days - 10, removed: o.removed }))]);
  assert.ok(survivalAt(biased, 4) < survivalAt(km, 4));
  // a removal at an age where too few listings are watched does not move the curve (20 by default)
  const thin = kaplanMeier([{ days: 50, removed: true, entry: 40 }, { days: 60, removed: false, entry: 40 }, ...fresh], { minRisk: 5 });
  assert.equal(MIN_RISK, 20); assert.deepEqual(kaplanMeier([...fresh, ...old]).steps, []); assert.equal(thin.events, 4); assert.deepEqual(thin.steps.map(st => st.t), [1, 2, 3]); near(survivalAt(thin, 55), 0.7);
  // without any delayed entry nothing changes
  assert.deepEqual(kaplanMeier(fresh).steps.map(st => st.atRisk), [10, 9, 8]);
});

// ---- household: destinations and criteria (docs/ARCHITECTURE.md §9.3, §8.1) --------------------------------------
const REGISTRY = JSON.parse(readFileSync(new URL('../../app/appart/data/criteria.json', import.meta.url), 'utf8')).criteria;
const DRIVE_D = { id: 'drive', label: 'Travail', lat: 48.9, lon: 2.1, mode: 'drive', members: ['p1'], max_minutes: 45, role: 'score', position: 0 };
const TRANSIT_D = { id: 'paris', label: 'Gare-Exemple', lat: 48.8, lon: 2.3, mode: 'transit', members: [], max_minutes: null, role: 'score', position: 1 };
// The seed of the current installation (deploy.migrate: every optional criterion on, employer_reserved not eligible).
function seedHousehold({ off = [], dests = [DRIVE_D, TRANSIT_D], thresholds = {}, params = {} } = {}) {
  const dw = { drive: 17, paris: 18 };
  for (const c of REGISTRY) if (c.weight_key) dw[c.weight_key] = c.default_weight;
  return {
    destinations: dests,
    thresholds: { rent_max: 2000, surface_min: 65, rooms_min: 3, ppm_min: 9, furnished: false, max_minutes: { drive: 45 }, estimate_margin_min: 5, ...thresholds },
    criteria: [
      ...REGISTRY.map(c => ({ ...c, enabled: !off.includes(c.id), available: true, weight: c.weight_key ? dw[c.weight_key] : null,
        ...(c.params || params[c.id] ? { params: { ...(c.params || {}), ...(params[c.id] || {}) } } : {}) })),
      ...dests.map(d => ({ id: d.id, label: d.label, group: 'Trajets', kind: 'destination', weight_key: d.role === 'score' ? d.id : null,
        cuts: d.role === 'info' ? [] : [d.id], enabled: true, available: true, weight: d.role === 'score' ? dw[d.id] ?? 0 : null })),
    ],
    default_weights: dw,
  };
}

test('continuity: the lines the removal kept give exactly the notes of v5, read with the v5 parameters (scoring-v5-core.json)', () => {
  const core = JSON.parse(readFileSync(new URL('./data/scoring-v5-core.json', import.meta.url), 'utf8'));
  const ls = new Map(corpus().map(l => [l.id, l])), fs = corpusFormulas(), base = mergeSettings(core.base, DEFAULTS);
  assert.deepEqual(core.keys, ['drive', 'paris', 'cost', 'surface', 'parking', 'outdoor', 'capped', 'safety', 'supermarket', 'pharmacy']);
  assert.equal(core.results.length, fs.length * ls.size);
  assert.notDeepEqual([base.cost.full, base.surface.zero], [DEFAULTS.cost.full, DEFAULTS.surface.zero]);   // v5's own parameters, not the neutral ones
  const left = { surface: new Set(core.excluded.surface), outdoor: new Set(core.excluded.outdoor) };
  let n = 0;
  for (const [fi, id, subs0] of core.results) {
    const subs = subScores(ls.get(id), mergeSettings(fs[fi], base));
    core.keys.forEach((k, i) => {
      const where = `formula ${fi}, listing ${id}, ${k}`;
      assert.equal(subs0[i] == null, !!(left[k] && left[k].has(id)), where);
      if (subs0[i] == null) return;
      sameNote(clamp(subs[k].sub ?? 0), subs0[i], where); n++;
    });
  }
  assert.equal(n, fs.length * (ls.size * core.keys.length - left.surface.size - left.outdoor.size));
});

test('snapshot v6: with the frozen household of the corpus, effective() gives exactly the notes of scoring-v6.json', () => {
  const snap = JSON.parse(readFileSync(new URL('./data/scoring-v6.json', import.meta.url), 'utf8'));
  const ls = new Map(corpus().map(l => [l.id, l])), fs = corpusFormulas(), hh = corpusHousehold();
  assert.equal(snap.results.length, fs.length * ls.size);
  let n = 0;
  for (const [fi, id, score0, base0, cut0, ncuts, nflags, subs0, weights0] of snap.results) {
    const s = effective(fs[fi], hh), r = score(ls.get(id), s), where = `formula ${fi}, listing ${id}`;
    assert.deepEqual(r.lines.map(x => x.key), snap.keys, where);
    sameNote(r.score, score0, where); sameNote(r.base, base0, where);
    assert.equal(r.cut ? 1 : 0, cut0, where); assert.equal(r.cuts.length, ncuts, where); assert.equal(r.flags.length, nflags, where);
    sameNotes(r.lines.map(x => x.sub), subs0, where); sameNotes(r.lines.map(x => x.weight), weights0, where);
    n++;
  }
  assert.ok(n >= 900);
  assert.ok(!snap.keys.includes('parking'));                                              // the household turned parking off
  // and the formula without household reads the same way
  const l = ls.get(7), r0 = score(l, mergeSettings(fs[3])), r1 = score(l, effective(fs[3], null));
  assert.equal(r1.score, r0.score);
});

test('neutral defaults derived from the budget: cost from rent_max, surface from surface_min, weights from the registry', () => {
  assert.deepEqual([COST_FULL, COST_ZERO, SURFACE_FULL], [0.5, 1.1, 1.25]);
  const d = defaultsFor({ thresholds: { rent_max: 1500, surface_min: 50 }, criteria: [], destinations: [] });
  assert.deepEqual([d.cost.full, d.cost.zero], [750, 1650]); assert.deepEqual([d.surface.zero, d.surface.full], [50, 63]);
  assert.deepEqual(d.cuts.rent, { on: true, max: 1500 }); assert.deepEqual(d.cuts.surface, { on: true, min: 50 });
  const odd = defaultsFor({ thresholds: { rent_max: 1234, surface_min: 33 } });
  assert.deepEqual([odd.cost.full, odd.cost.zero, odd.surface.zero, odd.surface.full], [620, 1360, 33, 41]);      // rounded to 10 € and to 1 m²
  for (const t of [{}, { rent_max: null, surface_min: null }, { rent_max: 0 }]) {
    const n = defaultsFor({ thresholds: t });
    assert.deepEqual([n.cost.full, n.cost.zero, n.surface.zero, n.surface.full], [1000, 2000, 40, 80], JSON.stringify(t));
  }
  // the weights: the household's registry (criteria[].weight), a key the page has no line for is not taken
  const w = defaultsFor({ criteria: [{ id: 'cost', weight_key: 'cost', weight: 25 }, { id: 'surface', weight_key: 'surface', weight: 0 }, { id: 'layout', weight_key: 'layout', weight: 6 },
    { id: 'floors', weight_key: null, weight: null }] }).weights;
  assert.equal(w.cost, 25); assert.equal(w.surface, 0); assert.equal(w.parking, 10); assert.equal(w.layout, undefined);
  assert.equal(defaultsFor({ criteria: [{ id: 'cost', weight_key: 'cost', weight: 25 }], default_weights: { cost: 30, summer: 7 } }).weights.cost, 30); assert.equal(defaultsFor({ default_weights: { summer: 7 } }).weights.summer, undefined);
  // a scored destination without a weight of the household: DEST_WEIGHT (20); with one: the household's
  const dest = (id, mode) => ({ id, label: id, mode, role: 'score', members: [], max_minutes: null });
  const dd = defaultsFor({ destinations: [dest('drive', 'drive'), dest('d_gym', 'transit')], criteria: [] }).weights;
  assert.equal(DEST_WEIGHT, 20); assert.deepEqual([dd.drive, dd.d_gym, dd.paris], [20, 20, 10]);
  assert.equal(defaultsFor({ destinations: [dest('drive', 'drive')], criteria: [{ id: 'drive', kind: 'destination', weight_key: 'drive', weight: 7 }] }).weights.drive, 7);
  assert.deepEqual(Object.values(corpusHousehold().default_weights), [20, 20, 5, 5, 5, 5, 5, 5]);      // the neutral weights of the registry
  // and the formula of such a household scores them
  const s = effective({}, { thresholds: { rent_max: 1500, surface_min: 50 }, criteria: [], destinations: [] });
  near(subScores(listing({ rent: 1200 }), s).cost.sub, (1650 - 1200) / (1650 - 750)); assert.equal(subScores(listing({ surface: 63 }), s).surface.sub, 1);
});

test('effective: the stored formula is never modified; the seed lines carry the destinations\' labels', () => {
  const saved = { weights: { parking: 9 }, cuts: { parking: { on: true } }, outdoor: { garden: 0.6 } }, before = JSON.stringify(saved);
  const s = effective(saved, seedHousehold({ off: ['parking'] }));
  assert.equal(JSON.stringify(saved), before);
  assert.deepEqual(criteriaOf(s).slice(0, 2), [['drive', 'Travail en voiture'], ['paris', 'Gare-Exemple en transports']]);
  assert.deepEqual(groupsOf(s)[0], ['Trajets', ['drive', 'paris']]);
  // turned back on: the formula as it was
  const back = effective(saved, seedHousehold());
  assert.equal(back.weights.parking, 9); assert.equal(back.cuts.parking.on, true); assert.equal(back.outdoor.garden, 0.6);
  assert.ok(criteriaOf(back).some(c => c[0] === 'parking'));
});

test('a criterion off: its weight removed and the others renormalised, its cut inoperative', () => {
  const l = listing({ parking: 'no', area: AREA });
  const saved = { cuts: { parking: { on: true } } };
  const on = score(l, effective(saved, seedHousehold()));
  assert.ok(on.cuts.includes('pas de parking'));
  const s = effective(saved, seedHousehold({ off: ['parking'] })), off = score(l, s);
  assert.ok(isOff(s, 'parking'));
  assert.ok(!off.lines.some(x => x.key === 'parking'));
  assert.ok(!off.cuts.includes('pas de parking'));
  near(off.lines.reduce((a, x) => a + x.weight * 100, 0) / off.lines.reduce((a, x) => a + x.weight, 0), 100);
  // renormalised: a listing perfect on every remaining criterion still reaches its maximum share
  const wsum = off.lines.reduce((a, x) => a + x.weight, 0);
  for (const x of off.lines) near(x.contribution, x.weight * x.sub / wsum * 100);
  assert.ok(off.score > on.score);
});
test('criteria off: energy_cost (cost = rent + charges), rent_cap, employer_reserved and its param', () => {
  const l = listing({ outdoor: { kind: 'jardin' }, energy_cost_month: 150, total_cost_month: 1550, employer_scheme: 'reserved' });
  const all = effective({}, seedHousehold());
  assert.equal(subScores(l, all).outdoor.sub, DEFAULTS.outdoor.garden); assert.equal(subScores(l, all).cost.raw.includes('énergie'), true);
  assert.ok(hardCuts(l, all).cuts.length >= 1);
  const s = effective({}, seedHousehold({ off: ['energy_cost', 'rent_cap', 'employer_reserved'] }));
  assert.equal(subScores(l, s).outdoor.sub, DEFAULTS.outdoor.garden);
  assert.equal(costOf(l, s).total, 1400); assert.equal(costOf(l).total, 1550);
  assert.ok(!criteriaOf(s).some(c => c[0] === 'capped'));
  assert.equal(hardCuts(l, s).cuts.length, 0);
  // eligible: the label stays (cards), both cuts are off
  const el = effective({}, seedHousehold({ params: { employer_reserved: { eligible: true } } }));
  assert.equal(el.cuts.employer.on, false); assert.equal(el.cuts.employer_probable.on, false);
  assert.ok(!hardCuts(l, el).cuts.length);
});
test('thresholds of the household are the default cuts; a null key cuts nothing', () => {
  const d = defaultsFor(seedHousehold({ thresholds: { rent_max: 1500, surface_min: null, furnished: true } }));
  assert.deepEqual(d.cuts.rent, { on: true, max: 1500 }); assert.equal(d.cuts.surface.on, false); assert.equal(d.cuts.furnished.on, false);
  assert.deepEqual(d.cuts.drive, { on: true, max: 45, margin: 5 }); assert.deepEqual(d.cuts.paris, { on: false, max: 45 });
  const l = listing({ rent: 1800, surface: 20, furnished: true });
  const cuts = hardCuts(l, effective({}, seedHousehold({ thresholds: { rent_max: null, surface_min: null, furnished: true, ppm_min: null } }))).cuts;
  assert.ok(!cuts.some(c => /loyer|surface|meublé/.test(c)), cuts.join(' | '));
});

test('a destination added: a criterion of its own, with defaults by mode; not computed yet or stale never cuts', () => {
  const office = { id: 'd_k3f9zq2m', label: 'Bureau-Exemple', mode: 'bike', members: ['p2'], max_minutes: 20, role: 'score', position: 2 };
  const school = { id: 'd_m4n5p6q7', label: 'École', mode: 'transit', members: [], max_minutes: 30, role: 'cut', position: 3 };
  const hh = seedHousehold({ dests: [DRIVE_D, TRANSIT_D, office, school] });
  hh.default_weights.d_k3f9zq2m = 10;
  const s = effective({}, hh);
  assert.deepEqual(destDefaults('bike'), { full: 10, zero: 40, curve: null });
  assert.deepEqual(destDefaults('transit'), { full: 25, zero: 60, curve: null, period: 'offpeak', wait: 'average', bus_penalty: true, unknown: 0.3 });
  assert.deepEqual(destDefaults('drive'), { plateau: 10, exponent: 2, curve: null });
  assert.deepEqual(s.d_k3f9zq2m, destDefaults('bike')); assert.equal(s.weights.d_k3f9zq2m, 10);
  assert.deepEqual(s.cuts.d_k3f9zq2m, { on: true, max: 20, margin: 5 }); assert.deepEqual(s.cuts.d_m4n5p6q7, { on: true, max: 30 });
  assert.deepEqual(criteriaOf(s).map(c => c[0]).slice(0, 3), ['drive', 'paris', 'd_k3f9zq2m']);
  assert.ok(!criteriaOf(s).some(c => c[0] === 'd_m4n5p6q7'));            // role cut: a cut, no weight
  const door = { offpeak: { min: 40, via: '5 min à pied, Ligne L Exemple' }, peak: { min: 38 } };
  const l = listing({ dest: { drive: { mode: 'drive', mid: 10, lo: 10, hi: 10, estimate: false }, d_k3f9zq2m: { mode: 'bike', mid: 25, lo: 24, hi: 26, estimate: false },
    d_m4n5p6q7: { mode: 'transit', door, complete: true } } });
  const r = score(l, s), bike = r.lines.find(x => x.key === 'd_k3f9zq2m');
  near(bike.sub, 0.5); assert.equal(bike.label, 'Bureau-Exemple à vélo');
  assert.ok(r.cuts.some(c => /Bureau-Exemple 25 min > 20 min/.test(c)), r.cuts.join(' | '));
  assert.ok(r.cuts.some(c => /École en 40 min > 30 min/.test(c)), r.cuts.join(' | '));
  // null (not computed) and stale: unknown, never a cut
  for (const v of [null, { stale: true }]) {
    const l2 = listing({ dest: { drive: v, d_k3f9zq2m: v, d_m4n5p6q7: v } }), r2 = score(l2, s);
    assert.ok(!r2.cuts.some(c => /trajet|École/.test(c)), r2.cuts.join(' | '));
    assert.ok(r2.lines.find(x => x.key === 'd_k3f9zq2m').unknown); assert.ok(r2.lines.find(x => x.key === 'drive').unknown);
  }
  // a transit destination scored from its door-to-door journey
  const t = effective({}, seedHousehold({ dests: [DRIVE_D, { ...school, role: 'score' }] }));
  const tl = score(l, t).lines.find(x => x.key === 'd_m4n5p6q7');
  near(tl.sub, (60 - 40) / (60 - 25)); assert.match(tl.raw, /École en 40 min porte à porte/);
  // archived: its keys stay in the formula, not scored
  const kept = mergeSettings({ weights: { d_zzzzzzzz: 5 }, cuts: { d_zzzzzzzz: { on: true, max: 10 } }, d_zzzzzzzz: { full: 1 } });
  assert.equal(kept.weights.d_zzzzzzzz, 5); assert.deepEqual(kept.d_zzzzzzzz, { full: 1 });
  assert.ok(!score(l, effective(kept, hh)).lines.some(x => x.key === 'd_zzzzzzzz'));
});

// ---- a household that buys (docs/ARCHITECTURE.md §10.1, §10.2) -------------------------------------------------------
const FIN_H2 = { down_payment: 60000, rate_pct: 3.6, years: 25, insurance_pct: 0.3, notary_pct: 7.5, notary_pct_new: 2.5 };
const buyHousehold = ({ finance = FIN_H2, priceMax = 350000 } = {}) => ({ ...seedHousehold({ thresholds: { price_max: priceMax } }), search: { kind: 'buy' }, finance });
const saleH2 = (over = {}) => listing({ rent: null, rent_basis: null, rent_hc: null, rent_cc: null, total_cost_month: null, deal: 'buy', price: 300000, price_m2: 3750,
  condo_fees_year: 1800, property_tax_year: 1200, energy_cost_month: 96, sale_kind: 'standard', furnished: true, ...over });
const nb = t => String(t).replace(/[  ]/g, ' ');

test('H2 rent: the buy keys are never read, the cuts added to DEFAULTS change nothing', () => {
  assert.deepEqual(DEFAULTS.cuts.price, { on: false, max: 0 }); assert.deepEqual(DEFAULTS.cuts.price_m2, { on: false, max: 0 }); assert.deepEqual(DEFAULTS.cuts.sale_kind, { on: true });
  assert.ok(!('cost_buy' in DEFAULTS));
  const hh = seedHousehold(), l = listing({ area: AREA }), base = score(l, effective(clone(DEFAULTS), hh));
  const odd = { ...clone(DEFAULTS), cost_buy: { full: 1, zero: 2, curve: [[0, 0], [1, 0]] } };
  odd.cuts.price = { on: true, max: 10 }; odd.cuts.price_m2 = { on: true, max: 1 };
  const s = effective(odd, hh), r = score(l, s);
  assert.equal(r.score, base.score); assert.deepEqual(r.cuts, base.cuts); assert.equal(s._kind, undefined);
  assert.deepEqual(s.cuts.rent, DEFAULTS.cuts.rent); assert.ok(r.lines.some(x => x.key === 'capped'));   // in rent: the stored rent cut, as it is assert.equal(r.lines.find(x => x.key === 'cost').label, 'Coût total');
  assert.match(subScores(l, s).cost.raw, /charges comprises/);
});

test('H2 buy: price cut, sale kind cut, the monthly cost noted', () => {
  const hh = buyHousehold(), saved = clone(DEFAULTS), s = effective(saved, hh);
  assert.equal(s._kind, 'buy'); assert.deepEqual(s.cuts.price, { on: true, max: 350000 }); assert.equal(s.cuts.sale_kind.on, true);
  assert.deepEqual(hardCuts(saleH2({ price: 360000, price_m2: 4500 }), s).cuts.map(nb), ['prix 360 000 € > 350 000 €']);
  assert.deepEqual(hardCuts(saleH2(), s).cuts, []);
  assert.deepEqual(hardCuts(saleH2({ sale_kind: 'viager', sale_kind_reason: 'Viager occupé, bouquet de 50 000 €' }), s).cuts.map(nb), ['viager : Viager occupé, bouquet de 50 000 €']);
  for (const k of ['occupied', 'bare_ownership', 'auction', 'share']) assert.equal(hardCuts(saleH2({ sale_kind: k }), s).cuts.length, 1, k);
  for (const k of ['standard', null, undefined]) assert.deepEqual(hardCuts(saleH2({ sale_kind: k }), s).cuts, [], String(k));
  // price per m²: off by default, cuts when switched on
  const s2 = effective({ ...clone(DEFAULTS), cuts: { ...clone(DEFAULTS.cuts), price_m2: { on: true, max: 3500 } } }, hh);
  assert.deepEqual(hardCuts(saleH2(), s2).cuts.map(nb), ['prix au m² 3 750 €/m² > 3 500 €/m²']);
  // the monthly cost on the default scale: 0 at the cost of a flat at price_max, 100 % at half of it
  const total = costOf(saleH2(), s).total, scale = { zero: Math.round(costOf({ deal: 'buy', price: 350000 }, s).total) };
  scale.full = Math.round(scale.zero / 2);
  assert.deepEqual([s.cost_buy.full, s.cost_buy.zero, s.cost_buy.curve], [scale.full, scale.zero, null]);
  const c = subScores(saleH2(), s).cost;
  near(c.sub, falling(total, scale.full, scale.zero)); assert.equal(c.incomplete, false);
  assert.match(nb(c.raw), /^≈ 1 \d{3} € par mois \(mensualité .* · taxe foncière 100 €\)$/);
  const r = score(saleH2(), s);
  assert.equal(r.lines.find(x => x.key === 'cost').label, 'Coût par mois estimé'); assert.ok(!r.lines.some(x => x.key === 'capped'));
  assert.equal(r.capHint, false); assert.equal(roomOnlyFlag(saleH2({ room_only: true })), false);
  // a stored scale (zero > full) or curve is used
  const own = effective({ ...clone(DEFAULTS), cost_buy: { full: 1000, zero: 3000, curve: null } }, hh);
  near(subScores(saleH2(), own).cost.sub, falling(total, 1000, 3000));
});

test('H2 buy: rent, ppm, furnished and employer are inoperative, in the effective formula only', () => {
  const saved = clone(DEFAULTS), frozen = JSON.stringify(saved), hh = buyHousehold(), s = effective(saved, hh);
  assert.equal(JSON.stringify(saved), frozen);                                   // the stored formula is not modified
  for (const k of ['rent', 'ppm', 'furnished', 'employer', 'employer_probable']) assert.equal(s.cuts[k].on, false, k);
  for (const id of ['furnished', 'rent_cap', 'employer_reserved']) assert.ok(isOff(s, id), id);
  const cheapRoom = saleH2({ furnished: true, rent: 10, surface: 70, employer_scheme: 'reserved', room_only: true });
  assert.deepEqual(hardCuts(cheapRoom, s).cuts, []);
  // even a formula without household keeps them away from a sale
  assert.deepEqual(hardCuts(saleH2({ furnished: true, employer_scheme: 'reserved' }), mergeSettings(saved)).cuts, []);
  // the price cut of the household's own (an amount) is respected, switched off included
  const mine = { ...clone(DEFAULTS), cuts: { ...clone(DEFAULTS.cuts), price: { on: false, max: 400000 } } };
  assert.deepEqual(effective(mine, hh).cuts.price, { on: false, max: 400000 });
  // without price_max: nothing cuts on the price
  assert.deepEqual(effective(saved, buyHousehold({ priceMax: null })).cuts.price, { on: false, max: 0 });
  // a rental in the same formula scores as in rent (the branch is by the nature of the listing)
  assert.equal(costOf(listing(), s).total, 1400);
});

test('H2 buy: the price fallback without a rate, and the unknown cases', () => {
  const noRate = effective(clone(DEFAULTS), buyHousehold({ finance: { ...FIN_H2, rate_pct: null } }));
  const c = subScores(saleH2({ price: 262500 }), noRate).cost;
  near(c.sub, 0.5); assert.equal(nb(c.raw), "262 500 €, noté sur le prix : taux d'emprunt non saisi"); assert.ok(!c.unknown);
  assert.equal(subScores(saleH2({ price: 150000 }), noRate).cost.sub, 1); assert.equal(subScores(saleH2({ price: 360000 }), noRate).cost.sub, 0);
  const noFin = effective(clone(DEFAULTS), buyHousehold({ finance: null }));
  near(subScores(saleH2({ price: 262500 }), noFin).cost.sub, 0.5);
  const neither = subScores(saleH2(), effective(clone(DEFAULTS), buyHousehold({ finance: null, priceMax: null }))).cost;
  assert.equal(neither.unknown, true); assert.match(neither.raw, /taux d'emprunt et prix maximal non saisis/);
  const rateOnly = subScores(saleH2(), effective(clone(DEFAULTS), buyHousehold({ priceMax: null }))).cost;
  assert.equal(rateOnly.unknown, true); assert.match(rateOnly.raw, /prix maximal non saisi/);
  assert.equal(subScores(saleH2({ price: null }), noRate).cost.raw, 'prix inconnu');
});
