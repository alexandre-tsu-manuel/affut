// Affût extension: popup. Shows the last captures and the listings still to complete. Pages of the configured sites are
// only ever opened here, by a click of the user: a link, or the one button that opens the next five in background tabs.
(function () {
  'use strict';
  const C = globalThis.AffutCore, Net = globalThis.AffutNet;
  const $ = id => document.getElementById(id);
  const BATCH = 5, OPENED_TTL_MS = 24 * 3600 * 1000;
  let pending = [], opened = {};

  function el(tag, text, cls) {
    const e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  function when(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return '';
    const sameDay = d.toDateString() === new Date().toDateString();
    return sameDay ? d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
      : d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' }) + ' ' + d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  }

  async function showCaptures() {
    const { captures = [] } = await chrome.storage.local.get('captures');
    const ul = $('captures');
    ul.replaceChildren();
    if (!captures.length) { ul.append(el('li', 'Aucune capture pour l\'instant. Ouvrez une annonce sur un site autorisé (Leboncoin, SeLoger…).', 'muted')); return; }
    for (const c of captures.slice(0, 5)) {
      const li = el('li');
      li.append(el('span', c.ok ? '✓ ' : '✗ ', c.ok ? 'ok' : 'err'), el('span', c.title || c.url));
      const kind = c.gone ? (c.redirected ? 'annonce supprimée (adresse redirigée)' : 'annonce supprimée') + (c.ok ? ' · signalée à Affût' : '') : c.page_type === 'search' ? 'recherche' : 'annonce';
      const photos = c.photos ? ' · ' + c.photos + ' photo' + (c.photos > 1 ? 's' : '') : '';
      li.append(el('span', when(c.at) + ' · ' + kind + (c.ok ? (c.known ? ' · annonce connue d\'Affût' : '') + photos : ' · ' + (c.error || 'échec')), 'sub'));
      if (c.photo_error) li.append(el('span', c.photo_error, 'sub err'));
      ul.append(li);
    }
  }

  function price(v) {
    return typeof v === 'number' && isFinite(v) ? Math.round(v).toLocaleString('fr-FR') + ' €' : null;
  }

  // The list is C.todoView's: the SAME selection as the autopilot's queue (C.todoSelect), so the number in the title
  // is what the autopilots would open now. What they will not open is listed apart, under a heading that says why.
  const SHOWN_APART = 8;                     // lines shown of a group that is not opened
  let todoData = null, todoBlocked = '', view = { groups: [], items: [], count: 0, photos: 0, hidden: 0, waiting: 0, bySite: {} };

  function renderTodo() {
    const ul = $('todo'), now = Date.now(), allowed = todoData ? todoData.granted : new Set();
    ul.replaceChildren();
    for (const g of view.groups) {
      const apart = !C.TODO_GROUPS.some(t => t[0] === g.key);
      const head = el('li', g.title + ' (' + g.items.length + ')', 'group' + (apart ? ' apart' : ''));
      head.dataset.group = g.key;
      if (g.note) head.append(el('span', g.note, 'sub'));
      if (g.retry) {
        const b = el('button', 'Réessayer');
        b.type = 'button'; b.dataset.retry = '1';
        head.append(' ', b);
      }
      ul.append(head);
      for (const it of apart ? g.items.slice(0, SHOWN_APART) : g.items) {
        const seen = opened[it.url] && now - opened[it.url] < OPENED_TTL_MS;
        const li = el('li', null, seen ? 'done' : '');
        const link = C.isAllowedAdUrl(it.url) && C.mayCapture(it.url, allowed), a = el(link ? 'a' : 'span', it.title || it.url);
        if (link) { a.href = it.url; a.target = '_blank'; a.rel = 'noopener'; }
        li.dataset.group = g.key;
        li.append(a, el('span', [it.city, price(it.price), C.todoReason(it) || null, seen ? 'déjà ouverte' : null].filter(Boolean).join(' · '), 'sub'));
        ul.append(li);
      }
      if (apart && g.items.length > SHOWN_APART) ul.append(el('li', '… et ' + (g.items.length - SHOWN_APART) + ' autre(s)', 'muted'));
    }
    const next = view.items.filter(it => !(opened[it.url] && now - opened[it.url] < OPENED_TTL_MS));
    ul.hidden = !view.groups.length;
    $('open5').disabled = !next.length;
    $('open5').textContent = next.length && next.length < BATCH ? 'Ouvrir les ' + next.length + ' restantes' : 'Ouvrir les 5 suivantes';
    if (next.length === 1) $('open5').textContent = 'Ouvrir la dernière';
    return next;
  }

  async function buildTodo() {
    if (!todoData) return;
    const d = todoData, store = await chrome.storage.local.get(['apGone', 'apSettings']), settings = C.apSettings(store.apSettings), open = {};
    for (const site of C.AP_SITES) open[site] = !!(settings[site] && settings[site].outOfCriteria);
    view = C.todoView(d.items, { granted: d.granted, gone: store.apGone || {}, now: Date.now(), open, counts: d.counts, blocked: d.blocked || {}, time: ms => when(new Date(ms).toISOString()) });
    const n = view.count - view.photos, state = $('todo-state');
    const apart = k => (view.groups.find(g => g.key === k) || { items: [] }).items.length;
    const unopenable = (d.unopenable || 0) + apart('unopenable');
    $('todo-title').textContent = 'Annonces à compléter (' + n + ')' + (view.photos ? ' · photos à récupérer (' + view.photos + ')' : '');
    state.className = 'muted';
    state.textContent = [view.count ? '' : 'Rien à ouvrir pour l\'instant.',
      view.hidden ? view.hidden + ' hors critères, non ouvertes (réglages : « ouvrir aussi les annonces hors critères »).' : '',
      unopenable ? unopenable + ' non ouvrables : Affût n\'en connaît que le lien de l\'e-mail d\'alerte, pas l\'adresse de l\'annonce.' : '',
      view.waiting ? view.waiting + ' déjà capturée(s), en attente de traitement par Affût.' : ''].filter(Boolean).join(' ');
    state.hidden = !state.textContent;
    renderTodo();
  }

  async function showTodo(cfg) {
    const state = $('todo-state');
    if (!cfg.ready) { state.textContent = 'Disponible une fois l\'extension configurée.'; return; }
    // criteria=in: without the ads out of the owners' criteria, unless a site's option asks for them (an older server
    // ignores the parameter: they are then set aside here, by the same rule)
    const settings = C.apSettings((await chrome.storage.local.get('apSettings')).apSettings);
    const all = C.AP_SITES.some(site => settings[site] && settings[site].outOfCriteria);
    const r = await Net.call('api/capture/todo?photos=1&criteria=' + (all ? 'all' : 'in'), {}, cfg);
    if (!r.ok || !Array.isArray(r.data.items)) { state.textContent = 'Liste indisponible : ' + (r.error || 'réponse inattendue') + '.'; state.className = 'err'; return; }
    todoData = { items: r.data.items.filter(it => it && typeof it.url === 'string'), counts: r.data.counts_by_site || null, unopenable: Number(r.data.unopenable) || 0,
      granted: (await Net.grants()).hosts, blocked: todoData ? todoData.blocked : {} };
    await buildTodo();
  }

  $('open5').addEventListener('click', async () => {
    const next = renderTodo().slice(0, BATCH);
    const now = Date.now();
    const urls = next.filter(it => C.isAllowedAdUrl(it.url)).map(it => it.url);
    for (const url of urls) opened[url] = now;
    await chrome.runtime.sendMessage({ type: 'open', urls });      // opened by the service worker: it knows which ad each tab was asked for
    for (const k of Object.keys(opened)) if (now - opened[k] >= OPENED_TTL_MS) delete opened[k];
    await chrome.storage.local.set({ opened });
    renderTodo();
  });

  $('todo').addEventListener('click', async e => {
    if (e.target.closest('button[data-retry]')) {            // the ads found gone: forgotten, the autopilot may open them again
      const g = view.groups.find(x => x.key === 'gone');
      if (g) await chrome.runtime.sendMessage({ type: 'gone-retry', urls: g.items.map(it => it.url) });
      await buildTodo();
      return;
    }
    const a = e.target.closest('a');
    if (!a) return;
    e.preventDefault();
    opened[a.href] = Date.now(); chrome.storage.local.set({ opened });
    chrome.runtime.sendMessage({ type: 'open', urls: [a.href], active: true });
  });

  // ---- autopilot: one row per site; everything else is the service worker's -------------------------------------------
  function span(ms) {
    const m = Math.max(1, Math.ceil(ms / 60000));
    return m >= 60 ? Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0') + ' min' : m + ' min';
  }

  const refused = {}, diagShown = {}, serverWalks = {}, serverStart = {};
  let tabUrl = null;                         // the page in front of the owner, when it is a page of a configured site

  // One row per site of the configuration in force, built here (no markup from the configuration: textContent only).
  const rows = new Set();
  function buildRow(site, label) {
    const row = el('div', null, 'ap-row');
    row.dataset.site = site;
    const mk = (tag, id, text, cls) => { const e = el(tag, text, cls); e.id = id + '-' + site; return e; };
    const bar = el('div', null, 'bar'), name = el('strong', label + ' '), btns = el('span');
    name.id = 'ap-name-' + site;
    name.append(mk('span', 'ap-flag', 'OFF', 'flag'));
    const unblock = mk('button', 'ap-unblock', 'Débloquer'), toggle = mk('button', 'ap-toggle', 'Activer'), allow = mk('button', 'ap-allow', 'Autoriser ' + label, 'primary');
    const cont = mk('button', 'ap-continue', 'Continuer', 'primary');
    for (const b of [unblock, toggle, allow, cont]) b.type = 'button';
    unblock.hidden = true; allow.hidden = true; cont.hidden = true;
    toggle.setAttribute('aria-pressed', 'false');
    btns.append(unblock, ' ', cont, ' ', toggle, ' ', allow);
    bar.append(name, btns);
    const state = mk('p', 'ap-state', '', 'muted'), last = mk('p', 'ap-last', '', 'muted'), access = mk('p', 'ap-access', '', 'muted');
    state.setAttribute('role', 'status'); last.hidden = true; access.hidden = true;
    const walkP = el('p', null, 'walk'), walk = mk('button', 'ap-walk', 'Relancer la recherche depuis la page 1'), pin = mk('button', 'ap-pin', 'Utiliser la recherche de cet onglet');
    walk.type = 'button'; walk.hidden = true; pin.type = 'button'; pin.hidden = true; walkP.append(walk, ' ', pin);
    const info = mk('p', 'ap-walkinfo', '', 'muted');
    info.hidden = true;
    const diag = mk('details', 'ap-diag', null, 'diag'), copy = mk('button', 'ap-diag-copy', 'Copier'), copied = mk('span', 'ap-diag-copied', '', 'muted');
    diag.hidden = true; copy.type = 'button'; copied.setAttribute('role', 'status');
    diag.append(el('summary', 'Détails'), mk('pre', 'ap-diag-text', ''), copy, ' ', copied);
    row.append(bar, last, state, access, walkP, info, diag);
    $('ap-rows').append(row);
    rows.add(site);
    wireRow(site);
  }

  function syncRows(sites) {                 // sites: [{id, label}] in the configuration's order
    for (const r of [...$('ap-rows').children]) if (!sites.some(s => s.id === r.dataset.site)) { rows.delete(r.dataset.site); r.remove(); }
    for (const s of sites) if (!rows.has(s.id)) buildRow(s.id, s.label);
  }

  function showConfig(c) {
    if (!c) return;
    const st = c.state || {}, d = new Date(c.updated_at), date = isNaN(d) ? '?' : d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric' });
    $('config-info').textContent = (c.builtin ? 'Règles intégrées à l\'extension' : 'Configuration du serveur') + ' : version ' + c.config_version + ' du ' + date +
      ' · sites : ' + c.sites.map(s => s.label + (s.validated ? '' : ' (règles à valider)')).join(', ') + '.' +
      (c.fetched_at ? ' Reçue ' + when(new Date(c.fetched_at).toISOString()) + '.' : '') + (st.checked_at ? ' Dernière vérification ' + when(new Date(st.checked_at).toISOString()) + '.' : '');
    const warn = $('config-warning');
    warn.hidden = !(st.needs_update || (st.error && !st.ok));
    warn.textContent = st.needs_update ? 'Mise à jour de l\'extension nécessaire : la configuration du serveur demande une version plus récente que la ' + c.version + '. Les règles précédentes restent utilisées.'
      : st.error ? st.error + '.' : '';
  }
  // The walk of a site's search, in plain words (C.walkLine): in progress, held after a verification of the site
  // (and until when it can be resumed), or how the last one ended — complete, or why not; then the last complete
  // one the server holds.
  function walkLine(site, s, now) {
    const parts = [C.walkLine({ walk: s.walk, lastWalk: s.lastWalk, now, time: ms => when(new Date(ms).toISOString()) })].filter(Boolean);
    const st = serverStart[site];
    const fmt = ms => new Date(ms).toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' }) + ' à ' + new Date(ms).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    if (st) parts.push(C.walkDueLine(st, now, fmt));
    else {
      const sw = serverWalks[site];
      if (sw && sw.last_complete) parts.push('Dernier parcours complet reçu par Affût : ' + when(sw.last_complete.received_at) + ' (' + sw.last_complete.n_pages + ' pages, ' + sw.last_complete.n_ads + ' annonces).');
      else if (sw) parts.push('Affût n\'a encore reçu aucun parcours complet de ce site.');
    }
    return parts.join(' ');
  }

  // "Détails" of the last challenge / error / login stop: which rule fired, on what. Rebuilt only when it changes, so
  // that the disclosure stays open while the popup refreshes.
  function showDiag(site, last) {
    const box = $('ap-diag-' + site), d = last && last.diag ? last : null, key = d ? String(d.at) : '';
    box.hidden = !d;
    if (diagShown[site] === key) return;
    diagShown[site] = key;
    $('ap-diag-copied-' + site).textContent = '';
    $('ap-diag-text-' + site).textContent = d ? C.stopLines(d.diag, { site, version: chrome.runtime.getManifest().version, at: d.at }).join('\n') : '';
    if (!d) box.open = false;
  }

  function showAutopilot(status) {
    if (!status || !status.sites) return;
    syncRows(Object.keys(status.sites).map(id => ({ id, label: status.sites[id].label })));
    showConfig(status.config);
    for (const site of Object.keys(status.sites)) {
      const s = status.sites[site], now = status.now;
      const allow = $('ap-allow-' + site), access = $('ap-access-' + site), need = s.access && s.access.missing.length > 0;
      $('ap-name-' + site).firstChild.textContent = s.label + ' ';
      allow.hidden = !need; allow.disabled = false;
      allow.textContent = (s.access.pages ? 'Autoriser les photos de ' : 'Autoriser ') + s.label;
      access.hidden = !need && s.validated;
      access.className = need ? 'err' : 'muted';
      access.textContent = need ? (s.access.pages ? 'Photos non récupérées tant que vous n\'avez pas autorisé : ' : 'Rien n\'est capturé sur ce site tant que vous ne l\'avez pas autorisé : ') +
        s.access.missing.map(o => o.replace(/^https:\/\/|\/\*$/g, '')).join(', ') + '.'
        : !s.validated ? 'Règles de ce site encore à valider : les pages sont envoyées telles quelles à Affût, qui apprendra leur structure.' : '';
      if (!s.access.pages) {                               // not approved: nothing but the button
        for (const id of ['ap-toggle-', 'ap-unblock-', 'ap-continue-', 'ap-walk-', 'ap-last-', 'ap-walkinfo-', 'ap-diag-']) $(id + site).hidden = true;
        $('ap-flag-' + site).textContent = 'NON AUTORISÉ'; $('ap-flag-' + site).className = 'flag';
        $('ap-state-' + site).textContent = '';
        continue;
      }
      const b = $('ap-toggle-' + site), flag = $('ap-flag-' + site), state = $('ap-state-' + site), last = $('ap-last-' + site), unblock = $('ap-unblock-' + site);
      const blocked = !s.on && !!s.block;
      flag.textContent = s.on ? 'ON' : blocked ? 'BLOQUÉ' : 'OFF';
      flag.className = 'flag' + (s.on ? ' on' : blocked ? ' blocked' : '');
      b.textContent = s.on ? 'Arrêter' : 'Activer';
      b.setAttribute('aria-pressed', s.on ? 'true' : 'false');
      b.className = s.on ? '' : 'primary';
      b.hidden = blocked; b.disabled = false;
      // the two declarations (C.apGate): without both, "Activer" stays inactive and the row says why
      const gate = s.gate || C.apGate({}), gated = !s.on && !gate.ok;
      b.disabled = gated;
      if (gated) b.title = gate.text; else b.removeAttribute('title');
      unblock.hidden = !blocked;
      const cap = n => (n > 0 ? ' / ' + n : '');
      const today = 'Aujourd\'hui : ' + s.today + cap(s.settings.dayCap) + ' page(s).';
      if (s.on) {
        const wait = s.phase === 'waiting' ? 'prochaine page dans ' + Math.max(0, Math.ceil((s.nextAt - now) / 1000)) + ' s' : 'page en cours de chargement';
        state.textContent = wait.charAt(0).toUpperCase() + wait.slice(1) + '. Session : ' + s.run + cap(s.settings.runCap) + '. ' + today +
          (s.walking ? (s.mode === 'scroll' ? ' Parcours de la recherche par défilement, les annonces à ouvrir suivront.' : ' Parcours de la recherche depuis sa page 1, les annonces à ouvrir suivront.') : '');
      } else {
        state.textContent = 'Une page toutes les ' + s.settings.intervalS + ' s' + (s.settings.variationPct > 0 && s.settings.intervalS > 0 ? ' (± ' + s.settings.variationPct + ' %)' : '') + '. ' + today;
      }
      showDiag(site, s.on ? null : s.last);
      const walk = $('ap-walk-' + site), info = $('ap-walkinfo-' + site);
      const restart = s.restart;                   // the search « Relancer » walks: the service worker's choice (C.walkSeed)
      walk.hidden = s.on || blocked || !restart || gated;
      walk.title = restart || '';
      // the search of the tab in front of the owner can become the one Affût has walked (kept on the server)
      const mine = tabUrl && C.apKind(tabUrl) === 'search' && C.apSite(tabUrl) === site ? C.searchFirstUrl(tabUrl) : null;
      const pin = $('ap-pin-' + site);
      pin.hidden = !mine || mine === restart || s.on;
      pin.dataset.url = mine || '';
      walk.textContent = s.mode === 'scroll' ? 'Relancer la recherche depuis le début' : 'Relancer la recherche depuis la page 1';
      info.textContent = walkLine(site, s, now);
      info.className = s.walk && s.walk.held ? 'err' : 'muted';
      info.hidden = !info.textContent;
      // Why this site's autopilot is, or is not, running — one line, always there (C.apWhy): "en cours : 12 ouvertes,
      // 262 restantes…", "arrêté : plafond de 300 pages par jour atteint…", "terminé : plus rien à ouvrir".
      const no = refused[site] && refused[site] !== 'blocked' && !gated ? (C.AP_STOPS[refused[site]] || refused[site]) : null;
      const why = C.apWhy(Object.assign({}, s, { todoCount: view.bySite[site] || 0 }), now, ms => when(new Date(ms).toISOString()));
      last.hidden = false;
      last.className = 'why ' + (gated ? 'muted' : no ? 'err' : why.tone === 'on' ? 'ok' : why.tone);
      last.textContent = gated ? gate.text : no ? 'Non démarré : ' + no : why.text + (/[.!?]$/.test(why.text) ? '' : '.');
      const cont = $('ap-continue-' + site);
      cont.hidden = !why.canContinue || !!no || gated;
      cont.textContent = 'Continuer (' + why.more + ' de plus)';
      cont.disabled = false;
      b.className = s.on || why.canContinue || gated ? '' : 'primary';
    }
    // the list follows the sites that wait after a verification (their ads go under "En attente…")
    const held = {};
    for (const site of Object.keys(status.sites)) { const s = status.sites[site]; if (!s.on && s.block) held[site] = { until: s.block.until, label: s.label }; }
    if (todoData && JSON.stringify(held) !== todoBlocked) { todoBlocked = JSON.stringify(held); todoData.blocked = held; buildTodo(); }
  }

  async function activeUrl() {               // the page in front of the user, when it is one of the two sites
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      const r = tab ? await chrome.tabs.sendMessage(tab.id, { type: 'where' }) : null;
      return r && typeof r.url === 'string' ? r.url : null;
    } catch (e) { return null; }
  }

  async function refreshAutopilot() {
    try { showAutopilot(await chrome.runtime.sendMessage({ type: 'ap-status' })); } catch (e) { /* worker restarting */ }
  }

  function wireRow(site) {
    $('ap-allow-' + site).addEventListener('click', async () => {      // the owner's click: Chrome's own prompt follows
      $('ap-allow-' + site).disabled = true;
      const ok = await Net.approveSite(site);
      if (!ok) { $('ap-access-' + site).textContent = 'Chrome n\'a pas autorisé ce site.'; $('ap-allow-' + site).disabled = false; return; }
      showAutopilot(await chrome.runtime.sendMessage({ type: 'grants-changed' }));
    });
    $('ap-pin-' + site).addEventListener('click', async () => {        // stored on the server: survives a browser restart, a reinstall
      const b = $('ap-pin-' + site), url = b.dataset.url;
      if (!url) return;
      b.disabled = true;
      const r = await Net.call('api/capture/walk-start', { body: { site, url } });
      b.disabled = false;
      if (r.ok && r.data.start) { serverStart[site] = r.data.start; b.hidden = true; refreshAutopilot(); }
      else { $('ap-walkinfo-' + site).hidden = false; $('ap-walkinfo-' + site).className = 'err'; $('ap-walkinfo-' + site).textContent = 'Recherche non enregistrée : ' + (r.error || 'refusée par Affût') + '.'; }
    });
    $('ap-toggle-' + site).addEventListener('click', async () => {
      const on = $('ap-toggle-' + site).getAttribute('aria-pressed') === 'true';
      $('ap-toggle-' + site).disabled = true;
      const s = await chrome.runtime.sendMessage(on ? { type: 'ap-stop', site } : { type: 'ap-start', site, seed: await activeUrl() });
      refused[site] = (s && s.refused) || null;
      showAutopilot(s);
    });
    $('ap-continue-' + site).addEventListener('click', async () => {   // after a run cap: the queue that was left, one more run
      $('ap-continue-' + site).disabled = true;
      const s = await chrome.runtime.sendMessage({ type: 'ap-continue', site });
      refused[site] = (s && s.refused) || null;
      showAutopilot(s);
    });
    $('ap-walk-' + site).addEventListener('click', async () => {       // the whole search again, from its page 1
      $('ap-walk-' + site).disabled = true;
      const s = await chrome.runtime.sendMessage({ type: 'ap-start', site, fromFirst: true });
      $('ap-walk-' + site).disabled = false;
      refused[site] = (s && s.refused) || null;
      showAutopilot(s);
    });
    $('ap-diag-copy-' + site).addEventListener('click', async () => {
      const text = $('ap-diag-text-' + site).textContent, note = $('ap-diag-copied-' + site);
      try { await navigator.clipboard.writeText(text); note.textContent = 'Copié.'; }
      catch (e) {                                              // clipboard refused: select the text, Ctrl+C does the rest
        const r = document.createRange();
        r.selectNodeContents($('ap-diag-text-' + site));
        const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
        note.textContent = 'Texte sélectionné : Ctrl+C pour copier.';
      }
    });
    $('ap-unblock-' + site).addEventListener('click', async () => {
      showAutopilot(await chrome.runtime.sendMessage({ type: 'ap-unblock', site }));
    });
  }

  $('options').addEventListener('click', e => { e.preventDefault(); chrome.runtime.openOptionsPage(); });

  $('config-refresh').addEventListener('click', async () => {
    const b = $('config-refresh'), out = $('config-result');
    b.disabled = true; out.textContent = 'Vérification…'; out.className = 'muted';
    let s = null;
    try { s = await chrome.runtime.sendMessage({ type: 'config-refresh' }); } catch (e) { /* worker restarting */ }
    b.disabled = false;
    const r = s && s.refreshed;
    out.className = r && r.ok ? 'ok' : 'err';
    out.textContent = !r ? 'Pas de réponse.' : r.ok ? 'Configuration à jour (version ' + r.served_version + ').' : r.needs_update ? 'Mise à jour de l\'extension nécessaire.' : 'Non appliquée.';
    if (s) { await Net.loadStoredConfig(); showAutopilot(s); }
  });

  syncRows(C.configInfo().sites);            // at once, with the built-in rules; the stored configuration follows

  (async () => {
    await Net.loadStoredConfig().catch(() => {});
    const cfg = await Net.getConfig();
    activeUrl().then(u => { tabUrl = u; });
    opened = (await chrome.storage.local.get('opened')).opened || {};
    if (cfg.server) $('dashboard').href = cfg.server; else $('dashboard').hidden = true;
    $('config').hidden = cfg.ready;
    refreshAutopilot();
    setInterval(refreshAutopilot, 1000);
    await showCaptures();
    await showTodo(cfg);
    const walks = async () => {
      const r = await Net.call('api/capture/walks', {}, cfg);
      if (r.ok && r.data.sites) for (const site of Object.keys(r.data.sites)) { serverWalks[site] = r.data.sites[site] || null; if (r.data.start && r.data.start[site]) serverStart[site] = r.data.start[site]; }
    };
    if (cfg.ready) { await walks(); setInterval(() => walks().catch(() => {}), 30000); }
  })();
})();
