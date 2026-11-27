// Affût extension: options page. The address of the member's own Affût server (no default one) and his API token;
// who he is comes from the server. Per site: his declaration for the autopilot, and the autopilot's settings.
(function () {
  'use strict';
  const C = globalThis.AffutCore, Net = globalThis.AffutNet, tr = C.tr;
  const $ = id => document.getElementById(id);
  C.applyStatic(document);
  const TOKEN_KEPT = tr('opt_tokenStored');

  function say(text, cls, where) {
    const out = $(where || 'result');
    out.textContent = text;
    out.className = cls || '';
  }

  function showMember(member) {
    const p = $('member');
    p.hidden = !member;
    p.textContent = member ? tr('opt_connectedAs', String(member.name || member.id || '?')) : '';
  }

  // One block per site of the configuration in force (labels as text, never as markup): the member's declaration
  // for the autopilot, what Affût says about that site, then the autopilot's settings.
  const AP_LABELS = { interval: ['opt_apInterval', { min: 0, step: 1 }], variation: ['opt_apVariation', { min: 0, max: 90, step: 1 }],
    run: ['opt_apRun', { min: 0, step: 1 }], day: ['opt_apDay', { min: 0, step: 1 }],
    resume: ['opt_apResume', { min: 0, step: 'any' }] };
  function buildAutopilot() {
    const box = $('ap-sites');
    box.replaceChildren();
    for (const site of C.configInfo().sites) {
      const h = document.createElement('h3'), grid = document.createElement('div');
      h.textContent = site.label; grid.className = 'four';
      // the declaration: ticked by the member himself, applied (and told to Affût) at once
      const consent = document.createElement('label'), box1 = document.createElement('input'), text = document.createElement('span');
      box1.type = 'checkbox'; box1.id = 'ap-' + site.id + '-consent';
      consent.className = 'check consent'; consent.htmlFor = box1.id;
      text.textContent = C.apConsentText(site.label);
      consent.append(box1, text);
      const gate = document.createElement('p');
      gate.id = 'ap-' + site.id + '-gate'; gate.className = 'hint muted'; gate.setAttribute('role', 'status');
      box1.addEventListener('change', () => consentChanged(site.id, box1.checked));
      for (const f of Object.keys(AP_LABELS)) {
        const cell = document.createElement('div'), label = document.createElement('label'), input = document.createElement('input');
        input.id = 'ap-' + site.id + '-' + f; input.type = 'number';
        for (const [k, v] of Object.entries(AP_LABELS[f][1])) input.setAttribute(k, v);
        label.htmlFor = input.id; label.textContent = tr(AP_LABELS[f][0]);
        cell.append(label, input); grid.append(cell);
      }
      // also open the ads out of the owners' criteria (off unless the configuration, or the member here, says otherwise)
      const line = document.createElement('label'), tick = document.createElement('input');
      tick.type = 'checkbox'; tick.id = 'ap-' + site.id + '-out';
      line.className = 'check'; line.htmlFor = tick.id;
      line.append(tick, document.createTextNode(tr('opt_apOut')));
      box.append(h, consent, gate, grid, line);
    }
  }

  // What Affût says about the site, and where the member's declaration stands.
  async function showGates() {
    const all = await Net.consents(), builtin = C.configInfo().builtin;
    for (const site of C.configInfo().sites) {
      const tick = $('ap-' + site.id + '-consent'), line = $('ap-' + site.id + '-gate');
      if (!tick || !line) continue;
      const c = all[site.id], S = C.siteRules(site.id), mine = C.apConsentOk(c);
      tick.checked = mine;
      const server = tr(builtin ? 'opt_gateBuiltin' : S && S.ap.allowed ? 'opt_gateAllowed' : 'opt_gateNotAllowed');
      const told = !c ? '' : ' ' + tr(c.sent ? 'opt_told' : 'opt_notTold');
      line.textContent = server + told;
      line.className = 'hint ' + (S && S.ap.allowed && mine ? 'ok' : 'muted');
    }
  }

  async function consentChanged(site, on) {
    const r = await Net.setConsent(site, on);
    await showGates();
    if (!r.ok && r.error) say(tr('opt_consentLocal', r.error), 'err', 'result-ap');
    else say(tr(on ? 'opt_consentSent' : 'opt_consentRemoved'), 'ok', 'result-ap');
  }

  // The per-site blocks, (re)built for the sites of the configuration in force, with the stored settings.
  let storedAp = {};
  async function rebuild() {
    storedAp = (await chrome.storage.local.get('apSettings')).apSettings || {};
    buildAutopilot();
    showAutopilot(C.apSettings(storedAp));
    await showGates();
  }

  async function load() {
    await Net.migrateStorage().catch(() => {});
    await Net.loadStoredConfig().catch(() => {});
    await rebuild();
    const s = await chrome.storage.local.get(['server', 'token', 'member']);
    $('version').textContent = tr('opt_version', chrome.runtime.getManifest().version);
    $('server').value = s.server || '';
    $('token').value = '';                                   // never shown again once stored
    $('token').placeholder = s.token ? TOKEN_KEPT : 'afm_…';
    showMember(s.member || null);
    if (!s.server || !s.token) say(tr('opt_fillIn'), 'muted');
  }

  const AP_FIELDS = { interval: 'intervalS', variation: 'variationPct', run: 'runCap', day: 'dayCap', resume: 'resumeH' };
  function showAutopilot(all) {
    for (const site of C.AP_SITES) {
      if (!$('ap-' + site + '-interval')) continue;            // a site the page has no block for yet (see rebuild)
      for (const f of Object.keys(AP_FIELDS)) $('ap-' + site + '-' + f).value = all[site][AP_FIELDS[f]];
      $('ap-' + site + '-out').checked = all[site].outOfCriteria === true;
    }
  }

  function readAutopilot() {
    const raw = {};
    for (const site of C.AP_SITES) {
      if (!$('ap-' + site + '-interval')) { if (storedAp[site]) raw[site] = storedAp[site]; continue; }
      raw[site] = {};
      for (const f of Object.keys(AP_FIELDS)) raw[site][AP_FIELDS[f]] = $('ap-' + site + '-' + f).value;
      raw[site].outOfCriteria = $('ap-' + site + '-out').checked;
    }
    const all = C.apSettings(raw);
    // kept only when it differs from the configuration's default: an untouched box follows that default, which the
    // server can change without a reinstallation
    for (const site of C.AP_SITES) if (all[site].outOfCriteria === C.apOutOfCriteriaDefault(site)) delete all[site].outOfCriteria;
    return all;
  }

  // Validates and stores the form; asks Chrome for access to the server's origin (the manifest names no server).
  async function save(where) {
    const n = C.normalizeServer($('server').value);
    if (n.error) { say(n.error, 'err', where); return false; }
    const stored = await chrome.storage.local.get(['server', 'token']);
    const typed = $('token').value.trim(), t = typed ? C.normalizeToken(typed) : stored.token ? { token: stored.token } : C.normalizeToken('');
    if (t.error) { say(t.error, 'err', where); return false; }
    const origins = [n.origin + '/*'];
    if (!(await chrome.permissions.contains({ origins }))) {
      let granted = false;
      try { granted = await chrome.permissions.request({ origins }); } catch (e) { granted = false; }
      if (!granted) { say(tr('opt_chromeRefused', n.origin), 'err', where); return false; }
    }
    const old = stored.server ? C.normalizeServer(stored.server) : {}, moved = old.url !== n.url;
    $('server').value = n.url;
    const apSettings = readAutopilot();
    showAutopilot(C.apSettings(apSettings));
    if (moved) {
      // another server: its configuration (and its verdict on each site) is to fetch; every declaration is to tell it
      await chrome.storage.local.remove(['remoteConfig', 'configState']);
      await Net.resendConsents();
      if (old.origin && old.origin !== n.origin && !Net.staticOrigins().has(old.origin + '/*')) chrome.permissions.remove({ origins: [old.origin + '/*'] }).catch(() => {});
    }
    if (moved || t.token !== stored.token) { await chrome.storage.local.remove('member'); showMember(null); }
    await chrome.storage.local.set({ server: n.url, token: t.token, apSettings });
    storedAp = apSettings;
    $('token').value = '';
    $('token').placeholder = TOKEN_KEPT;
    if (moved) { await Net.loadStoredConfig().catch(() => {}); await rebuild(); }
    return true;
  }

  $('save').addEventListener('click', async () => {
    if (await save()) say(tr('opt_saved'), 'ok');
  });
  $('save-ap').addEventListener('click', async () => {
    if (await save('result-ap')) say(tr('opt_saved'), 'ok', 'result-ap');
  });

  $('test').addEventListener('click', async () => {
    if (!(await save())) return;
    say(tr('opt_testing'), 'muted');
    const r = await Net.call('api/capture/status');
    if (r.ok && r.data.ok && r.data.service === 'affut') {
      if (r.data.api !== 2) { say(tr('opt_tooOld'), 'err'); return; }
      const c = r.data.captures || {}, m = r.data.member && typeof r.data.member === 'object' ? { id: String(r.data.member.id || ''), name: String(r.data.member.name || '') } : null;
      await chrome.storage.local.set({ member: m });
      showMember(m);
      say(m ? tr('opt_connectedWho', [m.name || m.id, c.total || 0, r.data.todo || 0]) : tr('opt_connected', [c.total || 0, r.data.todo || 0]), 'ok');
      // the server's configuration (and its verdict on each site's autopilot), then the declarations not told yet
      await chrome.runtime.sendMessage({ type: 'config-refresh' }).catch(() => null);
      await Net.loadStoredConfig().catch(() => {});
      await Net.flushConsent().catch(() => {});
      await rebuild();                                       // the sites the server serves, each with its verdict
    } else {
      say(tr('opt_failed', r.error || tr('opt_notAffut')), 'err');
    }
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'local' && (changes.apConsent || changes.remoteConfig)) Net.loadStoredConfig().then(showGates).catch(() => {});
  });

  load();
})();
