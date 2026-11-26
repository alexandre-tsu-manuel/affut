// The folder of a server criterion as the settings page shows it: never the whole absolute path of the server.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const { shortPath } = await import('../static/js/customview.js');

test('criteria folder: an absolute path keeps only its last two parts', () => {
  assert.equal(shortPath('/tmp/affut-demo.Xy12/criteria/boulangerie_a_pied'), '…/criteria/boulangerie_a_pied/');
  assert.equal(shortPath('/etc/affut/criteria/confort_ete/'), '…/criteria/confort_ete/');
  assert.equal(shortPath('C:\\affut\\criteria\\grand_sejour'), '…/criteria/grand_sejour/');
});

test('criteria folder: a short or relative path is shown as it is, nothing for nothing', () => {
  assert.equal(shortPath('criteria/wc_separes'), 'criteria/wc_separes/');
  assert.equal(shortPath('wc_separes'), 'wc_separes/');
  assert.equal(shortPath(''), '');
  assert.equal(shortPath(null), '');
  assert.ok(!shortPath('/tmp/x/y/criteria/z').includes('/tmp'));
});
