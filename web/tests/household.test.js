// The page's access to the household (static/js/household.js): members, destinations, thresholds, criteria, with
// 1, 2 and 4 members. Shapes of GET api/me and GET api/household as in docs/ARCHITECTURE.md §4.1 and §4.2.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as H from '../static/js/household.js';

const ALICE = { id: 'p1', name: 'Alice', role: 'member', color: 0, scoring: true, active: true };
const BRUNO = { id: 'p2', name: 'Bruno', role: 'owner', color: 1, scoring: true, active: true };
const CHLOE = { id: 'm_k3f9zq2mab', name: 'Chloé', role: 'member', color: 2, scoring: true, active: true };
const DAVID = { id: 'm_x7r2p4n8cd', name: 'David', role: 'viewer', color: 3, scoring: false, active: true };
const EVE = { id: 'm_h5j6k7m8nb', name: 'Ève', role: 'member', color: 4, scoring: true, active: false };

const DRIVE = { id: 'drive', label: 'Travail', lat: 48.9, lon: 2.1, mode: 'drive', members: ['p1'], max_minutes: 45,
  role: 'score', position: 0, geo_rev: 1, state: 'ready' };
const PARIS = { id: 'paris', label: 'Gare-Exemple', lat: 48.8, lon: 2.3, mode: 'transit', members: [], max_minutes: null,
  role: 'score', position: 1, geo_rev: 1, state: 'ready' };
const SCHOOL = { id: 'd_k3f9zq2m', label: 'École', lat: 48.85, lon: 2.2, mode: 'drive', members: ['p1', 'p2', 'm_k3f9zq2mab'],
  max_minutes: 20, role: 'info', position: 2, geo_rev: 1, state: 'pending' };

const registry = JSON.parse(readFileSync(new URL('../../app/appart/data/criteria.json', import.meta.url), 'utf8')).criteria;

function household(members, destinations = [DRIVE, PARIS]) {
  return {
    revision: 12, name: 'Notre foyer', members, destinations,
    thresholds: { rent_max: 2000, surface_min: 65, rooms_min: 3, ppm_min: 9, furnished: false, max_minutes: { drive: 45 },
      estimate_margin_min: 5 },
    criteria: [
      ...registry.map(c => ({ ...c, enabled: c.kind === 'base' || c.id === 'parking', available: c.id !== 'pets',
        weight: c.default_weight })),
      ...destinations.map(d => ({ id: d.id, label: d.label, group: 'Trajets', kind: 'destination', enabled: true,
        available: true, weight: 17 })),
    ],
    default_weights: { drive: 17, paris: 18, cost: 17 },
    region: { id: 'idf', label: 'Île-de-France', timezone: 'Europe/Paris', packs: ['fr'],
      map: { center: [2.2, 48.94], zoom: 11, emphasis_lines: ['RER A', 'Transilien J'] } },
    services: { enrich: false, routing: true, journeys: true },
    setup: { done: true, missing: [] },
  };
}

const meOf = (member, caps = {}) => ({ member, via: 'session', provider: 'google', email: null,
  capabilities: { write: true, score: member.scoring, settings: false, invite: false, ...caps }, token: null });

beforeEach(() => { H.setMe(null); H.setHousehold(null); });

test('before api/me and api/household: nothing known, every criterion applies', () => {
  assert.equal(H.me(), null);
  assert.equal(H.can('write'), false);
  assert.deepEqual(H.members(), []);
  assert.deepEqual(H.others(), []);
  assert.deepEqual(H.destinations(), []);
  assert.equal(H.dest('drive'), null);
  assert.equal(H.thresholds(), null);
  assert.deepEqual(H.criteria(), []);
  assert.equal(H.criterionOn('parking'), true);
  assert.equal(H.region(), null);
  assert.equal(H.memberName(null), 'Auteur inconnu');
});

test('one member: no other', () => {
  H.setHousehold(household([ALICE], [DRIVE]));
  H.setMe(meOf(ALICE));
  assert.deepEqual(H.members().map(m => m.id), ['p1']);
  assert.deepEqual(H.others(), []);
  assert.equal(H.me().name, 'Alice');
  assert.equal(H.dest('drive').mine, true);
  assert.equal(H.dest('drive').who, 'Alice');
});

test('two members: the other one, names, colours, capabilities', () => {
  H.setHousehold(household([ALICE, BRUNO]));
  H.setMe(meOf(BRUNO, { settings: true, invite: true }));
  assert.deepEqual(H.others().map(m => m.id), ['p1']);
  assert.equal(H.can('settings'), true);
  assert.equal(H.can('nothing'), false);
  assert.equal(H.memberName('p1'), 'Alice');
  assert.equal(H.memberName(undefined), 'Auteur inconnu');
  assert.equal(H.memberName('p9'), 'p9');
  assert.equal(H.memberColor('p2'), 1);
  assert.equal(H.memberColor('p9'), null);
  assert.equal(H.memberColor(null), null);
  const drive = H.dest('drive');
  assert.equal(drive.mine, false);                         // Bruno does not drive there
  assert.equal(drive.who, 'Alice');
  assert.equal(drive.label, 'Travail');
  const paris = H.dest('paris');
  assert.equal(paris.mine, true);                          // members [] = the whole household
  assert.equal(paris.who, null);
});

test('four members: viewers do not score, disabled members keep their name', () => {
  H.setHousehold(household([ALICE, BRUNO, CHLOE, DAVID, EVE], [DRIVE, PARIS, SCHOOL]));
  H.setMe(meOf(CHLOE));
  assert.deepEqual(H.members().map(m => m.id), ['p1', 'p2', 'm_k3f9zq2mab', 'm_x7r2p4n8cd']);
  assert.deepEqual(H.members({ scoring: true }).map(m => m.id), ['p1', 'p2', 'm_k3f9zq2mab']);
  assert.deepEqual(H.others().map(m => m.id), ['p1', 'p2']);
  assert.equal(H.memberName('m_h5j6k7m8nb'), 'Ève');       // disabled: still an author
  assert.equal(H.memberColor('m_x7r2p4n8cd'), 3);
  const school = H.dest('d_k3f9zq2m');
  assert.equal(school.who, 'Alice, Bruno et Chloé');
  assert.equal(school.mine, true);
  assert.equal(H.dest('nothing'), null);
});

test('destinations: labels, primary destination per mode, scored ones', () => {
  H.setHousehold(household([ALICE, BRUNO], [SCHOOL, DRIVE, PARIS].sort((a, b) => a.position - b.position)));
  assert.deepEqual(H.destinations().map(d => d.id), ['drive', 'paris', 'd_k3f9zq2m']);
  assert.equal(H.destLabel('paris'), 'Gare-Exemple');
  assert.equal(H.destLabel('nothing'), null);
  assert.equal(H.primaryDest('drive').id, 'drive');
  assert.equal(H.primaryDest('transit').id, 'paris');
  assert.equal(H.primaryDest('bike'), null);
  assert.deepEqual(H.scoredDests().map(d => d.id), ['drive', 'paris']);
  H.setHousehold(household([ALICE], [SCHOOL]));
  assert.equal(H.primaryDest('drive').id, 'd_k3f9zq2m');   // only an "info" one: still the primary
});

test('thresholds, criteria, region', () => {
  H.setHousehold(household([ALICE, BRUNO]));
  assert.equal(H.thresholds().rent_max, 2000);
  assert.equal(H.thresholds().estimate_margin_min, 5);
  assert.equal(H.criteria().length, registry.length + 2);
  assert.equal(H.criterionOn('cost'), true);
  assert.equal(H.criterionOn('parking'), true);
  assert.equal(H.criterionOn('office'), false);            // not enabled
  assert.equal(H.criterionOn('pets'), false);              // not available
  assert.equal(H.criterionOn('drive'), true);
  assert.equal(H.criterionOn('jacuzzi'), false);
  assert.deepEqual(H.region().map.center, [2.2, 48.94]);
});
