// The Market tab and the comparison page in English: the words the glossary wraps, plural forms, formats.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { t, setLang } from '../static/js/i18n.js';

const both = async fn => { try { await setLang('en'); fn('en'); } finally { await setLang('fr'); } };

test('market: the explanatory text holds the English glossary terms, and French stays as it was', async () => {
  assert.match(t('market.sub'), /Kaplan-Meier/); assert.match(t('market.sub'), /censurés/);
  assert.equal(t('market.c.flatArrived', { n: 1 }), '1 appartement arrivé'); assert.equal(t('market.c.flatArrived', { n: 0 }), '0 appartement arrivé');
  assert.equal(t('market.c.flatArrived', { n: 1234 }), '1 234 appartements arrivés'.replace('1 234', (1234).toLocaleString('fr-FR')));
  assert.equal(t('market.interval', { s: 62, lo: 51, hi: 71 }), '62 % (51 à 71)');
  await both(() => {
    assert.match(t('market.sub'), /Kaplan-Meier/); assert.match(t('market.sub'), /censored/);
    assert.equal(t('market.tile.median'), 'Median time online');
    assert.equal(t('market.c.flatArrived', { n: 1 }), '1 flat that arrived'); assert.equal(t('market.c.flatArrived', { n: 3 }), '3 flats that arrived');
    assert.equal(t('market.interval', { s: 62, lo: 51, hi: 71 }), '62% (51 to 71)');
    assert.equal(t('market.days', { v: '4.5' }), '4.5 d'); assert.match(t('market.dist.limitsNow'), /hard limits/);
  });
});

test('compareview: English plural forms and parameters', async () => {
  assert.equal(t('compareview.trayStatus', { n: 1, max: '4' }), '1 appartement à comparer sur 4 au plus.');
  assert.equal(t('compareview.missing', { n: 2 }).slice(0, 53), '2 appartements de cette comparaison ne sont plus dans');
  await both(() => {
    assert.equal(t('compareview.trayStatus', { n: 1, max: '4' }), '1 flat to compare, 4 at most.');
    assert.equal(t('compareview.trayStatus', { n: 3, max: '4' }), '3 flats to compare, 4 at most.');
    assert.equal(t('compareview.compareN', { n: 3 }), 'Compare (3)'); assert.equal(t('compareview.pagerLabel', { a: 'A', b: 'B', n: 4 }), 'A and B of 4');
    assert.match(t('compareview.intro'), /not stated/);
  });
});
