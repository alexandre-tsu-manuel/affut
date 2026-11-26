// node --test tests/        (lib/net.js against a fake chrome.storage / chrome.runtime and a fake fetch: the API token
// sent as a Bearer header and never as basic auth, the 0.5.x keys erased, a refused token explained, the member's
// autopilot declaration told to the server, and the autopilot gate). No network: fetch is replaced.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

globalThis.AffutCore = require('../lib/core.js');
const C = globalThis.AffutCore;
const SHIPPED = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'web', 'dash', 'capture_config.json'), 'utf8'));
const clone = o => JSON.parse(JSON.stringify(o));

// chrome.storage.local in memory, and the manifest of this extension
let store = {};
const MANIFEST = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'manifest.json'), 'utf8'));
globalThis.chrome = {
  storage: { local: {
    async get(keys) {
      const ks = keys == null ? Object.keys(store) : typeof keys === 'string' ? [keys] : keys;
      const out = {};
      for (const k of ks) if (Object.prototype.hasOwnProperty.call(store, k)) out[k] = clone(store[k]);
      return out;
    },
    async set(o) { for (const [k, v] of Object.entries(o)) store[k] = clone(v); },
    async remove(keys) { for (const k of [].concat(keys)) delete store[k]; },
  } },
  runtime: { getManifest: () => MANIFEST },
  permissions: { async contains() { return true; } },
};
require('../lib/net.js');
const Net = globalThis.AffutNet;

// fetch replaced: every request recorded, each answered by `reply(url, init)` -> {status, body}
let sent = [], reply = () => ({ status: 200, body: { ok: true } });
globalThis.fetch = async (url, init) => {
  sent.push({ url, init });
  const r = reply(url, init);
  return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
};

const SERVER = 'https://affut.example.net/';
const TOKEN = 'afm_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U-_'.slice(0, 43);

test.beforeEach(() => {
  store = { server: SERVER, token: TOKEN };
  sent = []; reply = () => ({ status: 200, body: { ok: true } });
  C.resetConfig();
});

test('net: the token is sent as a Bearer header, without cookies, never as basic auth', async () => {
  assert.equal(TOKEN.length, 47);
  const cfg = await Net.getConfig();
  assert.deepEqual(cfg, { server: SERVER, origin: 'https://affut.example.net', token: TOKEN, ready: true });
  reply = () => ({ status: 200, body: { ok: true, service: 'affut', api: 2, member: { id: 'm1', name: 'Membre' } } });
  const r = await Net.call('api/capture/status');
  assert.equal(r.ok, true);
  assert.equal(r.data.member.name, 'Membre');
  await Net.call('api/capture', { body: { url: 'x' } });
  await Net.upload('api/capture/photo?x=1', new Blob(['jpg'], { type: 'image/jpeg' }));
  assert.equal(sent.length, 3);
  for (const { url, init } of sent) {
    assert.ok(url.startsWith(SERVER + 'api/capture'), url);
    assert.equal(init.headers.Authorization, 'Bearer ' + TOKEN);
    assert.equal(init.credentials, 'omit');
    assert.ok(!/basic/i.test(JSON.stringify(init.headers)), 'no basic auth');
  }
  // no Basic in the code that talks to the server, nor a default server
  const src = fs.readFileSync(path.join(__dirname, '..', 'lib', 'net.js'), 'utf8') + fs.readFileSync(path.join(__dirname, '..', 'background.js'), 'utf8');
  assert.ok(!/Basic |btoa\(/.test(src));
  assert.equal(C.DEFAULT_SERVER, undefined);
  assert.equal(C.basicAuth, undefined);
});

test('net: without a server or a token, nothing is sent', async () => {
  for (const s of [{ server: SERVER }, { token: TOKEN }, {}, { server: SERVER, token: 'mot-de-passe' }]) {
    store = s;
    assert.equal((await Net.getConfig()).ready, false);
    const r = await Net.call('api/capture/status');
    assert.equal(r.ok, false); assert.equal(r.error, 'Extension à configurer');
  }
  assert.equal(sent.length, 0);
});

test('net: the 0.5.x keys (login, password, profile) are erased, the rest kept', async () => {
  store = { server: SERVER, user: 'quelqu-un', password: 'secret', profile: 'p1', apSettings: { x: 1 }, approvedOrigins: ['https://www.pap.fr/*'] };
  await Net.migrateStorage();
  assert.deepEqual(Object.keys(store).sort(), ['apSettings', 'approvedOrigins', 'server']);
  assert.deepEqual(Net.OBSOLETE_KEYS, ['user', 'password', 'profile']);
  // no host of a server in the manifest: the member's server origin is asked for at runtime
  assert.ok(MANIFEST.host_permissions.every(h => /leboncoin|seloger|cloudimg/.test(h)), MANIFEST.host_permissions.join(' '));
  assert.equal(MANIFEST.version, '0.6.0');
});

test('net: a refused token (401) is explained', async () => {
  reply = () => ({ status: 401, body: { detail: 'invalid token' } });
  const r = await Net.call('api/capture/status');
  assert.equal(r.ok, false); assert.equal(r.status, 401);
  assert.match(r.error, /^Jeton refusé/);
  const u = await Net.upload('api/capture/photo?x=1', new Blob(['x']));
  assert.match(u.error, /^Jeton refusé/);
  assert.match(Net.explain(403), /refusé/);
});

// A served configuration where the server allows (or not) the autopilot of pap.
async function served(allowed) {
  const doc = clone(SHIPPED);
  for (const s of doc.sites) s.autopilot = Object.assign({}, s.autopilot, { allowed: !!allowed[s.id] });
  reply = url => (url.endsWith('api/capture/config') ? { status: 200, body: doc } : { status: 200, body: { ok: true } });
  const st = await Net.refreshConfig();
  assert.equal(st.ok, true, st.error);
}

test('net: autopilot inactive without the member\'s declaration, and inactive when the server does not allow it', async () => {
  // nothing served yet (built-in rules): never allowed
  let g = await Net.apGate('leboncoin');
  assert.equal(g.ok, false); assert.equal(g.reason, 'not-allowed');
  // the server allows pap, not leboncoin
  await served({ pap: true });
  g = await Net.apGate('pap');
  assert.equal(g.ok, false); assert.equal(g.reason, 'no-consent'); assert.match(g.text, /déclar/);
  g = await Net.apGate('leboncoin');
  assert.equal(g.ok, false); assert.equal(g.reason, 'not-allowed');
  // the member ticks his declaration for both: only pap may run
  await Net.setConsent('pap', true); await Net.setConsent('leboncoin', true);
  assert.equal((await Net.apGate('pap')).ok, true);
  assert.equal((await Net.apGate('leboncoin')).reason, 'not-allowed');
  // the server withdraws pap: inactive again, the declaration notwithstanding
  await served({});
  assert.equal((await Net.apGate('pap')).reason, 'not-allowed');
  // unticked: inactive
  await served({ pap: true });
  await Net.setConsent('pap', false);
  assert.equal((await Net.apGate('pap')).reason, 'no-consent');
  // a declaration of an older text does not count
  store.apConsent.pap = { on: true, text_version: 0, at: 1, sent: true };
  assert.equal((await Net.apGate('pap')).reason, 'no-consent');
});

test('net: the declaration is told to the server (api/capture/event, kind autopilot-consent), and kept until it is', async () => {
  await served({ pap: true });
  sent = [];
  let r = await Net.setConsent('pap', true);
  assert.equal(r.ok, true);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, SERVER + 'api/capture/event');
  assert.equal(sent[0].init.method, 'POST');
  const ev = JSON.parse(sent[0].init.body);
  assert.equal(ev.kind, 'autopilot-consent'); assert.equal(ev.site, 'pap'); assert.equal(ev.on, true);
  assert.equal(ev.text_version, C.AP_CONSENT_VERSION);
  assert.equal(ev.text, C.apConsentText('PAP'));
  assert.match(ev.text, /autorisation de PAP .*consultation automatisée.*responsabilité/);
  assert.equal(store.apConsent.pap.sent, true);
  // server down: stored, not sent; sent at the next flush
  sent = [];
  reply = () => ({ status: 503, body: null });
  r = await Net.setConsent('pap', false);
  assert.equal(r.ok, false);
  assert.equal(store.apConsent.pap.sent, false); assert.equal(store.apConsent.pap.on, false);
  reply = () => ({ status: 200, body: { ok: true } });
  r = await Net.flushConsent();
  assert.equal(r.sent, 1);
  assert.equal(JSON.parse(sent[1].init.body).on, false);
  assert.equal(store.apConsent.pap.sent, true);
  // a new server: every declaration is told again
  await Net.resendConsents();
  assert.equal(store.apConsent.pap.sent, false);
  // nothing left to tell: no request
  await Net.flushConsent(); sent = [];
  assert.equal((await Net.flushConsent()).sent, 0); assert.equal(sent.length, 0);
});
