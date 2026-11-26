// Duplicate groups in the page: one card per flat, the cheapest publication first, user state of every member kept.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.Element ??= class {};              // util.js extends the DOM at import; nothing here renders
const { S, buildGroups, pubsText, priceGap, stateOf } = await import('../static/js/store.js');

const L = (key, o = {}) => ({ key, source: key.split(':')[0], source_id: key.split(':')[1], status: 'active', rent: 1500, photos: [], code: 'c' + key.length,
  first_seen: '2026-11-10T08:00:00Z', last_seen: '2026-11-12T08:00:00Z', removed_at: null, dup_group: null, dup: null,
  total_cost_month: null, total_cost_complete: false, energy_cost_month: null, summer: {}, aesthetic: {}, capped: {}, ...o });
const dup = (primary, kind = 'same') => ({ kind, primary, n: 2, basis: 'photos', n_photos: 5, desc_sim: 0.9 });
const nb = s => s.replace(/[\u00a0\u202f]/g, ' ');        // French number formatting uses narrow no-break spaces

test('one card per flat: the primary publication first, whatever the order and the photo counts', () => {
  const gs = buildGroups([
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false), photos: ['a', 'b', 'c'], dpe: 'C' }),
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true), first_seen: '2026-11-11T08:00:00Z' }),
    L('inli:alone')]);
  assert.equal(gs.length, 2);
  const g = gs.find(x => x.key === 'dup-3');
  assert.deepEqual(g.members.map(m => m.key), ['jinka:cheap', 'bienici:dear']);
  assert.equal(g.l.rent, 1580);                      // the card shows the cheapest price ...
  assert.equal(g.l.dpe, 'C');                        // ... and what only the other publication says
  assert.deepEqual(g.l.photos, ['a', 'b', 'c']);
  assert.equal(g.kind, 'same');
  assert.equal(g.firstSeen.toISOString(), '2026-11-10T08:00:00.000Z');
  assert.equal(nb(pubsText(g)), "Publiée 2 fois : aussi à 1 650 € sur Bien'ici (+70 €)");
  assert.equal(pubsText(gs.find(x => x.key === 'inli:alone')), null);
});

test('a flat published several times is dated from its EARLIEST first sighting: published again elsewhere, it is not new', () => {
  const day = d => `2026-11-${d}T08:00:00Z`;
  const [g] = buildGroups([
    L('jinka:again', { dup_group: 'dup-9', dup: dup(true), first_seen: day(17) }),                  // the publication the card shows: seen yesterday
    L('bienici:first', { dup_group: 'dup-9', dup: dup(false), first_seen: day('03') }),             // the same flat, seen two weeks before
    L('pap:gone', { dup_group: 'dup-9', dup: dup(false), first_seen: day('05'), status: 'removed', removed_at: day('09') }),
    L('seloger:nodate', { dup_group: 'dup-9', dup: dup(false), first_seen: null })]);
  assert.equal(g.members[0].key, 'jinka:again');
  assert.equal(g.firstSeen.toISOString(), '2026-11-03T08:00:00.000Z');
  // even when the earliest publication is the one that was withdrawn
  const [h2] = buildGroups([L('jinka:again', { dup_group: 'dup-8', dup: dup(true), first_seen: day(17) }), L('pap:gone', { dup_group: 'dup-8', dup: dup(false), first_seen: day('05'), status: 'removed', removed_at: day('09') })]);
  assert.equal(h2.firstSeen.toISOString(), '2026-11-05T08:00:00.000Z');
  assert.equal(buildGroups([L('inli:nodate', { first_seen: null })])[0].firstSeen, null);
});

test('price gap wording', () => {
  assert.equal(nb(priceGap({ rent: 1650 }, { rent: 1580 })), '+70 €');
  assert.equal(nb(priceGap({ rent: 1500 }, { rent: 1580.4 })), '−80 €');
  assert.equal(priceGap({ rent: 1580.3 }, { rent: 1580 }), 'même prix');
  assert.equal(priceGap({ rent: null }, { rent: 1580 }), null);
});

test('three publications, one removed, one without a known rent', () => {
  const [g] = buildGroups([
    L('bienici:a', { rent: 1580, dup_group: 'dup-1', dup: dup(true) }),
    L('jinka:b', { rent: null, dup_group: 'dup-1', dup: dup(false) }),
    L('inli:c', { rent: 1500, status: 'removed', removed_at: '2026-11-11T08:00:00Z', dup_group: 'dup-1', dup: dup(false) })]);
  assert.equal(g.status, 'active');                  // the flat is online as long as one publication is
  assert.equal(g.removedAt, null);
  assert.equal(nb(pubsText(g)), "Publiée 3 fois : aussi sur Jinka, à 1 500 € sur in'li (−80 €, retirée)");
});

test('a flat is removed only when every publication is, at the last removal', () => {
  const [g] = buildGroups([
    L('bienici:a', { status: 'removed', removed_at: '2026-11-09T08:00:00Z', dup_group: 'dup-1', dup: dup(true) }),
    L('jinka:b', { status: 'removed', removed_at: '2026-11-11T08:00:00Z', dup_group: 'dup-1', dup: dup(false) })]);
  assert.equal(g.status, 'removed');
  assert.equal(g.removedAt.toISOString(), '2026-11-11T08:00:00.000Z');
});

test('twin lots of one programme say so, with the floor of each', () => {
  const [g] = buildGroups([
    L('cdchabitat:1', { rent: 1592.43, floor: 1, dup_group: 'dup-265', dup: dup(true, 'lots') }),
    L('cdchabitat:2', { rent: 1599.49, floor: 2, dup_group: 'dup-265', dup: dup(false, 'lots') })]);
  assert.equal(g.kind, 'lots');
  assert.equal(nb(pubsText(g)), '2 lots jumeaux du même programme : aussi à 1 599 € sur CDC Habitat (2e étage, +7 €)');
});

test('the total cost of the card uses the energy estimate of another publication of the flat', () => {
  const [g] = buildGroups([
    L('jinka:cheap', { rent: 1440, total_cost_month: 1440, dup_group: 'dup-1', dup: dup(true) }),
    L('bienici:full', { rent: 1450, total_cost_month: 1568, total_cost_complete: true, energy_cost_month: 118, dup_group: 'dup-1', dup: dup(false) })]);
  assert.equal(g.l.rent, 1440);
  assert.equal(g.l.energy_cost_month, 118);
  assert.equal(g.l.total_cost_month, 1558);
  assert.equal(g.l.total_cost_complete, true);
});

test('a backend that names no primary: the best-documented member first, as before', () => {
  const [g] = buildGroups([L('inli:i', { dup_group: 'dup-1' }), L('bienici:b', { dup_group: 'dup-1', photos: ['a'] })]);
  assert.deepEqual(g.members.map(m => m.key), ['bienici:b', 'inli:i']);
  assert.equal(g.kind, 'same');
});

test('favourites, status and notes set on a non-primary publication show on the flat', () => {
  S.groups = buildGroups([
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true) }),
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false) })]);
  S.profile = 'p1'; S.legacy = false;
  S.states = { 'bienici:dear': { status: 'visite_prevue', favs: ['p1'], fav_at: { p1: '2026-11-11T10:00:00Z' }, thread: [{ id: 4, profile: 'p2', text: 'À rappeler', at: '2026-11-11T11:00:00Z' }], updated_at: '2026-11-11T10:00:00Z' } };
  const st = stateOf(S.groups[0]);
  assert.equal(S.groups[0].members[0].key, 'jinka:cheap');
  assert.equal(st.favourite, true);
  assert.deepEqual(st.favs, ['p1']);
  assert.equal(st.status, 'visite_prevue');
  assert.equal(st.thread.length, 1);
});

test('merged gallery: the full listing gives the union the server computed for the primary flat, each member keeps its own photos', async () => {
  const { photoNote, photoNotes } = await import('../static/js/store.js');
  // as api/listing gives it: addresses, and for each photo the positions in photos_pubs of the publications showing it
  const merged = { photos_merged: ['a', 'x', 'b', 'c'], photos_pubs: ['jinka:cheap', 'bienici:dear', 'seloger:third'], photos_sources: [[0, 1], [1], [0], [1, 2]],
    photos_unverified: [3], photos_own_at: [0, 2], photo_count_merged: 4, photo_count_main: 3, photo_count_hidden: 0 };
  const [g] = buildGroups([
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false), photos: ['a2', 'x', 'c'], photo_count: 3 }),
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true), photos: ['a', 'b'], photo_count: 2, ...merged }),
    L('seloger:third', { rent: 1700, dup_group: 'dup-3', dup: dup(false), photos: ['c3'], photo_count: 1 })]);
  assert.deepEqual(g.l.photos, ['a', 'x', 'b', 'c']);               // the union, in the server's order
  assert.equal(g.l.photo_count, 3);                                 // the photo the server could not compare is counted apart
  assert.deepEqual([g.l.photo_main, g.l.photo_loose, g.l.photo_hidden], [3, 1, 0]);
  assert.equal(g.l.photos_more, false);
  assert.deepEqual(g.l.photos_own_at, [0, 2]);                      // where the publication's own photos are in it
  assert.deepEqual(g.members.map(m => m.photos), [['a', 'b'], ['a2', 'x', 'c'], ['c3']]);      // own galleries untouched (review page, "Annonce d'origine")
  assert.equal(photoNote(g, 0), "Aussi dans l'annonce Bien'ici");
  assert.equal(photoNote(g, 1), "Photo de l'annonce Bien'ici");
  assert.equal(photoNote(g, 2), null);                              // only the publication shown has it
  assert.equal(photoNote(g, 3), "Photos de l'annonce Bien'ici, SeLoger, non comparées — peuvent répéter les précédentes");      // never received by the server: the separator
  assert.deepEqual(photoNotes(g).length, 4);
});

test('merged gallery in the list: only its size, with the primary; the card keeps the own photos until the full listing is fetched', async () => {
  const { photoNotes } = await import('../static/js/store.js');
  const [g] = buildGroups([
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false), photos: ['a2', 'x', 'c'], photo_count: 3 }),
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true), photos: ['a', 'b'], photo_count: 2, photo_count_merged: 11 })]);
  assert.deepEqual(g.l.photos, ['a', 'b']);
  assert.equal(g.l.photo_count, 11);                                // the carousel counter says the merged size
  assert.equal(g.l.photos_more, true);                              // ... and the card fetches the gallery at its first use
  assert.equal(photoNotes(g), null);
  // never taken from another member (another lot of a "lots" group), and absent means the own photos as before
  const [lots] = buildGroups([
    L('bienici:lot1', { dup_group: 'dup-9', dup: dup(true, 'lots'), photos: ['p1'], photo_count: 1 }),
    L('bienici:lot2', { dup_group: 'dup-9', dup: dup(false, 'lots'), photos: ['q1', 'q2'], photo_count: 2, photo_count_merged: 3,
      photos_merged: ['q1', 'q2', 'q3'], photos_pubs: ['bienici:lot2', 'jinka:lot2'], photos_sources: [[0], [0], [1]] })]);
  assert.deepEqual(lots.l.photos, ['p1']);
  assert.equal(lots.l.photo_count, 1);
  assert.equal(lots.l.photos_more, false);
  assert.equal(lots.l.photos_sources, null);
  assert.equal(lots.l.photos_merged, undefined);
});

test('merged gallery: photos never compared come last, are counted apart, and are shown on request when the rest is as large', async () => {
  const { photoCount, photoNotes, galleryExtra, looseText } = await import('../static/js/store.js');
  const full = { photos_merged: ['b1', 'b2', 'b3', 's1', 's2'], photos_pubs: ['bienici:b', 'seloger:s'], photos_sources: [[0], [0], [0], [1], [1]],
    photos_unverified: [3, 4], photos_own_at: [0, 1, 2], photo_count_merged: 5, photo_count_main: 3, photo_count_hidden: 2 };
  const pair = extra => buildGroups([
    L('bienici:b', { rent: 1500, dup_group: 'dup-5', dup: dup(true), photos: ['b1', 'b2', 'b3'], photo_count: 3, ...extra }),
    L('seloger:s', { rent: 1600, dup_group: 'dup-5', dup: dup(false), photos: ['s1', 's2'], photo_count: 2 })])[0];
  const g = pair(full);
  assert.deepEqual(g.l.photos, ['b1', 'b2', 'b3']);                 // collapsed by default ...
  assert.deepEqual(g.l.photos_all, ['b1', 'b2', 'b3', 's1', 's2']); // ... never dropped
  assert.equal(photoCount(g.l, 0, 3), '1 / 3 + 2 photos non comparées');
  const x = galleryExtra(g);
  assert.deepEqual([x.main, x.hidden, x.all().photos.length, x.all().notes[3]], [3, 2, 5, "Photos de l'annonce SeLoger, non comparées — peuvent répéter les précédentes"]);
  assert.deepEqual(photoNotes(g), [null, null, null]);
  // not collapsed (the server found too few compared photos): in the carousel, after the others, with their own count
  const open = pair({ ...full, photo_count_hidden: 0 });
  assert.deepEqual(open.l.photos, ['b1', 'b2', 'b3', 's1', 's2']);
  assert.equal(photoCount(open.l, 2, 5), '3 / 3 + 2 photos non comparées');
  assert.equal(photoCount(open.l, 3, 5), 'non comparée 1 / 2');
  assert.equal(looseText(1), '1 photo non comparée');
  // the list: the three counts only, with the primary
  const slim = pair({ photo_count_merged: 5, photo_count_main: 3, photo_count_hidden: 2 });
  assert.deepEqual([slim.l.photo_count, slim.l.photo_loose, slim.l.photo_hidden, slim.l.photos_more], [3, 2, 2, true]);
  assert.equal(photoCount(slim.l, 0, 3), '1 / 3 + 2 photos non comparées');
  // an ordinary gallery is counted as before
  const [alone] = buildGroups([L('inli:alone', { photos: ['a', 'b'], photo_count: 9 })]);
  assert.equal(photoCount(alone.l, 1, 2), '2 / 9');
  assert.equal(galleryExtra(alone), null);
});

test('aesthetic of a flat published twice: the basis stays with its own score, the floor with its own parquet answer', () => {
  const gs = buildGroups([
    L('jinka:photos', { dup_group: 'dup-9', dup: dup(true), aesthetic: { score: 0.8, parquet: 'yes', renovated_or_recent: null } }),      // interior photos, wood-look floor
    L('seloger:text', { dup_group: 'dup-9', dup: dup(false), aesthetic: { score: 0.5, parquet: null, renovated_or_recent: 'yes', basis: 'regle', floor: 'carrelage' } })]);
  assert.deepEqual(gs[0].l.aesthetic, { score: 0.8, parquet: 'yes', renovated_or_recent: 'yes' });
  // the other way round: the card's publication only has the rule estimate, another one a note of interior photos: the note wins
  const g2 = buildGroups([
    L('seloger:text', { dup_group: 'dup-8', dup: dup(true), aesthetic: { score: 0.5, parquet: null, renovated_or_recent: null, basis: 'regle' } }),
    L('jinka:photos', { dup_group: 'dup-8', dup: dup(false), aesthetic: { score: 0.8, parquet: 'no', renovated_or_recent: null, floor: 'carrelage' } }),
    L('inli:texte', { dup_group: 'dup-8', dup: dup(false), aesthetic: { score: 0.7, parquet: null, renovated_or_recent: null, basis: 'texte' } })]);
  assert.deepEqual(g2[0].l.aesthetic, { score: 0.8, parquet: 'no', renovated_or_recent: null, floor: 'carrelage' });
});

test('photo kinds: the viewer names the plan; the list only knows that the gallery opens on it', async () => {
  const { photoNotes, kindLabel } = await import('../static/js/store.js');
  // the list: one boolean, enough to name the first photo of a flat published once
  const [slim] = buildGroups([L('inli:alone', { photos: ['plan', 'p1', 'p2'], plan: true })]);
  assert.deepEqual(photoNotes(slim), ['Plan', null, null]);
  assert.equal(photoNotes(buildGroups([L('inli:none', { photos: ['p1', 'p2'] })])[0]), null);
  // the full listing: each photo's kind; logos and energy labels are not named, another unit's plan is
  const [full] = buildGroups([L('inli:alone', { photos: ['plan', '3d', 'p1', 'other', 'logo'], plan: true, photos_kinds: ['plan_own', 'plan_3d', null, 'plan_other', 'logo'] })]);
  assert.deepEqual(photoNotes(full), ['Plan', 'Plan 3D', null, 'Autre plan du programme', null]);
  assert.equal(kindLabel({ photos_kinds: ['plan_unknown'] }, 0), 'Plan');
  // a flat published twice: the kinds are the merged gallery's, next to where each photo is from
  const merged = { photos_merged: ['plan', 'a', 'b'], photos_merged_kinds: ['plan', null, null], photos_pubs: ['jinka:cheap', 'bienici:dear'], photos_sources: [[1], [0, 1], [0]],
    photo_count_merged: 3, plan: true };
  const [g] = buildGroups([
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false), photos: ['plan', 'a'], photos_kinds: ['plan', null], plan: true }),
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true), photos: ['a', 'b'], ...merged })]);
  assert.deepEqual(g.l.photos, ['plan', 'a', 'b']);
  assert.deepEqual(photoNotes(g), ["Plan · Photo de l'annonce Bien'ici", "Aussi dans l'annonce Bien'ici", null]);
  // before the merged gallery is fetched the card shows the publication's OWN first photo: not named from the flag
  const [early] = buildGroups([
    L('bienici:dear', { rent: 1650, dup_group: 'dup-3', dup: dup(false), photos: ['plan', 'a'], plan: true }),
    L('jinka:cheap', { rent: 1580, dup_group: 'dup-3', dup: dup(true), photos: ['a', 'b'], photo_count_merged: 3, plan: true })]);
  assert.equal(early.l.photos_more, true);
  assert.deepEqual(photoNotes(early), [null, null]);
  // never another publication's (another lot): the flag and the kinds go with the photos shown
  const [lots] = buildGroups([
    L('bienici:lot1', { rent: 1500, dup_group: 'dup-5', dup: dup(true, 'lots'), photos: ['p1'] }),
    L('jinka:lot2', { rent: 1600, dup_group: 'dup-5', dup: dup(false, 'lots'), photos: ['plan', 'q'], plan: true, photos_kinds: ['plan', null] })]);
  assert.ok(!lots.l.plan && photoNotes(lots) === null);
});

test('withdrawn only when every publication is removed; back online (reopened), the flat and its state are there again', () => {
  const pubs = (a, b) => [L('bienici:w1', { status: a, removed_at: a === 'removed' ? '2026-11-14T08:00:00Z' : null, dup_group: 'dup-w', dup: dup(true) }),
    L('jinka:w2', { status: b, removed_at: b === 'removed' ? '2026-11-15T08:00:00Z' : null, dup_group: 'dup-w', dup: dup(false) })];
  const one = l => buildGroups(l)[0];
  assert.equal(one(pubs('removed', 'active')).status, 'active');
  assert.equal(one(pubs('removed', 'missing')).status, 'missing');           // absent from the last walk: not withdrawn
  const gone = one(pubs('removed', 'removed'));
  assert.equal(gone.status, 'removed');
  assert.equal(gone.removedAt.toISOString(), '2026-11-15T08:00:00.000Z');
  // star, status and notes are stored per publication, never deleted with the ad: the same state before and after
  S.profile = 'p1';
  S.states = { 'bienici:w1': { status: 'visite', updated_at: '2026-11-12T08:00:00Z', thread: [{ id: 'n1', profile: 'p1', text: 'vu le 12', at: '2026-11-12T08:00:00Z' }], favs: ['p1'], fav_at: { p1: '2026-11-12T08:00:00Z' } } };
  const was = stateOf(gone), back = one(pubs('active', 'removed'));
  assert.equal(back.status, 'active');
  assert.equal(back.removedAt, null);
  assert.deepEqual(stateOf(back), was);
  assert.deepEqual([was.favourite, was.status, was.thread.map(n => n.text)], [true, 'visite', ['vu le 12']]);
  S.states = {}; S.profile = null;
});
