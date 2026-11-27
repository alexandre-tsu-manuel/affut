// One formula per scoring member, fully independent: independence of the scores, the peer's mark, the common top,
// the "score de l'autre" / "écart" sort keys and filters, the side-by-side read-outs; with 1, 2 and 4 members.
// node --test tests/*.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULTS, clone, score, effective } from '../static/js/scoring.js';
import * as D from '../static/js/duo.js';
import * as Q from '../static/js/questions.js';
import { passes, sortGroups, sortNote, sanitizeView, defaultView, activeFilters, setBound, named, deName, SORTS, RANGES } from '../static/js/filters.js';
globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const mem = new Map();
globalThis.localStorage = { getItem: k => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, String(v)), removeItem: k => mem.delete(k) };
const { S, rescore, adopt, readFormulas, seat, setPeer, setLens, peers, otherFormula, dirtyProfiles, formulaNotice, canScore } = await import('../static/js/store.js');

const L = (o = {}) => ({ key: 'x:' + (o.id || 1), source: 'x', source_id: String(o.id || 1), status: 'active', photos: [], rent: 1500, rent_basis: 'cc', surface: 75, rooms: 3, furnished: false,
  summer: {}, capped: { kind: null }, cap: null, area: {}, paris: null, drive: { mid: 20, estimate: false }, parking: 'yes', ...o });
const G = (o = {}) => { const l = L(o); return { key: l.key, l, members: [l], status: 'active', firstSeen: null, result: null, other: null }; };
// two formulas that disagree: she wants parking above all and excludes flats without it; he wants a short drive
const hers = () => { const s = clone(DEFAULTS); s.weights = { ...s.weights, parking: 40, drive: 2 }; s.cuts.parking.on = true; s.likes.cellar = 5; return s; };
const his = () => { const s = clone(DEFAULTS); s.weights = { ...s.weights, parking: 1, drive: 40 }; s.drive.curve = Q.curvePoints(10, 30); return s; };
const theirs = () => { const s = clone(DEFAULTS); s.weights = { ...s.weights, cost: 60 }; return s; };
// the household: Alice owns it, Bruno, Chloé score, David only looks
const ALICE = { id: 'm_alice', name: 'Alice', role: 'owner', color: 0, scoring: true, active: true };
const BRUNO = { id: 'm_bruno', name: 'Bruno', role: 'member', color: 1, scoring: true, active: true };
const CHLOE = { id: 'm_chloe', name: 'Chloé', role: 'member', color: 2, scoring: true, active: true };
const DAVID = { id: 'm_david', name: 'David', role: 'viewer', color: 3, scoring: false, active: true };
const DESTS = [{ id: 'drive', label: 'Travail', mode: 'drive', role: 'score', position: 0, members: [] }, { id: 'paris', label: 'Gare', mode: 'transit', role: 'score', position: 1, members: [] }];
const HH = members => ({ revision: 1, name: 'Foyer test', members, destinations: DESTS, criteria: [], thresholds: {}, default_weights: {}, setup: { done: true, missing: [] } });
const meOf = m => ({ member: m, via: 'session', capabilities: { write: m.role !== 'viewer', score: m.scoring, settings: m.role === 'owner', invite: m.role === 'owner' }, token: null });
const E = f => effective(f, S.household);
// sign in as `who` in a household of `members`, with the formulas stored on the server
function setup(who = BRUNO, members = [ALICE, BRUNO]) {
  mem.clear(); S.formulaOff = false; S.states = {}; S.formulas = { none: clone(DEFAULTS) }; S.savedFormulas = { none: clone(DEFAULTS) }; S.formulaMeta = {};
  S.groups = [G({ id: 1, parking: 'yes', drive: { mid: 40 } }), G({ id: 2, parking: 'no', drive: { mid: 8 } }), G({ id: 3, parking: 'yes', drive: { mid: 12 }, cellar: true }), G({ id: 4, parking: 'optional', drive: { mid: 25 } })];
  adopt(meOf(who), HH(members));
  readFormulas({ formulas: { m_alice: { settings: hers(), state: 'settled' }, m_bruno: { settings: his(), state: 'settled' }, m_chloe: { settings: theirs(), state: 'settled' } } }, {});
  seat(); rescore();
}
const snap = () => S.groups.map(g => [g.key, g.result.score, g.result.cut, g.other && g.other.score, g.other && g.other.cut]);

test('each member scores with ITS formula; the peer\'s score is the peer\'s stored formula, never a blend', () => {
  setup(BRUNO);
  assert.equal(S.profile, 'm_bruno'); assert.equal(S.peer, 'm_alice'); assert.equal(S.draft, S.formulas.m_bruno);
  assert.deepEqual(otherFormula(), E(hers()));
  for (const g of S.groups) {
    assert.equal(g.result.score, score(g.l, E(his())).score); assert.equal(g.other.score, score(g.l, E(hers())).score); assert.equal(g.other.cut, score(g.l, E(hers())).cut);
    const a = g.result.score, b = g.other.score, mid = (a + b) / 2;
    if (Math.abs(a - b) > 1) assert.ok(g.result.score !== mid && g.other.score !== mid);
  }
  const asBruno = snap();
  setup(ALICE);
  assert.equal(S.draft, S.formulas.m_alice); assert.deepEqual(otherFormula(), E(his()));
  // the same numbers, the roles swapped: her view is exactly what his view showed as "Alice", and the reverse
  assert.deepEqual(snap().map(([k, a, ac, b, bc]) => [k, b, bc, a, ac]), asBruno);
  // the order differs (he ranks the short drive first, she the parking), and her cuts hide what his do not
  const order = () => sortGroups(S.groups, { key: 'score', dir: 'desc' }, { settings: S.settings, now: new Date(), stateOf: () => ({ status: 'nouveau', favs: [] }) }).map(g => g.key);
  const herOrder = order(); setup(BRUNO); const hisOrder = order();
  assert.notDeepEqual(herOrder, hisOrder); assert.ok(hisOrder.indexOf('x:2') < hisOrder.indexOf('x:1')); assert.equal(herOrder[herOrder.length - 1], 'x:2'); assert.equal(herOrder.indexOf('x:1') < herOrder.indexOf('x:4'), true);
  const two = S.groups[1]; assert.equal(two.result.cut, false); assert.equal(two.other.cut, true); assert.deepEqual(two.other.cuts, ['pas de parking']);
  // the effective formula is what is scored; the draft keeps the stored shape (no `_` keys)
  assert.ok(Array.isArray(S.settings._dests)); assert.ok(!('_dests' in S.draft) && !('_lines' in S.draft) && !('_off' in S.draft));
});

test('one member alone: no peer, no "other" score, nothing to compare', () => {
  setup(ALICE, [ALICE]);
  assert.equal(S.profile, 'm_alice'); assert.equal(S.peer, null); assert.deepEqual(peers(), []); assert.equal(otherFormula(), null);
  assert.ok(S.groups.every(g => g.other === null)); assert.equal(S.groups[0].result.score, score(S.groups[0].l, E(hers())).score);
});

test('four members: the peer is chosen among the other scorers (kept per member), the viewer is never one', () => {
  setup(BRUNO, [ALICE, BRUNO, CHLOE, DAVID]);
  assert.deepEqual(peers().map(m => m.id), ['m_alice', 'm_chloe']); assert.equal(S.peer, 'm_alice');
  setPeer('m_chloe'); assert.equal(S.peer, 'm_chloe'); assert.deepEqual(otherFormula(), E(theirs()));
  assert.ok(S.groups.every(g => g.other.score === score(g.l, E(theirs())).score));
  setPeer('m_david'); assert.equal(S.peer, 'm_chloe');                                         // a viewer has no formula
  seat(); assert.equal(S.peer, 'm_chloe');                                                       // kept in this browser
  // the viewer looks through the owner's formula by default, may choose another scorer, scores nothing himself
  setup(DAVID, [ALICE, BRUNO, CHLOE, DAVID]);
  assert.equal(S.me, 'm_david'); assert.equal(S.profile, 'm_alice'); assert.equal(canScore(), false);
  assert.equal(S.groups[0].result.score, score(S.groups[0].l, E(hers())).score);
  setLens('m_chloe'); assert.equal(S.profile, 'm_chloe'); assert.equal(S.groups[0].result.score, score(S.groups[0].l, E(theirs())).score);
  setLens('m_david'); assert.equal(S.profile, 'm_chloe');
  seat(); assert.equal(S.profile, 'm_chloe');
});

test('changing one member\'s formula never changes the other\'s scores, weights, curves, likes or cuts', () => {
  setup(ALICE); const herScores = S.groups.map(g => [g.result.score, g.result.cut]), herFormula = JSON.stringify(S.formulas.m_alice);
  setup(BRUNO); const seenByHim = S.groups.map(g => [g.other.score, g.other.cut]);
  assert.deepEqual(seenByHim, herScores);
  // Bruno edits everything that makes a score: a weight, a curve, a like, a cut, the cost weight
  const d = S.draft; d.weights.drive = 5; d.weights.cost = 60; d.drive.curve = Q.curvePoints(5, 15); d.likes.cellar = -20; d.cuts.drive = { on: true, max: 15, margin: 0 }; d.cuts.rent = { on: true, max: 1000 };
  rescore();
  assert.ok(S.groups.every(g => g.result.cut));                                                // his own view changed a lot
  assert.deepEqual(S.groups.map(g => [g.other.score, g.other.cut]), herScores);             // what he sees of hers: not at all
  assert.equal(JSON.stringify(S.formulas.m_alice), herFormula); assert.equal(JSON.stringify(S.savedFormulas.m_alice), herFormula);
  assert.deepEqual(dirtyProfiles(), ['m_bruno']);
  // replacing the draft (reset, undo, apply) only replaces the lens member's formula, in the stored shape
  S.draft = E(clone(DEFAULTS)); assert.ok(!('_dests' in S.formulas.m_bruno)); assert.equal(JSON.stringify(S.formulas.m_alice), herFormula);
  // a server without api/formula yet: one formula for everybody as before, and no "other" score
  readFormulas(null, { settings: { weights: { cost: 33 } } }); rescore();
  assert.equal(S.formulaOff, true); assert.equal(S.settings.weights.cost, 33); assert.equal(otherFormula(), null);
  S.formulaOff = false;
});

test('the one-time notice: only for my own formula when it was recomputed, with the copy to go back to', () => {
  setup(BRUNO);
  assert.equal(formulaNotice(), null);
  const copy = clone(DEFAULTS); S.formulaMeta.m_bruno = { state: 'recomputed', base: copy };
  assert.deepEqual(formulaNotice(), { before: E(copy), after: E(S.savedFormulas.m_bruno) });
  S.formulaMeta.m_bruno.state = 'copy'; assert.equal(formulaNotice(), null);
  // a viewer has no formula of his own: nothing to say, whatever the lens's state
  setup(DAVID, [ALICE, BRUNO, DAVID]); S.formulaMeta.m_alice = { state: 'recomputed', base: copy }; assert.equal(formulaNotice(), null);
});

test('the other profile\'s mark: "Chloé : 71", "exclu par ses seuils" when HER cuts exclude; nothing without another formula', () => {
  assert.deepEqual(D.otherResult(L(), null), null);
  const r = D.otherResult(L({ parking: 'no' }), hers()); assert.equal(r.cut, true); assert.deepEqual(r.cuts, ['pas de parking']); assert.equal(r.score, score(L({ parking: 'no' }), hers()).score);
  const m = D.otherMark({ score: 70.6, cut: false, cuts: [] }, 'Chloé'); assert.equal(m.text, 'Chloé : 71'); assert.equal(m.cut, false); assert.equal(m.score, 71); assert.match(m.title, /formule de Chloé/);
  const c = D.otherMark(r, 'Chloé'); assert.equal(c.text, 'Chloé : exclu par ses seuils'); assert.equal(c.cut, true); assert.match(c.title, /pas de parking/);
  assert.equal(D.otherMark(null, 'Chloé'), null); assert.equal(D.otherMark({ score: 50, cut: false, cuts: [] }, null), null);
  for (const t of [m.text, m.title, c.text, c.title]) assert.ok(!/[<>]/.test(t), t);              // plain text, never markup
  // gap of the two scores as shown; no gap when either profile excludes the flat
  assert.equal(D.scoreGap({ result: { score: 83.4, cut: false }, other: { score: 70.6, cut: false } }), 12);
  assert.equal(D.scoreGap({ result: { score: 83, cut: false }, other: { score: 70, cut: true } }), null); assert.equal(D.scoreGap({ result: { score: 83, cut: true }, other: { score: 70, cut: false } }), null);
  assert.equal(D.scoreGap({ result: { score: 83, cut: false }, other: null }), null); assert.equal(D.otherScore({ other: { score: 70, cut: true } }), null);
});

test('sort key and filter "score de l\'autre" and "écart entre nos scores"; labels carry the other\'s name', () => {
  setup();
  const ctx = { settings: S.settings, now: new Date(), stateOf: () => ({ status: 'nouveau', favs: [] }) }, names = { other: 'Chloé' };
  assert.ok(SORTS.some(s => s.key === 'scoreOther') && SORTS.some(s => s.key === 'scoreGap') && RANGES.some(r => r.id === 'scoreOther') && RANGES.some(r => r.id === 'scoreGap'));
  assert.equal(named('Score {de autre}', names), 'Score de Chloé'); assert.equal(named('Score {de autre}', { other: 'Anna' }), "Score d'Anna"); assert.equal(named('Score {de autre}', {}), "Score de l'autre profil"); assert.equal(deName('Bruno'), 'de Bruno');
  // sorted by HER score, best first; the flat her cuts exclude comes last whatever the direction
  const by = dir => sortGroups(S.groups, { key: 'scoreOther', dir }, ctx, { cutLast: false }).map(g => g.key), hersOf = k => S.groups.find(g => g.key === k).other.score;
  const desc = by('desc'), asc = by('asc');
  assert.equal(desc[desc.length - 1], 'x:2'); assert.equal(asc[asc.length - 1], 'x:2');
  assert.ok(hersOf(desc[0]) >= hersOf(desc[1]) && hersOf(desc[1]) >= hersOf(desc[2])); assert.deepEqual(asc.slice(0, 3), desc.slice(0, 3).reverse());
  // filter: her score at least N; excluded by her cuts never passes; the gap between the two, both ends
  const view = o => sanitizeView({ ...defaultView(), showCut: true, ...o });
  const v = view({ ranges: { scoreOther: { min: 1 } } }); assert.equal(v.ranges.scoreOther.unk, false);
  assert.deepEqual(S.groups.filter(g => passes(g, v, ctx)).map(g => g.key), ['x:1', 'x:3', 'x:4']);
  const top = Math.max(...S.groups.filter(g => !g.other.cut).map(g => Math.round(g.other.score)));
  assert.deepEqual(S.groups.filter(g => passes(g, view({ ranges: { scoreOther: { min: top } } }), ctx)).map(g => Math.round(g.other.score)), [top]);
  const gaps = Object.fromEntries(S.groups.map(g => [g.key, D.scoreGap(g)])); assert.equal(gaps['x:2'], null);
  const small = Math.min(...Object.values(gaps).filter(x => x != null));
  assert.deepEqual(S.groups.filter(g => passes(g, view({ ranges: { scoreGap: { max: small } } }), ctx)).map(g => gaps[g.key]), [small]);
  assert.ok(!passes(S.groups[1], { ...defaultView(), showCut: true, ranges: { scoreGap: { min: 0 } } }, ctx));       // hand-made view: still strict
  const sb = setBound(defaultView(), 'scoreOther', 'min', 70); assert.equal(sb.ranges.scoreOther.unk, false);
  assert.deepEqual(activeFilters(view({ ranges: { scoreOther: { min: 70 }, scoreGap: { max: 10 } } }), names).map(f => f.label.replace(/[\u00a0\u202f]/g, ' ')).slice(0, 2), ['Score de Chloé ≥ 70', 'Écart entre nos scores ≤ 10 points']);
  // the note on the card while sorting
  assert.equal(sortNote('scoreOther', S.groups[1], ctx, names), 'Score de Chloé : exclu par ses seuils');
  assert.match(sortNote('scoreOther', S.groups[0], ctx, names), /^Score de Chloé : \d+ sur 100$/);
  assert.match(sortNote('scoreGap', S.groups[0], ctx, names), /^Écart entre nos deux scores : \d+ points? \(\d+ pour vous, \d+ pour Chloé\)$/);
  assert.match(sortNote('scoreGap', S.groups[1], ctx, names), /sans objet/);
});

test('"Vos coups de cœur communs": in both top-N (each by its own score and cuts) and / or starred by both; never ranked by a blend', () => {
  const rows = [
    { key: 'a', mine: 90, theirs: 60 }, { key: 'b', mine: 80, theirs: 95 }, { key: 'c', mine: 70, theirs: 90 }, { key: 'd', mine: 60, theirs: 20 },
    { key: 'e', mine: 50, theirs: 99, cutTheirs: true }, { key: 'f', mine: 10, theirs: 10, favMine: true, favTheirs: true }, { key: 'g', mine: 99, theirs: 99, off: true },
    { key: 'h', mine: 99, theirs: 98, off: true, favMine: true, favTheirs: true }, { key: 'i', mine: 40, theirs: 85, favMine: true },
  ];
  const top3 = D.commonTop(rows, 3);
  // mine: a b c ; theirs (e is cut for them, g and h are off): b c i  ->  b and c in both; f and h starred by both
  assert.deepEqual(top3.map(x => [x.key, x.rankMine, x.rankTheirs, x.top, x.fav]), [['f', 7, 6, false, true], ['h', null, null, false, true], ['b', 2, 1, true, false], ['c', 3, 2, true, false]]);
  // ordered by the worse of the two ranks (then by mine), never by a sum or a mean of the scores: x has the best total and comes after y
  const tie = D.commonTop([{ key: 'x', mine: 100, theirs: 10 }, { key: 'y', mine: 50, theirs: 50 }, { key: 'z', mine: 49, theirs: 60 }], 3);
  assert.deepEqual(tie.map(t => t.key), ['y', 'x', 'z']);                                    // y: 2nd and 2nd; x: 1st and 3rd; z: 3rd and 1st
  assert.deepEqual(D.commonTop(rows, 1).map(x => x.key), ['f', 'h']); assert.equal(D.commonTop(rows, 20).filter(x => x.top).length, 6); assert.deepEqual(D.commonTop([], 20), []); assert.deepEqual(D.commonTop(null), []);
  assert.ok(!D.commonTop(rows, 20).some(x => x.key === 'e' || x.key === 'g'));                 // excluded by one's cuts, or set aside: never in a top
});

test('the two formulas side by side: weights out of 100 each, thresholds, cuts, likes, both friezes; nothing combined', () => {
  const a = his(), b = hers(), ws = D.weightSides(a, b);
  const sum = k => ws.reduce((t, w) => t + w[k], 0); assert.ok(Math.abs(sum('a') - 100) < 1e-9 && Math.abs(sum('b') - 100) < 1e-9);
  const pk = ws.find(w => w.key === 'parking'); assert.ok(pk.b > pk.a && Math.abs(pk.gap - (pk.b - pk.a)) < 1e-9); assert.equal(ws.length, 10);
  for (const w of ws) assert.ok(!('mean' in w) && !('both' in w));
  const cs = D.curveSides(a, b), dr = cs.find(c => c.key === 'drive'); assert.deepEqual(dr.a, { comfort: 10, bother: 30 }); assert.equal(dr.same, false); assert.equal(cs.find(c => c.key === 'paris').same, true);
  const cuts = D.cutSides(a, b), park = cuts.find(c => c.key === 'parking'); assert.deepEqual([park.a, park.b, park.same], [null, 'un parking', false]); assert.equal(cuts.find(c => c.key === 'ppm').same, true); assert.ok(!cuts.some(c => c.key === 'rent'));      // the neutral defaults have no rent cut
  assert.ok(!cuts.some(c => c.key === 'outdoor'));                                              // off for both: not listed
  assert.deepEqual(D.likeSides(a, b), [{ key: 'cellar', label: 'cave', a: 0, b: 5 }]);
  const iv = o => Object.fromEntries(Object.entries(o).map(([k, v]) => ['iv_' + k, { value: v }]));
  const rs = D.rowSides({ p1: iv({ c_drive: 500, p_parking: 100 }), p2: iv({ c_drive: 200 }) });
  assert.deepEqual(rs, [{ id: 'c_drive', pos: { p1: 500, p2: 200 } }, { id: 'p_parking', pos: { p1: 100 } }]); assert.deepEqual(D.rowSides({ p1: {}, p2: {} }), []);
});

test('the mark of the other profile and the cuts in English', async () => {
  const { setLang } = await import('../static/js/i18n.js');
  await setLang('en');
  try {
    const m = D.otherMark({ score: 70.6, cut: false, cuts: [] }, 'Chloé');
    assert.equal(m.text, 'Chloé: 71'); assert.match(m.title, /Chloé's formula: 71 out of 100/);
    assert.equal(D.otherMark({ score: 40, cut: true, cuts: ['a', 'b'] }, 'Chloé').text, 'Chloé: excluded by their hard limits');
    const s = clone(DEFAULTS); s.cuts.rooms = { on: true, min: 3 };
    assert.ok(D.cutsOf(s).some(c => c.text === 'at least 3 rooms'));
  } finally { await setLang('fr'); }
});
