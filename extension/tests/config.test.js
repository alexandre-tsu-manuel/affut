// node --test tests/        (the server-driven configuration: its validator, and every rule interpreter run against a
// served document — the shipped web/dash/capture_config.json, and an INVENTED site on an invented host)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const C = require('../lib/core.js');
const BUILTIN = require('../lib/config.builtin.js');

const SHIPPED = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'web', 'dash', 'capture_config.json'), 'utf8'));
const clone = o => JSON.parse(JSON.stringify(o));
const R = (re, flags) => (flags ? { re, flags } : { re });

// An invented site: ads /bien/<slug>-x<digits>, searches /chercher/..., result pages ?p=N, photos on img.annonces-test.example
function invented(over) {
  return Object.assign({
    id: 'testimmo', label: 'TestImmo', validated: true, enabled: true, domain: 'annonces-test.example', hosts: ['www.annonces-test.example'],
    matches: ['https://www.annonces-test.example/*'],
    ad_paths: [{ re: '^/bien/[a-z0-9-]+-(x\\d{4,})/?$', flags: 'i', group: 1 }],
    search_paths: [R('^/chercher(?:/|$)', 'i')],
    private_paths: [R('^/client/', 'i')],
    pagination: { mode: 'param', param: 'p', first: 1, max_page: 50, total: { kind: 'json', path: 'search.count' } },
    ad_data: [{ kind: 'json', ad_path: 'bien', id_path: 'ref', gallery: [{ path: 'photos', item: 'src' }], authoritative: true }],
    dom: { gallery: '.galerie img', exclude: ['.similaires'] },
    cards: { selector: '.carte', link: 'a.titre' },
    photos: { hosts: ['img.annonces-test.example'], path_require: R('^/p/'), key_path: { re: '^/p/(?:\\d+x\\d+/)?(.+)$', group: 1 },
      rank: [{ re: '^/p/(\\d+)x(\\d+)/', dims: true }], rank_default: 9000, max_per_ad: 5 },
    gone: { phrases: [R('ce logement a trouvé preneur')] },
    challenge: { titles: [R('^contrôle de sécurité', 'i')] },
    autopilot: { intervalS: 45, runCap: 20 },
  }, over || {});
}
function withSite(site, base) {
  const doc = clone(base || SHIPPED);
  doc.config_version = 7;
  doc.sites.push(site || invented());
  return doc;
}
const use = doc => { const v = C.useConfig(doc, { extVersion: '0.5.0' }); assert.deepEqual(v.errors, []); return v; };
test.afterEach(() => C.resetConfig());

const T = 'https://www.annonces-test.example', PAP = 'https://www.pap.fr';
const PAP_SEARCH = PAP + '/annonce/location-appartement-maison-vide-ville-inventee-78-g111g222-a-partir-du-3-pieces-entre-1000-et-2000-euros';

test('config: the built-in document is the server\'s file reduced to the built-in sites, metadata included', () => {
  // lib/config.builtin.js is generated from web/dash/capture_config.json: a config_version or updated_at that moved
  // on without it makes the offline fallback report (popup, captures) another version than the rules it applies
  const expected = { ...SHIPPED, sites: SHIPPED.sites.filter(s => ['leboncoin', 'seloger'].includes(s.id)) };
  assert.deepEqual(BUILTIN, expected, 'lib/config.builtin.js is stale: run python3 extension/build.py --builtin');
});

test('config: the built-in document and the shipped server document are valid; the built-in sites are the server\'s', () => {
  assert.deepEqual(C.validateConfig(BUILTIN, { extVersion: '0.5.0' }), { ok: true, errors: [], needsUpdate: false });
  assert.deepEqual(C.validateConfig(SHIPPED, { extVersion: '0.5.0', serverHost: 'affut.example.net' }), { ok: true, errors: [], needsUpdate: false });
  assert.deepEqual(BUILTIN.sites.map(s => s.id), ['leboncoin', 'seloger']);
  for (const b of BUILTIN.sites) assert.deepEqual(SHIPPED.sites.find(s => s.id === b.id), b, b.id + ': run build.py --builtin');
  assert.deepEqual(SHIPPED.defaults, BUILTIN.defaults);
  assert.deepEqual(SHIPPED.limits, BUILTIN.limits);
  assert.deepEqual(Object.keys(SHIPPED), ['config_version', 'schema', 'updated_at', 'min_ext', 'limits', 'defaults', 'sites']);
  const pap = SHIPPED.sites.find(s => s.id === 'pap');
  assert.equal(pap.validated, true);                      // validated on real captures and on the real walk of 2026-11-17 (config v5)
  assert.equal(pap.pagination.mode, 'scroll');
  assert.equal(pap.walk.can_complete, true);
  // the document is data: no key or value that could be code
  assert.ok(!/function|=>|javascript:|<script/i.test(JSON.stringify(SHIPPED)));
  assert.equal(C.configInfo().builtin, true);
  assert.deepEqual(C.configInfo().sites.map(s => s.id), ['leboncoin', 'seloger']);
});

test('config: patterns are checked statically — length, shared syntax, catastrophic shapes — and must compile', () => {
  for (const ok of ['^/ad/[a-z0-9_-]+/(\\d{6,})(?:\\.htm)?/?$', '^/(?:[a-z0-9_-]+/)*(\\d{6,})\\.htm/?$', '^/annonce/[a-z-]+/(?:[^/]+/)+((?=[A-Z0-9]*\\d)[A-Z0-9]{8,16})/?$',
    '^(?:utm_.*|at_.*|gclid)$', 'a{2,5}b', '[)(*+]+x', 'x{', '^.{0,200}$']) assert.equal(C.regexProblem(ok, 'i'), null, ok);
  for (const bad of ['(a+)+', '(a*)*b', '(?:a+)*', '([a-z]+)*$', '(.*a)+', '(a|b+)*c', '(a+b?)+', '((a+))+', '(a{2,})+', '(', 'a)', '[a-', '(?<=a)b', '(?<n>a)', '(a)\\1', '\\p{L}+',
    'a{5000}', 'a*b*c*d*e*f*g*h*i*j*k*', 'x'.repeat(601), '']) assert.ok(C.regexProblem(bad), bad);
  assert.ok(C.regexProblem('abc', 'g'));
  assert.ok(C.regexProblem('abc', 'is'));
  assert.ok(C.regexProblem(null));
  // every pattern of the shipped document passes, and none takes time on a hostile input
  const all = [];
  JSON.stringify(SHIPPED, (k, v) => { if (v && typeof v === 'object' && typeof v.re === 'string') all.push(v); return v; });
  assert.ok(all.length > 30);
  const hostile = ['a'.repeat(4000), '/a'.repeat(2000), 'a-'.repeat(2000) + '!', ' '.repeat(4000), '1'.repeat(4000)];
  const t0 = Date.now();
  for (const p of all) { assert.equal(C.regexProblem(p.re, p.flags), null, p.re); const rx = new RegExp(p.re, p.flags || ''); hostile.forEach(h => rx.test(h)); }
  assert.ok(Date.now() - t0 < 2000, 'patterns ran in ' + (Date.now() - t0) + ' ms');
});

test('config: an invalid document is refused and the one in force stays', () => {
  use(withSite());
  assert.deepEqual(C.AP_SITES, ['leboncoin', 'seloger', 'pap', 'testimmo']);
  const bad = [
    ['not an object', () => 'x'],
    ['no sites', d => { d.sites = []; }],
    ['unknown schema', d => { d.schema = 2; }],
    ['bad version', d => { d.config_version = 'x'; }],
    ['bad pattern', d => { d.sites[3].ad_paths[0].re = '('; }],
    ['catastrophic pattern', d => { d.sites[3].search_paths.push(R('^/(a+)+$')); }],
    ['pattern with flags g', d => { d.sites[3].search_paths[0].flags = 'g'; }],
    ['bad site id', d => { d.sites[3].id = 'Test Immo'; }],
    ['host outside the domain', d => { d.sites[3].hosts = ['www.autre-site.example']; d.sites[3].matches = ['https://www.autre-site.example/*']; }],
    ['matches wider than the hosts', d => { d.sites[3].matches = ['https://*/*']; }],
    ['matches of another scheme', d => { d.sites[3].matches = ['http://www.annonces-test.example/*']; }],
    ['domain too wide', d => { d.sites[3].domain = 'co.uk'; d.sites[3].hosts = ['www.co.uk']; d.sites[3].matches = ['https://www.co.uk/*']; }],
    ['two sites, one domain', d => { d.sites.push(invented({ id: 'copie' })); }],
    ['a new site on a built-in site\'s domain', d => { d.sites[3].domain = 'pro.leboncoin.fr'; d.sites[3].hosts = ['pro.leboncoin.fr']; d.sites[3].matches = ['https://pro.leboncoin.fr/*']; }],
    ['a built-in site moved to another domain', d => { d.sites[0].domain = 'banque.example'; d.sites[0].hosts = ['www.banque.example']; d.sites[0].matches = ['https://www.banque.example/*']; }],
    ['image host that is a page host', d => { d.sites[3].photos.hosts = ['www.leboncoin.fr']; }],
    ['unknown pagination mode', d => { d.sites[3].pagination.mode = 'click'; }],
    ['path pages without groups', d => { d.sites[3].pagination.path_pages = { re: '^/chercher/(.+)$' }; }],
    ['path pages with a catastrophic pattern', d => { d.sites[3].pagination.path_pages = { re: '^/(a+)+-(\\d)$', base_group: 1, page_group: 2, canonical: '/chercher/' }; }],
    ['path pages with a bad prefix', d => { d.sites[3].pagination.path_pages = { re: '^/chercher/(.+?)(?:-(\\d{1,3}))?$', base_group: 1, page_group: 2, canonical: 'https://x/' }; }],
    ['card batch that is not a data- attribute', d => { d.sites[3].cards.batch = { selector: '.lot', attr: 'onclick' }; }],
    ['param mode without a parameter', d => { delete d.sites[3].pagination.param; }],
    ['selector with markup', d => { d.sites[3].cards.selector = '<script>'; }],
    ['blob path that is not a.b.c', d => { d.sites[3].ad_data[0].ad_path = 'a[0].b'; }],
    ['authoritative blob without an id check', d => { delete d.sites[3].ad_data[0].id_path; }],
    ['gone on another status', d => { d.sites[3].gone.statuses = [500]; }],
    ['start search on another host', d => { d.sites[3].autopilot.start_search = 'https://www.leboncoin.fr/recherche'; }],
    ['label with markup', d => { d.sites[3].label = '<b>x</b>'; }],
  ];
  for (const [name, change] of bad) {
    let doc = withSite();
    const r = change(doc);
    if (typeof r === 'string') doc = r;
    const v = C.useConfig(doc, { extVersion: '0.5.0' });
    assert.equal(v.ok, false, name);
    assert.ok(v.errors.length >= 1 && v.errors.every(e => typeof e === 'string'), name);
    assert.deepEqual(C.AP_SITES, ['leboncoin', 'seloger', 'pap', 'testimmo'], name + ': the previous configuration stays');
    assert.equal(C.configInfo().config_version, 7, name);
  }
  // too big a document; the server's own address as a site
  const big = withSite(); big.sites[3].note = 'x'.repeat(250000);
  assert.equal(C.validateConfig(big).ok, false);
  assert.equal(C.validateConfig(withSite(), { serverHost: 'api.annonces-test.example' }).ok, false);
  assert.equal(C.validateConfig(withSite(), { serverHost: 'affut.example.net' }).ok, true);
});

test('config: min_ext above this extension is not applied and asks for an update', () => {
  const doc = withSite(); doc.min_ext = '0.6.0';
  const v = C.useConfig(doc, { extVersion: '0.5.0' });
  assert.equal(v.ok, false); assert.equal(v.needsUpdate, true);
  assert.match(v.errors[0], /mise à jour de l'extension nécessaire/);
  assert.deepEqual(C.AP_SITES, ['leboncoin', 'seloger']);
  assert.equal(C.validateConfig(doc, { extVersion: '0.6.0' }).ok, true);
  assert.equal(C.validateConfig(doc, { extVersion: '0.10.0' }).ok, true);
  assert.equal(C.cmpVersion('0.5.0', '0.10.0'), -1); assert.equal(C.cmpVersion('1.0.0', '0.99.9'), 1); assert.equal(C.cmpVersion('0.5', '0.5.0'), 0);
  const future = withSite(); future.schema = 2;
  assert.deepEqual([C.validateConfig(future).ok, C.validateConfig(future).needsUpdate], [false, true]);
});

test('config: caps cannot exceed the hard maxima', () => {
  const over = [
    d => { d.limits.payload = C.LIMITS_HARD.payload + 1; }, d => { d.limits.html = 10e6; }, d => { d.limits.blobs = 0; }, d => { delete d.limits.text; },
    d => { d.defaults.photos.max_per_ad = 31; }, d => { d.sites[3].photos.max_per_ad = 500; }, d => { d.sites[3].photos.min_side = 10; },
    d => { d.sites[3].cards.max = 201; }, d => { d.sites[3].cards.text_max = 100000; },
    d => { d.defaults.autopilot.intervalS = 1; }, d => { d.sites[3].autopilot.intervalS = 0; }, d => { d.sites[3].autopilot.runCap = 501; },
    d => { d.sites[3].autopilot.dayCap = 100000; }, d => { d.sites[3].autopilot.dayCap = 0; }, d => { d.sites[3].autopilot.resumeH = 0.1; },
    d => { d.defaults.walk.max_pages = 501; }, d => { d.defaults.walk.max_ads_per_page = 1000; }, d => { d.defaults.walk.resume_ms = 86400000; },
    d => { d.sites[2].pagination.max_cards = 201; }, d => { d.sites[2].pagination.max_steps = 5000; }, d => { d.sites[2].pagination.step_ms = 50; },
    d => { d.sites[2].pagination.max_updates = 500; }, d => { d.sites[3].pagination.max_page = 501; },
  ];
  over.forEach((change, i) => { const doc = withSite(); change(doc); assert.equal(C.validateConfig(doc).ok, false, 'case ' + i); });
  // lower caps are fine, and are applied
  const doc = withSite(); doc.limits.html = 1000; doc.limits.payload = 50000; doc.sites[3].photos.max_per_ad = 2;
  use(doc);
  assert.equal(C.LIMITS.html, 1000);
  assert.equal(C.distill('<p>' + 'x'.repeat(5000) + '</p>').html_truncated, true);
  assert.equal(C.siteRules('testimmo').photos.maxPerAd, 2);
  assert.ok(C.utf8Length(JSON.stringify(C.fitPayload({ url: T + '/bien/a-x1234', text: 'é'.repeat(100000), json: [] }))) <= 50000);
});

test('config: forbidden paths and stop rules can only be added, never removed', () => {
  // a document whose rules call account pages "ads" or "searches": they stay private
  const doc = withSite(invented({ ad_paths: [{ re: '^/(?:compte|bien)/[a-z0-9-]+-(x\\d{4,})/?$', flags: 'i', group: 1 }], search_paths: [R('^/(?:chercher|messages|mon-compte|client)(?:/|$)', 'i')] }));
  doc.sites[0].search_paths.push(R('^/compte', 'i'));
  use(doc);
  for (const u of [T + '/compte/maison-x12345', T + '/messages', T + '/mon-compte/x', T + '/client/dossier', 'https://www.leboncoin.fr/compte/part/mes-annonces', 'https://www.leboncoin.fr/messages']) {
    assert.deepEqual(C.detectPageType(u, { ldTypes: ['Apartment'], nextPage: '/ad' }), { type: 'other', basis: 'private' }, u);
    assert.equal(C.externalId(u), null, u); assert.equal(C.apKind(u), null, u); assert.equal(C.searchSignature(u), null, u); assert.equal(C.isAllowedAdUrl(u), false, u);
  }
  assert.equal(C.stopDetail({ url: T + '/client/x', title: 'x', text: 'y'.repeat(3000) }).reason, 'login');
  // added private patterns work (per site, and for every site); there is no key that removes one
  assert.equal(C.isPrivatePath('/client/x', 'testimmo'), true); assert.equal(C.isPrivatePath('/client/x', 'leboncoin'), false);
  const more = withSite(); more.defaults.private_segments = [R('^coffre-fort$', 'i')];
  use(more);
  assert.equal(C.isPrivatePath('/coffre-fort/x'), true); assert.equal(C.detectPageType('https://www.leboncoin.fr/coffre-fort/x').basis, 'private');
  assert.equal(C.isPrivatePath('/compte'), true);
  // challenge rules: a document without one of the built-in patterns, statuses, or with weaker thresholds, is refused
  const weaker = [
    d => { d.defaults.challenge.frame_wall = []; }, d => { d.defaults.challenge.titles[0].re = '^just a moment'; }, d => { delete d.defaults.challenge.phrases; },
    d => { d.defaults.challenge.frame_form = [R('hcaptcha\\.com', 'i')]; }, d => { d.defaults.challenge.statuses = [429]; }, d => { delete d.defaults.challenge; },
    d => { d.defaults.challenge.thresholds.shortText = 10; }, d => { d.defaults.challenge.thresholds.frameW = 2000; }, d => { d.defaults.challenge.thresholds.cover = 0.99; },
    d => { d.defaults.challenge.thresholds.cards = 0; }, d => { d.sites[3].challenge.thresholds = { titleText: 10 }; }, d => { d.defaults.challenge.thresholds.confirmMs = 600000; },
  ];
  weaker.forEach((change, i) => { const d = withSite(); change(d); assert.equal(C.validateConfig(d).ok, false, 'weaker ' + i); });
  // stronger is accepted: one more title for one site, a longer "short page"
  const stronger = withSite(); stronger.defaults.challenge.thresholds.shortText = 3000; stronger.defaults.challenge.phrases.push(R('accès suspendu', 'i'));
  use(stronger);
  assert.equal(C.stopDetail({ url: T + '/chercher', title: 'Contrôle de sécurité', text: 'x' }).rule, 'title');
  assert.equal(C.stopDetail({ url: 'https://www.leboncoin.fr/recherche', title: 'Contrôle de sécurité', text: 'x' }), null, 'a site\'s own title does not apply to another site');
  assert.equal(C.stopDetail({ url: 'https://www.leboncoin.fr/recherche', title: 'x', text: 'Accès suspendu ' + 'y'.repeat(2000), cards: 0 }).rule, 'text');
  assert.equal(C.stopDetail({ url: T + '/chercher', title: 'Just a moment...', text: '' }).rule, 'title');
});

test('config: nothing is captured on a host the owner did not approve, whatever the document names', () => {
  use(withSite());
  const none = new Set(), base = new Set(['www.leboncoin.fr', 'www.seloger.com']);
  for (const u of [T + '/bien/maison-x12345', T + '/chercher', PAP_SEARCH, PAP + '/annonces/appartement-ville-r451234567']) {
    assert.ok(C.detectPageType(u).type !== 'other', u);                    // the rules know the page ...
    assert.equal(C.mayCapture(u, base), false, u);                          // ... and that is not enough
    assert.equal(C.mayCapture(u, none), false); assert.equal(C.mayCapture(u, null), false);
  }
  assert.equal(C.mayCapture('https://www.leboncoin.fr/ad/locations/2912345678', base), true);
  assert.equal(C.mayCapture(T + '/chercher', new Set([...base, 'www.annonces-test.example'])), true);
  assert.equal(C.mayCapture(T + '/chercher', ['www.annonces-test.example']), true);
  assert.equal(C.mayCapture('https://m.annonces-test.example/chercher', new Set(['www.annonces-test.example', 'm.annonces-test.example'])), false, 'not a configured page host');
  assert.equal(C.mayCapture('http://www.annonces-test.example/chercher', new Set(['www.annonces-test.example'])), false);
  assert.equal(C.mayCapture('https://evil.example/chercher', new Set(['evil.example'])), false, 'approved host but no configured site');
  assert.deepEqual(C.siteOrigins('testimmo'), { pages: ['https://www.annonces-test.example/*'], images: ['https://img.annonces-test.example/*'] });
  assert.deepEqual(C.siteOrigins('pap'), { pages: ['https://www.pap.fr/*'], images: ['https://cdn.pap.fr/*'] });
  assert.deepEqual(C.siteOrigins('nope'), { pages: [], images: [] });
  // a disabled site is no site at all
  const off = withSite(invented({ enabled: false }));
  use(off);
  assert.equal(C.siteOf(T + '/chercher'), null);
});

test('rules from a served document: page type, ad id, private paths of a site the extension did not know', () => {
  assert.equal(C.siteOf(T + '/bien/maison-x12345'), null, 'unknown before the document');
  use(withSite());
  assert.equal(C.siteOf(T + '/bien/maison-x12345'), 'testimmo');
  assert.deepEqual(C.detectPageType(T + '/bien/maison-3-pieces-x12345?utm=1'), { type: 'ad', basis: 'url' });
  assert.equal(C.externalId(T + '/bien/maison-3-pieces-x12345'), 'x12345');
  assert.deepEqual(C.detectPageType(T + '/chercher/location?ville=a&p=3'), { type: 'search', basis: 'url' });
  assert.deepEqual(C.detectPageType(T + '/aide'), { type: 'other', basis: 'none' });
  assert.deepEqual(C.detectPageType(T + '/aide', { ldTypes: ['Apartment'] }), { type: 'ad', basis: 'hint' }, 'unknown shape: the page hints still capture it');
  assert.deepEqual(C.detectPageType(T + '/client/x', { ldTypes: ['Apartment'] }), { type: 'other', basis: 'private' });
  assert.equal(C.apKind(T + '/chercher/location'), 'search'); assert.equal(C.apSite(T + '/bien/a-x12345'), 'testimmo');
  assert.equal(C.apKind('https://m.annonces-test.example/chercher'), null);
  assert.equal(C.normalizeServer(T).error, 'Cette adresse est celle d\'un site d\'annonces, pas celle d\'Affût.');
  // the same rules, changed on the server: the next document corrects them, with no change of the extension
  const fixed = withSite(invented({ ad_paths: [{ re: '^/logement/(\\d{5,})$', group: 1 }] })); fixed.config_version = 8;
  use(fixed);
  assert.equal(C.externalId(T + '/bien/maison-3-pieces-x12345'), null);
  assert.equal(C.externalId(T + '/logement/778899'), '778899');
  assert.equal(C.configInfo().config_version, 8);
});

test('rules from the shipped document: PAP pages (hypotheses) — a /annonce/…g<digits>… slug is a search, …-r<digits> an ad', () => {
  use(clone(SHIPPED));
  assert.deepEqual(C.detectPageType(PAP_SEARCH), { type: 'search', basis: 'url' });
  assert.deepEqual(C.detectPageType(PAP + '/annonce/locations-appartement-ville-78-g43301'), { type: 'search', basis: 'url' });
  assert.deepEqual(C.detectPageType(PAP + '/annonces/appartement-ville-inventee-78300-r451234567'), { type: 'ad', basis: 'url' });
  assert.equal(C.externalId(PAP + '/annonces/appartement-ville-inventee-78300-r451234567'), 'r451234567');
  assert.equal(C.externalId(PAP_SEARCH), null);
  assert.deepEqual(C.detectPageType(PAP + '/'), { type: 'other', basis: 'none' });
  assert.deepEqual(C.detectPageType(PAP + '/quelque-chose', { ldTypes: ['Apartment'] }), { type: 'ad', basis: 'hint' });
  for (const p of ['/espace-proprietaire', '/mon-compte', '/messagerie/1', '/utilisateur/alertes?email=x', '/annonceur/x', '/deposer-une-annonce']) {
    assert.deepEqual(C.detectPageType(PAP + p, { ldTypes: ['Apartment'] }), { type: 'other', basis: 'private' }, p);
  }
  // the search is its path: every query parameter is dropped (= appart/captures.py search_signature)
  const sig = 'pap ' + new URL(PAP_SEARCH).pathname + '?';
  assert.equal(C.searchSignature(PAP_SEARCH), sig);
  assert.equal(C.searchSignature(PAP_SEARCH + '/?a=63604703&utm_source=x&page=2#top'), sig);
  assert.equal(C.searchSignature(PAP + '/annonces/appartement-ville-r451234567'), null);
  // leboncoin / seloger signatures are what they were
  assert.equal(C.searchSignature('https://www.leboncoin.fr/recherche?b=2,1&page=3&from=x&a=1'), 'leboncoin /recherche?a=1&b=1,2');
  // pages numbered in the path (real capture of 2026-11-17): /annonce/<slug>-N, then /proximite/<slug>-N when the
  // site widens the search; all of them are the same search, page 1 of which is /annonce/<slug>
  const PROX = PAP_SEARCH.replace('/annonce/', '/proximite/') + '-7';
  assert.deepEqual(C.detectPageType(PROX), { type: 'search', basis: 'url' });
  assert.deepEqual(C.detectPageType(PAP_SEARCH + '-3'), { type: 'search', basis: 'url' });
  assert.equal(C.searchSignature(PROX), sig); assert.equal(C.searchSignature(PAP_SEARCH + '-3/'), sig); assert.equal(C.searchSignature(PAP_SEARCH.toUpperCase().replace('HTTPS://WWW.PAP.FR', PAP)), sig);
  assert.deepEqual([C.searchPage(PAP_SEARCH), C.searchPage(PAP_SEARCH + '-3'), C.searchPage(PROX), C.searchPage(PAP_SEARCH + '?page=9')], [1, 3, 7, 1]);
  assert.equal(C.searchFirstUrl(PROX + '?a=1#x'), PAP_SEARCH); assert.equal(C.searchFirstUrl(PAP_SEARCH + '-5'), PAP_SEARCH);
  assert.deepEqual(C.pathKey(PROX), { path: new URL(PAP_SEARCH).pathname, page: 7, canonical: false });
  assert.equal(C.pathKey(PAP + '/annonces/appartement-ville-r451234567'), null);
  assert.equal(C.walkMode('pap'), 'param'); assert.equal(C.walkMode('leboncoin'), 'param');
  // the next page is the page's own link to page N + 1 of the same search — never built by hand, never a /proximite/ page
  const links = [PAP + '/', PAP_SEARCH + '-3', PAP_SEARCH + '-2', PAP_SEARCH + '-2', PROX, PAP + '/annonce/location-autre-ville-g999-2', PAP + '/annonces/appartement-ville-r451234567'];
  assert.deepEqual(C.searchNext(PAP_SEARCH, { results: 10, links }), { url: PAP_SEARCH + '-2', end: null });
  assert.deepEqual(C.searchNext(PAP_SEARCH + '-2', { results: 10, links }), { url: PAP_SEARCH + '-3', end: null });
  assert.deepEqual(C.searchNext(PAP_SEARCH + '-3', { results: 4, links: links.concat(PAP_SEARCH.replace('/annonce/', '/proximite/') + '-4') }), { url: null, end: 'last-page' });
  assert.deepEqual(C.searchNext(PAP_SEARCH, { results: 10, links: [PAP_SEARCH + '-3'] }), { url: null, end: 'bad-next' }, 'a later page is linked, the next one is not');
  assert.deepEqual(C.searchNext(PAP_SEARCH, { results: 10 }), { url: null, end: 'last-page' }, 'a search of one page');
  assert.deepEqual(C.searchNext(PAP_SEARCH + '-2', { results: 0, links }), { url: null, end: 'no-new-ads' });
  assert.deepEqual(C.searchNext(PROX, { results: 5, links }), { url: null, end: 'bad-next' }, 'the widened continuation is never walked');
  assert.equal(C.nextSearchUrl(PAP_SEARCH), null);
  // Cloudflare-like interstitial: stops like any challenge
  assert.equal(C.stopDetail({ url: PAP_SEARCH, title: 'Un instant…', text: 'Vérification que vous êtes humain. Cette opération peut prendre quelques secondes.', status: 403 }).reason, 'challenge');
  assert.equal(C.stopDetail({ url: PAP_SEARCH, title: 'Just a moment...', text: '' }).rule, 'title');
  assert.equal(C.stopDetail({ url: PAP_SEARCH, title: 'PAP', text: 'x', frames: [{ src: 'https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile', w: 300, h: 150, visible: true, cover: 0.1 }] }).rule, 'frame-wall');
  assert.equal(C.stopDetail({ url: PAP_SEARCH, title: 'PAP', text: 'x'.repeat(200), status: 403 }).rule, 'status');
  assert.equal(C.stopDetail({ url: PAP_SEARCH, title: 'Location appartement', text: 'y'.repeat(5000), cards: 12 }), null);
  // photos: only its image host, and only once approved (see mayCapture / grants)
  assert.equal(C.photoInfo('https://cdn.pap.fr/photos/pap/aa/bb/0123456789abcdef0123456789abcdef/x-p1.jpg').site, 'pap');
  assert.equal(C.photoInfo('https://cdn.pap.fr/static/logo.svg'), null);
  assert.equal(C.photoInfo('https://autre.pap.fr/photos/a.jpg'), null);
  // the autopilot's start search set on a server (an invented one here): a search of that site by the rules
  const doc = clone(SHIPPED); doc.config_version = 8;
  doc.sites.find(s => s.id === 'pap').autopilot = { start_search: PAP_SEARCH };
  use(doc);
  const own = C.siteRules('pap').ap.startSearch;
  assert.equal(own, PAP_SEARCH);
  assert.equal(C.apKind(own), 'search'); assert.equal(C.apSite(own), 'pap');
});

test('config: autopilot.allowed — served per site by the server, a boolean, off when absent', () => {
  // absent (a file as written, or a 0.5-era server): not allowed
  use(withSite());
  for (const id of C.AP_SITES) assert.equal(C.siteRules(id).ap.allowed, false, id);
  // served true for one site only
  const doc = withSite(); doc.sites[3].autopilot.allowed = true; doc.sites[0].autopilot = Object.assign({}, doc.sites[0].autopilot, { allowed: false });
  use(doc);
  assert.equal(C.siteRules('testimmo').ap.allowed, true);
  assert.equal(C.siteRules('leboncoin').ap.allowed, false);
  // a string or a number is not a yes; the defaults cannot allow every site at once
  for (const bad of ['true', 1, 'oui']) {
    const d = withSite(); d.sites[3].autopilot.allowed = bad;
    assert.equal(C.validateConfig(d).ok, false, String(bad));
  }
  const d = withSite(); d.defaults.autopilot = Object.assign({}, d.defaults.autopilot, { allowed: true });
  const v = C.validateConfig(d);
  assert.equal(v.ok, false); assert.ok(v.errors.some(e => /propre à chaque site/.test(e)), v.errors.join(' | '));
});

test('rules: pagination modes — param (any parameter name), scroll, none', () => {
  use(withSite());
  const s = T + '/chercher/location?ville=a';
  assert.deepEqual(C.searchNext(s, { results: 3 }), { url: s + '&p=2', end: null });
  assert.deepEqual(C.searchNext(s + '&p=2&page=9', { results: 3 }), { url: s + '&p=3&page=9', end: null }, '`page` is not this site\'s parameter');
  assert.deepEqual(C.searchNext(s + '&p=50', { results: 3 }), { url: null, end: 'page-limit' });
  assert.deepEqual(C.searchNext(s + '&p=2', { results: 0 }), { url: null, end: 'no-new-ads' });
  assert.deepEqual(C.searchNext(s + '&p=4', { results: 2, max_pages: 4 }), { url: null, end: 'last-page' });
  assert.equal(C.searchPage(s), 1); assert.equal(C.searchPage(s + '&p=6'), 6); assert.equal(C.searchPage(s + '&p=x'), null);
  assert.equal(C.searchFirstUrl(s + '&p=6'), s);
  assert.deepEqual(C.searchNav('testimmo', [{ kind: 'json', text: '{"search":{"count":41}}' }]), { max_pages: null, total: 41 });
  assert.deepEqual(C.searchNav('testimmo', [{ kind: 'ld_json', text: '{"search":{"count":41}}' }, { kind: 'json', text: 'nope' }]), { max_pages: null, total: null });
  // leboncoin unchanged: page=N
  assert.equal(C.nextSearchUrl('https://www.leboncoin.fr/recherche?category=10', {}), 'https://www.leboncoin.fr/recherche?category=10&page=2');
  assert.deepEqual(C.searchNav('leboncoin', [{ kind: 'next_data', text: '{"props":{"pageProps":{"searchData":{"total":412,"max_pages":12}}}}' }]), { max_pages: 12, total: 412 });
  // none: one page, nothing after it
  use(withSite(invented({ pagination: { mode: 'none' } })));
  assert.deepEqual(C.searchNext(s + '&p=2', { results: 3 }), { url: null, end: 'single-view' });
  assert.equal(C.searchPage(s + '&p=6'), 1); assert.equal(C.searchFirstUrl(s + '&p=6'), s + '&p=6');
});

test('rules: scroll — steps until the list is at its end, a marker, a cap or a "see more" control; cumulative cards', () => {
  use(withSite(invented({ pagination: { mode: 'scroll', step_ms: 400, quiet_steps: 3, max_steps: 12, max_cards: 10, max_updates: 20 } })));
  const run = seq => { let st = {}, end = null, n = 0; for (const seen of seq) { const r = C.scrollStep('testimmo', st, seen); st = r.st; end = r.end; n++; if (end) break; } return { end, n, st }; };
  const grow = [2, 4, 6, 6, 6, 6].map((cards, i) => ({ cards, atBottom: i >= 2 }));
  assert.deepEqual(run(grow), { end: 'quiet', n: 6, st: { steps: 6, cards: 6, quiet: 3 } });
  // not at the bottom yet: no card for a while is not the end
  assert.equal(run([2, 2, 2, 2, 2].map(cards => ({ cards, atBottom: false }))).end, null);
  // new cards reset the count
  assert.equal(run([{ cards: 2, atBottom: true }, { cards: 2, atBottom: true }, { cards: 3, atBottom: true }, { cards: 3, atBottom: true }, { cards: 3, atBottom: true }]).end, null);
  assert.deepEqual([run([{ cards: 4, atBottom: true }, { cards: 4, atBottom: true, marker: true }]).end, run([{ cards: 4, atBottom: true }, { cards: 4, atBottom: true, marker: true }]).n], ['marker', 2]);
  assert.equal(run([{ cards: 4, atBottom: true, marker: true }]).end, null, 'the marker only counts once nothing new came with it');
  assert.equal(run([4, 4, 4, 4].map(cards => ({ cards, atBottom: true, more: true }))).end, 'more-button');
  assert.equal(run([3, 6, 10].map(cards => ({ cards, atBottom: false }))).end, 'cap-cards');
  assert.equal(run(Array.from({ length: 20 }, (_, i) => ({ cards: 1 + (i % 2 ? 0 : 0), atBottom: false }))).end, 'cap-steps');
  assert.deepEqual(['quiet', 'marker', 'cap-steps', 'cap-cards', 'more-button', 'interrupted', undefined].map(e => C.scrollEnd(e && { end: e })),
    ['end', 'end', 'scroll-cap', 'scroll-cap', 'more-button', 'scroll-interrupted', 'scroll-interrupted']);
  // cards of one page view: cumulative, one per ad, newest text, capped
  const a = [{ id: 'x1', text: 'a' }, { id: 'x2', text: 'b' }], b = [{ id: 'x2', text: 'b2' }, { id: 'x3', text: 'c' }, { id: 'x3', text: 'c' }, null, { text: 'no id' }];
  assert.deepEqual(C.mergeCards(a, b), [{ id: 'x1', text: 'a' }, { id: 'x2', text: 'b2' }, { id: 'x3', text: 'c' }]);
  assert.deepEqual(C.mergeCards(a, b, 2).map(c => c.id), ['x1', 'x2']);
  assert.deepEqual(C.mergeCards(null, null), []);
  assert.equal(C.mergeCards([], Array.from({ length: 500 }, (_, i) => ({ id: 'x' + i }))).length, 200);
  // the page timeout of the autopilot covers the scroll
  assert.equal(C.apPageTimeoutMs('testimmo', 'search'), 60000 + 12 * 700);
  assert.equal(C.apPageTimeoutMs('testimmo', 'ad'), 60000);
  assert.equal(C.apPageTimeoutMs('leboncoin', 'search'), 60000);
});

test('rules: a scroll walk is one page view — complete when scrolled to its end, incomplete when cut or when the rules are not validated', () => {
  const scroll = invented({ pagination: { mode: 'scroll', quiet_steps: 3, max_steps: 12, max_cards: 50 } });
  use(withSite(scroll));
  const s = T + '/chercher/location?ville=a&utm_source=x', now = Date.UTC(2026, 10, 16, 9, 0, 0);
  const w0 = C.walkNew({ id: 'wabc-1', url: s, now });
  assert.deepEqual([w0.site, w0.mode, w0.first, w0.signature, w0.url], ['testimmo', 'scroll', 1, 'testimmo /chercher/location?ville=a', s]);
  assert.deepEqual(C.walkTag(w0, s), { id: 'wabc-1', site: 'testimmo', signature: w0.signature, page: 1, started_at: w0.started_at });
  const done = C.walkPage(w0, { url: s, capture_id: '20261116T090100Z-0000aaaa', ads: ['x1', 'x2', 'x2', 'x3'], scroll: { end: 'quiet', steps: 9, cards: 3 } });
  const sum = C.walkSummary(done, C.scrollEnd(done.scroll), now + 60000);
  assert.deepEqual([sum.complete, sum.why, sum.mode, sum.n_pages, sum.n_ads, sum.end, sum.first_page], [true, null, 'scroll', 1, 3, 'end', 1]);
  assert.deepEqual(sum.pages, [{ page: 1, capture_id: '20261116T090100Z-0000aaaa', ads: ['x1', 'x2', 'x3'] }]);
  assert.deepEqual(sum.scroll, { end: 'quiet', steps: 9, cards: 3 });
  // cut: cap, "see more" control, verification on the way, tab closed
  for (const [end, why] of [['cap-steps', 'stopped:scroll-cap'], ['more-button', 'stopped:more-button'], ['interrupted', 'stopped:scroll-interrupted']]) {
    const cut = C.walkPage(w0, { url: s, capture_id: '20261116T090100Z-0000aaaa', ads: ['x1'], scroll: { end, steps: 12, cards: 1 } });
    const r = C.walkSummary(cut, C.scrollEnd(cut.scroll), now);
    assert.deepEqual([r.complete, r.why, r.mode], [false, why, 'scroll'], end);
    assert.ok(C.walkWhy({ why: r.why, first: 1, n_pages: 1 }).length > 10 && !/^stopped|^interrompu \(/.test(C.walkWhy({ why: r.why, first: 1, n_pages: 1 })), end);
  }
  assert.deepEqual([C.walkSummary(w0, 'challenge', now).complete, C.walkSummary(w0, 'challenge', now).why], [false, 'no-page']);
  assert.equal(C.walkSummary(C.walkPage(w0, { url: s, capture_id: null, ads: ['x1'], scroll: { end: 'quiet' } }), 'end', now).why, 'page-not-captured');
  // held by a verification, resumed on the same (only) page within the hour
  const held = C.walkHold(w0, now + 1000, 'challenge');
  assert.equal(C.walkCanResume(held, s, now + 60000), true); assert.equal(C.walkCanResume(held, s, now + 2 * 3600000), false);
  const again = C.walkPage(C.walkResume(held, now + 60000), { url: s, capture_id: '20261116T090200Z-0000bbbb', ads: ['x1'], scroll: { end: 'marker', steps: 4, cards: 1 } });
  assert.deepEqual([C.walkSummary(again, 'end', now + 90000).complete, C.walkSummary(again, 'end', now + 90000).resumes.length], [true, 1]);
  // rules not validated (walk.can_complete false): never complete, whatever the scroll
  use(withSite(Object.assign({}, scroll, { validated: false, walk: { can_complete: false } })));
  const w1 = C.walkPage(C.walkNew({ id: 'wabc-2', url: s, now }), { url: s, capture_id: '20261116T090100Z-0000aaaa', ads: ['x1', 'x2'], scroll: { end: 'quiet', steps: 9, cards: 2 } });
  assert.deepEqual([C.walkSummary(w1, 'end', now).complete, C.walkSummary(w1, 'end', now).why], [false, 'unvalidated']);
  assert.match(C.walkWhy({ why: 'unvalidated' }), /pas encore validées/);
  const unval = clone(SHIPPED), papSite = unval.sites.find(x => x.id === 'pap');      // pap as it was until its rules were validated
  papSite.validated = false; papSite.walk.can_complete = false;
  use(unval);
  const wp = C.walkPage(C.walkNew({ id: 'wabc-3', url: PAP_SEARCH, now }), { url: PAP_SEARCH, capture_id: '20261116T090100Z-0000aaaa', ads: ['r451234567'], scroll: { end: 'quiet', steps: 5, cards: 1 } });
  assert.deepEqual([C.walkSummary(wp, 'end', now).complete, C.walkSummary(wp, 'end', now).why, C.walkSummary(wp, 'end', now).mode], [false, 'unvalidated', undefined]);
  // pap: walked page after page through its links (path pages); a page of the widened search breaks nothing but is not a page of the walk
  let pw = C.walkNew({ id: 'wabc-5', url: PAP_SEARCH + '-2', now });
  assert.deepEqual([pw.first, pw.url, pw.mode], [2, PAP_SEARCH, 'param']);
  pw = C.walkNew({ id: 'wabc-6', url: PAP_SEARCH, now });
  assert.equal(C.walkTag(pw, PAP_SEARCH).page, 1);
  pw = C.walkPage(pw, { url: PAP_SEARCH, capture_id: '20261116T090100Z-0000aaaa', ads: ['r451234567'] });
  assert.equal(C.walkTag(pw, PAP_SEARCH + '-2').page, 2);
  pw = C.walkPage(pw, { url: PAP_SEARCH + '-2', capture_id: '20261116T090200Z-0000bbbb', ads: ['r451234568'] });
  assert.deepEqual([pw.broken, C.walkSummary(pw, 'end', now).n_pages, C.walkSummary(pw, 'end', now).why], [null, 2, 'unvalidated']);
  assert.equal(C.walkPage(pw, { url: PAP_SEARCH + '-4', capture_id: '20261116T090300Z-0000cccc', ads: [] }).broken, 'page-mismatch');
  // with the shipped configuration (pap validated): the same walk is complete, and the popup says so
  use(clone(SHIPPED));
  const papDone = C.walkSummary(pw, 'end', now);
  assert.deepEqual([papDone.complete, papDone.why, papDone.n_pages, papDone.n_ads], [true, null, 2, 2]);
  assert.equal(C.walkLine({ lastWalk: { at: null, complete: true, why: null, first: 1, n_pages: 6, n_ads: 80 }, now }), 'Dernier parcours : parcours complet — 6 pages, 80 annonces.');
  // the real walk's end (page 6): « Suivante » leads to /proximite/<slug>-7, no /annonce/ page follows -> the natural end
  const prox7 = PAP_SEARCH.replace('/annonce/', '/proximite/') + '-7';
  assert.deepEqual(C.searchNext(PAP_SEARCH + '-6', { results: 12, links: [1, 2, 3, 4, 5].map(n => PAP_SEARCH + (n > 1 ? '-' + n : '')).concat(prox7, prox7.replace('-7', '-8')) }), { url: null, end: 'last-page' });
  // param walks carry no mode (the server's default) and are what they were
  const lw = C.walkNew({ id: 'wabc-4', url: 'https://www.leboncoin.fr/recherche?category=10', now });
  assert.equal('mode' in C.walkSummary(C.walkPage(lw, { url: 'https://www.leboncoin.fr/recherche?category=10', capture_id: '20261116T090100Z-0000aaaa', ads: ['1'] }), 'end', now), false);
});

test('rules: photos — hosts, required path, key without the size variant, rank, per-site caps; the ad\'s own gallery from its blob', () => {
  use(withSite());
  const I = 'https://img.annonces-test.example';
  assert.deepEqual(C.photoInfo(I + '/p/800x600/abc/1.jpg'), { site: 'testimmo', key: 'img.annonces-test.example/abc/1.jpg', rank: 800 });
  assert.deepEqual(C.photoInfo(I + '/p/abc/1.jpg'), { site: 'testimmo', key: 'img.annonces-test.example/abc/1.jpg', rank: 9000 });
  assert.equal(C.photoInfo(I + '/autre/abc/1.jpg'), null, 'path_require');
  assert.equal(C.photoInfo(I + '/p/logo.svg'), null); assert.equal(C.photoInfo(I + '/p/x/avatar.jpg'), null, 'default exclusions still apply');
  assert.equal(C.photoInfo('http://img.annonces-test.example/p/a.jpg'), null);
  assert.equal(C.photoInfo('https://cdn.autre.example/p/a.jpg'), null);
  assert.deepEqual(Object.keys(C.PHOTO_HOSTS).sort(), ['cdn.pap.fr', 'cdnihddipa.cloudimg.io', 'img.annonces-test.example', 'img.leboncoin.fr', 'mms.seloger.com']);
  const url = T + '/bien/maison-x12345', photos = n => Array.from({ length: n }, (_, i) => ({ src: I + '/p/1600x1200/g/' + i + '.jpg' }));
  const blob = o => ({ kind: 'json', id: '', text: JSON.stringify(o) });
  const page = { url, json: [blob({ autre: 1 }), blob({ bien: { ref: 'x12345', photos: photos(8) }, similaires: [{ ref: 'x999', photos: photos(3) }] })] };
  assert.deepEqual(C.adPhotos(page, []), { urls: photos(5).map(p => p.src), basis: 'blob' });                  // max_per_ad 5
  assert.deepEqual(C.photoJobs(page, [], 'ad').map(j => [j.site, j.external_id, j.kind, j.order]), [0, 1, 2, 3, 4].map(i => ['testimmo', 'x12345', 'gallery', i]));
  // the blob of another ad, or a stale one: not this ad's
  assert.deepEqual(C.adPhotos({ url, json: [blob({ bien: { ref: 'x777', photos: photos(3) } })] }, []), { urls: [], basis: 'none' });
  assert.deepEqual(C.adPhotos(Object.assign({}, page, { blob_fresh: false }), []), { urls: [], basis: 'none' });
  // an authoritative blob that lists nothing is the last word; the rendered images are not used then
  const rendered = [{ url: I + '/p/800x600/r/1.jpg', w: 800, h: 600, ad: null, zone: null }, { url: I + '/p/800x600/r/2.jpg', w: 800, h: 600, ad: null, zone: 'excluded' },
    { url: I + '/p/800x600/r/3.jpg', w: 800, h: 600, ad: 'x999', zone: null }];
  assert.deepEqual(C.adPhotos({ url, json: [blob({ bien: { ref: 'x12345', photos: [] } })] }, rendered), { urls: [], basis: 'blob' });
  // no blob: what the page rendered as its own (not the excluded containers, not another ad's card), largest variant known
  assert.deepEqual(C.adPhotos({ url, json: [], images: [I + '/p/1600x1200/r/1.jpg'] }, rendered), { urls: [I + '/p/1600x1200/r/1.jpg'], basis: 'images' });
  assert.deepEqual(C.searchThumbs('testimmo', [{ url: I + '/p/400x300/t/1.jpg', w: 400, h: 300, ad: 'x1' }, { url: I + '/p/400x300/t/2.jpg', w: 400, h: 300, ad: 'x1' },
    { url: 'https://img.leboncoin.fr/api/v1/images/a.jpg?rule=ad-image', w: 400, h: 300, ad: 'x2' }]), [{ external_id: 'x1', url: I + '/p/400x300/t/1.jpg' }]);
  // PAP (hypothesis): a JSON-LD object cannot say which ad it is — used when it lists pictures, never as the last word
  const papUrl = PAP + '/annonces/appartement-ville-r451234567', P = 'https://cdn.pap.fr/photos/pap/aa/bb/';
  const ld = { kind: 'ld_json', text: JSON.stringify({ '@graph': [{ '@type': 'BreadcrumbList' }, { '@type': ['Product', 'Apartment'], image: [P + 'a/1-p1.jpg', P + 'b/2-p1.jpg', 'https://autre.example/x.jpg'] }] }) };
  assert.deepEqual(C.adPhotos({ url: papUrl, json: [ld] }, []), { urls: [P + 'a/1-p1.jpg', P + 'b/2-p1.jpg'], basis: 'blob' });
  const empty = { kind: 'ld_json', text: JSON.stringify({ '@type': 'Apartment', name: 'x' }) };
  assert.deepEqual(C.adPhotos({ url: papUrl, json: [empty] }, [{ url: P + 'c/3-p1.jpg', w: 800, h: 600, ad: null, zone: null }]), { urls: [P + 'c/3-p1.jpg'], basis: 'images' });
  assert.equal(C.blobKind({ id: '', type: 'text/plain', text: '{"a":1}', kind: 'json' }), 'json', 'a script named by a locator\'s selector');
  assert.equal(C.blobKind({ id: '', type: 'text/plain', text: '{"a":1}', kind: 'evil' }), null);
});

test('rules: gone pages and autopilot defaults per site', () => {
  use(withSite());
  const ad = T + '/bien/maison-x12345';
  assert.deepEqual(C.goneDetail({ url: ad, status: 410, title: 'x', text: 'y' }), { state: 'gone', evidence: 'http-410', status: 410, phrase: null });
  assert.equal(C.goneDetail({ url: ad, status: 200, title: 'Ce logement a trouvé preneur', text: 'y'.repeat(3000) }).evidence, 'title');
  assert.equal(C.goneDetail({ url: ad, status: 200, title: 'x', text: 'Cette annonce n’est plus disponible. ' + 'y'.repeat(3000) }).evidence, 'text-start', 'the default wordings still apply');
  assert.equal(C.goneDetail({ url: 'https://www.leboncoin.fr/ad/locations/2912345678', status: 200, title: 'Ce logement a trouvé preneur', text: 'y'.repeat(3000) }), null, 'a site\'s own wording is its own');
  assert.equal(C.goneDetail({ url: T + '/chercher', status: 404, title: 'x', text: 'y' }), null);
  assert.equal(C.goneEvent(ad, { state: 'gone', evidence: 'http-410', status: 410 }, 1e12).site, 'testimmo');
  // defaults of the document fill what the owner left empty; his own values always win, 0 included
  const def = { intervalS: 30, variationPct: 25, runCap: 80, dayCap: 300, resumeH: 6, outOfCriteria: false };
  assert.deepEqual(C.apSettings(), { leboncoin: def, seloger: def, pap: def, testimmo: Object.assign({}, def, { intervalS: 45, runCap: 20 }) });
  assert.deepEqual(C.apSettings({ testimmo: { intervalS: 0, runCap: '' } }).testimmo, Object.assign({}, def, { intervalS: 0, runCap: 20 }));
  assert.deepEqual(C.apSiteSettings({}), def);
  assert.deepEqual(C.apTodoQueue([{ url: ad }, { url: 'https://www.leboncoin.fr/ad/locations/2912345678' }, { url: T + '/client/x-x12345' }], [], 'testimmo'), [{ url: ad, kind: 'ad' }]);
});

test('pap, shapes of the first real capture (2026-11-17; ids, hashes and texts invented): cards, photos, thumbnails', () => {
  use(clone(SHIPPED));
  const img = (h, v) => 'https://cdn.pap.fr/photos/pap/' + h.slice(0, 2) + '/' + h.slice(2, 4) + '/' + h + '/' + h[0] + '-' + v + '.webp';
  const h1 = 'ab12' + '0'.repeat(28), h2 = 'cd34' + '1'.repeat(28);
  // one picture whatever its variant (-p1, -p2): one key
  assert.equal(C.photoInfo(img(h1, 'p2')).key, 'cdn.pap.fr/' + h1);
  assert.equal(C.photoInfo(img(h1, 'p1')).key, C.photoInfo(img(h1, 'p2')).key);
  assert.equal(C.photoInfo('https://cdn.pap.fr/images/logos/logo-pap.png'), null);
  assert.equal(C.photoInfo('https://www.pap.fr/images/logos/logo-pap.png'), null);
  // a result card shows a carousel of its ad's pictures: one thumbnail per ad
  const rendered = [{ url: img(h1, 'p2'), w: 600, h: 400, ad: 'r460000001' }, { url: img(h2, 'p2'), w: 600, h: 400, ad: 'r460000001' }, { url: img(h2, 'p2'), w: 600, h: 400, ad: 'r460000002' }];
  assert.deepEqual(C.searchThumbs('pap', rendered), [{ external_id: 'r460000001', url: img(h1, 'p2') }, { external_id: 'r460000002', url: img(h2, 'p2') }]);
  // ad links of the cards, with or without a postcode in the slug
  assert.equal(C.externalId(PAP + '/annonces/appartement-ville-inventee-78300-r460000001'), 'r460000001');
  assert.equal(C.externalId(PAP + '/annonces/appartement-la-ville-inventee-r460000002'), 'r460000002');
  // cards of one page view: where each was first seen is kept by the content script (seen_at, batch); merged by id
  const a = [{ id: 'r460000001', seen_at: '/annonce/x-g1', batch: '{"page":1}' }], b = [{ id: 'r460000001', seen_at: '/annonce/x-g1', batch: '{"page":1}' }, { id: 'r460000003', seen_at: '/proximite/x-g1-7', batch: '{"page":7}' }];
  assert.deepEqual(C.mergeCards(a, b).map(c => [c.id, c.seen_at]), [['r460000001', '/annonce/x-g1'], ['r460000003', '/proximite/x-g1-7']]);
  assert.equal(C.siteRules('pap').cards.batch.attr, 'data-infinite-scroll');
  assert.equal(C.siteRules('pap').cards.selector, '.search-list-item-alt, .search-list-item');
});

test('0.5.2: an ad address that answers with another page is a redirect, told with what the landing page is', () => {
  use(clone(SHIPPED));
  const ad = PAP + '/annonces/appartement-ville-inventee-95300-r460000009', L = 'https://www.leboncoin.fr';
  assert.deepEqual(C.adRedirect(ad, PAP + '/annonce/locations-ville-inventee-95-g43636'), { to: '/annonce/locations-ville-inventee-95-g43636', to_kind: 'search' });
  assert.deepEqual(C.adRedirect(ad, PAP + '/annonces/appartement-autre-r460000010'), { to: '/annonces/appartement-autre-r460000010', to_kind: 'ad' });
  assert.deepEqual(C.adRedirect(ad, PAP + '/'), { to: '/', to_kind: 'other' });
  assert.equal(C.adRedirect(ad, ad + '?utm=1'), null);
  assert.equal(C.adRedirect(ad, PAP + '/annonces/nouveau-slug-r460000009'), null, 'the same ad under another slug');
  assert.equal(C.adRedirect(PAP_SEARCH, PAP + '/'), null, 'only an AD address can be redirected');
  assert.equal(C.adRedirect(ad, L + '/recherche'), null, 'another site: not this rule');
  assert.deepEqual(C.adRedirect(L + '/ad/locations/2912345678', L + '/recherche?category=10'), { to: '/recherche', to_kind: 'search' });
  const ev = C.goneEvent(ad, { state: 'unknown', evidence: 'redirect', to: '/annonce/locations-ville-inventee-95-g43636?x=1', to_kind: 'search', title: 'Locations', context: 'x'.repeat(500) }, 1e12);
  assert.deepEqual([ev.site, ev.external_id, ev.state, ev.evidence, ev.to, ev.to_kind, ev.context.length], ['pap', 'r460000009', 'unknown', 'redirect', '/annonce/locations-ville-inventee-95-g43636', 'search', 200]);
  assert.equal('to_kind' in C.goneEvent(ad, { state: 'unknown', evidence: 'redirect', to: '/x', to_kind: 'evil' }, 1e12), false);
  assert.equal('to_kind' in C.goneEvent(ad, { state: 'gone', evidence: 'http-410', status: 410, to_kind: 'search' }, 1e12), false);
});

test('0.5.2: a cap that cuts a walk is said plainly: at which page, and that it can be raised', () => {
  assert.match(C.walkWhy({ why: 'stopped:day-cap', first: 1, n_pages: 6 }), /plafond de pages par jour atteint à la page 7 \(à relever dans les réglages/);
  assert.match(C.walkWhy({ why: 'stopped:run-cap', first: 1, n_pages: 6 }), /plafond de pages par session atteint à la page 7 \(à relever dans les réglages\)/);
  assert.equal(C.AP_STOPS['run-cap'], 'Plafond de pages par session atteint.');
});

test('0.5.2: the walk of a site as the server knows it, in plain French', () => {
  const now = Date.UTC(2026, 10, 17, 15, 29), t = ms => new Date(ms).toISOString().slice(5, 16);
  const w = { start_url: 'https://www.leboncoin.fr/recherche?category=10', last_complete_at: '2026-11-13T14:29:42Z', last_complete_pages: 27, last_complete_ads: 925, due: true };
  assert.equal(C.walkDueLine(w, now, t), 'Dernier parcours complet : 11-13T14:29 (il y a 4 jours, 27 pages, 925 annonces) — à refaire.');
  assert.equal(C.walkDueLine(Object.assign({}, w, { last_complete_at: '2026-11-17T10:29:00Z', due: false }), now, t), 'Dernier parcours complet : 11-17T10:29 (il y a 5 h, 27 pages, 925 annonces) — à jour.');
  assert.match(C.walkDueLine({ start_url: null, last_complete_at: null, due: true }, now, t), /Aucun parcours complet.*Utiliser la recherche de cet onglet/);
  assert.match(C.walkDueLine({ start_url: 'x', last_complete_at: null, due: true }, now, t), /à faire\.$/);
  assert.equal(C.walkDueLine(null, now, t), '');
});

test('0.5.2: which search the autopilot walks, and when — the server names it; the browser\'s memory is only a fallback', () => {
  const L = 'https://www.leboncoin.fr', A = L + '/recherche?category=10&locations=r_12', B = L + '/recherche?category=10&locations=Poissy_78300';
  const t = Date.parse('2026-11-13T14:29:42Z'), server = { start_url: A, origin: 'last-complete', pinned_at: null, last_complete_at: '2026-11-13T14:29:42Z', due: true };
  const seed = o => C.walkSeed(Object.assign({ site: 'leboncoin' }, o));
  // a browser that remembers nothing (reinstalled extension, new profile): the server's search, when it is due
  assert.deepEqual(seed({ server }), { url: A, due: true, from: 'server' });
  assert.deepEqual(seed({ server: Object.assign({}, server, { due: false }) }), { url: A, due: false, from: 'server' });
  assert.deepEqual(seed({ server: Object.assign({}, server, { due: false }), fromFirst: true }), { url: A, due: true, from: 'server' }, '« Relancer » always walks');
  // the search in front of the owner wins, except with « Relancer »
  assert.deepEqual(seed({ front: B + '&page=3', server }), { url: B + '&page=3', due: true, from: 'front' });
  assert.equal(seed({ front: B, server, fromFirst: true }).url, A);
  assert.equal(seed({ front: L + '/ad/locations/2912345678', server }).url, A);
  // a search he opened himself since the last complete walk is the one he is on now; an older one is not
  assert.deepEqual(seed({ server: Object.assign({}, server, { due: false }), last: { url: B, at: t + 3600000 } }), { url: B, due: true, from: 'browser' });
  assert.deepEqual(seed({ server: Object.assign({}, server, { due: false }), last: { url: A + '&page=2', at: t + 3600000 } }), { url: A + '&page=2', due: false, from: 'browser' }, 'the same search: not due');
  assert.equal(seed({ server, last: { url: B, at: t - 1 } }).url, A);
  // a search he pinned on the server, or declared in its configuration, always wins over the browser's memory
  assert.equal(seed({ server: Object.assign({}, server, { origin: 'pinned', pinned_at: '2026-11-10T00:00:00Z' }), last: { url: B, at: t + 3600000 } }).url, A);
  assert.equal(seed({ server: Object.assign({}, server, { origin: 'config', last_complete_at: null }), last: { url: B, at: t + 3600000 } }).url, A);
  // no server answer (older server, unreachable): what the browser remembers, then the configuration; nothing: no walk
  assert.deepEqual(seed({ server: null, last: { url: B, at: 1 } }), { url: B, due: true, from: 'browser' });
  assert.deepEqual(seed({ server: { start_url: null, due: true }, config: A }), { url: A, due: true, from: 'config' });
  assert.deepEqual(seed({}), { url: null, due: false, from: null });
  // never another site's address, never an account page
  assert.equal(seed({ server: { start_url: 'https://www.seloger.com/classified-search', due: true }, last: { url: L + '/compte/recherche', at: 9e15 } }).url, null);
});

test('0.5.3: « ouvrir aussi les annonces hors critères » — a default the server\'s document can change, per site; never anything but a boolean', () => {
  assert.equal(C.apSettings().seloger.outOfCriteria, false, 'built-in: off');
  const doc = withSite();
  doc.defaults.autopilot.outOfCriteria = true;
  doc.sites.find(s => s.id === 'seloger').autopilot = Object.assign({}, doc.sites.find(s => s.id === 'seloger').autopilot, { outOfCriteria: false });
  use(doc);
  assert.deepEqual(['leboncoin', 'seloger', 'testimmo'].map(s => C.apSettings()[s].outOfCriteria), [true, false, true]);
  assert.deepEqual([C.apOutOfCriteriaDefault('leboncoin'), C.apOutOfCriteriaDefault('seloger')], [true, false]);
  assert.equal(C.apSettings({ leboncoin: { outOfCriteria: false } }).leboncoin.outOfCriteria, false, 'the owner\'s own choice wins');
  // the queue follows it
  const items = [{ url: 'https://www.leboncoin.fr/ad/locations/2900000001', priority: 3 }, { url: 'https://www.leboncoin.fr/ad/locations/2900000002', priority: 1 }];
  assert.equal(C.apTodoQueue(items, [], 'leboncoin', { outOfCriteria: C.apSettings().leboncoin.outOfCriteria }).length, 2);
  assert.equal(C.apTodoQueue(items, [], 'leboncoin', { outOfCriteria: false }).length, 1);
  for (const bad of ['yes', 1, {}]) {
    const d = withSite();
    d.defaults.autopilot.outOfCriteria = bad;
    assert.equal(C.validateConfig(d, { extVersion: '0.5.3' }).ok, false, String(bad));
  }
  C.resetConfig();
  assert.equal(C.apSettings().leboncoin.outOfCriteria, false);
});
