// Affût extension: service worker. Receives what a content script captured on an ad or search page and posts it to
// the member's own Affût server with his API token (Authorization: Bearer), then fetches the listing photos that page showed (from the
// browser, cache first), reduces them and posts them too. The server has no channel to ask for anything.
// It opens pages by itself in one case only: the autopilot, switched on by the user from the popup, which loads
// pages one at a time in its own tab (see "autopilot" below).
importScripts('lib/config.builtin.js', 'lib/core.js', 'lib/net.js');

const C = self.AffutCore, Net = self.AffutNet;
const LOG_MAX = 20;
let queue = Promise.resolve();            // one capture at a time: the dedup log is read then written
let photoQueue = Promise.resolve();       // one page's photos at a time
let apChain = Promise.resolve();          // one change of the autopilot state at a time

// ---- configuration and approved sites ---------------------------------------------------------------------------------
// The rules per site are data (lib/core.js "configuration"): the built-in document, replaced by the server's when a
// valid one was fetched (at start, every hour, and on the popup's "Mettre à jour la configuration"). Which hosts may
// be used is NOT the configuration's to say: Net.grants() (the manifest's, plus those the owner approved by a click).
// For an approved site that is not in the manifest, the content script is registered with chrome.scripting.
const CONFIG_ALARM = 'config-refresh', CONFIG_PERIOD_MIN = 60;
const SCRIPT_PREFIX = 'affut-site-', SCRIPT_FILES = ['lib/config.builtin.js', 'lib/core.js', 'content.js'];
let grantCache = null;

function grants() {
  if (!grantCache) grantCache = Net.grants().catch(() => ({ hosts: new Set(), sites: {} }));
  return grantCache;
}

// Registered content scripts = exactly the approved, non-manifest sites of the configuration in force.
let scriptChain = Promise.resolve();       // one synchronisation at a time
function syncScripts(inject) {
  const job = scriptChain.then(() => syncScriptsNow(inject));
  scriptChain = job.catch(() => {});
  return job;
}

async function syncScriptsNow(inject) {
  grantCache = null;
  const g = await grants(), want = {};
  for (const id of C.AP_SITES) if (g.sites[id] && g.sites[id].pages && !g.sites[id].static) want[SCRIPT_PREFIX + id] = C.siteRules(id).matches.slice().sort();
  let have = [];
  try { have = await chrome.scripting.getRegisteredContentScripts(); } catch (e) { return; }
  const stale = have.filter(s => s.id.startsWith(SCRIPT_PREFIX) && !(s.id in want)).map(s => s.id);
  if (stale.length) await chrome.scripting.unregisterContentScripts({ ids: stale }).catch(() => {});
  for (const id of Object.keys(want)) {
    const cur = have.find(s => s.id === id), spec = { id, matches: want[id], js: SCRIPT_FILES, runAt: 'document_idle', allFrames: false, persistAcrossSessions: true };
    try {
      if (!cur) {
        await chrome.scripting.registerContentScripts([spec]);
        if (inject) {                                            // the pages of that site already open: no reload needed
          for (const tab of await chrome.tabs.query({ url: want[id] })) chrome.scripting.executeScript({ target: { tabId: tab.id }, files: SCRIPT_FILES }).catch(() => {});
        }
      } else if (JSON.stringify((cur.matches || []).slice().sort()) !== JSON.stringify(want[id])) await chrome.scripting.updateContentScripts([spec]);
    } catch (e) { console.warn('content script', id, e); }
  }
}

async function configRefresh() {
  const state = await Net.refreshConfig();
  await syncScripts(false);
  await apEnforceGates().catch(() => {});                 // the server may have withdrawn a site's permission
  consentFlush();
  return state;
}

// The declarations the server has not taken yet (Net.flushConsent), one flush at a time.
let consentChain = Promise.resolve();
function consentFlush() {
  consentChain = consentChain.then(() => Net.flushConsent()).catch(() => {});
  return consentChain;
}

// Every start of the worker: the 0.5.x keys erased, the stored configuration in force, the registrations in step,
// the hourly alarm set.
const ready = (async () => {
  await Net.migrateStorage().catch(() => {});
  await Net.loadStoredConfig().catch(() => {});
  await syncScripts(false).catch(() => {});
  if (!(await chrome.alarms.get(CONFIG_ALARM))) chrome.alarms.create(CONFIG_ALARM, { delayInMinutes: 1, periodInMinutes: CONFIG_PERIOD_MIN });
})();

chrome.runtime.onStartup.addListener(() => { ready.then(configRefresh).catch(() => {}); });
chrome.permissions.onAdded.addListener(p => { ready.then(() => Net.approvePending((p && p.origins) || [])).then(() => syncScripts(true)).catch(() => {}); });
chrome.permissions.onRemoved.addListener(() => { ready.then(() => syncScripts(false)).catch(() => {}); });
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local') return;
  // the server or its token were (re)set in the options: its configuration at once
  if (changes.server || changes.token) ready.then(() => Net.loadStoredConfig()).then(configRefresh).catch(() => {});
  else if (changes.approvedOrigins) ready.then(() => syncScripts(true)).catch(() => {});
  // a declaration unticked in the options: that site's autopilot stops at once
  if (changes.apConsent) ready.then(apEnforceGates).catch(() => {});
});

// Pages of a site whose rules are still hypotheses (`validated: false`) that no rule recognised: their SHAPE is told
// to the server (path without query, title, JSON-LD types), at most 30 a day per site, so that the rules can be
// corrected there. Nothing else of such a page leaves the browser. Private pages are never reported.
async function unmatchedReport(url, shape) {
  const site = C.siteOf(url), S = site ? C.siteRules(site) : null, u = new URL(url);
  if (!S || S.validated || C.isPrivatePath(u.pathname, site) || C.detectPageType(url).type !== 'other') return;
  const cfg = await Net.getConfig();
  if (!cfg.ready) return;
  const day = C.apDayKey(Date.now()), all = (await chrome.storage.local.get('unmatched')).unmatched || {};
  const mine = all[site] && all[site].day === day ? all[site] : { day, paths: [] };
  if (mine.paths.length >= 30 || mine.paths.includes(u.pathname)) return;
  mine.paths.push(u.pathname.slice(0, 300));
  await chrome.storage.local.set({ unmatched: Object.assign(all, { [site]: mine }) });
  const sh = shape && typeof shape === 'object' ? shape : {};
  Net.call('api/capture/event', { body: { site, kind: 'unmatched-page', at: new Date().toISOString(), extension_version: chrome.runtime.getManifest().version,
    path: u.pathname.slice(0, 300), title: String(sh.title || '').slice(0, 120), ld_types: (Array.isArray(sh.ld_types) ? sh.ld_types : []).slice(0, 10).map(t => String(t).slice(0, 40)),
    next_page: sh.next_page ? String(sh.next_page).slice(0, 80) : null, config_version: C.configInfo().config_version }, timeout: 10000 }, cfg).catch(() => {});
}

function badge(tabId, text, color) {
  if (tabId == null) return;
  chrome.action.setBadgeText({ tabId, text }).catch(() => {});
  if (text) chrome.action.setBadgeBackgroundColor({ tabId, color }).catch(() => {});
}

async function remember(entry, replace) {
  let { captures = [] } = await chrome.storage.local.get('captures');
  if (replace) captures = captures.filter(c => c.url !== entry.url);       // an updated capture of the same page: one line
  captures.unshift(entry);
  await chrome.storage.local.set({ captures: captures.slice(0, LOG_MAX) });
}

async function annotate(url, fields) {
  const { captures = [] } = await chrome.storage.local.get('captures');
  const e = captures.find(c => c.url === url);
  if (!e) return;
  Object.assign(e, fields);
  await chrome.storage.local.set({ captures });
}

// -> {result (for the content script), photos: function to run afterwards or null, type}
async function handleCapture(msg, tab) {
  const payload = msg.payload, tabId = tab && tab.id;
  if (!payload || typeof payload !== 'object' || typeof payload.url !== 'string') return { result: { ok: false, error: 'Capture vide' } };
  // never on a host the owner did not approve, whatever the configuration names
  if (!C.mayCapture(payload.url, (await grants()).hosts)) return { result: { ok: false, skipped: 'permission' } };
  const kind = C.detectPageType(payload.url, { nextPage: payload.next_page, ldTypes: payload.ld_types });
  if (kind.type === 'other') return { result: { ok: false, skipped: 'page' } };       // account, messages...: never sent
  const cfg = await Net.getConfig();
  if (!cfg.ready) {
    badge(tabId, '!', '#FFB000');
    return { result: { ok: false, error: 'Extension à configurer (clic droit sur l\'icône, Options)', config: true } };
  }
  const now = Date.now();
  const photos = id => () => sendPhotos(payload, msg.rendered, kind.type, id, tabId, cfg);
  const { sent = {} } = await chrome.storage.local.get('sent');
  // a page of a search walk is always sent (its capture id is part of the walk's summary) and says which walk it is
  const walk = kind.type === 'search' && !(payload.seq > 0) ? await apWalkTag(tabId, payload.url) : null;
  if (!walk && !C.shouldSend(sent, payload.url, payload.content_hash, now)) return { result: { ok: true, skipped: 'dedup' }, photos: photos(null), type: kind.type };

  const body = C.fitPayload(Object.assign({}, payload, {
    page_type: kind.type, page_type_basis: kind.basis, extension_version: chrome.runtime.getManifest().version,
    config_version: C.configInfo().config_version, rules_validated: !!(C.siteRules(C.siteOf(payload.url)) || {}).validated,
  }, walk ? { walk } : {}));
  const r = await Net.call('api/capture', { body }, cfg);
  const entry = { at: new Date(now).toISOString(), url: payload.url, title: String(payload.title || '').slice(0, 200), page_type: kind.type };
  if (r.ok && r.data.ok) {
    const store = { sent: C.recordSent(sent, payload.url, payload.content_hash, now) };
    await chrome.storage.local.set(store);
    // the browser's own memory of the owner's search: only from a page HE opened (never a page of the autopilot's tab)
    if (kind.type === 'search' && C.apKind(payload.url) === 'search' && !(await apTabSite(tabId))) await apLocal('lastSearch', C.apSite(payload.url), { url: payload.url, at: now });
    await remember(Object.assign(entry, { ok: true, id: r.data.id, known: !!r.data.known }), payload.seq > 0);
    badge(tabId, '✓', '#4B3FD6');
    return { result: { ok: true, id: r.data.id, known: !!r.data.known }, photos: photos(r.data.id), type: kind.type };
  }
  const error = r.error || (r.data && r.data.detail) || 'Capture refusée';
  await remember(Object.assign(entry, { ok: false, error }), payload.seq > 0);
  badge(tabId, '!', '#FFB000');
  return { result: { ok: false, error }, type: kind.type };
}

// ---- photos -------------------------------------------------------------------------------------------------------
// Only image addresses the captured page contained, only on the hosts of the manifest, one at a time, a pause between
// two, 25 s at most per page, no retry. 403 / 429 from an image host: stop for the page and leave that host alone 15 min.
async function fetchImage(url) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 10000);
  let bitmap = null;
  try {
    const r = await fetch(url, { cache: 'force-cache', credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error', signal: ctl.signal });
    if (r.status === 403 || r.status === 429) return { blocked: r.status };
    if (!r.ok) return { skip: 'http ' + r.status, transient: r.status >= 500 };
    const type = (r.headers.get('content-type') || '').toLowerCase();
    if (/svg|gif|html|json|text\//.test(type)) return { skip: 'type' };
    if (Number(r.headers.get('content-length')) > 25e6) return { skip: 'trop grande' };
    const blob = await r.blob();
    try { bitmap = await createImageBitmap(blob); } catch (e) { return { skip: 'illisible' }; }
    const size = C.fitSize(bitmap.width, bitmap.height);
    if (!size) return { skip: 'petite' };                          // icon, logo, avatar
    const canvas = new OffscreenCanvas(size.w, size.h), ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, size.w, size.h);
    ctx.drawImage(bitmap, 0, 0, size.w, size.h);
    let out = await canvas.convertToBlob({ type: 'image/jpeg', quality: C.PHOTO.quality });
    if (out.size > C.PHOTO.maxBytes) out = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.6 });
    if (out.size > C.PHOTO.maxBytes) return { skip: 'trop lourde' };
    return { blob: out, width: size.w, height: size.h };
  } catch (e) {
    return { skip: 'réseau', transient: true };
  } finally {
    clearTimeout(timer);
    if (bitmap) bitmap.close();
  }
}

async function sendPhotos(payload, rendered, pageType, captureId, tabId, cfg) {
  try {
    const now = Date.now();
    const store = await chrome.storage.local.get(['photoMemo', 'photoPause']);
    let memo = C.photoMemoPrune(store.photoMemo, now);
    const pause = store.photoPause || {};
    let jobs = C.photoTodo(C.photoJobs(payload, rendered, pageType), memo, now);
    const allowed = (await grants()).hosts;                    // image hosts of the manifest, or approved by the owner
    jobs = jobs.filter(j => allowed.has(new URL(j.url).hostname) && !(pause[new URL(j.url).hostname] > now));
    if (!jobs.length) return 0;
    const site = jobs[0].site;
    const k = await Net.call('api/capture/photos/known', { body: { site, items: jobs.map(j => ({ external_id: j.external_id, url: j.url })) } }, cfg);
    if (!k.ok || !Array.isArray(k.data.known)) { await annotate(payload.url, { photo_error: 'Photos : ' + (k.error || 'réponse inattendue') }); return 0; }
    const split = C.photoAfterKnown(jobs, k.data);
    const res = await C.runPhotoJobs(split.todo, {
      fetchImage, now: () => Date.now(), sleep: ms => new Promise(r => setTimeout(r, ms)),
      upload: (job, img) => {
        const q = new URLSearchParams({ site: job.site, external_id: job.external_id, url: job.url, order: String(job.order), kind: job.kind });
        if (captureId) q.set('capture_id', captureId);
        return Net.upload('api/capture/photo?' + q.toString(), img.blob, cfg);
      },
    });
    const at = Date.now();
    for (const j of split.done.concat(res.done)) memo[C.photoMemoKey(j)] = at;
    const save = { photoMemo: C.photoMemoPrune(memo, at) };
    if (res.stopped === 'blocked') {
      const left = split.todo.find(j => !res.done.includes(j));
      if (left) save.photoPause = Object.assign({}, pause, { [new URL(left.url).hostname]: at + C.PHOTO.pauseMs });
    }
    await chrome.storage.local.set(save);
    const note = {};
    if (res.sent) note.photos = res.sent;
    if (res.error) note.photo_error = res.error;
    if (res.sent || res.error) await annotate(payload.url, note);
    if (res.sent && tabId != null) chrome.tabs.sendMessage(tabId, { type: 'photos', count: res.sent }).catch(() => {});
    return res.sent;
  } catch (e) {
    await annotate(payload.url, { photo_error: 'Photos : erreur interne (' + (e && e.message || e) + ')' }).catch(() => {});
    return 0;
  }
}

// ---- autopilot ----------------------------------------------------------------------------------------------------
// Per site of the configuration, independently: its own dedicated tab (its own window, so that the page stays rendered
// and its lazy content loads), queue, pace, counters, stop state and block. Every page is a full document load.
// State in chrome.storage.session: gone when the browser closes, so nothing restarts by itself in a new session.
// Clock: the dedicated tab's content script counts the wait between two pages and sends 'ap-tick' (which wakes this
// worker if it was suspended; the state is in storage, not in memory). chrome.alarms cannot time short waits (30 s
// granularity): it is only the backup tick, the page-load timeout and the resumption hours after a challenge stop.
const AP_IDLE = { on: false, armed: false, tabId: null, queue: [], visited: [], seenAds: [], run: 0, done: 0, fails: {}, streak: 0,
  phase: 'idle', current: null, nextAt: 0, todoLoaded: false, walking: false, retry: null, walk: null, walkEnd: null, startedAt: 0 };

async function apAll() {
  const { ap } = await chrome.storage.session.get('ap');
  const out = {};
  for (const site of C.AP_SITES) out[site] = Object.assign({}, AP_IDLE, (ap || {})[site] || {});
  return out;
}

async function apPut(site, st) {
  const { ap } = await chrome.storage.session.get('ap');
  await chrome.storage.session.set({ ap: Object.assign({}, ap || {}, { [site]: st }) });
  return st;
}

async function apLocal(key, site, value) {            // per-site value of a chrome.storage.local object: read, or write when given
  const all = (await chrome.storage.local.get(key))[key] || {};
  if (value === undefined) return all[site];
  if (value === null) delete all[site]; else all[site] = value;
  await chrome.storage.local.set({ [key]: all });
  return value;
}

async function apSiteSettings(site) {
  return C.apSettings((await chrome.storage.local.get('apSettings')).apSettings)[site] || C.apSiteSettings({}, site);
}

async function apBadge() {
  const all = await apAll(), on = C.AP_SITES.filter(s => all[s].on).length;
  chrome.action.setBadgeText({ text: on ? 'AUTO' : '' }).catch(() => {});
  if (on) chrome.action.setBadgeBackgroundColor({ color: '#0B7A53' }).catch(() => {});
}

// EVERY start and stop of a site's autopilot is told to the Affût server (0.5.3), so that "why is nothing being
// opened" can be answered without the browser at hand: the reason, the counters and the caps in force (C.apStopEvent,
// C.apStartEvent) — and, for a challenge / error / login stop only, the rule that fired and its evidence
// (C.stopEvidence: title, text length and first 200 characters, frames' hosts and boxes, HTTP status, path). Nothing
// else of any page. Not awaited: a server that does not answer changes nothing here.
function apSend(body) {
  if (!body) return;
  Net.getConfig().then(cfg => (cfg.ready ? Net.call('api/capture/event', { body, timeout: 10000 }, cfg) : null)).catch(() => {});
}

async function apContext(site, st, now) {
  return { site, now, version: chrome.runtime.getManifest().version, state: st, today: C.apToday(await apLocal('apDay', site), now), settings: await apSiteSettings(site) };
}

async function apReportStart(site, st, mode) {
  apSend(C.apStartEvent(Object.assign(await apContext(site, st, Date.now()), { mode })));
}

// A start that was refused (blocked after a verification, day cap reached, not configured...): told too.
async function apReportRefused(site, reason) {
  const st = (await apAll())[site];
  apSend(C.apStopEvent(Object.assign(await apContext(site, st, Date.now()), { reason, refused: true })));
}

// ---- search walks: the summary of a walk goes to the server when it ends, whatever ended it --------------------------
// The tag of the capture being made in a site's autopilot tab, when that page is the next one of its walk.
async function apWalkTag(tabId, url) {
  if (tabId == null) return null;
  const all = await apAll(), site = C.AP_SITES.find(s => all[s].tabId === tabId), st = site ? all[site] : null;
  if (!st || !st.on || st.phase !== 'loading' || !st.walk || !st.current || st.current.kind !== 'search') return null;
  return C.walkTag(st.walk, url);
}

// Summaries wait in chrome.storage.local until the server has taken them (at most 10; one the server refuses as
// invalid is dropped). Sent again at the end of the next walk and each time an autopilot is switched on. What the
// server answered (its own verdict: complete or not, and why) is kept with the site's last walk, for the popup.
async function apWalkFlush() {
  const cfg = await Net.getConfig();
  if (!cfg.ready) return;
  const { walkOutbox = [] } = await chrome.storage.local.get('walkOutbox');
  const left = [];
  for (const w of walkOutbox) {
    const r = await Net.call('api/capture/walk', { body: w, timeout: 10000 }, cfg);
    if (!r.ok && ![400, 413, 415, 422].includes(r.status)) left.push(w);        // kept for later: server unreachable, older server (404), token refused
    if (r.ok && r.data && typeof r.data.complete === 'boolean') {
      const last = await apLocal('lastWalk', w.site);
      if (last && last.id === w.id) await apLocal('lastWalk', w.site, Object.assign(last, { server: { complete: r.data.complete, why: r.data.why || null } }));
      apServerWalk(w.site, cfg).catch(() => {});
    }
  }
  await chrome.storage.local.set({ walkOutbox: left.slice(-10) });
}

// Tells the server where the walk of a site's state stands. end: 'end' when the site had no further page, else why
// it was cut. keep: the walk is only held (a challenge stopped it and it may be resumed): it stays in the state, and
// the summary sent now (incomplete) is replaced by the next one of the same id.
async function apWalkEnd(site, st, end, keep) {
  if (!st.walk) return;
  if (st.walk.held && !keep) end = st.walk.held.reason;        // given up while held: what cut it is what ended it
  const now = Date.now(), sum = Object.assign(C.walkSummary(st.walk, end, now), { extension_version: chrome.runtime.getManifest().version });
  if (!keep) st.walk = null;
  await apLocal('lastWalk', site, { id: sum.id, url: sum.url, at: now, complete: sum.complete, why: sum.why, end: sum.end, first: sum.first_page,
    n_pages: sum.n_pages, n_ads: sum.n_ads });
  if (!sum.n_pages) return;                                    // nothing was captured: nothing to tell
  const { walkOutbox = [] } = await chrome.storage.local.get('walkOutbox');
  await chrome.storage.local.set({ walkOutbox: walkOutbox.filter(w => w.id !== sum.id).concat(sum).slice(-10) });
  await apWalkFlush().catch(() => {});
}

// ---- ad pages that are gone: one small event to the Affût server (C.goneEvent: id, path, verdict, evidence, title) ------
// -> {ok, error}
async function goneReport(url, raw, by) {
  const ev = C.goneEvent(url, raw, Date.now());
  if (!ev) return { ok: false, error: 'Adresse d\'annonce non reconnue' };
  const cfg = await Net.getConfig();
  if (!cfg.ready) return { ok: false, error: 'Extension à configurer (clic droit sur l\'icône, Options)', config: true };
  const body = Object.assign(ev, { by, extension_version: chrome.runtime.getManifest().version });
  let r = await Net.call('api/capture/gone', { body, timeout: 10000 }, cfg);
  if (!r.ok && [413, 422].includes(r.status) && body.page) {      // an older server (4 kB events): the verdict alone
    delete body.page;
    r = await Net.call('api/capture/gone', { body, timeout: 10000 }, cfg);
  }
  return r.ok ? { ok: true } : { ok: false, error: r.error || 'Signalement refusé' };
}

// What the owner sees when an ad page is gone (HTTP 404 / 410, the site's "no longer online" page, or its address
// redirected elsewhere): the same kind of confirmation as for a capture — badge, tooltip, a line in the popup's log.
async function goneFeedback(tabId, url, title, sent, redirected) {
  const what = redirected ? 'Annonce supprimée (adresse redirigée)' : 'Annonce supprimée';
  badge(tabId, sent.ok ? '✓' : '!', sent.ok ? '#6B6B8D' : '#FFB000');
  if (tabId != null) chrome.action.setTitle({ tabId, title: sent.ok ? what + ' : signalée à Affût' : 'Affût — ' + what.toLowerCase() + ', signalement impossible : ' + sent.error }).catch(() => {});
  await remember({ at: new Date().toISOString(), url, title: String(title || '').slice(0, 200) || what, page_type: 'ad', gone: true, redirected: !!redirected,
    ok: sent.ok, error: sent.ok ? undefined : sent.error }, true);
  return { ok: sent.ok, gone: true, redirected: !!redirected, error: sent.ok ? null : sent.error };
}

// ---- ad addresses asked for from the popup: {tabId: {url, at}} in chrome.storage.session ----------------------------------
// So that an address that answers with ANOTHER page (the ad was removed and the site redirects to a list) is told as
// such, and its landing page is never captured in the ad's place. Read once, by the first page the tab shows.
async function requestedPut(tabId, url) {
  const { requested = {} } = await chrome.storage.session.get('requested'), now = Date.now();
  for (const k of Object.keys(requested)) if (now - requested[k].at > 10 * 60 * 1000) delete requested[k];
  requested[tabId] = { url, at: now };
  await chrome.storage.session.set({ requested });
}

async function requestedTake(tabId) {
  const { requested = {} } = await chrome.storage.session.get('requested'), r = requested[tabId];
  if (!r) return null;
  delete requested[tabId];
  await chrome.storage.session.set({ requested });
  return Date.now() - r.at <= 10 * 60 * 1000 ? r.url : null;
}

// The ad address this tab was asked to show, when the page that came is not that ad: {requested, to, to_kind} | null.
async function redirectOf(tabId, shown) {
  const all = await apAll(), site = C.AP_SITES.find(s => all[s].tabId === tabId), st = site ? all[site] : null;
  let requested = await requestedTake(tabId);
  if (st && st.on && st.phase === 'loading' && st.current && st.current.kind === 'ad') requested = st.current.url;
  const r = requested ? C.adRedirect(requested, shown) : null;
  return r ? Object.assign({ requested }, r) : null;
}

// What the server says about the walk of a site's search: {start_url, last_complete_at, due…} | null (older server,
// server unreachable). Kept in chrome.storage.local for the popup.
const serverWalkAsked = {};
async function apServerWalk(site, cfg) {
  cfg = cfg || await Net.getConfig();
  if (!cfg.ready) return null;
  const r = await Net.call('api/capture/walks?site=' + encodeURIComponent(site) + '&limit=1', { timeout: 10000 }, cfg);
  const w = r.ok && r.data && r.data.start && r.data.start[site] ? r.data.start[site] : null;
  if (w) await apLocal('serverWalk', site, Object.assign({}, w, { at: Date.now() }));
  return w;
}

// An ad the autopilot found gone (or could not verify): not asked again for a week — 12 hours when its address was
// redirected (a second redirect, 12 hours later, is what confirms the removal).
async function apGoneAdd(url, redirected) {
  const gone = (await chrome.storage.local.get('apGone')).apGone || {};
  gone[C.dedupKey(url)] = Date.now() - (redirected ? (7 * 24 - 12) * 3600 * 1000 : 0);
  await chrome.storage.local.set({ apGone: Object.fromEntries(Object.entries(gone).slice(-500)) });
}

// diag (optional): why a challenge / error / login page was recognised, kept with the stop for the popup's "Détails".
async function apStop(site, st, reason, diag) {
  const now = Date.now(), text = C.AP_STOPS[reason] || reason;
  for (const a of ['ap-tick:', 'ap-timeout:', 'ap-resume:']) await chrome.alarms.clear(a + site);
  diag = diag && typeof diag === 'object' && ['challenge', 'http-error', 'login'].includes(reason) ? C.stopDiag(diag) : null;
  const settings = await apSiteSettings(site);
  const report = Object.assign(await apContext(site, Object.assign({}, st), now), { reason, diag });       // the state as it is now, before the walk is closed
  // A walk cut by a stop is not complete — but one cut by a verification of the site on a search page is HELD: it
  // can go on from that page within the hour (C.walkCanResume), under the same id.
  const hold = reason === 'challenge' && !!st.walk && !!st.current && st.current.kind === 'search';
  if (hold) st.walk = C.walkHold(st.walk, now, reason);
  await apWalkEnd(site, st, reason === 'done' ? 'end' : reason, hold);
  await apLocal('apLast', site, Object.assign({ reason, text, at: now, done: st.done, left: st.queue.length, runCap: settings.runCap, dayCap: settings.dayCap }, diag ? { diag } : {}));
  const next = Object.assign({}, st, { on: false, phase: 'idle', nextAt: 0 });
  if (reason === 'challenge') {
    // The page that was refused gave nothing and is the first one loaded afterwards (resumption, or "Débloquer" then
    // "Activer"): it is not counted, neither in the day's pages nor in the run's, so a false stop costs nothing.
    if (st.current) {
      const counter = await apLocal('apDay', site), today = C.apToday(counter, now);
      if (today > 0) await apLocal('apDay', site, { day: C.apDayKey(now), count: today - 1 });
      next.run = Math.max(0, (st.run || 0) - 1);
      next.visited = st.visited.filter(k => k !== C.dedupKey(st.current.url));
      next.retry = { url: st.current.url, kind: st.current.kind };
    }
    // The site asked for a verification: nothing is solved or dismissed. This site waits (the other one goes on); it
    // resumes by itself after the hours chosen in the options, or stays blocked until "Débloquer" when that is 0.
    const block = C.apBlock(now, settings);
    report.block = block;
    await apLocal('apBlock', site, block);
    if (st.current) next.queue = [{ url: st.current.url, kind: st.current.kind }].concat(st.queue);     // first page after resuming
    if (block.until && st.armed) chrome.alarms.create('ap-resume:' + site, { when: block.until });
  } else if (reason === 'run-cap') {
    next.armed = false;                    // the cap is the owner's; what was left stays for his "Continuer" (apContinue), in this browser session
  } else {
    next.armed = false; next.queue = [];
  }
  apSend(C.apStopEvent(report));
  next.current = null;
  if (reason === 'tab-closed') next.tabId = null;
  await apPut(site, next);
  await apBadge();
  if (reason !== 'tab-closed' && st.tabId != null) {
    chrome.tabs.sendMessage(st.tabId, { type: 'ap-toast', text: 'Affût — autopilote arrêté. ' + text, error: reason !== 'done' && reason !== 'user' }).catch(() => {});
  }
  return next;
}

// The site's queue from the server's to-open list: C.todoSelect, the SAME selection as the popup's list. null when
// the server did not answer (which is not "nothing to open"). What will not be opened although the server lists it
// (an address that is not an ad page, an ad found gone less than a week ago) is told to the server, once per list.
async function apTodo(site, st) {
  const settings = await apSiteSettings(site), now = Date.now();
  // photos=1: also the ads whose photos are to fetch again; criteria=in: without the ads out of the owners' criteria
  const r = await Net.call('api/capture/todo?photos=1&criteria=' + (settings.outOfCriteria ? 'all' : 'in'), {});
  if (!r.ok || !r.data || !Array.isArray(r.data.items)) return null;
  const gone = (await chrome.storage.local.get('apGone')).apGone || {};
  const o = { site, visited: st.visited, open: { [site]: settings.outOfCriteria }, gone, now, granted: (await grants()).hosts };
  const sel = C.todoSelect(r.data.items, o), told = (await chrome.storage.session.get('skipTold')).skipTold || {};
  const ev = C.todoSkipEvent(site, sel.skipped, now, chrome.runtime.getManifest().version), sig = ev ? JSON.stringify(ev.reasons) : '';
  if (ev && told[site] !== sig) { apSend(ev); await chrome.storage.session.set({ skipTold: Object.assign(told, { [site]: sig }) }); }
  return sel.open.map(it => ({ url: it.url, kind: 'ad' }));
}

// Loads the next page of the site's queue in its dedicated tab, or stops.
async function apLoadNext(site, st) {
  const now = Date.now(), settings = await apSiteSettings(site);
  if (!st.queue.length) {
    // The search walk is over: the server's to-open list. And when that list is done, it is asked ONCE more before
    // "terminé": what the server added meanwhile (publications to re-check...) is opened in the same run. Every page
    // loaded is in `visited`, so nothing is loaded twice; the caps apply as to any page.
    const first = !st.todoLoaded;
    if (first) await apWalkEnd(site, st, st.walkEnd || 'no-next-page');      // still open here: its last page gave no search capture
    if (first || !st.todoAgain) {
      const queue = await apTodo(site, st);
      st.todoAgain = !first;
      st.todoLoaded = true; st.walking = false;
      if (queue === null && first) return apStop(site, st, 'todo-failed');
      st.queue = queue || [];
    }
  }
  const counter = await apLocal('apDay', site);
  const next = C.apNext(st, counter, settings, now, site);
  if (next.stop) return apStop(site, st, next.stop);
  const item = next.load;
  st.queue = st.queue.slice(next.skip + 1);
  st.visited = st.visited.concat(C.dedupKey(item.url)).slice(-800);
  st.run++;
  st.current = { url: item.url, kind: C.apKind(item.url), at: now };
  st.phase = 'loading'; st.nextAt = 0; st.retry = null; st.todoAgain = false;
  if (st.walking && st.current.kind === 'search' && !st.walk) {            // the first page of a walk: always page 1 of the search (apStart)
    st.walk = C.walkNew({ id: 'w' + now.toString(36) + '-' + Array.from(crypto.getRandomValues(new Uint8Array(4)), b => b.toString(16).padStart(2, '0')).join(''), url: item.url, now });
    st.walkEnd = null;
  }
  await apLocal('apDay', site, { day: C.apDayKey(now), count: C.apToday(counter, now) + 1 });
  try {
    if (st.tabId != null) await chrome.tabs.update(st.tabId, { url: item.url });          // a full document load
    else st.tabId = (await chrome.windows.create({ url: item.url, focused: false, type: 'normal' })).tabs[0].id;
  } catch (e) {
    const first = st.run <= 1;
    st.tabId = null;
    return apStop(site, st, first ? 'no-tab' : 'tab-closed');
  }
  await apPut(site, st);
  await chrome.alarms.clear('ap-tick:' + site);
  chrome.alarms.create('ap-timeout:' + site, { when: now + C.apPageTimeoutMs(site, st.current.kind) });
  return st;
}

// The page is done (captured and its photos sent, or failed): wait, then the next one.
async function apWait(site, st) {
  const settings = await apSiteSettings(site), now = Date.now(), ms = C.apWaitMs(settings);      // varies a little around the interval
  st.done++; st.phase = 'waiting'; st.current = null; st.nextAt = now + ms;
  await apPut(site, st);
  await chrome.alarms.clear('ap-timeout:' + site);
  chrome.alarms.create('ap-tick:' + site, { when: Math.max(st.nextAt + 2000, now + 30000) });       // backup only
  let told = false;
  if (st.tabId != null) {
    told = await chrome.tabs.sendMessage(st.tabId, { type: 'ap-wait', ms,
      text: 'Affût — autopilote : page ' + st.run + (ms >= 1000 ? ', prochaine dans ' + Math.round(ms / 1000) + ' s' : '') }).then(() => true, () => false);
  }
  if (!told) setTimeout(() => apTick(site), ms);              // no content script on that page (error page): this worker counts, the alarm backs it up
  return st;
}

async function apFail(site, st, url, retry) {
  const f = C.apFailure(st, url);
  st.fails = f.fails; st.streak = f.streak;
  if (f.stop) return apStop(site, st, f.stop);
  if (retry && f.retry) {
    st.queue = st.queue.concat({ url, kind: C.apKind(url) });
    st.visited = st.visited.filter(k => k !== C.dedupKey(url));
  }
  return apWait(site, st);
}

function ap(site, fn) {                    // serialised: read the site's state, change it, write it
  const job = apChain.then(async () => fn((await apAll())[site])).catch(e => { console.warn('autopilot', site, e); });
  apChain = job.then(() => {});
  return job;
}

async function apTabSite(tabId) {
  const all = await apAll();
  return C.AP_SITES.find(s => all[s].tabId === tabId) || null;
}

// Search pages are only ever loaded as a WALK of one search: from its page 1 to its end. Which search: the one in
// front of the user when he clicks ("Activer" on a search page), else the last one captured on this site — whatever
// page of it that was: only a walk from page 1 can tell which ads are gone, and the newest ads are on page 1.
// A walk a verification of the site cut less than an hour ago goes on from the refused page instead (same walk).
// fromFirst: "Relancer la recherche depuis la page 1" — never resumes: the last search, from its page 1.
function apStart(site, seed, fromFirst) {
  return ap(site, async st => {
    if (st.on) return st;
    const cfg = await Net.getConfig();
    if (!cfg.ready) return { refused: 'config' };
    const access = (await grants()).sites[site];
    if (!access || !access.pages) return { refused: 'no-permission' };
    const gate = await Net.apGate(site);                        // Affût allows the site, and the member declared it
    if (!gate.ok) return { refused: gate.reason };
    const now = Date.now(), block = await apLocal('apBlock', site);
    const can = C.apCanStart({ now, block, counter: await apLocal('apDay', site), settings: await apSiteSettings(site) });
    if (!can.ok) return { refused: can.reason };
    if (block) await apLocal('apBlock', site, null);            // its delay has passed
    await chrome.alarms.clear('ap-resume:' + site);
    // Which search, and whether it is to walk now: C.walkSeed (the search in front of the owner, the one the SERVER
    // names for this site, one he opened himself since; a search already walked completely is only walked again
    // when it is due, or when asked for with "Relancer…").
    const pick = C.walkSeed({ site, front: seed, last: await apLocal('lastSearch', site), server: await apServerWalk(site, cfg), config: C.siteRules(site).ap.startSearch, fromFirst });
    seed = pick.url;
    const due = pick.due;
    const first = seed && due ? C.searchFirstUrl(seed) : null;   // page 1, never "the page after the one last seen"
    if (fromFirst && !first) return { refused: 'no-search' };
    // the page a challenge stop refused (kept through "Débloquer"): an ad page is tried first; a search page only
    // as the next page of its walk, while that walk can still be resumed
    const retry = st.retry && C.apSite(st.retry.url) === site ? { url: st.retry.url, kind: C.apKind(st.retry.url) } : null;
    const resume = !fromFirst && !!retry && retry.kind === 'search' && C.walkCanResume(st.walk, retry.url, now);
    if (st.walk && !resume) await apWalkEnd(site, st, 'challenge');   // given up: its last summary stands
    const start = [];
    if (resume) start.push(retry);
    else {
      if (retry && retry.kind === 'ad' && !fromFirst) start.push(retry);
      if (first) start.push({ url: first, kind: 'search' });
    }
    let tabId = st.tabId;
    if (tabId != null) { try { await chrome.tabs.get(tabId); } catch (e) { tabId = null; } }
    const fresh = Object.assign({}, AP_IDLE, { on: true, armed: true, tabId, queue: start, walking: resume || !!first, startedAt: now },
      resume ? { walk: C.walkResume(st.walk, now), seenAds: st.seenAds, visited: st.visited.filter(k => k !== C.dedupKey(retry.url)) } : {});
    apWalkFlush().catch(() => {});                              // summaries the server could not take earlier
    await apLocal('apLast', site, null);
    await apPut(site, fresh);
    await apBadge();
    await apReportStart(site, fresh, 'start');
    return apLoadNext(site, fresh);
  });
}

// The owner's "Continuer (80 de plus)" after a stop on the run cap: the queue that was left goes on, the run's
// counter back to 0. The day cap, a block after a verification and every stop rule apply as to any start.
function apContinue(site) {
  return ap(site, async st => {
    if (st.on) return st;
    const cfg = await Net.getConfig();
    if (!cfg.ready) return { refused: 'config' };
    const access = (await grants()).sites[site];
    if (!access || !access.pages) return { refused: 'no-permission' };
    const gate = await Net.apGate(site);                        // Affût allows the site, and the member declared it
    if (!gate.ok) return { refused: gate.reason };
    const now = Date.now(), last = await apLocal('apLast', site);
    if (!last || last.reason !== 'run-cap' || !st.queue.length) return { refused: 'done' };
    const can = C.apCanStart({ now, block: await apLocal('apBlock', site), counter: await apLocal('apDay', site), settings: await apSiteSettings(site) });
    if (!can.ok) return { refused: can.reason };
    let tabId = st.tabId;
    if (tabId != null) { try { await chrome.tabs.get(tabId); } catch (e) { tabId = null; } }
    const next = Object.assign({}, st, { on: true, armed: true, tabId, run: 0, done: 0, fails: {}, streak: 0, phase: 'idle', current: null, nextAt: 0, retry: null, startedAt: now });
    await apLocal('apLast', site, null);
    await apPut(site, next);
    await apBadge();
    await apReportStart(site, next, 'continue');
    return apLoadNext(site, next);
  });
}

// After a challenge stop, when the hours chosen in the options have passed: goes on by itself — only if the autopilot
// of this site is still armed in this browser session (not stopped, tab not closed). From the page that was refused
// when its walk can still be resumed (a delay of at most one hour); later the search is walked again from its page 1.
function apResume(site) {
  return ap(site, async st => {
    const block = await apLocal('apBlock', site), now = Date.now();
    if (!st.armed || st.on || !block || !block.until || now < block.until - 1000) return st;
    const gate = await Net.apGate(site);                        // withdrawn meanwhile: no resumption
    if (!gate.ok) { await apLocal('apBlock', site, null); return apPut(site, Object.assign({}, st, { armed: false, queue: [] })); }
    await apLocal('apBlock', site, null);
    if (st.tabId != null) { try { await chrome.tabs.get(st.tabId); } catch (e) { st.tabId = null; } }
    Object.assign(st, { on: true, fails: {}, streak: 0, startedAt: now, done: 0 });
    if (st.walk) {
      const head = st.queue[0];
      if (head && head.kind === 'search' && C.walkCanResume(st.walk, head.url, now)) st.walk = C.walkResume(st.walk, now);
      else {                                                    // too late: that walk is over, a new one from page 1
        const first = st.walk.url;
        await apWalkEnd(site, st, 'challenge');
        Object.assign(st, { queue: (first ? [{ url: first, kind: 'search' }] : []).concat(st.queue.filter(q => q.kind !== 'search')), seenAds: [], walkEnd: null,
          walking: !!first, todoLoaded: false, visited: st.visited.filter(k => C.apKind(k) !== 'search') });
      }
    }
    await apPut(site, st);
    await apBadge();
    await apReportStart(site, st, 'resume');
    return apLoadNext(site, st);
  });
}

function apUnblock(site) {                 // the owner's "Débloquer": the site may be switched on again, by him
  return ap(site, async st => {
    await apLocal('apBlock', site, null);
    await chrome.alarms.clear('ap-resume:' + site);
    return apPut(site, Object.assign({}, st, { armed: false, queue: [] }));      // st.retry stays: the refused page comes first at the next "Activer"
  });
}

// A message of a dedicated tab. out: what handleCapture returned (null: no capture).
function apPage(site, tabId, msg, out) {
  return ap(site, async st => {
    if (!st.on || st.tabId !== tabId) return st;
    if (msg.type === 'blocked' || (msg.type === 'page' && msg.reason === 'login')) {
      return apStop(site, st, msg.reason || 'challenge', msg.diag);
    }
    if (st.phase !== 'loading') return st;                     // the user used the tab during the wait: nothing to count
    const url = st.current.url, r = out && out.result;
    if (st.current.kind === 'ad') {
      // The ad asked for is gone (the event was sent when the page said so), or the site answered with another page
      // (redirect to a search, to another ad...): then nothing is known about it, and that is what is reported.
      // Either way the site answered normally: not a failure, and the ad is not asked again for a week.
      const shown = msg.type === 'capture' ? msg.payload.url : msg.url || '';
      const moved = msg.type !== 'gone' && (msg.reported || C.externalId(shown) !== C.externalId(url));
      if (msg.type === 'gone' || moved) {
        if (moved && !msg.reported) goneReport(url, Object.assign({ state: 'unknown', evidence: 'redirect' }, C.adRedirect(url, shown) || { to: (() => { try { return new URL(shown).pathname; } catch (e) { return ''; } })() }), 'autopilot').catch(() => {});
        await apGoneAdd(url, moved);
        st.streak = 0;
        return apWait(site, st);
      }
    } else if (msg.type === 'gone') return apFail(site, st, url, true);
    if (r && r.config) return apStop(site, st, 'config');
    if (!r || !r.ok) return apFail(site, st, url, true);
    st.streak = 0;
    if (st.current.kind === 'search' && out.type === 'search' && st.walking) {
      const nav = msg.nav || {}, ads = Array.isArray(nav.ads) ? nav.ads.map(String) : [];
      const fresh = ads.filter(id => !st.seenAds.includes(id));
      st.seenAds = st.seenAds.concat(fresh).slice(-3000);
      const shown = C.apSite(msg.payload.url) === site && C.apKind(msg.payload.url) === 'search' ? msg.payload.url : url;
      // pagination by the site's rule: `param` -> the next result page; `scroll` / `none` -> this one page view was the
      // whole search, and for `scroll` the page says how its scroll ended (to the end of the list, or cut)
      const mode = C.walkMode(site) === 'scroll' ? 'scroll' : C.siteRules(site).pagination.pathPages ? 'param' : C.siteRules(site).pagination.mode;
      const step = C.searchNext(shown, { next: nav.next, results: fresh.length, max_pages: nav.max_pages, links: nav.links }), next = step.url;
      const more = !!next && C.apSite(next) === site && !st.visited.includes(C.dedupKey(next));
      if (more) st.queue = [{ url: next, kind: 'search' }].concat(st.queue);
      if (st.walk) {
        st.walk = C.walkPage(st.walk, { url: msg.payload.url, capture_id: r.id, ads, total: nav.total, scroll: mode === 'scroll' ? nav.scroll || { end: 'interrupted' } : null });
        // the site has nothing more ('no-new-ads', 'last-page'): the natural end; anything else cuts the walk
        if (mode === 'scroll') st.walkEnd = ads.length ? C.scrollEnd(nav.scroll) : 'end';
        else if (mode !== 'param') st.walkEnd = 'end';
        else if (!more) st.walkEnd = !next && (step.end === 'no-new-ads' || step.end === 'last-page') ? 'end' : step.end || 'next-page-refused';
        if (!more && !st.queue.some(q => q.kind === 'search')) await apWalkEnd(site, st, st.walkEnd);
      }
    }
    return apWait(site, st);
  });
}

function apTick(site) {
  return ap(site, async st => (st.on && st.phase === 'waiting' && Date.now() >= st.nextAt - 250 ? apLoadNext(site, st) : st));
}

// The two declarations (Net.apGate) are checked at every start, and again whenever one of them may have changed
// (configuration refreshed, declaration unticked): a site that no longer passes stops at once, or is disarmed.
async function apEnforceGates() {
  for (const site of C.AP_SITES) {
    const gate = await Net.apGate(site);
    if (gate.ok) continue;
    await ap(site, async st => {
      if (st.on) return apStop(site, st, gate.reason);
      if (st.armed) { await chrome.alarms.clear('ap-resume:' + site); return apPut(site, Object.assign({}, st, { armed: false, queue: [] })); }
      return st;
    });
  }
}

async function apStatus() {
  const all = await apAll(), now = Date.now();
  const s = await chrome.storage.local.get(['apBlock', 'apDay', 'apLast', 'lastSearch', 'lastWalk', 'apSettings', 'serverWalk']);
  const settings = C.apSettings(s.apSettings), sites = {}, g = await grants();
  for (const site of C.AP_SITES) {             // what the server says about each site's walk: refreshed at most once a minute
    const c = (s.serverWalk || {})[site];
    if ((!c || now - c.at > 60000) && !(serverWalkAsked[site] > now - 60000)) { serverWalkAsked[site] = now; apServerWalk(site).catch(() => {}); }
  }
  for (const site of C.AP_SITES) {
    const st = all[site], block = (s.apBlock || {})[site] || null;
    const search = (s.lastSearch || {})[site];
    const S = C.siteRules(site), access = g.sites[site] || { pages: false, images: false, missing: [], static: false };
    sites[site] = { label: S.label, gate: await Net.apGate(site), validated: S.validated, mode: C.walkMode(site), serverWalk: (s.serverWalk || {})[site] || null, hosts: S.hosts, access: { pages: access.pages, images: access.images, missing: access.missing },
      startSearch: !!(S.ap.startSearch && C.apKind(S.ap.startSearch) === 'search'), on: st.on, armed: st.armed, phase: st.phase, done: st.done, run: st.run, queued: st.queue.length, walking: st.walking,
      todoLoaded: st.todoLoaded, startedAt: st.startedAt || 0,
      walk: st.walk ? { first: st.walk.first, pages: st.walk.pages.length, ads: new Set([].concat(...st.walk.pages.map(p => p.ads))).size,
        held: st.walk.held || null, resumes: (st.walk.resumes || []).length } : null, lastWalk: (s.lastWalk || {})[site] || null,
      restart: (u => (u ? C.searchFirstUrl(u) : null))(C.walkSeed({ site, last: search, server: (s.serverWalk || {})[site] || null, config: S.ap.startSearch, fromFirst: true }).url),
      nextAt: st.nextAt, today: C.apToday((s.apDay || {})[site], now), settings: settings[site], last: (s.apLast || {})[site] || null,
      block: C.apBlocked(block, now) ? block : null };
  }
  const store = await chrome.storage.local.get(['remoteConfig', 'configState']);
  return { now, sites, config: Object.assign(C.configInfo(), { fetched_at: (store.remoteConfig || {}).fetched_at || null, state: store.configState || null,
    version: chrome.runtime.getManifest().version }) };
}

chrome.alarms.onAlarm.addListener(async alarm => {
  await ready;
  if (alarm.name === CONFIG_ALARM) { configRefresh().catch(() => {}); return; }
  const [name, site] = alarm.name.split(':');
  if (!C.AP_SITES.includes(site)) return;
  if (name === 'ap-tick') apTick(site);
  if (name === 'ap-resume') apResume(site);
  if (name === 'ap-timeout') {
    ap(site, async st => (st.on && st.phase === 'loading' && Date.now() - st.current.at >= C.apPageTimeoutMs(site, st.current.kind) - 1000 ? apFail(site, st, st.current.url, true) : st));
  }
});

chrome.tabs.onRemoved.addListener(async tabId => {
  await ready;
  const site = await apTabSite(tabId);
  if (!site) return;
  ap(site, async st => {
    if (st.tabId !== tabId) return st;
    if (st.on) return apStop(site, st, 'tab-closed');
    await chrome.alarms.clear('ap-resume:' + site);            // closed while waiting after a challenge: no resumption by itself
    return apPut(site, Object.assign({}, st, { tabId: null, armed: false }));
  });
});

// ---- messages -------------------------------------------------------------------------------------------------------
// Every message gets an answer (null when there is nothing to say): the content script must never see a closed channel.
async function onPopup(msg) {
  const site = msg.site;
  if (msg.type === 'ap-status') return apStatus();
  if (msg.type === 'config-refresh') { const state = await configRefresh(); return Object.assign(await apStatus(), { refreshed: state }); }
  if (msg.type === 'grants-changed') { await syncScripts(true); return apStatus(); }
  if (msg.type === 'open') {               // ad pages the owner asked for from the list: opened here, so that a redirect can be told
    const allowed = (await grants()).hosts;
    for (const url of (Array.isArray(msg.urls) ? msg.urls : []).slice(0, 5)) {
      if (typeof url !== 'string' || !C.isAllowedAdUrl(url) || !C.mayCapture(url, allowed)) continue;
      try { const tab = await chrome.tabs.create({ url, active: msg.active === true }); if (C.externalId(url)) await requestedPut(tab.id, url); } catch (e) { /* window closed */ }
    }
    return { ok: true };
  }
  if (msg.type === 'gone-retry') {         // the owner's "Réessayer": the ads found gone are forgotten, the autopilot may open them again
    const gone = (await chrome.storage.local.get('apGone')).apGone || {};
    for (const url of (Array.isArray(msg.urls) ? msg.urls : []).slice(0, 500)) if (typeof url === 'string') delete gone[C.dedupKey(url)];
    await chrome.storage.local.set({ apGone: gone });
    return { ok: true };
  }
  if (!C.AP_SITES.includes(site)) return null;
  if (msg.type === 'ap-start' || msg.type === 'ap-continue') {
    const r = msg.type === 'ap-continue' ? await apContinue(site) : await apStart(site, msg.seed, msg.fromFirst === true);
    if (r && r.refused) await apReportRefused(site, r.refused).catch(() => {});
    return Object.assign(await apStatus(), { refused: r && r.refused, site });
  }
  if (msg.type === 'ap-stop') { await ap(site, st => (st.on || st.armed ? apStop(site, st, 'user') : st)); return apStatus(); }
  if (msg.type === 'ap-unblock') { await apUnblock(site); return apStatus(); }
  return null;
}

// A message of a content script. Only from a page of a configured site on a host the owner approved.
async function onPage(msg, sender) {
  const from = String(sender.url || sender.tab.url || ''), tabId = sender.tab.id;
  if (!C.mayCapture(from, (await grants()).hosts)) return msg.type === 'capture' ? { ok: false, skipped: 'permission' } : null;
  if (msg.type === 'hello') { const all = await apAll(); return { autopilot: C.AP_SITES.some(s => all[s].on && all[s].tabId === tabId) }; }
  if (msg.type === 'ap-tick') { const site = await apTabSite(tabId); if (site) await apTick(site); return { ok: true }; }
  if (msg.type === 'page' || msg.type === 'blocked') {                       // not an ad or search page: nothing to show
    badge(tabId, '', '#4B3FD6');
    const moved = msg.type === 'page' && !msg.reason ? await redirectOf(tabId, String(msg.url || from)) : null;
    if (moved) {                             // an ad address that answered with a page that is neither that ad nor a list
      const site = await apTabSite(tabId);
      const sent = await goneReport(moved.requested, { state: 'unknown', evidence: 'redirect', to: moved.to, to_kind: moved.to_kind, title: (msg.shape || {}).title }, site ? 'autopilot' : 'user');
      const out = await goneFeedback(tabId, moved.requested, (msg.shape || {}).title, sent, true);
      if (site) apPage(site, tabId, Object.assign({}, msg, { reported: true }), null);
      return out;
    }
    if (msg.type === 'page' && !msg.reason && msg.shape) unmatchedReport(String(msg.url || from), msg.shape).catch(() => {});
    apTabSite(tabId).then(site => site && apPage(site, tabId, msg, null));
    return null;
  }
  if (msg.type === 'gone') {               // an ad page that answers 404 / 410 or says the ad is no longer online: no capture
    const url = String(msg.url || from), site = await apTabSite(tabId);
    await requestedTake(tabId);
    const sent = await goneReport(url, msg.gone, site ? 'autopilot' : 'user').catch(e => ({ ok: false, error: 'Erreur interne : ' + (e && e.message || e) }));
    if (!(msg.gone && msg.gone.state === 'gone')) { badge(tabId, '', '#4B3FD6'); return null; }       // 'unknown': the page is captured as usual
    const out = await goneFeedback(tabId, url, msg.gone.title, sent, false);
    if (site) apPage(site, tabId, msg, null);
    return out;
  }
  if (msg.type === 'capture') {
    // The tab was asked for an ad and shows another page (a list of the town, another ad…): the ad was most likely
    // removed. That is told as such (a `gone` event, verdict "unknown", evidence "redirect"); the landing page is NOT
    // captured — as a search it would pass for the owner's search — and never becomes the search to walk.
    const moved = msg.payload && typeof msg.payload.url === 'string' && !(msg.payload.seq > 0) ? await redirectOf(tabId, msg.payload.url) : null;
    if (moved) {
      const site = await apTabSite(tabId);
      const sent = await goneReport(moved.requested, { state: 'unknown', evidence: 'redirect', to: moved.to, to_kind: moved.to_kind, title: msg.payload.title,
        context: String(msg.payload.text || '').slice(0, 200) }, site ? 'autopilot' : 'user');
      const out = await goneFeedback(tabId, moved.requested, msg.payload.title, sent, true);
      if (site) apPage(site, tabId, { type: 'page', url: msg.payload.url, reported: true }, null);
      return Object.assign(out, { skipped: 'redirect' });
    }
    const job = queue.then(() => handleCapture(msg, sender.tab)).catch(e => ({ result: { ok: false, error: 'Erreur interne : ' + (e && e.message || e) } }));
    queue = job.then(() => {});
    const out = await job;
    const photos = out.photos ? (photoQueue = photoQueue.then(out.photos).catch(() => 0)) : Promise.resolve(0);
    if (!(msg.payload && msg.payload.seq > 0)) {             // the wait starts once the photos are sent
      photos.then(() => apTabSite(tabId)).then(site => site && apPage(site, tabId, msg, out));
    }
    return out.result;
  }
  return null;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id || !msg) return false;
  const popup = String(sender.url || '').startsWith(chrome.runtime.getURL(''));
  if (!popup && !sender.tab) return false;
  ready.then(() => (popup ? onPopup(msg) : onPage(msg, sender))).then(r => sendResponse(r === undefined ? null : r), e => { console.warn('message', msg.type, e); sendResponse(null); });
  return true;
});

chrome.runtime.onInstalled.addListener(details => {
  // install, or update from 0.5.x (no token yet: the address and the token are to enter): the options
  if (details.reason === 'install') chrome.runtime.openOptionsPage();
  ready.then(Net.migrateStorage).then(async () => {
    if (details.reason === 'update' && !(await Net.getConfig()).ready) chrome.runtime.openOptionsPage();
  }).then(configRefresh).catch(() => {});                     // install or update: the server's rules at once
});
