// node --test extension/tests/*.test.js
// Pure functions of the extension. Every URL and page below is invented: no real page of the two sites was available.
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../lib/core.js');

const LBC = 'https://www.leboncoin.fr', SL = 'https://www.seloger.com';

test('site: only https pages of the two sites and their subdomains', () => {
  assert.equal(C.siteOf(LBC + '/ad/locations/2912345678'), 'leboncoin');
  assert.equal(C.siteOf('https://m.seloger.com/x'), 'seloger');
  assert.equal(C.siteOf('http://www.leboncoin.fr/ad/locations/2912345678'), null);
  assert.equal(C.siteOf('https://leboncoin.fr.evil.example/ad/locations/2912345678'), null);
  assert.equal(C.siteOf('https://notleboncoin.fr/'), null);
  assert.equal(C.siteOf('nonsense'), null);
});

test('page type: ad pages from the URL, with the ad id', () => {
  for (const [url, id] of [
    [LBC + '/ad/locations/2912345678', '2912345678'],
    [LBC + '/ad/locations/2912345678.htm?utm=x#photos', '2912345678'],
    [LBC + '/locations/2912345678.htm', '2912345678'],
    [LBC + '/vi/2912345678.htm', '2912345678'],
    [SL + '/annonces/locations/appartement/poissy-78/centre/245123456.htm', '245123456'],
    [SL + '/annonces/locations/appartement/poissy-78/245123456.htm?projects=1', '245123456'],
  ]) {
    assert.deepEqual(C.detectPageType(url), { type: 'ad', basis: 'url' }, url);
    assert.equal(C.externalId(url), id, url);
  }
});

test('page type: search pages from the URL', () => {
  for (const url of [
    LBC + '/recherche?category=10&locations=Poissy_78300', LBC + '/c/locations', LBC + '/cl/locations/cp_poissy_78300',
    LBC + '/locations/offres/ile_de_france/', SL + '/list.htm?projects=1&types=1', SL + '/classified-search?distributionTypes=Rent',
    SL + '/immobilier/locations/immo-poissy-78/',
  ]) {
    assert.deepEqual(C.detectPageType(url), { type: 'search', basis: 'url' }, url);
    assert.equal(C.externalId(url), null, url);
  }
});

test('page type: account, messages and other private pages are never captured, even with ad-like hints', () => {
  const hints = { nextPage: '/ad/[id]', ldTypes: ['Product', 'ItemList'] };
  for (const url of [
    LBC + '/compte/part/mes-annonces', LBC + '/messages', LBC + '/messages/id/123456789.htm', LBC + '/mes-recherches', LBC + '/favoris',
    LBC + '/deposer-une-annonce', LBC + '/account/123456789.htm', LBC + '/profile/abcd/offers', SL + '/mon-compte/mes-alertes',
    SL + '/espace-perso/123456789.htm', SL + '/messagerie', SL + '/login.htm', SL + '/fr/compte/123456.htm',
  ]) {
    assert.deepEqual(C.detectPageType(url, hints), { type: 'other', basis: 'private' }, url);
    assert.equal(C.externalId(url), null, url);
    assert.equal(C.isAllowedAdUrl(url), false, url);
  }
});

test('page type: unknown URL shapes fall back on the page hints, and to "other" without any', () => {
  const url = SL + '/bien/a-louer-poissy';
  assert.deepEqual(C.detectPageType(url), { type: 'other', basis: 'none' });
  assert.deepEqual(C.detectPageType(LBC + '/'), { type: 'other', basis: 'none' });
  assert.deepEqual(C.detectPageType(url, { nextPage: '/ad/[...slug]' }), { type: 'ad', basis: 'hint' });
  assert.deepEqual(C.detectPageType(url, { nextPage: '/search' }), { type: 'search', basis: 'hint' });
  assert.deepEqual(C.detectPageType(url, { ldTypes: ['BreadcrumbList', 'Apartment'] }), { type: 'ad', basis: 'hint' });
  assert.deepEqual(C.detectPageType(url, { ldTypes: ['ItemList', 'Product'] }), { type: 'search', basis: 'hint' });
  assert.deepEqual(C.detectPageType(url, { ldTypes: ['Organization', 'WebSite'] }), { type: 'other', basis: 'none' });
  assert.deepEqual(C.detectPageType('https://example.org/ad/locations/2912345678', { ldTypes: ['Apartment'] }), { type: 'other', basis: 'site' });
});

test('links opened by the popup: the two sites only', () => {
  assert.equal(C.isAllowedAdUrl(LBC + '/ad/locations/2912345678'), true);
  assert.equal(C.isAllowedAdUrl(SL + '/annonces/locations/x/245123456.htm'), true);
  for (const bad of ['https://example.org/ad/1234567', 'javascript:alert(1)', 'http://www.leboncoin.fr/ad/locations/2912345678',
    'https://user:pw@www.leboncoin.fr/ad/locations/2912345678', 'chrome://extensions', '', null]) assert.equal(C.isAllowedAdUrl(bad), false, String(bad));
});

test('dedup: the same URL is not sent again within 10 minutes unless its content changed', () => {
  const url = LBC + '/ad/locations/2912345678', t0 = 1_800_000_000_000, min = 60_000;
  assert.equal(C.DEDUP_WINDOW_MS, 10 * min);
  assert.equal(C.shouldSend({}, url, 'h1', t0), true);
  const log = C.recordSent({}, url, 'h1', t0);
  assert.equal(C.shouldSend(log, url, 'h1', t0 + 1), false);
  assert.equal(C.shouldSend(log, url + '#photos', 'h1', t0 + 5 * min), false, 'the fragment is not another page');
  assert.equal(C.shouldSend(log, url, 'h1', t0 + 10 * min - 1), false);
  assert.equal(C.shouldSend(log, url, 'h1', t0 + 10 * min), true, 'window over');
  assert.equal(C.shouldSend(log, url, 'h2', t0 + min), true, 'content changed');
  assert.equal(C.shouldSend(log, url + '?page=2', 'h1', t0 + min), true, 'another URL');
  assert.equal(C.shouldSend(log, url, 'h1', t0 - min), true, 'clock went backwards: send');
});

test('dedup log: old entries are pruned and the size is bounded', () => {
  const t0 = 1_800_000_000_000;
  let log = C.recordSent({}, LBC + '/c/a', 'x', t0);
  log = C.recordSent(log, LBC + '/c/b', 'y', t0 + 11 * 60_000);
  assert.deepEqual(Object.keys(log), [LBC + '/c/b']);
  for (let i = 0; i < 50; i++) log = C.recordSent(log, LBC + '/c/' + i, 'h', t0 + 12 * 60_000 + i, undefined, 10);
  assert.equal(Object.keys(log).length, 10);
  assert.ok(log[LBC + '/c/49']);
});

test('hash: stable, 16 hex characters, sensitive to the content', () => {
  assert.match(C.hashText('Appartement 3 pièces'), /^[0-9a-f]{16}$/);
  assert.equal(C.hashText('abc'), C.hashText('abc'));
  assert.notEqual(C.hashText('abc'), C.hashText('abd'));
  assert.notEqual(C.hashText('ab'), C.hashText('ba'));
  assert.equal(C.hashText(null), C.hashText(''));
});

const PAGE = `<main class="ad" onclick="track()" style="background:url(&quot;/img/bg.jpg&quot;)">
<!-- a comment with <b>markup</b> -->
<script>var secret = "</div><p>token</p>"; if (a < b) { x = '<img src=q>' }</script>
<style>.a > .b { color: red }</style>
<h1 data-qa-id="adview_title">Appartement 3 pi&egrave;ces &amp; balcon</h1>
<p>Loyer 1&nbsp;250&#8239;€ <span>cc</span></p>
<form action="/contact" method="post"><label>Votre e-mail</label>
<input type="email" name="email" value="owner@example.org"><input type="hidden" name="csrf" value="tok123">
<textarea name="message">Bonjour, mon numéro est le 0600000000</textarea>
<select name="civ"><option value="m" selected>Monsieur Dupont</option></select>
<button type="submit" value="send-secret">Envoyer</button></form>
<div contenteditable="true">brouillon <div>privé</div> en cours</div>
<svg viewBox="0 0 1 1"><svg><path d="M0 0"/></svg><text>icone</text></svg>
<iframe src="https://ads.example/frame"><p>inside</p></iframe><noscript><img src="/pixel.gif"></noscript>
<img src="/photos/1.jpg" alt="a > b" srcset="/photos/1-small.jpg 320w, https://img.example/1-large.jpg 1280w" onerror="x()">
<picture><source srcset="//cdn.example/2.webp 1x"><img data-src="photos/3.jpg" src="data:image/gif;base64,AAAA"></picture>
<a href="javascript:void(0)" class="tel">Voir le numéro</a> <a href="/ad/locations/2912345679">Annonce voisine</a>
<ul><li>Meublé</li><li>2 < 3 chambres</li></ul>
</main>`;

test('sanitiser: scripts, styles, frames, form controls and their values never leave the page', () => {
  const d = C.distill(PAGE, { baseUrl: 'https://www.leboncoin.fr/ad/locations/2912345678' });
  for (const gone of ['secret', 'token', 'color: red', 'owner@example.org', 'tok123', '0600000000', 'Dupont', 'send-secret', 'brouillon', 'privé',
    'en cours', 'icone', 'inside', 'pixel.gif', 'comment', 'track()', 'x()', 'javascript:', 'background', '/contact']) {
    assert.ok(!d.html.includes(gone), 'html still has: ' + gone);
    assert.ok(!d.text.includes(gone), 'text still has: ' + gone);
  }
  assert.doesNotMatch(d.html, /<(script|style|iframe|noscript|form|input|textarea|select|option|svg|path)\b/i);
  assert.doesNotMatch(d.html, /\s(on\w+|style|value|action)=/i);
  assert.ok(d.removed >= 9);
  assert.equal(d.html_truncated, false);
});

test('sanitiser: the content, its structure and its data attributes are kept', () => {
  const d = C.distill(PAGE, { baseUrl: 'https://www.leboncoin.fr/ad/locations/2912345678' });
  assert.match(d.html, /^<main class="ad">/);
  assert.ok(d.html.includes('<h1 data-qa-id="adview_title">Appartement 3 pi&egrave;ces &amp; balcon</h1>'));
  assert.ok(d.html.includes('<label>Votre e-mail</label>'), 'the form is unwrapped, not dropped');
  assert.ok(d.html.includes('<button type="submit">Envoyer</button>'));
  assert.ok(d.html.includes('alt="a &gt; b"'), 'no raw < or > inside an attribute value');
  assert.ok(d.html.includes('<a class="tel">Voir le numéro</a>'));
  assert.ok(d.html.includes('<a href="/ad/locations/2912345679">'));
  assert.ok(d.html.includes('<li>2 &lt; 3 chambres</li>'));
  assert.ok(d.html.trimEnd().endsWith('</main>'));
  // no attribute value holds a raw "<", and tags are balanced for the elements we keep
  for (const m of d.html.matchAll(/="([^"]*)"/g)) assert.ok(!m[1].includes('<'), m[0]);
  assert.equal((d.html.match(/<div\b/g) || []).length, (d.html.match(/<\/div>/g) || []).length);
});

test('sanitiser: text is decoded and laid out line by line', () => {
  const d = C.distill(PAGE, { baseUrl: 'https://www.leboncoin.fr/ad/locations/2912345678' });
  const lines = d.text.split('\n');
  assert.equal(lines[0], 'Appartement 3 pièces & balcon');
  assert.ok(lines.includes('Loyer 1 250 € cc'));
  assert.ok(lines.includes('Meublé') && lines.includes('2 < 3 chambres'));
  assert.ok(d.text.includes('Votre e-mail') && d.text.includes('Envoyer'));
  assert.equal(d.text_truncated, false);
});

test('sanitiser: image URLs are absolute, http(s) only, without duplicates', () => {
  const d = C.distill(PAGE + '<img src="/photos/1.jpg">', { baseUrl: 'https://www.leboncoin.fr/ad/locations/2912345678' });
  assert.deepEqual(d.images, [
    'https://www.leboncoin.fr/img/bg.jpg', 'https://www.leboncoin.fr/photos/1.jpg', 'https://www.leboncoin.fr/photos/1-small.jpg',
    'https://img.example/1-large.jpg', 'https://cdn.example/2.webp', 'https://www.leboncoin.fr/ad/locations/photos/3.jpg',
  ]);
  assert.equal(C.distill('<img src="a.jpg"><img src="b.jpg"><img src="c.jpg">', { baseUrl: 'https://x.example/', maxImages: 2 }).images.length, 2);
});

test('sanitiser: the HTML copy is capped at a tag boundary; text and images still cover the whole page', () => {
  const big = '<main>' + Array.from({ length: 400 }, (_, i) => `<p class="row">Ligne ${i}</p><img src="/p/${i}.jpg">`).join('') + '</main>';
  const d = C.distill(big, { baseUrl: 'https://www.seloger.com/list.htm', maxHtml: 2000, maxImages: 1000 });
  assert.equal(d.html_truncated, true);
  assert.ok(d.html.length <= 2000);
  assert.match(d.html, />$/);
  assert.ok(d.text.includes('Ligne 399'));
  assert.equal(d.images.length, 400);
  const t = C.distill(big, { maxText: 50 });
  assert.equal(t.text.length, 50);
  assert.equal(t.text_truncated, true);
});

test('sanitiser: broken or hostile markup does not get through or hang', () => {
  assert.equal(C.distill('<p>ok</p><script>never closed <p>x</p>').html, '<p>ok</p>');
  assert.equal(C.distill('<p>ok</p><input value="a>b" data-x=\'<script>\'>fin').html, '<p>ok</p>fin');
  assert.equal(C.distill('<p title=\'say "hi" <b>\'>x</p>').html, '<p title="say &quot;hi&quot; &lt;b&gt;">x</p>');
  assert.equal(C.distill('<p>a <b unfinished').html, '<p>a ');
  assert.equal(C.distill('<SCRIPT type="x">a</SCRIPT ><P ONCLICK=go()>b</P>').html, '<p>b</p>');
  assert.equal(C.distill('<select><option>a</option><select><option>b</option></select>c</select>d').html, 'd');
  assert.equal(C.distill('<textarea><p>typed</p></textarea><p>kept</p>').html, '<p>kept</p>');
  assert.equal(C.distill('<img src="javascript:alert(1)"><a href=" JavaScript:x">l</a>').html, '<img><a>l</a>');
  assert.equal(C.distill('').html, '');
  assert.equal(C.distill(null).text, '');
  const started = Date.now();
  C.distill('<'.repeat(200000) + '<a '.repeat(50000));
  assert.ok(Date.now() - started < 3000);
});

test('embedded JSON: which inline scripts are sent', () => {
  assert.equal(C.blobKind({ id: '__NEXT_DATA__', type: 'application/json', text: '{"page":"/ad/[id]"}' }), 'next_data');
  assert.equal(C.blobKind({ type: 'application/ld+json', text: '{"@type":"Apartment"}' }), 'ld_json');
  assert.equal(C.blobKind({ type: 'application/json', text: '{}' }), 'json');
  assert.equal(C.blobKind({ type: '', text: 'window.__INITIAL_STATE__ = {"ad":1};' }), 'state');
  assert.equal(C.blobKind({ type: 'text/javascript', text: 'window["__REDUX_STATE__"]={"a":1}' }), 'state');
  assert.equal(C.blobKind({ type: '', text: 'self.__next_f.push([1,"x"])' }), 'state');
  assert.equal(C.blobKind({ type: '', text: '(function(){ gtag("config"); })()' }), null);
  assert.equal(C.blobKind({ type: '', text: 'if (window.__x__ == 1) go()' }), null);
  assert.equal(C.blobKind({ type: 'application/json', text: '  ' }), null);
  assert.equal(C.blobKind({ type: 'text/template', text: 'window.__A__ = 1' }), null);
});

test('embedded JSON: structured blobs first, each kept whole or flagged as too big', () => {
  const scripts = [
    { id: '', type: '', text: 'window.__STATE__ = ' + 'x'.repeat(300) },
    { id: '', type: '', text: 'console.log(1)' },
    { id: '', type: 'application/ld+json', text: '{"@type":"Apartment"}' },
    { id: '__NEXT_DATA__', type: 'application/json', text: '{"page":"/ad/[id]","props":"' + 'y'.repeat(200) + '"}' },
    { id: 'big', type: 'application/json', text: '"' + 'z'.repeat(600) + '"' },
  ];
  const blobs = C.pickBlobs(scripts, { blob: 500, blobs: 600 });
  assert.deepEqual(blobs.map(b => b.kind), ['next_data', 'ld_json', 'json', 'state']);
  assert.deepEqual(blobs.map(b => b.truncated), [false, false, true, false]);
  assert.equal(blobs[2].text, '');
  assert.equal(blobs[2].chars, 602);
  assert.equal(blobs[0].text, scripts[3].text);
  assert.ok(blobs.reduce((n, b) => n + b.text.length, 0) <= 600);
  assert.deepEqual(C.pickBlobs(null), []);
});

test('hints read from the blobs', () => {
  assert.equal(C.nextPage('{"page":"/ad/[id]"}'), '/ad/[id]');
  assert.equal(C.nextPage('not json'), null);
  assert.deepEqual(C.ldTypes(['{"@type":"BreadcrumbList"}', 'oops', '[{"@type":["Product","Apartment"]}]', '{"@graph":[{"@type":"ItemList"}]}']),
    ['BreadcrumbList', 'Product', 'Apartment', 'ItemList']);
});

test('payload size: html goes first, then the largest blobs, then the text', () => {
  const p = { url: 'u', text: 'é'.repeat(1000), images: ['a'], html: 'h'.repeat(5000),
    json: [{ kind: 'next_data', id: '__NEXT_DATA__', text: 'n'.repeat(3000) }, { kind: 'ld_json', id: null, text: 'l'.repeat(100) }] };
  assert.equal(C.utf8Length('é€😀a'), 2 + 3 + 4 + 1);
  assert.deepEqual(C.fitPayload(p, 1e6).trimmed, []);
  const a = C.fitPayload(p, 6000);
  assert.deepEqual(a.trimmed, ['html']);
  assert.equal(a.html, ''); assert.equal(a.html_truncated, true); assert.equal(a.json[0].text.length, 3000);
  const b = C.fitPayload(p, 2500);
  assert.deepEqual(b.trimmed, ['html', 'json:__NEXT_DATA__']);
  assert.equal(b.json[1].text.length, 100);
  const c = C.fitPayload(p, 1200);
  assert.deepEqual(c.trimmed, ['html', 'json:__NEXT_DATA__', 'json:ld_json', 'text']);
  assert.ok(C.utf8Length(JSON.stringify(c)) <= 1200);
  assert.equal(p.html.length, 5000, 'the input is not modified');
  assert.equal(p.json[0].text.length, 3000);
});

test('server address: typed by the member (no default), normalised, https required except for a local server', () => {
  assert.ok(C.normalizeServer('').error);
  assert.ok(C.normalizeServer('   ').error);
  assert.equal(C.DEFAULT_SERVER, undefined);
  assert.deepEqual(C.normalizeServer(' https://affut.example.net/affut '), { url: 'https://affut.example.net/affut/', origin: 'https://affut.example.net' });
  assert.deepEqual(C.normalizeServer('affut.example.net/affut/?x=1#y'), { url: 'https://affut.example.net/affut/', origin: 'https://affut.example.net' });
  assert.deepEqual(C.normalizeServer('https://maison.example.net'), { url: 'https://maison.example.net/', origin: 'https://maison.example.net' });
  assert.deepEqual(C.normalizeServer('http://127.0.0.1:8799'), { url: 'http://127.0.0.1:8799/', origin: 'http://127.0.0.1:8799' });
  assert.ok(C.normalizeServer('http://example.org/affut/').error);
  assert.ok(C.normalizeServer('https://www.leboncoin.fr/').error);
  assert.ok(C.normalizeServer('https://user:pw@affut.example.net/affut/').error);
  assert.ok(C.normalizeServer('ftp://affut.example.net/').error);
});

test('API token: afm_ and 43 base64url characters, sent as Bearer; no Basic helper left', () => {
  const tok = 'afm_' + 'Zk3f9qA1'.repeat(5) + 'abc';
  assert.equal(tok.length, 47);
  assert.deepEqual(C.normalizeToken('  ' + tok + '\n'), { token: tok });
  assert.deepEqual(C.normalizeToken('Bearer ' + tok), { token: tok });
  for (const bad of ['', null, 'afm_short', 'afs_' + tok.slice(4), 'afi_' + tok.slice(4), tok + 'x', tok.slice(0, 20) + ' ' + tok.slice(21), 'motdepasse']) {
    assert.ok(C.normalizeToken(bad).error, String(bad));
  }
  assert.equal(C.bearerAuth(tok), 'Bearer ' + tok);
  assert.equal(C.basicAuth, undefined);
});

test('autopilot gate: off unless the server allows the site AND the member ticked the current declaration', () => {
  const yes = { on: true, text_version: C.AP_CONSENT_VERSION, at: 1 };
  assert.deepEqual(C.apGate({ allowed: true, consent: yes }), { ok: true, reason: null, text: '' });
  assert.equal(C.apGate({}).ok, false);
  assert.equal(C.apGate({}).reason, 'not-allowed');
  assert.equal(C.apGate({ allowed: false, consent: yes }).reason, 'not-allowed');
  assert.equal(C.apGate({ allowed: 'true', consent: yes }).reason, 'not-allowed', 'only a real boolean');
  assert.equal(C.apGate({ allowed: true }).reason, 'no-consent');
  assert.equal(C.apGate({ allowed: true, consent: { on: false, text_version: C.AP_CONSENT_VERSION } }).reason, 'no-consent');
  assert.equal(C.apGate({ allowed: true, consent: { on: true, text_version: C.AP_CONSENT_VERSION - 1 } }).reason, 'no-consent', 'an older wording no longer counts');
  for (const o of [{}, { allowed: true }, { allowed: false, consent: yes }]) assert.match(C.apGate(o).text, /^Autopilote inactif : .+\.$/);
  assert.match(C.apGate({ allowed: true }).text, /cochez/);
  assert.match(C.apGate({ allowed: false }).text, /propriétaire du foyer/);
  for (const k of ['not-allowed', 'no-consent']) assert.ok(C.AP_STOPS[k], k);
  const text = C.apConsentText('Leboncoin');
  assert.match(text, /^Je déclare disposer de l'autorisation de Leboncoin pour une consultation automatisée/);
  assert.match(text, /j'en assume la responsabilité\.$/);
  const ev = C.apConsentEvent('leboncoin', true, Date.UTC(2026, 10, 25, 9), '0.6.0', 'Leboncoin');
  assert.deepEqual(ev, { site: 'leboncoin', kind: 'autopilot-consent', on: true, text_version: C.AP_CONSENT_VERSION, text, at: '2026-11-25T09:00:00.000Z', extension_version: '0.6.0' });
});

// ---- photos -----------------------------------------------------------------------------------------------------
// Address shapes below are the ones of the real captures (hosts, paths, rule / w / h parameters); the values are invented.
const LIMG = 'https://img.leboncoin.fr/api/v1/lbcpb1/images/7b/29/b4/';
const SIMG = 'https://cdnihddipa.cloudimg.io/8/1/5/c/';
const MIMG = 'https://mms.seloger.com/2/4/0/f/';                // the gallery of a SeLoger ad page (real host, invented keys)

test('photos: only listing photos of the two image hosts, with a rank per size variant', () => {
  const large = C.photoInfo(LIMG + 'aaaa.jpg?rule=ad-large'), image = C.photoInfo(LIMG + 'aaaa.jpg?rule=ad-image');
  const c760 = C.photoInfo(LIMG + 'aaaa.jpg?rule=classified-760x460-webp'), thumb = C.photoInfo(LIMG + 'aaaa.jpg?rule=ad-thumb');
  assert.equal(large.site, 'leboncoin');
  assert.ok(large.key === image.key && image.key === c760.key && c760.key === thumb.key, 'same photo, whatever the variant');
  assert.ok(large.rank > c760.rank && c760.rank > image.rank && image.rank > thumb.rank);
  const orig = C.photoInfo(SIMG + 'bbbb.jpg?ci_seal=0f'), w626 = C.photoInfo(SIMG + 'bbbb.jpg?ci_seal=0f&w=626&h=470');
  assert.equal(orig.site, 'seloger');
  assert.ok(orig.key === w626.key && orig.rank > w626.rank);
  for (const url of [
    LIMG + 'logo.jpg?rule=bo-thumb',                                   // agency logo
    'https://img.leboncoin.fr/api/v1/tenants/x/domains/y/buckets/z/images/profile/pictures/default/p?rule=p-small',
    SIMG + 'cccc.jpg?ci_seal=0f&h=50',                                 // agency logo on the photo host
    'https://www.leboncoin.fr/_next/static/media/logo.abc.svg', 'https://img.leboncoin.fr/api/v1/lbcpb1/images/a/b/c/x.svg',
    'https://v.seloger.com/s/width/150/logos/0/a/v/j/x.jpg?h=50', 'https://di.rlcdn.com/123.gif?pdata=x', 'https://bat.bing.com/action/0?ti=1',
    'http://img.leboncoin.fr/api/v1/lbcpb1/images/7b/29/b4/aaaa.jpg?rule=ad-large', 'https://img.leboncoin.fr.evil.example/images/a.jpg',
    'https://www.seloger.com/assets/gemini/illustrations/v2/light/picto/InfoHouse_1.webp', 'data:image/png;base64,AAAA', 'nonsense', null,
  ]) assert.equal(C.photoInfo(url), null, String(url));
  assert.deepEqual(Object.keys(C.PHOTO_HOSTS).sort(), ['cdnihddipa.cloudimg.io', 'img.leboncoin.fr', 'mms.seloger.com']);
  assert.equal(C.photoInfo(MIMG + 'dddd.jpg?ci_seal=0f').site, 'seloger');
});

function lbcAd(id, n, extra) {
  const urls = Array.from({ length: n }, (_, i) => LIMG + 'p' + i + '.jpg?rule=ad-image');
  return Object.assign({ list_id: id, images: { thumb_url: LIMG + 'p0.jpg?rule=ad-thumb', nb_images: n, urls, urls_thumb: urls.map(u => u.replace('ad-image', 'ad-thumb')),
    urls_large: urls.map(u => u.replace('ad-image', 'ad-large')) } }, extra || {});
}

test('ad photos: the gallery of the embedded JSON, in order, largest variant, at most 20', () => {
  const next = { page: '/ad/[...slug]', props: { pageProps: { similar: [lbcAd(2900000001, 3)], ad: lbcAd(2912345678, 25) } } };
  const payload = { url: LBC + '/ad/locations/2912345678', external_id: '2912345678', blob_fresh: true,
    json: [{ kind: 'next_data', id: '__NEXT_DATA__', text: JSON.stringify(next) }], images: [LIMG + 'other.jpg?rule=ad-image'] };
  const r = C.adPhotos(payload, []);
  assert.equal(r.basis, 'blob');
  assert.equal(r.urls.length, 20);
  assert.deepEqual(r.urls.slice(0, 3), [0, 1, 2].map(i => LIMG + 'p' + i + '.jpg?rule=ad-large'));
  const jobs = C.photoJobs(payload, [], 'ad');
  assert.deepEqual(jobs[4], { site: 'leboncoin', external_id: '2912345678', url: LIMG + 'p4.jpg?rule=ad-large', order: 4, kind: 'gallery' });
  // without urls_large the plain list is used; duplicates and non-photos are dropped
  const ad = lbcAd(2912345678, 3);
  delete ad.images.urls_large;
  ad.images.urls.push(ad.images.urls[0], LIMG + 'logo.jpg?rule=bo-thumb', 'https://evil.example/x.jpg');
  const r2 = C.adPhotos({ url: payload.url, json: [{ kind: 'next_data', text: JSON.stringify({ props: { pageProps: { ad } } }) }] }, []);
  assert.deepEqual(r2.urls, [0, 1, 2].map(i => LIMG + 'p' + i + '.jpg?rule=ad-image'));
});

test('ad photos: an ad without any picture has no gallery, whatever else its page shows (similar ads)', () => {
  // leboncoin, as seen in the real captures of 2026-11-12: the ad of the blob has no image list at all
  const ad = { list_id: 3307759579, subject: 'Recherche maison a louer', images: { nb_images: 0 } };
  const similar = LIMG + '822fc7ffaad48f6d3f03f0ade1a84f7feadefe31.jpg?rule=ad-image';
  const payload = { url: LBC + '/ad/locations/3307759579', external_id: '3307759579', blob_fresh: true, images: [similar],
    json: [{ kind: 'next_data', id: '__NEXT_DATA__', text: JSON.stringify({ props: { pageProps: { ad } } }) }] };
  const rendered = [{ url: similar, w: 613, h: 460, ad: null, zone: null }];           // even if nothing marks it as foreign
  assert.deepEqual(C.adPhotos(payload, rendered), { urls: [], basis: 'blob' });
  assert.deepEqual(C.photoJobs(payload, rendered, 'ad'), []);
  delete ad.images;
  payload.json[0].text = JSON.stringify({ props: { pageProps: { ad } } });
  assert.deepEqual(C.adPhotos(payload, rendered), { urls: [], basis: 'blob' });
  // seloger: the ad's object is there, its gallery is empty
  const id = '26FLKK77RQYG', url = SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/' + id;
  const r = C.adPhotos({ url, blob_fresh: true, json: [slBlob(slAdState(id, 0))], images: [SIMG + 'sim0.jpg?ci_seal=0f'] },
    [{ url: SIMG + 'sim0.jpg?ci_seal=0f', w: 626, h: 470, ad: null, zone: null }]);
  assert.deepEqual(r, { urls: [], basis: 'blob' });
});

test('ad photos: a stale blob (client-side navigation) is ignored, the images the page rendered are used instead', () => {
  const next = { props: { pageProps: { ad: lbcAd(2912345678, 4) } } };
  const images = [
    'https://www.leboncoin.fr/_next/static/media/logo.x.svg',
    LIMG + 'g1.jpg?rule=classified-628x380-jpg', LIMG + 'g1.jpg?rule=classified-760x460-jpg', LIMG + 'g1.jpg?rule=ad-image',
    LIMG + 'g2.jpg?rule=ad-thumb', LIMG + 'g2.jpg?rule=ad-large', LIMG + 'notshown.jpg?rule=ad-large',
    LIMG + 'similar.jpg?rule=ad-image', LIMG + 'reco.jpg?rule=ad-image', LIMG + 'logo.jpg?rule=bo-thumb', 'https://bat.bing.com/action/0',
  ];
  const payload = { url: LBC + '/ad/locations/2912345679', external_id: '2912345679', blob_fresh: false, images,
    json: [{ kind: 'next_data', text: JSON.stringify(next) }] };
  const rendered = [
    { url: LIMG + 'similar.jpg?rule=classified-628x380-webp', w: 628, h: 380, ad: '2900000001', zone: 'reco' },   // card of another ad
    { url: LIMG + 'g1.jpg?rule=ad-image', w: 600, h: 400, ad: null, zone: null },
    { url: LIMG + 'g2.jpg?rule=ad-thumb', w: 300, h: 200, ad: '2912345679', zone: null },                           // a link to the ad itself
    { url: LIMG + 'reco.jpg?rule=ad-image', w: 600, h: 400, ad: null, zone: 'reco' },                             // carousel of several ads
    { url: LIMG + 'agency.jpg?rule=ad-image', w: 600, h: 400, ad: null, zone: 'link' },                           // links to the agency's page
    { url: LIMG + 'banner.jpg?rule=ad-image', w: 970, h: 250, ad: null, zone: null },                             // banner shape
    { url: LIMG + 'tiny.jpg?rule=ad-image', w: 80, h: 80, ad: null, zone: null },
  ];
  const r = C.adPhotos(payload, rendered);
  assert.equal(r.basis, 'images');
  assert.deepEqual(r.urls, [LIMG + 'g1.jpg?rule=classified-760x460-jpg', LIMG + 'g2.jpg?rule=ad-large'], 'rendered and not foreign only, best variant of each');
  // fresh blob but about another ad (list_id differs): same fallback
  assert.equal(C.adPhotos(Object.assign({}, payload, { blob_fresh: true }), rendered).basis, 'images');
  // an address of the HTML that the page did not render as its own picture is never taken
  assert.deepEqual(C.adPhotos(payload, []), { urls: [], basis: 'none' });
  assert.deepEqual(C.adPhotos({ url: LBC + '/recherche?x=1', images }, rendered), { urls: [], basis: 'none' });
  assert.equal(C.photoForeign({ url: 'x', w: 600, h: 400, ad: null, zone: null }, '1'), false);
  assert.equal(C.photoForeign({ url: 'x', w: 600, h: 400, ad: '2', zone: null }, '1'), true);
  assert.equal(C.photoForeign({ url: 'x', w: 200, h: 700, ad: null, zone: null }, '1'), true);
});

// A SeLoger ad page as the real captures show it (2026-11-12, 277 pages): the ad's own gallery is the list
// app_cldp.data.classified.sections.gallery.images of the state blob __UFRN_LIFECYCLE_SERVERREQUEST__, on mms.seloger.com;
// the page also shows a "similar ads" carousel and agency banners, all on cdnihddipa.cloudimg.io. Keys invented.
function slAdState(id, n, extra) {
  const images = Array.from({ length: n }, (_, i) => ({ key: 'k' + i, url: MIMG + 'own' + i + '.jpg?ci_seal=0f', classification: { name: 'KITCHEN' } }));
  return { app_cldp: { data: Object.assign({ classified: { id, sections: { gallery: { images }, hardFacts: {} },
    similar: [{ id: 'OTHER0000001', gallery: { images: [0, 1, 2, 3, 4, 5, 6, 7].map(i => ({ url: SIMG + 'sim' + i + '.jpg?ci_seal=0f' })) } }] } }, extra || {}) } };
}
function slBlob(state, name) {
  return { kind: 'state', id: name || '__UFRN_LIFECYCLE_SERVERREQUEST__',
    text: 'window["' + (name || '__UFRN_LIFECYCLE_SERVERREQUEST__') + '"]=JSON.parse(' + JSON.stringify(JSON.stringify(state)) + ');' };
}

test('ad photos, seloger: only the gallery of the ad itself, from its state blob — never the similar ads or the banners', () => {
  const id = '26FLKK77RQYG', url = SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/' + id;
  assert.equal(C.externalId(url), id);
  const state = slAdState(id, 3);
  assert.deepEqual(C.parseBlob(slBlob(state)), state);
  assert.equal(C.parseBlob({ kind: 'state', text: 'window.__X__ = {"a":1};' }), null);
  const images = [SIMG + 'banner.png?ci_seal=0f', MIMG + 'agencylogo.jpg?ci_seal=0f', SIMG + 'sim0.jpg?ci_seal=0f&w=626&h=470', MIMG + 'own0.jpg?ci_seal=0f'];
  const rendered = [{ url: SIMG + 'sim0.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: 'OTHER0000001', zone: 'reco' }, { url: SIMG + 'banner.png?ci_seal=0f', w: 600, h: 500, ad: null, zone: 'link' }];
  // other state blobs (visitor data, a list of similar ads with bigger galleries) are never read
  const other = slBlob({ data: { similar: [{ gallery: { images: [0, 1, 2, 3, 4, 5].map(i => ({ url: SIMG + 'x' + i + '.jpg?ci_seal=0f' })) } }] } }, '__UFRN_FETCHER__');
  const payload = { url, external_id: id, blob_fresh: true, json: [other, slBlob(state)], images };
  const r = C.adPhotos(payload, rendered);
  assert.deepEqual(r, { urls: [0, 1, 2].map(i => MIMG + 'own' + i + '.jpg?ci_seal=0f'), basis: 'blob' });
  assert.deepEqual(C.photoJobs(payload, rendered, 'ad').map(j => j.url), r.urls);
  assert.ok(C.photoJobs(payload, rendered, 'ad').every(j => j.kind === 'gallery' && j.external_id === id));
  // older layout of the same object: domains.medias.images
  const old = slAdState(id, 0);
  old.app_cldp.data.classified.domains = { medias: { images: [{ url: MIMG + 'm0.jpg?ci_seal=0f' }] } };
  assert.deepEqual(C.adPhotos({ url, json: [slBlob(old)] }, []).urls, [MIMG + 'm0.jpg?ci_seal=0f']);
  // the blob of ANOTHER ad (client-side navigation, or an id that differs) is not this ad's gallery
  assert.deepEqual(C.adPhotos({ url, json: [slBlob(slAdState('OTHER0000001', 3))], images: [] }, []), { urls: [], basis: 'none' });
  assert.deepEqual(C.adPhotos(Object.assign({}, payload, { blob_fresh: false, images: [] }), []), { urls: [], basis: 'none' });
});

test('ad photos, seloger without its blob: what the page rendered as its own, minus the similar ads, banners and logos', () => {
  const id = '26FLKK77RQYG', url = SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/' + id;
  const rendered = [
    { url: MIMG + 'own0.jpg?ci_seal=0f', w: 1200, h: 800, ad: null, zone: null },
    { url: SIMG + 'banner.png?ci_seal=0f', w: 600, h: 500, ad: null, zone: 'link' },                // agency banner: a link to the agency's page
    { url: MIMG + 'agencylogo.jpg?ci_seal=0f', w: 300, h: 300, ad: null, zone: 'logo' },
    { url: SIMG + 'sim0.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: 'OTHER0000001', zone: 'reco' },
    { url: SIMG + 'sim1.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: null, zone: 'reco' },
    { url: MIMG + 'own1.jpg?ci_seal=0f', w: 1200, h: 800, ad: null, zone: null },
  ];
  const images = rendered.map(r => r.url).concat(SIMG + 'sim2.jpg?ci_seal=0f');
  assert.deepEqual(C.adPhotos({ url, blob_fresh: false, json: [slBlob(slAdState(id, 3))], images }, rendered),
    { urls: [MIMG + 'own0.jpg?ci_seal=0f', MIMG + 'own1.jpg?ci_seal=0f'], basis: 'images' });
});

test('search thumbnails: one loaded photo per result, tied to its ad id', () => {
  const rendered = [
    { url: SIMG + 'logo.jpg?ci_seal=0f&h=50', w: 120, h: 50, ad: 'A1B2C3D4E5F6' },            // agency logo of the card
    { url: SIMG + 'tiny.jpg?ci_seal=0f&w=626&h=470', w: 60, h: 45, ad: 'A1B2C3D4E5F6' },       // too small
    { url: SIMG + 'a0.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: 'A1B2C3D4E5F6' },
    { url: SIMG + 'a1.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: 'A1B2C3D4E5F6' },       // second slide of the same card
    { url: SIMG + 'none.jpg?ci_seal=0f&w=626&h=470', w: 626, h: 470, ad: null },               // not inside a result card
    { url: 'https://www.seloger.com/assets/picto/x.webp', w: 300, h: 300, ad: 'Z9Y8X7W6V5U4' },
    { url: SIMG + 'b0.jpg?ci_seal=0f&w=525&h=394', w: 525, h: 394, ad: 'Z9Y8X7W6V5U4' },
    { url: LIMG + 'x.jpg?rule=ad-image', w: 600, h: 400, ad: 'Q1Q2Q3Q4Q5Q6' },                 // other site's host
  ];
  assert.deepEqual(C.searchThumbs('seloger', rendered), [
    { external_id: 'A1B2C3D4E5F6', url: SIMG + 'a0.jpg?ci_seal=0f&w=626&h=470' }, { external_id: 'Z9Y8X7W6V5U4', url: SIMG + 'b0.jpg?ci_seal=0f&w=525&h=394' }]);
  assert.equal(C.searchThumbs('seloger', rendered, 1).length, 1);
  const jobs = C.photoJobs({ url: SL + '/classified-search?distributionTypes=Rent' }, rendered, 'search');
  assert.deepEqual(jobs[1], { site: 'seloger', external_id: 'Z9Y8X7W6V5U4', url: SIMG + 'b0.jpg?ci_seal=0f&w=525&h=394', order: 0, kind: 'thumb' });
  assert.deepEqual(C.photoJobs({ url: SL + '/classified-search' }, rendered, 'other'), []);
});

test('photo size: tiny pictures are skipped, large ones reduced to 1280 px on the long side', () => {
  assert.equal(C.fitSize(119, 800), null);
  assert.equal(C.fitSize(64, 64), null);
  assert.equal(C.fitSize(0, 0), null);
  assert.deepEqual(C.fitSize(120, 120), { w: 120, h: 120, scaled: false });
  assert.deepEqual(C.fitSize(1280, 960), { w: 1280, h: 960, scaled: false });
  assert.deepEqual(C.fitSize(4000, 3000), { w: 1280, h: 960, scaled: true });
  assert.deepEqual(C.fitSize(1500, 3000), { w: 640, h: 1280, scaled: true });
});

test('photo memo and known-check: nothing is sent twice', () => {
  const job = (id, name, kind) => ({ site: 'leboncoin', external_id: id, url: LIMG + name + '.jpg?rule=ad-large', order: 0, kind: kind || 'gallery' });
  const a = job('1000001', 'a'), b = job('1000001', 'b'), t = job('1000002', 't', 'thumb'), u = job('1000003', 'u', 'thumb');
  const now = 1e12, memo = { [C.photoMemoKey(a)]: now - 1000, [C.photoMemoKey(b)]: now - C.PHOTO.memoTtlMs - 1 };
  assert.notEqual(C.photoMemoKey(a), C.photoMemoKey(job('1000002', 'a')));
  assert.deepEqual(C.photoTodo([a, b, t], memo, now), [b, t]);                      // a: sent a moment ago; b: forgotten after a day
  assert.deepEqual(Object.keys(C.photoMemoPrune(memo, now)), [C.photoMemoKey(a)]);
  assert.equal(Object.keys(C.photoMemoPrune({ x: now - 3, y: now - 2, z: now - 1 }, now, 1000, 2)).join(), 'z,y');
  // server: b is known; ad 1000002 already has photos (its thumbnail is not needed); ad 1000003 has none
  const split = C.photoAfterKnown([b, t, u], { known: [true, false, false], counts: { 1000001: 5, 1000002: 3, 1000003: 0 } });
  assert.deepEqual(split, { todo: [u], done: [b, t] });
  // an ad two photos under its cap of 30 only gets two more
  const many = [job('1000009', 'x1'), job('1000009', 'x2'), job('1000009', 'x3')];
  assert.deepEqual(C.photoAfterKnown(many, { known: [false, false, false], counts: { 1000009: 28 } }).todo, many.slice(0, 2));
});

function photoRun(jobs, o) {
  const log = [], clock = { t: 0 };
  const deps = Object.assign({
    now: () => clock.t,
    sleep: async ms => { log.push('sleep ' + ms); clock.t += ms; },
    fetchImage: async url => { log.push('fetch ' + url); clock.t += 1000; return { blob: {}, width: 10, height: 10 }; },
    upload: async job => { log.push('upload ' + job.url); return { ok: true, status: 200 }; },
  }, o || {});
  return C.runPhotoJobs(jobs, deps).then(res => ({ res, log, clock }));
}
const J = (n, id) => ({ site: 'leboncoin', external_id: id || '1000001', url: 'u' + n, order: n, kind: 'gallery' });

test('photo run: one at a time with a pause, within the time budget of the page', async () => {
  const jobs = [J(0), J(1), J(2), J(3)];
  const { res, log } = await photoRun(jobs, { budgetMs: 2500, delayMs: 150 });
  assert.deepEqual(log, ['fetch u0', 'upload u0', 'sleep 150', 'fetch u1', 'upload u1', 'sleep 150', 'fetch u2', 'upload u2']);
  assert.equal(res.sent, 3);
  assert.equal(res.stopped, 'budget');
  assert.deepEqual(res.done, jobs.slice(0, 3));                                     // the fourth is for a later visit
  const all = await photoRun(jobs);
  assert.equal(all.res.sent, 4);
  assert.equal(all.res.stopped, null);
  assert.equal(C.PHOTO.budgetMs, 25000);
});

test('photo run: 403 or 429 from the image host stops the page, without retry', async () => {
  for (const status of [403, 429]) {
    const { res, log } = await photoRun([J(0), J(1), J(2)], { fetchImage: async url => (url === 'u1' ? { blocked: status } : { blob: {} }) });
    assert.equal(res.stopped, 'blocked');
    assert.match(res.error, new RegExp(String(status)));
    assert.equal(res.sent, 1);
    assert.equal(log.filter(l => l.startsWith('fetch') || l.startsWith('upload')).length, 1, 'u1 is not uploaded, u2 not even fetched');
    assert.deepEqual(res.done, [J(0)]);
  }
});

test('photo run: skipped pictures, full ads and server failures', async () => {
  const fetchImage = async url => (url === 'u0' ? { skip: 'small' } : url === 'u1' ? { skip: 'network', transient: true } : { blob: {} });
  const a = await photoRun([J(0), J(1), J(2)], { fetchImage });
  assert.equal(a.res.sent, 1);
  assert.equal(a.res.skipped, 2);
  assert.deepEqual(a.res.done, [J(0), J(2)]);                                       // the tiny one is not tried again, the network failure is
  const full = await photoRun([J(0), J(1), J(2, '1000002')], { upload: async job => (job.external_id === '1000001' ? { ok: false, status: 409 } : { ok: true }) });
  assert.equal(full.res.sent, 1);
  assert.deepEqual(full.log.filter(l => l.startsWith('fetch')), ['fetch u0', 'fetch u2']);   // the ad at its cap is left alone
  const down = await photoRun([J(0), J(1)], { upload: async () => ({ ok: false, status: 0, error: 'Serveur injoignable' }) });
  assert.equal(down.res.stopped, 'server');
  assert.match(down.res.error, /injoignable/);
  assert.equal(down.log.filter(l => l.startsWith('fetch')).length, 1);
  const refused = await photoRun([J(0), J(1)], { upload: async job => (job.url === 'u0' ? { ok: false, status: 422 } : { ok: true }) });
  assert.equal(refused.res.sent, 1);
  assert.deepEqual(refused.res.done, [J(0), J(1)]);
  const thrown = await photoRun([J(0)], { fetchImage: async () => { throw new Error('x'); } });
  assert.deepEqual([thrown.res.sent, thrown.res.skipped, thrown.res.done.length], [0, 1, 0]);
});

// ---- updated captures, payload ------------------------------------------------------------------------------------
test('updates: only when the page shows meaningfully more', () => {
  const base = { cards: 10, text: 5000, images: 8 };
  assert.equal(C.grewEnough(base, base), false);
  assert.equal(C.grewEnough(base, { cards: 11, text: 5000, images: 8 }), true);
  assert.equal(C.grewEnough(base, { cards: 10, text: 5100, images: 8 }), false);
  assert.equal(C.grewEnough(base, { cards: 10, text: 5200, images: 8 }), true);
  assert.equal(C.grewEnough({ cards: 0, text: 20000, images: 0 }, { cards: 0, text: 20300, images: 0 }), false);   // under 3 %
  assert.equal(C.grewEnough(base, { cards: 10, text: 5000, images: 9 }), false);
  assert.equal(C.grewEnough(base, { cards: 10, text: 5000, images: 10 }), true);
  assert.equal(C.grewEnough(base, { cards: 9, text: 4000, images: 2 }), false);
  assert.equal(C.grewEnough(null, base), false);
  assert.equal(C.shouldSend({ [C.dedupKey(LBC + '/recherche')]: { h: 'h0', t: 1000 } }, LBC + '/recherche', 'h1', 5000), true);   // new content: not blocked
});

test('payload: the result cards are never dropped; a stale blob goes first', () => {
  const cards = Array.from({ length: 30 }, (_, i) => ({ id: String(2900000000 + i), href: LBC + '/ad/locations/' + (2900000000 + i), text: 'T'.repeat(300), images: [] }));
  const p = { url: LBC + '/recherche', text: 'x'.repeat(4000), html: '<p>' + 'h'.repeat(60000) + '</p>', images: ['https://a/1.jpg'], cards,
    json: [{ kind: 'next_data', id: '__NEXT_DATA__', text: 'j'.repeat(50000), truncated: false }] };
  const size = o => C.utf8Length(JSON.stringify(o));
  const stale = C.fitPayload(Object.assign({ blob_fresh: false }, p), 90000);
  assert.deepEqual(stale.trimmed, ['json:__NEXT_DATA__']);
  assert.ok(stale.html.length > 60000 && stale.json[0].text === '' && stale.json[0].truncated === true);
  const fresh = C.fitPayload(Object.assign({ blob_fresh: true }, p), 90000);
  assert.deepEqual(fresh.trimmed, ['html']);
  const tiny = C.fitPayload(Object.assign({ blob_fresh: true }, p), 16000);
  assert.deepEqual(tiny.cards, cards);
  assert.ok(tiny.trimmed.includes('html') && tiny.trimmed.includes('json:__NEXT_DATA__') && tiny.trimmed.includes('text'));
  assert.ok(size(tiny) <= 16000 + 200);
  assert.ok(C.LIMITS.htmlSearch >= 2 * C.LIMITS.html && C.LIMITS.htmlSearch + C.LIMITS.text < C.LIMITS.payload);
});

// ---- autopilot ------------------------------------------------------------------------------------------------------
test('autopilot: only ad and search pages of www.leboncoin.fr and www.seloger.com', () => {
  assert.equal(C.apKind(LBC + '/recherche?category=10&page=2'), 'search');
  assert.equal(C.apKind(LBC + '/ad/locations/2912345678'), 'ad');
  assert.equal(C.apKind(SL + '/classified-search?distributionTypes=Rent'), 'search');
  assert.equal(C.apKind(SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG'), 'ad');
  for (const url of [
    'http://www.leboncoin.fr/recherche', 'https://m.leboncoin.fr/recherche', 'https://leboncoin.fr/recherche', 'https://www.leboncoin.fr:8443/recherche',
    'https://user:pw@www.leboncoin.fr/recherche', LBC + '/', LBC + '/compte/part/mes-annonces', LBC + '/messages', LBC + '/dc/cookies',
    SL + '/mon-compte/', SL + '/bien/a-louer', 'https://www.pap.fr/annonces/x-r451234567', 'https://evil.example/ad/locations/2912345678',
    'javascript:alert(1)', 'chrome://settings', '', null,
  ]) assert.equal(C.apKind(url), null, String(url));
});

test('autopilot: next result page is the page parameter plus one, unless the page says there is none', () => {
  const s = LBC + '/recherche?category=10&locations=Poissy_78300';
  assert.equal(C.nextSearchUrl(s, {}), s + '&page=2');
  assert.equal(C.nextSearchUrl(s + '&page=2#x', { results: 12 }), s + '&page=3');
  assert.equal(C.nextSearchUrl(SL + '/classified-search?distributionTypes=Rent&page=6'), SL + '/classified-search?distributionTypes=Rent&page=7');
  assert.equal(C.nextSearchUrl(s + '&page=2', { results: 0 }), null);                // no new ad on that page
  assert.equal(C.nextSearchUrl(s + '&page=4', { results: 30, max_pages: 4 }), null);
  assert.equal(C.nextSearchUrl(s + '&page=3', { results: 30, max_pages: 4 }), s + '&page=4');
  assert.equal(C.nextSearchUrl(s + '&page=abc'), null);
  assert.equal(C.nextSearchUrl(s + '&page=500'), null);
  assert.equal(C.nextSearchUrl(LBC + '/ad/locations/2912345678'), null);
  // the page's own rel=next link wins, when it is a search page of the same site
  assert.equal(C.nextSearchUrl(s, { next: LBC + '/recherche?category=10&o=2', results: 5 }), LBC + '/recherche?category=10&o=2');
  assert.equal(C.nextSearchUrl(s, { next: 'https://evil.example/recherche?page=2', results: 5 }), null);
  assert.equal(C.nextSearchUrl(s, { next: LBC + '/compte/x', results: 5 }), null);
  assert.equal(C.nextSearchUrl(s, { next: SL + '/classified-search?page=2', results: 5 }), null);
  assert.equal(C.searchMaxPages(JSON.stringify({ props: { pageProps: { searchData: { max_pages: 10 } } } })), 10);
  assert.equal(C.searchMaxPages('{"props":{}}'), null);
});

test('autopilot: queue from the server list keeps its order and only allowed, not yet captured ads', () => {
  const items = [
    { url: LBC + '/ad/locations/2900000001' }, { url: LBC + '/ad/locations/2900000002', captured_at: '2026-11-12T10:00:00Z' },
    { url: 'https://evil.example/ad/locations/2900000003' }, { url: LBC + '/recherche?x=1' }, { url: LBC + '/compte/2900000004.htm' },
    { url: SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG' }, { url: LBC + '/ad/locations/2900000001' },
    { url: LBC + '/ad/locations/2900000005' }, null, { url: 5 },
  ];
  assert.deepEqual(C.apTodoQueue(items, [C.dedupKey(LBC + '/ad/locations/2900000005')]).map(q => q.url),
    [LBC + '/ad/locations/2900000001', SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG']);
  assert.deepEqual(C.apTodoQueue('junk'), []);
});

test('autopilot: settings are per site and the owner\'s choice (defaults 30 s, 80, 300, 6 h; 0 allowed everywhere)', () => {
  const def = { intervalS: 30, variationPct: 25, runCap: 80, dayCap: 300, resumeH: 6, outOfCriteria: false };
  assert.deepEqual(C.apSettings(), { leboncoin: def, seloger: def });
  assert.deepEqual(C.apSettings({ leboncoin: { intervalS: 0, runCap: 0, dayCap: 0, resumeH: 0 } }),
    { leboncoin: { intervalS: 0, variationPct: 25, runCap: 0, dayCap: 0, resumeH: 0, outOfCriteria: false }, seloger: def });
  assert.deepEqual(C.apSiteSettings({ intervalS: '5', runCap: '5000', dayCap: '12', resumeH: '0,5' }), { intervalS: 5, variationPct: 25, runCap: 5000, dayCap: 12, resumeH: 0.5, outOfCriteria: false });
  assert.deepEqual(C.apSiteSettings({ intervalS: 'abc', runCap: '', dayCap: null, resumeH: undefined }), def);
  assert.deepEqual(C.apSiteSettings({ intervalS: -5, runCap: -1, dayCap: 2.6, resumeH: -3 }), { intervalS: 0, variationPct: 25, runCap: 0, dayCap: 3, resumeH: 0, outOfCriteria: false });
  assert.deepEqual(C.AP_SITES, ['leboncoin', 'seloger']);
  assert.equal(C.apSite(LBC + '/recherche?x=1'), 'leboncoin');
  assert.equal(C.apSite(SL + '/classified-search?x=1'), 'seloger');
  assert.equal(C.apSite('https://m.seloger.com/classified-search'), null);
  assert.equal(C.apSite(LBC + '/compte'), null);
});

test('autopilot: caps per run and per day (0 = no limit), and only the site\'s own addresses', () => {
  const now = new Date(2026, 10, 12, 15, 0, 0).getTime(), day = C.apDayKey(now);
  assert.equal(day, '2026-11-12');
  assert.equal(C.apToday({ day, count: 7 }, now), 7);
  assert.equal(C.apToday({ day: '2026-11-11', count: 299 }, now), 0);              // a new day starts at zero
  const sl = SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG';
  const queue = [{ url: 'https://evil.example/x' }, { url: sl }, { url: LBC + '/ad/locations/2900000001' }, { url: LBC + '/ad/locations/2900000002' }];
  assert.deepEqual(C.apNext({ queue, run: 0 }, null, {}, now, 'leboncoin'), { load: queue[2], skip: 2 });   // foreign and other-site addresses are never loaded
  assert.deepEqual(C.apNext({ queue, run: 0 }, null, {}, now, 'seloger'), { load: queue[1], skip: 1 });
  assert.deepEqual(C.apNext({ queue, run: 80 }, null, {}, now, 'leboncoin'), { stop: 'run-cap' });
  assert.deepEqual(C.apNext({ queue, run: 5 }, null, { runCap: 5 }, now, 'leboncoin'), { stop: 'run-cap' });
  assert.deepEqual(C.apNext({ queue, run: 4 }, { day, count: 300 }, {}, now, 'leboncoin'), { stop: 'day-cap' });
  assert.deepEqual(C.apNext({ queue, run: 4 }, { day: '2026-11-11', count: 300 }, {}, now, 'leboncoin').load, queue[2]);
  assert.deepEqual(C.apNext({ queue, run: 100000 }, { day, count: 100000 }, { runCap: 0, dayCap: 0 }, now, 'leboncoin').load, queue[2]);
  assert.deepEqual(C.apNext({ queue: [], run: 4 }, null, {}, now, 'leboncoin'), { stop: 'done' });
  assert.deepEqual(C.apNext({ queue: queue.slice(0, 2), run: 4 }, null, {}, now, 'leboncoin'), { stop: 'done' });
  assert.deepEqual(C.apTodoQueue([{ url: sl }, { url: LBC + '/ad/locations/2900000001' }], [], 'seloger').map(q => q.url), [sl]);
  assert.deepEqual(C.apCanStart({ now, counter: { day, count: 300 } }), { ok: false, reason: 'day-cap' });
  assert.deepEqual(C.apCanStart({ now, counter: { day, count: 10 }, settings: { dayCap: 10 } }), { ok: false, reason: 'day-cap' });
  assert.deepEqual(C.apCanStart({ now, counter: { day, count: 100000 }, settings: { dayCap: 0 } }), { ok: true });
});

test('autopilot: block after a challenge — resumption after N hours, or manual only when N is 0', () => {
  const now = 1.7e12, h = 3600 * 1000;
  assert.deepEqual(C.apBlock(now, {}), { at: now, until: now + 6 * h });
  assert.deepEqual(C.apBlock(now, { resumeH: 1.5 }), { at: now, until: now + 1.5 * h });
  assert.deepEqual(C.apBlock(now, { resumeH: 0 }), { at: now, until: 0 });
  const b = C.apBlock(now, { resumeH: 2 });
  assert.equal(C.apBlocked(b, now + h), true);
  assert.equal(C.apBlocked(b, now + 2 * h), false);                                 // the delay has passed
  assert.equal(C.apBlocked(C.apBlock(now, { resumeH: 0 }), now + 1000 * h), true);  // never by itself
  assert.equal(C.apBlocked(null, now), false);
  assert.deepEqual(C.apCanStart({ now: now + h, block: b }), { ok: false, reason: 'blocked', until: b.until });
  assert.deepEqual(C.apCanStart({ now: now + 3 * h, block: b }), { ok: true });
  assert.deepEqual(C.apCanStart({ now: now + 3 * h, block: { at: now, until: 0 } }), { ok: false, reason: 'blocked', until: 0 });
});

test('autopilot: a failed page is tried once more; twice the same page or three in a row stops', () => {
  const a = LBC + '/ad/locations/2900000001', b = LBC + '/ad/locations/2900000002', c = LBC + '/ad/locations/2900000003';
  let st = { fails: {}, streak: 0 };
  let f = C.apFailure(st, a);
  assert.deepEqual([f.stop, f.retry, f.streak], [null, true, 1]);
  st = { fails: f.fails, streak: 0 };                                              // a success in between resets the streak
  f = C.apFailure(st, a + '#x');
  assert.deepEqual([f.stop, f.retry], ['same-url-twice', false]);
  st = { fails: {}, streak: 0 };
  for (const [url, stop] of [[a, null], [b, null], [c, 'three-failures']]) {
    f = C.apFailure(st, url);
    assert.equal(f.stop, stop, url);
    st = { fails: f.fails, streak: f.streak };
  }
});

test('autopilot: challenge, error and login pages are recognised; ordinary pages are not', () => {
  const page = { title: 'Locations Poissy - leboncoin', text: 'x'.repeat(3000), textLength: 9000, frames: [], status: 200, url: LBC + '/recherche?x=1' };
  assert.equal(C.detectStop(page), null);
  assert.equal(C.detectStop(Object.assign({}, page, { frames: ['https://www.googletagmanager.com/ns.html?id=GTM-1', 'https://www.youtube.com/embed/x'] })), null);
  assert.equal(C.detectStop(Object.assign({}, page, { text: 'Appartement avec captcha de sécurité à l\'entrée. ' + 'x'.repeat(3000) })), null);   // a long ordinary text
  const wall = { src: 'https://geo.captcha-delivery.com/captcha/?initialCid=x', w: 1100, h: 800, visible: true, cover: 1 };
  assert.equal(C.detectStop(Object.assign({}, page, { frames: [wall] })), 'challenge');
  assert.equal(C.detectStop({ title: 'leboncoin.fr', text: '', textLength: 0, frames: [Object.assign({}, wall, { src: '//geo.captcha-delivery.com/captcha/?x' })], status: 200 }), 'challenge');
  assert.equal(C.detectStop({ title: 'leboncoin.fr', text: '', textLength: 0, frames: ['//geo.captcha-delivery.com/captcha/?x'], status: 403 }), 'challenge');   // by its status
  assert.equal(C.detectStop({ title: 'Just a moment...', text: 'Checking your browser', textLength: 21, frames: [], status: 200 }), 'challenge');
  assert.equal(C.detectStop({ title: 'seloger.com', text: 'Nous avons détecté une activité inhabituelle. Merci de confirmer que vous n\'êtes pas un robot.', frames: [], status: 200 }), 'challenge');
  assert.equal(C.detectStop({ title: 'x', text: 'Accès refusé', frames: [], status: 403 }), 'challenge');
  assert.equal(C.detectStop({ title: 'x', text: 'Too many requests', frames: [], status: 429 }), 'challenge');
  assert.equal(C.detectStop(Object.assign({}, page, { status: 500 })), 'http-error');
  assert.equal(C.detectStop(Object.assign({}, page, { status: 404 })), 'http-error');
  assert.equal(C.detectStop(Object.assign({}, page, { status: 410, text: 'Cette annonce est désactivée', textLength: 28 })), 'http-error');
  assert.equal(C.detectStop(Object.assign({}, page, { url: LBC + '/compte/connexion' })), 'login');
  assert.equal(C.detectStop(Object.assign({}, page, { url: SL + '/login.htm?return=x' })), 'login');
  assert.equal(C.detectStop(Object.assign({}, page, { status: 0 })), null);
  for (const k of ['challenge', 'http-error', 'login', 'same-url-twice', 'three-failures', 'run-cap', 'day-cap', 'tab-closed', 'done', 'user', 'blocked']) assert.ok(C.AP_STOPS[k], k);
});

// ---- challenge detection: only a challenge that actually blocks the page (0.2.1) ------------------------------------
const RICH = { title: 'Location appartement 2 pièces Poissy (78300) - SeLoger', text: 'Appartement 2 pièces 41 m² '.repeat(100), textLength: 21000, cards: 0,
  frames: [], status: 200, url: SL + '/annonces/locations/appartement/poissy-78/centre/245123456.htm' };
const frame = (src, w, h, visible, cover) => ({ src, w, h, visible, cover: cover || 0 });
const RECAPTCHA = 'https://www.google.com/recaptcha/api2/anchor?ar=1&k=x', HCAPTCHA = 'https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html',
  DATADOME = 'https://geo.captcha-delivery.com/captcha/?initialCid=x', TURNSTILE = 'https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile/x';

test('challenge: a captcha frame that does not block the page is not a challenge', () => {
  const rich = frames => C.stopDetail(Object.assign({}, RICH, { frames }));
  assert.equal(rich([frame(RECAPTCHA, 256, 60, false)]), null);                    // invisible reCAPTCHA of a contact form
  assert.equal(rich([frame(RECAPTCHA, 0, 0, false), frame(HCAPTCHA, 0, 0, false)]), null);
  assert.equal(rich([frame(RECAPTCHA, 304, 78, true, 0.03)]), null);               // the visible "I'm not a robot" box of a form
  assert.equal(rich([frame(RECAPTCHA, 400, 580, true, 0.3)]), null);               // even its image grid: the page has its content
  assert.equal(rich([frame(HCAPTCHA, 400, 600, true, 0.3)]), null);
  assert.equal(rich([frame(DATADOME, 0, 0, false)]), null);                        // hidden anti-bot frame
  assert.equal(rich([frame(DATADOME, 1100, 800, false, 0)]), null);                // large but display:none / off-screen
  assert.equal(rich([frame(DATADOME, 1, 1, true)]), null);                         // a pixel
  assert.equal(rich([frame(DATADOME, 300, 100, true, 0.04)]), null);
  assert.equal(rich([frame(TURNSTILE, 300, 65, true, 0.02)]), null);               // Turnstile widget of a form
  assert.equal(rich([RECAPTCHA, DATADOME]), null);                                 // box unknown: never counts
  // the same frames on a page of results recognised by its cards, short text or not
  assert.equal(C.stopDetail(Object.assign({}, RICH, { textLength: 900, cards: 12, frames: [frame(RECAPTCHA, 400, 580, true, 0.3)] })), null);
  assert.equal(C.stopDetail(Object.assign({}, RICH, { textLength: 900, cards: 12, text: 'Vérification captcha', frames: [] })), null);
});

test('challenge: a frame or a page that blocks is one, and says which rule', () => {
  const rule = o => { const d = C.stopDetail(Object.assign({}, RICH, o)); return d && d.reason + ':' + d.rule; };
  assert.equal(rule({ frames: [frame(DATADOME, 1100, 800, true, 1)] }), 'challenge:frame-wall');                       // overlay on a loaded page
  assert.equal(rule({ frames: [frame(DATADOME, 700, 500, true, 0.55)] }), 'challenge:frame-wall');
  assert.equal(rule({ frames: [frame(DATADOME, 400, 300, true, 0.14)] }), null);                                       // small, over a page that shows its ad
  assert.equal(rule({ text: 'x', textLength: 1, frames: [frame(DATADOME, 400, 300, true, 0.14)] }), 'challenge:frame-wall');   // interstitial: nothing else
  assert.equal(rule({ text: '', textLength: 0, frames: [frame(TURNSTILE, 300, 150, true, 0.05)] }), 'challenge:frame-wall');
  assert.equal(rule({ text: 'Un instant', textLength: 10, frames: [frame(RECAPTCHA, 400, 580, true, 0.3)] }), 'challenge:frame-form');
  assert.equal(rule({ text: 'Un instant', textLength: 10, frames: [frame(HCAPTCHA, 400, 600, true, 0.3)] }), 'challenge:frame-form');
  assert.equal(rule({ text: 'Un instant', textLength: 10, frames: [frame(RECAPTCHA, 256, 60, false)] }), null);       // invisible, even on an empty page
  assert.equal(rule({ title: 'Just a moment...', text: 'Checking', textLength: 8 }), 'challenge:title');
  assert.equal(rule({ title: 'Vérification de sécurité', text: 'x', textLength: 1 }), 'challenge:title');
  assert.equal(rule({ title: 'Vérification des diagnostics - appartement Poissy' }), null);                           // an ordinary long page
  assert.equal(rule({ title: 'VERIFICATION', textLength: 900, cards: 8 }), null);
  assert.equal(rule({ text: 'Merci de confirmer que vous n\'êtes pas un robot', textLength: 48 }), 'challenge:text');
  assert.equal(rule({ text: 'x', textLength: 1, status: 403 }), 'challenge:status');
  assert.equal(rule({ status: 403 }), 'http-error:http-error');                                                         // a full page with an error status
  assert.equal(rule({ status: 404 }), 'http-error:http-error');
  assert.equal(rule({ url: SL + '/mon-compte/' }), 'login:login');
  for (const t of ['Location appartement Poissy', 'Appartement à louer - vérification du dossier', 'Accession', 'Vérifié : studio Paris', 'Verifications', 'Access', 'Accès direct RER']) {
    assert.equal(rule({ title: t, text: 'x'.repeat(100), textLength: 100 }), t === 'Verifications' ? 'challenge:title' : null, t);
  }
});

test('challenge: two-step confirmation — a skeleton that becomes a real page is not one, a real interstitial is', () => {
  const skeleton = Object.assign({}, RICH, { title: 'SeLoger', text: 'Chargement… captcha', textLength: 19, frames: [frame(RECAPTCHA, 400, 580, true, 0.3)] });
  const first = C.stopDetail(skeleton);
  assert.ok(first && first.reason === 'challenge');
  assert.equal(C.confirmStop(first, C.stopDetail(RICH)), null);                                                        // 3 s later: the ad
  assert.equal(C.confirmStop(first, C.stopDetail(Object.assign({}, RICH, { frames: [frame(RECAPTCHA, 256, 60, false)] }))), null);
  assert.equal(C.confirmStop(null, C.stopDetail(skeleton)), null);
  // invented interstitial, shaped like an anti-bot one: empty document, one captcha frame over the whole window, 403
  const wall = { title: 'seloger.com', text: '', textLength: 0, cards: 0, frames: [frame(DATADOME, 1100, 800, true, 1)], status: 403, url: SL + '/classified-search?x=1&token=SECRET' };
  const a = C.stopDetail(wall), b = C.confirmStop(a, C.stopDetail(wall));
  assert.deepEqual(b, { reason: 'challenge', rule: 'frame-wall' });
  assert.equal(C.STOP.confirmMs, 3000);
});

test('challenge: the evidence kept about a stop holds the listed fields only', () => {
  const info = { title: 'T'.repeat(300), text: '  Accès\n\n refusé ' + 'y'.repeat(400), textLength: 5000, cards: 2, status: 403, url: SL + '/classified-search?x=1&token=SECRET#frag',
    frames: [frame(DATADOME + '&secret=1', 1100.4, 800, true, 0.987), 'https://user:pw@www.google.com/recaptcha/api2/anchor?k=KEY', { src: 'about:blank' }] };
  const e = C.stopEvidence(info, { reason: 'challenge', rule: 'frame-wall' });
  assert.deepEqual(Object.keys(e).sort(), ['cards', 'frames', 'path', 'reason', 'rule', 'status', 'text', 'textLength', 'title']);
  assert.equal(e.title.length, 200); assert.equal(e.text.length, 200); assert.ok(e.text.startsWith('Accès refusé y'));
  assert.equal(e.path, '/classified-search'); assert.equal(e.status, 403); assert.equal(e.textLength, 5000);
  assert.deepEqual(e.frames, [{ host: 'geo.captcha-delivery.com', w: 1100, h: 800, visible: true, cover: 0.99 }, { host: 'www.google.com', w: 0, h: 0, visible: false, cover: 0 },
    { host: '', w: 0, h: 0, visible: false, cover: 0 }]);
  assert.ok(!/SECRET|secret|KEY|pw@/.test(JSON.stringify(e)));
  const d = C.stopDiag(Object.assign({}, e, { confirmed: true, confirmMs: 3000, extra: 'PAGE CONTENT', path: '/a?q=SECRET', frames: e.frames.concat({ host: 'evil.example/<b>', w: 'x' }) }));
  assert.ok(!('extra' in d) && d.path === '/a' && d.confirmed === true && d.frames[3].host === 'evil.exampleb' && d.frames[3].w === 0);
  assert.ok(JSON.stringify({ site: 'seloger', kind: 'autopilot-stop', diag: C.stopDiag(Object.assign({}, e, { frames: Array(40).fill(e.frames[0]) })) }).length < 8192);
  const lines = C.stopLines(d, { site: 'seloger', version: '0.2.1', at: 0 });
  assert.ok(lines[0].includes('seloger') && lines.some(l => l.startsWith('Règle : frame-wall (challenge) · confirmée après 3 s')) && lines.some(l => l.includes('geo.captcha-delivery.com · 1100×800 · visible')));
});

// ---- search walks -------------------------------------------------------------------------------------------------
const SEARCH = LBC + '/recherche?category=10&locations=r_12&real_estate_type=2%2C1&sort=time';
// shared with the backend's tests (app/tests/test_walks.py): the two implementations must give the same strings
const SIGNATURES = [
  [SEARCH, 'leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time'],
  [SEARCH + '&page=7&from=ms&sa=2026-11-12T12%3A33%3A41.6Z&saved_id_view=4cfb39b1&utm_source=x#top', 'leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time'],
  [LBC + '/recherche?sort=time&locations=r_12&real_estate_type=1,2&category=10', 'leboncoin /recherche?category=10&locations=r_12&real_estate_type=1,2&sort=time'],
  [LBC + '/Recherche/?text=3+pi%C3%A8ces', 'leboncoin /recherche?text=3 pièces'],
  [SL + '/classified-search?distributionTypes=Rent&estateTypes=House,Apartment&priceMax=2100&m=homepage_relaunch&page=3', 'seloger /classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2100'],
  [SL + '/classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2000', 'seloger /classified-search?distributionTypes=Rent&estateTypes=Apartment,House&priceMax=2000'],
  [SL + '/immobilier/locations/immo-poissy-78/', 'seloger /immobilier/locations/immo-poissy-78?'],
];

test('walk: the signature of a search ignores the page, the order of the parameters and the volatile ones', () => {
  for (const [url, sig] of SIGNATURES) assert.equal(C.searchSignature(url), sig, url);
  assert.notEqual(C.searchSignature(SEARCH), C.searchSignature(SEARCH.replace('r_12', 'r_13')));      // another search
  for (const url of [LBC + '/ad/locations/2912345678', LBC + '/compte/recherche', 'https://example.org/recherche?x=1', LBC + '/', 'nonsense',
    LBC + '/recherche?q=' + 'x'.repeat(2100)]) assert.equal(C.searchSignature(url), null, url);
  assert.equal(C.searchPage(SEARCH), 1); assert.equal(C.searchPage(SEARCH + '&page=12'), 12);
  assert.equal(C.searchPage(SEARCH + '&page=0'), null); assert.equal(C.searchPage(SEARCH + '&page=abc'), null);
  assert.equal(C.searchFirstUrl(SEARCH + '&page=12#x'), SEARCH);
  assert.equal(C.searchFirstUrl(LBC + '/ad/locations/2912345678'), null);
  assert.equal(C.searchFirstUrl('https://m.leboncoin.fr/recherche?category=10'), null);                // not an address the autopilot loads
});

test('walk: next page and why a search ends', () => {
  assert.deepEqual(C.searchNext(SEARCH, { results: 35 }), { url: SEARCH + '&page=2', end: null });
  assert.deepEqual(C.searchNext(SEARCH + '&page=4', { results: 0 }), { url: null, end: 'no-new-ads' });
  assert.deepEqual(C.searchNext(SEARCH + '&page=4', { results: 3, max_pages: 4 }), { url: null, end: 'last-page' });
  assert.deepEqual(C.searchNext(SEARCH + '&page=500', { results: 3 }), { url: null, end: 'page-limit' });
  assert.deepEqual(C.searchNext(SEARCH, { results: 3, next: LBC + '/compte' }), { url: null, end: 'bad-next' });
  assert.deepEqual(C.searchNext(LBC + '/ad/locations/2912345678', {}), { url: null, end: 'bad-next' });
  assert.equal(C.nextSearchUrl(SEARCH, { results: 2 }), SEARCH + '&page=2');                          // the older name still answers
  assert.equal(C.searchTotal('{"props":{"pageProps":{"searchData":{"total":412,"max_pages":12}}}}'), 412);
  assert.equal(C.searchTotal('{"props":{}}'), null); assert.equal(C.searchTotal('not json'), null);
});

function walked(firstUrl, pages, end, opts) {
  let w = C.walkNew({ id: 'w1', url: firstUrl, now: Date.UTC(2026, 10, 12, 10) });
  pages.forEach((p, i) => { w = C.walkPage(w, Object.assign({ url: i === 0 ? firstUrl : SEARCH + '&page=' + (C.searchPage(firstUrl) + i), capture_id: 'c' + i, ads: ['a' + i, 'b' + i] }, p)); });
  return C.walkSummary(Object.assign(w, opts || {}), end, Date.UTC(2026, 10, 12, 10, 5));
}

test('walk: complete only from page 1, every page captured, natural end', () => {
  const ok = walked(SEARCH, [{ total: 6 }, {}, { ads: ['a2', 'a1'] }], 'end');
  assert.equal(ok.complete, true); assert.equal(ok.why, null);
  assert.deepEqual([ok.id, ok.site, ok.signature, ok.url, ok.first_page, ok.n_pages, ok.n_ads, ok.site_total, ok.end],
    ['w1', 'leboncoin', C.searchSignature(SEARCH), SEARCH, 1, 3, 5, 6, 'end']);
  assert.deepEqual(ok.pages, [{ page: 1, capture_id: 'c0', ads: ['a0', 'b0'] }, { page: 2, capture_id: 'c1', ads: ['a1', 'b1'] }, { page: 3, capture_id: 'c2', ads: ['a2', 'a1'] }]);
  assert.equal(ok.started_at, '2026-11-12T10:00:00.000Z'); assert.equal(ok.ended_at, '2026-11-12T10:05:00.000Z');
  // started further than page 1 (the ordinary "Activer": the pages after the one the user was on)
  const late = walked(SEARCH + '&page=2', [{}, {}], 'end');
  assert.deepEqual([late.complete, late.why, late.first_page, late.pages.map(p => p.page)], [false, 'not-from-page-1', 2, [2, 3]]);
  // cut: cap, challenge, error, tab closed, user stop, this code's page limit
  for (const end of ['run-cap', 'day-cap', 'challenge', 'http-error', 'login', 'tab-closed', 'user', 'same-url-twice', 'three-failures', 'page-limit', 'bad-next', 'no-next-page']) {
    const cut = walked(SEARCH, [{}, {}], end);
    assert.deepEqual([cut.complete, cut.why], [false, 'stopped:' + end], end);
  }
  // a page whose capture the server did not take; no page at all; no ad at all
  assert.deepEqual([walked(SEARCH, [{}, { capture_id: null }], 'end').why], ['page-not-captured']);
  assert.equal(walked(SEARCH, [], 'end').why, 'no-page');
  assert.equal(walked(SEARCH, [{ ads: [] }], 'end').why, 'no-ad');
  // the site showed something else than the page asked for
  assert.equal(walked(SEARCH, [{}, { url: SEARCH + '&page=5' }], 'end').why, 'page-mismatch');
  assert.equal(walked(SEARCH, [{}, { url: SEARCH }], 'end').why, 'page-mismatch');                      // sent back to page 1
  assert.equal(walked(SEARCH, [{}, { url: LBC + '/recherche?category=9&page=2' }], 'end').why, 'other-search');
  assert.equal(C.walkNew({ id: 'x', url: LBC + '/ad/locations/2912345678', now: 0 }), null);
});

test('walk: the tag of a capture names the walk and the page being loaded; other pages get none', () => {
  let w = C.walkNew({ id: 'w9', url: SEARCH, now: 0 });
  assert.deepEqual(C.walkTag(w, SEARCH + '&from=ms'), { id: 'w9', site: 'leboncoin', signature: w.signature, page: 1, started_at: '1970-01-01T00:00:00.000Z' });
  w = C.walkPage(w, { url: SEARCH, capture_id: 'c', ads: [] });
  assert.equal(C.walkTag(w, SEARCH + '&page=2').page, 2);
  assert.equal(C.walkTag(w, LBC + '/recherche?category=9'), null);
  assert.equal(C.walkTag(null, SEARCH), null);
  const big = C.walkPage(w, { url: SEARCH + '&page=2', capture_id: 'c', ads: Array.from({ length: 500 }, (_, i) => 'id' + (i % 300)) });
  assert.equal(big.pages[1].ads.length, 200);                                                           // capped, without repeats
});

// ---- ad pages that are gone (invented pages: no expired page of the real sites was available) -------------------------
const AD = LBC + '/ad/locations/2912345678', SLAD = SL + '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG';
const LIVE = { title: 'Appartement 3 pièces 62 m² Poissy', text: 'Appartement 3 pièces\n1 250 €\n' + 'Bel appartement traversant. '.repeat(80), cards: 4, frames: [], status: 200, url: AD };

test('gone: 404 / 410 on an ad address, or the "no longer online" wording in the title or at the start of the page', () => {
  assert.deepEqual(C.goneDetail({ title: 'Page introuvable', text: 'Oups', status: 404, url: AD }), { state: 'gone', evidence: 'http-404', status: 404, phrase: null });
  assert.deepEqual(C.goneDetail({ title: '', text: '', status: 410, url: SLAD }), { state: 'gone', evidence: 'http-410', status: 410, phrase: null });
  const t = C.goneDetail({ title: 'Annonce expirée - leboncoin', text: 'Rechercher', status: 200, url: AD });
  assert.deepEqual([t.state, t.evidence, t.phrase], ['gone', 'title', 'annonce expirée']);
  const s = C.goneDetail({ title: 'leboncoin', text: 'Menu\nCette annonce n’est plus   disponible.\nVoici des annonces similaires\n' + 'Appartement 1 200 €\n'.repeat(60), cards: 12, status: 200, url: AD });
  assert.deepEqual([s.state, s.evidence, s.phrase], ['gone', 'text-start', "cette annonce n'est plus disponible"]);
  for (const text of ['Cette annonce est désactivée', 'Cette annonce a été supprimée', "L'annonce que vous recherchez n'est plus en ligne", 'Ce bien n\'est plus disponible', 'ANNONCE DÉSACTIVÉE'])
    assert.equal((C.goneDetail({ title: 'x', text, status: 200, url: SLAD }) || {}).state, 'gone', text);
  // the start of the MAIN content decides when the page has one (the banner and menus are not counted)
  const menus = 'Déposer une annonce Rechercher Mes recherches Favoris Messages '.repeat(10);
  assert.equal(C.goneDetail({ title: 'x', text: menus + 'Cette annonce est désactivée', main: 'Cette annonce est désactivée', status: 200, url: AD }).state, 'gone');
});

test('gone: unsure is "unknown", an ordinary or a block page is nothing', () => {
  assert.equal(C.goneDetail(LIVE), null);
  // the wording far down a live page (a similar ad's label, a sentence of the description): reported as unknown only
  const deep = C.goneDetail(Object.assign({}, LIVE, { text: LIVE.text + '\nAnnonce expirée' }));
  assert.deepEqual([deep.state, deep.evidence], ['unknown', 'text']);
  assert.equal(C.goneDetail(Object.assign({}, LIVE, { text: LIVE.text, main: LIVE.text + ' cette annonce est désactivée' })).state, 'unknown');
  // not an ad address: nothing can be said about any ad
  assert.equal(C.goneDetail({ title: 'Annonce expirée', text: '', status: 404, url: LBC + '/recherche?category=10' }), null);
  assert.equal(C.goneDetail({ title: 'Annonce expirée', text: '', status: 200, url: LBC + '/' }), null);
  // a challenge is never read as a removed ad, whatever its status or wording; nor another error status
  const wall = { title: 'leboncoin.fr', text: 'Cette annonce est désactivée', textLength: 28, cards: 0, frames: [frame(DATADOME, 1100, 800, true, 1)], status: 404, url: AD };
  assert.equal(C.stopDetail(wall).reason, 'challenge'); assert.equal(C.goneDetail(wall), null);
  assert.equal(C.goneDetail({ title: 'Accès refusé', text: 'annonce expirée', status: 410, url: AD }), null);
  assert.equal(C.goneDetail({ title: 'x', text: 'Êtes-vous un robot ? annonce expirée', status: 200, url: AD }), null);
  assert.equal(C.goneDetail({ title: 'x', text: 'annonce expirée', status: 403, url: AD }), null);
  assert.equal(C.goneDetail({ title: 'Erreur', text: 'annonce expirée', status: 500, url: AD }), null);
  assert.equal(C.goneDetail({ title: 'Annonce expirée', text: '', status: 200, url: LBC + '/compte/ad/locations/2912345678' }), null);
});

test('gone: the event holds the id, the path and the evidence, nothing else of the page', () => {
  const info = { title: 'T'.repeat(300), text: LIVE.text + ' SECRET_BEFORE annonce expirée SECRET_AFTER ' + 'z'.repeat(500), status: 200, url: AD + '?utm=SECRET#x' };
  const d = C.goneDetail(info), e = C.goneEvent(info.url, C.goneEvidence(info, d), Date.UTC(2026, 10, 12));
  assert.deepEqual(Object.keys(e).sort(), ['at', 'context', 'evidence', 'external_id', 'path', 'phrase', 'site', 'state', 'status', 'title']);
  assert.deepEqual([e.site, e.external_id, e.path, e.state, e.evidence, e.status, e.phrase, e.at],
    ['leboncoin', '2912345678', '/ad/locations/2912345678', 'unknown', 'text', 200, 'annonce expirée', '2026-11-12T00:00:00.000Z']);
  assert.ok(e.title.length === 120 && e.context.length <= 200 && e.context.includes('annonce expirée') && JSON.stringify(e).length < 1000);
  const g = C.goneEvent(SLAD, { state: 'gone', evidence: 'http-410', status: 410, title: 'x', context: 'PAGE TEXT', extra: 'PAGE' }, 0);
  assert.deepEqual(g, { site: 'seloger', external_id: '26FLKK77RQYG', path: '/annonce/location/ile-de-france/essonne-91/massy-91300/26FLKK77RQYG', state: 'gone', evidence: 'http-410',
    status: 410, phrase: null, title: 'x', at: '1970-01-01T00:00:00.000Z' });
  assert.equal(C.goneEvent(AD, { state: 'whatever', evidence: 'Redirect <b>', to: '/recherche?x=SECRET' }, 0).state, 'unknown');
  assert.equal(C.goneEvent(AD, { state: 'unknown', evidence: 'redirect', to: '/recherche?x=SECRET' }, 0).to, '/recherche');
  assert.equal(C.goneEvent(LBC + '/recherche', { state: 'gone' }, 0), null);
  assert.equal(C.goneEvent('https://example.org/ad/locations/2912345678', { state: 'gone' }, 0), null);
});

// ---- the wait between two pages varies around the interval ---------------------------------------------------------
test('autopilot wait: drawn uniformly around the interval, within the variation; 0 % and interval 0 are fixed', () => {
  assert.equal(C.apSiteSettings({}).variationPct, 25);
  assert.deepEqual([C.apSiteSettings({ variationPct: '0' }).variationPct, C.apSiteSettings({ variationPct: 250 }).variationPct, C.apSiteSettings({ variationPct: -3 }).variationPct,
    C.apSiteSettings({ variationPct: 'x' }).variationPct], [0, 90, 0, 25]);
  const s = { intervalS: 30 };                                                   // default variation: 25 %
  assert.equal(C.apWaitMs(s, () => 0), 22500); assert.equal(C.apWaitMs(s, () => 0.5), 30000); assert.equal(C.apWaitMs(s, () => 0.999999), 37500);
  assert.equal(C.apWaitMs(s, () => 7), 37500); assert.equal(C.apWaitMs(s, () => NaN), 22500);       // a broken source stays in bounds
  assert.equal(C.apWaitMs({ intervalS: 30, variationPct: 0 }, () => 0.9), 30000);                    // fixed delay
  assert.equal(C.apWaitMs({ intervalS: 0, variationPct: 90 }, () => 0.9), 0);                        // 0 stays 0
  assert.equal(C.apWaitMs({ intervalS: 10, variationPct: 90 }, () => 0), 1000); assert.equal(C.apWaitMs({ intervalS: 10, variationPct: 90 }, () => 1), 19000);
  let seed = 12345, sum = 0, lo = Infinity, hi = -Infinity, low = 0;
  const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;                 // deterministic source
  const N = 20000;
  for (let i = 0; i < N; i++) { const w = C.apWaitMs(s, rnd); sum += w; lo = Math.min(lo, w); hi = Math.max(hi, w); if (w < 30000) low++; }
  assert.ok(lo >= 22500 && hi <= 37500 && lo < 23000 && hi > 37000, lo + ' ' + hi);
  assert.ok(Math.abs(sum / N - 30000) < 300, String(sum / N));                    // centred on the interval
  assert.ok(Math.abs(low / N - 0.5) < 0.03, String(low / N));                     // as often under as over
  const w = C.apWaitMs(s);                                                        // Math.random by default
  assert.ok(w >= 22500 && w <= 37500);
});

// ---- walks: always from page 1, resumable after a verification of the site ---------------------------------------
test('walk: held by a challenge, resumed within the hour under the same id, complete when every page 1..N was captured', () => {
  const t0 = Date.UTC(2026, 10, 12, 17, 31), min = 60000, page = n => SEARCH + (n > 1 ? '&page=' + n : '');
  let w = C.walkNew({ id: 'wabc123-1', url: page(1), now: t0 });
  assert.equal(w.first, 1);
  for (let n = 1; n <= 5; n++) w = C.walkPage(w, { url: page(n), capture_id: 'c' + n, ads: ['a' + n, 'b' + n] });
  const held = C.walkHold(w, t0 + 5 * min, 'challenge');
  assert.deepEqual(held.held, { at: t0 + 5 * min, page: 6, reason: 'challenge' });
  // the summary sent while it is held: incomplete, and says where it stopped
  const interim = C.walkSummary(held, 'challenge', t0 + 5 * min);
  assert.equal(interim.complete, false);
  assert.equal(interim.why, 'stopped:challenge');
  assert.equal(interim.n_pages, 5);
  // only the refused page of the same search, and only within the hour
  assert.equal(C.walkCanResume(held, page(6), t0 + 30 * min), true);
  assert.equal(C.walkCanResume(held, page(6), t0 + 5 * min + C.WALK.resumeMs), true);
  assert.equal(C.walkCanResume(held, page(6), t0 + 5 * min + C.WALK.resumeMs + 1), false, 'too late');
  assert.equal(C.walkCanResume(held, page(7), t0 + 30 * min), false, 'not the refused page');
  assert.equal(C.walkCanResume(held, page(1), t0 + 30 * min), false);
  assert.equal(C.walkCanResume(held, LBC + '/recherche?category=9&page=6', t0 + 30 * min), false, 'another search');
  assert.equal(C.walkCanResume(w, page(6), t0 + 30 * min), false, 'not held');
  assert.equal(C.walkCanResume(null, page(6), t0), false);
  // resumed: same id, the pause is recorded, the tag of the next capture is page 6
  let r = C.walkResume(held, t0 + 20 * min);
  assert.equal(r.id, w.id);
  assert.equal(r.held, null);
  assert.deepEqual(r.resumes, [{ page: 6, stopped_at: new Date(t0 + 5 * min).toISOString(), resumed_at: new Date(t0 + 20 * min).toISOString(), reason: 'challenge' }]);
  assert.equal(C.walkTag(r, page(6)).page, 6);
  for (let n = 6; n <= 8; n++) r = C.walkPage(r, { url: page(n), capture_id: 'c' + n, ads: ['a' + n] });
  const sum = C.walkSummary(r, 'end', t0 + 25 * min);
  assert.equal(sum.complete, true);
  assert.equal(sum.why, null);
  assert.equal(sum.n_pages, 8);
  assert.equal(sum.n_ads, 13);
  assert.equal(sum.resumes.length, 1);
  assert.deepEqual(sum.pages.map(p => p.page), [1, 2, 3, 4, 5, 6, 7, 8]);
});

test('walk: its state in plain French — in progress, held, complete, or why it is not', () => {
  const now = Date.UTC(2026, 10, 12, 18, 0), time = ms => new Date(ms).toISOString().slice(11, 16);
  const line = o => C.walkLine(Object.assign({ now, time }, o));
  assert.equal(line({}), '');
  assert.equal(line({ walk: { first: 1, pages: 5, ads: 187, held: null, resumes: 0 } }), 'Parcours en cours — page 6, 5 pages, 187 annonces jusqu\'ici.');
  assert.match(line({ walk: { first: 1, pages: 7, ads: 250, held: null, resumes: 1 } }), /repris après une vérification du site/);
  assert.match(line({ walk: { first: 3, pages: 1, ads: 30, held: null, resumes: 0 } }), /démarré à la page 3 : il ne pourra pas être complet/);
  const held = line({ walk: { first: 1, pages: 5, ads: 187, held: { at: now - 10 * 60000, page: 6, reason: 'challenge' }, resumes: 0 } });
  assert.match(held, /^Parcours interrompu par une vérification du site à la page 6 — 5 pages, 187 annonces jusque-là\. Reprise possible à cette page jusqu'à 18:50/);
  assert.match(line({ walk: { first: 1, pages: 5, ads: 187, held: { at: now - 61 * 60000, page: 6, reason: 'challenge' }, resumes: 0 } }), /Trop tard pour le reprendre : la recherche repartira de la page 1\.$/);
  const last = (o) => line({ lastWalk: Object.assign({ at: now - 3600000, first: 1, n_pages: 14, n_ads: 487 }, o) });
  assert.equal(last({ complete: true, why: null }), 'Dernier parcours (17:00) : parcours complet — 14 pages, 487 annonces.');
  assert.equal(last({ complete: false, why: 'stopped:challenge', n_pages: 5, n_ads: 187 }), 'Dernier parcours (17:00) : incomplet — interrompu par une vérification du site à la page 6 (5 pages, 187 annonces).');
  assert.match(last({ complete: false, why: 'not-from-page-1', first: 2, n_pages: 26, n_ads: 861 }), /incomplet — démarré à la page 2 \(26 pages, 861 annonces\)/);
  assert.match(last({ complete: false, why: 'stopped:run-cap', n_pages: 80 }), /plafond de pages par session atteint à la page 81/);
  assert.match(last({ complete: false, why: 'stopped:day-cap' }), /plafond de pages par jour atteint/);
  assert.match(last({ complete: false, why: 'stopped:user' }), /arrêté par vous avant la page 15/);
  assert.match(last({ complete: false, why: 'stopped:tab-closed' }), /onglet de l'autopilote fermé/);
  assert.match(last({ complete: false, why: 'page-not-captured' }), /une page n'a pas été capturée/);
  assert.match(last({ complete: false, why: 'stopped:whatever-new' }), /interrompu \(whatever-new\)/);
  // the server's own verdict wins over the extension's claim
  assert.match(last({ complete: true, why: null, server: { complete: false, why: 'serveur : une page sans capture reçue par ce serveur' } }),
    /incomplet — non retenu par Affût : une page sans capture reçue par ce serveur/);
  assert.match(last({ complete: true, why: null, server: { complete: true, why: null } }), /parcours complet — 14 pages, 487 annonces/);
  // ... and only then: for a walk the extension itself reports as cut, its own reason is the one shown
  assert.match(last({ complete: false, why: 'stopped:run-cap', n_pages: 2, n_ads: 4, server: { complete: false, why: 'stopped:run-cap' } }),
    /incomplet — plafond de pages par session atteint à la page 3 \(à relever dans les réglages\) \(2 pages, 4 annonces\)/);
  assert.equal(C.walkWhy({ why: 'stopped:challenge', first: 1, n_pages: 5 }), 'interrompu par une vérification du site à la page 6');
});

test('gone: the event carries a small capture of the page — title, first 2 000 characters of its text, status', () => {
  const url = SL + '/annonce/location/ile-de-france/essonne-91/orsay-91400/269CH4ZZF3B7';
  const text = 'Oups !\n\nCette page    n\'existe plus.\nRetour à l\'accueil\n' + 'x'.repeat(5000);
  const info = { url, status: 410, title: '269CH4ZZF3B7', text: text.slice(0, 3000), textLength: text.length, cards: 0, frames: [] };
  const d = C.goneDetail(info);
  assert.deepEqual([d.state, d.evidence], ['gone', 'http-410']);
  const e = C.goneEvent(url, C.goneEvidence(info, d), Date.UTC(2026, 10, 12));
  assert.equal(e.state, 'gone');
  assert.deepEqual(Object.keys(e.page).sort(), ['status', 'text', 'text_length', 'title']);
  assert.equal(e.page.status, 410);
  assert.equal(e.page.title, '269CH4ZZF3B7');
  assert.equal(e.page.text.length, 2000);
  assert.ok(e.page.text.startsWith('Oups !\n\nCette page n\'existe plus.\nRetour à l\'accueil\nxxx'), 'line breaks kept, spaces collapsed');
  assert.equal(e.page.text_length, text.length);
  assert.ok(C.utf8Length(JSON.stringify(e)) < 8192);
  // a page recognised by its wording carries it too; nothing beyond the listed fields can pass
  const info2 = { url, status: 200, title: 'Annonce expirée', text: 'Cette annonce n\'est plus disponible.', cards: 0, frames: [] };
  const e2 = C.goneEvent(url, C.goneEvidence(info2, C.goneDetail(info2)), 0);
  assert.equal(e2.evidence, 'title');
  assert.equal(e2.page.text, 'Cette annonce n\'est plus disponible.');
  const e3 = C.goneEvent(url, { state: 'gone', evidence: 'http-404', status: 404, page: { title: 't', text: 'body', status: 404, html: '<b>', cookies: 'SECRET' } }, 0);
  assert.deepEqual(e3.page, { title: 't', status: 404, text: 'body', text_length: 0 });
  assert.equal('page' in C.goneEvent(url, { state: 'gone', evidence: 'http-404', status: 404 }, 0), false);
});


// ---- 0.5.3: every stop is told, the popup says why nothing runs, one selection for the popup and the autopilot ----------
const AD53 = n => LBC + '/ad/locations/29000000' + String(n).padStart(2, '0');
const SLAD53 = id => SL + '/annonces/locations/appartement/poissy-78/centre/' + id + '.htm';
const NOW53 = new Date(2026, 10, 19, 12, 0, 0).getTime();

test('0.5.3 stop event: one small payload for each reason — counters, caps, queue, walk; nothing of a page', () => {
  const state = { run: 80, done: 79, queue: [{ url: AD53(1), kind: 'ad' }, { url: AD53(2), kind: 'ad' }], todoLoaded: true, walkEnd: 'end',
    current: { url: AD53(3), kind: 'ad', at: NOW53 }, walk: null, visited: [AD53(9)], seenAds: ['1', '2'] };
  const reasons = ['user', 'tab-closed', 'done', 'run-cap', 'day-cap', 'challenge', 'http-error', 'login', 'same-url-twice', 'three-failures', 'config', 'blocked', 'no-tab',
    'no-search', 'no-permission', 'scroll-cap', 'more-button', 'todo-failed'];
  for (const reason of reasons) {
    const e = C.apStopEvent({ site: 'seloger', reason, now: NOW53, version: '0.5.3', state, today: 212, settings: { runCap: 80, dayCap: 300, intervalS: 30 } });
    assert.deepEqual(e, { site: 'seloger', kind: 'autopilot-stop', at: new Date(NOW53).toISOString(), day: '2026-11-19', extension_version: '0.5.3', today: 212, run_cap: 80, day_cap: 300,
      interval_s: 30, criteria: 'in', queue_left: 2, todo_loaded: true, reason, known: true, pages_run: 80, pages_done: 79,
      walk: { in_progress: false, page: null, pages: 0, outcome: 'end' }, page_kind: 'ad' }, reason);
    assert.ok(C.AP_STOPS[reason], reason);
    assert.ok(!JSON.stringify(e).includes('leboncoin.fr') && JSON.stringify(e).length < 600, 'no address, small');
  }
  // a walk in progress: at which page; the evidence of a challenge only for the three page stops; when it resumes
  const walking = Object.assign({}, state, { todoLoaded: false, walkEnd: null, current: { url: LBC + '/recherche?category=10&page=5', kind: 'search' },
    walk: { first: 1, pages: [1, 2, 3, 4].map(n => ({ page: n, ads: [] })) } });
  const c = C.apStopEvent({ site: 'leboncoin', reason: 'challenge', now: NOW53, version: '0.5.3', state: walking, today: 4, settings: {}, diag: { rule: 'frame-wall', path: '/recherche' },
    block: { at: NOW53, until: NOW53 + 6 * 3600 * 1000 } });
  assert.deepEqual(c.walk, { in_progress: true, page: 5, pages: 4, outcome: null });
  assert.equal(c.page_kind, 'search');
  assert.deepEqual(c.diag, { rule: 'frame-wall', path: '/recherche' });
  assert.equal(c.resume_at, new Date(NOW53 + 6 * 3600 * 1000).toISOString());
  assert.equal(C.apStopEvent({ site: 'leboncoin', reason: 'challenge', now: NOW53, state: walking, block: { at: NOW53, until: 0 } }).resume_at, null);
  assert.equal('diag' in C.apStopEvent({ site: 'leboncoin', reason: 'run-cap', now: NOW53, state: walking, diag: { rule: 'x', text: 'PAGE WORDS' } }), false);
  // a start that was refused is told as such; an unknown reason is kept as a short word
  const r = C.apStopEvent({ site: 'seloger', reason: 'blocked', now: NOW53, version: '0.5.3', state: {}, today: 300, settings: {}, refused: true });
  assert.deepEqual([r.refused_start, r.pages_run, r.queue_left, r.walk.in_progress], [true, 0, 0, false]);
  const odd = C.apStopEvent({ site: 'seloger', reason: 'weird <b>reason</b> with spaces and a very long tail of words', now: NOW53, state: {} });
  assert.deepEqual([odd.known, /^[A-Za-z0-9:_-]{1,40}$/.test(odd.reason)], [false, true]);
  assert.equal(C.apStopEvent({ site: 'seloger', reason: 'done', now: NOW53, state: {}, settings: { outOfCriteria: true } }).criteria, 'all');
});

test('0.5.3 start event: start, resumption by itself, continuation after a run cap', () => {
  const state = { queue: [{ url: LBC + '/recherche?category=10', kind: 'search' }], walking: true, walk: null };
  const e = C.apStartEvent({ site: 'leboncoin', now: NOW53, version: '0.5.3', state, today: 12, settings: {}, mode: 'start' });
  assert.deepEqual(e, { site: 'leboncoin', kind: 'autopilot-start', at: new Date(NOW53).toISOString(), day: '2026-11-19', extension_version: '0.5.3', today: 12, run_cap: 80, day_cap: 300,
    interval_s: 30, criteria: 'in', queue_left: 1, todo_loaded: false, walk: { planned: true, resumed: false }, first_kind: 'search', continued: false });
  const resumed = Object.assign({}, state, { walk: { first: 1, pages: [{ page: 1 }] } });
  assert.deepEqual([C.apStartEvent({ site: 'leboncoin', now: NOW53, state: resumed, mode: 'resume' }).kind, C.apStartEvent({ site: 'leboncoin', now: NOW53, state: resumed, mode: 'resume' }).walk.resumed],
    ['autopilot-resume', true]);
  const cont = C.apStartEvent({ site: 'seloger', now: NOW53, state: { queue: [{ url: SLAD53('245000001'), kind: 'ad' }], todoLoaded: true }, mode: 'continue' });
  assert.deepEqual([cont.kind, cont.continued, cont.first_kind, cont.todo_loaded], ['autopilot-start', true, 'ad', true]);
});

test('0.5.3 popup: why a site\'s autopilot is or is not running, in one line', () => {
  const t = ms => new Date(ms).toTimeString().slice(0, 5), set = { runCap: 80, dayCap: 300, intervalS: 30 };
  const why = s => C.apWhy(Object.assign({ on: false, armed: false, done: 0, run: 0, queued: 0, today: 0, settings: set, last: null, block: null }, s), NOW53, t);
  // running: opened, left, and how long at the pace observed
  const run = why({ on: true, done: 12, run: 12, queued: 60, today: 40, todoLoaded: true, startedAt: NOW53 - 12 * 35000 });
  assert.equal(run.text, 'en cours : 12 ouvertes, 60 restantes, ~35 min au rythme actuel');
  assert.deepEqual([run.tone, run.canContinue], ['on', false]);
  assert.equal(why({ on: true, done: 12, run: 12, queued: 262, today: 12, todoLoaded: true, startedAt: NOW53 - 12 * 30000 }).text,
    'en cours : 12 ouvertes, 262 restantes ; pause au plafond de session dans 68 pages (~34 min)');
  assert.equal(why({ on: true, done: 12, run: 12, queued: 262, today: 12, todoLoaded: true, startedAt: NOW53 - 12 * 30000, settings: { runCap: 0, dayCap: 0, intervalS: 30 } }).text,
    'en cours : 12 ouvertes, 262 restantes, ~2 h 11 au rythme actuel');
  assert.equal(why({ on: true, done: 1, run: 2, queued: 1, walking: true, todoLoaded: false, walk: { first: 1, pages: 1 }, todoCount: 88 }).text,
    'en cours : parcours de la recherche (page 2), 1 ouverte ; ensuite 88 annonces à ouvrir');
  // stopped by a cap
  const cap = why({ queued: 262, today: 92, last: { reason: 'run-cap', at: NOW53 - 60000, done: 80, left: 262, runCap: 80, dayCap: 300 } });
  assert.equal(cap.text, 'arrêté à 11:59 : plafond de 80 pages par session atteint — 262 restantes (« Continuer » en ouvre 80 de plus)');
  assert.deepEqual([cap.canContinue, cap.more, cap.tone], [true, 80, 'err']);
  assert.equal(why({ queued: 0, today: 92, last: { reason: 'run-cap', at: NOW53 - 60000, left: 0, runCap: 80 } }).canContinue, false, 'nothing left');
  assert.equal(why({ queued: 0, today: 92, last: { reason: 'run-cap', at: NOW53 - 60000, left: 262, runCap: 80 } }).canContinue, false, 'the queue is gone (new browser session): « Activer »');
  const day = why({ queued: 20, today: 300, last: { reason: 'run-cap', at: NOW53 - 60000, left: 20, runCap: 80, dayCap: 300 } });
  assert.equal(day.text, 'arrêté : plafond de 300 pages par jour atteint (le compteur repart de zéro à minuit : reprise demain, par « Activer »)');
  assert.equal(day.canContinue, false, 'never beyond the day cap');
  assert.equal(why({ today: 300, last: { reason: 'day-cap', at: NOW53 - 60000, dayCap: 300 } }).text, day.text);
  assert.match(why({ today: 3, last: { reason: 'day-cap', at: NOW53 - 86400000, dayCap: 300 } }).text, /^arrêté \(12:00\) : plafond de 300 pages par jour atteint — le compteur est reparti de zéro, « Activer » pour reprendre$/);
  // a verification of the site: when it resumes, or that it will not by itself
  const block = { at: new Date(2026, 10, 18, 23, 46).getTime(), until: new Date(2026, 10, 19, 5, 46).getTime() };
  assert.equal(why({ armed: true, block, last: { reason: 'challenge', at: block.at } }).text, 'arrêté : vérification du site à 23:46 — reprise automatique à 05:46 ou « Débloquer »');
  assert.equal(why({ armed: false, block }).text, 'arrêté : vérification du site à 23:46 — réactivation possible à 05:46, ou « Débloquer »');
  assert.equal(why({ block: { at: block.at, until: 0 } }).text, 'arrêté : vérification du site à 23:46 — déblocage manuel requis (« Débloquer »)');
  assert.equal(why({ queued: 5, block, last: { reason: 'run-cap', at: NOW53, left: 5 } }).canContinue, false);
  // the other ends
  assert.equal(why({ last: { reason: 'done', at: NOW53 - 60000, done: 37 } }).text, 'terminé à 11:59 : plus rien à ouvrir (37 pages cette session)');
  assert.equal(why({ last: { reason: 'done', at: NOW53 - 60000, done: 37 } }).tone, 'muted');
  assert.equal(why({ last: { reason: 'user', at: NOW53 - 60000, done: 1 } }).text, 'arrêté par vous à 11:59 (1 page cette session)');
  assert.equal(why({ last: { reason: 'tab-closed', at: NOW53 - 60000 } }).text, 'arrêté à 11:59 : onglet de l\'autopilote fermé');
  assert.equal(why({ last: { reason: 'todo-failed', at: NOW53 - 60000 } }).text, 'arrêté à 11:59 : liste des annonces à ouvrir indisponible (serveur Affût injoignable ou trop lent) : rien n\'a pu être ouvert');
  assert.match(why({}).text, /^à l'arrêt : pas activé depuis l'ouverture du navigateur/);
  for (const k of Object.keys(C.AP_STOPS)) assert.match(why({ last: { reason: k, at: NOW53 } }).text, /^(arrêté|terminé)/, k);
  assert.deepEqual([C.apEta(59000), C.apEta(35 * 60000), C.apEta(130 * 60000), C.apEta(60 * 60000)], ['~1 min', '~35 min', '~2 h 10', '~1 h 00']);
});

// what a server answers: re-checks, to complete, missing from the last walk, out of criteria, photos — and what nothing can open
const SERVER_ITEMS53 = [
  { key: 'leboncoin:2900000001', url: AD53(1), priority: 0, recheck: true, reason: 'à vérifier : retirée sur bienici (18/11)', title: 'A', city: 'Poissy', price: 1250, captured_at: null },
  { key: 'seloger:245000002', url: SLAD53('245000002'), priority: 0, recheck: true, verify: true, reason: 'à vérifier : absente sur jinka (18/11)', captured_at: null },
  { key: 'leboncoin:2900000003', url: AD53(3), priority: 1, reason: 'dans les critères, sans description', captured_at: null },
  { key: 'seloger:245000004', url: SLAD53('245000004'), priority: 2, verify: true, reason: 'à vérifier : absente du dernier parcours', captured_at: null },
  { key: 'seloger:245000005', url: SLAD53('245000005'), priority: 2, reason: 'dans les critères, doublon d\'une annonce bienici', captured_at: null },
  { key: 'leboncoin:2900000006', url: AD53(6), priority: 3, reason: 'hors critères : loyer', captured_at: null },
  { key: 'seloger:245000007', url: SLAD53('245000007'), priority: 3, reason: 'hors critères : surface', captured_at: null },
  { key: 'seloger:245000008', url: SLAD53('245000008'), priority: 4, photos: true, reason: 'photos à récupérer', captured_at: null },
  { key: 'seloger:26AAAAAAAAA9', url: 'https://click.by.seloger.com/?qs=0123456789abcdef', priority: 1, reason: 'dans les critères', captured_at: null },
  { key: 'leboncoin:2900000010', url: AD53(10), priority: 1, reason: 'dans les critères', captured_at: '2026-11-19T10:00:00Z' },
];
const GRANTED53 = new Set(['www.leboncoin.fr', 'www.seloger.com']);

test('0.5.3 one selection: the popup count is the sum of the autopilots\' queues, for the same inputs', () => {
  const gone = { [C.dedupKey(AD53(3))]: NOW53 - 3600 * 1000, [C.dedupKey(AD53(1))]: NOW53 - 3600 * 1000 };
  for (const open of [{}, { leboncoin: true }, { leboncoin: true, seloger: true }]) {
    for (const g of [{}, gone]) {
      const view = C.todoView(SERVER_ITEMS53, { granted: GRANTED53, gone: g, now: NOW53, open });
      const queues = ['leboncoin', 'seloger'].map(site => C.apTodoQueue(SERVER_ITEMS53, [], site, { outOfCriteria: open[site] === true, gone: g, now: NOW53, granted: GRANTED53 }));
      assert.equal(view.count, queues[0].length + queues[1].length, JSON.stringify([open, Object.keys(g).length]));
      assert.deepEqual(view.items.map(it => it.url).sort(), [].concat(...queues).map(q => q.url).sort());
      assert.deepEqual(view.bySite, Object.fromEntries(['leboncoin', 'seloger'].map((s, i) => [s, queues[i].length]).filter(e => e[1])));
    }
  }
  // by default: no out-of-criteria ad, no address nothing can open, no captured one
  const q = C.apTodoQueue(SERVER_ITEMS53, [], 'seloger', { outOfCriteria: false, now: NOW53 });
  assert.deepEqual(q.map(x => x.url), ['245000002', '245000004', '245000005', '245000008'].map(SLAD53));
  assert.deepEqual(C.apTodoQueue(SERVER_ITEMS53, [], 'seloger', { outOfCriteria: true, now: NOW53 }).map(x => x.url), ['245000002', '245000004', '245000005', '245000007', '245000008'].map(SLAD53));
  assert.deepEqual(C.apTodoQueue(SERVER_ITEMS53, [], 'leboncoin', { outOfCriteria: false }).map(x => x.url), [AD53(1), AD53(3)]);
  assert.equal(C.apTodoQueue(SERVER_ITEMS53, [C.dedupKey(AD53(1))], 'leboncoin', { outOfCriteria: false }).length, 1, 'loaded in this run: not twice');
  assert.equal(C.apTodoQueue(SERVER_ITEMS53).length, 8, 'older callers: every openable ad of every site');
});

test('0.5.3 a publication to re-check is queued again although its page was opened, captured or found gone before', () => {
  const H = 3600 * 1000, gone = { [C.dedupKey(AD53(1))]: NOW53 - 13 * H, [C.dedupKey(AD53(3))]: NOW53 - 13 * H, [C.dedupKey(SLAD53('245000004'))]: NOW53 - 8 * 24 * H };
  const sel = C.todoSelect(SERVER_ITEMS53, { site: 'leboncoin', gone, now: NOW53, open: {} });
  assert.deepEqual(sel.open.map(it => it.url), [AD53(1)], 're-check: opened although the autopilot saw that page gone 13 hours ago');
  assert.deepEqual(sel.skipped.gone.map(it => it.url), [AD53(3)], 'an ordinary ad found gone: not before a week');
  // ... but not twice within the server\'s own 12 hours (it would not store the same verdict again)
  const fresh = C.todoSelect(SERVER_ITEMS53, { site: 'leboncoin', gone: { [C.dedupKey(AD53(1))]: NOW53 - H }, now: NOW53, open: {} });
  assert.deepEqual([fresh.open.map(it => it.url), fresh.skipped.gone.map(it => it.url)], [[AD53(3)], [AD53(1)]]);
  // never opened, never captured before: no memory at all
  assert.deepEqual(C.todoSelect(SERVER_ITEMS53, { site: 'leboncoin', now: NOW53, open: {} }).open.map(it => it.url), [AD53(1), AD53(3)]);
  assert.deepEqual(sel.skipped.waiting.map(it => it.url), [AD53(10)]);
  assert.deepEqual(sel.skipped.out.map(it => it.url), [AD53(6)]);
  const sl = C.todoSelect(SERVER_ITEMS53, { site: 'seloger', gone, now: NOW53, open: {} });
  assert.ok(sl.open.some(it => it.url === SLAD53('245000004')), 'the memory lasts a week, not more');
  assert.deepEqual(sl.skipped.unopenable.map(it => it.key), ['seloger:26AAAAAAAAA9'], 'the link of an e-mail is never opened');
  assert.deepEqual(C.todoSelect(SERVER_ITEMS53, { granted: new Set(['www.seloger.com']), open: {} }).skipped['not-granted'].map(it => it.url), [AD53(1), AD53(3), AD53(6)]);
});

test('0.5.3 popup list: the server\'s reason under small headings; what is not opened is told apart, with its reason', () => {
  const view = C.todoView(SERVER_ITEMS53, { granted: GRANTED53, now: NOW53, open: {}, counts: { seloger: { 0: 1, 3: 104 }, leboncoin: { 3: 1 } } });
  assert.deepEqual(view.groups.map(g => [g.key, g.title, g.items.length]), [
    ['recheck', 'À revérifier (retirée ailleurs)', 2], ['complete', 'À compléter', 2], ['missing', 'Absentes du dernier parcours', 1], ['photos', 'Photos à récupérer', 1],
    ['unopenable', 'Non ouvrables : adresse d\'annonce non reconnue', 1]]);
  assert.deepEqual([view.count, view.photos, view.hidden, view.waiting], [6, 1, 105, 1]);
  assert.equal(C.todoView(SERVER_ITEMS53, { granted: GRANTED53, now: NOW53, open: {} }).hidden, 2, 'an older server: counted here');
  const all = C.todoView(SERVER_ITEMS53, { granted: GRANTED53, now: NOW53, open: { seloger: true }, counts: { seloger: { 3: 104 }, leboncoin: { 3: 1 } } });
  assert.deepEqual([all.groups.find(g => g.key === 'out').title, all.groups.find(g => g.key === 'out').items.length, all.hidden], ['Hors critères', 1, 1]);
  // the reason is the server's; the old fixed words only when it gave none
  assert.equal(C.todoReason(SERVER_ITEMS53[0]), 'à vérifier : retirée sur bienici (18/11)');
  assert.equal(C.todoReason({ verify: true }), 'à vérifier : absente du dernier parcours');
  assert.equal(C.todoReason({ photos: true }), 'photos à récupérer');
  assert.equal(C.todoReason({ reason: '  a\n b ' }), 'a b');
  assert.equal(C.todoReason({}), '');
  assert.deepEqual(['recheck', 'complete', 'missing', 'complete', 'out', 'photos'], [{ priority: 0 }, { priority: 1 }, { priority: 2, verify: true }, { priority: 2 }, { priority: 3 }, { priority: 4, photos: true }].map(C.todoGroup));
  // a site that waits after a verification, and the ads found gone: under their own heading, out of the count
  const gone = { [C.dedupKey(AD53(3))]: NOW53 - 3600 * 1000 };
  const held = C.todoView(SERVER_ITEMS53, { granted: GRANTED53, now: NOW53, gone, open: {}, blocked: { seloger: { until: new Date(2026, 10, 19, 17, 46).getTime(), label: 'SeLoger' } },
    time: ms => new Date(ms).toTimeString().slice(0, 5) });
  assert.deepEqual(held.groups.map(g => [g.key, g.items.length]), [['recheck', 1], ['blocked:seloger', 4], ['gone', 1], ['unopenable', 1]]);
  assert.equal(held.groups[1].title, 'En attente : SeLoger bloqué jusqu\'à 17:46');
  assert.equal(held.groups[2].retry, true);
  assert.deepEqual([held.count, held.bySite], [1, { leboncoin: 1 }]);
});

test('0.5.3 give-up event: what the extension will not open is told to the server, with the reason — ids only', () => {
  const gone = { [C.dedupKey(AD53(3))]: NOW53 - 3600 * 1000 };
  const sel = C.todoSelect(SERVER_ITEMS53, { gone, now: NOW53, open: {} });
  const e = C.todoSkipEvent('seloger', C.todoSelect(SERVER_ITEMS53, { site: 'seloger', gone, now: NOW53, open: {} }).skipped, NOW53, '0.5.3');
  assert.deepEqual(e, { site: 'seloger', kind: 'todo-skip', at: new Date(NOW53).toISOString(), extension_version: '0.5.3', reasons: { unopenable: { n: 1, keys: ['seloger:26AAAAAAAAA9'] } } });
  assert.deepEqual(C.todoSkipEvent('leboncoin', C.todoSelect(SERVER_ITEMS53, { site: 'leboncoin', gone, now: NOW53, open: {} }).skipped, NOW53, '0.5.3').reasons, { gone: { n: 1, keys: ['leboncoin:2900000003'] } });
  assert.equal(C.todoSkipEvent('pap', C.todoSelect(SERVER_ITEMS53, { site: 'pap', now: NOW53 }).skipped, NOW53, '0.5.3'), null, 'nothing to tell');
  assert.ok(!JSON.stringify(e).includes('click.by') && sel.skipped.out.length === 2, 'no address; out-of-criteria ads are the owner\'s choice, not a give-up');
  const many = { unopenable: Array.from({ length: 300 }, (_, i) => ({ key: 'seloger:' + i, url: 'https://click.by.seloger.com/?x=' + i })) };
  assert.ok(JSON.stringify(C.todoSkipEvent('seloger', many, NOW53, '0.5.3')).length < 2000 && C.todoSkipEvent('seloger', many, NOW53, '0.5.3').reasons.unopenable.n === 300);
});

test('0.5.3 continue after a run cap: the queue that was left goes on, within the day cap', () => {
  const queue = [AD53(1), AD53(2), AD53(3)].map(url => ({ url, kind: 'ad' })), day = C.apDayKey(NOW53);
  assert.deepEqual(C.apNext({ queue, run: 80 }, { day, count: 92 }, {}, NOW53, 'leboncoin'), { stop: 'run-cap' });
  const s = { on: false, queued: 3, today: 92, settings: { runCap: 80, dayCap: 300 }, last: { reason: 'run-cap', at: NOW53, left: 3, runCap: 80, dayCap: 300 } };
  assert.equal(C.apWhy(s, NOW53).canContinue, true);
  // "Continuer": the same queue, the run counter back to 0 — the day's count stays
  assert.deepEqual(C.apNext({ queue, run: 0 }, { day, count: 92 }, {}, NOW53, 'leboncoin'), { load: queue[0], skip: 0 });
  assert.deepEqual(C.apNext({ queue, run: 0 }, { day, count: 300 }, {}, NOW53, 'leboncoin'), { stop: 'day-cap' });
  assert.deepEqual(C.apCanStart({ now: NOW53, block: null, counter: { day, count: 300 }, settings: {} }), { ok: false, reason: 'day-cap' });
  assert.equal(C.apWhy(Object.assign({}, s, { today: 300 }), NOW53).canContinue, false);
  assert.equal(C.apWhy(Object.assign({}, s, { on: true, done: 0, run: 0, todoLoaded: true }), NOW53).canContinue, false, 'already running');
});

test('0.5.3 option « ouvrir aussi les annonces hors critères »: off by default, the configuration\'s default, the owner\'s choice wins', () => {
  assert.equal(C.apSiteSettings({}, 'seloger').outOfCriteria, false);
  assert.equal(C.apOutOfCriteriaDefault('seloger'), false);
  assert.equal(C.apSiteSettings({ outOfCriteria: true }, 'seloger').outOfCriteria, true);
  assert.equal(C.apSiteSettings({ outOfCriteria: 'yes' }, 'seloger').outOfCriteria, false, 'only a boolean is a choice');
  assert.equal(C.apSiteSettings(C.apSiteSettings({ outOfCriteria: true }, 'seloger')).outOfCriteria, true, 'normalising twice changes nothing');
});
