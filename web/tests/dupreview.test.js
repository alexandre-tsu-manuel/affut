// "Doublons à vérifier": order of the queue, description diff, "ce qui concorde / ce qui diffère", short codes.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { orderCases, diffWords, compareFacts, codeOf, ruleText, standText, caseId } = await import('../static/js/dupreview.js');
const nb = s => s.replace(/[  ]/g, ' ');        // French number formatting uses narrow no-break spaces

const C = (a, b, cls, score, o = {}) => ({ a: { id: a, key: `s:${a}` }, b: { id: b, key: `s:${b}` }, class: cls, score, created_at: '2026-11-12T10:00:00Z', ...o });
const info = flats => key => flats[key] || null;

test('queue: flats that pass the cuts first, then the online ones, then the withdrawn ones', () => {
  const cases = [C(1, 2, 'uncertain', 0.9), C(3, 4, 'near_miss', 0.4), C(5, 6, 'probable', 0.2), C(7, 8, 'uncertain', 0.6)];
  const flats = { 's:1': { pass: false, online: false }, 's:2': { pass: false, online: false },      // both withdrawn
    's:3': { pass: false, online: true }, 's:4': { pass: true, online: true },                         // one passes the cuts
    's:5': { pass: true, online: true }, 's:6': { pass: false, online: true },
    's:7': { pass: false, online: true }, 's:8': { pass: false, online: true } };                     // online, both cut
  assert.deepEqual(orderCases(cases, info(flats)).map(caseId), ['3-4', '5-6', '7-8', '1-2']);
});

test('queue: at equal impact, uncertain groupings, then near misses, then probable ones; highest review score first', () => {
  const cases = [C(1, 2, 'probable', 0.9), C(3, 4, 'near_miss', 0.5), C(5, 6, 'uncertain', 0.6), C(7, 8, 'near_miss', 0.85), C(9, 10, 'uncertain', 0.9),
    C(11, 12, 'near_miss', 0.85, { created_at: '2026-11-10T10:00:00Z' })];
  const all = key => ({ pass: true, online: true });
  assert.deepEqual(orderCases(cases, all).map(caseId), ['9-10', '5-6', '11-12', '7-8', '3-4', '1-2']);
  // a listing the page does not know (not loaded, gone) counts as neither: last, never an error
  assert.deepEqual(orderCases([C(1, 2, 'uncertain', 0.9), C(3, 4, 'probable', 0.1)], k => (k === 's:3' ? { pass: true, online: true } : null)).map(caseId), ['3-4', '1-2']);
  assert.deepEqual(orderCases([], all), []);
  assert.equal(cases[0].class, 'probable');                 // the input is not reordered in place
});

test('diff: the common words are marked on both sides, whatever the case, the accents and the punctuation', () => {
  const d = diffWords('Bel appartement LUMINEUX au 2e étage, cave.', 'Bel appartement lumineux au 3e etage avec parking');
  assert.deepEqual(d.a, [{ text: 'Bel appartement LUMINEUX au ', common: true }, { text: '2e ', common: false }, { text: 'étage, ', common: true }, { text: 'cave.', common: false }]);
  assert.deepEqual(d.b, [{ text: 'Bel appartement lumineux au ', common: true }, { text: '3e ', common: false }, { text: 'etage ', common: true }, { text: 'avec parking', common: false }]);
  assert.equal(d.a.map(p => p.text).join(''), 'Bel appartement LUMINEUX au 2e étage, cave.');        // nothing lost, nothing added
  assert.ok(d.shareA > 0.7 && d.shareB < 0.7 && !d.truncated);
});

test('diff: markup in a description stays text, empty and one-sided texts are handled', () => {
  const html = 'Visite <b>virtuelle</b> & <script>alert(1)</script> possible';
  const d = diffWords(html, 'Visite possible');
  assert.equal(d.a.map(p => p.text).join(''), html);                    // the raw characters, to be set with textContent
  assert.deepEqual(d.b, [{ text: 'Visite possible', common: true }]);
  assert.deepEqual(diffWords('', 'Texte seul'), { a: [], b: [{ text: 'Texte seul', common: false }], shareA: 0, shareB: 0, truncated: false });
  assert.deepEqual(diffWords(null, undefined).a, []);
  const same = diffWords('un deux trois', 'un deux trois');
  assert.equal(same.shareA, 1); assert.equal(same.a.length, 1);
  // long texts: compared up to a cap, never a crash; the tail is shown as own text
  const long = Array.from({ length: 900 }, (_, i) => `mot${i}`).join(' ');
  const big = diffWords(long, long);
  assert.ok(big.truncated && big.a[0].common && !big.a[big.a.length - 1].common);
  assert.equal(big.a.map(p => p.text).join(''), long);
});

test('ce qui concorde / ce qui diffère, from the evidence', () => {
  const f = compareFacts({ n_photos: 0, desc_sim: 0.91, facts: { same_commune: true, surface: [68, 68.2], rooms: [3, 3], floor: [2, 2], rent: [1480, 1495],
    reference: ['LOC-4471', null], reference_match: null, agency: ['Agence du Parc', 'agence du parc '], photos: [3, 0], placeholder: [false, false] } });
  assert.deepEqual(f.same.map(nb), ['Même commune', 'Surfaces proches (68 et 68,2 m²)', 'Même nombre de pièces (3)', 'Même étage (2e étage)', 'Même agence (Agence du Parc)',
    'Descriptions presque identiques (91 % en commun)']);
  assert.deepEqual(f.diff.map(nb), ["Loyers différents : 1 480 € et 1 495 €, soit 15 € d'écart"]);
  assert.deepEqual(f.unknown, ['Photos non comparables : au moins une annonce sans photo exploitable']);
  const g = compareFacts({ n_photos: 2, desc_sim: null, facts: { same_commune: false, distance_m: 450, surface: [90, 90], rooms: [4, null], floor: [1, null], rent: [1300, 1300.4],
    reference: ['267', '278'], reference_match: false, agency: ['A', 'B'], photos: [3, 3], placeholder: [false, true] } });
  assert.deepEqual(g.same.map(nb), ['Même surface (90 m²)', 'Même loyer (1 300 €)', '2 photos identiques']);
  assert.deepEqual(g.diff.map(nb), ["Communes différentes, positions à 450 m l'une de l'autre", 'Références différentes (267 et 278)', 'Agences différentes']);
  assert.deepEqual(g.unknown, ["Étage connu d'un seul côté (1er étage)", 'Descriptions non comparables : texte absent ou trop court', "Une des annonces n'est connue que par une alerte e-mail"]);
  // photos compared on both sides, none shared; a pair decided by hand has no evidence at all
  assert.ok(compareFacts({ n_photos: 0, desc_sim: 0.3, facts: { photos: [6, 4] } }).diff.includes('Aucune photo commune (6 et 4 photos comparées)'));
  assert.deepEqual(compareFacts({}), { same: [], diff: [], unknown: [] });
  for (const list of [f, g]) for (const t of [...list.same, ...list.diff, ...list.unknown]) assert.doesNotMatch(t, /null|undefined|NaN/);
});

test('every rule the backend names has its sentence, and the present state is said in words', () => {
  for (const rule of ['description:identical', 'description', 'photo+text', 'photos:few', 'new-reference', 'cross-commune', 'reference:cross-commune',
    'placeholder:picture', 'facts', 'placeholder:facts', 'text:similar', 'photo:one', 'veto:reference', 'lots:same-floor', 'chain-guard']) assert.ok(ruleText({ rule }).length > 20, rule);
  assert.equal(ruleText({ rule: null, rule_at: 'facts' }), ruleText({ rule: 'facts' }));
  assert.equal(ruleText({}), '');
  assert.match(standText({ merged: 'same' }), /une carte/); assert.match(standText({ merged: 'lots' }), /lots jumeaux/); assert.match(standText({ merged: 'apart' }), /deux cartes/);
  assert.equal(standText({}), '');
});

test('short codes: a/<code>, a pasted short link, #a:<code>', () => {
  assert.equal(codeOf('a/k3f9zq'), 'k3f9zq');
  assert.equal(codeOf(' https://exemple.fr/appart/a/K3F9ZQ '), 'k3f9zq');
  assert.equal(codeOf('#a:k3f9zq'), 'k3f9zq');
  assert.equal(codeOf('k3f9zq'), 'k3f9zq');
  assert.equal(codeOf('appartement trappes'), null);
  assert.equal(codeOf(''), null);
});

test('a card of lots says which publications are the same flat as the one shown', async () => {
  const { buildGroups, pubsText } = await import('../static/js/store.js');
  const L = (key, rent, flat, primary) => ({ key, source: key.split(':')[0], source_id: key.split(':')[1], status: 'active', rent, photos: [], dup_group: 'dup-7',
    dup: { kind: 'lots', primary, n: 3, flat, n_flats: 2 }, first_seen: '2026-11-10T08:00:00Z', summer: {}, capped: {} });
  const [g] = buildGroups([L('bienici:a', 1500, 1, true), L('jinka:b', 1520, 1, false), L('inli:c', 1600, 3, false)]);
  assert.equal(nb(pubsText(g)), "2 lots jumeaux du même programme (3 annonces) : aussi à 1 600 € sur in'li (autre lot, +100 €), à 1 520 € sur Jinka (même logement, +20 €)");
});

test('in English: the facts, the rules, the present state and the decision labels', async () => {
  const { setLang } = await import('../static/js/i18n.js');
  const { DECISION_LABELS } = await import('../static/js/dupreview.js');
  await setLang('en');
  try {
    const f = compareFacts({ n_photos: 2, desc_sim: 0.91, facts: { same_commune: false, distance_m: 450, surface: [68, 68.2], rooms: [3, 4], rent: [1480, 1495],
      reference: ['267', '278'], reference_match: false, agency: ['Agence du Parc', 'agence du parc '], photos: [3, 3], placeholder: [true, false] } });
    assert.deepEqual(f.same, ['Similar floor areas (68 and 68.2 m²)', 'Same agency (Agence du Parc)', '2 identical photos', 'Nearly identical descriptions (91% in common)']);
    assert.deepEqual(f.diff, ['Different towns, positions 450 m apart', 'Different number of rooms (3 and 4)', 'Different rents: €1,480 and €1,495, a €15 difference',
      'Different references (267 and 278)']);
    assert.deepEqual(f.unknown, ['One of the listings is only known from an email alert']);
    assert.equal(compareFacts({ n_photos: 1, facts: {} }).same[0], 'One identical photo');
    assert.equal(ruleText({ rule: 'photo:one' }), 'Only one photo in common: not enough to group them.');
    assert.equal(ruleText({ rule_at: 'lots:same-floor' }), 'Same photos or same text, two unit numbers on the same floor: taken as two units.');
    assert.equal(ruleText({ rule: 'toString' }), '');
    assert.equal(standText({ merged: 'lots' }), 'Currently grouped as twin units');
    assert.deepEqual(Object.values(DECISION_LABELS), ['Same flat', 'Twin units', 'Different']);
  } finally { await setLang('fr'); }
  assert.equal(DECISION_LABELS.same, 'Même appartement');
});
