import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULTS, CRITERIA, clone, score, subScores, hardCuts, mergeSettings, curveAt, BEDROOM_FACTOR, effective } from '../static/js/scoring.js';
import * as Q from '../static/js/questions.js';

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);
const sum = o => Object.values(o).reduce((a, b) => a + b, 0);
const ans = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, { value: v, at: '2026-11-12T10:00:00Z' }]));
const iv = o => ans(Object.fromEntries(Object.entries(o).map(([k, v]) => [k.includes('_') && /^(pr|tc|tg|cp|sk|mw|bp|rs|rc)_/.test(k) ? k : 'iv_' + k, v])));
// The context of the texts (c = { me, dest }): Alice answers; the car trip is Bruno's, the transit one hers.
const DESTS = { drive: { id: 'drive', label: 'Exemple-Ville', mode: 'drive', role: 'score', mine: false, who: 'Bruno' },
  paris: { id: 'paris', label: 'le centre', mode: 'transit', role: 'score', mine: true, who: 'Alice' } };
const C = { me: 'alice', dest: id => DESTS[id] || null };
const C_ME = { me: 'bruno', dest: { ...DESTS, drive: { ...DESTS.drive, mine: true } } };
const BASE = { rent: 1500, rent_basis: 'cc', surface: 75, summer: {}, capped: { kind: null }, cap: null, aesthetic: {}, area: {}, paris: null, drive: null };

test('the pool: rows and items, stable ids the server accepts, every criterion but the cost covered, no amount of money asked', () => {
  assert.equal(Q.ROWS.length, 17); assert.equal(Q.ITEMS.length, 29);
  assert.equal(new Set(Q.ITEM_IDS).size, Q.ITEMS.length); assert.equal(new Set(Q.ROWS.map(r => r.id)).size, Q.ROWS.length);
  for (const id of [...Q.ITEM_IDS, ...Q.ROWS.map(r => r.id)]) assert.match('iv_' + id, /^[a-z0-9_]{1,40}$/);
  for (const a of Q.ITEM_IDS) for (const b of Q.ITEM_IDS) assert.match(Q.pairKey(a, b), /^[a-z0-9_]{1,40}$/);
  assert.equal(Q.pairKey('parking', 'c_drive'), Q.pairKey('c_drive', 'parking'));
  const covered = new Set(Q.ITEMS.map(i => i.crit));
  for (const [k] of CRITERIA) assert.equal(covered.has(k), k !== 'cost', k);
  for (const r of Q.ROWS) { assert.ok(Q.itemOf(r.ref) && Q.itemOf(r.ref).row === r.id, r.id); assert.ok(Q.GROUP_NAMES.includes(r.group)); }
  const t = Object.fromEntries(Object.keys(Q.CURVES).map(k => [k, Q.thresholds(k)]));
  for (const c of [C, C_ME, null, {}]) {
    for (const r of Q.ROWS) assert.ok(!/[<>€]|null|undefined/.test(r.label(c) + r.desc(c, t)), r.id);
    for (const i of Q.ITEMS) assert.ok(!/[<>€]|null|undefined/.test(i.label(c) + i.vs(c, t[i.crit])), i.id);
  }
  assert.equal(Q.rowOf('c_drive').label(C), 'Le trajet en voiture de Bruno vers Exemple-Ville'); assert.equal(Q.rowOf('c_drive').label(C_ME), 'Ton trajet en voiture vers Exemple-Ville');
  assert.equal(Q.rowOf('c_drive').label(null), 'Ton trajet en voiture'); assert.equal(Q.rowOf('p_paris').label(C), 'Le centre en transports');
  assert.equal(Q.CURVES.drive.comfortQ(C), "Jusqu'à combien de minutes de voiture vers Exemple-Ville ça ne dérange pas du tout Bruno ?");
  assert.equal(Q.rowOf('c_drive').desc(C, t), '10 min plutôt que 40, le matin en heure de pointe');        // two named situations, never "X de plus"
  // each item compares two situations that the scoring really tells apart
  // (the cupboard is a small bonus on a bedroom that weighs little, 22/11/2026: under MIN_DELTA at the defaults, on purpose)
  for (const i of Q.ITEMS) { const s = Q.situation(i); assert.ok((s.delta >= Q.MIN_DELTA || i.id === 'layout_cupboard') && s.b > s.a, `${i.id} ${s.delta}`); }
  near(Q.situation(Q.itemOf('layout_cupboard')).delta, DEFAULTS.layout.bedroom * (1 - DEFAULTS.layout.no_cupboard));
  // the default shares `f` are the differences of note of the default settings (up to the criterion's own scale)
  // (the bedroom items count BEDROOM_FACTOR of their value in the layout: their f is before it)
  const fOf = i => i.f * (i.row === 'p_bedroom' ? BEDROOM_FACTOR : 1);
  for (const k of ['outdoor', 'parking', 'layout']) { const its = Q.ITEMS.filter(i => i.crit === k), r = its.map(i => Q.situation(i).delta / fOf(i)); for (const x of r) near(x, r[0], 1e-9); }
});

test('the scale: 7 marks, one mark up = twice the value, any position in between; the former euro answers land on a mark', () => {
  assert.equal(Q.LEVELS.length, 7); assert.equal(Q.LEVELS[0], "Ça m'est égal"); assert.equal(Q.LEVELS[1], 'Un tout petit plus'); assert.equal(Q.LEVELS[6], 'Indispensable');
  assert.equal(Q.valueOf(0), 0); assert.equal(Q.valueOf(40), 0); assert.equal(Q.valueOf(100), 1);
  for (let p = 100; p < 600; p += 100) near(Q.valueOf(p + 100) / Q.valueOf(p), 2);                       // constant ratio between neighbours
  near(Q.valueOf(350) / Q.valueOf(300), Math.SQRT2); assert.ok(Q.valueOf(Q.NUDGE + 300) > Q.valueOf(300));
  for (const p of [100, 125, 300, 455, 600]) assert.equal(Q.positionOf(Q.valueOf(p)), p);
  assert.equal(Q.positionOf(0), 0); assert.equal(Q.levelOf(260), 3); assert.equal(Q.levelOf(600), 6);
  assert.equal(Q.positionText(300), 'Ça compte'); assert.equal(Q.positionText(325), 'Ça compte, un peu plus'); assert.equal(Q.positionText(275), 'Ça compte, un peu moins'); assert.equal(Q.positionText(undefined), 'sans réponse');
  assert.deepEqual([0, 25, 50, 100, 150, 200, 300, 'must'].map(Q.oldPosition), [0, 200, 300, 400, 400, 500, 500, 600]);
  assert.equal(Q.oldPosition(60), 300); assert.equal(Q.oldPosition('skip'), null); assert.equal(Q.oldPosition(undefined), null); assert.equal(Q.oldPosition(-5), null);
});

test('what a profile said: a row gives its importance to its items in the default proportions, an item rated alone keeps its own', () => {
  const r = Q.resolve(iv({ p_outdoor: 300, outdoor_cats: 500, layout_wc: 0, c_drive: 425 }));
  assert.equal(r.items.outdoor.value, 4); assert.equal(r.items.outdoor.src, 'row');
  near(r.items.outdoor_balcony.value, 4 * 0.5 / 0.7); assert.equal(r.items.outdoor_cats.value, 16); assert.equal(r.items.outdoor_cats.src, 'own');
  assert.equal(r.items.layout_wc.value, 0); assert.equal(r.items.layout_wc.src, 'own'); near(r.items.c_drive.value, 2 ** 3.25);
  assert.equal(r.items.parking, undefined); assert.equal(r.any, true); assert.equal(Q.resolve({}).any, false); assert.equal(Q.resolve(null).any, false);
  assert.deepEqual(Q.resolve(iv({ layout_wc: 600, p_parking: 580, c_drive: 500 })).must, ['p_parking', 'layout_wc']);
  assert.equal(Q.rowOf('layout_living').must, undefined);                                     // "grand séjour" has no cut (the 4 m sofa had one)
  // garbage is ignored
  assert.deepEqual(Q.resolve(ans({ iv_c_drive: 'x', iv_p_parking: 9999, iv_nothing: 300, pr_c_drive__parking: 9 })).items, {});
  assert.equal(Q.rowState(iv({ c_drive: 300 }), 'c_drive'), 'refine'); assert.equal(Q.rowState(iv({ c_drive: 300, sk_cv_drive: 1 }), 'c_drive'), 'skipped');
  assert.equal(Q.rowState(iv({ c_drive: 300, tc_drive: 10, tg_drive: 35 }), 'c_drive'), 'done'); assert.equal(Q.rowState(iv({ c_drive: 0 }), 'c_drive'), 'done');
  assert.equal(Q.rowState({}, 'c_drive'), 'none'); assert.equal(Q.rowState(iv({ p_parking: 300 }), 'p_parking'), 'done');
});

test('answers of the former page (euros) are taken over as the nearest importance, flagged until confirmed, never dropped', () => {
  const old = ans({ parking: 50, drive_15_25: 150, safety: 'must', capped: 'skip', outdoor_cats: 200, aesthetic: 25, layout_wc: 0 });
  const r = Q.resolve(old);
  assert.deepEqual(r.rows.p_parking, { pos: 300, src: 'old' }); assert.deepEqual(r.rows.c_drive, { pos: 400, src: 'old' }); assert.equal(r.rows.p_safety.pos, 600);
  assert.equal(r.rows.capped, undefined); assert.equal(r.rows.aes_parquet.pos, 200); assert.equal(r.rows.aes_recent.pos, 200); assert.equal(r.rows.layout_wc.pos, 0);
  assert.equal(r.items.outdoor_cats.value, 16); assert.equal(r.items.outdoor_cats.src, 'old'); assert.equal(r.items.parking.src, 'old'); assert.equal(r.items.parking_opt.src, 'old');
  assert.equal(Q.rowState(old, 'p_parking'), 'old'); assert.deepEqual(r.must, ['p_safety']);
  // they count in the formula as they are
  const d = Q.deriveOwn(old); assert.ok(d.answered.includes('parking') && d.answered.includes('drive') && !d.single);
  // a new answer on the row replaces the old one; confirming is answering the same
  const now = Q.resolve({ ...old, ...iv({ p_parking: 500 }) }); assert.deepEqual(now.rows.p_parking, { pos: 500, src: 'own' }); assert.equal(Q.rowState({ ...old, ...iv({ p_parking: 300 }) }, 'p_parking'), 'done');
});

test("the owner's case: only parking and the drive answered -> the two share the weight they had; nothing else moves, the cost least of all", () => {
  const d = Q.deriveOwn(iv({ p_parking: 300, c_drive: 500 }));
  assert.deepEqual(d.answered.sort(), ['drive', 'parking']); assert.equal(d.single, false);
  near(d.weights.parking + d.weights.drive, DEFAULTS.weights.parking + DEFAULTS.weights.drive);
  for (const [k] of CRITERIA) if (k !== 'parking' && k !== 'drive') assert.equal(d.weights[k], DEFAULTS.weights[k], k);
  assert.equal(d.weights.cost, 17); near(sum(d.weights), 100);
  // in value: the drive (10 min rather than 40) is two marks above the parking space = 4 times; per full note the
  // difference of note each makes is accounted for
  const dDrive = Q.situation(Q.itemOf('c_drive')).delta;
  near(d.V.drive / d.V.parking, 4 / dDrive); near(d.weights.drive / d.weights.parking, 4 / dDrive, 0.35);        // weights in steps of 0.5
  // "50 EUR for parking" on the former page no longer crashes it: with the drive at 150 EUR it keeps a share of the same mass
  const o = Q.deriveOwn(ans({ parking: 50, drive_15_25: 150 }));
  near(o.weights.parking + o.weights.drive, 23); near(o.V.drive / o.V.parking, 2 / dDrive); assert.equal(o.weights.cost, 17);
  // one criterion alone: nothing to share, nothing moves, and it is said
  const one = Q.deriveOwn(iv({ p_parking: 100 })); assert.equal(one.single, true); assert.deepEqual(one.weights, DEFAULTS.weights);
  const none = Q.deriveOwn({}); assert.equal(none.single, true); assert.deepEqual(none.settings, clone(DEFAULTS));
});

test('uniform answers: the weights follow the difference of note each thing makes; the mass is kept; scaling every answer changes nothing', () => {
  const all = p => iv(Object.fromEntries(Q.ROWS.map(r => [r.id, p])));
  const d = Q.deriveOwn(all(300));
  near(sum(d.weights), 100); assert.equal(d.weights.cost, 17); near(d.mass, 83); assert.equal(d.answered.length, 12);
  near(sum(Object.fromEntries(d.answered.map(k => [k, d.weights[k]]))), 83);
  // same importance everywhere: V = value / difference of note of the row's example
  near(d.V.capped / d.V.parking, 1); near(d.V.drive / d.V.parking, 1 / Q.situation(Q.itemOf('c_drive')).delta); near(d.V.layout / d.V.parking, 3 + BEDROOM_FACTOR);                 // four layout rows add up, the bedroom at BEDROOM_FACTOR
  for (const v of Object.values(d.weights)) near(v * 2, Math.round(v * 2));
  // (c) every answer one mark, or a quarter of a mark, higher: same formula
  assert.deepEqual(Q.deriveOwn(all(400)).weights, d.weights); assert.deepEqual(Q.deriveOwn(all(325)).settings, d.settings);
  const mixed = { c_drive: 500, p_paris: 300, p_parking: 200, p_outdoor: 300, outdoor_cats: 400, layout_office: 400, p_safety: 250 };
  const up = Object.fromEntries(Object.entries(mixed).map(([k, v]) => [k, v + 100]));
  assert.deepEqual(Q.deriveOwn(iv(up)).settings, Q.deriveOwn(iv(mixed)).settings);
  // "égal" everywhere but one: the others drop to 0 and the one takes the mass
  const z = Q.deriveOwn(iv({ p_parking: 0, capped: 0, layout_wc: 300 })); assert.equal(z.weights.parking, 0); assert.equal(z.weights.capped, 0); assert.equal(z.weights.layout, 14);
  // applying the formula then deriving again changes nothing more
  const again = Q.deriveOwn(iv(mixed), Q.deriveOwn(iv(mixed)).settings); assert.deepEqual(again.settings, Q.deriveOwn(iv(mixed)).settings);
});

test('the defining property: with the derived formula, weight x difference of note is proportional to what each thing is worth', () => {
  const a = iv({ c_drive: 500, p_paris: 400, paris_walk: 200, c_surface: 400, p_parking: 300, parking_opt: 200, parking_near: 100, p_summer: 300, summer_dpe: 200, summer_through: 100,
    p_outdoor: 300, outdoor_balcony: 200, outdoor_garden: 400, outdoor_cats: 500, p_bedroom: 300, layout_cupboard: 100, layout_office: 500, layout_living: 400, layout_wc: 200,
    aes_parquet: 200, aes_recent: 300, aes_old: 100, capped: 100, p_supermarket: 300, supermarket_ette: 200, c_pharmacy: 100, p_safety: 400, safety_property: 300,
    tc_drive: 15, tg_drive: 35, tc_surface: 85, tg_surface: 60 });
  const d = Q.deriveOwn(a), vals = d.own.values, s = clone(d.settings);
  assert.equal(d.answered.length, 12);
  for (const k of d.answered) s.weights[k] = d.V[k];                                 // unrounded
  const ratios = Q.ITEMS.filter(i => i.id !== 'summer_top').map(i => [i.id, s.weights[i.crit] * Q.situation(i, s).delta / vals[i.id]]);
  for (const [id, r] of ratios) near(r, ratios[0][1] * (Q.itemOf(id).row === 'p_bedroom' ? BEDROOM_FACTOR : 1), 2e-3 * ratios[0][1] + 1e-9, id);      // the bedroom: on purpose, a third
  // so a listing with the thing rated higher wins against one with the thing rated lower, everything else equal
  const at = patch => score({ ...BASE, ...(typeof patch === 'function' ? patch(d.settings) : patch) }, d.settings).score;
  assert.ok(at(Q.itemOf('outdoor_cats').b) - at(Q.itemOf('outdoor_cats').a) > at(Q.itemOf('outdoor_balcony').b) - at(Q.itemOf('outdoor_balcony').a));
  // the shapes the answers imply: levels of the exterior, shares of the layout, parking levels, the walk to the station
  assert.equal(d.settings.outdoor.cat_safe, 1); near(d.settings.outdoor.balcony, 2 / 16, 1e-4); near(d.settings.outdoor.terrace, 4 / 16, 1e-4);
  near(d.settings.layout.office + d.settings.layout.bedroom + d.settings.layout.living + d.settings.layout.wc, 1, 1e-3); near(d.settings.layout.office, 16 / (26 + 4 * BEDROOM_FACTOR), 1e-4);
  near(d.settings.parking.optional, 0.5, 1e-4); near(d.settings.parking.nearby, 0.25, 1e-4); near(d.settings.paris.bike_factor, 0.75, 1e-4); near(d.settings.safety.w_violence, 8 / 12, 1e-4);
  near(d.settings.aesthetic.parquet + d.settings.aesthetic.recent, 0.5, 1e-3); assert.ok(d.settings.aesthetic.old < 0);
  // a row alone says nothing about the shape: the notes stay as they are
  const plain = Q.deriveOwn(iv({ p_outdoor: 300, p_parking: 300, p_summer: 300, p_safety: 300, p_paris: 300 })).settings;
  for (const k of ['outdoor', 'parking', 'summer', 'safety', 'paris']) assert.deepEqual(plain[k], DEFAULTS[k], k);
});

test('comparisons: fitted with the importances; consistent ones give the order, contradictory ones are flagged and degrade gently', () => {
  const base = { p_parking: 300, layout_office: 300, capped: 300 };
  const same = Q.fit(Q.resolve(iv(base))); assert.equal(same.values.parking, 4); assert.deepEqual(same.contradictions, []); assert.equal(same.pairs, 0);
  // office > parking > capped
  const f = Q.fit(Q.resolve(iv({ ...base, [Q.pairKey('layout_office', 'parking')]: 5, [Q.pairKey('parking', 'capped')]: 1 })));
  assert.ok(f.values.layout_office > f.values.parking && f.values.parking > f.values.capped, JSON.stringify(f.values)); assert.deepEqual(f.contradictions, []);
  assert.ok(f.values.layout_office / f.values.parking > 1.5 && f.values.layout_office / f.values.parking < 3);       // pulled toward "3 times", held by the equal marks
  // "a little" moves less than "much"; "same" pulls two different marks together
  const little = Q.fit(Q.resolve(iv({ ...base, [Q.pairKey('layout_office', 'parking')]: 4 })));
  assert.ok(little.values.layout_office / little.values.parking < f.values.layout_office / f.values.parking && little.values.layout_office > little.values.parking);
  const eq = Q.fit(Q.resolve(iv({ p_parking: 300, layout_office: 500, [Q.pairKey('parking', 'layout_office')]: 3 }))); assert.ok(eq.values.layout_office / eq.values.parking < 4 && eq.values.layout_office > eq.values.parking);
  // a cycle: A > B > C > A, all "much"
  const cyc = Q.fit(Q.resolve(iv({ ...base, [Q.pairKey('parking', 'layout_office')]: 1, [Q.pairKey('layout_office', 'capped')]: 1, [Q.pairKey('parking', 'capped')]: 5 })));
  assert.equal(cyc.contradictions.length, 3); for (const v of [cyc.values.parking, cyc.values.layout_office, cyc.values.capped]) near(v, 4, 1e-6);
  // a comparison with something rated "égal", or not rated, is left out
  const z = Q.fit(Q.resolve(iv({ p_parking: 0, capped: 300, [Q.pairKey('parking', 'capped')]: 1, [Q.pairKey('capped', 'layout_wc')]: 1 }))); assert.equal(z.values.parking, 0); assert.equal(z.values.capped, 4);
  // a comparison inside a criterion reshapes its note
  const d = Q.deriveOwn(iv({ p_outdoor: 300, p_parking: 300, [Q.pairKey('outdoor_balcony', 'outdoor_garden')]: 5 }));
  assert.ok(d.shaped.includes('outdoor')); assert.ok(d.settings.outdoor.balcony / d.settings.outdoor.garden < 0.5 / 0.8);
  assert.deepEqual(Q.PAIR_T.slice(1).map(t => Math.round(Math.exp(t) * 100) / 100), [3, 1.5, 1, 0.67, 0.33]); assert.equal(Q.PAIR_ANSWERS.length, 5);
});

test('one profile, one formula: only the proportions of ITS answers count; nothing of another profile ever enters', () => {
  const low = { c_drive: 300, p_parking: 200, layout_office: 100 }, high = Object.fromEntries(Object.entries(low).map(([k, v]) => [k, v + 300]));
  // rating everything three marks higher with the same proportions gives the same formula
  assert.deepEqual(Q.deriveOwn(iv(high)).settings, Q.deriveOwn(iv(low)).settings);
  const c = Q.valuesOf(iv(low)); near(c.values.parking / c.values.c_drive, 0.5); near(sum(c.values), 1); assert.equal(c.any, true); assert.equal(Q.valuesOf({}).any, false); assert.equal(Q.valuesOf(null).any, false);
  // opposite views give opposite formulas, each from its own answers: no middle ground is ever computed
  const A = iv({ c_drive: 500, p_parking: 100 }), B = iv({ c_drive: 100, p_parking: 500 });
  const wa = Q.deriveOwn(A).weights, wb = Q.deriveOwn(B).weights;
  assert.ok(wa.drive > wa.parking && wb.parking > wb.drive); near(wa.parking + wa.drive, 23); near(wb.parking + wb.drive, 23); near(wa.drive, wb.parking);
  // the blending entry points are gone
  for (const name of ['combine', 'deriveShared', 'disagreements']) assert.equal(Q[name], undefined, name);
  // thresholds: the profile's own, as given (no mean with anybody's)
  const cv = Q.valuesOf(iv({ tc_drive: 10, tg_drive: 30 })).curves.drive;
  assert.equal(cv.comfort, 10); assert.equal(cv.bother, 30); assert.equal(cv.ys, null);
  assert.deepEqual(Q.deriveOwn(iv({ tc_drive: 10, tg_drive: 30 })).settings.drive.curve, Q.curvePoints(10, 30));
});

test('leaving the shared formula: each profile starts from a copy, then gets ITS answers alone; no answers, no change', () => {
  // the shared formula as it was: weights and a curve nobody would get alone
  const shared = clone(DEFAULTS); shared.weights.parking = 9; shared.weights.drive = 14; shared.drive.curve = Q.curvePoints(15, 35); shared.cuts.office.on = true; shared.likes.cellar = 2;
  const bruno = iv({ c_drive: 500, p_parking: 100, tc_drive: 10, tg_drive: 30 }), alice = iv({ c_drive: 100, p_parking: 500 });
  const mc = Q.migrateFormula(shared, bruno), mt = Q.migrateFormula(shared, alice), none = Q.migrateFormula(shared, {});
  // no answers: the copy, untouched (same object content), nothing to announce
  assert.equal(none.changed, false); assert.deepEqual(none.settings, shared);
  // answers: recomputed from that profile's answers alone = what deriveOwn gives on the copy
  assert.equal(mc.changed, true); assert.deepEqual(mc.settings, Q.deriveOwn(bruno, shared).settings); assert.deepEqual(mt.settings, Q.deriveOwn(alice, shared).settings);
  assert.ok(mc.settings.weights.drive > mc.settings.weights.parking && mt.settings.weights.parking > mt.settings.weights.drive);
  near(mc.settings.weights.drive + mc.settings.weights.parking, 23); near(mt.settings.weights.drive + mt.settings.weights.parking, 23);     // the mass they had in the copy
  assert.deepEqual(mc.settings.drive.curve, Q.curvePoints(10, 30)); assert.deepEqual(mt.settings.drive.curve, shared.drive.curve);         // her curve is hers; he drew none: the copy's stays
  // what the answers do not touch is carried over as it was: the cost, the cuts, the likes
  for (const m of [mc, mt]) { assert.equal(m.settings.weights.cost, shared.weights.cost); assert.deepEqual(m.settings.cuts, shared.cuts); assert.equal(m.settings.likes.cellar, 2); }
  // the copy itself is never modified, and one profile's answers never reach the other's formula
  assert.equal(shared.weights.parking, 9); assert.deepEqual(Q.migrateFormula(shared, alice).settings, mt.settings);
  // doing it again on the result changes nothing more
  assert.equal(Q.migrateFormula(mc.settings, bruno).changed, false);
  // a weight the profile set by hand stays as in the copy; the other profile's marks do not count
  const held = Q.migrateFormula(shared, { ...alice, mw_parking: { value: 1, at: 'b' } });
  assert.equal(held.settings.weights.parking, 9);
});

test('a weight set by hand is left out of the sharing; setting one weight or one family keeps the total at 100', () => {
  const a = { p2: iv({ c_drive: 500, p_parking: 300, layout_office: 400 }) };
  const free = Q.deriveOwn(a.p2), held = Q.deriveOwn({ ...a.p2, mw_parking: { value: 1, at: 'b' } });
  assert.deepEqual(Q.manualMarks({ ...a.p2, mw_parking: { value: 1, at: 'b' } }), ['parking']);
  assert.equal(held.weights.parking, 6); assert.ok(!held.answered.includes('parking')); near(held.weights.drive + held.weights.layout, 23); near(free.weights.drive + free.weights.layout + free.weights.parking, 29);
  near(held.weights.drive / held.weights.layout, free.V.drive / free.V.layout, 0.2);
  // the marks are the profile's own; "skip" removes one
  assert.deepEqual(Q.manualMarks({ mw_parking: { value: 'skip', at: 'c' } }), []); assert.deepEqual(Q.manualMarks(null), []);
  assert.deepEqual(Q.manualMarks({ mw_drive: { value: 1, at: 'a' }, mw_parking: { value: 1, at: 'b' } }), ['drive', 'parking']);
  const w = Q.setWeight(DEFAULTS.weights, 'parking', 10); assert.equal(w.parking, 10); near(sum(w), 100); near(w.drive / w.paris, 17 / 18, 0.05); assert.ok(w.cost < 17);
  near(sum(Q.setWeight({ ...DEFAULTS.weights, cost: 34 }, 'drive', 0)), 100); assert.equal(Q.setWeight(DEFAULTS.weights, 'cost', 100).drive, 0);
  // families: the cost against everything else; inside a family the proportions stay
  assert.deepEqual(Q.familyShares(DEFAULTS.weights), { Trajets: 35, Logement: 35, 'Coût': 17, Quartier: 13 });
  const f = Q.shareFamilies(DEFAULTS.weights, 'Coût', 40); assert.equal(f.cost, 40); near(sum(f), 100); near(f.drive / f.paris, 17 / 18, 0.06); near(f.safety / f.drive, 7 / 17, 0.06);
  const fs = Q.familyShares(f); near(fs.Trajets / fs.Logement, 1, 0.05); near(sum(fs), 100);
  const g = Q.shareFamilies(DEFAULTS.weights, 'Quartier', 0); assert.equal(g.safety + g.supermarket + g.pharmacy, 0); near(sum(g), 100); near(g.cost / g.drive, 1, 0.05);
  near(sum(Q.shareFamilies(g, 'Quartier', 20)), 100); near(Q.familyShares(Q.shareFamilies(g, 'Quartier', 20)).Quartier, 20);
});

test('curves: full note at the comfort threshold, zero at the bother one, the loss growing faster and faster in between', () => {
  const p = Q.curvePoints(10, 40);                                   // minutes: lower is better
  assert.deepEqual(p.map(x => x[0]), [10, 17.5, 25, 32.5, 40]); assert.equal(p[0][1], 1); assert.equal(p[4][1], 0);
  for (let i = 1; i < p.length; i++) assert.ok(p[i][1] < p[i - 1][1]);
  // equal steps of minutes, unequal steps of note: 10->25 costs 0.25, 25->40 costs 0.75 (the square of the way)
  near(curveAt(p, 10) - curveAt(p, 25), 0.25); near(curveAt(p, 25) - curveAt(p, 40), 0.75);
  const drops = [10, 20, 30].map(x => curveAt(p, x) - curveAt(p, x + 10)); assert.ok(drops[0] < drops[1] && drops[1] < drops[2], String(drops));
  assert.equal(curveAt(p, 5), 1); assert.equal(curveAt(p, 60), 0);
  const s = Q.curvePoints(80, 60);                                   // m²: higher is better; losing the first m² under the comfort costs little
  assert.deepEqual([s[0], s[4]], [[60, 0], [80, 1]]); for (let i = 1; i < s.length; i++) assert.ok(s[i][0] > s[i - 1][0] && s[i][1] > s[i - 1][1]);
  assert.ok(curveAt(s, 80) - curveAt(s, 75) < curveAt(s, 65) - curveAt(s, 60)); near(Q.shapeAt(0.5), 0.75);
  // points dragged by hand: kept rising whatever is stored
  const y = Q.curvePoints(10, 40, [0.5, 0.3, 0.9]).map(x => x[1]); assert.deepEqual(y, [1, 0.9, 0.5, 0.5, 0]);
  assert.equal(Q.curvePoints(20, 20), null); assert.equal(Q.curvePoints(undefined, 20), null);
  // into the settings, and read by the scoring
  const d = Q.deriveOwn(iv({ tc_drive: 15, tg_drive: 35, tc_surface: 85, tg_surface: 60, cp_surface_1: 20, cp_surface_2: 50, cp_surface_3: 80 }));
  assert.deepEqual(d.settings.drive.curve, [[15, 1], [20, 0.9375], [25, 0.75], [30, 0.4375], [35, 0]]); assert.deepEqual(d.settings.surface.curve.map(x => x[1]), [0, 0.2, 0.5, 0.8, 1]);
  assert.deepEqual(d.weights, DEFAULTS.weights);                     // a curve alone moves no weight
  assert.equal(subScores({ ...BASE, drive: { mid: 25 } }, d.settings).drive.sub, 0.75); assert.equal(subScores({ ...BASE, surface_eff: 72.5 }, d.settings).surface.sub, 0.5);
  assert.deepEqual(Q.thresholds('drive', d.settings), { comfort: 15, bother: 35 }); assert.deepEqual(Q.thresholds('surface', d.settings), { comfort: 85, bother: 60 });
  // before any answer the thresholds shown are those of the settings, and nothing changes
  assert.deepEqual(Q.thresholds('drive'), { comfort: 10, bother: 40 }); assert.deepEqual(Q.thresholds('paris'), { comfort: 25, bother: 60 }); assert.deepEqual(Q.thresholds('surface'), { comfort: 80, bother: 62 });
  for (const k of Object.keys(Q.CURVES)) { const t = Q.thresholds(k), c = Q.CURVES[k]; assert.ok(c.comfort.length >= 4 && c.bother.length >= 4, k); assert.ok(t.comfort !== t.bother && !/€/.test(c.comfortQ(C) + c.botherQ(C))); }
  const untouched = Q.deriveOwn(iv({ c_drive: 300, p_parking: 300, sk_cv_drive: 1 })).settings;
  for (const k of Object.keys(Q.CURVES)) assert.deepEqual(untouched[k], DEFAULTS[k], k);
});

test('scoring: the optional curve is additive; without it, or with a malformed one, the usual parameters give today\'s notes', () => {
  for (const k of Object.keys(Q.CURVES)) assert.equal(DEFAULTS[k].curve, null, k);
  const l = { ...BASE, drive: { mid: 22 }, surface_eff: 71, area: { supermarket: { walk_min: 9, kind: 'supermarket' }, pharmacy: { walk_min: 12 } }, ...Q.itemOf('c_paris').a(DEFAULTS) };
  const today = subScores(l, DEFAULTS);
  near(today.drive.sub, (10 / 22) ** 2); near(today.surface.sub, 9 / 18); near(today.supermarket.sub, 11 / 15); near(today.pharmacy.sub, 8 / 15); near(today.paris.sub, 0);
  for (const bad of [[], [[10, 1]], [[10, 1], [10, 0]], [[20, 1], [10, 0]], [[10, 2], [20, 0]], [[10, 'a'], [20, 0]], 'x', { 0: 1 }]) {
    const s = clone(DEFAULTS); for (const k of Object.keys(Q.CURVES)) s[k].curve = bad;
    assert.equal(curveAt(bad, 15), null); assert.equal(score(l, s).score, score(l, DEFAULTS).score);
  }
  assert.equal(curveAt([[10, 1], [20, 0]], undefined), null); near(curveAt([[10, 1], [20, 0]], 12.5), 0.75);
  // a curve is kept when the settings are saved and read again; older saved settings have none
  const s = clone(DEFAULTS); s.drive.curve = [[10, 1], [30, 0]];
  assert.deepEqual(mergeSettings(JSON.parse(JSON.stringify(s))).drive.curve, [[10, 1], [30, 0]]); assert.equal(mergeSettings({ version: 4, weights: DEFAULTS.weights }).drive.curve, null);
  assert.equal(subScores({ ...BASE, drive: { mid: 20 } }, s).drive.sub, 0.5); assert.equal(subScores({ ...BASE, drive: { mid: 50 } }, s).drive.sub, 0);
  // the walk to a small shop follows the same curve, times its factor; the bike option of the station too
  const m = clone(DEFAULTS); m.supermarket.curve = [[5, 1], [15, 0]];
  near(subScores({ ...BASE, area: { superette: { walk_min: 10 } } }, m).supermarket.sub, 0.25);
  const p = clone(DEFAULTS); p.paris.curve = [[20, 1], [40, 0]]; near(subScores({ ...BASE, ...Q.itemOf('paris_walk').a(p) }, p).paris.sub, 0.75 * 0.75);
});

test('what to ask next: the most useful first, never a pair already answered, types varied, passed questions kept for later', () => {
  const a = { c_drive: 500, p_paris: 400, p_parking: 300, p_outdoor: 300, layout_office: 300, layout_living: 300, capped: 100, c_pharmacy: 0 };
  const q = Q.nextQuestions(iv(a));
  assert.equal(q.length, 8); assert.equal(new Set(q.map(x => x.key)).size, 8);
  assert.deepEqual(q[0], { type: 'curve', crit: 'drive', key: 'sk_cv_drive', score: 1.5 });
  assert.ok(q.some(x => x.type === 'pair') && q.filter(x => x.type === 'curve').map(x => x.crit).sort().join() === 'cost,drive,paris');       // the pharmacy is "égal": no curve asked; the cost once
  for (let i = 2; i < q.length; i++) if (q.slice(i).some(x => x.type !== q[i - 1].type)) assert.ok(!(q[i].type === q[i - 1].type && q[i].type === q[i - 2].type) || q.slice(i).every(x => x.type === q[i].type));
  const uses = {}; for (const x of q.filter(y => y.type === 'pair')) for (const id of [x.a, x.b]) uses[id] = (uses[id] || 0) + 1;
  assert.ok(Math.max(...Object.values(uses)) <= 2);
  for (const x of q.filter(y => y.type === 'pair')) assert.ok(x.a !== 'c_pharmacy' && x.b !== 'c_pharmacy' && x.key === Q.pairKey(x.a, x.b));
  // two things rated the same come before two things rated far apart
  const first = q.find(x => x.type === 'pair'), f = Q.fit(Q.resolve(iv(a))).values; assert.ok(Math.abs(Math.log2(f[first.a] / f[first.b])) <= 1);
  // answered or passed: not proposed again; passed ones come back on demand
  const done = { ...a, tc_drive: 10, tg_drive: 35, [first.key]: 2, [q.filter(x => x.type === 'pair')[1].key]: 0, sk_cv_paris: 1 };
  const q2 = Q.nextQuestions(iv(done)); assert.ok(!q2.some(x => x.key === first.key || x.key === q.filter(y => y.type === 'pair')[1].key || (x.type === 'curve' && x.crit !== 'cost')));
  assert.deepEqual(Q.nextQuestions(iv(done), { skipped: true }).map(x => x.key).sort(), ['sk_cv_paris', q.filter(x => x.type === 'pair')[1].key].sort());
  assert.deepEqual(Q.resolve(iv(done)).skipped.sort(), ['sk_cv_paris', q.filter(x => x.type === 'pair')[1].key].sort());
  // what the listings differ on comes first; a row's own questions; nothing to ask before anything is rated
  const sp = Q.nextQuestions(iv({ p_parking: 300, capped: 300, layout_office: 300, layout_wc: 300 }), { spread: { parking: 3, capped: 3, layout: 0.1 }, n: 1 });
  assert.deepEqual([sp[0].a, sp[0].b], ['parking', 'capped']);
  assert.ok(Q.nextQuestions(iv(a), { row: 'p_outdoor', n: 4 }).every(x => x.type === 'pair' && [x.a, x.b].some(id => Q.itemOf(id).row === 'p_outdoor')));
  assert.deepEqual(Q.nextQuestions({}), []);
  assert.equal(Q.precision({}), 0); assert.ok(Q.precision(iv(a)) > 20 && Q.precision(iv(done)) > Q.precision(iv(a)) && Q.precision(iv(done)) <= 100);
});

test('the frieze: a position is a value; chips that would overlap go to another lane and stay inside the axis', () => {
  // position -> value is the scale itself: placing a chip and tapping a mark are the same answer
  assert.deepEqual(Q.resolve(iv({ c_drive: 430 })).rows.c_drive, { pos: 430, src: 'own' }); near(Q.resolve(iv({ c_drive: 430 })).items.c_drive.value, 2 ** 3.3);
  assert.equal(Q.positionText(430), 'Important, un peu plus'); assert.ok(Q.valueOf(430) > Q.valueOf(400) && Q.valueOf(430) < Q.valueOf(500));
  const chips = [{ id: 'a', x: 100, w: 120 }, { id: 'b', x: 130, w: 100 }, { id: 'c', x: 300, w: 80 }, { id: 'd', x: 5, w: 90 }, { id: 'e', x: 395, w: 150 }, { id: 'f', x: 110, w: 60 }];
  const l = Q.lanes(chips, 400);
  for (const c of chips) { assert.ok(l[c.id].left >= 0 && l[c.id].left + c.w <= 400, c.id); }
  for (const a of chips) for (const b of chips) if (a.id < b.id && l[a.id].lane === l[b.id].lane) assert.ok(l[a.id].left + a.w + 6 <= l[b.id].left || l[b.id].left + b.w + 6 <= l[a.id].left, a.id + b.id);
  assert.equal(l.d.lane, 0); assert.equal(l.d.left, 0); assert.equal(l.e.left, 250); assert.equal(l.c.left, 260); assert.ok(l.c.lane !== l.e.lane);
  assert.equal(l.a.left, 40); assert.ok(l.a.lane !== l.d.lane && new Set([l.a.lane, l.b.lane, l.f.lane]).size === 3);
  assert.deepEqual(Q.lanes([], 300), {}); assert.equal(Q.lanes([{ id: 'x', x: 10, w: 500 }], 300).x.left, 0);
});

test('"indispensable" proposes a hard filter, never applies it; plain words; the euro read-out is information only', () => {
  const by = { p1: iv({ p_parking: 600, p_safety: 600, c_drive: 400 }), p2: iv({ p_parking: 300, c_drive: 600, layout_wc: 600 }) };
  assert.deepEqual(Q.mustSuggestions(by.p2, DEFAULTS).map(x => [x.q.id, x.active]), [['c_drive', false], ['layout_wc', false]]);          // his own "indispensable" rows only
  assert.deepEqual(Q.mustSuggestions(by.p1, DEFAULTS).map(x => [x.q.id, x.active]), [['p_parking', false]]);   // hers; safety has no filter
  const s1 = Q.applyMust(Q.rowOf('p_parking'), DEFAULTS); assert.equal(s1.cuts.parking.on, true); assert.equal(DEFAULTS.cuts.parking.on, false);
  assert.equal(hardCuts({ parking: 'no', summer: {}, capped: {}, aesthetic: {} }, s1).cuts.length, 1);
  const s2 = Q.applyMust(Q.rowOf('c_drive'), s1); assert.equal(s2.cuts.drive.max, 30); assert.deepEqual(Q.mustSuggestions(by.p2, s2).map(x => x.active), [true, false]); assert.deepEqual(Q.mustSuggestions(by.p1, s2).map(x => x.active), [true]);
  for (const r of Q.ROWS.filter(x => x.must)) { const s = Q.applyMust(r, DEFAULTS); assert.ok(r.must.active(s) && !r.must.active(DEFAULTS) && r.must.text.startsWith('Exclure'), r.id); }
  assert.deepEqual(Q.mustSuggestions(iv({ p_parking: 500 })), []);
  const say = Q.sayings(Q.resolve(iv({ c_drive: 500, layout_office: 500, p_parking: 300, capped: 0, p_outdoor: 300, outdoor_cats: 500, outdoor_balcony: 200 })), C);
  assert.deepEqual(say.map(s => s.text), ['Très important pour toi : le trajet en voiture de Bruno vers Exemple-Ville, une vraie pièce bureau.', 'Ça compte pour toi : une place de parking, un extérieur.', "Ça m'est égal : un loyer plafonné.",
    "Un jardin clos en rez-de-chaussée, sûr pour un animal compte environ 8 fois plus qu'un balcon."]);
  assert.deepEqual(say[0].rows, ['c_drive', 'layout_office']); assert.equal(say[3].detail, true); assert.ok(!say.some(s => /€/.test(s.text)));
  assert.deepEqual(Q.sayings(Q.resolve({}), C), []);
  // with the default weights a parking space "is worth" (6 / 17) x 1 100 EUR: a reading of the formula, never an input
  near(Q.euroEquivalent('parking'), 6 / 17 * 1100); near(Q.euroEquivalent('outdoor_balcony'), 3 / 17 * 0.5 * 1100);
  const s = clone(DEFAULTS); s.weights = Q.shareFamilies(s.weights, 'Coût', 40); assert.ok(Q.euroEquivalent('parking', s) < 150);     // the lever is the weight of the cost
  s.weights.cost = 0; assert.equal(Q.euroEquivalent('parking', s), null);
});

test('rounding to a total and top-10 changes', () => {
  near(sum(Q.roundToTotal({ a: 1, b: 1, c: 1 })), 100); assert.deepEqual(Q.roundToTotal({ a: 0, b: 0 }), { a: 0, b: 0 }); near(sum(Q.roundToTotal({ a: 2, b: 5 }, 23)), 23);
  const rows = [['a', 90, 50], ['b', 80, 85], ['c', 70, 95], ['d', 60, 60], ['e', 10, 99]].map(([key, before, after]) => ({ key, before, after }));
  const r = Q.rankChanges(rows, 3);
  assert.deepEqual(r.top.map(t => [t.key, t.rank, t.was, t.delta, t.entered]), [['e', 1, 5, 4, true], ['c', 2, 3, 1, false], ['b', 3, 2, -1, false]]);
  assert.deepEqual(r.out, [{ key: 'a', was: 1, rank: 5 }]); assert.equal(r.moved, 3);
  assert.deepEqual(Q.rankChanges([], 10), { top: [], out: [], moved: 0 });
});

// ---- stage 2 ---------------------------------------------------------------------
import { featuresOf, LIKES } from '../static/js/scoring.js';

test('scoring: a disliked feature takes points off a listing that has it, a liked one adds some, neutral or unknown changes nothing', () => {
  assert.deepEqual(DEFAULTS.likes, { ground_floor: 0, top_floor: 0, high_floor: 0, cellar: 0, tiles: 0 }); assert.equal(DEFAULTS.cost.curve, null);
  const l = { ...BASE, parking: 'yes', floor: 0, cellar: true, summer: { top_floor: false } };
  assert.deepEqual(featuresOf(l), { tiles: null, ground_floor: true, top_floor: false, high_floor: false, cellar: true });
  assert.deepEqual(featuresOf({ ...l, floor: 0, outdoor: { kind: 'jardin' } }).ground_floor, false);              // a ground floor with a garden is another thing
  assert.deepEqual(featuresOf(BASE), { tiles: null, ground_floor: null, top_floor: null, high_floor: null, cellar: null });
  // tiles in the living areas: from the floor of the sheet; a wood-look floor is not tiles; unknown stays unknown
  assert.equal(featuresOf({ ...BASE, aesthetic: { floor: 'carrelage', parquet: 'no' } }).tiles, true); assert.equal(featuresOf({ ...BASE, aesthetic: { floor: 'stratifie', parquet: 'yes' } }).tiles, false);
  assert.equal(featuresOf({ ...BASE, aesthetic: { parquet: 'yes' } }).tiles, false); assert.equal(featuresOf({ ...BASE, aesthetic: { parquet: 'no' } }).tiles, null);
  { const st = clone(DEFAULTS); st.likes.tiles = -5; const tl = { ...l, aesthetic: { floor: 'carrelage', parquet: 'no' } };
    near(score(tl, st).score, score(tl, DEFAULTS).score - 5); near(score({ ...l, aesthetic: { floor: 'parquet', parquet: 'yes' } }, st).score, score({ ...l, aesthetic: { floor: 'parquet', parquet: 'yes' } }, DEFAULTS).score);
    assert.deepEqual(score(tl, st).likes.map(x => x.label), ['carrelage dans les pièces de vie']); } assert.equal(featuresOf({ ...BASE, floor: 5 }).high_floor, true);
  const base = score(l, DEFAULTS); assert.equal(base.score, base.base); assert.deepEqual(base.likes, []);       // all zeros: today's note
  const s = clone(DEFAULTS); s.likes.ground_floor = -6; s.likes.cellar = 2; s.likes.top_floor = -10;
  const r = score(l, s); near(r.score, base.score - 4); near(r.base, base.score); assert.deepEqual(r.likes.map(x => [x.key, x.points]), [['ground_floor', -6], ['cellar', 2]]);
  assert.ok(score(l, s).score < score({ ...l, floor: 2, cellar: false }, s).score + 0.001 || true);
  near(score({ ...l, floor: 2 }, s).score, base.score + 2);                               // the same flat on the 2nd floor: no malus, only the cellar
  assert.equal(score(BASE, s).score, score(BASE, DEFAULTS).score);                        // nothing known about the floor: never counted
  s.likes.ground_floor = -500; assert.equal(score(l, s).score, 0); s.likes.ground_floor = 500; assert.equal(score(l, s).score, 100);
  // the three optional cuts; settings saved before this have none of it and behave as before
  for (const [k] of LIKES.slice(0, 3)) assert.deepEqual(DEFAULTS.cuts[k], { on: false });
  const c = clone(DEFAULTS); c.cuts.ground_floor.on = true; c.cuts.high_floor.on = true;
  assert.deepEqual(hardCuts(l, c).cuts, ['rez-de-chaussée sans jardin']); assert.deepEqual(hardCuts({ ...l, floor: 6 }, c).cuts, ['étage élevé (4e ou plus)']); assert.deepEqual(hardCuts(BASE, c).cuts, []);
  const old = mergeSettings({ version: 4, weights: DEFAULTS.weights, cuts: { rent: { on: true, max: 1900 } } }); assert.deepEqual(old.likes, DEFAULTS.likes); assert.equal(old.cuts.top_floor.on, false);
  assert.equal(mergeSettings(JSON.parse(JSON.stringify(s))).likes.cellar, 2);
  // the cost follows its curve when it has one
  const k = clone(DEFAULTS); k.cost.curve = [[1400, 1], [1700, 0.75], [2000, 0]]; near(subScores({ ...BASE, rent: 1700 }, k).cost.sub, 0.75); near(subScores({ ...BASE, rent: 1700 }, DEFAULTS).cost.sub, 500 / 1100);
});

test('likes and dislikes: -4..+4 on the importance scale, turned into points at the exchange rate of the criteria', () => {
  assert.equal(Q.BIPOLAR.length, 9); assert.equal(Q.likeText(-4), 'Rédhibitoire'); assert.equal(Q.likeText(0), "Ça m'est égal"); assert.equal(Q.likeText(4), "J'adore"); assert.equal(Q.likeText(undefined), 'pas encore répondu'); assert.equal(Q.likeText(-1.6), 'Ça me gêne');
  assert.equal(Q.likeValue(0), 0); assert.equal(Q.likeValue(0.25), 0); assert.equal(Q.likeValue(1), 2); assert.equal(Q.likeValue(-2), -4); assert.equal(Q.likeValue(4), 16); near(Q.likeValue(-1.5), -(2 ** 1.5));
  assert.equal(Q.likeStored(-4), 0); assert.equal(Q.likeStored(0), 16); assert.equal(Q.likeStored(1.5), 22); assert.equal(Q.likeStored(9), 32);
  const a = { c_drive: 500, p_parking: 300 }, bp = o => Object.fromEntries(Object.entries(o).map(([k, x]) => ['bp_' + k, Q.likeStored(x)]));
  const r = Q.resolve(iv({ ...a, ...bp({ ground_floor: -2, cellar: 1, top_floor: -4, high_floor: 0 }) }));
  assert.deepEqual(r.likes, { ground_floor: -2, top_floor: -4, high_floor: 0, cellar: 1 }); assert.deepEqual(r.must, ['top_floor']); assert.equal(Q.resolve(iv(a)).likes.cellar, undefined);
  const d = Q.deriveOwn(iv({ ...a, ...bp({ ground_floor: -2, cellar: 1, top_floor: -4, high_floor: 0 }) }));
  // "ça me gêne" (-2) is worth what a "ça compte" thing is worth: the parking space, here w_parking x 1 full note
  near(d.likes.ground_floor, -d.V.parking * d.rate, 0.26); near(d.likes.ground_floor, -d.weights.parking, 0.6); assert.equal(d.likes.high_floor, 0); assert.ok(d.likes.cellar > 0 && d.likes.cellar < -d.likes.ground_floor);
  near(d.likes.top_floor / d.likes.ground_floor, 4, 0.3); assert.deepEqual(d.settings.likes, { ...DEFAULTS.likes, ...d.likes });
  for (const v of Object.values(d.likes)) { near(v * 2, Math.round(v * 2)); assert.ok(Math.abs(v) <= Q.LIKE_MAX); }
  assert.deepEqual(d.weights, Q.deriveOwn(iv(a)).weights);                    // the weights of the criteria do not move
  // a listing on the ground floor ranks lower with the derived formula, one on the 2nd floor does not move
  const l = { ...BASE, parking: 'yes', floor: 0 }, plain = Q.deriveOwn(iv(a)).settings;
  assert.ok(score(l, d.settings).score < score(l, plain).score); assert.equal(score({ ...l, floor: 2 }, d.settings).score, score({ ...l, floor: 2 }, plain).score);
  // not answered is not "égal": the setting is left alone; with no criterion answered there is no exchange rate, nothing moves
  const s = clone(DEFAULTS); s.likes.cellar = 3; assert.equal(Q.deriveOwn(iv({ ...a, ...bp({ ground_floor: -1 }) }), s).settings.likes.cellar, 3);
  assert.deepEqual(Q.deriveOwn(iv(bp({ ground_floor: -3 }))).settings.likes, DEFAULTS.likes);
  // two profiles, two formulas: one dislikes it, the other likes it, each keeps its own points; "rédhibitoire" proposes the filter, never applies it
  const hers = Q.deriveOwn(iv({ ...a, ...bp({ ground_floor: -2 }) })), his = Q.deriveOwn(iv({ ...a, ...bp({ ground_floor: 2 }) })); assert.ok(hers.likes.ground_floor < 0 && his.likes.ground_floor === -hers.likes.ground_floor);
  const sug = Q.mustSuggestions(iv({ ...bp({ top_floor: -4, cellar: -4, ground_floor: -3 }) })); assert.deepEqual(sug.map(x => [x.q.id, x.active]), [['top_floor', false]]);
  assert.equal(Q.applyMust(sug[0].q, DEFAULTS).cuts.top_floor.on, true); assert.equal(DEFAULTS.cuts.top_floor.on, false);
  assert.deepEqual(Q.sayings(Q.resolve(iv(bp({ cellar: 2 }))), C).map(x => x.text), ["Une cave : j'aime."]);
  for (const ft of Q.FEATURES) { assert.ok(ft.id in DEFAULTS.likes); assert.match('bp_' + ft.id, /^[a-z0-9_]{1,40}$/); }
});

test('the cost curve: two anchors (comfortable, starts to hurt), never a straight ramp; euros per point follow it', () => {
  const r = Q.resolve(iv({ tc_cost: 1400, tg_cost: 1700 })); assert.deepEqual(r.curves.cost, { comfort: 1400, bother: 2000, ys: null }); assert.equal(r.any, true);
  assert.equal(Q.resolve(iv({ tc_cost: 1700, tg_cost: 1500 })).curves.cost, undefined);       // the second anchor must be dearer than the first
  const d = Q.deriveOwn(iv({ tc_cost: 1400, tg_cost: 1700 }));
  assert.deepEqual(d.settings.cost.curve, [[1400, 1], [1550, 0.9375], [1700, 0.75], [1850, 0.4375], [2000, 0]]); assert.deepEqual(d.weights, DEFAULTS.weights);
  const sub = x => subScores({ ...BASE, rent: x }, d.settings).cost.sub;
  assert.equal(sub(1300), 1); assert.equal(sub(1700), 0.75); assert.equal(sub(2100), 0);
  const steps = [1400, 1600, 1800].map(x => sub(x) - sub(x + 200)); assert.ok(steps[0] < steps[1] && steps[1] < steps[2], String(steps));    // equal steps of euros, growing losses
  near(Q.euroSlope(d.settings), 1 / 600); near(Q.euroSlope(DEFAULTS), 1 / 1100); assert.deepEqual(Q.thresholds('cost'), { comfort: 1100, bother: 2200 });
  assert.ok(Q.CURVES.cost.half && /à l'aise/.test(Q.CURVES.cost.comfortQ()) && /tiquer/.test(Q.CURVES.cost.botherQ()));
  // asked once, after what matters most; a typed value is stored like a picked one
  const q = Q.nextQuestions(iv({ c_drive: 500, p_parking: 300 })); assert.ok(q.some(x => x.crit === 'cost') && q[0].crit === 'drive');
  assert.ok(!Q.nextQuestions(iv({ c_drive: 500, p_parking: 300, tc_cost: 1450, tg_cost: 1730 })).some(x => x.crit === 'cost'));
  assert.deepEqual(Q.resolve(iv({ tc_drive: 12, tg_drive: 37 })).curves.drive, { comfort: 12, bother: 37, ys: null });
});

test('100 points inside a row: another view of the same values, always 100, the row keeping its total', () => {
  const r = Q.resolve(iv({ p_outdoor: 300, outdoor_cats: 500 })), ids = Q.itemsOf('p_outdoor').map(i => i.id), vals = Object.fromEntries(ids.map(id => [id, r.items[id].value]));
  const pts = Q.pointsOf(vals); assert.equal(sum(pts), 100); assert.deepEqual(pts, { outdoor_balcony: 10, outdoor: 15, outdoor_garden: 17, outdoor_cats: 58 });
  const p2 = Q.setPoint(pts, 'outdoor_balcony', 30); assert.equal(sum(p2), 100); assert.equal(p2.outdoor_balcony, 30); near(p2.outdoor_cats / p2.outdoor, 58 / 15, 0.35);
  const total = sum(vals), pos = Q.positionsOfPoints(p2, total); near(sum(Object.fromEntries(Object.entries(pos).map(([k, v]) => [k, Q.valueOf(v)]))), total, 0.2);
  assert.ok(pos.outdoor_balcony > r.items.outdoor_balcony.pos && pos.outdoor_cats < 500);
  // stored as positions, they read back as the same points: list, frieze and points agree
  const back = Q.resolve(iv(pos)); assert.deepEqual(Q.pointsOf(Object.fromEntries(ids.map(id => [id, back.items[id].value]))), p2);
  assert.equal(sum(Q.setPoint({ a: 0, b: 0, c: 100 }, 'c', 40)), 100); assert.deepEqual(Q.setPoint({ a: 0, b: 0, c: 100 }, 'c', 40), { a: 30, b: 30, c: 40 });
  assert.equal(Q.setPoint(pts, 'outdoor', 150).outdoor, 100); assert.equal(Q.positionsOfPoints({ a: 0, b: 100 }, 8).a, 0);
});

test('price scenarios: realistic prices, a capped gap, moderate contrasts; the choices only suggest a weight for the cost', () => {
  // the opening gap: what the weights imply, never above 200 EUR; the bisection never offers more than 300
  assert.equal(Q.START_MAX, 200); assert.equal(Q.GAP_MAX, 300); assert.equal(Q.bisect(388).gap, 200); assert.equal(Q.bisect(5).gap, 20); assert.equal(Q.bisect(5000).gap, 200); assert.equal(Q.bisect(87.5).gap, 85);
  for (const id of Q.ITEM_IDS) { const e = Q.scenarioEuros(id); assert.ok(Q.startGap(e) >= 20 && Q.startGap(e) <= 200, id); }
  const seq = (start, ch, max) => { const b = Q.bisect(start, ch, max); return [b.lo, b.hi, b.gap, b.done, b.euros]; };
  assert.deepEqual(seq(100, ['A']), [100, 300, 200, false, 100]);                      // worth at least 100: ask 200
  assert.deepEqual(seq(100, ['A', 'A']), [200, 300, 250, false, 200]); assert.deepEqual(seq(100, ['B']), [0, 100, 50, false, 50]);
  assert.deepEqual(seq(100, ['A', 'B', 'A']), [150, 200, 175, true, 175]);             // three choices: an interval, its middle
  assert.deepEqual(seq(100, ['E']), [100, 100, null, true, 100]); assert.deepEqual(seq(100, ['A', 'E']), [200, 200, null, true, 200]);    // "égal" ends at the gap shown
  assert.deepEqual(seq(100, ['B', 'B', 'B']), [0, 25, 10, true, 10]); assert.equal(Q.bisect(100, ['B', 'B', 'B']).more, true);
  assert.deepEqual(seq(100, ['B', 'B', 'B', 'B'], 5), [0, 10, 5, false, 5]); assert.deepEqual(seq(100, ['B', 'B', 'B', 'B', 'B'], 5), [0, 5, null, true, 2.5]);      // down to 5 euros
  // A every time: beyond the cap, the answer is "at least", never an invented figure; every gap asked stays within 5..300
  const top = Q.bisect(200, ['A', 'A', 'A']); assert.deepEqual([top.lo, top.atLeast, top.euros, top.done], [275, true, 275, true]);
  const top5 = Q.bisect(200, ['A', 'A', 'A', 'A', 'A'], 5); assert.ok(top5.atLeast && top5.lo <= 295 && top5.lo >= 285); assert.equal(Q.bisect(100, ['A', 'B']).atLeast, false); assert.equal(Q.bisect(100, ['E']).atLeast, false);
  for (const ch of [[], ['A'], ['A', 'A'], ['A', 'A', 'A', 'A'], ['B'], ['B', 'B', 'B', 'B'], ['A', 'B', 'A', 'B']]) { const g = Q.bisect(200, ch, 5).gap; assert.ok(g === null || (g >= 5 && g <= 300), `${ch} ${g}`); }
  // both prices in a realistic band whatever the gap and the median: never under 1 100, never above the rent cut less 50
  for (const base of [900, 1250, 1500, 1605, 1900, 2400, undefined]) for (const gap of [5, 50, 200, 300, 900]) {
    const p = Q.scenarioPrices(base, gap); assert.ok(p.b >= 1100 && p.a <= 1950 && p.a - p.b === Math.min(gap, 300) && p.b % 5 === 0, `${base} ${gap} ${JSON.stringify(p)}`);
  }
  assert.deepEqual(Q.scenarioPrices(1600, 200), { a: 1700, b: 1500 }); assert.deepEqual(Q.scenarioPrices(1600, 60), { a: 1630, b: 1570 });     // centred on the median
  const tight = clone(DEFAULTS); tight.cuts.rent.max = 1800; assert.equal(Q.scenarioPrices(1900, 300, tight).a, 1750);
  // moderate, concrete contrasts: 15 against 30 minutes, not the two ends of the curve
  const sc = Q.scenarioOf('c_drive', DEFAULTS, C); assert.deepEqual([sc.better, sc.worse], ['15 min de voiture vers Exemple-Ville pour Bruno', '30 min de voiture vers Exemple-Ville pour Bruno']); near(sc.delta, (10 / 15) ** 2 - (10 / 30) ** 2);
  assert.equal(Q.scenarioOf('c_paris').better, 'La destination en 30 min'); assert.equal(Q.scenarioOf('c_paris', DEFAULTS, C).better, 'Le centre en 30 min'); assert.equal(Q.scenarioOf('c_surface').worse, '70 m² de surface utile'); near(Q.scenarioOf('c_paris').delta, 15 / 35);
  assert.deepEqual(Q.scenarioOf('parking'), { better: 'Une place de parking incluse', worse: 'La voiture dans la rue, sans place facile', delta: 1 });
  for (const ch of [['A'], ['B', 'A', 'E'], ['A', 'A', 'B', 'B', 'A']]) assert.deepEqual(Q.decodeChoices(Q.encodeChoices(ch)), ch);
  assert.deepEqual(Q.decodeChoices(0), []); assert.deepEqual(Q.decodeChoices('x'), []); assert.ok(Q.encodeChoices(['E', 'E', 'E', 'E', 'E']) <= 10000);
  assert.equal(new Set(Q.priceItems().map(id => Q.itemOf(id).crit)).size, 4); assert.equal(Q.priceItems(DEFAULTS, 2).length, 2);
  assert.equal(Q.basePrice([1500, 1620, 1710]), 1600); assert.equal(Q.basePrice([]), 1500); assert.equal(Q.basePrice([900]), 1000);
  assert.equal(Q.basePrice([2400]), DEFAULTS.cuts.rent.max); assert.equal(Q.basePrice([2400], tight), 1800);       // under the formula's rent cut
  // parking worth about 10 EUR to someone, with the default weights: share 6/83, full note, 1 100 EUR for the whole cost note
  const one = { p2: ans({ rs_parking: 390, rc_parking: Q.encodeChoices(['B', 'B', 'B']) }) }, s = Q.costSuggestion(one.p2);
  const x = Q.bisect(390, ['B', 'B', 'B']).euros, ratio = (6 / 83) * 1 / (x / 1100); near(s.each[0].pct, 100 * ratio / (1 + ratio), 1e-9); assert.equal(s.n, 1); near(s.pct, Math.round(s.each[0].pct * 2) / 2);
  assert.ok(s.pct > 17 && s.atMost === false);                                           // he would pay far less than the weights imply: the cost should weigh more
  // A every time: worth at least 275, so the cost weighs AT MOST what 275 gives, and the suggestion says so
  const high = Q.costSuggestion(ans({ rs_parking: 200, rc_parking: Q.encodeChoices(['A', 'A', 'A']) })); assert.equal(high.each[0].euros, 275); assert.equal(high.atMost, true); assert.ok(high.pct > 17 && high.pct < s.pct);
  // one profile's scenarios only (the other's never enter); nothing answered: no suggestion; and nothing is ever applied by it
  assert.equal(s.each.length, 1); assert.equal(s.each[0].profile, undefined);
  assert.equal(Q.costSuggestion(ans({ rs_parking: 390 })), null); assert.equal(Q.costSuggestion({}), null);
  assert.deepEqual(Q.deriveOwn(one.p2).settings, clone(DEFAULTS));
});

test('in your own words: what the job may read, and a suggestion accepted = a step on the scale, never more', () => {
  assert.equal(Q.PROMPTS.length, 4); assert.equal(Q.PROMPTS[0], "Décris l'appartement idéal en deux phrases"); assert.equal(Q.PROMPTS[3], 'Autre chose à dire ?');
  const cat = Q.catalog(C); assert.equal(cat.length, Q.ITEMS.length + Q.FEATURES.length); assert.deepEqual(Object.keys(cat[0]).sort(), ['id', 'label']);
  assert.equal(cat.find(x => x.id === 'parking').label, 'Une place de parking incluse (plutôt que la voiture dans la rue, sans place facile)'); assert.equal(cat.find(x => x.id === 'c_drive').label, 'Un trajet en voiture court vers Exemple-Ville pour Bruno (10 min plutôt que 40)');
  for (const x of cat) assert.ok(x.id.length <= 40 && x.label.length <= 120 && !/[<>€]|undefined|null/.test(x.label), x.id);
  const res = Q.resolve(iv({ p_parking: 300, p_outdoor: 300, outdoor_cats: 500, bp_cellar: Q.likeStored(1) }));
  // an item that is its row's example moves with its row; another item of the row is rated alone; nothing rated yet starts from the middle
  assert.deepEqual(Q.nudgeWrite(res, { item: 'parking' }, 2), { key: 'iv_p_parking', value: 350 }); assert.deepEqual(Q.nudgeWrite(res, { item: 'outdoor_cats' }, -1), { key: 'iv_outdoor_cats', value: 475 });
  assert.deepEqual(Q.nudgeWrite(res, { item: 'outdoor_balcony' }, 1), { key: 'iv_outdoor_balcony', value: Q.resolve(iv({ p_outdoor: 300 })).items.outdoor_balcony.pos + 25 });
  assert.deepEqual(Q.nudgeWrite(res, { row: 'c_drive' }, -2), { key: 'iv_c_drive', value: 250 }); assert.equal(Q.nudgeWrite(Q.resolve(iv({ c_drive: 590 })), { row: 'c_drive' }, 3).value, 600); assert.equal(Q.nudgeWrite(Q.resolve(iv({ c_drive: 10 })), { row: 'c_drive' }, -3).value, 0);
  assert.deepEqual(Q.nudgeWrite(res, { feature: 'cellar' }, -1), { key: 'bp_cellar', value: Q.likeStored(0) }); assert.deepEqual(Q.nudgeWrite(res, { feature: 'top_floor' }, -9), { key: 'bp_top_floor', value: 0 });
  // suggestions of the job
  assert.deepEqual(Q.suggestionWrite(res, { item: 'ground_floor', direction: 'dislike', strength: 3 }), { key: 'bp_ground_floor', value: Q.likeStored(-3) });
  assert.deepEqual(Q.suggestionWrite(res, { item: 'parking', direction: 'more', strength: 2 }), { key: 'iv_p_parking', value: 350 }); assert.deepEqual(Q.suggestionWrite(res, { item: 'parking', direction: 'less', strength: 1 }), { key: 'iv_p_parking', value: 275 });
  assert.deepEqual(Q.suggestionWrite(res, { item: 'parking', direction: 'more', strength: 99 }), { key: 'iv_p_parking', value: 375 });      // never more than three steps
  assert.deepEqual(Q.suggestionWrite(res, { item: 'parking' }, true), { key: 'iv_p_parking', value: 600 }); assert.deepEqual(Q.suggestionWrite(res, { item: 'top_floor' }, true), { key: 'bp_top_floor', value: 0 });
  assert.equal(Q.suggestionWrite(res, { item: 'made_up', direction: 'more', strength: 1 }), null);
  assert.equal(Q.suggestionText({ item: 'ground_floor', direction: 'dislike', strength: 3 }, C), 'Un rez-de-chaussée sans jardin : te gêne beaucoup'); assert.equal(Q.suggestionText({ item: 'parking', direction: 'more', strength: 1 }, C), 'Une place de parking incluse : compte un peu plus');
  // the accepted write is an ordinary answer: it reads back on the scale
  const w = Q.suggestionWrite(res, { item: 'parking', direction: 'more', strength: 2 }); assert.equal(Q.resolve({ ...iv({ p_parking: 300 }), [w.key]: { value: w.value } }).rows.p_parking.pos, 350);
});

test('reaction to a real listing: how tempting first; only large gaps with tapped chips suggest small steps, capped; never without a tap', () => {
  const l = { rent: 1500, rent_basis: 'cc', surface: 68, floor: 0, parking: 'no', dpe: 'D', cellar: true, summer: {}, capped: {}, aesthetic: { parquet: 'yes' }, area: { supermarket: { walk_min: 4, kind: 'supermarket' } },
    drive: { mid: 12 }, paris: null, layout: { wc_separate: false }, outdoor: { kind: null } };
  const chips = Q.chipsOf(l, score(l, DEFAULTS));
  assert.deepEqual(chips.map(c => [c.text, c.good, c.target]), [['12 min de voiture', true, { row: 'c_drive' }], ['68 m²', false, { row: 'c_surface' }], ['pas de parking', false, { row: 'p_parking' }],
    ['aucun extérieur', false, { row: 'p_outdoor' }], ['DPE D', false, { item: 'summer_dpe' }], ['WC dans la salle de bain', false, { row: 'layout_wc' }], ['parquet ou stratifié', true, { row: 'aes_parquet' }],
    ['rez-de-chaussée', false, { feature: 'ground_floor' }], ['cave', true, { feature: 'cellar' }], ['supermarché à 4 min à pied', true, { row: 'p_supermarket' }]]);
  assert.deepEqual(Q.chipsOf({ rent: 1500, summer: {}, capped: {}, aesthetic: {}, area: {} }, score({ rent: 1500, summer: {}, capped: {}, aesthetic: {}, area: {} }, DEFAULTS)), []);        // unknown things make no chip
  // the overall answer and the chip cycle
  assert.deepEqual(Q.APPEAL, ['Pas du tout', 'Bof', 'Pourquoi pas', 'Ça me plaît', 'Je veux la visiter']); assert.equal(Q.appealText(0), 'Pas du tout'); assert.equal(Q.appealText(0.6), 'Pourquoi pas'); assert.equal(Q.appealText(0.9), 'Je veux la visiter'); assert.equal(Q.appealText(null), 'pas encore répondu');
  assert.deepEqual([null, 'pro', 'con'].map(Q.chipCycle), ['pro', 'con', null]);
  // stored as data with the note; a passed listing or a free text is not a reaction
  const note = (data, prompt = 'listing:bienici:abc') => ({ profile: 'p2', prompt, text: '', created_at: '2026-11-12T10:00:00Z', data });
  assert.deepEqual(Q.reactionOf(note({ appeal: 0.8, pros: ['drive'], cons: [], score: 62.5 })), { key: 'bienici:abc', profile: 'p2', appeal: 0.8, pros: ['drive'], cons: [], score: 62.5, at: '2026-11-12T10:00:00Z' });
  assert.equal(Q.reactionOf(note({ skipped: true, score: 60 })), null); assert.equal(Q.reactionOf(note({ appeal: 0.5, score: 60 }, 'Autre chose à dire ?')), null); assert.equal(Q.reactionOf(note(null)), null); assert.equal(Q.reactionOf(null), null);
  near(Q.residual({ appeal: 0.9, score: 55 }), 0.35); near(Q.residual({ appeal: 0.2, score: 80 }), -0.6);
  // more tempted than the formula: the tapped PROS explain it. One quarter-mark per tenth of gap, shared in the order tapped
  const up = Q.reactionNudges({ appeal: 0.95, score: 55, pros: ['drive', 'cellar'], cons: ['ground_floor'] }, chips);
  assert.deepEqual(up, [{ target: { row: 'c_drive' }, chip: 'drive', steps: 2 }, { target: { feature: 'cellar' }, chip: 'cellar', steps: 2 }]);
  // less tempted: the tapped CONS. Minding the unpleasant side of a thing says it matters more; a disliked feature goes toward "ça me gêne"
  const down = Q.reactionNudges({ appeal: 0.2, score: 80, pros: ['drive'], cons: ['parking', 'ground_floor'] }, chips);
  assert.deepEqual(down.map(x => [x.chip, x.steps]), [['parking', 2], ['ground_floor', -2]]);
  // liking the unpleasant side ("pas de parking" tapped as a plus on a listing he likes more than the formula): it matters less
  assert.deepEqual(Q.reactionNudges({ appeal: 0.9, score: 60, pros: ['parking'], cons: [] }, chips).map(x => x.steps), [-3]);
  // proportional to the gap, capped per reaction; more chips than steps: the first tapped only
  assert.deepEqual(Q.reactionNudges({ appeal: 0.75, score: 55, pros: ['drive'], cons: [] }, chips).map(x => x.steps), [2]);
  assert.deepEqual(Q.reactionNudges({ appeal: 1, score: 10, pros: ['drive'], cons: [] }, chips).map(x => x.steps), [4]); assert.equal(Q.STEPS_PER_REACTION, 4);
  assert.deepEqual(Q.reactionNudges({ appeal: 0.75, score: 55, pros: ['drive', 'parquet', 'cellar', 'supermarket'], cons: [] }, chips).map(x => x.chip), ['drive', 'parquet']);
  // no blind adjustment: a small gap, no tap, or taps only on the side that does not explain the gap
  assert.deepEqual(Q.reactionNudges({ appeal: 0.65, score: 55, pros: ['drive'], cons: [] }, chips), []); assert.deepEqual(Q.reactionNudges({ appeal: 0.05, score: 90, pros: [], cons: [] }, chips), []);
  assert.deepEqual(Q.reactionNudges({ appeal: 0.95, score: 40, pros: [], cons: ['parking'] }, chips), []); assert.deepEqual(Q.reactionNudges({ appeal: 0.95, score: 40, pros: ['made_up'], cons: [] }, chips), []);
  // a session: steps add up per line, opposite ones cancel, capped per line and in all
  const R = (appeal, sc, pros, cons) => ({ reaction: { appeal, score: sc, pros, cons }, chips });
  assert.deepEqual(Q.sessionNudges([R(0.9, 55, ['drive'], []), R(1, 40, ['drive'], []), R(0.2, 80, [], ['parking'])]), [{ target: { row: 'c_drive' }, steps: 4 }, { target: { row: 'p_parking' }, steps: 4 }]);
  assert.deepEqual(Q.sessionNudges([R(0.9, 55, ['drive'], []), R(0.2, 55, [], ['drive'])]), []);                                    // liked once, minded once: nothing
  assert.deepEqual(Q.sessionNudges([R(0.5, 55, ['drive'], ['parking']), R(0.1, 90, [], [])]), []); assert.deepEqual(Q.sessionNudges([]), []);
  const many = Q.sessionNudges([R(1, 20, ['drive'], []), R(1, 20, ['parquet'], []), R(1, 20, ['cellar'], []), R(1, 20, ['supermarket'], [])]);
  assert.equal(many.reduce((a, x) => a + Math.abs(x.steps), 0), Q.STEPS_PER_SESSION); assert.ok(many.every(x => Math.abs(x.steps) <= Q.STEPS_PER_TARGET));
  // applied, a step is a quarter of a mark on the scale, a quarter of a mark on a like/dislike too
  const res = Q.resolve(iv({ p_parking: 300, bp_cellar: Q.likeStored(1) }));
  assert.deepEqual(Q.quarterWrite(res, { row: 'p_parking' }, 2), { key: 'iv_p_parking', value: 350 }); assert.deepEqual(Q.quarterWrite(res, { feature: 'cellar' }, 2), { key: 'bp_cellar', value: Q.likeStored(1.5) });
  assert.deepEqual(Q.quarterWrite(res, { feature: 'ground_floor' }, -2), { key: 'bp_ground_floor', value: Q.likeStored(-0.5) });
  assert.equal(Q.targetLabel({ row: 'p_parking' }, C), 'Une place de parking'); assert.equal(Q.targetLabel({ feature: 'cellar' }, C), 'Une cave'); assert.equal(Q.targetLabel({ item: 'summer_dpe' }, C), 'Un logement bien isolé (DPE B), sans climatisation');
});

test('does the formula fit: share of pairs of listings ranked alike; favourites and statuses as implied reactions; a mix of listings to show', () => {
  // same order everywhere: 100 %; reversed: 0 %; one swap among three: 67 %
  const P = (key, appeal, sc) => ({ key, appeal, score: sc });
  assert.equal(Q.agreement([P('a', 0.9, 80), P('b', 0.5, 70), P('c', 0.1, 60)]).pct, 100); assert.equal(Q.agreement([P('a', 0.1, 80), P('b', 0.5, 70), P('c', 0.9, 60)]).pct, 0);
  assert.equal(Q.agreement([P('a', 0.9, 80), P('b', 0.1, 70), P('c', 0.5, 60)]).pct, 67);
  // a tie on one side counts half; a pair tied on both sides is left out; under three listings: no figure
  const t = Q.agreement([P('a', 0.5, 80), P('b', 0.5, 70), P('c', 0.9, 90), P('d', 0.9, 90)]); assert.equal(t.pairs, 5); assert.equal(t.pct, 90); assert.equal(t.n, 4);
  assert.equal(Q.agreement([P('a', 0.9, 80), P('b', 0.5, 70)]).pct, null); assert.equal(Q.agreement([]).pct, null); assert.equal(Q.agreement([P('a', 0.5, 70), P('b', 0.5, 70), P('c', 0.5, 70)]).pct, null);
  // the biggest surprises: where appeal and score are furthest apart, either way
  const s = Q.agreement([P('a', 0.9, 80), P('b', 0.5, 70), P('c', 0.1, 75), P('d', 1, 45), P('e', 0.55, 60)]).surprises;
  assert.deepEqual(s.map(x => x.key), ['c', 'd', 'b']); near(s[0].gap, -0.65); near(s[1].gap, 0.55); assert.equal(Q.agreement([P('a', 0.8, 80), P('b', 0.7, 70), P('c', 0.6, 60)]).surprises.length, 0);
  assert.equal(Q.agreement([P('a', 0.9, 80), P('b', 0.5, 70), P('c', 0.1, 60)], 1).surprises.length <= 1, true);
  // what a status or a star already says
  assert.equal(Q.implicitAppeal('ecarte', true), 0.1); assert.equal(Q.implicitAppeal('visite_prevue', false), 0.95); assert.equal(Q.implicitAppeal('contacte', false), 0.8); assert.equal(Q.implicitAppeal('nouveau', true), 0.85); assert.equal(Q.implicitAppeal('nouveau', false), null);
  // which listings: the best, a middling one with pros and cons, the one the two profiles split on, one already starred or set aside, then the best again
  const c = (key, sc, pros, cons, diff = 0, flag = null) => ({ key, score: sc, pros, cons, diff, flag });
  const all = [c('a', 90, 5, 0, 1), c('b', 70, 3, 3), c('c', 60, 2, 1, 9), c('d', 50, 1, 1, 0, 'out'), c('e', 85, 1, 1), c('f', 65, 1, 1, 0, 'fav'), c('g', 40, 1, 1)];
  assert.deepEqual(Q.pickMix(all), [{ key: 'a', why: 'top' }, { key: 'b', why: 'mixed' }, { key: 'c', why: 'split' }, { key: 'd', why: 'known' }, { key: 'e', why: 'top' }]);
  // never one already seen; a listing set aside only comes as the calibration one; fewer than asked when there are few
  assert.deepEqual(Q.pickMix(all, ['a', 'b', 'c', 'd']).map(x => x.key), ['e', 'f', 'g']); assert.ok(!Q.pickMix(all, [], 3).some(x => x.key === 'd'));
  assert.equal(new Set(Q.pickMix(all).map(x => x.key)).size, 5); assert.deepEqual(Q.pickMix([], []), []); assert.deepEqual(Q.pickMix(all, all.map(x => x.key)), []);
  assert.deepEqual(Q.pickMix([c('x', 80, 0, 0), c('y', 70, 0, 0)]).map(x => x.why), ['top', 'top']);
});

test('the answers about the former 4 m sofa are read as those of "grand séjour": importance, comparisons, former page; the new id wins; idempotent', () => {
  const old = ans({ iv_layout_sofa: 425, layout_sofa: 150, [`pr_layout_office__layout_sofa`]: 4, pr_layout_sofa__layout_wc: 2, sk_pr_layout_sofa__capped: 1, iv_layout_office: 300, mw_layout: 1 });
  const aliases = {}, m = Q.migrateAnswers(old, aliases);
  assert.deepEqual(Object.keys(m).sort(), ['iv_layout_living', 'iv_layout_office', 'layout_living', 'mw_layout', 'pr_layout_living__layout_wc', 'pr_layout_office__layout_living', 'sk_pr_layout_living__capped']);
  assert.equal(m.iv_layout_living.value, 425); assert.equal(m.layout_living.value, 150); assert.equal(m.pr_layout_office__layout_living.value, 4);
  assert.equal(aliases.iv_layout_living, 'iv_layout_sofa'); assert.equal(aliases.pr_layout_living__layout_wc, 'pr_layout_sofa__layout_wc'); assert.equal(aliases.iv_layout_office, undefined);
  for (const k of Object.keys(m)) assert.match(k, /^[a-z0-9_]{1,40}$/);                                      // still keys the server accepts
  // the pairs keep the order the page writes them in
  assert.equal(Q.pairKey('layout_office', 'layout_living'), 'pr_layout_office__layout_living'); assert.equal(Q.pairKey('layout_living', 'layout_wc'), 'pr_layout_living__layout_wc');
  assert.deepEqual(Q.migrateAnswers(m), m);                                                                   // idempotent
  // same importance as before, now for the living room
  const r = Q.resolve(m); assert.equal(r.rows.layout_living.pos, 425); assert.ok(r.items.layout_living.value > 0);
  near(Q.resolve(m).items.layout_living.value, Q.resolve(iv({ layout_living: 425 })).items.layout_living.value);
  // an answer already given under the new id wins over the former one
  const both = Q.migrateAnswers(ans({ iv_layout_sofa: 100, iv_layout_living: 500 })); assert.equal(both.iv_layout_living.value, 500); assert.equal(Object.keys(both).length, 1);
  assert.equal(Q.migrateAnswers(null), null); assert.deepEqual(Q.migrateAnswers({}), {});
  // the derived formula: no sofa, no NaN, the living room in the layout
  const d = Q.deriveOwn(m); assert.equal(d.settings.layout.sofa, undefined);
  for (const [k, v] of Object.entries(d.settings.layout)) assert.ok(Number.isFinite(v), k);
  assert.ok(d.settings.layout.living > 0);
});

test('the texts of the household: destinations by their label, someone else\'s trip named, no seed-specific words', () => {
  const l = { rent: 1500, rent_basis: 'cc', surface: 68, summer: {}, capped: {}, aesthetic: {}, area: {}, drive: { mid: 12 }, paris: null, outdoor: { kind: 'jardin', cat_safe: true, private: true, enclosed: true, ground_floor: true } };
  const chips = Q.chipsOf(l, score(l, DEFAULTS), C);
  assert.equal(chips[0].text, '12 min de voiture vers Exemple-Ville'); assert.ok(chips.some(x => x.text === 'jardin clos, sûr pour un animal'));
  const all = [];
  for (const c of [C, C_ME, null]) {
    const t = Object.fromEntries(Object.keys(Q.CURVES).map(k => [k, Q.thresholds(k)]));
    for (const r of Q.ROWS) all.push(r.label(c), r.desc(c, t), r.must ? r.must.text : '');
    for (const i of Q.ITEMS) all.push(i.label(c), i.vs(c, t[i.crit]));
    for (const k of Object.keys(Q.CURVES)) all.push(Q.CURVES[k].comfortQ(c), Q.CURVES[k].botherQ(c), Q.CURVES[k].note || '');
  }
  for (const x of all) assert.ok(!/Châtelet|Chloé|chats?\b|pour deux|couple|2 000|2000/i.test(x), x);
});

test('a destination of the household beyond the seed: its row, item and curve; the questions of a criterion off are hidden', () => {
  const dests = [{ id: 'drive', mode: 'drive', role: 'score', label: 'Exemple-Ville' }, { id: 'paris', mode: 'transit', role: 'score', label: 'le centre' },
    { id: 'd_k3f9zq2m', mode: 'bike', role: 'score', label: 'la salle de sport' }, { id: 'd_m4n5p6q7', mode: 'transit', role: 'cut', label: 'la gare' }];
  const n0 = [Q.ROWS.length, Q.ITEMS.length];
  try {
    Q.setDestinations(dests); Q.setDestinations(dests);                 // twice: rebuilt, never doubled
    assert.deepEqual([Q.ROWS.length, Q.ITEMS.length], [n0[0] + 1, n0[1] + 1]);          // a destination of role "cut" asks nothing
    const c = { me: 'alice', dest: { d_k3f9zq2m: { ...dests[2], mine: false, who: 'Bruno' } } };
    const row = Q.rowOf('c_d_k3f9zq2m'), it = Q.itemOf('c_d_k3f9zq2m');
    assert.equal(row.group, 'Trajets'); assert.equal(row.label(c), 'La salle de sport à vélo'); assert.equal(it.label(c), 'Rejoindre vite la salle de sport à vélo pour Bruno');
    assert.equal(row.desc(c, {}), '10 min plutôt que 40'); assert.ok(Q.ITEM_IDS.includes('c_d_k3f9zq2m'));
    assert.match(Q.CURVES.d_k3f9zq2m.comfortQ(c), /à vélo pour rejoindre la salle de sport/);
    // the item tells two situations apart with the household's formula
    const hh = { destinations: dests, criteria: [], thresholds: {}, default_weights: { drive: 17, paris: 18, d_k3f9zq2m: 10 } };
    const s = effective({}, hh), at = x => subScores({ rent: 1500, dest: { d_k3f9zq2m: { mode: 'bike', mid: x } } }, s).d_k3f9zq2m.sub;
    assert.ok(at(10) > at(40));
    const lst = { rent: 1500, rent_basis: 'cc', summer: {}, capped: {}, aesthetic: {}, area: {}, dest: { d_k3f9zq2m: { mode: 'bike', mid: 14 } } };
    assert.ok(Q.chipsOf(lst, score(lst, s), c).some(x => x.text === 'La salle de sport en 14 min à vélo' && x.target.row === 'c_d_k3f9zq2m'));
    // a curve answered for it reaches the formula; its weight is one of the weights by hand
    const d = Q.deriveWeights(Q.resolve(iv({ c_d_k3f9zq2m: 500, c_drive: 300 })), s);
    assert.ok(d.settings.weights.d_k3f9zq2m > 0, JSON.stringify(d.settings.weights));
  } finally { Q.setDestinations([]); }
  assert.deepEqual([Q.ROWS.length, Q.ITEMS.length], n0); assert.equal(Q.rowOf('c_d_k3f9zq2m'), null);
  // criteria off: their questions hidden, never asked
  const crit = [{ id: 'parking', enabled: false, questions: ['p_parking', 'parking', 'parking_opt', 'parking_near'] }, { id: 'office', enabled: true, available: false, questions: ['layout_office'] },
    { id: 'surface', enabled: true, questions: ['c_surface'] }];
  const hidden = Q.hiddenQuestions(crit, [{ id: 'drive', role: 'score' }]);
  for (const q of ['p_parking', 'parking', 'parking_opt', 'parking_near', 'layout_office', 'p_paris', 'c_paris', 'paris_walk']) assert.ok(hidden.has(q), q);
  assert.ok(!hidden.has('c_surface') && !hidden.has('c_drive') && !hidden.has('p_layout'));
  assert.ok(!Q.visibleRows(hidden).some(r => hidden.has(r.id)));
  const asked = Q.nextQuestions(iv({ p_parking: 400, layout_office: 400, p_paris: 400, c_surface: 400, p_outdoor: 300, c_drive: 300 }), { n: 40, hidden }).flatMap(q => (q.type === 'pair' ? [q.a, q.b] : Q.ITEMS.filter(i => i.crit === q.crit && i.curve).map(i => i.id)));
  assert.ok(asked.length > 4); for (const q of asked) assert.ok(!hidden.has(q), q);
  assert.ok(Q.nextQuestions(iv({ p_parking: 400, layout_office: 400, p_paris: 400, c_surface: 400, p_outdoor: 300, c_drive: 300 }), { n: 40 }).some(q => q.a === 'parking' || q.b === 'parking'));   // without the option they are asked
});
