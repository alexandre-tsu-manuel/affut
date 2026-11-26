// "demande de location ?" badge: shown on a card only when the backend could not tell an offer from the ad of someone
// looking for a dwelling (ad_kind 'unknown-suspect'). The ads known to be demands never reach the page.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { wantedSuspect, WANTED_BADGE } from '../static/js/scoring.js';

test('"demande de location ?" badge: only for a doubtful ad', () => {
  assert.equal(WANTED_BADGE, 'demande de location ?');
  assert.equal(wantedSuspect({ ad_kind: 'unknown-suspect' }), true);
  assert.equal(wantedSuspect({ ad_kind: 'offer' }), false);
  assert.equal(wantedSuspect({ ad_kind: null }), false);
  assert.equal(wantedSuspect({}), false);                              // the slim list sends the field only when not an offer
  assert.equal(wantedSuspect({ ad_kind: 'wanted' }), false);           // never sent; were it, the badge would not be the right answer
  assert.equal(wantedSuspect(null), false); assert.equal(wantedSuspect(undefined), false);
});

test('the card adds the badge as a warning, with the reason as plain text in its title', () => {
  const src = readFileSync(new URL('../static/js/cards.js', import.meta.url), 'utf8');
  const line = src.split('\n').find(s => s.includes('wantedSuspect(l)'));
  assert.ok(line, 'cards.js tests wantedSuspect(l)');
  // a sale reads « demande d'achat ? » (deal.WORDS.buy.wanted), a rent the scoring's WANTED_BADGE
  assert.match(line, /if \(wantedSuspect\(l\)\) add\(sale \? deal\.WORDS\.buy\.wanted : WANTED_BADGE, 'warn', /);
  assert.match(line, /l\.ad_kind_reason/);
  assert.ok(!/innerHTML|<abbr|<span/.test(line), 'the reason is never written as markup');
  assert.match(src, /import \{[^}]*\bwantedSuspect\b[^}]*\bWANTED_BADGE\b[^}]*\} from '\.\/scoring\.js'/);
});
