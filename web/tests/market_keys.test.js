// The Market page keeps the curves the reader ticks by the stable KEY of each category, never by its translated name:
// a change of language keeps the choice, and the stored value is the same in French and in English. A choice stored
// by an older page (names) is turned into keys when it names a category of today, and ignored otherwise (no error).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setLang } from '../static/js/i18n.js';
import { BREAKDOWNS, CITY_UNKNOWN, categoryStats, defaultSlots, fixedSlots, toggleSlot, repairSlots, migrateStored, storedChoices } from '../static/js/series.js';

// observations as market.js builds them: the flat (l), its group's score (g), the site (bySite)
const O = (rent, city, score, source, removed = false) => ({ l: { rent, city, source }, g: { result: { score } }, site: null, removed });
const OBS = [O(1100, 'Trappes', 12, 'leboncoin', true), O(1300, 'Chatou', 55, 'seloger', true), O(1600, null, 71, 'pap'), O(null, 'Trappes', 95, 'leboncoin', true), O(2100, 'Bezons', 48, 'pap')];
const stats = id => categoryStats(OBS, BREAKDOWNS[id].of, BREAKDOWNS[id].keys, BREAKDOWNS[id].nameOf);

// What the page does on a tick (market.js, toggle), from the stored object read back
function tick(store, id, key) {
  const st = stats(id), B = BREAKDOWNS[id], open = !B.keys, kept = migrateStored(store[id], st);
  let slots = open ? repairSlots(kept, st, 8) || defaultSlots(st, { min: 1, max: 6, size: 8 }) : fixedSlots(st, kept || st.map(s => s.key));
  const shown = new Set(slots.filter(Boolean));
  slots = open ? toggleSlot(slots, key) : fixedSlots(st, st.map(s => s.key).filter(k => (k === key ? !shown.has(k) : shown.has(k))));
  return { ...store, [id]: open ? slots : slots.filter(Boolean) };
}
const shownNames = (store, id) => {
  const st = stats(id), kept = migrateStored(store[id], st);
  const slots = BREAKDOWNS[id].keys ? fixedSlots(st, kept || st.map(s => s.key)) : repairSlots(kept, st, 8);
  return slots.filter(Boolean).map(k => st.find(s => s.key === k).name);
};

test('ticked curves survive a change of language: the stored value is the same in French and in English', async () => {
  const stored = {};
  try {
    for (const lang of ['fr', 'en']) {
      await setLang(lang);
      let s = tick({}, 'price', 'mid1');                       // untick a price band
      s = tick(s, 'score', '90');                                // untick the 90-100 band
      s = tick(s, 'city', CITY_UNKNOWN);                         // add the unknown town to the default towns
      stored[lang] = JSON.stringify(s);
    }
    assert.equal(stored.fr, stored.en);
    const s = JSON.parse(stored.fr);
    assert.ok(!s.price.includes('mid1') && s.price.includes('low') && s.score.length === 9 && s.city.includes(CITY_UNKNOWN), stored.fr);
    // chosen in French, read in English: the same categories, under their English names
    await setLang('fr');
    const fr = { price: shownNames(s, 'price'), city: shownNames(s, 'city') };
    assert.equal(fr.price.length, 4, JSON.stringify(fr));
    assert.ok(fr.city.includes('Ville inconnue'));
    await setLang('en');
    const en = { price: shownNames(s, 'price'), city: shownNames(s, 'city') };
    assert.equal(en.price.length, fr.price.length); assert.ok(en.city.includes('Unknown town'));
    assert.deepEqual(en.city.filter(n => n !== 'Unknown town'), fr.city.filter(n => n !== 'Ville inconnue'));   // towns are data: not translated
    assert.notDeepEqual(en.price, fr.price);
  } finally { await setLang('fr'); }
});

test('a choice stored by an older page (names) becomes keys; other names and junk are ignored, never an error', async () => {
  try {
    await setLang('fr');
    const price = stats('price'), names = price.map(s => s.name);
    // the French names of the bands, as the older page stored them: read back as their keys
    assert.deepEqual(migrateStored([names[0], names[4]], price), ['low', 'unknown']);
    // in English, those French names mean nothing: kept as they are, never drawn
    await setLang('en');
    const enPrice = stats('price');
    assert.deepEqual(fixedSlots(enPrice, migrateStored([names[0], 'low'], enPrice)).filter(Boolean), ['low']);
    const city = stats('city');
    assert.deepEqual(repairSlots(migrateStored(['Ville inconnue', 'Chatou', 42, null, 'Unknown town'], city), city, 5), [null, 'Chatou', null, null, CITY_UNKNOWN]);
    assert.equal(migrateStored('Prix inconnu', price), null);
    for (const junk of [null, 'x', 3, ['a'], undefined]) assert.deepEqual(storedChoices(junk), {});
    assert.deepEqual(storedChoices({ city: ['Chatou'] }), { city: ['Chatou'] });
  } finally { await setLang('fr'); }
});
