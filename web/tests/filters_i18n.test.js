// filters.js in English: the words of the sorts, the date filters and the chips follow the language; French is unchanged.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dirWords, seenLabel, sinceLabel, deName, named, sortNote, sortLabel, dayTime, customGroup } from '../static/js/filters.js';
import { setLang } from '../static/js/i18n.js';

const base = new Date(2026, 10, 20, 21, 40).getTime(), ctx = { now: new Date(2026, 10, 27).getTime(), baseline: base };
const g = { l: {}, result: { score: 71.4, cut: false, subs: { parking: { unknown: true, sub: 0.4 } } }, other: { score: 60.2, cut: false }, firstSeen: base };
const sctx = { stateOf: () => ({ status: 'contacte' }), enteredOf: () => ({ at: new Date(base).toISOString(), profile: 'p1' }) };

test('filters.js speaks English after setLang("en"), and French again after setLang("fr")', async () => {
  await setLang('en');
  try {
    assert.equal(dirWords('cost', 'asc'), 'from cheapest to most expensive');
    assert.equal(dirWords('dpe', 'desc'), 'from G to A');
    assert.equal(seenLabel({ preset: 'd7' }, ctx), 'Detected since 20/11');
    assert.equal(seenLabel({ preset: 'visit' }, ctx), 'Since my last visit (20/11 at 21:40)');
    assert.equal(seenLabel({ from: '2026-11-12', to: '2026-11-14' }), 'Detected from 12/11 to 14/11');
    assert.equal(sinceLabel({ preset: 'd0' }), 'moved to this status today');
    assert.equal(deName('Chloé'), 'of Chloé'); assert.equal(deName(null), 'of the other member');
    assert.equal(named('Time to {transports}', { transit: 'Work' }), 'Time to Work');
    assert.equal(named('Time to {transports}', {}), 'Time by public transport');
    assert.equal(named('{trajet voiture}, at peak hour', { drive: 'Work' }), 'Work by car, at peak hour');
    // (the sort labels of SORTS are written once, in the language the page loaded with: the text after the label is checked)
    assert.match(sortNote('scoreGap', g, sctx, { other: 'Chloé' }), /: 11 points \(71 for you, 60 for Chloé\)$/);
    assert.equal(sortNote('c:parking', g, sctx, {}), 'Parking: unknown, default score');
    assert.equal(sortNote('statusAt', g, sctx, { status: () => 'Contacted', profile: () => 'Chloé' }), 'Moved to “Contacted”: 20/11 at 21:40, by Chloé');
    assert.equal(sortLabel('statusAt', { statuses: ['contacte'] }, { contacte: 'Contacted' }), 'Date moved to “Contacted”');
    assert.equal(dayTime(new Date(base)), '20/11 at 21:40');
    assert.equal(customGroup({ group: 'Quartier' }), 'logement');   // a stored French name that the sheet does not have: Home
    assert.equal(customGroup({ group: 'Prix' }), 'prix'); assert.equal(customGroup({ group: 'Nouveautés' }), 'seen');
  } finally { await setLang('fr'); }
  assert.equal(dirWords('cost', 'asc'), 'du moins cher au plus cher');
  assert.equal(seenLabel({ preset: 'd7' }, ctx), 'Détectées depuis le 20/11');
  assert.equal(deName('Anna'), "d'Anna");
});
