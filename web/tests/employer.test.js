// Housing reserved through Action Logement (backend features/employer.py, l.employer_scheme): two hard cuts of each
// profile's formula, both on by default (the owners are not eligible, 23/11/2026), with the quoted sentence as reason.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import fr from '../static/i18n/fr.js';
import { DEFAULTS, clone, mergeSettings, hardCuts, score, employerCut, employerLabel } from '../static/js/scoring.js';
import { cutsOf, cutSides } from '../static/js/duo.js';

const base = { key: 'k', rent: 1400, rent_basis: 'cc', surface: 80, rooms: 4, furnished: false, parking: 'yes', dpe: 'C',
  drive: { mid: 10, lo: 10, hi: 10, estimate: false }, summer: {}, capped: { kind: null }, cap: null };
const RES = { employer_scheme: 'reserved', employer_scheme_reason: "« vous devez être employé par une entreprise participant au dispositif du 1% logement »" };
const FON = { employer_scheme: 'probable', employer_scheme_reason: '« LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »' };
const L = o => ({ ...base, ...o });

test('defaults: both cuts on', () => {
  assert.deepEqual(DEFAULTS.cuts.employer, { on: true });
  assert.deepEqual(DEFAULTS.cuts.employer_probable, { on: true });
});

test('a stored formula without the keys gets them on (both profiles), and a switch saved off stays off', () => {
  const old = clone(DEFAULTS); delete old.cuts.employer; delete old.cuts.employer_probable; old.cuts.rent.max = 1800;
  const m = mergeSettings(old);
  assert.equal(m.cuts.employer.on, true); assert.equal(m.cuts.employer_probable.on, true); assert.equal(m.cuts.rent.max, 1800);
  const off = clone(DEFAULTS); off.cuts.employer_probable.on = false;
  assert.equal(mergeSettings(JSON.parse(JSON.stringify(off))).cuts.employer_probable.on, false);
  assert.equal(mergeSettings(JSON.parse(JSON.stringify(off))).cuts.employer.on, true);
});

test('reserved and probable are cut, with the label and the quoted sentence as reason', () => {
  assert.deepEqual(hardCuts(L(RES), DEFAULTS).cuts, [`réservé Action Logement : ${RES.employer_scheme_reason}`]);
  assert.deepEqual(hardCuts(L(FON), DEFAULTS).cuts, ['barème Foncière Logement : « LOGEMENT SOUMIS AU BARÊME FONCIÈRE LOGEMENT »']);
  assert.equal(score(L(RES), DEFAULTS).cut, true);
  assert.equal(score(L(FON), DEFAULTS).cut, true);
  // not flagged (the slim list sends nothing), or an unknown value: never cut
  assert.deepEqual(hardCuts(L({}), DEFAULTS).cuts, []);
  assert.deepEqual(hardCuts(L({ employer_scheme: null }), DEFAULTS).cuts, []);
  assert.deepEqual(hardCuts(L({ employer_scheme: 'none' }), DEFAULTS).cuts, []);
  // no reason: the label alone
  assert.deepEqual(hardCuts(L({ employer_scheme: 'reserved' }), DEFAULTS).cuts, ['réservé Action Logement']);
});

test('the two switches are independent', () => {
  const s = clone(DEFAULTS); s.cuts.employer_probable.on = false;
  assert.equal(score(L(FON), s).cut, false); assert.equal(score(L(RES), s).cut, true);
  s.cuts.employer.on = false; s.cuts.employer_probable.on = true;
  assert.equal(score(L(FON), s).cut, true); assert.equal(score(L(RES), s).cut, false);
  assert.equal(employerCut(L(RES), s), null);
  // a settings object from before the keys existed (not merged): never throws, never cuts
  const bare = clone(DEFAULTS); delete bare.cuts.employer; delete bare.cuts.employer_probable;
  assert.deepEqual(hardCuts(L(RES), bare).cuts, []);
});

test('badge label: Foncière Logement only when the sentence says so', () => {
  assert.equal(employerLabel(L(RES)), 'réservé Action Logement');
  assert.equal(employerLabel(L(FON)), 'barème Foncière Logement');
  assert.equal(employerLabel(L({ employer_scheme: 'probable', employer_scheme_reason: '« Logement réservé aux salariés. »' })), 'réservé aux salariés ?');
  assert.equal(employerLabel(L({})), null); assert.equal(employerLabel(null), null);
});

test('the duo screen lists the two cuts by name', () => {
  const keys = cutsOf(DEFAULTS).map(c => c.key);
  assert.ok(keys.includes('employer') && keys.includes('employer_probable'));
  const s = clone(DEFAULTS); s.cuts.employer_probable.on = false;
  const row = cutSides(DEFAULTS, s).find(c => c.key === 'employer_probable');
  assert.deepEqual([row.a, row.b, row.same], ['pas de barème Foncière Logement', null, false]);
});

test('settings panel lists both switches; the card badge is plain text, shown only when the cut lets it through', () => {
  const panel = readFileSync(new URL('../static/js/panel.js', import.meta.url), 'utf8');
  assert.match(panel, /\['employer', null, t\('panel\.cut\.employer'\)\]/);
  assert.match(panel, /\['employer_probable', null, t\('panel\.cut\.employerProbable'\)\]/);
  assert.equal(fr.panel['cut.employer'], "Logements réservés Action Logement (salariés d'entreprises cotisantes)");
  assert.equal(fr.panel['cut.employerProbable'], '…et les logements au barème Foncière Logement (probable)');
  const cards = readFileSync(new URL('../static/js/cards.js', import.meta.url), 'utf8');
  const line = cards.split('\n').find(s => s.includes('employerLabel(l) && !employerCut(l, S.settings)'));
  assert.ok(line, 'cards.js adds the badge'); assert.match(line, /add\(employerLabel\(l\), 'info', /);
  assert.ok(!/innerHTML|<abbr|<span/.test(line), 'the reason is never written as markup');
});
