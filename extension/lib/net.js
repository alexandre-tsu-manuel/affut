// Affût extension: configuration and calls to the Affût server. Used by the service worker (importScripts) and by
// the popup and options pages. Never loaded in a web page: content scripts do no network call.
(function (root) {
  'use strict';
  const C = root.AffutCore;

  // chrome.storage.local: `server` (the address the member typed: there is no default one) and `token` (his API
  // token, scope "capture"). Who he is comes from the server (the token's member), never from this extension.
  async function getConfig() {
    const s = await chrome.storage.local.get(['server', 'token']);
    const n = s.server ? C.normalizeServer(s.server) : { error: 'no server' }, t = C.normalizeToken(s.token);
    return { server: n.url || null, origin: n.origin || null, token: t.token || null, ready: !!(n.url && t.token) };
  }

  // Keys of 0.5.x that no longer mean anything: the basic-auth login and password of the proxy, and the profile the
  // member picked by hand. Erased at every update (and at every start of the worker: idempotent).
  const OBSOLETE_KEYS = ['user', 'password', 'profile'];
  async function migrateStorage() {
    await chrome.storage.local.remove(OBSOLETE_KEYS);
  }

  async function gzip(text) {
    const stream = new Blob([text]).stream().pipeThrough(new CompressionStream('gzip'));
    return await new Response(stream).blob();
  }

  function explain(status) {
    if (status === 401) return 'Jeton refusé : il est invalide, révoqué ou expiré. Créez-en un dans Affût et collez-le dans les réglages de l\'extension';
    if (status === 403) return 'Accès refusé par Affût : ce jeton ne permet pas cette action (403)';
    if (status === 404) return 'Adresse du serveur incorrecte (404)';
    if (status === 413) return 'Page trop volumineuse';
    if (status === 422 || status === 400) return 'Capture refusée par le serveur';
    if (status >= 500) return 'Erreur du serveur (' + status + ')';
    return 'Réponse inattendue (' + status + ')';
  }

  // call('api/capture/status') / call('api/capture', {body: object}) -> {ok, status, data, error}
  async function call(path, opts, cfg) {
    const o = opts || {};
    cfg = cfg || await getConfig();
    if (!cfg.server || !cfg.token) return { ok: false, status: 0, data: null, error: 'Extension à configurer' };
    const headers = { Accept: 'application/json', Authorization: C.bearerAuth(cfg.token) };
    const init = { method: o.body === undefined ? 'GET' : 'POST', headers, credentials: 'omit', cache: 'no-store', redirect: 'error' };
    if (o.body !== undefined) {
      const text = JSON.stringify(o.body);
      headers['Content-Type'] = 'application/json';
      if (typeof CompressionStream !== 'undefined' && text.length > 2000) {
        init.body = await gzip(text);
        headers['Content-Encoding'] = 'gzip';
      } else init.body = text;
    }
    const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), o.timeout || 20000);
    init.signal = ctl.signal;
    try {
      const r = await fetch(cfg.server + path, init);
      let data = null;
      try { data = await r.json(); } catch (e) { /* not JSON */ }
      if (!r.ok) return { ok: false, status: r.status, data, error: explain(r.status) };
      if (!data || typeof data !== 'object') return { ok: false, status: r.status, data: null, error: 'Réponse inattendue : ce n\'est pas Affût' };
      return { ok: true, status: r.status, data };
    } catch (e) {
      return { ok: false, status: 0, data: null, error: e && e.name === 'AbortError' ? 'Serveur trop lent à répondre' : 'Serveur injoignable' };
    } finally {
      clearTimeout(timer);
    }
  }

  // upload('api/capture/photo?...', blob) -> {ok, status, data, error}: one photo, raw body.
  async function upload(path, blob, cfg) {
    cfg = cfg || await getConfig();
    if (!cfg.server || !cfg.token) return { ok: false, status: 0, data: null, error: 'Extension à configurer' };
    const headers = { Accept: 'application/json', 'Content-Type': blob.type || 'image/jpeg', Authorization: C.bearerAuth(cfg.token) };
    const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 20000);
    try {
      const r = await fetch(cfg.server + path, { method: 'POST', headers, body: blob, credentials: 'omit', cache: 'no-store', redirect: 'error', signal: ctl.signal });
      let data = null;
      try { data = await r.json(); } catch (e) { /* not JSON */ }
      if (!r.ok) return { ok: false, status: r.status, data, error: r.status === 409 ? 'Déjà 30 photos pour cette annonce' : explain(r.status) };
      return { ok: !!(data && data.ok), status: r.status, data, error: data && data.ok ? null : 'Réponse inattendue : ce n\'est pas Affût' };
    } catch (e) {
      return { ok: false, status: 0, data: null, error: e && e.name === 'AbortError' ? 'Serveur trop lent à répondre' : 'Serveur injoignable' };
    } finally {
      clearTimeout(timer);
    }
  }

  // ---- capture configuration (rules per site: see lib/core.js "configuration") --------------------------------------
  // chrome.storage.local: `remoteConfig` {doc, fetched_at}: the last VALID document the server served;
  // `configState` {checked_at, ok, error, needs_update, served_version}: what the last fetch gave.
  // The server address itself is only ever the one of the options: nothing here can change it.
  async function configOpts() {
    const cfg = await getConfig();
    let serverHost = null;
    try { serverHost = new URL(cfg.server).hostname; } catch (e) { /* not configured yet */ }
    return { extVersion: chrome.runtime.getManifest().version, serverHost };
  }

  // Puts the stored document in force in this context (service worker, popup, options). The built-in one stays when
  // there is none or when it is no longer valid (e.g. after the server address changed).
  async function loadStoredConfig() {
    const { remoteConfig } = await chrome.storage.local.get('remoteConfig');
    C.resetConfig();
    if (!remoteConfig || !remoteConfig.doc) return { ok: true, builtin: true };
    const v = C.useConfig(remoteConfig.doc, await configOpts());
    return Object.assign({ builtin: !v.ok }, v);
  }

  // Fetches api/capture/config, checks it and, when valid, stores it and puts it in force. An invalid document, a
  // server without that address (older server) or no answer: the configuration in force stays as it is.
  async function refreshConfig() {
    const cfg = await getConfig(), now = Date.now();
    const state = { checked_at: now, ok: false, error: null, needs_update: false, served_version: null };
    if (!cfg.ready) state.error = 'Extension à configurer';
    else {
      const r = await call('api/capture/config', { timeout: 15000 }, cfg);
      if (!r.ok) state.error = r.status === 404 ? 'Ce serveur ne sert pas encore de configuration : règles intégrées utilisées' : r.error;
      else {
        state.served_version = Number.isInteger(r.data.config_version) ? r.data.config_version : null;
        const v = C.useConfig(r.data, await configOpts());
        state.ok = v.ok; state.needs_update = !!v.needsUpdate;
        if (v.ok) await chrome.storage.local.set({ remoteConfig: { doc: r.data, fetched_at: now } });
        else state.error = 'Configuration refusée, la précédente est conservée : ' + v.errors.slice(0, 3).join(' ; ');
      }
    }
    await chrome.storage.local.set({ configState: state });
    return state;
  }

  // ---- which sites the owner approved ---------------------------------------------------------------------------------
  // A page of a site is only ever captured, and the autopilot only ever loads it, when
  //   - its origin is one the extension was INSTALLED with: an origin of a site of the built-in configuration that the
  //     manifest covers (content_scripts / host_permissions), or
  //   - the owner clicked "Autoriser <site>" for it (`approvedOrigins` in chrome.storage.local) AND Chrome's own
  //     permission for that origin is granted (chrome.permissions: his answer to Chrome's prompt, revocable there).
  // A configuration can therefore name any host it likes: nothing happens there without that click.
  function staticOrigins() {
    const m = chrome.runtime.getManifest(), covered = new Set(m.host_permissions || []), out = new Set();
    for (const cs of m.content_scripts || []) for (const o of cs.matches || []) covered.add(o);
    for (const s of C.BUILTIN.sites) {
      for (const h of s.hosts.concat((s.photos && s.photos.hosts) || [])) if (covered.has('https://' + h + '/*')) out.add('https://' + h + '/*');
    }
    return out;
  }

  // -> {hosts: Set of host names that may be used, sites: {id: {pages (may be captured), images (photos may be
  // fetched), missing: [origins still to approve], static (installed with the extension)}}}
  async function grants() {
    const fixed = staticOrigins(), { approvedOrigins = [] } = await chrome.storage.local.get('approvedOrigins');
    const hosts = new Set(), sites = {};
    const has = async o => {
      if (fixed.has(o)) return true;
      if (!approvedOrigins.includes(o)) return false;
      try { return await chrome.permissions.contains({ origins: [o] }); } catch (e) { return false; }
    };
    for (const id of C.AP_SITES) {
      const o = C.siteOrigins(id), missing = [];
      let pages = true, images = true;
      for (const origin of o.pages) { if (await has(origin)) hosts.add(new URL(origin.replace('/*', '/')).hostname); else { pages = false; missing.push(origin); } }
      for (const origin of o.images) { if (await has(origin)) hosts.add(new URL(origin.replace('/*', '/')).hostname); else { images = false; missing.push(origin); } }
      sites[id] = { pages, images, missing, static: o.pages.every(x => fixed.has(x)) };
    }
    return { hosts, sites };
  }

  // The owner's click on "Autoriser <site>" (popup; must run inside the click: Chrome only prompts on a user gesture).
  // -> true when Chrome granted every origin the site needs.
  async function approveSite(id) {
    const o = C.siteOrigins(id), origins = o.pages.concat(o.images).filter(x => !staticOrigins().has(x));
    if (!origins.length) return true;
    // Chrome's prompt may close the popup before its answer comes back: the service worker finishes the job
    // (permissions.onAdded) from this note, valid five minutes.
    chrome.storage.local.set({ pendingApproval: { origins, at: Date.now() } });
    let ok = false;
    try { ok = await chrome.permissions.request({ origins }); } catch (e) { ok = false; }
    if (!ok) return false;
    const { approvedOrigins = [] } = await chrome.storage.local.get('approvedOrigins');
    await chrome.storage.local.set({ approvedOrigins: Array.from(new Set(approvedOrigins.concat(origins))).slice(-200) });
    await chrome.storage.local.remove('pendingApproval');
    return true;
  }

  // Service worker, when Chrome says origins were granted: those the owner had just asked for become approved.
  async function approvePending(added) {
    const { pendingApproval, approvedOrigins = [] } = await chrome.storage.local.get(['pendingApproval', 'approvedOrigins']);
    if (!pendingApproval || Date.now() - pendingApproval.at > 5 * 60 * 1000) return;
    const got = (pendingApproval.origins || []).filter(o => (added || []).includes(o));
    if (got.length) await chrome.storage.local.set({ approvedOrigins: Array.from(new Set(approvedOrigins.concat(got))).slice(-200) });
  }

  // ---- the autopilot's two declarations (C.apGate) ----------------------------------------------------------------
  // `apConsent` in chrome.storage.local: {site: {on, text_version, at, sent}}. `sent`: the Affût server took the
  // event that tells it (api/capture/event, kind "autopilot-consent"); one not sent yet goes at the next flush.
  async function consents() {
    return (await chrome.storage.local.get('apConsent')).apConsent || {};
  }

  // The member ticks or unticks his declaration for a site (options page). Stored at once, then told to the server.
  // -> {ok (the server took it), error}
  async function setConsent(site, on) {
    const all = await consents();
    all[site] = { on: on === true, text_version: C.AP_CONSENT_VERSION, at: Date.now(), sent: false };
    await chrome.storage.local.set({ apConsent: all });
    return flushConsent();
  }

  // Sends the declarations the server has not taken yet (the last state of each site). -> {ok, error, sent}
  async function flushConsent(cfg) {
    cfg = cfg || await getConfig();
    const all = await consents(), todo = Object.keys(all).filter(k => all[k] && !all[k].sent && C.siteRules(k));
    if (!todo.length) return { ok: true, error: null, sent: 0 };
    if (!cfg.ready) return { ok: false, error: 'Extension à configurer', sent: 0 };
    let sent = 0, error = null;
    for (const site of todo) {
      const c = all[site];
      const r = await call('api/capture/event', { body: C.apConsentEvent(site, c.on, c.at, chrome.runtime.getManifest().version, C.siteRules(site).label), timeout: 10000 }, cfg);
      if (r.ok) {
        sent++;
        const now = await consents();                          // read again: the member may have clicked meanwhile
        if (now[site] && now[site].at === c.at) { now[site].sent = true; await chrome.storage.local.set({ apConsent: now }); }
      } else error = r.error;
    }
    return { ok: !error, error, sent };
  }

  // Every declaration must reach the next server too: after a change of address, all are to send again.
  async function resendConsents() {
    const all = await consents();
    for (const k of Object.keys(all)) if (all[k]) all[k].sent = false;
    await chrome.storage.local.set({ apConsent: all });
  }

  // May the autopilot of a site run? (the configuration in force says what the server allows) -> C.apGate's answer
  async function apGate(site) {
    const S = C.siteRules(site);
    return C.apGate({ allowed: !!(S && S.ap.allowed), consent: (await consents())[site] });
  }

  root.AffutNet = { getConfig, migrateStorage, OBSOLETE_KEYS, explain, call, upload, loadStoredConfig, refreshConfig, grants, approveSite, approvePending, staticOrigins,
    consents, setConsent, flushConsent, resendConsents, apGate };
})(typeof globalThis !== 'undefined' ? globalThis : this);
